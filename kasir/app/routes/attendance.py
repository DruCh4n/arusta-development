"""Attendance pages: my attendance (clock in/out), branch QR tablet, scan, board, schedules, recap + CSV, manual entry."""
import uuid
from datetime import date, timedelta

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response

from ..actor import Invalid, NotFound
from ..clock import today_wib
from ..models import Branch
from ..services import attendance as att, branches, users as usersvc
from ..web import Ctx, form_dict, redirect, render, user_ctx

router = APIRouter()


def _uuid(v) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(v))
    except (ValueError, TypeError):
        return None


def _month(v: str) -> date:
    try:
        y, m = (int(x) for x in v.split("-"))
        return date(y, m, 1)
    except (ValueError, AttributeError):
        return today_wib().replace(day=1)


def _nav(m: date) -> dict:
    prev = (m.replace(day=1) - timedelta(days=1)).replace(day=1)
    nxt = (m.replace(day=28) + timedelta(days=4)).replace(day=1)
    return {"prev_month": prev, "next_month": nxt}


def _msg(ctx: Ctx, e: Invalid) -> dict[str, str]:
    params = getattr(e, "params", {})
    return {k: ctx.t(v, **params) if v.startswith("err.") else v for k, v in e.errors.items()}


def _pick_branch(ctx: Ctx, branch: str, mine: list[Branch]) -> Branch | None:
    return next((b for b in mine if str(b.id) == branch), mine[0] if mine else None)


@router.get("/attendance")
def my_attendance(month: str = "", ctx: Ctx = Depends(user_ctx)):
    ctx.actor.require(*att.CLOCKERS)
    m = _month(month)
    mine = branches.visible(ctx.db, ctx.actor, active_only=True)
    rows = att.my_month(ctx.db, ctx.actor, m)
    last = att.last_log(ctx.db, ctx.actor.id)
    opened = att.open_in(last)
    return render(ctx, "attendance/me.html", tab="me", rows=rows, month=m, branches=mine,
                  next_kind="out" if opened else "in", opened=opened,
                  branch_map={b.id: b for b in mine}, today=today_wib(), **_nav(m))


@router.post("/attendance/clock")
async def clock(request: Request, ctx: Ctx = Depends(user_ctx)):
    try:
        data = await request.json()
        if not isinstance(data, dict):
            raise ValueError
    except ValueError:
        data = await form_dict(request)
    try:
        log = att.clock(ctx.db, ctx.actor, data)
    except Invalid as e:
        ctx.db.rollback()
        return JSONResponse({"ok": False, "errors": _msg(ctx, e)}, status_code=422)
    ctx.db.commit()
    when = log.at.astimezone(att.WIB).strftime("%H:%M")
    return JSONResponse({"ok": True, "kind": log.kind, "time": when,
                         "message": ctx.t("att.clocked_" + log.kind, time=when)}, status_code=201)


# ── Branch tablet QR + phone scan ─────────────────────────────────────────
@router.get("/attendance/qr")
def qr_page(branch: str = "", ctx: Ctx = Depends(user_ctx)):
    ctx.actor.require(*att.QR_SHOWERS)
    ctx.actor.require_employee()
    mine = branches.visible(ctx.db, ctx.actor, active_only=True)
    chosen = _pick_branch(ctx, branch, mine)
    return render(ctx, "attendance/qr.html", tab="qr", branches=mine, branch=chosen)


@router.get("/attendance/qr/token")
def qr_token(request: Request, branch: str = "", ctx: Ctx = Depends(user_ctx)):
    bid = _uuid(branch)
    if bid is None:
        raise NotFound()
    b, token, left = att.qr_current(ctx.db, ctx.actor, bid)
    url = str(request.url_for("scan_page").include_query_params(b=str(b.id), t=token))
    return JSONResponse({"token": token, "url": url, "seconds": left}, headers={"Cache-Control": "no-store"})


@router.get("/attendance/scan", name="scan_page")
def scan_page(b: str = "", t: str = "", ctx: Ctx = Depends(user_ctx)):
    ctx.actor.require(*att.CLOCKERS)
    bid = _uuid(b)
    branch = ctx.db.get(Branch, bid) if bid else None
    allowed = branch is not None and branch.active and ctx.actor.can_branch(branch.id)
    return render(ctx, "attendance/scan.html", tab="me", branch=branch if allowed else None, token=t,
                  next_kind=att.next_kind(ctx.db, ctx.actor.id), blocked=ctx.actor.is_admin)


@router.post("/attendance/scan")
async def scan_submit(request: Request, ctx: Ctx = Depends(user_ctx)):
    f = await form_dict(request)
    f["method"] = "qr"
    try:
        log = att.clock(ctx.db, ctx.actor, f)
    except Invalid as e:
        ctx.db.rollback()
        msg = " ".join(_msg(ctx, e).values())
        return redirect(ctx, "/attendance", msg, kind="error")
    ctx.db.commit()
    when = log.at.astimezone(att.WIB).strftime("%H:%M")
    return redirect(ctx, "/attendance", ctx.t("att.clocked_" + log.kind, time=when))


@router.get("/attendance/photos/{photo_id}")
def photo(photo_id: uuid.UUID, ctx: Ctx = Depends(user_ctx)):
    p = att.photo(ctx.db, ctx.actor, photo_id)
    return Response(p.data, media_type=p.content_type, headers={"Cache-Control": "private, max-age=86400"})


