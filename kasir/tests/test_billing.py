"""Phase 8: sign-up, subscription states, plan limits, invoices + admin confirmation, support mode, guards in the DB."""
import uuid
from datetime import datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.actor import Actor, Forbidden, Invalid
from app.clock import WIB, now_wib
from app.db import SessionLocal, set_company
from app.models import Company, Invoice
from app.services import billing, branches, shifts, users
from tests.conftest import login_email, post, set_billing
from tests.test_auth import _owner_actor
from tests.test_offline import _create, _offline
from tests.test_pos import _s, _sell, shop  # noqa: F401  (fixture)

ADMIN_EMAIL, ADMIN_PW = "billing-admin@example.test", "adminpass1"


@pytest.fixture
def admin_client(client, owner_engine):
    from app.security import hash_secret

    with owner_engine.begin() as c:
        c.execute(text("insert into platform_admins (email, name, password_hash) values (:e, 'Billing Admin', :h) "
                       "on conflict do nothing"), {"e": ADMIN_EMAIL, "h": hash_secret(ADMIN_PW)})
    login_email(client, ADMIN_EMAIL, ADMIN_PW)
    return client


def _co(**kw) -> Company:
    base = dict(billing_exempt=False, paid_until=None, trial_ends_at=now_wib() + timedelta(days=10), plan_code="basic")
    return Company(**{**base, **kw})


def test_subscription_states():
    now = datetime(2026, 12, 18, 12, tzinfo=WIB)
    assert billing.subscription(_co(billing_exempt=True), now).state == "exempt"
    s = billing.subscription(_co(trial_ends_at=now + timedelta(days=3)), now)
    assert (s.state, s.plan_code, s.can_sell) == ("trial", "pro", True)  # trial always has the Pro limits
    # a trial that ends goes straight to expired (grace is for paid periods)
    assert billing.subscription(_co(trial_ends_at=now - timedelta(minutes=1)), now).state == "expired"
    s = billing.subscription(_co(paid_until=now + timedelta(days=30)), now)
    assert (s.state, s.plan_code) == ("active", "basic")
    s = billing.subscription(_co(paid_until=now - timedelta(days=13)), now)
    assert s.state == "grace" and s.can_sell
    s = billing.subscription(_co(paid_until=now - timedelta(days=14, seconds=1)), now)
    assert s.state == "expired" and not s.can_sell
    # banners: nothing early on, violet a week before the end, red in grace / expired
    assert billing.subscription(_co(trial_ends_at=now_wib() + timedelta(days=10))).banner is None
    soon = billing.subscription(_co(trial_ends_at=now_wib() + timedelta(days=3)))
    assert soon.banner == "soon" and soon.days_left == 3
    assert billing.subscription(_co(paid_until=now_wib() - timedelta(days=1))).banner == "grace"
    assert billing.subscription(_co(trial_ends_at=now_wib() - timedelta(days=1))).banner == "expired"
    assert [billing.FACTOR[m] for m in billing.MONTHS] == [1, 3, 10]


def test_app_login_cannot_change_billing(make_company):
    a = make_company()
    with SessionLocal() as s:
        set_company(s, a["id"])
        trial = s.scalar(text("select trial_ends_at from companies"))
        assert trial > now_wib() + timedelta(days=13)
        # the trigger quietly keeps billing columns as they were
        s.execute(text("update companies set billing_exempt = true, paid_until = now() + interval '5 years', "
                       "plan_code = 'business', status = 'suspended', trial_ends_at = now() + interval '9 years', name = 'Baru'"))
        s.commit()
        row = s.execute(text("select billing_exempt, paid_until, plan_code, status, trial_ends_at, name from companies")).one()
        assert row == (False, None, "pro", "active", trial, "Baru")
        # platform functions refuse a session that is not a platform admin
        with pytest.raises(DBAPIError, match="not a platform admin"):
            s.execute(text("select platform_update_company(:h, :c, 'business', true, false)"),
                      {"h": uuid.uuid4().hex, "c": a["id"]})
        s.rollback()
        with pytest.raises(DBAPIError, match="not a platform admin"):
            s.execute(text("select * from platform_list_invoices(:h)"), {"h": uuid.uuid4().hex})


