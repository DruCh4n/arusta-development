"""Phase 3: shifts, sales, payments, receipt numbers, stock ledger, void, receipts."""
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.actor import Actor, Forbidden, Invalid, NotFound
from app.db import SessionLocal, set_company
from app.services import branches, catalog, companies, pos, shifts, stock, users
from tests.conftest import login_email, login_pin, post
from tests.test_auth import _add_cashier, _owner_actor


def _s(cid):
    s = SessionLocal()
    set_company(s, cid)
    return s


def _cashier(cid, username="kasir1"):
    with _s(cid) as s:
        uid, = s.execute(text("select id from users where username = :u"), {"u": username}).one()
        bids = set(s.scalars(text("select branch_id from user_branches where user_id = :u"), {"u": uid}))
    return Actor(kind="user", id=uid, name="Kasir Satu", role="cashier", company_id=cid, branch_ids=bids)


@pytest.fixture
def shop(make_company):
    """A company with a cashier on an open shift, beans + milk + cup, a latte recipe and plain tea."""
    a = make_company()
    owner = _owner_actor(a["id"])
    _add_cashier(a["id"])
    with _s(a["id"]) as s:
        beans = catalog.create_product(s, owner, {"name": "Biji kopi", "price": "0", "unit": "gram", "tracks_stock": True, "min_stock": "100"})
        milk = catalog.create_product(s, owner, {"name": "Susu", "price": "0", "unit": "ml", "tracks_stock": True})
        water = catalog.create_product(s, owner, {"name": "Air botol", "price": "5000", "unit": "botol", "tracks_stock": True})
        latte = catalog.create_product(s, owner, {"name": "Latte", "price": "25000", "unit": "cup",
                                                  "component_ids": [str(beans.id), str(milk.id)], "quantities": ["18", "200"]})
        tea = catalog.create_product(s, owner, {"name": "Teh", "price": "8000", "unit": "cup"})
        branch = s.scalar(text("select id from branches"))
        s.commit()
        ids = dict(beans=beans.id, milk=milk.id, water=water.id, latte=latte.id, tea=tea.id, branch=branch)
    cashier = _cashier(a["id"])
    with _s(a["id"]) as s:
        sh = shifts.open_shift(s, cashier, {"branch_id": str(ids["branch"]), "opening_cash": "200.000"})
        s.commit()
        ids["shift"] = sh.id
    return a, owner, cashier, ids


def _sell(cid, actor, lines, method="cash", tendered=None, sale_id=None, **kw):
    payload = {"id": str(sale_id or uuid.uuid4()), "lines": lines, "payment": {"method": method, "tendered": tendered, **kw.pop("pay", {})}, **kw}
    with _s(cid) as s:
        sale, created = pos.create_sale(s, actor, payload)
        s.commit()
        return sale, created


def test_sale_reprices_numbers_and_posts_stock(shop):
    a, owner, cashier, ids = shop
    sale, created = _sell(a["id"], cashier, [
        {"product_id": str(ids["latte"]), "quantity": 2, "price": 1},           # client price ignored
        {"product_id": str(ids["water"]), "quantity": "1", "discount": "1000"},
    ], tendered="60.000")
    assert created and sale.subtotal == 54000 and sale.total == 54000 and sale.change_given == 6000
    assert sale.receipt_no.startswith("PST-") and sale.receipt_no.endswith("-0001")
    with _s(a["id"]) as s:
        bal = stock.balances(s, ids["branch"])
        assert bal[ids["beans"]] == Decimal("-36") and bal[ids["milk"]] == Decimal("-400") and bal[ids["water"]] == Decimal("-1")
        assert ids["latte"] not in bal and ids["tea"] not in bal
        pay = s.execute(text("select method, amount, tendered, shift_id from payments")).one()
        assert pay == ("cash", 54000, 60000, ids["shift"])
    second, _ = _sell(a["id"], cashier, [{"product_id": str(ids["tea"]), "quantity": 1}])
    assert second.receipt_no.endswith("-0002") and second.total == 8000


def test_same_sale_twice_is_stored_once(shop):
    a, owner, cashier, ids = shop
    sid = uuid.uuid4()
    one, c1 = _sell(a["id"], cashier, [{"product_id": str(ids["water"]), "quantity": 1}], sale_id=sid)
    two, c2 = _sell(a["id"], cashier, [{"product_id": str(ids["water"]), "quantity": 5}], sale_id=sid)
    assert c1 and not c2 and one.receipt_no == two.receipt_no and two.total == 5000
    with _s(a["id"]) as s:
        assert s.scalar(text("select count(*) from sales")) == 1
        assert stock.balances(s, ids["branch"])[ids["water"]] == Decimal("-1")


