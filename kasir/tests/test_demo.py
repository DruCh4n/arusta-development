"""Phase 10: demo data — realistic, isolated per company, consistent with the database rules, never in production."""
import dataclasses
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text

from app import demo
from app.config import settings
from tests.conftest import login_email, login_pin
from app.services import commission, reminders, optical
from tests.test_auth import _owner_actor
from tests.test_pos import _s


@pytest.fixture(scope="module")
def seeded():
    suffix = "-" + uuid.uuid4().hex[:6]
    made = demo.seed("all", 14, suffix=suffix)
    return suffix, made


def test_refuses_production(monkeypatch):
    monkeypatch.setattr(demo, "settings", dataclasses.replace(settings, env="production"))
    with pytest.raises(demo.DemoRefused):
        demo.seed("all", 3, suffix="-prod")
    monkeypatch.undo()
    with pytest.raises(ValueError):
        demo.seed("kopi", 0, suffix="-zero")


def test_creates_three_companies_once(seeded):
    suffix, made = seeded
    assert set(made) == {"kopi", "optik", "trial"} and all(made.values())
    again = demo.seed("all", 14, suffix=suffix)
    assert again == {"kopi": None, "optik": None, "trial": None}  # left alone


def test_kopi_history_is_consistent(seeded):
    _, made = seeded
    with _s(made["kopi"]) as s:
        assert s.scalar(text("select count(*) from branches")) == 3
        days = s.scalar(text("select count(distinct (sold_at at time zone 'Asia/Jakarta')::date) from sales"))
        assert 13 <= days <= 14
        assert s.scalar(text("select count(*) from sales")) > 14 * 3 * 20
        # paid = total, payments add up, receipt numbers unique per branch
        assert s.scalar(text("""select count(*) from sales s where s.status = 'completed' and
                                s.paid <> (select coalesce(sum(amount), 0) from payments p where p.sale_id = s.id)""")) == 0
        assert s.scalar(text("select count(*) from sales where balance <> 0")) == 0
        # the ledger trigger kept balances equal to the sum of movements, and stock never ends negative
        assert s.scalar(text("""select count(*) from stock_balances b where b.quantity <> (select sum(quantity)
                                from stock_movements m where m.branch_id = b.branch_id and m.product_id = b.product_id)""")) == 0
        assert s.scalar(text("select count(*) from stock_balances where quantity < 0")) == 0
        kinds = set(s.scalars(text("select distinct kind from stock_documents")))
        assert kinds == {"receive", "transfer", "waste", "count"}
        assert s.scalar(text("select count(*) from shifts where closed_at is null")) == 3  # today's shifts are open
        assert s.scalar(text("select count(*) from sale_returns")) == 2  # two customer returns, refunded today
        assert s.scalar(text("select count(*) from cash_moves")) == 4  # cash in on each open shift, one cash out
        assert s.scalar(text("select string_agg(status, ',' order by status) from purchase_orders")) == "draft,partial,sent"
        assert s.scalar(text("select count(*) from sales where discount_approved_by is not null")) == 2
        assert s.scalar(text("select count(*) from attendance_logs")) > 50
        assert s.scalar(text("select count(*) from schedules where day > current_date")) > 0
        # the next sale today continues the receipt numbering
        b = s.scalar(text("select id from branches where code = 'SDR'"))
        last = s.scalar(text("select max(receipt_no) from sales where branch_id = :b and sold_at >= current_date"), {"b": b})
        nxt = s.scalar(text("select next_receipt_number(:b, now())"), {"b": b})
        assert last is None or nxt > last
        s.rollback()


