"""Phase 6: clock in/out (selfie + GPS, rotating QR), manual entries, schedules, late/absent/overtime, board, recap + CSV."""
import base64
import uuid
from datetime import datetime, time, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from sqlalchemy import select

from app.actor import Actor, Invalid, NotFound
from app.clock import WIB, today_wib
from app.db import SessionLocal, set_company
from app.models import Branch, User
from app.services import attendance as att, users
from tests.conftest import csrf, login_email, login_pin, post
from tests.test_auth import _add_cashier, _owner_actor
from tests.test_catalog import PNG
from tests.test_pos import _cashier

PHOTO = "data:image/png;base64," + base64.b64encode(PNG).decode()
SHOP = (-6.175392, 106.827153)          # branch point (Monas, Jakarta)
NEAR = (-6.175700, 106.827400)          # ~44 m away
FAR = (-6.180000, 106.827153)           # ~512 m away


def _s(cid):
    s = SessionLocal()
    set_company(s, cid)
    return s


@pytest.fixture
def team(make_company):
    a = make_company()
    owner = _owner_actor(a["id"])
    _add_cashier(a["id"])
    with _s(a["id"]) as s:
        s.execute(text("update branches set lat = :la, lng = :ln, radius_m = 100"), {"la": SHOP[0], "ln": SHOP[1]})
        branch = s.scalar(text("select id from branches"))
        other = users.create(s, owner, {"name": "Budi Staf", "role": "staff", "username": "budi", "pin": "654321",
                                        "branch_ids": [str(branch)]})
        s.commit()
        staff_id = other.id
    cashier = _cashier(a["id"])
    with _s(a["id"]) as s:
        u = s.get(User, staff_id)
        staff = Actor(kind="user", id=u.id, name=u.name, role="staff", company_id=a["id"], branch_ids={branch})
    return a, owner, cashier, staff, branch


def _clock(cid, actor, **kw):
    data = {"method": "selfie", "kind": "in", "photo": PHOTO, "lat": NEAR[0], "lng": NEAR[1], "accuracy": 12, **kw}
    with _s(cid) as s:
        log = att.clock(s, actor, data)
        s.commit()
        return log


def test_haversine():
    assert 40 < att.haversine_m(*SHOP, *NEAR) < 48
    assert 500 < att.haversine_m(*SHOP, *FAR) < 520


def test_selfie_clock_in_and_out(team):
    a, owner, cashier, staff, branch = team
    log = _clock(a["id"], cashier, branch_id=str(branch))
    assert log.kind == "in" and log.method == "selfie" and log.photo_id and 40 < log.distance_m < 48 and log.accuracy_m == 12
    with pytest.raises(Invalid) as e:
        _clock(a["id"], cashier, branch_id=str(branch))
    assert e.value.errors == {"kind": "err.att_already_in"}
    out = _clock(a["id"], cashier, branch_id=str(branch), kind="out")
    assert out.kind == "out"
    with pytest.raises(Invalid) as e:
        _clock(a["id"], cashier, branch_id=str(branch), kind="out")
    assert e.value.errors == {"kind": "err.att_not_in"}


def test_selfie_rules(team):
    a, owner, cashier, staff, branch = team
    with pytest.raises(att.TooFar) as e:
        _clock(a["id"], staff, branch_id=str(branch), lat=FAR[0], lng=FAR[1])
    assert e.value.params["radius"] == 100 and 500 < e.value.params["distance"] < 520
    with pytest.raises(Invalid) as e:
        _clock(a["id"], staff, branch_id=str(branch), photo="")
    assert e.value.errors == {"photo": "err.att_photo"}
    with pytest.raises(Invalid) as e:
        _clock(a["id"], staff, branch_id=str(branch), lat="x")
    assert e.value.errors == {"location": "err.att_no_location"}
    with _s(a["id"]) as s:
        s.execute(text("update branches set lat = null, lng = null"))
        s.commit()
    with pytest.raises(Invalid) as e:
        _clock(a["id"], staff, branch_id=str(branch))
    assert e.value.errors == {"location": "err.att_branch_no_gps"}
    with _s(a["id"]) as s:
        assert s.scalar(text("select count(*) from attendance_logs")) == 0
        assert s.scalar(text("select count(*) from attendance_photos")) == 0  # nothing kept from refused attempts


