"""Attendance: clocking in/out (selfie + GPS, or the branch's rotating QR), manual entries, schedules,
today's board and the monthly recap.

Rules:
  - The clock log is append-only and every time is the server's own clock (never the phone's).
  - Selfie + GPS: the photo is stored and the phone must be within the branch radius (haversine).
  - QR: the branch tablet shows HMAC(branch key, 30-second window); the current and the previous window count.
  - Late = first clock-in after schedule start + grace minutes. Absent = scheduled but no clock-in by the end.
  - A shift belongs to the WIB day of its clock-in, so a night shift that ends after midnight stays on one day.
"""
import base64
import hashlib
import hmac
import math
import re
import time as _time
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..actor import Actor, Invalid, NotFound
from ..clock import WIB, now_wib, to_wib, today_wib
from ..models import AttendanceLog, AttendancePhoto, Branch, Company, Schedule, User
from . import audit, catalog, users as usersvc

CLOCKERS = ("owner", "manager", "cashier", "staff")
MANAGERS = ("owner", "manager")
QR_SHOWERS = ("owner", "manager", "cashier")   # who may put the branch QR on a tablet
WINDOW = 30                  # seconds per QR code
OPEN_HOURS = 20              # an "in" older than this no longer waits for its "out"
MANUAL_MAX_DAYS = 62


class TooFar(Invalid):
    """Outside the branch radius. params fill the message: 'you are 250 m away, the limit is 100 m'."""

    def __init__(self, distance: int, radius: int):
        super().__init__({"location": "err.att_too_far"})
        self.params = {"distance": distance, "radius": radius}


# ── Geometry ────────────────────────────────────────────────────────────────
def haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


