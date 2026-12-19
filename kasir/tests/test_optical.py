"""Phase 9: optical module — customers, append-only prescriptions, glasses orders with a deposit + balance."""
import re
import uuid
from datetime import timedelta
from urllib.parse import unquote

import pytest
from sqlalchemy import text

from app.actor import Actor, Forbidden, Invalid, NotFound
from app.services import catalog, optical, shifts, stock
from tests.conftest import ids_in, login_email, login_pin, post
from tests.test_auth import _add_cashier, _owner_actor
from tests.test_pos import _cashier, _s


@pytest.fixture
def optik(make_company):
    """An optical company: a cashier on an open shift, a frame, a lens and a package (frame + 2 lenses)."""
    a = make_company(business_type="optical")
    owner = _owner_actor(a["id"])
    _add_cashier(a["id"])
    with _s(a["id"]) as s:
        frame = catalog.create_product(s, owner, {"name": "Frame Titan", "price": "500.000", "unit": "pcs", "tracks_stock": True})
        lens = catalog.create_product(s, owner, {"name": "Lensa 1.56", "price": "150.000", "unit": "pcs", "tracks_stock": True})
        pkg = catalog.create_product(s, owner, {"name": "Paket Hemat", "price": "700.000", "unit": "pcs",
                                                "component_ids": [str(frame.id), str(lens.id)], "quantities": ["1", "2"]})
        branch = s.scalar(text("select id from branches"))
        s.commit()
        ids = dict(frame=frame.id, lens=lens.id, pkg=pkg.id, branch=branch)
    cashier = _cashier(a["id"])
    with _s(a["id"]) as s:
        ids["shift"] = shifts.open_shift(s, cashier, {"branch_id": str(ids["branch"]), "opening_cash": "0"}).id
        c = optical.create_customer(s, cashier, {"name": "Rina Wati", "phone": "0812-3456-7890", "birth_date": "1990-05-01"})
        rx = optical.create_prescription(s, cashier, c.id, {
            "od_sph": "-1.25", "od_cyl": "-0.50", "od_axis": "180", "os_sph": "-1,00", "pd": "62.5",
            "source": "exam", "examiner": "dr. Sinta"})
        s.commit()
        ids["customer"], ids["rx"] = c.id, rx.id
    return a, owner, cashier, ids


def _order(cid, actor, ids, lines=None, dp="200000", method="cash", **kw):
    data = {"id": str(uuid.uuid4()), "customer_id": str(ids["customer"]), "prescription_id": str(ids["rx"]),
            "lines": lines or [{"product_id": str(ids["pkg"]), "quantity": 1}],
            "payment": {"method": method, "amount": dp, **kw.pop("pay", {})}, **kw}
    with _s(cid) as s:
        o = optical.create_order(s, actor, data)
        s.commit()
        return o


def test_module_is_off_unless_switched_on(make_company):
    a = make_company()
    with _s(a["id"]) as s:
        with pytest.raises(NotFound):
            optical.search_customers(s, _owner_actor(a["id"]))
        with pytest.raises(NotFound):
            optical.create_customer(s, _owner_actor(a["id"]), {"name": "X Y", "phone": "08123456789"})
        assert optical.status_counts(s, _owner_actor(a["id"])) is None


def test_customer_rules(optik):
    a, owner, cashier, ids = optik
    with _s(a["id"]) as s:
        c = optical.get_customer(s, cashier, ids["customer"])
        assert c.phone == "081234567890"
        with pytest.raises(Invalid) as e:
            optical.create_customer(s, cashier, {"name": "Lain", "phone": "081234567890"})
        assert e.value.errors == {"phone": "err.phone_taken"}
        with pytest.raises(Invalid) as e:
            optical.create_customer(s, cashier, {"name": "A", "phone": "12ab", "birth_date": "2999-01-01"})
        assert set(e.value.errors) == {"name", "phone", "birth_date"}
        assert [x.name for x in optical.search_customers(s, cashier, "3456")] == ["Rina Wati"]
        assert [x.name for x in optical.search_customers(s, cashier, "rina")] == ["Rina Wati"]
        assert optical.search_customers(s, cashier, "zzz") == []


