"""Clock, money, i18n, templates and the query-count guard."""
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import text

from app.clock import WIB, now_wib, to_wib, today_wib
from app.db import SessionLocal, set_company
from app.services import users
from app.web import rupiah
from tests.conftest import login_email, set_billing
from tests.test_auth import _owner_actor

APP = Path(__file__).resolve().parent.parent / "app"


def test_clock():
    assert now_wib().utcoffset().total_seconds() == 7 * 3600
    assert today_wib() == now_wib().date()
    assert to_wib(datetime(2026, 1, 1, 17, 30)).hour == 0  # naive = UTC; 17:30 UTC = 00:30 WIB next day
    assert to_wib(datetime(2026, 1, 1, 17, 30, tzinfo=timezone.utc)).day == 2
    assert to_wib(None) is None
    assert to_wib(datetime(2026, 1, 1, 8, tzinfo=WIB)).hour == 8


def test_db_session_is_wib(db):
    assert db.scalar(text("show timezone")) == "Asia/Jakarta"


def test_rupiah():
    assert rupiah(12500) == "Rp 12.500"
    assert rupiah(0) == "Rp 0"
    assert rupiah(1234567) == "Rp 1.234.567"
    assert rupiah(-5000) == "-Rp 5.000"


def test_i18n_keys_match():
    a = json.loads((APP / "i18n/id.json").read_text())
    b = json.loads((APP / "i18n/en.json").read_text())
    assert set(a) == set(b)


def test_templates_use_only_known_keys():
    keys = set(json.loads((APP / "i18n/id.json").read_text()))
    used = set()
    for f in (APP / "templates").rglob("*.html"):
        used |= set(re.findall(r"""\bt\(\s*["']([a-z0-9_]+\.[a-z0-9_]+)["']""", f.read_text()))
    assert used - keys == set()


def test_no_tojson_in_double_quoted_attributes():
    """|tojson output contains double quotes, so it must never sit inside a double-quoted attribute."""
    bad = []
    pat = re.compile(r'=\s*"[^"]*\{\{[^}]*\|\s*tojson[^}]*\}\}[^"]*"')
    for f in (APP / "templates").rglob("*.html"):
        for n, line in enumerate(f.read_text().splitlines(), 1):
            if pat.search(line):
                bad.append(f"{f.relative_to(APP)}:{n}")
    assert bad == []


def test_users_page_has_no_n_plus_1(client, make_company):
    a = make_company()
    set_billing(a["id"], billing_exempt=True)  # more users than the trial allows
    owner = _owner_actor(a["id"])
    login_email(client, a["email"], a["password"])

    def count() -> int:
        r = client.get("/users")
        assert r.status_code == 200
        return int(r.headers["X-Query-Count"])

    with SessionLocal() as s:
        set_company(s, a["id"])
        main = str(s.scalar(text("select id from branches")))
        for i in range(2):
            users.create(s, owner, {"name": f"Kasir {i}", "role": "cashier", "username": f"kasir{i}", "pin": "123456", "branch_ids": [main]})
        s.commit()
    few = count()
    with SessionLocal() as s:
        set_company(s, a["id"])
        for i in range(2, 20):
            users.create(s, owner, {"name": f"Kasir {i}", "role": "cashier", "username": f"kasir{i}", "pin": "123456", "branch_ids": [main]})
        s.commit()
    assert count() == few, "query count grew with the number of users (N+1)"
    assert few <= 10


def test_qty_filter_never_uses_e_notation():
    from decimal import Decimal

    from app.web import qty

    assert [qty(Decimal(x)) for x in ("300.000", "-36.000", "18.500", "0.250", "10.00")] == ["300", "-36", "18.5", "0.25", "10"]


def test_no_script_inside_title_blocks():
    """A <script> in {% block title %} ends up as text in the browser tab (it happened once on the billing page)."""
    import re
    from pathlib import Path
    bad = [str(f) for f in Path("app/templates").rglob("*.html")
           if re.search(r"{%\s*block title\s*%}(?:(?!{%\s*endblock).)*<script", f.read_text(), re.S)]
    assert bad == []
