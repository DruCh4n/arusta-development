"""Phase 5: sales made offline and synced later (tablet time, price actually charged, price_mismatch), sw.js, manifest."""
import uuid
from datetime import datetime, timedelta

import pytest
from sqlalchemy import text

from app.actor import Invalid
from app.clock import WIB
from app.services import pos, shifts
from tests.conftest import csrf, login_email, login_pin
from tests.test_pos import _cashier, _s, shop  # noqa: F401  (fixture)


def _offline(ids, lines, *, total, tax=None, sold_at=None, shift=None, sale_id=None, tendered=None, ref="OFF-PST-TEST"):
    return {
        "id": str(sale_id or uuid.uuid4()), "offline": True, "shift_id": str(shift or ids["shift"]),
        "sold_at": (sold_at or datetime.now(WIB) - timedelta(hours=2)).isoformat(), "offline_ref": ref,
        "lines": lines, "tax": tax or {"mode": "none", "rate": "0", "name": ""}, "totals": {"total": total},
        "payment": {"method": "cash", "tendered": tendered if tendered is not None else total},
    }


def _create(cid, actor, payload):
    with _s(cid) as s:
        sale, created = pos.create_sale(s, actor, payload)
        s.commit()
        return sale, created


def test_offline_sale_keeps_tablet_time_and_charged_price(shop):
    a, owner, cashier, ids = shop
    with _s(a["id"]) as s:  # the owner raised the price while the tablet was offline
        s.execute(text("update products set price = 30000 where id = :p"), {"p": ids["latte"]})
        s.commit()
    when = datetime.now(WIB).replace(microsecond=0) - timedelta(days=1)
    sale, created = _create(a["id"], cashier, _offline(ids, [
        {"product_id": str(ids["latte"]), "quantity": 2, "unit_price": 25000},
        {"product_id": str(ids["tea"]), "quantity": 1, "unit_price": 8000},
    ], total=58000, sold_at=when, tendered=60000))
    assert created and sale.offline and sale.price_mismatch and sale.offline_ref == "OFF-PST-TEST"
    assert sale.total == 58000 and sale.change_given == 2000
    assert sale.sold_at == when
    assert sale.receipt_no.split("-")[1] == when.strftime("%Y%m%d")  # numbered on the day it was sold
    with _s(a["id"]) as s:
        assert s.scalar(text("select count(*) from stock_movements where ref_id = :i"), {"i": sale.id}) == 2  # beans + milk


def test_same_price_is_not_flagged_and_resend_is_stored_once(shop):
    a, owner, cashier, ids = shop
    p = _offline(ids, [{"product_id": str(ids["tea"]), "quantity": 2, "unit_price": 8000}], total=16000)
    one, c1 = _create(a["id"], cashier, p)
    two, c2 = _create(a["id"], cashier, p)  # the answer was lost, the tablet sends it again
    assert c1 and not c2 and one.id == two.id and not one.price_mismatch and one.offline
    with _s(a["id"]) as s:
        assert s.scalar(text("select count(*) from sales")) == 1
        assert s.scalar(text("select count(*) from payments")) == 1


def test_offline_tax_snapshot_and_inactive_product(shop):
    a, owner, cashier, ids = shop
    with _s(a["id"]) as s:  # tax switched on and tea taken off the menu after the tablet went offline
        s.execute(text("update companies set tax_mode = 'exclusive', tax_rate = 10, tax_name = 'PB1'"))
        s.execute(text("update products set active = false where id = :p"), {"p": ids["tea"]})
        s.commit()
    sale, _ = _create(a["id"], cashier, _offline(ids, [{"product_id": str(ids["tea"]), "quantity": 1, "unit_price": 8000}],
                                                 total=8000))
    assert sale.price_mismatch and sale.tax == 0 and sale.tax_mode == "none" and sale.total == 8000
    # Online, the same inactive product is refused.
    with _s(a["id"]) as s, pytest.raises(Invalid) as e:
        pos.create_sale(s, cashier, {"id": str(uuid.uuid4()), "lines": [{"product_id": str(ids["tea"]), "quantity": 1}],
                                     "payment": {"method": "cash", "tendered": 9000}})
    assert e.value.errors == {"line_0": "err.not_for_sale"}


