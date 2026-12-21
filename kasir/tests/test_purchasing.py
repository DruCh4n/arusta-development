"""Purchase orders: draft → sent → partial → received / closed / cancelled; stock only moves when goods arrive."""
from datetime import timedelta
from decimal import Decimal
from urllib.parse import unquote

import pytest

from app.actor import Invalid, NotFound
from app.clock import today_wib
from app.models import Branch
from app.services import branches, purchasing, stock, stockdocs
from tests.conftest import csrf, login_email, login_pin
from tests.test_pos import _s, shop  # noqa: F401 - fixture


def _po(cid, owner, ids, **kw):
    data = {"branch_id": str(ids["branch"]), "supplier": "CV Sumber Kopi", "supplier_phone": "0812 3456 7890",
            "expected_on": (today_wib() + timedelta(days=2)).isoformat(),
            "product_ids": [str(ids["beans"]), str(ids["milk"])], "quantities": ["1000", "2000"],
            "unit_costs": ["Rp 250", "20"], **kw}
    with _s(cid) as s:
        po = purchasing.create(s, owner, data)
        s.commit()
        return po


def _status(cid, owner, po_id, action):
    with _s(cid) as s:
        po = purchasing.set_status(s, owner, po_id, action)
        s.commit()
        return po.status


def _receive(cid, owner, ids, po_id, beans, milk=None):
    pids, qtys = [str(ids["beans"])], [beans]
    if milk:
        pids, qtys = pids + [str(ids["milk"])], qtys + [milk]
    with _s(cid) as s:
        d = stockdocs.create(s, owner, "receive", {"branch_id": str(ids["branch"]), "purchase_order_id": str(po_id),
                                                   "product_ids": pids, "quantities": qtys, "unit_costs": ["260", "20"]})
        s.commit()
        return d


def test_order_then_receive_in_parts(shop):
    a, owner, cashier, ids = shop
    cid = a["id"]
    po = _po(cid, owner, ids)
    assert po.status == "draft" and po.number.startswith("PO-") and len(po.lines) == 2
    with _s(cid) as s:
        before = stock.balances(s, ids["branch"]).get(ids["beans"], Decimal(0))
        lines = purchasing.view(s, purchasing.get(s, owner, po.id))
        assert sum(x.amount for x in lines) == 1000 * 250 + 2000 * 20
        wa = purchasing.wa_url("Kopi", s.get(Branch, ids["branch"]), po, lines)
        assert wa.startswith("https://wa.me/6281234567890?text=") and "Biji kopi – 1000 gram" in unquote(wa)
    with _s(cid) as s, pytest.raises(Invalid) as e:  # a draft cannot receive goods
        stockdocs.create(s, owner, "receive", {"branch_id": str(ids["branch"]), "purchase_order_id": str(po.id),
                                               "product_ids": [str(ids["beans"])], "quantities": ["1"]})
    assert e.value.errors == {"lines": "err.po_not_open"}
    assert _status(cid, owner, po.id, "send") == "sent"
    d = _receive(cid, owner, ids, po.id, "600")
    assert d.supplier == "CV Sumber Kopi" and d.purchase_order_id == po.id
    with _s(cid) as s:
        p = purchasing.get(s, owner, po.id)
        assert p.status == "partial"
        assert stock.balances(s, ids["branch"])[ids["beans"]] == before + 600
        assert {x.product.name: x.left for x in purchasing.view(s, p)} == {"Biji kopi": 400, "Susu": 2000}
    _receive(cid, owner, ids, po.id, "400", "2000")
    with _s(cid) as s:
        p = purchasing.get(s, owner, po.id)
        assert p.status == "received" and len(purchasing.receipts(s, p.id)) == 2
    with pytest.raises(Invalid):
        _status(cid, owner, po.id, "close")


