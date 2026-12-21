"""Returns and refunds: partial, back to stock or not, cash from the open shift, reports and commission net."""
import uuid
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.actor import Forbidden, Invalid
from app.clock import today_wib
from app.main import app
from app.services import catalog, commission, pos, reports, returns, shifts, stock
from tests.conftest import login_email, login_pin, post
from tests.test_optical import _order, optik  # noqa: F401 - fixture
from tests.test_pos import _s, _sell, shop  # noqa: F401 - fixture


def _ret(cid, actor, sale, qty: dict, method="transfer", restock=True, reason="Salah ukuran", **kw):
    with _s(cid) as s:
        r = returns.create_return(s, actor, sale.id, {"reason": reason, "method": method, "restock": restock,
                                                      "quantities": {str(k): v for k, v in qty.items()}, **kw})
        s.commit()
        return r


def _two_items(shop):
    a, owner, cashier, ids = shop
    sale, _ = _sell(a["id"], cashier, [{"product_id": str(ids["water"]), "quantity": 4},
                                       {"product_id": str(ids["tea"]), "quantity": 2}], order_discount="2.000")
    return sale  # 4 × 5.000 + 2 × 8.000 = 36.000 − 2.000 = 34.000


def test_partial_return_refunds_its_share_and_restocks(shop):
    a, owner, cashier, ids = shop
    cid = a["id"]
    sale = _two_items(shop)
    assert sale.total == 34000
    water = next(ln for ln in sale.lines if ln.product_id == ids["water"])
    with _s(cid) as s:
        before = stock.balances(s, ids["branch"]).get(ids["water"], Decimal(0))
    r = _ret(cid, owner, sale, {water.id: "1"}, reference="TRX-1")
    assert r.amount == round(34000 * 5000 / 36000)  # its share of what was actually paid
    assert (r.method, r.reference, r.restock) == ("transfer", "TRX-1", True)
    with _s(cid) as s:
        assert stock.balances(s, ids["branch"]).get(ids["water"]) == before + 1
        assert returns.refunded(s, sale.id) == r.amount
        left = {x.line.product_id: x.left for x in returns.lines_left(s, pos.get_sale(s, owner, sale.id))}
        assert left[ids["water"]] == 3
    # damaged: no stock back
    r2 = _ret(cid, owner, sale, {water.id: "1"}, restock=False, reason="Botol penyok")
    with _s(cid) as s:
        assert stock.balances(s, ids["branch"]).get(ids["water"]) == before + 1
    # the last return refunds exactly what is left
    tea = next(ln for ln in sale.lines if ln.product_id == ids["tea"])
    r3 = _ret(cid, owner, sale, {water.id: "2", tea.id: "2"})
    assert r.amount + r2.amount + r3.amount == 34000
    with _s(cid) as s:
        assert returns.blocker(s, pos.get_sale(s, owner, sale.id)) == "err.return_all_done"


def test_return_rules(shop):
    a, owner, cashier, ids = shop
    cid = a["id"]
    sale = _two_items(shop)
    water = next(ln for ln in sale.lines if ln.product_id == ids["water"])
    with _s(cid) as s:
        for data, errs in [({"quantities": {str(water.id): "5"}}, {"lines": "err.return_too_many"}),
                           ({"quantities": {str(water.id): "0"}}, {"lines": "err.return_nothing"}),
                           ({"quantities": {str(water.id): "-1"}}, {"lines": "err.qty"}),
                           ({"quantities": {str(uuid.uuid4()): "1"}}, {"lines": "err.product"}),
                           ({"quantities": {str(water.id): "1"}, "reason": "x"}, {"reason": "err.reason"}),
                           ({"quantities": {str(water.id): "1"}, "method": "gold"}, {"method": "err.pay_method"}),
                           ({"quantities": {str(water.id): "1"}, "method": "cash"}, {"method": "err.return_shift"})]:
            with pytest.raises(Invalid) as e:
                returns.create_return(s, owner, sale.id, {"reason": "Rusak", "method": "transfer", **data})
            assert e.value.errors == errs, data
            s.rollback()
        with pytest.raises(Forbidden):
            returns.create_return(s, cashier, sale.id, {"reason": "Rusak", "method": "transfer",
                                                        "quantities": {str(water.id): "1"}})
    # the same form sent twice is stored once
    rid = str(uuid.uuid4())
    r1 = _ret(cid, owner, sale, {water.id: "1"}, id=rid)
    r2 = _ret(cid, owner, sale, {water.id: "1"}, id=rid)
    assert r1.id == r2.id
    with _s(cid) as s:
        assert len(returns.sale_returns(s, sale.id)) == 1
        with pytest.raises(Invalid) as e:  # a sale with a return cannot be voided any more
            pos.void_sale(s, owner, sale.id, "Salah input")
        assert e.value.errors == {"reason": "err.void_has_returns"}
    # too old
    other, _ = _sell(cid, cashier, [{"product_id": str(ids["tea"]), "quantity": 1}])
    with _s(cid) as s:
        s.execute(text("update sales set sold_at = sold_at - interval '31 days' where id = :i"), {"i": other.id})
        s.commit()
        assert returns.blocker(s, pos.get_sale(s, owner, other.id)) == "err.return_too_old"
    # void
    v, _ = _sell(cid, cashier, [{"product_id": str(ids["tea"]), "quantity": 1}])
    with _s(cid) as s:
        pos.void_sale(s, owner, v.id, "Salah input")
        s.commit()
        assert returns.blocker(s, pos.get_sale(s, owner, v.id)) == "err.return_void"