def test_invoice_rules_in_the_database(make_company):
    a = make_company()
    owner = _owner_actor(a["id"])
    with _s(a["id"]) as s:
        inv = billing.create_invoice(s, owner, {"plan_code": "basic", "months": "12"})
        s.commit()
        assert inv.number == f"INV-{a['code'].upper()}-0001" and inv.amount == 99000 * 10 and inv.status == "open"
        # the app cannot mark it paid, change the amount, or delete it
        for sql in ("update invoices set status = 'paid', paid_at = now()", "update invoices set amount = 1",
                    "update invoices set period_end = now() + interval '9 years'", "delete from invoices"):
            with pytest.raises(DBAPIError):
                s.execute(text(sql))
            s.rollback()
        # an insert with a made-up amount / status is corrected by the database
        s.execute(text("insert into invoices (company_id, number, plan_code, months, amount, status) "
                       "values (:c, 'X', 'pro', 3, 1, 'paid')"), {"c": a["id"]})
        row = s.execute(text("select number, amount, status from invoices where months = 3")).one()
        assert row == (f"INV-{a['code'].upper()}-0002", 249000 * 3, "open")
        s.commit()
        with pytest.raises(Invalid):
            billing.create_invoice(s, owner, {"plan_code": "gold", "months": "2"})
        billing.create_invoice(s, owner, {"plan_code": "pro", "months": "1"})
        with pytest.raises(Invalid, match="too_many_open"):
            billing.create_invoice(s, owner, {"plan_code": "pro", "months": "1"})


def test_plan_limits(make_company):
    a = make_company()
    owner = _owner_actor(a["id"])
    with _s(a["id"]) as s:
        for i in range(2):  # trial = Pro: 3 branches
            branches.create(s, owner, {"name": f"Cabang {i}", "code": f"CB{i}"})
        s.commit()
        with pytest.raises(Invalid, match="limit_branches"):
            branches.create(s, owner, {"name": "Empat", "code": "EMPAT"})
        s.rollback()
        off = branches.create(s, owner, {"name": "Arsip", "code": "ARSIP", "active": False})  # inactive is free
        s.commit()
        with pytest.raises(Invalid, match="limit_branches"):
            branches.update(s, owner, off.id, {"name": "Arsip", "code": "ARSIP", "active": True})
        s.rollback()
        assert billing.usage(s, owner).branches == 3
    set_billing(a["id"], billing_exempt=True)
    with _s(a["id"]) as s:
        branches.create(s, owner, {"name": "Lima", "code": "LIMA"})
        s.commit()
        assert billing.usage(s, owner).max_branches is None
    set_billing(a["id"], billing_exempt=False, paid_until=now_wib() + timedelta(days=20), plan_code="basic")
    with _s(a["id"]) as s:  # basic: 5 users (owner + 4)
        for i in range(4):
            users.create(s, owner, {"name": f"Staf {i}", "role": "staff", "username": f"staf{i}", "pin": "123456",
                                    "branch_ids": [str(s.scalar(text("select id from branches limit 1")))]})
        s.commit()
        with pytest.raises(Invalid, match="limit_users"):
            users.create(s, owner, {"name": "Staf 9", "role": "staff", "username": "staf9", "pin": "123456",
                                    "branch_ids": [str(s.scalar(text("select id from branches limit 1")))]})


def test_expired_blocks_new_sales_but_keeps_offline_ones(shop):
    a, owner, cashier, ids = shop
    tea = str(ids["tea"])
    _sell(a["id"], cashier, [{"product_id": tea, "quantity": 1}])
    set_billing(a["id"], trial_ends_at=now_wib() - timedelta(hours=1))
    with pytest.raises(Invalid, match="billing_expired"):
        _sell(a["id"], cashier, [{"product_id": tea, "quantity": 1}])
    # a sale made offline before the block still syncs
    sale, created = _create(a["id"], cashier, _offline(ids, [{"product_id": tea, "quantity": 1, "unit_price": 8000}], total=8000))
    assert created and sale.offline
    with _s(a["id"]) as s:
        shifts.close_shift(s, cashier, ids["shift"], {"counted_cash": "0"})
        s.commit()
        with pytest.raises(Invalid, match="billing_expired"):
            shifts.open_shift(s, cashier, {"branch_id": str(ids["branch"]), "opening_cash": "0"})
    # grace (paid period just ended) still sells
    set_billing(a["id"], paid_until=now_wib() - timedelta(days=2))
    with _s(a["id"]) as s:
        shifts.open_shift(s, cashier, {"branch_id": str(ids["branch"]), "opening_cash": "0"})
        s.commit()


