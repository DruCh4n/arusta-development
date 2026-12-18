"""Phase 2: catalog, tax, branch prices, menu, settings."""
import base64
from decimal import Decimal

import pytest
from sqlalchemy import text

from app import tax
from app.actor import Actor, Forbidden, Invalid, NotFound
from app.db import SessionLocal, set_company
from app.models import Product
from app.services import branches, catalog, companies, users
from tests.conftest import login_email, login_pin, post
from tests.test_auth import _add_cashier, _owner_actor

# A real 1x1 JPEG and PNG (magic bytes are checked).
JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAP//////////////////////////////////////////////////////////////////////////////////////"
    "2wBDAf//////////////////////////////////////////////////////////////////////////////////////wAARCAABAAEDASIAAhEBAxEB/8QAFAABAAAAAAAAAAAAAAAAAAAAA//EABQQAQAAAAAAAAAAAAAAAAAAAAD/xAAUAQEAAAAAAAAAAAAAAAAAAAAA/8QAFBEBAAAAAAAAAAAAAAAAAAAAAP/aAAwDAQACEQMRAD8AP//Z")
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")


def data_url(raw: bytes, kind="image/jpeg") -> str:
    return f"data:{kind};base64,{base64.b64encode(raw).decode()}"


def _session(cid):
    s = SessionLocal()
    set_company(s, cid)
    return s


# ── tax.py ────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("sub,mode,rate,expect", [
    (25000, "none", 10, (25000, 0, 25000)),
    (25000, "exclusive", 10, (25000, 2500, 27500)),
    (27500, "inclusive", 10, (27500, 2500, 27500)),
    (10000, "inclusive", 11, (10000, 991, 10000)),
    (5, "exclusive", 10, (5, 1, 6)),  # 0.5 rounds half up
    (0, "exclusive", 10, (0, 0, 0)),
    (33333, "exclusive", Decimal("12.5"), (33333, 4167, 37500)),
])
def test_tax(sub, mode, rate, expect):
    r = tax.compute(sub, mode, Decimal(str(rate)))
    assert (r.subtotal, r.tax, r.total) == expect


def test_tax_label():
    assert tax.label("PB1", Decimal("10.00")) == "PB1 10%"
    assert tax.label("PPN", Decimal("11.50")) == "PPN 11.5%"


# ── RLS on the new tables ─────────────────────────────────────────────────
def test_catalog_tables_are_isolated(make_company):
    a, b = make_company(), make_company()
    with _session(a["id"]) as s:
        cat = catalog.save_category(s, _owner_actor(a["id"]), None, {"name": "Kopi"})
        catalog.create_product(s, _owner_actor(a["id"]), {"name": "Biji kopi", "price": "0", "tracks_stock": True, "unit": "gram"})
        s.commit()
        cat_id = cat.id
    with _session(b["id"]) as s:
        for table in ("categories", "products", "product_images", "recipe_items", "branch_products"):
            assert s.scalar(text(f"select count(*) from {table}")) == 0, table
        with pytest.raises(Exception):
            s.execute(text("insert into products (company_id, name, price, unit) values (:c, 'x', 1, 'pcs')"), {"c": a["id"]})
    # B cannot link its product to A's category (composite FK + RLS)
    with _session(b["id"]) as s, pytest.raises(Invalid) as e:
        catalog.create_product(s, _owner_actor(b["id"]), {"name": "Teh", "price": "5000", "category_id": str(cat_id)})
    assert e.value.errors["category_id"] == "err.category"


# ── Products, recipes, images ─────────────────────────────────────────────
def _stock(s, owner, name, unit="gram"):
    return catalog.create_product(s, owner, {"name": name, "price": "0", "tracks_stock": True, "unit": unit})