def test_cash_refund_comes_out_of_the_shift(shop):
    a, owner, cashier, ids = shop
    cid = a["id"]
    sale = _two_items(shop)
    tea = next(ln for ln in sale.lines if ln.product_id == ids["tea"])
    with _s(cid) as s:
        sh = shifts.open_shift(s, owner, {"branch_id": str(ids["branch"]), "opening_cash": "100.000"})
        s.commit()
        sid = sh.id
    r = _ret(cid, owner, sale, {tea.id: "1"}, method="cash")
    assert r.shift_id == sid
    with _s(cid) as s:
        sm = shifts.summary(s, s.get(type(sh), sid))
        assert (sm.refunds, sm.expected_cash, sm.expected["cash"]) == (r.amount, 100000 - r.amount, -r.amount)
        # the cashier's shift that took the sale is unchanged
        cs = shifts.summary(s, s.get(type(sh), ids["shift"]))
        assert cs.expected["cash"] == 34000 and cs.refunds == 0


def test_reports_and_commission_go_down_on_the_return_day(shop):
    a, owner, cashier, ids = shop
    cid = a["id"]
    with _s(cid) as s:
        catalog.update_product(s, owner, ids["tea"], {"name": "Teh", "price": "8.000", "unit": "cup",
                                                      "commission_type": "fixed", "commission_value": "500"})
        s.commit()
    sale = _two_items(shop)
    tea = next(ln for ln in sale.lines if ln.product_id == ids["tea"])
    p = reports.period("today")
    with _s(cid) as s:
        k0 = reports.kpis(s, owner, p).now
    r = _ret(cid, owner, sale, {tea.id: "1"})
    assert r.commission == 500
    p = reports.period("today")  # a period never ends in the future: take it again after the return
    with _s(cid) as s:
        k1 = reports.kpis(s, owner, p).now
        assert (k1.sales, k1.refunds, k1.items, k1.transactions) == (k0.sales - r.amount, r.amount, k0.items - 1,
                                                                      k0.transactions)
        assert reports.daily(s, owner, p)[-1][1] == k1.sales
        [row] = commission.report(s, owner, today_wib(), today_wib())
        assert (row.revenue, row.commission) == (34000 - r.amount, 500)
        rows = commission.detail(s, owner, row.user_id, today_wib(), today_wib())
        assert [x.is_return for x in rows].count(True) == 1


def test_glasses_orders_are_not_returned(optik):
    a, owner, cashier, ids = optik
    o = _order(a["id"], cashier, ids)
    with _s(a["id"]) as s:
        sale = pos.get_sale(s, owner, o.sale_id)
        assert returns.blocker(s, sale) == "err.return_optical"


def test_return_pages(shop):
    a, owner, cashier, ids = shop
    sale = _two_items(shop)
    water = next(ln for ln in sale.lines if ln.product_id == ids["water"])
    c = TestClient(app)
    login_email(c, a["email"], "demo12345")
    assert f'href="/sales/{sale.id}/return"' in c.get(f"/sales/{sale.id}").text
    r = c.get(f"/sales/{sale.id}/return")
    assert r.status_code == 200 and f'name="qty_{water.id}"' in r.text
    r = post(c, f"/sales/{sale.id}/return", {"id": str(uuid.uuid4()), "reason": "x", "method": "transfer",
                                              f"qty_{water.id}": "1", "restock": "on"})
    assert r.status_code == 422
    r = post(c, f"/sales/{sale.id}/return", {"id": str(uuid.uuid4()), "reason": "Salah beli", "method": "transfer",
                                              f"qty_{water.id}": "2", "restock": "on"}, follow_redirects=True)
    assert r.status_code == 200 and 'id="returns"' in r.text and "Salah beli" in r.text
    assert c.get(f"/shifts/{ids['shift']}").status_code == 200
    k = TestClient(app)
    login_pin(k, a["code"], "kasir1", "123456")
    assert k.get(f"/sales/{sale.id}/return").status_code == 403
    assert "/return" not in k.get(f"/sales/{sale.id}").text