def test_branch_price_and_tax(shop):
    a, owner, cashier, ids = shop
    with _s(a["id"]) as s:
        catalog.save_branch_settings(s, owner, ids["tea"], {f"seen_{ids['branch']}": "1", f"avail_{ids['branch']}": "on",
                                                           f"price_{ids['branch']}": "7000"})
        companies.update_settings(s, owner, {"tax_mode": "exclusive", "tax_rate": "10", "tax_name": "PB1"})
        s.commit()
    sale, _ = _sell(a["id"], cashier, [{"product_id": str(ids["tea"]), "quantity": 3}], order_discount="1000")
    assert (sale.subtotal, sale.order_discount, sale.tax, sale.total) == (21000, 1000, 2000, 22000)
    assert sale.tax_name == "PB1" and sale.tax_rate == Decimal("10")
    with _s(a["id"]) as s:
        companies.update_settings(s, owner, {"tax_mode": "inclusive", "tax_rate": "11", "tax_name": "PPN"})
        s.commit()
    sale, _ = _sell(a["id"], cashier, [{"product_id": str(ids["water"]), "quantity": 2}])
    assert (sale.subtotal, sale.tax, sale.total) == (10000, 991, 10000)


def test_sale_validation(shop):
    a, owner, cashier, ids = shop

    def bad(lines, **kw):
        with pytest.raises(Invalid) as e:
            _sell(a["id"], cashier, lines, **kw)
        return e.value.errors

    tea = str(ids["tea"])
    assert bad([])["lines"] == "err.cart_empty"
    assert bad([{"product_id": "nope"}])["lines"] == "err.product"
    assert bad([{"product_id": str(uuid.uuid4())}])["line_0"] == "err.not_for_sale"
    assert bad([{"product_id": tea, "quantity": 0}])["line_0"] == "err.qty"
    assert bad([{"product_id": tea, "quantity": "0.0001"}])["line_0"] == "err.qty"
    assert bad([{"product_id": tea, "quantity": 1, "discount": 9000}])["line_0"] == "err.discount_too_big"
    assert bad([{"product_id": tea, "quantity": 1}], order_discount=9000)["order_discount"] == "err.discount_too_big"
    assert bad([{"product_id": tea, "quantity": 1}], tendered=5000)["tendered"] == "err.not_enough_cash"
    assert bad([{"product_id": tea, "quantity": 1}], method="bitcoin")["payment"] == "err.pay_method"
    assert bad([{"product_id": tea, "quantity": 1}], method="transfer")["reference"] == "err.reference_needed"
    sale, _ = _sell(a["id"], cashier, [{"product_id": tea, "quantity": 1}], method="card", pay={"reference": "1234"})
    assert sale.change_given == 0
    # not on sale in this branch
    with _s(a["id"]) as s:
        catalog.save_branch_settings(s, owner, ids["tea"], {f"seen_{ids['branch']}": "1"})
        s.commit()
    assert bad([{"product_id": tea, "quantity": 1}])["line_0"] == "err.not_for_sale"
    with _s(a["id"]) as s:
        assert s.scalar(text("select count(*) from stock_movements")) == 0  # failed sales leave no trace


def test_shift_rules(shop):
    a, owner, cashier, ids = shop
    with _s(a["id"]) as s, pytest.raises(Invalid):
        shifts.open_shift(s, cashier, {"branch_id": str(ids["branch"]), "opening_cash": "0"})  # already open
    with _s(a["id"]) as s:  # owner without a shift cannot sell
        with pytest.raises(Invalid) as e:
            pos.create_sale(s, owner, {"id": str(uuid.uuid4()), "lines": [{"product_id": str(ids["tea"])}], "payment": {"method": "cash"}})
        assert e.value.errors == {"shift": "err.no_shift"}
    _sell(a["id"], cashier, [{"product_id": str(ids["tea"]), "quantity": 2}], tendered="20000")      # cash 16.000
    _sell(a["id"], cashier, [{"product_id": str(ids["water"]), "quantity": 1}], method="qris")      # qris 5.000
    v, _ = _sell(a["id"], cashier, [{"product_id": str(ids["tea"]), "quantity": 1}])                # cash 8.000, voided
    with _s(a["id"]) as s:
        pos.void_sale(s, owner, v.id, "Salah input")
        s.commit()
        sm = shifts.summary(s, s.get(shifts.Shift, ids["shift"]))
        assert sm.expected == {"cash": 16000, "qris": 5000, "transfer": 0, "card": 0}
        assert (sm.expected_cash, sm.sales, sm.voids) == (216000, 2, 1)
        sh = shifts.close_shift(s, cashier, ids["shift"], {"counted_cash": "215.000", "close_note": "kurang 1rb"})
        s.commit()
        assert (sh.expected_cash, sh.counted_cash) == (216000, 215000)
        with pytest.raises(Invalid):
            shifts.close_shift(s, cashier, ids["shift"], {"counted_cash": "1"})
    with pytest.raises(Invalid) as e:  # shift closed: no more sales
        _sell(a["id"], cashier, [{"product_id": str(ids["tea"]), "quantity": 1}])
    assert e.value.errors == {"shift": "err.no_shift"}