def test_prescription_validation_and_append_only(optik):
    a, owner, cashier, ids = optik
    with _s(a["id"]) as s:
        bad = {"od_sph": "-1.30", "od_cyl": "-0.75", "os_axis": "190", "pd": "62.3", "source": "exam", "examiner": ""}
        with pytest.raises(Invalid) as e:
            optical.create_prescription(s, cashier, ids["customer"], bad)
        assert e.value.errors == {"od_sph": "err.rx_step", "od_axis": "err.rx_axis_needed", "os_axis": "err.rx_axis",
                                  "pd": "err.rx_pd", "examiner": "err.examiner"}
        with pytest.raises(Invalid) as e:
            optical.create_prescription(s, cashier, ids["customer"], {"source": "external"})
        assert e.value.errors == {"od_sph": "err.rx_empty"}
        rx = optical.create_prescription(s, cashier, ids["customer"], {"os_sph": "+2.00", "os_add": "1.50", "source": "external"})
        s.commit()
        assert [r.id for r, _ in optical.prescriptions(s, cashier, ids["customer"])] == [rx.id, ids["rx"]]
        assert optical.fmt_power(rx.os_sph) == "+2.00"
        for sql in ("update prescriptions set od_sph = 0", "delete from prescriptions"):
            with pytest.raises(Exception, match="append-only|permission denied"):
                with s.begin_nested():
                    s.execute(text(sql))
        # the database refuses a bad step even without the app's checks
        with pytest.raises(Exception, match="check"):
            with s.begin_nested():
                s.execute(text("insert into prescriptions (company_id, customer_id, od_sph, source, created_by) "
                               "values (app.current_company_id(), :c, -1.1, 'external', :u)"),
                          {"c": ids["customer"], "u": cashier.id})


def test_order_deposit_balance_across_shifts_and_pickup(optik):
    a, owner, cashier, ids = optik
    o = _order(a["id"], cashier, ids, dp="200.000", pay={"tendered": "250.000"},
               promised_date=(optical.today() + timedelta(days=3)).isoformat(), notes="Lensa anti radiasi")
    with _s(a["id"]) as s:
        v = optical.view(s, cashier, o.id)
        assert (v.sale.total, v.sale.paid, v.sale.balance, v.sale.change_given) == (700000, 200000, 500000, 50000)
        assert v.order.status == "ordered" and v.order.prescription_id == ids["rx"]
        assert [(ln.name, [p[0] for p in ln.parts]) for ln in v.lines] == [("Paket Hemat", ["Frame Titan", "Lensa 1.56"])]
        bal = stock.balances(s, ids["branch"])
        assert bal[ids["frame"]] == -1 and bal[ids["lens"]] == -2
        # cannot be picked up while money is owed
        with pytest.raises(Invalid) as e:
            optical.set_status(s, cashier, o.id, "picked_up")
        assert e.value.errors == {"status": "err.balance_open"}
        optical.set_status(s, cashier, o.id, "in_progress")
        optical.set_status(s, cashier, o.id, "ready")
        with pytest.raises(Invalid):
            optical.set_status(s, cashier, o.id, "in_progress")  # only forward
        s.commit()
    # the cashier closes the shift; the balance is paid in a new shift
    with _s(a["id"]) as s:
        shifts.close_shift(s, cashier, ids["shift"], {"counted_cash": "200.000"})
        s.commit()
        assert shifts.summary(s, s.get(shifts.Shift, ids["shift"])).expected["cash"] == 200000
    with _s(a["id"]) as s:
        with pytest.raises(Invalid) as e:
            optical.pay(s, cashier, o.id, {"method": "cash", "amount": "500000"})
        assert e.value.errors == {"shift": "err.no_shift"}
        new_shift = shifts.open_shift(s, cashier, {"branch_id": str(ids["branch"]), "opening_cash": "0"})
        with pytest.raises(Invalid) as e:
            optical.pay(s, cashier, o.id, {"method": "cash", "amount": "600000"})
        assert e.value.errors == {"amount": "err.pay_amount"}
        with pytest.raises(Invalid) as e:
            optical.pay(s, cashier, o.id, {"method": "transfer", "amount": "100000"})
        assert e.value.errors == {"reference": "err.reference_needed"}
        optical.pay(s, cashier, o.id, {"method": "qris", "amount": "100.000"})
        optical.pay(s, cashier, o.id, {"method": "cash", "amount": "", "tendered": "400000"})  # empty = all that is left
        s.commit()
        v = optical.view(s, cashier, o.id)
        assert (v.sale.paid, v.sale.balance) == (700000, 0)
        assert [(p.method, p.amount, p.shift_id) for p in v.sale.payments] == [
            ("cash", 200000, ids["shift"]), ("qris", 100000, new_shift.id), ("cash", 400000, new_shift.id)]
        assert shifts.summary(s, new_shift).expected == {"cash": 400000, "qris": 100000, "transfer": 0, "card": 0}
        with pytest.raises(Invalid):
            optical.pay(s, cashier, o.id, {"method": "cash", "amount": "1"})
        optical.set_status(s, cashier, o.id, "picked_up")
        s.commit()
        assert optical.get_order(s, cashier, o.id).picked_up_at is not None
        with pytest.raises(Invalid):
            optical.cancel_order(s, owner, o.id, "Terlambat")  # closed