def test_offline_with_tablet_tax(shop):
    a, owner, cashier, ids = shop
    tax = {"mode": "exclusive", "rate": "10", "name": "PB1"}
    sale, _ = _create(a["id"], cashier, _offline(ids, [{"product_id": str(ids["tea"]), "quantity": 1, "unit_price": 8000}],
                                                 total=8800, tax=tax))
    assert sale.tax == 800 and sale.total == 8800 and sale.tax_name == "PB1" and sale.price_mismatch  # server has no tax


@pytest.mark.parametrize("bad,err", [
    ({"sold_at": (datetime.now(WIB) + timedelta(hours=1)).isoformat()}, "sold_at"),
    ({"sold_at": (datetime.now(WIB) - timedelta(days=15)).isoformat()}, "sold_at"),
    ({"sold_at": "2026-12-18T10:00:00"}, "sold_at"),  # no time zone
    ({"sold_at": "kemarin"}, "sold_at"),
    ({"totals": {"total": 9999}}, "totals"),
    ({"shift_id": str(uuid.uuid4())}, "shift"),
])
def test_offline_rejects(shop, bad, err):
    a, owner, cashier, ids = shop
    p = _offline(ids, [{"product_id": str(ids["tea"]), "quantity": 1, "unit_price": 8000}], total=8000)
    p.update(bad)
    with _s(a["id"]) as s, pytest.raises(Invalid) as e:
        pos.create_sale(s, cashier, p)
    assert err in e.value.errors


def test_offline_shift_must_be_mine_but_may_be_closed(shop):
    a, owner, cashier, ids = shop
    with _s(a["id"]) as s:
        shifts.close_shift(s, cashier, ids["shift"], {"counted_cash": "200.000"})
        s.commit()
    sale, created = _create(a["id"], cashier, _offline(ids, [{"product_id": str(ids["tea"]), "quantity": 1, "unit_price": 8000}],
                                                        total=8000))
    assert created and sale.shift_id == ids["shift"]
    # The owner cannot push a sale into the cashier's shift.
    with _s(a["id"]) as s, pytest.raises(Invalid) as e:
        pos.create_sale(s, owner, _offline(ids, [{"product_id": str(ids["tea"]), "quantity": 1, "unit_price": 8000}], total=8000))
    assert e.value.errors == {"shift": "err.offline_shift"}


def test_flagged_sales_show_in_sales_page(client, shop):
    a, owner, cashier, ids = shop
    sale, _ = _create(a["id"], cashier, _offline(ids, [{"product_id": str(ids["tea"]), "quantity": 1, "unit_price": 7000}],
                                                 total=7000, ref="OFF-PST-20261218-101010-ABCD"))
    login_email(client, a["email"], a["password"])
    r = client.get("/sales")
    assert r.status_code == 200 and "/sales?flagged=1" in r.text
    r = client.get("/sales?flagged=1")
    assert sale.receipt_no in r.text
    r = client.get(f"/sales/{sale.id}")
    assert "OFF-PST-20261218-101010-ABCD" in r.text


def test_offline_sale_over_http(client, shop):
    a, owner, cashier, ids = shop
    login_pin(client, a["code"], "kasir1", "123456")
    body = _offline(ids, [{"product_id": str(ids["tea"]), "quantity": 1, "unit_price": 8000}], total=8000)
    h = {"X-CSRF-Token": csrf(client)}
    r1 = client.post("/pos/sales", json=body, headers=h)
    r2 = client.post("/pos/sales", json=body, headers=h)
    assert (r1.status_code, r2.status_code) == (201, 200) and r1.json()["receipt_no"] == r2.json()["receipt_no"]
    body = {**body, "id": str(uuid.uuid4()), "totals": {"total": 1}}
    r = client.post("/pos/sales", json=body, headers=h)
    assert r.status_code == 422 and "totals" in r.json()["errors"]


def test_service_worker_and_manifest(client, shop):
    a, owner, cashier, ids = shop
    r = client.get("/sw.js")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-cache"
    assert "__VERSION__" not in r.text and "__CORE__" not in r.text and "/static/js/pos.js?v=" in r.text
    m = client.get("/manifest.webmanifest").json()
    assert m["start_url"] == "/pos" and any(i["sizes"] == "512x512" for i in m["icons"])
    login_pin(client, a["code"], "kasir1", "123456")
    r = client.get("/pos")
    assert 'data-user="' + str(cashier.id) + '"' in r.text and 'rel="manifest"' in r.text and "outbox-badge" in r.text
