"""Lab tracking for glasses orders (which lab, sent / promised / back, lab cost) and real profit per order."""
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.actor import Forbidden, Invalid
from app.main import app
from app.services import optical, stockdocs
from tests.conftest import login_email, login_pin, post
from tests.test_optical import _order, optik  # noqa: F401 - fixture
from tests.test_pos import _s


def _lab(cid, actor, name="Lab Prima", **kw):
    with _s(cid) as s:
        lab = optical.save_lab(s, actor, None, {"name": name, "phone": "0811-2222-3333", **kw})
        s.commit()
        return lab.id


def _job(cid, actor, order_id, **data):
    with _s(cid) as s:
        o = optical.update_lab_job(s, actor, order_id, data)
        s.commit()
        return o


def _receive(cid, actor, branch, costs: dict):
    with _s(cid) as s:
        stockdocs.create(s, actor, "receive", {"branch_id": str(branch), "product_ids": [str(p) for p in costs],
                                               "quantities": [str(q) for q, _ in costs.values()],
                                               "unit_costs": [str(c) for _, c in costs.values()]})
        s.commit()


def test_labs_are_managed_by_owners_and_managers(optik):
    a, owner, cashier, _ = optik
    cid = a["id"]
    lid = _lab(cid, owner)
    with _s(cid) as s:
        with pytest.raises(Forbidden):
            optical.save_lab(s, cashier, None, {"name": "Lab Lain"})
        with pytest.raises(Invalid) as e:
            optical.save_lab(s, owner, None, {"name": "lab prima"})
        assert e.value.errors == {"name": "err.lab_taken"}
    with _s(cid) as s:
        with pytest.raises(Invalid) as e:
            optical.save_lab(s, owner, None, {"name": "X", "phone": "12"})
        assert e.value.errors == {"name": "err.name_len", "phone": "err.phone"}
        lab = optical.save_lab(s, owner, lid, {"name": "Lab Prima Jaya", "phone": "", "active": False})
        s.commit()
        assert (lab.name, lab.phone, lab.active) == ("Lab Prima Jaya", "", False)
        assert [x.name for x in optical.labs(s, owner, active_only=True)] == []


def test_lab_job_dates_and_status(optik):
    a, owner, cashier, ids = optik
    cid = a["id"]
    lid = _lab(cid, owner)
    o = _order(cid, cashier, ids)
    t = optical.today()
    with _s(cid) as s:
        for data, errs in [
            ({"lab_sent_on": t.isoformat()}, {"lab_id": "err.lab_needed"}),
            ({"lab_id": str(lid), "lab_received_on": t.isoformat()}, {"lab_received_on": "err.lab_not_sent"}),
            ({"lab_id": str(lid), "lab_sent_on": (t + timedelta(days=1)).isoformat()}, {"lab_sent_on": "err.lab_date"}),
            ({"lab_id": str(lid), "lab_sent_on": t.isoformat(), "lab_due_on": (t - timedelta(days=1)).isoformat()},
             {"lab_due_on": "err.lab_due_before"}),
            ({"lab_id": "nope"}, {"lab_id": "err.lab"}),
        ]:
            with pytest.raises(Invalid) as e:
                optical.update_lab_job(s, cashier, o.id, data)
            assert e.value.errors == errs, data
    # A cashier records the lab and dates; sending moves "ordered" to "in progress". The cost is not theirs to set.
    o = _job(cid, cashier, o.id, lab_id=str(lid), lab_sent_on=t.isoformat(), lab_due_on=(t + timedelta(days=3)).isoformat(),
             lab_cost="99000", lab_note="Lensa progresif")
    assert o.status == "in_progress" and o.lab_id == lid and o.lab_cost is None and o.lab_note == "Lensa progresif"
    o = _job(cid, owner, o.id, lab_id=str(lid), lab_sent_on=t.isoformat(), lab_due_on=(t + timedelta(days=3)).isoformat(),
             lab_cost="85.000")
    assert o.lab_cost == 85000 and o.lab_note == ""