# ── Managers: board, schedules, recap, manual entries, one person's month ──
@router.get("/attendance/board")
def board_page(branch: str = "", ctx: Ctx = Depends(user_ctx)):
    ctx.actor.require(*att.MANAGERS)
    mine = branches.visible(ctx.db, ctx.actor, active_only=True)
    chosen = _pick_branch(ctx, branch, mine)
    rows = att.board(ctx.db, ctx.actor, chosen.id) if chosen else []
    counts = {k: sum(1 for r in rows if (r.day.is_in if k == "in" else r.day.status == k)) for k in ("in", "late", "missing", "absent")}
    return render(ctx, "attendance/board.html", tab="board", branches=mine, branch=chosen, rows=rows, counts=counts,
                  today=today_wib())


def _week(week: str) -> date:
    try:
        d = date.fromisoformat(week)
    except ValueError:
        d = today_wib()
    return att.monday_of(d)


def _schedules(ctx: Ctx, branch: str, week: str, errors: dict | None = None, values: dict | None = None, status: int = 200):
    ctx.actor.require(*att.MANAGERS)
    mine = branches.visible(ctx.db, ctx.actor, active_only=True)
    chosen = _pick_branch(ctx, branch, mine)
    monday = _week(week)
    people, days, existing = att.week(ctx.db, ctx.actor, chosen.id, monday) if chosen else ([], [], {})
    return render(ctx, "attendance/schedules.html", status_code=status, tab="schedules", branches=mine, branch=chosen,
                  monday=monday, people=people, days=days, existing=existing, errors=errors or {}, values=values,
                  today=today_wib())


@router.get("/attendance/schedules")
def schedules_page(branch: str = "", week: str = "", ctx: Ctx = Depends(user_ctx)):
    return _schedules(ctx, branch, week)


@router.post("/attendance/schedules")
async def schedules_save(request: Request, ctx: Ctx = Depends(user_ctx)):
    f = await form_dict(request)
    bid, monday = _uuid(f.get("branch_id")), _week(str(f.get("week") or ""))
    if bid is None:
        raise NotFound()
    try:
        if f.get("action") == "copy":
            n = att.copy_previous_week(ctx.db, ctx.actor, bid, monday)
            msg = ctx.t("att.copied", n=n)
        else:
            n = att.save_week(ctx.db, ctx.actor, bid, monday, f)
            msg = ctx.t("common.saved")
    except Invalid as e:
        ctx.db.rollback()
        return _schedules(ctx, str(bid), monday.isoformat(), errors=e.errors, values=f, status=422)
    ctx.db.commit()
    return redirect(ctx, f"/attendance/schedules?branch={bid}&week={monday.isoformat()}", msg)


@router.get("/attendance/recap")
def recap_page(month: str = "", branch: str = "", ctx: Ctx = Depends(user_ctx)):
    ctx.actor.require(*att.MANAGERS)
    m = _month(month)
    mine = branches.visible(ctx.db, ctx.actor)
    chosen = next((b for b in mine if str(b.id) == branch), None)
    rows = att.recap(ctx.db, ctx.actor, m, chosen.id if chosen else None)
    return render(ctx, "attendance/recap.html", tab="recap", rows=rows, month=m, branches=mine, branch=chosen, **_nav(m))


@router.get("/attendance/recap.csv")
def recap_csv(month: str = "", branch: str = "", ctx: Ctx = Depends(user_ctx)):
    ctx.actor.require(*att.MANAGERS)
    m = _month(month)
    mine = branches.visible(ctx.db, ctx.actor)
    chosen = next((b for b in mine if str(b.id) == branch), None)
    rows = att.recap(ctx.db, ctx.actor, m, chosen.id if chosen else None)
    body = "\ufeff" + att.recap_csv(rows, ctx.t)  # BOM so Excel opens it as UTF-8
    name = f"absensi-{m:%Y-%m}{'-' + chosen.code if chosen else ''}.csv"
    return Response(body, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/attendance/people/{user_id}")
def person_page(user_id: uuid.UUID, month: str = "", ctx: Ctx = Depends(user_ctx)):
    ctx.actor.require(*att.MANAGERS)
    u = usersvc.get(ctx.db, ctx.actor, user_id)
    m = _month(month)
    rows = att.my_month(ctx.db, ctx.actor, m, user=u)
    mine = branches.visible(ctx.db, ctx.actor)
    return render(ctx, "attendance/person.html", tab="recap", person=u, rows=rows, month=m,
                  branch_map={b.id: b for b in mine}, today=today_wib(), **_nav(m))


def _manual_form(ctx: Ctx, values: dict, errors: dict, status: int = 200):
    ctx.actor.require(*att.MANAGERS)
    mine = branches.visible(ctx.db, ctx.actor, active_only=True)
    people = [u for u in usersvc.visible(ctx.db, ctx.actor) if u.active]
    return render(ctx, "attendance/manual.html", status_code=status, tab="board", branches=mine, people=people,
                  values=values, errors=errors)


@router.get("/attendance/manual")
def manual_page(user: str = "", day: str = "", ctx: Ctx = Depends(user_ctx)):
    return _manual_form(ctx, {"user_id": user, "day": day or today_wib().isoformat(), "kind": "in"}, {})


@router.post("/attendance/manual")
async def manual_save(request: Request, ctx: Ctx = Depends(user_ctx)):
    f = await form_dict(request)
    try:
        log = att.manual(ctx.db, ctx.actor, f)
    except Invalid as e:
        ctx.db.rollback()
        return _manual_form(ctx, f, e.errors, 422)
    ctx.db.commit()
    return redirect(ctx, f"/attendance/people/{log.user_id}?month={f.get('day', '')[:7]}", ctx.t("att.manual_saved"))