def test_void_rules(shop):
    a, owner, cashier, ids = shop
    sale, _ = _sell(a["id"], cashier, [{"product_id": str(ids["latte"]), "quantity": 1}])
    with _s(a["id"]) as s:
        with pytest.raises(Forbidden):
            pos.void_sale(s, cashier, sale.id, "Batal")
        with pytest.raises(Invalid):
            pos.void_sale(s, owner, sale.id, "x")
        pos.void_sale(s, owner, sale.id, "Pelanggan batal")
        s.commit()
        bal = stock.balances(s, ids["branch"])
        assert bal[ids["beans"]] == 0 and bal[ids["milk"]] == 0
        kinds = list(s.scalars(text("select kind from stock_movements order by id")))
        assert kinds == ["sale", "sale", "void", "void"]
        assert s.scalar(text("select count(*) from audit_log where entity = 'sale' and action = 'void'")) == 1
        with pytest.raises(Invalid):
            pos.void_sale(s, owner, sale.id, "Lagi")
    # manager of another branch cannot see or void it
    with _s(a["id"]) as s:
        other = branches.create(s, owner, {"name": "Dua", "code": "DUA"}).id
        mid = users.create(s, owner, {"name": "Mira", "role": "manager", "email": f"m-{a['code']}@example.test",
                                      "password": "manager123", "branch_ids": [str(other)]}).id
        s.commit()
        mgr = Actor(kind="user", id=mid, name="Mira", role="manager", company_id=a["id"], branch_ids={other})
        with pytest.raises(NotFound):
            pos.void_sale(s, mgr, sale.id, "Coba")


def test_ledger_is_append_only_for_the_app(shop):
    a, owner, cashier, ids = shop
    _sell(a["id"], cashier, [{"product_id": str(ids["water"]), "quantity": 1}])
    with _s(a["id"]) as s:
        for sql in ("update stock_balances set quantity = 99", "delete from stock_balances",
                    "update stock_movements set quantity = 99", "delete from stock_movements",
                    "update sale_lines set total = 1", "delete from payments", "delete from sales"):
            with pytest.raises(Exception, match="permission denied|append-only"):
                with s.begin_nested():
                    s.execute(text(sql))


def test_pos_tables_are_isolated(shop, make_company):
    a, owner, cashier, ids = shop
    sale, _ = _sell(a["id"], cashier, [{"product_id": str(ids["latte"]), "quantity": 1}])
    b = make_company()
    with _s(b["id"]) as s:
        for t in ("shifts", "sales", "sale_lines", "payments", "stock_movements", "stock_balances", "receipt_counters", "company_images"):
            assert s.scalar(text(f"select count(*) from {t}")) == 0, t
        with pytest.raises(NotFound):
            pos.get_sale(s, _owner_actor(b["id"]), sale.id)
        with pytest.raises(Exception):
            s.execute(text("select next_receipt_number(:b, now())"), {"b": ids["branch"]})
    # B's cashier sending A's sale id gets an error, never A's sale
    _add_cashier(b["id"], "kasirb")
    cb = _cashier(b["id"], "kasirb")
    with _s(b["id"]) as s:
        shifts.open_shift(s, cb, {"branch_id": str(next(iter(cb.branch_ids))), "opening_cash": "0"})
        s.commit()
    with _s(b["id"]) as s:
        tea_b = catalog.create_product(s, _owner_actor(b["id"]), {"name": "Teh B", "price": "1000"}).id
        s.commit()
    with pytest.raises(Invalid) as e:
        _sell(b["id"], cb, [{"product_id": str(tea_b), "quantity": 1}], sale_id=sale.id)
    assert e.value.errors == {"id": "err.sale_id"}


def test_support_admin_cannot_sell(shop):
    a, owner, cashier, ids = shop
    admin = Actor(kind="admin", id=uuid.uuid4(), name="Admin", role="platform_admin", company_id=a["id"])
    with _s(a["id"]) as s:
        with pytest.raises(Forbidden):
            shifts.open_shift(s, admin, {"branch_id": str(ids["branch"]), "opening_cash": "0"})
        with pytest.raises(Forbidden):
            pos.create_sale(s, admin, {"id": str(uuid.uuid4()), "lines": [], "payment": {}})


def test_low_stock_flags(shop):
    a, owner, cashier, ids = shop
    with _s(a["id"]) as s:
        low = stock.low_stock(s, ids["branch"])
        assert ids["beans"] in low and ids["latte"] in low and ids["tea"] not in low
        items = {i.name: i for i in pos.pos_items(s, cashier, ids["branch"])}
        assert items["Latte"].low and not items["Teh"].low and "Biji kopi" not in items