def test_order_validation(optik):
    a, owner, cashier, ids = optik
    with pytest.raises(Invalid) as e:
        _order(a["id"], cashier, ids, dp="800000")
    assert e.value.errors == {"amount": "err.dp_too_big"}
    with pytest.raises(Invalid) as e:
        _order(a["id"], cashier, ids, promised_date="2000-01-01")
    assert e.value.errors == {"promised_date": "err.promised_date"}
    with _s(a["id"]) as s:
        other = optical.create_customer(s, cashier, {"name": "Budi", "phone": "081111111111"})
        s.commit()
    with pytest.raises(Invalid) as e:
        _order(a["id"], cashier, {**ids, "customer": other.id})  # Rina's prescription on Budi's order
    assert e.value.errors == {"prescription_id": "err.prescription"}
    # a zero down payment needs no payment method; the same id twice is stored once
    sid = str(uuid.uuid4())
    data = {"id": sid, "customer_id": str(ids["customer"]), "lines": [{"product_id": str(ids["frame"]), "quantity": 1}],
            "payment": {"amount": "0"}}
    with _s(a["id"]) as s:
        o1 = optical.create_order(s, cashier, data)
        o2 = optical.create_order(s, cashier, data)
        s.commit()
        assert o1.id == o2.id and o1.prescription_id is None
        assert optical.view(s, cashier, o1.id).sale.balance == 500000
        assert s.scalar(text("select count(*) from payments where sale_id = :i"), {"i": sid}) == 0


def test_cancel_returns_stock_and_needs_a_manager(optik):
    a, owner, cashier, ids = optik
    o = _order(a["id"], cashier, ids)
    with _s(a["id"]) as s:
        with pytest.raises(Forbidden):
            optical.cancel_order(s, cashier, o.id, "Batal")
        with pytest.raises(Invalid):
            optical.cancel_order(s, owner, o.id, "x")
        optical.cancel_order(s, owner, o.id, "Pelanggan batal")
        s.commit()
        v = optical.view(s, owner, o.id)
        assert v.order.status == "cancelled" and v.sale.status == "void"
        bal = stock.balances(s, ids["branch"])
        assert bal[ids["frame"]] == 0 and bal[ids["lens"]] == 0
        with pytest.raises(Invalid):
            optical.set_status(s, cashier, o.id, "ready")
        # the database also refuses to reopen a closed order
        with pytest.raises(Exception, match="closed"):
            with s.begin_nested():
                s.execute(text("update optical_orders set status = 'ready', cancelled_at = null, cancel_reason = null"))


