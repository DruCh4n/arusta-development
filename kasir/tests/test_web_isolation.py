"""Web-level isolation: pages never show or change another company's data, and branch scope holds."""
from sqlalchemy import text

from app.db import SessionLocal, set_company
from app.services import users
from tests.conftest import ids_in, login_email, post
from tests.test_auth import _owner_actor


def _branch_ids(cid):
    with SessionLocal() as s:
        set_company(s, cid)
        return [str(x) for x in s.scalars(text("select id from branches order by code"))]


def _user_id(cid, role="owner"):
    with SessionLocal() as s:
        set_company(s, cid)
        return str(s.scalar(text("select id from users where role = :r"), {"r": role}))


def test_owner_cannot_open_other_company_records(client, make_company):
    a, b = make_company(), make_company()
    login_email(client, a["email"], a["password"])
    b_branch, b_owner = _branch_ids(b["id"])[0], _user_id(b["id"])
    assert client.get(f"/branches/{b_branch}").status_code == 404
    assert post(client, f"/branches/{b_branch}", {"name": "Hacked", "code": "HCK"}).status_code == 404
    assert client.get(f"/users/{b_owner}").status_code == 404
    assert post(client, f"/users/{b_owner}", {"name": "Hacked", "role": "staff", "email": "x@x.test"}).status_code == 404
    page = client.get("/users").text + client.get("/branches").text + client.get("/audit").text
    assert b_branch not in page and b_owner not in page and str(b["id"]) not in page
    # cannot assign B's branch to a new user in A
    r = post(client, "/users/new", {"name": "Spy", "role": "cashier", "username": "spy", "pin": "123456", "branch_ids": b_branch})
    assert r.status_code == 422
    with SessionLocal() as s:
        set_company(s, b["id"])
        assert s.scalar(text("select name from branches")) == "Pusat"


def test_manager_scope(client, make_company):
    a = make_company()
    owner = _owner_actor(a["id"])
    with SessionLocal() as s:
        set_company(s, a["id"])
        from app.services import branches

        other = branches.create(s, owner, {"name": "Cabang Dua", "code": "DUA"})
        main = s.scalar(text("select id from branches where code = 'PST'"))
        users.create(s, owner, {"name": "Mira Manajer", "role": "manager", "email": f"m-{a['code']}@example.test",
                                "password": "manager123", "branch_ids": [str(main)]})
        users.create(s, owner, {"name": "Kasir Pusat", "role": "cashier", "username": "pusat", "pin": "111111", "branch_ids": [str(main)]})
        users.create(s, owner, {"name": "Kasir Dua", "role": "cashier", "username": "dua", "pin": "222222", "branch_ids": [str(other.id)]})
        s.commit()
        other_id = str(other.id)
        dua = str(s.scalar(text("select id from users where username = 'dua'")))
        pusat = str(s.scalar(text("select id from users where username = 'pusat'")))
    login_email(client, f"m-{a['code']}@example.test", "manager123")
    html = client.get("/users").text
    assert "Kasir Pusat" in html and "Kasir Dua" not in html
    assert "Cabang Dua" not in client.get("/branches").text
    assert client.get(f"/users/{dua}").status_code == 404
    assert client.get(f"/users/{pusat}").status_code == 200
    assert client.get(f"/branches/{other_id}").status_code == 403  # editing branches is owner-only
    # a manager cannot create an owner, nor put people in another branch
    assert post(client, "/users/new", {"name": "Boss", "role": "owner", "email": "b@example.test", "password": "password1"}).status_code == 422
    r = post(client, "/users/new", {"name": "Nope", "role": "staff", "username": "nope", "pin": "123456", "branch_ids": other_id})
    assert r.status_code == 422
    # cannot edit the owner
    assert client.get(f"/users/{_user_id(a['id'])}").status_code in (403, 404)
    assert client.get("/audit").status_code == 403


def test_cashier_pages(client, make_company):
    a = make_company()
    owner = _owner_actor(a["id"])
    with SessionLocal() as s:
        set_company(s, a["id"])
        main = s.scalar(text("select id from branches"))
        users.create(s, owner, {"name": "Kasir", "role": "cashier", "username": "kas", "pin": "123456", "branch_ids": [str(main)]})
        s.commit()
    from tests.conftest import login_pin

    login_pin(client, a["code"], "kas", "123456")
    assert client.get("/dashboard").status_code == 200
    for url in ("/users", "/branches", "/audit", "/users/new", "/platform"):
        assert client.get(url).status_code == 403, url


def test_last_owner_and_self_lockout(client, make_company):
    a = make_company()
    login_email(client, a["email"], a["password"])
    me = _user_id(a["id"])
    r = post(client, f"/users/{me}", {"name": "Owner", "role": "owner", "email": a["email"]})  # active unchecked
    assert r.status_code == 422
    assert "tidak bisa" in r.text


def test_audit_records_changes(client, make_company):
    a = make_company()
    login_email(client, a["email"], a["password"])
    post(client, "/branches/new", {"name": "Baru", "code": "BRU", "active": "on"})
    html = client.get("/audit?entity=branch").text
    assert "Baru" in html and "BRU" in html
    with SessionLocal() as s:
        set_company(s, a["id"])
        assert "password_hash" not in str(s.scalar(text("select after from audit_log where entity = 'company'")))


def test_platform_admin(client, make_company, owner_engine):
    from app.security import hash_secret

    a = make_company()
    with owner_engine.begin() as c:
        c.execute(text("insert into platform_admins (email, name, password_hash) values ('pa@example.test', 'PA', :h) on conflict do nothing"),
                  {"h": hash_secret("adminpass1")})
    login_email(client, "pa@example.test", "adminpass1")
    html = client.get("/platform").text
    assert a["code"] in html
    assert client.get("/dashboard").status_code == 403  # not in a company (support mode comes in phase 8)
    r = post(client, "/platform/companies/new", {"name": "Lewat Admin", "code": "lewat-admin", "owner_name": "Pemilik",
                                                 "owner_email": "lewat@example.test", "owner_password": "password1",
                                                 "branch_name": "Pusat", "branch_code": "PST", "business_type": "optical"})
    assert r.status_code == 303
    assert "lewat-admin" in client.get("/platform").text
    assert post(client, "/platform/companies/new", {"name": "Dup", "code": "lewat-admin", "owner_name": "P", "owner_email": "x@example.test",
                                                    "owner_password": "password1", "branch_name": "Pusat", "branch_code": "PST"}).status_code == 422


def test_unused_ids_helper():
    assert ids_in("x 12345678-1234-1234-1234-123456789abc y") == {"12345678-1234-1234-1234-123456789abc"}