def test_other_branch_is_refused(team, make_company):
    a, owner, cashier, staff, branch = team
    with _s(a["id"]) as s:
        other = s.scalar(text("insert into branches (company_id, name, code, lat, lng) values (:c, 'Lain', 'LN', :la, :ln) returning id"),
                         {"c": a["id"], "la": SHOP[0], "ln": SHOP[1]})
        s.commit()
    with pytest.raises(NotFound):
        _clock(a["id"], cashier, branch_id=str(other))


def test_log_is_append_only(team, owner_engine):
    a, owner, cashier, staff, branch = team
    _clock(a["id"], cashier, branch_id=str(branch))
    with _s(a["id"]) as s, pytest.raises(DBAPIError):
        s.execute(text("update attendance_logs set at = at - interval '1 hour'"))
    with _s(a["id"]) as s, pytest.raises(DBAPIError):
        s.execute(text("delete from attendance_logs"))


def test_qr_tokens(team):
    a, owner, cashier, staff, branch = team
    with _s(a["id"]) as s:
        b = s.get(Branch, branch)
        now = 1_800_000_000.0
        w = att.window_now(now)
        tok = att.qr_token(b, w)
        assert att.qr_valid(b, tok, now) and att.qr_valid(b, tok, now + 30)    # previous window still counts
        assert not att.qr_valid(b, tok, now + 60)                               # two windows later: expired
        assert not att.qr_valid(b, att.qr_token(b, w + 1), now)                 # a future code
        assert not att.qr_valid(b, tok[:-1] + ("A" if tok[-1] != "A" else "B"), now)
        assert not att.qr_valid(b, "nonsense", now)
        s.execute(text("insert into branches (company_id, name, code) values (:c, 'Dua', 'DUA')"), {"c": a["id"]})
        b2 = s.scalars(select(Branch).where(Branch.code == "DUA")).one()
        assert not att.qr_valid(b2, tok, now)                                   # each branch has its own key


def test_qr_scan_over_http(client, team):
    a, owner, cashier, staff, branch = team
    login_pin(client, a["code"], "kasir1", "123456")
    r = client.get(f"/attendance/qr/token?branch={branch}")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    j = r.json()
    assert f"/attendance/scan?b={branch}" in j["url"] and 0 < j["seconds"] <= 30
    # Staff open the scanned link on their phone (logged in with their PIN) and tap Clock in.
    client.cookies.clear()
    login_pin(client, a["code"], "budi", "654321")
    page = client.get(f"/attendance/scan?b={branch}&t={j['token']}")
    assert page.status_code == 200 and "Absen masuk" in page.text
    r = post(client, "/attendance/scan", {"branch_id": str(branch), "token": j["token"], "kind": "in"})
    assert r.status_code == 303
    r = post(client, "/attendance/scan", {"branch_id": str(branch), "token": "1.AAAAAAAAAAAAAAAA", "kind": "out"})
    assert r.status_code == 303  # refused, with a message
    with _s(a["id"]) as s:
        rows = s.execute(text("select kind, method from attendance_logs")).all()
    assert rows == [("in", "qr")]
    assert client.get(f"/attendance/qr/token?branch={branch}").status_code == 403  # staff cannot show the branch QR


def _manual(cid, actor, user_id, branch, kind, at: datetime, reason="lupa absen"):
    with _s(cid) as s:
        att.manual(s, actor, {"user_id": str(user_id), "branch_id": str(branch), "kind": kind, "day": at.date().isoformat(),
                              "time": at.strftime("%H:%M"), "reason": reason})
        s.commit()


def _sched(cid, owner, branch, monday, data):
    with _s(cid) as s:
        att.save_week(s, owner, branch, monday, data)
        s.commit()