def test_board_counts_overdue_and_whatsapp(optik):
    a, owner, cashier, ids = optik
    late = _order(a["id"], cashier, ids, promised_date=optical.today().isoformat())
    _order(a["id"], cashier, ids)
    with _s(a["id"]) as s:  # make the first one late (the app only accepts today or later)
        s.execute(text("update optical_orders set promised_date = current_date - 2 where id = :i"), {"i": late.id})
        s.commit()
        rows, counts = optical.board(s, cashier)
        assert counts["ordered"] == 2 and counts["late"] == 1 and counts["open"] == 2
        assert [r.overdue for r in rows] == [True, False]  # late (earliest promise) first
        assert [r.order.id for r in optical.board(s, cashier, status="late")[0]] == [late.id]
        assert optical.board(s, cashier, status="ready")[0] == []
        assert len(optical.board(s, cashier, q="Rina")[0]) == 2
        assert optical.status_counts(s, owner)["late"] == 1
        v = optical.view(s, cashier, late.id)
        assert v.overdue
        assert v.wa_url.startswith("https://wa.me/6281234567890?text=")
        msg = unquote(v.wa_url.split("text=")[1])
        assert "Rina Wati" in msg and v.sale.receipt_no in msg and "Rp 500.000" in msg
    assert optical.wa_number("+62 812-3456-7890") == "6281234567890"
    assert optical.wa_number("628123456789") == "628123456789"


def test_optical_tables_are_isolated(optik, make_company):
    a, owner, cashier, ids = optik
    o = _order(a["id"], cashier, ids)
    b = make_company(business_type="optical")
    ob = _owner_actor(b["id"])
    with _s(b["id"]) as s:
        for t in ("customers", "prescriptions", "optical_orders"):
            assert s.scalar(text(f"select count(*) from {t}")) == 0, t
        with pytest.raises(NotFound):
            optical.get_order(s, ob, o.id)
        with pytest.raises(NotFound):
            optical.get_customer(s, ob, ids["customer"])
        with pytest.raises(NotFound):
            optical.create_prescription(s, ob, ids["customer"], {"od_sph": "-1", "source": "external"})
        # same phone is fine in another company
        optical.create_customer(s, ob, {"name": "Rina Lain", "phone": "081234567890"})
        s.commit()
    # a manager of another branch does not see the order
    from app.services import branches, users

    with _s(a["id"]) as s:
        other = branches.create(s, owner, {"name": "Dua", "code": "DUA"}).id
        mid = users.create(s, owner, {"name": "Mira", "role": "manager", "email": f"m-{a['code']}@example.test",
                                      "password": "manager123", "branch_ids": [str(other)]}).id
        s.commit()
        mgr = Actor(kind="user", id=mid, name="Mira", role="manager", company_id=a["id"], branch_ids={other})
        with pytest.raises(NotFound):
            optical.get_order(s, mgr, o.id)
        assert optical.board(s, mgr)[0] == []


# ── Pages ────────────────────────────────────────────────────────────────
def test_pages_are_hidden_when_the_module_is_off(client, make_company):
    a = make_company()
    login_email(client, a["email"], a["password"])
    assert 'href="/orders"' not in client.get("/dashboard").text
    for url in ("/orders", "/customers", "/customers/new", "/orders/new"):
        assert client.get(url).status_code == 404, url