def test_recipe_rules(make_company):
    a = make_company()
    owner = _owner_actor(a["id"])
    with _session(a["id"]) as s:
        beans, milk = _stock(s, owner, "Biji kopi"), _stock(s, owner, "Susu", "ml")
        latte = catalog.create_product(s, owner, {"name": "Latte", "price": "25.000", "unit": "cup",
                                                  "component_ids": [str(beans.id), str(milk.id)], "quantities": ["18", "200"]})
        assert latte.price == 25000
        assert {(r.component_id, r.quantity) for r in latte.recipe} == {(beans.id, Decimal("18")), (milk.id, Decimal("200"))}

        def bad(data, pid=None):
            with pytest.raises(Invalid) as e:
                if pid:
                    catalog.update_product(s, owner, pid, data)
                else:
                    catalog.create_product(s, owner, data)
            return e.value.errors

        base = {"name": "Mocha", "price": "28000", "unit": "cup"}
        # duplicate component
        assert bad({**base, "component_ids": [str(beans.id)] * 2, "quantities": ["1", "2"]})["recipe"] == "err.recipe_duplicate"
        # nested: a product with a recipe cannot be a component
        assert bad({**base, "component_ids": [str(latte.id)], "quantities": ["1"]})["recipe"] == "err.recipe_component"
        # recipe + own stock at once
        assert bad({**base, "tracks_stock": True, "component_ids": [str(beans.id)], "quantities": ["1"]})["tracks_stock"] == "err.recipe_and_stock"
        # bad quantity
        assert "recipe" in bad({**base, "component_ids": [str(beans.id)], "quantities": ["-1"]})
        # a component used in a recipe must keep tracking stock
        assert bad({"name": "Biji kopi", "price": "0", "unit": "gram"}, beans.id)["tracks_stock"] == "err.component_needs_stock"
        # a component used somewhere cannot get its own recipe
        assert bad({"name": "Susu", "price": "0", "unit": "ml", "component_ids": [str(beans.id)], "quantities": ["1"]}, milk.id)
        # price must be a number
        assert bad({**base, "price": ""})["price"]
        # update removes a line
        catalog.update_product(s, owner, latte.id, {"name": "Latte", "price": "26000", "unit": "cup",
                                                    "component_ids": [str(beans.id)], "quantities": ["18.5"]})
        s.flush()
        s.refresh(latte)
        assert [(r.component_id, r.quantity) for r in latte.recipe] == [(beans.id, Decimal("18.5"))]
        s.commit()
        assert s.scalar(text("select count(*) from audit_log where entity = 'product'")) == 4


def test_sku_unique_per_company(make_company):
    a, b = make_company(), make_company()
    for cid in (a["id"], b["id"]):
        with _session(cid) as s:
            catalog.create_product(s, _owner_actor(cid), {"name": "Teh", "price": "5000", "sku": "TEH-01"})
            s.commit()
    with _session(a["id"]) as s, pytest.raises(Invalid) as e:
        catalog.create_product(s, _owner_actor(a["id"]), {"name": "Teh 2", "price": "5000", "sku": "teh-01"})
    assert e.value.errors["sku"] == "err.sku_taken"


def test_image_validation(make_company):
    a = make_company()
    owner = _owner_actor(a["id"])
    with _session(a["id"]) as s:
        def err(url):
            with pytest.raises(Invalid) as e:
                catalog.create_product(s, owner, {"name": "Foto", "price": "1", "image_data": url})
            return e.value.errors["image"]

        assert err("data:image/jpeg;base64,bm90IGFuIGltYWdl") == "err.image"  # "not an image"
        assert err(data_url(PNG, "image/gif")) == "err.image"
        assert err("javascript:alert(1)") == "err.image"
        assert err(data_url(JPEG + b"\0" * 310_000)) == "err.image_size"
        p = catalog.create_product(s, owner, {"name": "Foto", "price": "1", "image_data": data_url(PNG, "image/png")})
        assert p.image_version == 1 and catalog.image(s, owner, p.id).content_type == "image/png"
        catalog.update_product(s, owner, p.id, {"name": "Foto", "price": "1", "image_data": data_url(JPEG)})
        assert p.image_version == 2
        catalog.update_product(s, owner, p.id, {"name": "Foto", "price": "1", "remove_image": True})
        assert p.image_version == 0
        s.commit()


def test_image_route_and_isolation(client, make_company):
    a, b = make_company(), make_company()
    with _session(a["id"]) as s:
        pid = catalog.create_product(s, _owner_actor(a["id"]), {"name": "Foto", "price": "1", "image_data": data_url(JPEG)}).id
        s.commit()
    _add_cashier(a["id"])
    login_pin(client, a["code"], "kasir1", "123456")  # cashiers see photos (POS needs them) …
    r = client.get(f"/products/{pid}/image?v=1")
    assert r.status_code == 200 and r.content == JPEG and r.headers["content-type"] == "image/jpeg"
    assert "immutable" in r.headers["cache-control"] and "private" in r.headers["cache-control"]
    assert client.get(f"/products/{pid}").status_code == 403  # … but cannot edit products
    client.cookies.clear()
    login_email(client, b["email"], b["password"])
    assert client.get(f"/products/{pid}/image?v=1").status_code == 404
    assert client.get(f"/products/{pid}").status_code == 404
    assert post(client, f"/products/{pid}", {"name": "Hacked", "price": "1"}).status_code == 404
    assert "Foto" not in client.get("/products").text


