"""Remake / warranty jobs: no new sale, a reason, stock still comes off, cost counts against the order's profit."""
import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.actor import Forbidden, Invalid
from app.main import app
from app.models import Sale, StockMovement
from app.services import optical, stock
from tests.conftest import login_email, login_pin, post
from tests.test_labs import _lab, _receive
from tests.test_optical import _order, optik  # noqa: F401 - fixture
from tests.test_pos import _s


def _ready(cid, actor, order_id, status="ready"):
    with _s(cid) as s:
        optical.set_status(s, actor, order_id, status)
        s.commit()


def _remake(cid, actor, order_id, **data):
    data = {"kind": "remake", "reason": "Lab salah silinder", **data}
    with _s(cid) as s:
        r = optical.create_remake(s, actor, order_id, data)
        s.commit()
        return r


def _onhand(cid, branch, pid):
    with _s(cid) as s:
        return stock.onhand_by_product(s, [pid], [branch]).get(pid, Decimal(0))


def test_who_and_when(optik):
    a, owner, cashier, ids = optik
    cid = a["id"]
    o = _order(cid, cashier, ids)
    with _s(cid) as s:
        with pytest.raises(Forbidden):  # cashiers cannot create remakes
            optical.create_remake(s, cashier, o.id, {"kind": "remake", "reason": "Salah ukuran"})
        with pytest.raises(Invalid) as e:  # not finished yet: fix the order itself instead
            optical.create_remake(s, owner, o.id, {"kind": "remake", "reason": "Salah ukuran"})
        assert e.value.errors == {"kind": "err.remake_status"}
    _ready(cid, cashier, o.id)
    with _s(cid) as s:
        for data, errs in [
            ({"kind": "other", "reason": "Salah ukuran"}, {"kind": "err.remake_kind"}),
            ({"kind": "remake", "reason": " x "}, {"reason": "err.reason"}),
            ({"kind": "remake", "reason": "Salah", "lines": [{"product_id": str(uuid.uuid4()), "quantity": "1"}]},
             {"lines": "err.product"}),
            ({"kind": "remake", "reason": "Salah", "lines": [{"product_id": str(ids["lens"]), "quantity": "0"}]},
             {"lines": "err.qty"}),
        ]:
            with pytest.raises(Invalid) as e:
                optical.create_remake(s, owner, o.id, data)
            assert e.value.errors == errs, data


def test_remake_takes_stock_but_no_money(optik):
    a, owner, cashier, ids = optik
    cid = a["id"]
    _receive(cid, owner, ids["branch"], {ids["frame"]: (5, 200000), ids["lens"]: (10, 60000)})
    o = _order(cid, cashier, ids, dp="700000")
    _ready(cid, cashier, o.id)
    _ready(cid, cashier, o.id, "picked_up")
    lens_before = _onhand(cid, ids["branch"], ids["lens"])
    with _s(cid) as s:
        sales_before = s.scalar(select(Sale.id).order_by(Sale.created_at.desc()).limit(1))
    rid = str(uuid.uuid4())
    r = _remake(cid, owner, o.id, id=rid, lines=[{"product_id": str(ids["lens"]), "quantity": "1"},
                                                 {"product_id": str(ids["lens"]), "quantity": "1"},
                                                 {"product_id": "", "quantity": "1"}])
    assert str(r.id) == rid and r.status == "open" and r.branch_id == ids["branch"]
    assert _remake(cid, owner, o.id, id=rid).id == r.id  # a double click is harmless
    assert _onhand(cid, ids["branch"], ids["lens"]) == lens_before - 2
    with _s(cid) as s:
        assert s.scalar(select(Sale.id).order_by(Sale.created_at.desc()).limit(1)) == sales_before  # no new sale
        moves = list(s.scalars(select(StockMovement).where(StockMovement.ref_type == "remake")))
        assert [(m.kind, m.quantity, m.note) for m in moves] == [("remake", Decimal(-2), "Lab salah silinder")]
        rows = optical.order_remakes(s, o.id)
        assert [(ln.name, ln.quantity) for ln in rows[0].lines] == [("Lensa 1.56", Decimal(2))]
    # A package expands into its parts, like a sale.
    _remake(cid, owner, o.id, kind="warranty", reason="Frame patah", lines=[{"product_id": str(ids["pkg"]), "quantity": "1"}])
    assert _onhand(cid, ids["branch"], ids["lens"]) == lens_before - 4