def test_full_flow_in_the_browser(client, optik):
    a, owner, cashier, ids = optik
    login_pin(client, a["code"], "kasir1", "123456")
    dash = client.get("/dashboard").text
    assert 'href="/orders"' in dash and 'href="/customers"' in dash and "/orders?status=late" in dash
    # new customer → straight to a new prescription
    r = post(client, "/customers/new", {"name": "Joko", "phone": "0813 9999 0000", "then": "rx"})
    assert r.status_code == 303 and r.headers["location"].endswith("/rx/new")
    cid = r.headers["location"].split("/")[2]
    r = post(client, f"/customers/{cid}/rx/new", {"od_sph": "-2.30", "source": "exam"})
    assert r.status_code == 422 and "kelipatan 0,25" in r.text
    r = post(client, f"/customers/{cid}/rx/new", {"od_sph": "-2.25", "os_sph": "-2", "pd": "64", "source": "external"})
    assert r.status_code == 303
    page = client.get(f"/customers/{cid}").text
    assert "-2.25" in page and "-2.00" in page and "64" in page
    # the order form: pick customer, then the products of the shift's branch
    assert "Joko" in client.get("/orders/new?q=joko").text
    form = client.get(f"/orders/new?customer={cid}").text
    rx_id = re.search(r'name="prescription_id" value="([0-9a-f-]{36})"[^>]*checked', form).group(1)
    assert "Paket Hemat" in form and 'id="order-data"' in form
    sale_id = str(uuid.uuid4())
    data = {"id": sale_id, "customer_id": cid, "prescription_id": rx_id, "product_ids": [str(ids["frame"]), str(ids["lens"])],
            "quantities": ["1", "2"], "amount": "300.000", "method": "cash", "tendered": "", "notes": "Anti radiasi",
            "promised_date": optical.today().isoformat()}
    r = post(client, "/orders/new", {**data, "amount": "900.000"})
    assert r.status_code == 422 and "Uang muka lebih besar" in r.text
    r = post(client, "/orders/new", data)
    assert r.status_code == 303
    oid = r.headers["location"].split("/")[2]
    assert post(client, "/orders/new", data).headers["location"] == f"/orders/{oid}"  # double click: same order
    page = client.get(f"/orders/{oid}").text
    assert "Rp 500.000" in page and "Anti radiasi" in page and "wa.me" not in page
    # cashiers cannot cancel
    assert "/cancel" not in page
    assert post(client, f"/orders/{oid}/cancel", {"reason": "Coba"}).status_code == 403
    r = post(client, f"/orders/{oid}/status", {"status": "picked_up"})
    assert r.status_code == 422
    assert post(client, f"/orders/{oid}/status", {"status": "ready"}).status_code == 303
    page = client.get(f"/orders/{oid}").text
    assert "https://wa.me/6281399990000?text=" in page
    r = post(client, f"/orders/{oid}/pay", {"amount": "500.000", "method": "cash", "tendered": "600.000"})
    assert r.status_code == 303
    assert post(client, f"/orders/{oid}/status", {"status": "picked_up"}).status_code == 303
    sheet = client.get(f"/orders/{oid}/sheet").text
    assert "A5" in sheet and "Frame Titan" in sheet and "-2.25" in sheet and "data-qr=" in sheet and "Kasir Satu" in sheet
    board = client.get("/orders?status=picked_up").text
    assert oid in board and "Joko" in board
    # the receipt of the sale is reachable from the order
    assert client.get(f"/sales/{sale_id}/receipt").status_code == 200


def test_package_sheet_and_board_pages_have_no_n_plus_1(client, optik):
    a, owner, cashier, ids = optik
    first = [_order(a["id"], cashier, ids) for _ in range(2)][0]
    login_email(client, a["email"], a["password"])

    def count(url):
        r = client.get(url)
        assert r.status_code == 200, url
        return int(r.headers["X-Query-Count"])

    urls = ("/orders", "/orders?status=all", "/customers", f"/customers/{ids['customer']}", "/dashboard")
    few = {u: count(u) for u in urls}
    for _ in range(12):
        _order(a["id"], cashier, ids)
    with _s(a["id"]) as s:
        for i in range(10):
            optical.create_customer(s, cashier, {"name": f"Pelanggan {i}", "phone": f"0812000000{i:02d}"})
        s.commit()
    for u, n in few.items():
        assert count(u) == n, f"{u}: query count grew (N+1)"
    sheet = client.get(f"/orders/{first.id}/sheet").text
    assert "Paket Hemat" in sheet and "Frame Titan" in sheet and "Lensa 1.56" in sheet  # the package is expanded


def test_other_company_gets_404_on_pages(client, optik, make_company):
    a, owner, cashier, ids = optik
    o = _order(a["id"], cashier, ids)
    b = make_company(business_type="optical")
    login_email(client, b["email"], b["password"])
    for url in (f"/orders/{o.id}", f"/orders/{o.id}/sheet", f"/customers/{ids['customer']}",
                f"/customers/{ids['customer']}/rx/new"):
        assert client.get(url).status_code == 404, url
    assert post(client, f"/orders/{o.id}/status", {"status": "ready"}).status_code == 404
    assert post(client, f"/orders/{o.id}/cancel", {"reason": "Coba saja"}).status_code == 404
    assert str(o.id) not in client.get("/orders?status=all").text