def test_owner_invoice_flow_and_admin_confirm(admin_client, make_company):
    a = make_company()
    owner = _owner_actor(a["id"])
    with _s(a["id"]) as s:
        trial_end = s.scalar(text("select trial_ends_at from companies"))
        inv = billing.create_invoice(s, owner, {"plan_code": "basic", "months": "3"})
        billing.claim(s, owner, inv.id, "BCA 18 Des")
        s.commit()
        inv_id = inv.id
    client = admin_client
    html = client.get("/platform/invoices").text
    assert inv.number in html and "BCA 18 Des" in html
    assert "/platform/invoices" in client.get("/platform").text  # claims waiting banner
    # reject sends it back to open, then confirm
    assert post(client, f"/platform/invoices/{inv_id}/reject").status_code == 303
    with _s(a["id"]) as s:
        assert s.get(Invoice, inv_id).status == "open"
        billing.claim(s, owner, inv_id, "")
        s.commit()
    assert post(client, f"/platform/invoices/{inv_id}/confirm").status_code == 303
    with _s(a["id"]) as s:
        inv = s.get(Invoice, inv_id)
        c = s.get(Company, a["id"])
        # paying during the trial adds the months after the trial, not from today
        assert inv.status == "paid" and inv.period_start == trial_end
        assert c.paid_until == inv.period_end and c.plan_code == "basic"
        assert 89 <= (c.paid_until - trial_end).days <= 92
        assert billing.subscription(c).state == "active"
        actions = set(s.scalars(text("select action from audit_log where entity = 'invoice'")))
        assert actions == {"create", "claim", "confirm", "reject"}
        with pytest.raises(Invalid):
            billing.cancel(s, owner, inv_id)
    # confirming twice does nothing
    r = post(client, f"/platform/invoices/{inv_id}/confirm")
    assert r.status_code == 303
    with _s(a["id"]) as s:
        assert s.get(Company, a["id"]).paid_until == inv.period_end


def test_owner_billing_pages(client, make_company):
    a = make_company()
    login_email(client, a["email"], a["password"])
    html = client.get("/billing").text
    assert "Uji coba" in html and "Rp 249.000" in html and "1 / 3" in html
    r = post(client, "/billing/invoices", {"plan_code": "pro", "months": "12"})
    assert r.status_code == 303
    inv_url = r.headers["location"]
    html = client.get(inv_url).text
    assert "Rp 2.490.000" in html and "Saya sudah bayar" in html and "belum diisi" in html  # no bank set yet
    assert post(client, inv_url + "/claim", {"reference": "x" * 81}).status_code == 422
    assert post(client, inv_url + "/claim", {"reference": "BCA"}).status_code == 303
    assert "Menunggu konfirmasi" in client.get(inv_url).text
    assert post(client, inv_url + "/cancel").status_code == 303
    assert "Dibatalkan" in client.get("/billing").text
    assert post(client, "/billing/invoices", {"plan_code": "pro", "months": "2"}).status_code == 422
    # another company cannot see the invoice
    b = make_company()
    client.cookies.clear()
    login_email(client, b["email"], b["password"])
    assert client.get(inv_url).status_code == 404
    assert post(client, inv_url + "/claim").status_code == 404


def test_banners_and_expired_pos(client, shop):
    a, owner, cashier, ids = shop
    set_billing(a["id"], trial_ends_at=now_wib() + timedelta(days=2))
    login_email(client, a["email"], a["password"])
    assert "Uji coba gratis berakhir dalam 2 hari" in client.get("/dashboard").text
    set_billing(a["id"], trial_ends_at=now_wib() - timedelta(days=1))
    html = client.get("/dashboard").text
    assert "Langganan berakhir" in html and 'href="/billing"' in html
    assert client.get("/billing").status_code == 200  # the owner can still see and pay
    from tests.conftest import login_pin

    client.cookies.clear()
    login_pin(client, a["code"], "kasir1", "123456")
    r = client.post("/pos/sales", json={"id": str(uuid.uuid4()), "lines": [{"product_id": str(ids["tea"]), "quantity": 1}],
                                         "payment": {"method": "cash"}},
             headers={"X-CSRF-Token": client.cookies.get("csrftoken")})
    assert r.status_code == 422 and "Langganan berakhir" in r.text
    assert client.get("/billing").status_code == 403


def test_support_mode(admin_client, make_company):
    a = make_company()
    client = admin_client
    assert client.get("/dashboard").status_code == 403
    page = client.get(f"/platform/companies/{a['id']}").text
    assert "Masuk mode dukungan" in page
    r = post(client, f"/platform/companies/{a['id']}/support")
    assert r.status_code == 303 and r.headers["location"] == "/dashboard"
    html = client.get("/dashboard").text
    assert "Mode dukungan" in html and "/support/exit" in html
    assert client.get("/billing").status_code == 200
    assert client.get("/platform").status_code == 404  # leave support mode first
    # employee-only actions are blocked
    r = post(client, "/billing/invoices", {"plan_code": "pro", "months": "1"})
    inv_url = r.headers["location"]
    assert "Saya sudah bayar" not in client.get(inv_url).text
    assert post(client, inv_url + "/claim").status_code == 403
    assert post(client, "/pos/shift", {"branch_id": "x", "opening_cash": "0"}).status_code in (403, 422)
    r = post(client, "/support/exit")
    assert r.status_code == 303 and r.headers["location"] == f"/platform/companies/{a['id']}"
    assert client.get("/dashboard").status_code == 403
    with _s(a["id"]) as s:
        rows = s.execute(text("select action, actor_name from audit_log where entity = 'company' order by id")).all()
        assert [r[0] for r in rows][-2:] == ["support_enter", "support_exit"]
        assert all("(support)" in r[1] for r in rows[-2:])


