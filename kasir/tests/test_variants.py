"""Product variants: a model (e.g. a frame) with one product per colour/size, each with its own stock."""
import uuid
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.actor import Invalid
from app.main import app
from app.models import Product
from app.services import catalog, pos, stock, stockdocs
from tests.conftest import login_email, login_pin, post
from tests.test_optical import optik  # noqa: F401 - fixture
from tests.test_pos import _s


def _model(cid, owner, **extra):
    with _s(cid) as s:
        m = catalog.create_product(s, owner, {"name": "Rangka Aero", "price": "450.000", "unit": "pcs", "tracks_stock": True,
                                             "emoji": "👓", **extra})
        made = catalog.add_variants(s, owner, m.id, {"colors": "Hitam, Coklat , hitam", "sizes": "50,52", "sku_prefix": "AERO",
                                                     "min_stock": "1"})
        s.commit()
        return m.id, made


def _vars(cid, mid):
    with _s(cid) as s:
        return {(v.variant_color, v.variant_size): v for v in catalog.variants(s, mid)}


def test_add_variants_makes_every_colour_and_size_once(optik):
    a, owner, _, _ = optik
    mid, made = _model(a["id"], owner)
    assert made == 4  # "hitam" twice counts once
    vs = _vars(a["id"], mid)
    assert set(vs) == {("Hitam", "50"), ("Hitam", "52"), ("Coklat", "50"), ("Coklat", "52")}
    v = vs[("Coklat", "52")]
    assert v.name == "Rangka Aero · Coklat 52" and v.sku == "AERO-COKLAT-52" and v.price == 450000
    assert v.tracks_stock and v.min_stock == 1 and v.unit == "pcs" and v.emoji == "👓"
    with _s(a["id"]) as s:
        m = s.get(Product, mid)
        assert not m.tracks_stock  # the model has no stock of its own any more
        # Again with one new size: only the new combinations are made, at the given price.
        assert catalog.add_variants(s, owner, mid, {"colors": "Hitam, Coklat", "sizes": "50, 52, 54", "price": "475.000"}) == 2
        s.commit()
    assert _vars(a["id"], mid)[("Hitam", "54")].price == 475000 and _vars(a["id"], mid)[("Hitam", "54")].sku is None
    with _s(a["id"]) as s:
        with pytest.raises(Invalid) as e:
            catalog.add_variants(s, owner, mid, {"colors": " , "})
        assert e.value.errors == {"colors": "err.variant_empty"}
        with pytest.raises(Invalid) as e:
            catalog.add_variants(s, owner, mid, {"colors": ",".join(f"c{i}" for i in range(11)), "sizes": ",".join(str(i) for i in range(10))})
        assert e.value.errors["colors"] == "err.variant_many"


def test_stock_is_per_variant_and_the_model_is_never_sold(optik):
    a, owner, cashier, ids = optik
    mid, _ = _model(a["id"], owner)
    vs = _vars(a["id"], mid)
    black50, brown52 = vs[("Hitam", "50")].id, vs[("Coklat", "52")].id
    with _s(a["id"]) as s:
        stockdocs.create(s, owner, "receive", {"branch_id": str(ids["branch"]), "product_ids": [str(black50), str(brown52)],
                                               "quantities": ["3", "2"]})
        s.commit()
    with _s(a["id"]) as s:
        with pytest.raises(Invalid) as e:
            pos.create_sale(s, cashier, {"id": str(uuid.uuid4()), "lines": [{"product_id": str(mid)}], "payment": {"method": "cash"}})
        assert e.value.errors == {"line_0": "err.pick_variant"}
    with _s(a["id"]) as s:
        sale, _ = pos.create_sale(s, cashier, {"id": str(uuid.uuid4()), "lines": [{"product_id": str(black50)}],
                                               "payment": {"method": "cash", "tendered": "450000"}})
        s.commit()
        assert sale.total == 450000
    with _s(a["id"]) as s:
        bal = stock.balances(s, ids["branch"])
        assert bal[black50] == 2 and bal[brown52] == 2 and mid not in bal
        assert stock.onhand_by_product(s, [black50, brown52], [ids["branch"]]) == {black50: 2, brown52: 2}


