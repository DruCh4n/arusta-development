"""Phase 4: stock documents (receive, transfer, waste, count), on hand, movements, dashboard low stock."""
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.actor import Actor, Forbidden, Invalid, NotFound
from app.db import SessionLocal, set_company
from app.services import branches, catalog, stock, stockdocs, users
from tests.conftest import login_email, post
from tests.test_auth import _add_cashier, _owner_actor


def _s(cid):
    s = SessionLocal()
    set_company(s, cid)
    return s


@pytest.fixture
def store(make_company):
    a = make_company()
    owner = _owner_actor(a["id"])
    with _s(a["id"]) as s:
        main = s.scalar(text("select id from branches"))
        two = branches.create(s, owner, {"name": "Cabang Dua", "code": "DUA"}).id
        beans = catalog.create_product(s, owner, {"name": "Biji kopi", "price": "0", "unit": "gram", "tracks_stock": True, "min_stock": "500"}).id
        milk = catalog.create_product(s, owner, {"name": "Susu", "price": "0", "unit": "ml", "tracks_stock": True, "min_stock": "1000"}).id
        tea = catalog.create_product(s, owner, {"name": "Teh", "price": "8000"}).id
        mid = users.create(s, owner, {"name": "Mira", "role": "manager", "email": f"m-{a['code']}@example.test",
                                      "password": "manager123", "branch_ids": [str(main)]}).id
        s.commit()
    mgr = Actor(kind="user", id=mid, name="Mira", role="manager", company_id=a["id"], branch_ids={main})
    return a, owner, mgr, dict(main=main, two=two, beans=beans, milk=milk, tea=tea)


def _doc(cid, actor, kind, **data):
    with _s(cid) as s:
        d = stockdocs.create(s, actor, kind, data)
        s.commit()
        return d


def _bal(cid, branch):
    with _s(cid) as s:
        return stock.balances(s, branch)


def test_receive_transfer_waste_count(store):
    a, owner, mgr, ids = store
    cid, main, two = a["id"], ids["main"], ids["two"]
    r = _doc(cid, owner, "receive", branch_id=str(main), supplier="PT Kopi", product_ids=[str(ids["beans"]), str(ids["milk"])],
             quantities=["1000", "5.000,5".replace(".", "")], unit_costs=["150", ""])
    assert r.number.startswith("RCV-PST-") and r.number.endswith("-01")
    assert _bal(cid, main) == {ids["beans"]: Decimal("1000"), ids["milk"]: Decimal("5000.5")}
    assert [ln.unit_cost for ln in r.lines] == [150, None]
    t = _doc(cid, owner, "transfer", branch_id=str(main), to_branch_id=str(two), product_ids=str(ids["beans"]), quantities="250")
    assert t.number.startswith("TRF-PST-")
    assert _bal(cid, main)[ids["beans"]] == 750 and _bal(cid, two)[ids["beans"]] == 250
    _doc(cid, owner, "waste", branch_id=str(main), reason="Tumpah", product_ids=[str(ids["milk"])], quantities=["0.5"])
    assert _bal(cid, main)[ids["milk"]] == 5000
    c = _doc(cid, owner, "count", branch_id=str(main), product_ids=[str(ids["beans"]), str(ids["milk"])], counted=["700", ""])
    assert [(ln.system_qty, ln.counted_qty, ln.difference) for ln in c.lines] == [(750, 700, -50)]
    assert _bal(cid, main) == {ids["beans"]: 700, ids["milk"]: 5000}
    # a count that matches the system writes no movement
    _doc(cid, owner, "count", branch_id=str(main), product_ids=[str(ids["beans"])], counted=["700"])
    with _s(cid) as s:
        kinds = list(s.scalars(text("select kind from stock_movements order by id")))
        assert kinds == ["receive", "receive", "transfer_out", "transfer_in", "waste", "adjust"]
        assert s.scalar(text("select count(*) from audit_log where entity = 'stock_document'")) == 5
        # documents can't be edited or deleted by the app
        for sql in ("update stock_documents set note = 'x'", "delete from stock_document_lines"):
            with pytest.raises(Exception, match="permission denied"):
                with s.begin_nested():
                    s.execute(text(sql))


