"""Discount limits per role, with an owner/manager PIN approval kept on the sale; offline sales are flagged."""
import uuid
from decimal import Decimal

import pytest

from app.actor import Invalid
from app.clock import today_wib
from app.services import companies, discounts, pos, shifts, users
from tests.conftest import csrf, login_email, login_pin
from tests.test_offline import _offline
from tests.test_pos import _s, shop  # noqa: F401 - fixture


def _manager(cid, owner, branch, username="manajer1", pin="111222"):
    with _s(cid) as s:
        u = users.create(s, owner, {"name": "Maya Manajer", "role": "manager", "username": username, "pin": pin,
                                    "email": f"{username}@example.test", "password": "demo12345",
                                    "branch_ids": [str(branch)]})
        s.commit()
        return u.id


def _sale(cid, actor, ids, discount="0", order_discount="0", approval=None):
    body = {"id": str(uuid.uuid4()), "lines": [{"product_id": str(ids["tea"]), "quantity": 10, "discount": discount}],
            "order_discount": order_discount, "payment": {"method": "qris"}}
    if approval is not None:
        body["approval"] = approval
    with _s(cid) as s:
        sale, _ = pos.create_sale(s, actor, body)
        s.commit()
        return sale


def _err(cid, actor, ids, **kw):
    with pytest.raises(Invalid) as e:
        _sale(cid, actor, ids, **kw)
    return e.value.errors


def test_within_the_limit_needs_nothing(shop):
    a, owner, cashier, ids = shop
    sale = _sale(a["id"], cashier, ids, discount="5.000", order_discount="3.000")  # 8.000 of 80.000 = 10%
    assert (sale.discount_approved_by, sale.discount_over_limit) == (None, False)
    assert discounts.percent(80000, 8000) == Decimal("10.00")


def test_above_the_limit_needs_a_manager_pin(shop):
    a, owner, cashier, ids = shop
    cid = a["id"]
    mid = _manager(cid, owner, ids["branch"])
    assert _err(cid, cashier, ids, discount="9.000") == {"approval": "err.approval_needed"}  # 11.25%
    assert _err(cid, cashier, ids, discount="9.000", approval={"username": "manajer1", "pin": "000000"}) == \
        {"approval": "err.approval_bad"}
    assert _err(cid, cashier, ids, discount="9.000", approval={"username": "nobody", "pin": "111222"}) == \
        {"approval": "err.approval_bad"}
    assert _err(cid, cashier, ids, discount="9.000", approval={"username": "kasir1", "pin": "123456"}) == \
        {"approval": "err.approval_bad"}  # a cashier can never approve
    sale = _sale(cid, cashier, ids, discount="9.000", approval={"username": "Manajer1", "pin": "111222"})
    assert sale.discount_approved_by == mid and not sale.discount_over_limit
    # above the manager's limit too: only the owner (who has no PIN here) can approve
    assert _err(cid, cashier, ids, discount="50.000", approval={"username": "manajer1", "pin": "111222"}) == \
        {"approval": "err.approval_too_low"}
    # owners have no limit
    with _s(cid) as s:
        shifts.open_shift(s, owner, {"branch_id": str(ids["branch"]), "opening_cash": "0"})
        s.commit()
    assert _sale(cid, owner, ids, discount="80.000").discount_approved_by is None
    with _s(cid) as s:
        rows = discounts.report(s, owner, today_wib(), today_wib())
        assert [(r.cashier, r.approver, r.discount, r.pct) for r in rows] == [("Kasir Satu", "Maya Manajer", 9000, Decimal("11.25"))]


def test_wrong_pins_lock_the_approver(shop):
    a, owner, cashier, ids = shop
    cid = a["id"]
    _manager(cid, owner, ids["branch"])
    for _ in range(5):
        _err(cid, cashier, ids, discount="9.000", approval={"username": "manajer1", "pin": "999999"})
    assert _err(cid, cashier, ids, discount="9.000", approval={"username": "manajer1", "pin": "111222"}) == \
        {"approval": "err.approval_locked"}


def test_manager_of_another_branch_and_self_approval(shop):
    a, owner, cashier, ids = shop
    cid = a["id"]
    from app.services import branches
    with _s(cid) as s:
        other = branches.create(s, owner, {"name": "Cabang Dua", "code": "DUA"})
        s.commit()
        other_id = other.id
    _manager(cid, owner, other_id, "manajer2", "333444")
    assert _err(cid, cashier, ids, discount="9.000", approval={"username": "manajer2", "pin": "333444"}) == \
        {"approval": "err.approval_branch"}


def test_offline_sale_above_the_limit_is_flagged(shop):
    a, owner, cashier, ids = shop
    body = _offline(ids, [{"product_id": str(ids["tea"]), "quantity": 2, "unit_price": 8000, "discount": 8000}], total=8000)
    with _s(a["id"]) as s:
        sale, _ = pos.create_sale(s, cashier, body)
        s.commit()
        assert sale.discount_over_limit and sale.discount_approved_by is None
        [r] = discounts.report(s, owner, today_wib(), today_wib())
        assert r.approver is None and r.pct == Decimal("50.00")


def test_limits_in_settings_and_pages(client, shop):
    a, owner, cashier, ids = shop
    cid = a["id"]
    with _s(cid) as s:
        for bad in ("101", "-1", "abc", "10.555"):
            with pytest.raises(Invalid) as e:
                companies.update_settings(s, owner, {"tax_mode": "none", "discount_limit_cashier": bad})
            assert e.value.errors == {"discount_limit_cashier": "err.percent"}
        companies.update_settings(s, owner, {"tax_mode": "none", "discount_limit_cashier": "12,5", "discount_limit_manager": "60%"})
        s.commit()
    _sale(cid, cashier, ids, discount="10.000")  # 12.5%: now allowed
    login_pin(client, a["code"], "kasir1", "123456")
    r = client.get("/pos")
    assert '"discount_limit": "12.50"' in r.text
    r = client.post("/pos/sales", headers={"X-CSRF-Token": csrf(client)}, json={
        "id": str(uuid.uuid4()), "lines": [{"product_id": str(ids["tea"]), "quantity": 10, "discount": 20000}],
        "payment": {"method": "qris"}})
    assert r.status_code == 422 and "PIN" in r.json()["errors"]["approval"]
    assert client.get("/discounts").status_code == 403
    client.cookies.clear()
    login_email(client, a["email"], "demo12345")
    assert client.get("/discounts").status_code == 200
    r = client.get("/settings")
    assert 'id="discount_limit_cashier"' in r.text and 'value="12,5"' in r.text