def test_rules_edit_cancel_close(shop):
    a, owner, cashier, ids = shop
    cid = a["id"]
    with _s(cid) as s:
        for data, errs in [({"supplier": "X"}, {"supplier": "err.supplier"}),
                           ({"product_ids": [], "quantities": []}, {"lines": "err.doc_empty"}),
                           ({"product_ids": [str(ids["tea"])], "quantities": ["1"]}, {"lines": "err.stock_product"}),
                           ({"quantities": ["0", "1"]}, {"lines": "err.qty"}),
                           ({"supplier_phone": "12"}, {"supplier_phone": "err.phone"}),
                           ({"expected_on": "besok"}, {"expected_on": "err.date"})]:
            base = {"branch_id": str(ids["branch"]), "supplier": "CV Sumber Kopi",
                    "product_ids": [str(ids["beans"]), str(ids["milk"])], "quantities": ["1", "2"]}
            with pytest.raises(Invalid) as e:
                purchasing.create(s, owner, {**base, **data})
            assert e.value.errors == errs, data
            s.rollback()
    po = _po(cid, owner, ids)
    with _s(cid) as s:  # drafts can be edited
        p = purchasing.update(s, owner, po.id, {"supplier": "PT Susu Segar", "product_ids": [str(ids["milk"])],
                                                "quantities": ["500"], "unit_costs": [""]})
        s.commit()
        assert (p.supplier, [ln.quantity for ln in p.lines], p.lines[0].unit_cost) == ("PT Susu Segar", [500], None)
    _status(cid, owner, po.id, "send")
    with _s(cid) as s, pytest.raises(Invalid) as e:
        purchasing.update(s, owner, po.id, {"supplier": "Lain"})
    assert e.value.errors == {"lines": "err.po_not_draft"}
    with _s(cid) as s, pytest.raises(Invalid) as e:  # beans are not on the order any more
        stockdocs.create(s, owner, "receive", {"branch_id": str(ids["branch"]), "purchase_order_id": str(po.id),
                                               "product_ids": [str(ids["beans"])], "quantities": ["1"]})
    assert e.value.errors == {"lines": "err.po_product"}
    with _s(cid) as s:
        d = stockdocs.create(s, owner, "receive", {"branch_id": str(ids["branch"]), "purchase_order_id": str(po.id),
                                                   "product_ids": [str(ids["milk"])], "quantities": ["100"]})
        s.commit()
    with pytest.raises(Invalid):  # something arrived: no cancelling, only closing
        _status(cid, owner, po.id, "cancel")
    assert _status(cid, owner, po.id, "close") == "closed"
    po2 = _po(cid, owner, ids)
    assert _status(cid, owner, po2.id, "cancel") == "cancelled"
    with _s(cid) as s:
        assert [r.po.number for r in purchasing.browse(s, owner, "open")] == []
        assert len(purchasing.browse(s, owner, "all")) == 2
    with _s(cid) as s, pytest.raises(Exception):  # cashiers have no access
        purchasing.browse(s, cashier, "all")


def test_late_and_suggestions(shop):
    a, owner, cashier, ids = shop
    cid = a["id"]
    po = _po(cid, owner, ids, expected_on=(today_wib() - timedelta(days=1)).isoformat())
    _status(cid, owner, po.id, "send")
    with _s(cid) as s:
        assert purchasing.counts(s, owner) == {"open": 1, "late": 1, "draft": 0}
        # beans have a minimum of 100 and nothing in stock: suggest 200 at the last price
        _receive_plain = stockdocs.create(s, owner, "receive", {"branch_id": str(ids["branch"]), "product_ids": [str(ids["beans"])],
                                                                "quantities": ["30"], "unit_costs": ["275"]})
        s.commit()
        sug = {r["product_id"]: r for r in purchasing.suggestions(s, owner, ids["branch"])}
        assert sug[str(ids["beans"])]["quantity"] == "170" and sug[str(ids["beans"])]["unit_cost"] == "275"
        assert str(ids["milk"]) not in sug  # no minimum set


def test_other_branch_manager_cannot_see(shop):
    a, owner, cashier, ids = shop
    cid = a["id"]
    po = _po(cid, owner, ids)
    with _s(cid) as s:
        other = branches.create(s, owner, {"name": "Cabang Dua", "code": "DUA"})
        s.commit()
        from app.actor import Actor
        mgr = Actor(kind="user", id=owner.id, name="M", role="manager", company_id=cid, branch_ids={other.id})
        with pytest.raises(NotFound):
            purchasing.get(s, mgr, po.id)


def test_pages(client, shop):
    a, owner, cashier, ids = shop
    login_email(client, a["email"], "demo12345")
    assert client.get("/purchase-orders").status_code == 200
    r = client.get("/purchase-orders/new")
    assert r.status_code == 200 and 'id="po-data"' in r.text
    h = {"csrf_token": csrf(client)}
    r = client.post("/purchase-orders/new", data={**h, "branch_id": str(ids["branch"]), "supplier": "X",
                                                  "product_ids": str(ids["beans"]), "quantities": "5"})
    assert r.status_code == 422
    r = client.post("/purchase-orders/new", data={**h, "branch_id": str(ids["branch"]), "supplier": "CV Sumber",
                                                  "supplier_phone": "08123456789", "product_ids": str(ids["beans"]),
                                                  "quantities": "1000", "unit_costs": "300"}, follow_redirects=True)
    assert r.status_code == 200 and "wa.me/628123456789" in r.text
    po_id = str(r.url).rstrip("/").split("/")[-1]
    r = client.get(f"/purchase-orders/{po_id}/edit")
    assert r.status_code == 200 and "1E+3" not in r.text
    assert client.get(f"/purchase-orders/{po_id}/print").status_code == 200
    client.post(f"/purchase-orders/{po_id}/status", data={**h, "action": "send"})
    r = client.get(f"/stock/docs/new?kind=receive&po={po_id}")
    assert r.status_code == 200 and f'name="purchase_order_id" value="{po_id}"' in r.text
    assert '"1000"' in r.text and "1E+3" not in r.text  # remaining quantity, written out in full
    r = client.post("/stock/docs/new?kind=receive", data={**h, "branch_id": str(ids["branch"]), "purchase_order_id": po_id,
                                                          "product_ids": str(ids["beans"]), "quantities": "1000"}, follow_redirects=True)
    assert r.status_code == 200 and f"/purchase-orders/{po_id}" in r.text
    assert "chip-emerald" in client.get(f"/purchase-orders/{po_id}").text
    client.cookies.clear()
    login_pin(client, a["code"], "kasir1", "123456")
    assert client.get("/purchase-orders").status_code == 403
