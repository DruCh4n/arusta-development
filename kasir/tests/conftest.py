"""Tests run against a real PostgreSQL database `kasir_test`, as the runtime login kasir_app (RLS on).

Set DATABASE_ADMIN_URL / KASIR_OWNER_PASSWORD / KASIR_APP_PASSWORD like for `bootstrap`; the test
database is dropped and rebuilt from the migrations once per test run.
"""
import os
import re
import uuid

from sqlalchemy.engine import make_url

_BASE = make_url(os.environ.get("DATABASE_URL", "postgresql+psycopg://kasir_app:kasir_app@127.0.0.1:5433/kasir"))
os.environ["DATABASE_URL"] = _BASE.set(database="kasir_test").render_as_string(hide_password=False)
_OWNER = make_url(os.environ.get("DATABASE_OWNER_URL", "postgresql+psycopg://kasir_owner:kasir_owner@127.0.0.1:5433/kasir"))
os.environ["DATABASE_OWNER_URL"] = _OWNER.set(database="kasir_test").render_as_string(hide_password=False)
os.environ["APP_ENV"] = "test"
os.environ.setdefault("KASIR_OWNER_PASSWORD", _OWNER.password or "kasir_owner")
os.environ.setdefault("KASIR_APP_PASSWORD", _BASE.password or "kasir_app")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.pool import NullPool  # noqa: E402

from app.config import settings  # noqa: E402


def pytest_configure(config):
    admin = create_engine(settings.admin_database_url, poolclass=NullPool, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text("select pg_terminate_backend(pid) from pg_stat_activity where datname = 'kasir_test' and pid <> pg_backend_pid()"))
        c.execute(text('drop database if exists "kasir_test"'))
    admin.dispose()
    from app.cli import bootstrap

    bootstrap(None)


@pytest.fixture(scope="session")
def owner_engine():
    eng = create_engine(settings.owner_database_url, poolclass=NullPool)
    yield eng
    eng.dispose()


@pytest.fixture
def db():
    from app.db import SessionLocal

    s = SessionLocal()
    yield s
    s.rollback()
    s.close()


def uniq(prefix: str = "c") -> str:
    return f"{prefix}{uuid.uuid4().hex[:8]}"


@pytest.fixture
def make_company():
    """Creates a company (with branch + owner) through the app login and returns its details."""
    from app.db import SessionLocal
    from app.services import companies

    def _make(password: str = "demo12345", business_type: str = "general") -> dict:
        code = uniq("co")
        email = f"owner-{code}@example.test"
        with SessionLocal() as s:
            cid = companies.create_company(s, None, name=f"Test {code}", code=code, owner_name="Owner", owner_email=email,
                                           owner_password=password, branch_name="Pusat", branch_code="PST",
                                           business_type=business_type)
            s.commit()
        return {"id": cid, "code": code, "email": email, "password": password}

    return _make


@pytest.fixture
def client():
    from app.main import app

    with TestClient(app, base_url="http://testserver", follow_redirects=False) as c:
        yield c


def csrf(client: TestClient) -> str:
    if "csrftoken" not in client.cookies:
        client.get("/login")
    return client.cookies["csrftoken"]


def post(client: TestClient, url: str, data: dict | None = None, **kw):
    d = dict(data or {})
    d.setdefault("csrf_token", csrf(client))
    return client.post(url, data=d, **kw)


def login_email(client: TestClient, email: str, password: str):
    return post(client, "/login/email", {"email": email, "password": password, "next": "/"})


def login_pin(client: TestClient, code: str, username: str, pin: str):
    return post(client, "/login/pin", {"company_code": code, "username": username, "pin": pin, "next": "/"})


def set_billing(cid, **cols) -> None:
    """Change billing columns as the table owner (the app login cannot), e.g. set_billing(cid, billing_exempt=True)."""
    eng = create_engine(settings.owner_database_url, poolclass=NullPool)
    with eng.begin() as c:
        for k, v in cols.items():
            assert k in ("billing_exempt", "paid_until", "trial_ends_at", "plan_code", "status")
            c.execute(text(f"update companies set {k} = :v where id = :i"), {"v": v, "i": cid})
    eng.dispose()


def ids_in(html: str) -> set[str]:
    return set(re.findall(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", html))