def test_late_absent_overtime_and_night_shift(team):
    a, owner, cashier, staff, branch = team
    today = today_wib()
    d_late, d_absent, d_night = today - timedelta(days=3), today - timedelta(days=2), today - timedelta(days=5)
    weeks: dict = {}  # the week form always sends the whole week (an empty day = day off)
    for d, s_, e_ in ((d_late, "08:00", "16:00"), (d_absent, "08:00", "16:00"), (d_night, "22:00", "06:00")):
        weeks.setdefault(att.monday_of(d), {}).update({f"s_{cashier.id}_{d}": s_, f"e_{cashier.id}_{d}": e_})
    for monday, data in weeks.items():
        _sched(a["id"], owner, branch, monday, data)
    at = lambda d, h, m: datetime.combine(d, time(h, m), tzinfo=WIB)  # noqa: E731
    _manual(a["id"], owner, cashier.id, branch, "in", at(d_late, 8, 20))
    _manual(a["id"], owner, cashier.id, branch, "out", at(d_late, 17, 30))
    _manual(a["id"], owner, cashier.id, branch, "in", at(d_night, 21, 55))
    _manual(a["id"], owner, cashier.id, branch, "out", at(d_night + timedelta(days=1), 6, 5))
    with _s(a["id"]) as s:
        rows = att.days(s, today - timedelta(days=6), today - timedelta(days=1), [cashier.id], grace=10)
    late, absent, night = rows[(cashier.id, d_late)], rows[(cashier.id, d_absent)], rows[(cashier.id, d_night)]
    assert late.status == "late" and late.late_minutes == 20 and late.minutes == 550 and late.overtime_minutes == 70
    assert absent.status == "absent" and absent.minutes == 0
    assert night.status == "present" and night.minutes == 490 and night.overtime_minutes == 10
    assert (cashier.id, d_night + timedelta(days=1)) not in rows  # the morning "out" stays with the night shift

    month = d_late.replace(day=1)
    with _s(a["id"]) as s:
        recap = {r.user.id: r for r in att.recap(s, owner, month)}
    r = recap[cashier.id]
    if d_night.month == d_late.month == d_absent.month:
        assert (r.days_present, r.scheduled, r.late, r.late_minutes, r.absent) == (2, 3, 1, 20, 1)
        assert r.minutes == 1040 and r.overtime_minutes == 80
    with _s(a["id"]) as s:
        audit = s.scalar(text("select count(*) from audit_log where entity = 'attendance'"))
    assert audit == 4


def test_grace_minutes(team):
    a, owner, cashier, staff, branch = team
    d = today_wib() - timedelta(days=1)
    _sched(a["id"], owner, branch, att.monday_of(d), {f"s_{staff.id}_{d}": "09:00", f"e_{staff.id}_{d}": "17:00"})
    _manual(a["id"], owner, staff.id, branch, "in", datetime.combine(d, time(9, 10), tzinfo=WIB))
    with _s(a["id"]) as s:
        r = att.days(s, d, d, [staff.id], grace=10)[(staff.id, d)]
    assert r.status == "present" and r.late_minutes == 0  # exactly at the grace limit is on time


def test_schedule_validation_and_copy(team):
    a, owner, cashier, staff, branch = team
    monday = att.monday_of(today_wib())
    with _s(a["id"]) as s, pytest.raises(Invalid) as e:
        att.save_week(s, owner, branch, monday, {f"s_{staff.id}_{monday}": "25:00", f"e_{staff.id}_{monday}": "10:00"})
    assert e.value.errors == {f"{staff.id}_{monday}": "err.att_schedule"}
    prev = monday - timedelta(days=7)
    _sched(a["id"], owner, branch, prev, {f"s_{staff.id}_{prev}": "07:00", f"e_{staff.id}_{prev}": "15:00",
                                          f"s_{staff.id}_{prev + timedelta(days=1)}": "7.30", f"e_{staff.id}_{prev + timedelta(days=1)}": "15:30"})
    with _s(a["id"]) as s:
        n = att.copy_previous_week(s, owner, branch, monday)
        s.commit()
        _, _, week = att.week(s, owner, branch, monday)
    assert n == 2 and week[(staff.id, monday + timedelta(days=1))].start_time == time(7, 30)
    _sched(a["id"], owner, branch, monday, {f"s_{staff.id}_{monday}": "", f"e_{staff.id}_{monday}": ""})  # day off now
    with _s(a["id"]) as s:
        _, _, week = att.week(s, owner, branch, monday)
    assert (staff.id, monday) not in week


