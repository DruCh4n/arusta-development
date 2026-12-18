"""Phase 3 pages: POS over HTTP, receipts, shifts, sales list, void, isolation, query counts."""
import base64
import uuid

from sqlalchemy import text

from app.db import SessionLocal, set_company
from app.services import catalog
from tests.conftest import csrf, login_email, login_pin, post
from tests.test_auth import _add_cashier, _owner_actor
from tests.test_catalog import PNG


def _setup(a, n_products=2):
    owner = _owner_actor(a["id"])
    with SessionLocal() as s:
        set_company(s, a["id"])
        ids = [str(catalog.create_product(s, owner, {"name": f"Menu {i}", "price": "10000", "unit": "cup", "emoji": "☕"}).id)
               for i in range(n_products)]
        branch = str(s.scalar(text("select id from branches")))
        s.commit()
    _add_cashier(a["id"])
    return ids, branch


def _sell(client, pid, **kw):
    body = {"id": str(uuid.uuid4()), "lines": [{"product_id": pid, "quantity": 1}], "payment": {"method": "cash", "tendered": 20000}}
    body.update(kw)
    return client.post("/pos/sales", json=body, headers={"X-CSRF-Token": csrf(client)})


def test_pos_flow_over_http(client, make_company):
    a = make_company()
    ids, branch = _setup(a)
    login_pin(client, a["code"], "kasir1", "123456")
    r = client.get("/pos")
    assert r.status_code == 200 and "Buka shift" in r.text
    assert _sell(client, ids[0]).json()["errors"] == {"shift": "Buka shift dulu sebelum berjualan."}
    assert post(client, "/pos/shift", {"branch_id": branch, "opening_cash": "100000"}).status_code == 303
    page = client.get("/pos").text
    assert "Menu 0" in page and 'id="pos-data"' in page
    # CSRF is required for the JSON endpoint too
    assert client.post("/pos/sales", json={"id": str(uuid.uuid4())}).status_code == 403
    r = _sell(client, ids[0])
    assert r.status_code == 201
    res = r.json()
    assert res["total"] == 10000 and res["change"] == 10000 and res["receipt_no"].endswith("-0001")
    again = client.post("/pos/sales", json={"id": res["id"], "lines": [], "payment": {}}, headers={"X-CSRF-Token": csrf(client)})
    assert again.status_code == 200 and again.json()["receipt_no"] == res["receipt_no"]
    bad = _sell(client, ids[1], payment={"method": "cash", "tendered": 5000})
    assert bad.status_code == 422 and "kurang" in bad.json()["errors"]["tendered"]
    # receipt page + JSON for the printer
    rc = client.get(f"/sales/{res['id']}/receipt?w=80")
    assert rc.status_code == 200 and res["receipt_no"] in rc.text and "80mm" in rc.text and "Rp 10.000" in rc.text
    js = client.get(f"/sales/{res['id']}/receipt.json").json()
    assert js["total"] == 10000 and js["lines"][0]["name"] == "Menu 0" and js["payments"][0]["tendered"] == 20000
    # cashier can see own shift but not the sales list or void
    shift_id = client.get("/pos").text.split('/shifts/')[1].split('"')[0]
    sh = client.get(f"/shifts/{shift_id}")
    assert sh.status_code == 200 and res["receipt_no"] in sh.text
    assert client.get("/sales").status_code == 403
    assert post(client, f"/sales/{res['id']}/void", {"reason": "Coba batal"}).status_code == 403
    # close the shift
    r = post(client, f"/shifts/{shift_id}/close", {"counted_cash": "110.000"})
    assert r.status_code == 303
    assert "Rp 110.000" in client.get(f"/shifts/{shift_id}").text
    assert "Buka shift" in client.get("/pos").text


def test_owner_sales_list_and_void(client, make_company):
    a = make_company()
    ids, branch = _setup(a)
    login_pin(client, a["code"], "kasir1", "123456")
    post(client, "/pos/shift", {"branch_id": branch, "opening_cash": "0"})
    sale = _sell(client, ids[0]).json()
    client.cookies.clear()
    login_email(client, a["email"], a["password"])
    page = client.get("/sales").text
    assert sale["receipt_no"] in page and "Rp 10.000" in page
    assert sale["receipt_no"] not in client.get("/sales?day=2020-01-01").text
    assert post(client, f"/sales/{sale['id']}/void", {"reason": ""}).status_code == 422
    assert post(client, f"/sales/{sale['id']}/void", {"reason": "Pelanggan batal"}).status_code == 303
    detail = client.get(f"/sales/{sale['id']}").text
    assert "Pelanggan batal" in detail
    assert "BATAL" in client.get(f"/sales/{sale['id']}/receipt").text


def test_other_company_cannot_see_sales(client, make_company):
    a, b = make_company(), make_company()
    ids, branch = _setup(a)
    login_pin(client, a["code"], "kasir1", "123456")
    post(client, "/pos/shift", {"branch_id": branch, "opening_cash": "0"})
    sale = _sell(client, ids[0]).json()
    shift_id = client.get("/pos").text.split('/shifts/')[1].split('"')[0]
    client.cookies.clear()
    login_email(client, b["email"], b["password"])
    for url in (f"/sales/{sale['id']}", f"/sales/{sale['id']}/receipt", f"/sales/{sale['id']}/receipt.json", f"/shifts/{shift_id}"):
        assert client.get(url).status_code == 404, url
    assert post(client, f"/sales/{sale['id']}/void", {"reason": "Hack"}).status_code == 404
    assert sale["receipt_no"] not in client.get("/sales").text
    assert client.get("/qris").status_code == 404


def test_qris_upload(client, make_company):
    a = make_company()
    login_email(client, a["email"], a["password"])
    url = "data:image/png;base64," + base64.b64encode(PNG).decode()
    assert post(client, "/settings/qris", {"qris_data": "data:image/png;base64,AAAA"}).status_code == 422
    assert post(client, "/settings/qris", {"qris_data": url}).status_code == 303
    r = client.get("/qris?v=1")
    assert r.status_code == 200 and r.content == PNG
    _add_cashier(a["id"])
    client.cookies.clear()
    login_pin(client, a["code"], "kasir1", "123456")
    assert client.get("/qris?v=1").status_code == 200
    assert post(client, "/settings/qris", {"qris_data": url}).status_code == 403


def test_pos_pages_have_no_n_plus_1(client, make_company):
    a = make_company()
    ids, branch = _setup(a, 3)
    login_pin(client, a["code"], "kasir1", "123456")
    post(client, "/pos/shift", {"branch_id": branch, "opening_cash": "0"})
    shift_id = client.get("/pos").text.split('/shifts/')[1].split('"')[0]

    def count(url):
        r = client.get(url)
        assert r.status_code == 200, url
        return int(r.headers["X-Query-Count"])

    for pid in ids[:2]:
        _sell(client, pid)
    few = {u: count(u) for u in ("/pos", f"/shifts/{shift_id}")}
    owner = _owner_actor(a["id"])
    with SessionLocal() as s:
        set_company(s, a["id"])
        for i in range(20):
            catalog.create_product(s, owner, {"name": f"Extra {i}", "price": "1000"})
        s.commit()
    for _ in range(15):
        _sell(client, ids[2])
    for u, n in few.items():
        assert count(u) == n, f"{u}: query count grew (N+1)"
        assert n <= 14, (u, n)
    client.cookies.clear()
    login_email(client, a["email"], a["password"])
    assert count("/sales") <= 10  # 17 sales on the page; lines and payments load in one query each
