"""Split payment: one sale paid with several methods that add up to the total exactly; change only from cash."""
import uuid

import pytest

from app.actor import Invalid
from app.services import pos, shifts
from tests.conftest import csrf, login_pin
from tests.test_offline import _offline
from tests.test_pos import _s, shop  # noqa: F401 - fixture


def _split(cid, actor, ids, payments, qty=5, **kw):
    body = {"id": str(uuid.uuid4()), "lines": [{"product_id": str(ids["tea"]), "quantity": qty}], "payments": payments, **kw}
    with _s(cid) as s:
        sale, _ = pos.create_sale(s, actor, body)
        s.commit()
        return sale


def test_split_payment_is_kept_per_method(shop):
    a, owner, cashier, ids = shop
    cid = a["id"]
    sale = _split(cid, cashier, ids, [{"method": "qris", "amount": 15000},
                                      {"method": "transfer", "amount": 5000, "reference": "BCA 77"},
                                      {"method": "cash", "amount": 20000, "tendered": 50000}])  # 5 × 8.000
    assert (sale.total, sale.paid, sale.change_given, sale.balance) == (40000, 40000, 30000, 0)
    assert [(p.method, p.amount, p.tendered, p.reference) for p in sale.payments] == [
        ("qris", 15000, None, ""), ("transfer", 5000, None, "BCA 77"), ("cash", 20000, 50000, "")]
    with _s(cid) as s:
        sm = shifts.summary(s, shifts.get(s, owner, ids["shift"]))
        assert (sm.expected["cash"], sm.expected["qris"], sm.expected["transfer"]) == (20000, 15000, 5000)
        assert sm.expected_cash == 200000 + 20000  # only the cash part (net of change) is in the drawer
        r = pos.receipt_json(pos.receipt(s, owner, sale.id))
        assert [p["method"] for p in r["payments"]] == ["qris", "transfer", "cash"] and r["change"] == 30000


def test_split_payment_rules(shop):
    a, owner, cashier, ids = shop
    cid = a["id"]
    for payments, errs in [
        ([{"method": "qris", "amount": 10000}, {"method": "cash", "amount": 20000}], {"payment": "err.split_sum"}),
        ([{"method": "qris", "amount": 30000}, {"method": "qris", "amount": 20000}], {"payment": "err.split_sum"}),
        ([{"method": "cash", "amount": 20000}, {"method": "cash", "amount": 20000}], {"payment": "err.split_cash"}),
        ([{"method": "qris", "amount": 0}, {"method": "cash", "amount": 40000}], {"payment": "err.split_amount"}),
        ([{"method": "qris", "amount": 10000}, {"method": "card", "amount": 30000}], {"reference": "err.reference_needed"}),
        ([{"method": "cash", "amount": 30000, "tendered": 20000}, {"method": "qris", "amount": 10000}],
         {"tendered": "err.not_enough_cash"}),
        ([{"method": "qris", "amount": 8000}] * 5, {"payment": "err.split"}),
        ([], {"payment": "err.split"}),
        ("cash", {"payment": "err.split"}),
    ]:
        with _s(cid) as s:
            with pytest.raises(Invalid) as e:
                pos.create_sale(s, cashier, {"id": str(uuid.uuid4()), "lines": [{"product_id": str(ids["tea"]), "quantity": 5}],
                                             "payments": payments})
            assert e.value.errors == errs, payments
    # a single part works like the old single payment
    sale = _split(cid, cashier, ids, [{"method": "qris", "amount": 40000}])
    assert [p.method for p in sale.payments] == ["qris"] and sale.change_given == 0


def test_split_payment_offline_and_over_http(client, shop):
    a, owner, cashier, ids = shop
    cid = a["id"]
    body = _offline(ids, [{"product_id": str(ids["tea"]), "quantity": 3, "unit_price": 8000}], total=24000)
    body["payments"] = [{"method": "cash", "amount": 16000, "tendered": 20000}, {"method": "qris", "amount": 8000}]
    with _s(cid) as s:
        sale, _ = pos.create_sale(s, cashier, body)  # the outbox sends the same body later
        s.commit()
    assert sale.offline and sale.change_given == 4000 and len(sale.payments) == 2
    k = client
    login_pin(k, a["code"], "kasir1", "123456")
    page = k.get("/pos")
    assert page.status_code == 200 and "part-amount" in page.text
    tok = csrf(k)
    r = k.post("/pos/sales", headers={"X-CSRF-Token": tok}, json={
        "id": str(uuid.uuid4()), "lines": [{"product_id": str(ids["tea"]), "quantity": 2}],
        "payments": [{"method": "qris", "amount": 6000}, {"method": "cash", "amount": 10000, "tendered": 10000}]})
    assert r.status_code == 201 and r.json()["total"] == 16000
    r = k.post("/pos/sales", headers={"X-CSRF-Token": tok}, json={
        "id": str(uuid.uuid4()), "lines": [{"product_id": str(ids["tea"]), "quantity": 2}],
        "payments": [{"method": "qris", "amount": 6000}]})
    assert r.status_code == 422 and r.json()["errors"]["payment"]