def test_lab_late_shows_on_the_board_and_dashboard(optik):
    a, owner, cashier, ids = optik
    cid = a["id"]
    lid = _lab(cid, owner)
    t = optical.today()
    late = _order(cid, cashier, ids)
    fine = _order(cid, cashier, ids)
    _job(cid, cashier, late.id, lab_id=str(lid), lab_sent_on=(t - timedelta(days=5)).isoformat(),
         lab_due_on=(t - timedelta(days=1)).isoformat())
    _job(cid, cashier, fine.id, lab_id=str(lid), lab_sent_on=t.isoformat(), lab_due_on=(t + timedelta(days=2)).isoformat())
    with _s(cid) as s:
        rows, counts = optical.board(s, owner, "lab_late")
        assert [r.order.id for r in rows] == [late.id] and rows[0].lab_late
        assert counts["lab_late"] == 1 and counts["at_lab"] == 2
        assert {r.order.id for r in optical.board(s, owner, "at_lab")[0]} == {late.id, fine.id}
        assert optical.status_counts(s, owner)["lab_late"] == 1
        st = optical.lab_stats(s, owner)
        assert (st[0].at_lab, st[0].late, st[0].jobs_30d) == (2, 1, 2)
    _job(cid, cashier, late.id, lab_id=str(lid), lab_sent_on=(t - timedelta(days=5)).isoformat(),
         lab_due_on=(t - timedelta(days=1)).isoformat(), lab_received_on=t.isoformat())
    with _s(cid) as s:
        assert optical.board(s, owner, "lab_late")[1]["lab_late"] == 0


def test_profit_per_order(optik):
    a, owner, cashier, ids = optik
    cid = a["id"]
    lid = _lab(cid, owner)
    o = _order(cid, cashier, ids)  # package Rp 700.000 = frame + 2 lenses, no tax
    with _s(cid) as s:
        p = optical.view(s, owner, o.id).profit
        assert p.revenue == 700000 and p.goods_cost is None and p.profit is None
        assert p.missing == ["Frame Titan", "Lensa 1.56"] and p.lab_cost == 0  # not sent to a lab: no lab cost
        assert optical.view(s, cashier, o.id).profit is None  # cashiers never see costs
    _receive(cid, owner, ids["branch"], {ids["frame"]: (2, 200000), ids["lens"]: (4, 50000)})
    _receive(cid, owner, ids["branch"], {ids["lens"]: (4, 70000)})  # lens average: 60.000
    t = optical.today().isoformat()
    _job(cid, owner, o.id, lab_id=str(lid), lab_sent_on=t)
    with _s(cid) as s:
        p = optical.view(s, owner, o.id).profit
        assert p.goods_cost == 200000 + 2 * 60000 and p.lab_cost is None and p.profit is None  # lab cost not entered
    _job(cid, owner, o.id, lab_id=str(lid), lab_sent_on=t, lab_cost="80000")
    with _s(cid) as s:
        assert optical.view(s, owner, o.id).profit.profit == 700000 - 80000 - 320000
        optical.cancel_order(s, owner, o.id, "Pelanggan batal")
        s.commit()
    with _s(cid) as s:  # cancelled: no revenue, the frame and lenses went back, the lab still charged
        p = optical.view(s, owner, o.id).profit
        assert (p.revenue, p.goods_cost, p.profit) == (0, 0, -80000)


def test_lab_pages(optik):
    a, owner, cashier, ids = optik
    cid = a["id"]
    o = _order(cid, cashier, ids)
    c = TestClient(app)
    login_email(c, a["email"], "demo12345")
    r = c.get(f"/orders/{o.id}")
    assert r.status_code == 200 and "/labs" in r.text  # no labs yet: link to add one
    assert post(c, "/labs", {"name": "Lab Optima", "phone": "08123456789"}, follow_redirects=False).status_code == 303
    assert post(c, "/labs", {"name": "lab optima"}).status_code == 422
    r = c.get("/labs")
    assert r.status_code == 200 and "Lab Optima" in r.text
    with _s(cid) as s:
        lid = optical.labs(s, owner)[0].id
    t = optical.today().isoformat()
    r = post(c, f"/orders/{o.id}/lab", {"lab_id": str(lid), "lab_received_on": t})
    assert r.status_code == 422 and 'id="lab"' in r.text
    r = post(c, f"/orders/{o.id}/lab", {"lab_id": str(lid), "lab_sent_on": t, "lab_cost": "75000"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("#lab")
    r = c.get(f"/orders/{o.id}")
    assert "Rp 75.000" in r.text and "Laba" in r.text
    k = TestClient(app)
    login_pin(k, a["code"], "kasir1", "123456")
    r = k.get(f"/orders/{o.id}")
    assert r.status_code == 200 and "Lab Optima" in r.text and "Laba" not in r.text and 'name="lab_cost"' not in r.text
    assert k.get("/labs").status_code == 403