def test_optik_has_every_status(seeded):
    _, made = seeded
    with _s(made["optik"]) as s:
        statuses = set(s.scalars(text("select distinct status from optical_orders")))
        assert {"ordered", "ready", "picked_up"} <= statuses
        assert s.scalar(text("select count(*) from customers")) >= 12
        # picked-up orders are paid in full; cancelled orders have a voided sale
        assert s.scalar(text("""select count(*) from optical_orders o join sales s on s.id = o.sale_id
                                where o.status = 'picked_up' and s.balance > 0""")) == 0
        assert s.scalar(text("""select count(*) from optical_orders o join sales s on s.id = o.sale_id
                                where o.status = 'cancelled' and s.status <> 'void'""")) == 0
        assert s.scalar(text("select count(*) from stock_balances where quantity < 0")) == 0
        assert s.scalar(text("select count(*) from sales where balance > 0")) > 0
        # labs: jobs sent and back, some at the lab now, one late; purchase prices make profit known
        assert s.scalar(text("select count(*) from labs")) == 2
        assert s.scalar(text("select count(*) from optical_orders where lab_received_on is not null")) > 0
        owner = _owner_actor(made["optik"])
        counts = optical.status_counts(s, owner)
        assert counts["at_lab"] >= 1 and counts["lab_late"] >= 1
        done = s.scalar(text("select id from optical_orders where status = 'picked_up' and lab_cost is not null limit 1"))
        p = optical.view(s, owner, done).profit
        assert p.profit is not None and 0 < p.profit < p.revenue
        # remakes / warranty: one still open, their stock came off, no sale behind them
        assert s.scalar(text("select count(*) from optical_remakes")) >= 2
        assert s.scalar(text("select count(*) from optical_remakes where status = 'open'")) == 1
        assert s.scalar(text("""select count(*) from optical_remakes r where not exists (select 1 from stock_movements m
                                where m.ref_type = 'remake' and m.ref_id = r.id)""")) == 0
        assert optical.board(s, owner, "remake")[1]["remake"] == 1
        # reminders: some eye checks are a year old, some contact lenses are running out
        due = reminders.counts(s, owner)
        assert due["eye_check"] >= 1 and due["contact_lens"] >= 1
        # commission: cashiers earned something on packages and lenses
        start = optical.today() - timedelta(days=13)
        assert sum(r.commission for r in commission.report(s, owner, start, optical.today())) > 0


def test_demo_companies_are_isolated(seeded):
    _, made = seeded
    with _s(made["optik"]) as s:
        for t in ("sales", "stock_movements", "attendance_logs", "products"):
            n = s.scalar(text(f"select count(*) from {t} where company_id = :c"), {"c": made["kopi"]})
            assert n == 0, t
    with _s(made["trial"]) as s:
        assert s.scalar(text("select count(*) from sales")) == 0
        assert s.scalar(text("select count(*) from products")) == 3


def test_demo_logins_and_pages(client, seeded):
    suffix, made = seeded
    k = demo.CODES["kopi"] + suffix
    kk = k.replace("-", "")
    login_email(client, f"owner@{kk}.test", demo.PASSWORD)
    for url in ("/dashboard", "/reports?preset=30d", "/stock", "/stock/docs", "/attendance/board", "/sales"):
        assert client.get(url).status_code == 200, url
    client.cookies.clear()
    assert login_pin(client, k, "kasir1", demo.PIN).status_code == 303
    assert "pos-data" in client.get("/pos").text  # today's shift is already open
    client.cookies.clear()
    o = (demo.CODES["optik"] + suffix).replace("-", "")
    login_email(client, f"owner@{o}.test", demo.PASSWORD)
    assert client.get("/orders?status=all").status_code == 200
    client.cookies.clear()
    t = (demo.CODES["trial"] + suffix).replace("-", "")
    login_email(client, f"owner@{t}.test", demo.PASSWORD)
    assert "/billing" in client.get("/dashboard").text  # trial banner


# ── /connect (phone QR) ──────────────────────────────────────────────────
def test_connect_page(client, monkeypatch):
    from app.routes import connect

    monkeypatch.setattr(connect, "tunnel_url", lambda: None)
    r = client.get("/connect")
    assert r.status_code == 200 and "./scripts/phone.sh" in r.text and "data-qr" not in r.text
    monkeypatch.setattr(connect, "tunnel_url", lambda: "https://abc-def.trycloudflare.com")
    r = client.get("/connect")
    assert 'data-qr="https://abc-def.trycloudflare.com"' in r.text and "sementara" in r.text
    # on a real https address (deployed) it shows that address
    monkeypatch.setattr(connect, "tunnel_url", lambda: None)
    r = client.get("/connect", headers={"host": "kasir.example.com", "x-forwarded-proto": "https"})
    assert r.status_code == 200


def test_tunnel_url_reads_cloudflared_metrics(monkeypatch):
    import io

    from app.routes import connect

    monkeypatch.setattr(connect, "settings", dataclasses.replace(settings, tunnel_metrics_url="http://tunnel:2000"))
    replies = {"good": b'{"hostname": "brave-cat.trycloudflare.com"}', "evil": b'{"hostname": "evil.com/x"}'}
    for name, body in replies.items():
        monkeypatch.setattr(connect.urllib.request, "urlopen", lambda *a, body=body, **k: io.BytesIO(body))
        got = connect.tunnel_url()
        assert got == ("https://brave-cat.trycloudflare.com" if name == "good" else None)

    def down(*a, **k):
        raise OSError("no tunnel")

    monkeypatch.setattr(connect.urllib.request, "urlopen", down)
    assert connect.tunnel_url() is None
