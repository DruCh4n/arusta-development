"""Every route in the app, swept: a visitor who is not logged in, and a "staff" login (the lowest role, used only
for attendance), must not get anything they are not meant to. New routes are picked up automatically."""
import uuid

from fastapi.routing import APIRoute
from sqlalchemy import text

from app.db import SessionLocal, set_company
from app.main import app
from app.services import users
from tests.conftest import csrf, login_pin
from tests.test_auth import _owner_actor

# Open to anyone (login, sign-up, PWA files, health, public pages for a company's customers).
PUBLIC_PREFIXES = ("/login", "/signup", "/healthz", "/manifest", "/sw.js", "/offline", "/static", "/lang", "/logout",
                   "/forgot", "/reset", "/privacy", "/terms", "/connect", "/qris", "/")
# What a staff login may open: its own attendance, its account, the home page.
STAFF_OK = ("/", "/dashboard", "/account", "/attendance", "/attendance/scan", "/attendance/qr/token", "/logout", "/connect")


def _routes():
    for r in app.routes:
        if isinstance(r, APIRoute):
            path = r.path
            for name in r.param_convertors:
                path = path.replace("{" + name + "}", str(uuid.uuid4()) if "id" in name else "x")
            for m in r.methods - {"HEAD"}:
                yield m, r.path, path


def _staff_login(client, make_company):
    a = make_company()
    with SessionLocal() as s:
        set_company(s, a["id"])
        branch = s.scalar(text("select id from branches"))
        users.create(s, _owner_actor(a["id"]), {"name": "Staf Satu", "role": "staff", "username": "staf1", "pin": "123456",
                                                "branch_ids": [str(branch)]})
        s.commit()
    login_pin(client, a["code"], "staf1", "123456")


def test_anonymous_gets_nothing_private(client):
    leaks = []
    for method, raw, path in _routes():
        if raw == "/" or any(raw == p or raw.startswith(p + "/") or raw.startswith(p + ".") or raw.startswith(p + "?")
                             for p in PUBLIC_PREFIXES if p != "/"):
            continue
        r = client.request(method, path, headers={"X-CSRF-Token": csrf(client)}, data={"csrf_token": csrf(client)})
        if r.status_code < 300 or (r.status_code in (302, 303) and "/login" not in r.headers.get("location", "")):
            leaks.append((method, raw, r.status_code))
    assert leaks == []


def test_staff_gets_only_attendance(client, make_company):
    _staff_login(client, make_company)
    assert client.get("/attendance").status_code == 200  # really logged in as staff
    assert client.get("/pos").status_code == 403
    token = csrf(client)
    leaks = []
    for method, raw, path in _routes():
        if raw in STAFF_OK or raw.startswith("/attendance/scan") or raw.startswith(("/login", "/signup", "/static", "/lang", "/healthz")):
            continue
        r = client.request(method, path, headers={"X-CSRF-Token": token}, data={"csrf_token": token})
        if r.status_code == 200 or (method != "GET" and r.status_code in (302, 303)
                                    and "/login" not in r.headers.get("location", "")):
            leaks.append((method, raw, r.status_code))
    assert leaks == []