def test_admin_company_settings_plans_and_bank(admin_client, make_company):
    a = make_company()
    client = admin_client
    html = client.get("/platform").text
    assert a["code"] in html and "Uji coba" in html
    assert post(client, f"/platform/companies/{a['id']}", {"plan_code": "business", "billing_exempt": "1"}).status_code == 303
    assert a["code"] in client.get("/platform?status=exempt").text
    with _s(a["id"]) as s:
        c = s.get(Company, a["id"])
        assert c.billing_exempt and c.plan_code == "business"
        assert s.scalar(text("select count(*) from audit_log where entity = 'billing'")) == 1
    # suspend: the owner can no longer log in
    post(client, f"/platform/companies/{a['id']}", {"plan_code": "business", "suspended": "1"})
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app, base_url="http://testserver", follow_redirects=False) as other:
        assert login_email(other, a["email"], a["password"]).status_code == 403
    post(client, f"/platform/companies/{a['id']}", {"plan_code": "business"})
    # plans and bank details
    assert post(client, "/platform/plans/basic", {"name": "Basic", "price_month": "", "max_branches": "0", "max_users": "5"}).status_code == 422
    assert post(client, "/platform/plans/basic", {"name": "Basic", "price_month": "109.000", "max_branches": "1", "max_users": "6"}).status_code == 303
    assert post(client, "/platform/bank", {"bank_name": "Bank Contoh", "account_no": "000-TEST-000", "account_holder": "PT Contoh",
                                           "note": "Contoh saja"}).status_code == 303
    try:
        owner = _owner_actor(a["id"])
        set_billing(a["id"], billing_exempt=False)
        with _s(a["id"]) as s:
            inv = billing.create_invoice(s, owner, {"plan_code": "basic", "months": "1"})
            s.commit()
            assert inv.amount == 109000
        b_client_html = client.get("/platform/invoices").text
        assert inv.number in b_client_html
    finally:
        post(client, "/platform/plans/basic", {"name": "Basic", "price_month": "99.000", "max_branches": "1", "max_users": "5"})
    # owners cannot reach any platform page
    client.cookies.clear()
    login_email(client, a["email"], a["password"])
    for url in ("/platform", "/platform/invoices", "/platform/plans", "/platform/bank", f"/platform/companies/{a['id']}"):
        assert client.get(url).status_code == 403, url
    assert post(client, f"/platform/invoices/{inv.id}/confirm").status_code == 403
    html = client.get(f"/billing/invoices/{inv.id}").text
    assert "000-TEST-000" in html and "PT Contoh" in html


def test_signup(client):
    code = "kopi-" + uuid.uuid4().hex[:6]
    assert client.get(f"/signup/check?code={code}").json() == {"ok": True}
    assert client.get("/signup/check?code=ab").json() == {"ok": False}
    assert client.get("/signup").status_code == 200
    data = {"name": "Kopi Baru", "code": code, "business_type": "coffee", "owner_name": "Ani", "owner_email": f"{code}@example.test",
            "owner_password": "rahasia123", "branch_name": "Pusat", "branch_code": "PST"}
    assert post(client, "/signup", {**data, "owner_password": "short"}).status_code == 422
    assert post(client, "/signup", {**data, "website": "spam"}).status_code == 303  # honeypot: nothing created
    assert client.get(f"/signup/check?code={code}").json() == {"ok": True}
    r = post(client, "/signup", data)
    assert r.status_code == 303 and r.headers["location"].startswith("/dashboard")
    assert client.get(f"/signup/check?code={code}").json() == {"ok": False}
    html = client.get("/billing").text  # logged straight in as the owner
    assert "Uji coba" in html and "Kopi Baru" in client.get("/dashboard").text
    client.cookies.clear()
    r = post(client, "/signup", {**data, "owner_email": "other@example.test"})
    assert r.status_code == 422 and 'aria-invalid="true"' in r.text


def test_support_admin_cannot_claim(make_company):
    a = make_company()
    owner = _owner_actor(a["id"])
    admin = Actor(kind="admin", id=uuid.uuid4(), name="A", role="platform_admin", company_id=a["id"])
    with _s(a["id"]) as s:
        inv = billing.create_invoice(s, owner, {"plan_code": "pro", "months": "1"})
        with pytest.raises(Forbidden):
            billing.claim(s, admin, inv.id, "")
