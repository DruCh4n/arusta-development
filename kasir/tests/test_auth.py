"""Logins, sessions, lockout and CSRF."""
from sqlalchemy import text

from app.db import SessionLocal, set_company
from app.services import users
from app.actor import Actor
from tests.conftest import csrf, login_email, login_pin, post


def _owner_actor(company_id):
    with SessionLocal() as s:
        set_company(s, company_id)
        uid = s.scalar(text("select id from users where role = 'owner'"))
    return Actor(kind="user", id=uid, name="Owner", role="owner", company_id=company_id)


def _add_cashier(company_id, username="kasir1", pin="123456"):
    with SessionLocal() as s:
        set_company(s, company_id)
        branch = s.scalar(text("select id from branches"))
        users.create(s, _owner_actor(company_id), {"name": "Kasir Satu", "role": "cashier", "username": username,
                                                   "pin": pin, "branch_ids": [str(branch)]})
        s.commit()


def test_email_login_and_logout(client, make_company, owner_engine):
    a = make_company()
    assert client.get("/dashboard").status_code == 303
    r = login_email(client, a["email"], a["password"])
    assert r.status_code == 303 and r.headers["location"] == "/dashboard"
    token = client.cookies["kasir_session"]
    with owner_engine.begin() as c:  # only the hash is stored
        assert c.scalar(text("select count(*) from sessions where token_hash = :t"), {"t": token}) == 0
    assert client.get("/dashboard").status_code == 200
    assert post(client, "/logout").status_code == 303
    client.cookies.set("kasir_session", token)
    assert client.get("/dashboard").status_code == 303  # revoked


def test_wrong_password(client, make_company):
    a = make_company()
    r = login_email(client, a["email"], "nope-nope")
    assert r.status_code == 400 and "salah" in r.text
    assert "kasir_session" not in client.cookies


def test_lockout_after_5_failures(client, make_company):
    a = make_company()
    for _ in range(5):
        login_email(client, a["email"], "wrong-password")
    r = login_email(client, a["email"], a["password"])  # right password, but locked
    assert r.status_code == 429 and "15 menit" in r.text
    assert "kasir_session" not in client.cookies


def test_pin_login(client, make_company):
    a = make_company()
    _add_cashier(a["id"])
    assert login_pin(client, a["code"], "kasir1", "000000").status_code == 400
    r = login_pin(client, a["code"].upper(), "KASIR1", "123456")
    assert r.status_code == 303
    assert "Kasir Satu" in client.get("/dashboard").text


def test_pin_needs_the_right_company(client, make_company):
    a, b = make_company(), make_company()
    _add_cashier(a["id"])
    assert login_pin(client, b["code"], "kasir1", "123456").status_code == 400


def test_csrf_required(client, make_company):
    a = make_company()
    csrf(client)
    r = client.post("/login/email", data={"email": a["email"], "password": a["password"]})
    assert r.status_code == 403
    r = client.post("/login/email", data={"email": a["email"], "password": a["password"], "csrf_token": "forged-token-value-123"})
    assert r.status_code == 403
    login_email(client, a["email"], a["password"])
    r = client.post("/branches/new", data={"name": "Lewat HTMX", "code": "HX"}, headers={"X-CSRF-Token": client.cookies["csrftoken"]})
    assert r.status_code == 303  # header form works (HTMX)


def test_next_redirect_stays_local(client, make_company):
    a = make_company()
    for bad in ("//evil.example/x", "/\\evil.example", "/\\/evil.example", "/\tevil", "https://evil.example"):
        r = post(client, "/login/email", {"email": a["email"], "password": a["password"], "next": bad})
        assert r.headers["location"] == "/dashboard", bad
        post(client, "/logout")
    post(client, "/logout")
    r = post(client, "/login/email", {"email": a["email"], "password": a["password"], "next": "/users"})
    assert r.headers["location"] == "/users"


def test_one_email_in_two_companies(client, make_company, owner_engine):
    a, b = make_company(), make_company()
    with owner_engine.begin() as c:  # give B's owner the same email and password as A's
        h = c.scalar(text("select password_hash from users where email = :e"), {"e": a["email"]})
        c.execute(text("update users set email = :e, password_hash = :h where company_id = :c"), {"e": a["email"], "h": h, "c": b["id"]})
    r = login_email(client, a["email"], a["password"])
    assert r.status_code == 200 and "Pilih perusahaan" in r.text
    assert a["code"] in r.text and b["code"] in r.text


def test_language_switch(client, make_company):
    a = make_company()
    login_email(client, a["email"], a["password"])
    client.get("/lang/en")
    assert "Hello" in client.get("/dashboard").text
    client.get("/lang/id")
    assert "Halo" in client.get("/dashboard").text


def test_healthz(client):
    assert client.get("/healthz").json() == {"ok": True}