def test_remake_status_and_lab(optik):
    a, owner, cashier, ids = optik
    cid = a["id"]
    lid = _lab(cid, owner)
    o = _order(cid, cashier, ids)
    _ready(cid, cashier, o.id)
    r = _remake(cid, owner, o.id)
    t = optical.today()
    with _s(cid) as s:
        r = optical.update_remake_lab(s, cashier, r.id, {"lab_id": str(lid), "lab_sent_on": (t - timedelta(days=4)).isoformat(),
                                                         "lab_due_on": (t - timedelta(days=1)).isoformat(), "lab_cost": "50000"})
        s.commit()
        assert r.lab_cost is None and optical.is_remake_lab_late(r)  # cashiers cannot set the cost
        rows, counts = optical.board(s, owner, "remake")
        assert [x.order.id for x in rows] == [o.id] and rows[0].remake and counts["remake"] == 1
        with pytest.raises(Invalid):
            optical.set_remake_status(s, cashier, r.id, "open")
        optical.set_remake_status(s, cashier, r.id, "ready")
        r = optical.set_remake_status(s, cashier, r.id, "done")
        s.commit()
        assert r.status == "done" and r.done_at is not None and not optical.is_remake_lab_late(r)
        with pytest.raises(Invalid):
            optical.set_remake_status(s, cashier, r.id, "done")
        with pytest.raises(Invalid):
            optical.update_remake_lab(s, owner, r.id, {})
        assert optical.board(s, owner, "remake")[1]["remake"] == 0


def test_remake_cost_counts_against_the_order(optik):
    a, owner, cashier, ids = optik
    cid = a["id"]
    lid = _lab(cid, owner)
    _receive(cid, owner, ids["branch"], {ids["frame"]: (2, 200000), ids["lens"]: (4, 60000)})
    o = _order(cid, cashier, ids)  # Rp 700.000; frame 200.000 + 2 lenses 120.000; no lab
    _ready(cid, cashier, o.id)
    with _s(cid) as s:
        assert optical.view(s, owner, o.id).profit.profit == 700000 - 320000
    r = _remake(cid, owner, o.id, lines=[{"product_id": str(ids["lens"]), "quantity": "2"}])
    with _s(cid) as s:
        p = optical.view(s, owner, o.id).profit
        assert (p.remakes, p.remake_cost, p.profit) == (1, 120000, 700000 - 320000 - 120000)
        optical.update_remake_lab(s, owner, r.id, {"lab_id": str(lid), "lab_sent_on": optical.today().isoformat()})
        s.commit()
        assert optical.view(s, owner, o.id).profit.profit is None  # lab cost not entered yet
        optical.update_remake_lab(s, owner, r.id, {"lab_id": str(lid), "lab_sent_on": optical.today().isoformat(),
                                                   "lab_cost": "40000"})
        s.commit()
        p = optical.view(s, owner, o.id).profit
        assert (p.remake_cost, p.profit) == (160000, 700000 - 320000 - 160000)


def test_remake_pages(optik):
    a, owner, cashier, ids = optik
    cid = a["id"]
    o = _order(cid, cashier, ids)
    c = TestClient(app)
    login_email(c, a["email"], "demo12345")
    assert 'action="/orders/' + str(o.id) + '/remakes"' not in c.get(f"/orders/{o.id}").text  # not ready yet
    _ready(cid, cashier, o.id)
    r = c.get(f"/orders/{o.id}")
    assert r.status_code == 200 and f'/orders/{o.id}/remakes' in r.text and "Frame Titan" in r.text
    r = post(c, f"/orders/{o.id}/remakes", {"kind": "remake", "remake_reason": "x", "product_ids": "", "quantities": "1"})
    assert r.status_code == 422 and "remake_reason" in r.text
    r = post(c, f"/orders/{o.id}/remakes", {"remake_new_id": str(uuid.uuid4()), "kind": "warranty",
                                            "remake_reason": "Engsel patah", "product_ids": [str(ids["frame"]), ""],
                                            "quantities": ["1", "1"]}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/remakes/")
    page = c.get(r.headers["location"])
    assert page.status_code == 200 and "Engsel patah" in page.text and "Frame Titan" in page.text and 'id="lab"' in page.text
    rid = r.headers["location"].rsplit("/", 1)[1]
    assert post(c, f"/remakes/{rid}/status", {"status": "ready"}, follow_redirects=False).status_code == 303
    assert "Engsel patah" in c.get(f"/orders/{o.id}").text
    assert "Remake" in c.get("/orders?status=remake").text
    k = TestClient(app)
    login_pin(k, a["code"], "kasir1", "123456")
    assert k.get(f"/remakes/{rid}").status_code == 200
    assert f'/orders/{o.id}/remakes"' not in k.get(f"/orders/{o.id}").text  # cashiers see remakes but cannot create
    assert post(k, f"/orders/{o.id}/remakes", {"kind": "remake", "remake_reason": "Salah ukuran"}).status_code == 403