def test_what_cannot_become_a_model(optik):
    a, owner, _, ids = optik
    cid = a["id"]
    with _s(cid) as s:
        # The frame is a component of the package; the package has a recipe.
        with pytest.raises(Invalid) as e:
            catalog.add_variants(s, owner, ids["frame"], {"colors": "Hitam"})
        assert e.value.errors == {"colors": "err.model_component"}
        with pytest.raises(Invalid) as e:
            catalog.add_variants(s, owner, ids["pkg"], {"colors": "Hitam"})
        assert e.value.errors == {"colors": "err.model_recipe"}
        sun = catalog.create_product(s, owner, {"name": "Kacamata hitam", "price": "100.000", "tracks_stock": True})
        stockdocs.create(s, owner, "receive", {"branch_id": str(ids["branch"]), "product_ids": [str(sun.id)], "quantities": ["1"]})
        s.commit()
        with pytest.raises(Invalid) as e:
            catalog.add_variants(s, owner, sun.id, {"colors": "Hitam"})
        assert e.value.errors == {"colors": "err.model_has_stock"}
    mid, _ = _model(cid, owner)
    v = next(iter(_vars(cid, mid).values()))
    with _s(cid) as s:
        with pytest.raises(Invalid) as e:
            catalog.add_variants(s, owner, v.id, {"colors": "Merah"})
        assert e.value.errors == {"colors": "err.variant_of_variant"}
        # The model page cannot switch its own stock back on or get a recipe.
        p = catalog.update_product(s, owner, mid, {"name": "Rangka Aero", "price": "450000", "unit": "pcs", "tracks_stock": True,
                                                   "active": True})
        assert not p.tracks_stock
        with pytest.raises(Invalid) as e:
            catalog.update_product(s, owner, mid, {"name": "Rangka Aero", "price": "450000", "unit": "pcs", "active": True,
                                                   "component_ids": [str(ids["lens"])], "quantities": ["1"]})
        assert e.value.errors["recipe"] == "err.model_recipe"


def test_database_keeps_one_level(optik):
    a, owner, _, ids = optik
    mid, _ = _model(a["id"], owner)
    v = next(iter(_vars(a["id"], mid).values()))
    for sql, params in [
        ("update products set tracks_stock = true where id = :m", {"m": mid}),
        ("update products set variant_of = :v, variant_color = 'X' where id = :p", {"v": v.id, "p": ids["lens"]}),
        ("update products set variant_of = :p, variant_color = 'X' where id = :m", {"p": ids["lens"], "m": mid}),
        ("insert into products (company_id, name, price, variant_of) select company_id, 'Y', 1, id from products where id = :m",
         {"m": mid}),  # no colour and no size
    ]:
        with _s(a["id"]) as s:
            with pytest.raises(Exception, match="CheckViolation|ForeignKeyViolation"):
                s.execute(text(sql), params)
                s.flush()


def test_editing_model_and_variant(optik):
    a, owner, _, _ = optik
    mid, _ = _model(a["id"], owner)
    with _s(a["id"]) as s:
        catalog.update_product(s, owner, mid, {"name": "Rangka Aero 2", "price": "450000", "unit": "pcs", "emoji": "🕶️", "active": True})
        s.commit()
    vs = _vars(a["id"], mid)
    assert vs[("Hitam", "50")].name == "Rangka Aero 2 · Hitam 50" and vs[("Hitam", "50")].emoji == "🕶️"
    vid = vs[("Hitam", "50")].id
    with _s(a["id"]) as s:
        with pytest.raises(Invalid) as e:
            catalog.update_product(s, owner, vid, {"variant_color": "coklat", "variant_size": "52", "price": "1", "active": True})
        assert e.value.errors == {"variant_color": "err.variant_taken"}
        v = catalog.update_product(s, owner, vid, {"variant_color": "Gold", "variant_size": "50", "price": "499.000",
                                                   "sku": "AERO-G50", "tracks_stock": True, "min_stock": "2", "active": True})
        s.commit()
        assert (v.name, v.price, v.sku, v.min_stock) == ("Rangka Aero 2 · Gold 50", 499000, "AERO-G50", 2)