def test_document_validation(store):
    a, owner, mgr, ids = store
    cid, main = a["id"], str(ids["main"])

    def bad(kind, **data):
        with pytest.raises(Invalid) as e:
            _doc(cid, owner, kind, **data)
        return e.value.errors

    assert bad("receive", branch_id=main, product_ids=[], quantities=[])["lines"] == "err.doc_empty"
    assert bad("receive", branch_id=main, product_ids=[str(ids["tea"])], quantities=["1"])["lines"] == "err.stock_product"
    assert bad("receive", branch_id=main, product_ids=[str(ids["beans"])], quantities=["0"])["lines"] == "err.qty"
    assert bad("receive", branch_id=main, product_ids=[str(ids["beans"])], quantities=["1.2345"])["lines"] == "err.qty"
    assert bad("receive", branch_id=main, product_ids=[str(ids["beans"])] * 2, quantities=["1", "2"])["lines"] == "err.recipe_duplicate"
    assert bad("transfer", branch_id=main, to_branch_id=main, product_ids=[str(ids["beans"])], quantities=["1"])["to_branch_id"] == "err.same_branch"
    assert bad("waste", branch_id=main, reason="", product_ids=[str(ids["beans"])], quantities=["1"])["reason"] == "err.waste_reason"
    assert bad("count", branch_id=main, product_ids=[str(ids["beans"])], counted=[""])["lines"] == "err.doc_empty"
    assert bad("count", branch_id=main, product_ids=[str(ids["beans"])], counted=["-1"])["lines"] == "err.qty"
    with _s(cid) as s:
        assert s.scalar(text("select count(*) from stock_documents")) == 0
        assert s.scalar(text("select count(*) from stock_movements")) == 0


def test_roles_and_branch_scope(store):
    a, owner, mgr, ids = store
    cid = a["id"]
    _add_cashier(cid)
    with _s(cid) as s:
        uid = s.scalar(text("select id from users where username = 'kasir1'"))
    cashier = Actor(kind="user", id=uid, name="K", role="cashier", company_id=cid, branch_ids={ids["main"]})
    with pytest.raises(Forbidden):
        _doc(cid, cashier, "receive", branch_id=str(ids["main"]), product_ids=[str(ids["beans"])], quantities=["1"])
    with pytest.raises(Invalid) as e:  # manager: not their branch
        _doc(cid, mgr, "receive", branch_id=str(ids["two"]), product_ids=[str(ids["beans"])], quantities=["1"])
    assert e.value.errors["branch_id"] == "err.branches"
    # manager may send from their branch to another one
    t = _doc(cid, mgr, "transfer", branch_id=str(ids["main"]), to_branch_id=str(ids["two"]), product_ids=[str(ids["beans"])], quantities=["1"])
    with _s(cid) as s:
        assert stockdocs.get(s, mgr, t.id)
        other = _doc(cid, owner, "receive", branch_id=str(ids["two"]), product_ids=[str(ids["beans"])], quantities=["1"])
        with pytest.raises(NotFound):
            stockdocs.get(s, mgr, other.id)
        assert {d.id for d, _ in stockdocs.browse(s, mgr)} == {t.id}
        with pytest.raises(NotFound):
            stockdocs.on_hand(s, mgr, ids["two"])
    admin = Actor(kind="admin", id=uid, name="A", role="platform_admin", company_id=cid)
    with pytest.raises(Forbidden):
        _doc(cid, admin, "receive", branch_id=str(ids["main"]), product_ids=[str(ids["beans"])], quantities=["1"])


