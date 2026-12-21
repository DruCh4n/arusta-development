"""WhatsApp reminders: yearly eye check and contact-lens rebuy, sent by hand, never twice for the same exam/purchase."""
import urllib.parse
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.actor import Invalid
from app.main import app
from app.services import catalog, optical, reminders
from tests.conftest import login_email, login_pin, post
from tests.test_optical import _order, optik  # noqa: F401 - fixture
from tests.test_pos import _s


def _later(monkeypatch, days):
    real = optical.today()
    monkeypatch.setattr(optical, "today", lambda: real + timedelta(days=days))


def _softlens(cid, owner, days="30"):
    with _s(cid) as s:
        p = catalog.create_product(s, owner, {"name": "Softlens Bulanan", "price": "120.000", "unit": "pasang",
                                               "tracks_stock": False, "repurchase_days": days})
        s.commit()
        return p.id


def test_rebuy_days_on_products(optik):
    a, owner, _, _ = optik
    with _s(a["id"]) as s:
        with pytest.raises(Invalid) as e:
            catalog.create_product(s, owner, {"name": "Softlens", "price": "1", "unit": "pcs", "repurchase_days": "0"})
        assert e.value.errors == {"repurchase_days": "err.repurchase_days"}
        model = catalog.create_product(s, owner, {"name": "Softlens Warna", "price": "150.000", "unit": "pasang",
                                                   "repurchase_days": "30"})
        catalog.add_variants(s, owner, model.id, {"colors": "Abu, Coklat", "price": "150.000"})
        catalog.update_product(s, owner, model.id, {"name": "Softlens Warna", "price": "150.000", "unit": "pasang",
                                                    "repurchase_days": "60"})
        s.commit()
        assert {v.repurchase_days for v in catalog.variants(s, model.id)} == {60}  # variants follow the model


def test_eye_check_after_a_year(optik, monkeypatch):
    a, owner, cashier, ids = optik
    cid = a["id"]
    with _s(cid) as s:
        assert reminders.due(s, cashier)["eye_check"] == []  # the exam was today
    _later(monkeypatch, 360)  # a week before the year is up, it shows
    with _s(cid) as s:
        [d] = reminders.due(s, cashier)["eye_check"]
        assert d.customer.id == ids["customer"] and d.basis_on == optical.today() - timedelta(days=360)
        assert reminders.counts(s, cashier) == {"eye_check": 1, "contact_lens": 0}
        url = reminders.wa_url(f"Test {a['code']}", d)
        assert url.startswith("https://wa.me/6281234567890?text=")
        assert "pemeriksaan mata terakhir" in urllib.parse.unquote(url)
        _, link = reminders.handle(s, cashier, d.key, "sent")
        s.commit()
        assert link == url
        assert reminders.due(s, cashier)["eye_check"] == []  # never twice for the same exam
        with pytest.raises(Invalid):
            reminders.handle(s, cashier, d.key, "sent")
        assert [h.reminder.action for h in reminders.recent(s, owner)] == ["sent"]


def test_contact_lens_rebuy_and_opt_out(optik, monkeypatch):
    a, owner, cashier, ids = optik
    cid = a["id"]
    lens = _softlens(cid, owner)
    _order(cid, cashier, ids, lines=[{"product_id": str(lens), "quantity": 3}], dp="360000")  # 3 pairs → 90 days
    _later(monkeypatch, 80)
    with _s(cid) as s:
        assert reminders.due(s, cashier)["contact_lens"] == []
    _later(monkeypatch, 4)  # 84 days in: due within a week
    with _s(cid) as s:
        [d] = reminders.due(s, cashier)["contact_lens"]
        assert d.product.id == lens and d.quantity == 3 and (d.due_on - d.basis_on).days == 90
        assert "Softlens Bulanan" in reminders.message("Optik", d)
        reminders.handle(s, cashier, d.key, "skipped")
        s.commit()
        assert reminders.due(s, cashier)["contact_lens"] == []
    # A customer who does not want reminders gets none (the eye check would be due by now too).
    _later(monkeypatch, 400)
    with _s(cid) as s:
        assert len(reminders.due(s, cashier)["eye_check"]) == 1
        reminders.set_opt_out(s, cashier, ids["customer"], True)
        s.commit()
        assert reminders.due(s, cashier) == {"eye_check": [], "contact_lens": []}


def test_reminder_pages(optik, monkeypatch):
    a, owner, cashier, ids = optik
    cid = a["id"]
    k = TestClient(app)
    login_pin(k, a["code"], "kasir1", "123456")
    assert "Belum ada yang perlu diingatkan" in k.get("/reminders").text
    _later(monkeypatch, 365)
    r = k.get("/reminders")
    assert r.status_code == 200 and "Rina Wati" in r.text and 'target="_blank"' in r.text
    with _s(cid) as s:
        key = reminders.due(s, cashier)["eye_check"][0].key
    r = post(k, "/reminders/send", {"key": key}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("https://wa.me/62")
    r = post(k, "/reminders/send", {"key": key}, follow_redirects=False)  # already handled: back to the list
    assert r.status_code == 303 and r.headers["location"] == "/reminders"
    assert "Rina Wati" in k.get("/reminders?kind=history").text
    c = TestClient(app)
    login_email(c, a["email"], "demo12345")
    assert c.get("/").status_code == 200 and "/reminders" in c.get("/").text
    r = c.get(f"/customers/{ids['customer']}/edit")
    assert 'name="reminders_off"' in r.text
    r = c.get("/products/new")
    assert 'name="repurchase_days"' in r.text