def test_manual_rules(team):
    a, owner, cashier, staff, branch = team
    with _s(a["id"]) as s, pytest.raises(Invalid) as e:
        att.manual(s, owner, {"user_id": str(staff.id), "branch_id": str(branch), "kind": "in",
                              "day": (today_wib() + timedelta(days=1)).isoformat(), "time": "08:00", "reason": "x"})
    assert set(e.value.errors) == {"time", "reason"}
    with _s(a["id"]) as s, pytest.raises(Exception):
        att.manual(s, cashier, {"user_id": str(staff.id)})  # cashiers cannot


def test_pages_and_roles(client, team):
    a, owner, cashier, staff, branch = team
    _clock(a["id"], cashier, branch_id=str(branch))
    login_pin(client, a["code"], "kasir1", "123456")
    r = client.get("/attendance")
    assert r.status_code == 200 and "absen pulang" in r.text.lower()
    for url in ("/attendance/board", "/attendance/schedules", "/attendance/recap", "/attendance/recap.csv", "/attendance/manual"):
        assert client.get(url).status_code == 403, url
    assert client.get("/attendance/qr").status_code == 200
    photo_id = None
    with _s(a["id"]) as s:
        photo_id = s.scalar(text("select photo_id from attendance_logs"))
    assert client.get(f"/attendance/photos/{photo_id}").status_code == 200  # my own selfie

    client.cookies.clear()
    login_pin(client, a["code"], "budi", "654321")
    assert client.get(f"/attendance/photos/{photo_id}").status_code == 404   # not someone else's
    assert client.get("/attendance").status_code == 200
    assert client.get("/attendance/qr").status_code == 403

    client.cookies.clear()
    login_email(client, a["email"], a["password"])
    r = client.get(f"/attendance/board?branch={branch}")
    assert r.status_code == 200 and "Kasir Satu" in r.text
    assert client.get(f"/attendance/photos/{photo_id}").status_code == 200
    monday = att.monday_of(today_wib())
    r = post(client, "/attendance/schedules", {"branch_id": str(branch), "week": monday.isoformat(), "action": "save",
                                                f"s_{staff.id}_{monday}": "08:00", f"e_{staff.id}_{monday}": "16:00"})
    assert r.status_code == 303
    assert "08:00" in client.get(f"/attendance/schedules?branch={branch}&week={monday}").text
    r = post(client, "/attendance/schedules", {"branch_id": str(branch), "week": monday.isoformat(), "action": "save",
                                                f"s_{staff.id}_{monday}": "8", f"e_{staff.id}_{monday}": "16:00"})
    assert r.status_code == 422
    csv = client.get(f"/attendance/recap.csv?month={today_wib():%Y-%m}")
    assert csv.status_code == 200 and csv.headers["content-type"].startswith("text/csv")
    assert "Kasir Satu" in csv.text and "Budi Staf" in csv.text and csv.text.startswith("\ufeffNama")
    assert client.get(f"/attendance/people/{staff.id}").status_code == 200
    assert "Absensi hari ini" in client.get("/dashboard").text


def test_other_company_cannot_see(client, team, make_company):
    a, owner, cashier, staff, branch = team
    _clock(a["id"], cashier, branch_id=str(branch))
    with _s(a["id"]) as s:
        photo_id = s.scalar(text("select photo_id from attendance_logs"))
    b = make_company()
    login_email(client, b["email"], b["password"])
    assert client.get(f"/attendance/photos/{photo_id}").status_code == 404
    assert client.get(f"/attendance/people/{cashier.id}").status_code == 404
    assert client.get(f"/attendance/board?branch={branch}").status_code == 200  # falls back to their own branch
    assert "Kasir Satu" not in client.get(f"/attendance/board?branch={branch}").text
    with _s(b["id"]) as s:
        assert s.scalar(text("select count(*) from attendance_logs")) == 0
        assert s.scalar(text("select count(*) from attendance_photos")) == 0
    r = client.post("/attendance/clock", json={"method": "selfie", "kind": "in", "branch_id": str(branch), "photo": PHOTO,
                                               "lat": NEAR[0], "lng": NEAR[1]}, headers={"X-CSRF-Token": csrf(client)})
    assert r.status_code in (403, 404, 422)