def test_on_hand_low_and_dashboard(client, store):
    a, owner, mgr, ids = store
    cid = a["id"]
    _doc(cid, owner, "receive", branch_id=str(ids["main"]), product_ids=[str(ids["beans"]), str(ids["milk"])], quantities=["2000", "10"])
    with _s(cid) as s:
        rows = {r.product.name: r for r in stockdocs.on_hand(s, owner, ids["main"])}
        assert not rows["Biji kopi"].low and rows["Susu"].low and "Teh" not in rows
        low = {(p.name, b.code) for p, b, _ in stockdocs.low_everywhere(s, owner)}
        assert low == {("Susu", "PST"), ("Biji kopi", "DUA"), ("Susu", "DUA")}
        assert {(p.name, b.code) for p, b, _ in stockdocs.low_everywhere(s, mgr)} == {("Susu", "PST")}
    login_email(client, a["email"], a["password"])
    dash = client.get("/dashboard").text
    assert "Stok menipis" in dash and "Susu" in dash and "Cabang Dua" in dash
    page = client.get(f"/stock?branch={ids['main']}").text
    assert "2000 gram" in page and "Stok tipis" in page
    assert "Biji kopi" not in client.get(f"/stock?branch={ids['main']}&low=1").text


def test_stock_pages_over_http(client, store, make_company):
    a, owner, mgr, ids = store
    login_email(client, a["email"], a["password"])
    for kind in stockdocs.KINDS:
        assert client.get(f"/stock/docs/new?kind={kind}").status_code == 200
    assert client.get("/stock/docs/new?kind=steal").status_code == 404
    r = post(client, "/stock/docs/new?kind=receive", {"branch_id": str(ids["main"]), "supplier": "Toko Susu",
                                                      "product_ids": str(ids["milk"]), "quantities": "1500", "unit_costs": "20"})
    assert r.status_code == 303
    doc_url = r.headers["location"]
    detail = client.get(doc_url).text
    assert "Toko Susu" in detail and "1500 ml" in detail and "Rp 20" in detail
    r = post(client, "/stock/docs/new?kind=waste", {"branch_id": str(ids["main"]), "product_ids": str(ids["milk"]), "quantities": "1"})
    assert r.status_code == 422 and "alasan" in r.text.lower()
    moves = client.get(f"/stock/movements?branch={ids['main']}&product={ids['milk']}").text
    assert "+1500 ml" in moves and "RCV-PST-" in moves
    assert "RCV-PST-" in client.get("/stock/docs").text
    # another company sees none of it
    b = make_company()
    client.cookies.clear()
    login_email(client, b["email"], b["password"])
    assert client.get(doc_url).status_code == 404
    assert "RCV-PST-" not in client.get("/stock/docs").text
    assert client.get(f"/stock?branch={ids['main']}").status_code == 200  # falls back to B's own branch
    assert "Susu" not in client.get(f"/stock?branch={ids['main']}").text


def test_stock_pages_no_n_plus_1(client, store):
    a, owner, mgr, ids = store
    cid = a["id"]
    login_email(client, a["email"], a["password"])

    def count(url):
        r = client.get(url)
        assert r.status_code == 200, url
        return int(r.headers["X-Query-Count"])

    urls = (f"/stock?branch={ids['main']}", f"/stock/movements?branch={ids['main']}", "/stock/docs", "/dashboard")
    _doc(cid, owner, "receive", branch_id=str(ids["main"]), product_ids=[str(ids["beans"])], quantities=["1"])
    few = {u: count(u) for u in urls}
    with _s(cid) as s:
        for i in range(15):
            catalog.create_product(s, owner, {"name": f"Bahan {i}", "price": "0", "tracks_stock": True})
        s.commit()
    for i in range(10):
        _doc(cid, owner, "receive", branch_id=str(ids["main"]), product_ids=[str(ids["beans"]), str(ids["milk"])], quantities=["1", "2"])
    for u, n in few.items():
        assert count(u) == n, f"{u}: query count grew (N+1)"
        assert n <= (20 if u == "/dashboard" else 12), (u, n)  # dashboard adds fixed queries for sales KPIs and refunds