def test_menu_groups_variants_under_the_model(optik):
    a, owner, cashier, ids = optik
    mid, _ = _model(a["id"], owner)
    vs = _vars(a["id"], mid)
    with _s(a["id"]) as s:
        catalog.update_product(s, owner, vs[("Coklat", "52")].id, {"variant_color": "Coklat", "variant_size": "52",
                                                                   "price": "450000", "tracks_stock": True, "active": False})
        s.commit()
        items = {i.id: i for i in pos.pos_items(s, cashier, ids["branch"])}
    assert str(mid) not in items
    mine = [i for i in items.values() if i.model == str(mid)]
    assert sorted(i.variant for i in mine) == ["Coklat 50", "Hitam 50", "Hitam 52"]
    assert {i.model_name for i in mine} == {"Rangka Aero"}
    # Switching the model off in a branch hides all its variants there.
    with _s(a["id"]) as s:
        catalog.save_branch_settings(s, owner, mid, {f"seen_{ids['branch']}": "1"})
        s.commit()
        assert not [i for i in pos.pos_items(s, cashier, ids["branch"]) if i.model]


def test_product_list_hides_variants_but_finds_their_model(optik):
    a, owner, _, _ = optik
    mid, _ = _model(a["id"], owner)
    with _s(a["id"]) as s:
        names = [p.name for p in catalog.products(s, owner)]
        assert "Rangka Aero" in names and not [n for n in names if "·" in n]
        assert [p.id for p in catalog.products(s, owner, q="AERO-HITAM-52")] == [mid]
        assert catalog.variant_counts(s) == {mid: 4}


def test_variant_pages(optik):
    a, owner, _, ids = optik
    c = TestClient(app)
    login_email(c, a["email"], "demo12345")
    with _s(a["id"]) as s:
        m = catalog.create_product(s, owner, {"name": "Rangka Luna", "price": "300.000", "tracks_stock": True})
        s.commit()
    r = c.get(f"/products/{m.id}")
    assert r.status_code == 200 and 'id="variants"' in r.text
    r = post(c, f"/products/{m.id}/variants", {"colors": "", "sizes": ""})
    assert r.status_code == 422
    r = post(c, f"/products/{m.id}/variants", {"colors": "Merah, Biru", "sizes": "48", "price": "320000", "sku_prefix": "LUNA"},
             follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("#variants")
    r = c.get(f"/products/{m.id}")
    assert "LUNA-MERAH-48" in r.text and "Rp 320.000" in r.text
    v = _vars(a["id"], m.id)[("Merah", "48")]
    r = c.get(f"/products/{v.id}")
    assert r.status_code == 200 and 'name="variant_color"' in r.text and "Rangka Luna" in r.text and 'name="name"' not in r.text
    r = post(c, f"/products/{v.id}", {"variant_color": "Merah tua", "variant_size": "48", "price": "330000", "active": "on",
                                      "tracks_stock": "on"}, follow_redirects=False)
    assert r.status_code == 303
    assert _vars(a["id"], m.id)[("Merah tua", "48")].name == "Rangka Luna · Merah tua 48"
    r = c.get("/products?q=LUNA-BIRU")
    assert "Rangka Luna" in r.text and "2 varian" in r.text
    # The till sees one tile for the model (built in the browser from the variants in pos-data).
    k = TestClient(app)
    login_pin(k, a["code"], "kasir1", "123456")
    r = k.get("/pos")
    assert '"model_name": "Rangka Luna"' in r.text and '"variant": "Biru 48"' in r.text