# ── Rotating QR ─────────────────────────────────────────────────────────────
def window_now(ts: float | None = None) -> int:
    return int((ts if ts is not None else _time.time()) // WINDOW)


def qr_token(branch: Branch, window: int) -> str:
    mac = hmac.new(bytes(branch.qr_secret), f"{branch.id}:{window}".encode(), hashlib.sha256).digest()[:12]
    return f"{window}.{base64.urlsafe_b64encode(mac).decode().rstrip('=')}"


def qr_valid(branch: Branch, token: str, ts: float | None = None) -> bool:
    m = re.fullmatch(r"(\d{1,12})\.[A-Za-z0-9_-]{16}", token or "")
    if not m:
        return False
    w = int(m.group(1))
    now = window_now(ts)
    if w not in (now, now - 1):
        return False
    return hmac.compare_digest(qr_token(branch, w), token)


def qr_current(db: Session, actor: Actor, branch_id: uuid.UUID) -> tuple[Branch, str, int]:
    """For the branch tablet: (branch, token, seconds until the next code)."""
    actor.require(*QR_SHOWERS)
    actor.require_employee()
    actor.require_branch(branch_id)
    b = db.get(Branch, branch_id)
    if b is None or not b.active:
        raise NotFound()
    now = _time.time()
    return b, qr_token(b, window_now(now)), WINDOW - int(now % WINDOW)


# ── Clocking ────────────────────────────────────────────────────────────────
def last_log(db: Session, user_id: uuid.UUID) -> AttendanceLog | None:
    return db.scalars(select(AttendanceLog).where(AttendanceLog.user_id == user_id)
                      .order_by(AttendanceLog.at.desc(), AttendanceLog.id.desc()).limit(1)).first()


def open_in(log: AttendanceLog | None) -> AttendanceLog | None:
    """The clock-in still waiting for its clock-out, if any."""
    if log is not None and log.kind == "in" and to_wib(log.at) > now_wib() - timedelta(hours=OPEN_HOURS):
        return log
    return None


def next_kind(db: Session, user_id: uuid.UUID) -> str:
    return "out" if open_in(last_log(db, user_id)) else "in"


def _float(v, lo: float, hi: float) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if lo <= f <= hi and math.isfinite(f) else None


def clock(db: Session, actor: Actor, data: dict) -> AttendanceLog:
    """data: {method: selfie|qr, kind: in|out, branch_id, lat, lng, accuracy, photo (data URL) | token}."""
    actor.require(*CLOCKERS)
    actor.require_employee()
    method = data.get("method")
    if method not in ("selfie", "qr"):
        raise Invalid({"method": "err.att_method"})
    try:
        branch_id = uuid.UUID(str(data.get("branch_id")))
    except ValueError:
        raise Invalid({"branch_id": "err.branch"}) from None
    actor.require_branch(branch_id)
    branch = db.get(Branch, branch_id)
    if branch is None or not branch.active:
        raise Invalid({"branch_id": "err.branch"})
    kind = data.get("kind")
    # One clock action per person at a time (a double tap must not record two clock-ins).
    db.execute(text("select pg_advisory_xact_lock(hashtext(:k))"), {"k": f"att:{actor.id}"})
    expected = next_kind(db, actor.id)
    if kind not in ("in", "out"):
        raise Invalid({"kind": "err.att_kind"})
    if kind != expected:
        raise Invalid({"kind": "err.att_already_in" if kind == "in" else "err.att_not_in"})

    log = AttendanceLog(company_id=actor.company_id, user_id=actor.id, branch_id=branch_id, kind=kind, method=method,
                        created_by=actor.id)
    if method == "qr":
        if not qr_valid(branch, str(data.get("token") or "")):
            raise Invalid({"qr": "err.att_qr_expired"})
    else:
        if branch.lat is None or branch.lng is None:
            raise Invalid({"location": "err.att_branch_no_gps"})
        lat, lng = _float(data.get("lat"), -90, 90), _float(data.get("lng"), -180, 180)
        if lat is None or lng is None:
            raise Invalid({"location": "err.att_no_location"})
        acc = _float(data.get("accuracy"), 0, 100000)
        dist = haversine_m(lat, lng, float(branch.lat), float(branch.lng))
        if dist > branch.radius_m:
            raise TooFar(round(dist), branch.radius_m)
        errors: dict[str, str] = {}
        img = catalog._image(data.get("photo"), errors)
        if errors or img is None:
            raise Invalid({"photo": "err.att_photo"})
        photo = AttendancePhoto(company_id=actor.company_id, user_id=actor.id, content_type=img[0], data=img[1])
        db.add(photo)
        db.flush()
        log.lat, log.lng = round(lat, 6), round(lng, 6)
        log.accuracy_m = round(acc) if acc is not None else None
        log.distance_m = round(dist)
        log.photo_id = photo.id
    db.add(log)
    db.flush()
    db.refresh(log)
    return log


def _parse_time(v) -> time | None:
    m = re.fullmatch(r"\s*(\d{1,2})[:.](\d{2})\s*", str(v or ""))
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    return time(h, mi) if h < 24 and mi < 60 else None


def manual(db: Session, actor: Actor, data: dict) -> AttendanceLog:
    """A manager records a forgotten clock-in/out. Audited; the reason is kept on the entry."""
    actor.require(*MANAGERS)
    actor.require_employee()
    errors: dict[str, str] = {}
    try:
        user = usersvc.get(db, actor, uuid.UUID(str(data.get("user_id"))))
    except (ValueError, NotFound):
        raise Invalid({"user_id": "err.att_user"}) from None
    try:
        branch_id = uuid.UUID(str(data.get("branch_id")))
    except ValueError:
        branch_id = None
    if branch_id is None or not actor.can_branch(branch_id) or db.get(Branch, branch_id) is None:
        errors["branch_id"] = "err.branch"
    kind = data.get("kind")
    if kind not in ("in", "out"):
        errors["kind"] = "err.att_kind"
    try:
        d = date.fromisoformat(str(data.get("day") or ""))
    except ValueError:
        d = None
    t = _parse_time(data.get("time"))
    at = datetime.combine(d, t, tzinfo=WIB) if d and t else None
    if at is None:
        errors["time"] = "err.att_time"
    elif at > now_wib() + timedelta(minutes=5) or at < now_wib() - timedelta(days=MANUAL_MAX_DAYS):
        errors["time"] = "err.att_time_range"
    reason = str(data.get("reason") or "").strip()
    if not 3 <= len(reason) <= 300:
        errors["reason"] = "err.reason"
    if errors:
        raise Invalid(errors)
    log = AttendanceLog(company_id=actor.company_id, user_id=user.id, branch_id=branch_id, kind=kind, method="manual",
                        at=at, reason=reason, created_by=actor.id)
    db.add(log)
    db.flush()
    audit.record(db, actor, "create", "attendance", log.id,
                 after={"user": user.name, "branch_id": branch_id, "kind": kind, "at": at.isoformat(), "reason": reason})
    return log


def photo(db: Session, actor: Actor, photo_id: uuid.UUID) -> AttendancePhoto:
    """Your own selfie, or (owner/manager) a selfie of someone in your branches."""
    p = db.get(AttendancePhoto, photo_id)
    if p is None:
        raise NotFound()
    if p.user_id != actor.id:
        if not actor.has(*MANAGERS):
            raise NotFound()
        log = db.scalars(select(AttendanceLog).where(AttendanceLog.photo_id == p.id)).first()
        if log is None or not actor.can_branch(log.branch_id):
            raise NotFound()
    return p


# ── Schedules ───────────────────────────────────────────────────────────────
def monday_of(d: date) -> date:
    return d - timedelta(days=d.weekday())


def branch_people(db: Session, actor: Actor, branch_id: uuid.UUID) -> list[User]:
    """Active people linked to this branch, as the actor may see them."""
    return [u for u in usersvc.visible(db, actor) if u.active and branch_id in u.branch_ids]


def week(db: Session, actor: Actor, branch_id: uuid.UUID, monday: date):
    actor.require(*MANAGERS)
    actor.require_branch(branch_id)
    people = branch_people(db, actor, branch_id)
    days = [monday + timedelta(days=i) for i in range(7)]
    rows = db.scalars(select(Schedule).where(Schedule.day >= days[0], Schedule.day <= days[-1],
                                             Schedule.user_id.in_([u.id for u in people] or [uuid.UUID(int=0)])))
    return people, days, {(s.user_id, s.day): s for s in rows}


def save_week(db: Session, actor: Actor, branch_id: uuid.UUID, monday: date, data: dict) -> int:
    """Form fields s_<user>_<yyyy-mm-dd> / e_<user>_<yyyy-mm-dd> (HH:MM). Both empty = day off. Returns changes."""
    people, days, existing = week(db, actor, branch_id, monday)
    errors: dict[str, str] = {}
    changes = 0
    for u in people:
        for d in days:
            key = f"{u.id}_{d.isoformat()}"
            raw_s, raw_e = str(data.get("s_" + key) or "").strip(), str(data.get("e_" + key) or "").strip()
            cur = existing.get((u.id, d))
            if not raw_s and not raw_e:
                if cur is not None and cur.branch_id == branch_id:
                    db.delete(cur)
                    changes += 1
                continue
            s, e = _parse_time(raw_s), _parse_time(raw_e)
            if s is None or e is None or s == e:
                errors[key] = "err.att_schedule"
                continue
            if cur is None:
                db.add(Schedule(company_id=actor.company_id, user_id=u.id, branch_id=branch_id, day=d, start_time=s,
                                end_time=e, updated_by=actor.id))
                changes += 1
            elif (cur.start_time, cur.end_time, cur.branch_id) != (s, e, branch_id):
                if cur.branch_id != branch_id and not actor.can_branch(cur.branch_id):
                    errors[key] = "err.att_schedule_other"
                    continue
                cur.start_time, cur.end_time, cur.branch_id, cur.updated_by = s, e, branch_id, actor.id
                cur.updated_at = now_wib()
                changes += 1
    if errors:
        raise Invalid(errors)
    if changes:
        db.flush()
        audit.record(db, actor, "update", "schedule", branch_id, after={"week": monday.isoformat(), "changes": changes})
    return changes


def copy_previous_week(db: Session, actor: Actor, branch_id: uuid.UUID, monday: date) -> int:
    """Fill the empty days of this week from last week (days already planned stay as they are)."""
    people, days, existing = week(db, actor, branch_id, monday)
    _, _, before = week(db, actor, branch_id, monday - timedelta(days=7))
    n = 0
    for u in people:
        for d in days:
            src = before.get((u.id, d - timedelta(days=7)))
            if src is not None and src.branch_id == branch_id and (u.id, d) not in existing:
                db.add(Schedule(company_id=actor.company_id, user_id=u.id, branch_id=branch_id, day=d,
                                start_time=src.start_time, end_time=src.end_time, updated_by=actor.id))
                n += 1
    if n:
        db.flush()
        audit.record(db, actor, "update", "schedule", branch_id, after={"week": monday.isoformat(), "copied": n})
    return n


# ── Days, board, recap ──────────────────────────────────────────────────────
@dataclass
class DayRow:
    user_id: uuid.UUID
    day: date
    schedule: Schedule | None = None
    logs: list[AttendanceLog] = field(default_factory=list)
    first_in: datetime | None = None
    last_out: datetime | None = None
    minutes: int = 0
    late_minutes: int = 0
    overtime_minutes: int = 0
    is_in: bool = False            # clocked in now, not out yet
    status: str = "off"            # present | late | absent | missing | upcoming | off
    branch_id: uuid.UUID | None = None

    @property
    def sched_minutes(self) -> int:
        if self.schedule is None:
            return 0
        return _span(self.day, self.schedule)[2]


def _span(d: date, s: Schedule) -> tuple[datetime, datetime, int]:
    start = datetime.combine(d, s.start_time, tzinfo=WIB)
    end = datetime.combine(d + timedelta(days=1) if s.end_time <= s.start_time else d, s.end_time, tzinfo=WIB)
    return start, end, int((end - start).total_seconds() // 60)


def days(db: Session, start: date, end: date, user_ids: list[uuid.UUID], grace: int,
         now: datetime | None = None) -> dict[tuple[uuid.UUID, date], DayRow]:
    """Every (person, day) in [start, end] that has a schedule or a clock-in. Two queries."""
    now = now or now_wib()
    if not user_ids:
        return {}
    t0 = datetime.combine(start, time.min, tzinfo=WIB)
    t1 = datetime.combine(end + timedelta(days=1), time.min, tzinfo=WIB) + timedelta(hours=OPEN_HOURS)
    logs = list(db.scalars(select(AttendanceLog).where(AttendanceLog.user_id.in_(user_ids), AttendanceLog.at >= t0,
                                                       AttendanceLog.at < t1)
                          .order_by(AttendanceLog.user_id, AttendanceLog.at, AttendanceLog.id)))
    scheds = db.scalars(select(Schedule).where(Schedule.user_id.in_(user_ids), Schedule.day >= start, Schedule.day <= end))
    out: dict[tuple[uuid.UUID, date], DayRow] = {}

    def row(uid, d):
        if (uid, d) not in out:
            out[(uid, d)] = DayRow(uid, d)
        return out[(uid, d)]

    for s in scheds:
        r = row(s.user_id, s.day)
        r.schedule, r.branch_id = s, s.branch_id
    # Pair each "in" with the next "out" of the same person; the pair belongs to the day of the "in".
    open_: dict[uuid.UUID, AttendanceLog] = {}
    for lg in logs:
        at = to_wib(lg.at)
        if lg.kind == "in":
            open_[lg.user_id] = lg
            d = at.date()
            if start <= d <= end:
                r = row(lg.user_id, d)
                r.logs.append(lg)
                r.branch_id = r.branch_id or lg.branch_id
                if r.first_in is None or at < r.first_in:
                    r.first_in = at
        else:
            src = open_.pop(lg.user_id, None)
            if src is None:
                continue  # an "out" without an "in" counts for nothing
            d = to_wib(src.at).date()
            if (lg.user_id, d) in out and start <= d <= end:
                r = out[(lg.user_id, d)]
                r.logs.append(lg)
                r.minutes += int((at - to_wib(src.at)).total_seconds() // 60)
                r.last_out = at if r.last_out is None or at > r.last_out else r.last_out
    for uid, lg in open_.items():
        r = out.get((uid, to_wib(lg.at).date()))
        if r is not None and to_wib(lg.at) > now - timedelta(hours=OPEN_HOURS):
            r.is_in = True

    for r in out.values():
        if r.schedule is not None:
            s_start, s_end, s_min = _span(r.day, r.schedule)
            if r.first_in is not None:
                late = int((r.first_in - s_start).total_seconds() // 60)
                r.late_minutes = late if late > grace else 0
                r.status = "late" if r.late_minutes else "present"
                r.overtime_minutes = max(0, r.minutes - s_min)
            elif now >= s_end:
                r.status = "absent"
            elif now > s_start + timedelta(minutes=grace):
                r.status = "missing"
            else:
                r.status = "upcoming"
        else:
            r.status = "present" if r.first_in is not None else "off"
    return out


def _grace(db: Session, actor: Actor) -> int:
    return db.get(Company, actor.company_id).grace_minutes


def my_month(db: Session, actor: Actor, month: date, user: User | None = None) -> list[DayRow]:
    """One person's month, newest day first. Without `user`: the actor's own."""
    if user is None:
        actor.require(*CLOCKERS)
        uid = actor.id
    else:
        actor.require(*MANAGERS)
        uid = usersvc.get(db, actor, user.id).id
    start, end = month.replace(day=1), _month_end(month)
    rows = days(db, start, end, [uid], _grace(db, actor))
    return sorted(rows.values(), key=lambda r: r.day, reverse=True)


def _month_end(d: date) -> date:
    nxt = (d.replace(day=28) + timedelta(days=4)).replace(day=1)
    return nxt - timedelta(days=1)


@dataclass
class BoardRow:
    user: User
    day: DayRow


def board(db: Session, actor: Actor, branch_id: uuid.UUID) -> list[BoardRow]:
    """Today at one branch: everyone scheduled here or clocked in here, plus the branch's people who are in."""
    actor.require(*MANAGERS)
    actor.require_branch(branch_id)
    people = {u.id: u for u in usersvc.visible(db, actor)}
    today = today_wib()
    rows = days(db, today - timedelta(days=1), today, list(people), _grace(db, actor))
    out = []
    for (uid, d), r in rows.items():
        # yesterday's night shift that is still running shows too
        if d != today and not r.is_in:
            continue
        here = (r.schedule is not None and r.schedule.branch_id == branch_id) or any(
            lg.branch_id == branch_id for lg in r.logs)
        if here:
            out.append(BoardRow(people[uid], r))
    order = {"late": 0, "missing": 1, "present": 2, "upcoming": 3, "absent": 4, "off": 5}
    out.sort(key=lambda b: (0 if b.day.is_in else 1, order.get(b.day.status, 9), b.user.name))
    return out


@dataclass
class RecapRow:
    user: User
    days_present: int = 0
    scheduled: int = 0
    late: int = 0
    late_minutes: int = 0
    absent: int = 0
    minutes: int = 0
    overtime_minutes: int = 0


def recap(db: Session, actor: Actor, month: date, branch_id: uuid.UUID | None = None) -> list[RecapRow]:
    """Per person for one month, for payroll. Absent counts only days that are over."""
    actor.require(*MANAGERS)
    if branch_id is not None:
        actor.require_branch(branch_id)
    people = [u for u in usersvc.visible(db, actor) if branch_id is None or branch_id in u.branch_ids]
    start, end = month.replace(day=1), _month_end(month)
    rows = days(db, start, end, [u.id for u in people], _grace(db, actor))
    by_user = {u.id: RecapRow(u) for u in people}
    for (uid, _d), r in rows.items():
        rr = by_user[uid]
        if r.schedule is not None:
            rr.scheduled += 1
        if r.first_in is not None:
            rr.days_present += 1
        if r.status == "late":
            rr.late += 1
            rr.late_minutes += r.late_minutes
        if r.status == "absent":
            rr.absent += 1
        rr.minutes += r.minutes
        rr.overtime_minutes += r.overtime_minutes
    return [r for r in by_user.values() if r.user.active or r.days_present or r.scheduled]


def recap_csv(rows: list[RecapRow], t) -> str:
    import csv
    import io

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([t("att.csv_name"), t("att.csv_username"), t("att.csv_role"), t("att.days_present"), t("att.scheduled"),
                t("att.late"), t("att.late_minutes"), t("att.absent"), t("att.hours"), t("att.overtime_hours")])
    for r in rows:
        w.writerow([r.user.name, r.user.username or r.user.email or "", t("role." + r.user.role), r.days_present,
                    r.scheduled, r.late, r.late_minutes, r.absent, f"{r.minutes / 60:.2f}", f"{r.overtime_minutes / 60:.2f}"])
    return buf.getvalue()


def today_counts(db: Session, actor: Actor) -> dict[str, int] | None:
    """Small summary for the dashboard: in now, late, absent/missing today (owner/manager)."""
    if not actor.has(*MANAGERS):
        return None
    people = usersvc.visible(db, actor)
    rows = days(db, today_wib(), today_wib(), [u.id for u in people], _grace(db, actor)).values()
    return {"in": sum(1 for r in rows if r.is_in), "late": sum(1 for r in rows if r.status == "late"),
            "missing": sum(1 for r in rows if r.status in ("missing", "absent")),
            "scheduled": sum(1 for r in rows if r.schedule is not None)}