# ── Branch prices and the menu ────────────────────────────────────────────
def _two_branches_and_manager(a):
    owner = _owner_actor(a["id"])
    with _session(a["id"]) as s:
        main = s.scalar(text("select id from branches where code = 'PST'"))
        other = branches.create(s, owner, {"name": "Cabang Dua", "code": "DUA"}).id
        users.create(s, owner, {"name": "Mira", "role": "manager", "email": f"m-{a['code']}@example.test",
                                "password": "manager123", "branch_ids": [str(main)]})
        p = catalog.create_product(s, owner, {"name": "Es Teh", "price": "8000", "unit": "cup"})
        s.commit()
        return main, other, p.id


def test_branch_prices_and_menu(client, make_company):
    a = make_company()
    main, other, pid = _two_branches_and_manager(a)
    login_email(client, f"m-{a['code']}@example.test", "manager123")
    html = client.get(f"/products/{pid}").text
    assert "Pusat" in html and "Cabang Dua" not in html  # manager sees only own branch rows
    # a manager posting for another branch is silently ignored for that branch
    r = post(client, f"/products/{pid}/branches", {f"seen_{main}": "1", f"avail_{main}": "on", f"price_{main}": "9.500",
                                                   f"seen_{other}": "1", f"price_{other}": "1"})
    assert r.status_code == 303
    with _session(a["id"]) as s:
        rows = {str(b): (av, pr) for b, av, pr in s.execute(text("select branch_id, available, price_override from branch_products"))}
        assert rows == {str(main): (True, 9500)}
        owner = _owner_actor(a["id"])
        assert [m.price for m in catalog.menu(s, owner, main)] == [9500]
        assert [m.price for m in catalog.menu(s, owner, other)] == [8000]
        assert catalog.price_in_branch(s, s.get(Product, pid), other) == 8000
        # owner hides it in the other branch
        catalog.save_branch_settings(s, owner, pid, {f"seen_{other}": "1"})
        assert catalog.menu(s, owner, other) == []
        assert catalog.price_in_branch(s, s.get(Product, pid), other) is None
        # back to default → row removed
        catalog.save_branch_settings(s, owner, pid, {f"seen_{other}": "1", f"avail_{other}": "on"})
        s.flush()
        assert s.scalar(text("select count(*) from branch_products where branch_id = :b"), {"b": other}) == 0
        s.commit()
    assert "Rp 9.500" in client.get("/menu").text
    assert client.get(f"/menu?branch={other}").status_code == 200  # falls back to own branch
    assert "Rp 9.500" in client.get(f"/menu?branch={other}").text


def test_menu_roles(client, make_company):
    a = make_company()
    owner = _owner_actor(a["id"])
    with _session(a["id"]) as s:
        main = str(s.scalar(text("select id from branches")))
        users.create(s, owner, {"name": "Staf", "role": "staff", "username": "staf", "pin": "123456", "branch_ids": [main]})
        catalog.create_product(s, owner, {"name": "Kopi Susu", "price": "18000", "unit": "cup", "emoji": "☕"})
        catalog.create_product(s, owner, {"name": "Lama", "price": "1000", "active": False})
        beans = _stock(s, owner, "Biji Menu")
        catalog.create_product(s, owner, {"name": "Espresso", "price": "15000", "component_ids": [str(beans.id)], "quantities": ["18"]})
        s.commit()
    _add_cashier(a["id"])
    login_pin(client, a["code"], "kasir1", "123456")
    html = client.get("/menu").text
    assert "Kopi Susu" in html and "Rp 18.000" in html and "Lama" not in html
    assert "Biji Menu" not in html  # an ingredient (in a recipe, Rp 0) is not sold on its own
    assert client.get("/products").status_code == 403 and client.get("/settings").status_code == 403
    client.cookies.clear()
    login_pin(client, a["code"], "staf", "123456")
    assert client.get("/menu").status_code == 403


