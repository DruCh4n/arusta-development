"""Staff commission: set per product, kept on each sale line, reported per cashier (glasses orders once paid in full)."""
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.actor import Forbidden, Invalid
from app.clock import today_wib
from app.main import app
from app.services import catalog, commission, optical, pos
from tests.conftest import login_email, login_pin
from tests.test_optical import _order, optik  # noqa: F401 - fixture
from tests.test_pos import _s, _sell, shop  # noqa: F401 - fixture

BASE = {"unit": "cup", "price": "25.000"}


def _rate(cid, owner, pid, name, ctype, value, **kw):
    with _s(cid) as s:
        catalog.update_product(s, owner, pid, {**BASE, "name": name, "commission_type": ctype, "commission_value": value, **kw})
        s.commit()


def _report(cid, actor, **kw):
    d = today_wib()
    with _s(cid) as s:
        return {r.name: r for r in commission.report(s, actor, d, d, **kw)}


def test_rates_on_products(shop):
    a, owner, _, ids = shop
    with _s(a["id"]) as s:
        for ctype, value, errs in [("percent", "0", {"commission_value": "err.commission_pct"}),
                                   ("percent", "101", {"commission_value": "err.commission_pct"}),
                                   ("percent", "2.555", {"commission_value": "err.commission_pct"}),
                                   ("bonus", "5", {"commission_type": "err.commission"})]:
            with pytest.raises(Invalid) as e:
                catalog.create_product(s, owner, {**BASE, "name": "X", "commission_type": ctype, "commission_value": value})
            assert e.value.errors == errs, (ctype, value)
        p = catalog.create_product(s, owner, {**BASE, "name": "Kopi Susu", "commission_type": "fixed", "commission_value": "Rp 1.500"})
        assert (p.commission_type, p.commission_value) == ("fixed", Decimal(1500))
        p = catalog.create_product(s, owner, {**BASE, "name": "Kopi Hitam", "commission_type": "", "commission_value": "9"})
        assert (p.commission_type, p.commission_value) == (None, None)


def test_commission_is_kept_on_the_sale(shop):
    a, owner, cashier, ids = shop
    cid = a["id"]
    _rate(cid, owner, ids["latte"], "Latte", "percent", "10")
    _rate(cid, owner, ids["tea"], "Teh", "fixed", "500", price="8.000")
    sale, _ = _sell(cid, cashier, [{"product_id": str(ids["latte"]), "quantity": 2, "discount": "5.000"},
                                   {"product_id": str(ids["tea"]), "quantity": 3},
                                   {"product_id": str(ids["water"]), "quantity": 1}])
    assert [ln.commission for ln in sale.lines] == [4500, 1500, 0]  # 10% of 45.000; 3 × 500; no rate
    _rate(cid, owner, ids["latte"], "Latte", "percent", "50")  # a new rate never changes what was earned
    [r] = _report(cid, owner).values()
    assert (r.sales, r.revenue, r.commission) == (1, sale.total, 6000)
    with _s(cid) as s:  # a voided sale does not count
        pos.void_sale(s, owner, sale.id, "Salah input")
        s.commit()
    assert _report(cid, owner) == {}
    with _s(cid) as s:
        with pytest.raises(Forbidden):
            commission.report(s, cashier, today_wib(), today_wib())


def test_glasses_order_counts_once_paid(optik):
    a, owner, cashier, ids = optik
    cid = a["id"]
    with _s(cid) as s:
        catalog.update_product(s, owner, ids["pkg"], {"name": "Paket Hemat", "price": "700.000", "unit": "pcs",
                                                      "component_ids": [str(ids["frame"]), str(ids["lens"])],
                                                      "quantities": ["1", "2"], "commission_type": "percent",
                                                      "commission_value": "5"})
        s.commit()
    o = _order(cid, cashier, ids)  # Rp 700.000, Rp 200.000 down
    assert _report(cid, owner) == {}  # not paid in full yet
    with _s(cid) as s:
        optical.pay(s, cashier, o.id, {"method": "cash", "amount": "500.000"})
        s.commit()
    [r] = _report(cid, owner).values()
    assert (r.sales, r.revenue, r.commission) == (1, 700000, 35000)
    with _s(cid) as s:
        [row] = commission.detail(s, owner, r.user_id, today_wib(), today_wib())
        assert row.order_id == o.id and row.commission == 35000


def test_commission_page(shop):
    a, owner, cashier, ids = shop
    cid = a["id"]
    _rate(cid, owner, ids["tea"], "Teh", "fixed", "500", price="8.000")
    _sell(cid, cashier, [{"product_id": str(ids["tea"]), "quantity": 2}])
    c = TestClient(app)
    login_email(c, a["email"], "demo12345")
    r = c.get("/commission")
    assert r.status_code == 200 and "Rp 1.000" in r.text
    uid = list(_report(cid, owner).values())[0].user_id
    r = c.get(f"/commission?user={uid}")
    assert 'id="detail"' in r.text
    assert c.get("/commission?start=2026-02-10&end=2026-01-01").status_code == 200  # bad period: falls back
    assert 'name="commission_type"' in c.get(f"/products/{ids['tea']}").text
    k = TestClient(app)
    login_pin(k, a["code"], "kasir1", "123456")
    assert k.get("/commission").status_code == 403