def test_manager_cannot_menu_other_branch(make_company):
    a = make_company()
    main, other, _ = _two_branches_and_manager(a)
    with _session(a["id"]) as s:
        mid = s.scalar(text("select id from users where role = 'manager'"))
        mgr = Actor(kind="user", id=mid, name="Mira", role="manager", company_id=a["id"], branch_ids={main})
        assert catalog.menu(s, mgr, main)
        with pytest.raises(NotFound):  # out-of-scope branches look like they don't exist
            catalog.menu(s, mgr, other)


# ── Categories and pages ──────────────────────────────────────────────────
def test_category_pages(client, make_company):
    a = make_company()
    login_email(client, a["email"], a["password"])
    assert post(client, "/products/categories", {"name": "Minuman", "sort_order": "1"}).status_code == 303
    r = post(client, "/products/categories", {"name": "minuman"})
    assert r.status_code == 422 and "Minuman" in r.text
    assert post(client, "/products/categories", {"name": ""}).status_code == 422
    r = post(client, "/products/new", {"name": "", "price": "abc"})
    assert r.status_code == 422
    r = post(client, "/products/new", {"name": "Air Mineral", "price": "5.000", "unit": "botol", "active": "on", "emoji": "💧"})
    assert r.status_code == 303
    page = client.get("/products?q=air").text
    assert "Air Mineral" in page and "Rp 5.000" in page
    assert "Air Mineral" not in client.get("/products?q=zzz").text


def test_pages_have_no_n_plus_1(client, make_company):
    a = make_company()
    owner = _owner_actor(a["id"])
    login_email(client, a["email"], a["password"])

    def add(n0, n1):
        with _session(a["id"]) as s:
            cat = catalog.save_category(s, owner, None, {"name": f"Kat {n0}"})
            beans = _stock(s, owner, f"Bahan {n0}")
            for i in range(n0, n1):
                catalog.create_product(s, owner, {"name": f"Produk {i}", "price": "1000", "category_id": str(cat.id),
                                                  "component_ids": [str(beans.id)], "quantities": ["1"]})
            s.commit()

    def count(url):
        r = client.get(url)
        assert r.status_code == 200
        return int(r.headers["X-Query-Count"])

    add(0, 2)
    few = {u: count(u) for u in ("/products", "/menu")}
    add(2, 25)
    for u, n in few.items():
        assert count(u) == n, f"{u}: query count grew with the number of products (N+1)"
        assert n <= 12, u


# ── Settings ──────────────────────────────────────────────────────────────
def test_settings(client, make_company):
    a = make_company()
    owner = _owner_actor(a["id"])
    with _session(a["id"]) as s:
        def bad(data):
            with pytest.raises(Invalid) as e:
                companies.update_settings(s, owner, data)
            return e.value.errors

        assert bad({"tax_mode": "weird"})["tax_mode"] == "err.tax_mode"
        assert bad({"tax_mode": "exclusive", "tax_rate": "0", "tax_name": "PB1"})["tax_rate"] == "err.tax_rate_needed"
        assert bad({"tax_mode": "exclusive", "tax_rate": "101", "tax_name": "PB1"})["tax_rate"] == "err.tax_rate"
        assert bad({"tax_mode": "exclusive", "tax_rate": "10"})["tax_name"] == "err.required"
        assert bad({"tax_mode": "none", "grace_minutes": "500"})["grace_minutes"] == "err.range"
        assert bad({"tax_mode": "none", "receipt_footer": "x" * 301})["receipt_footer"] == "err.too_long"
    login_email(client, a["email"], a["password"])
    r = post(client, "/settings", {"tax_mode": "exclusive", "tax_rate": "10", "tax_name": "PB1", "grace_minutes": "10",
                                   "receipt_footer": "Terima kasih!"})
    assert r.status_code == 303
    page = client.get("/settings").text
    assert "Rp 2.500" in page and "Rp 27.500" in page and 'value="10"' in page and "Terima kasih!" in page
    assert "PB1 10%" in client.get("/menu").text
    with _session(a["id"]) as s:
        assert s.scalar(text("select count(*) from audit_log where entity = 'settings'")) == 1
    # a manager cannot change settings
    with _session(a["id"]) as s:
        mid = users.create(s, owner, {"name": "Mira", "role": "manager", "email": f"m-{a['code']}@example.test",
                                      "password": "manager123",
                                      "branch_ids": [str(s.scalar(text("select id from branches")))]}).id
        s.commit()
        mgr = Actor(kind="user", id=mid, name="Mira", role="manager", company_id=a["id"])
        with pytest.raises(Forbidden):
            companies.update_settings(s, mgr, {"tax_mode": "none"})
