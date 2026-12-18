"""Phase 7: report periods, KPIs with comparison, grouped numbers, branch scope, CSV, and no N+1 on report pages."""
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.actor import Actor, Forbidden, NotFound
from app.clock import WIB, now_wib
from app.services import branches, pos, reports, users
from tests.conftest import login_email, login_pin, set_billing
from tests.test_pos import _s, _sell, shop  # noqa: F401  (fixture)


def test_period_math():
    now = datetime(2026, 12, 18, 15, 30, tzinfo=WIB)
    p = reports.period("today", now=now)
    assert (p.first, p.last) == (date(2026, 12, 18), date(2026, 12, 18))
    assert p.start == datetime(2026, 12, 18, tzinfo=WIB) and p.end == now
    # today so far is compared with yesterday up to the same time
    assert p.prev_start == datetime(2026, 12, 17, tzinfo=WIB) and p.prev_end == datetime(2026, 12, 17, 15, 30, tzinfo=WIB)
    p = reports.period("7d", now=now)
    assert p.first == date(2026, 12, 12) and len(p.days) == 7
    assert p.prev_start == datetime(2026, 12, 5, tzinfo=WIB) and p.prev_end == datetime(2026, 12, 11, 15, 30, tzinfo=WIB)
    p = reports.period("month", now=now)
    assert p.first == date(2026, 12, 1) and len(p.days) == 18
    # a finished custom range is compared with the same number of days just before it
    p = reports.period("custom", "2026-11-01", "2026-11-10", now=now)
    assert p.end == datetime(2026, 11, 11, tzinfo=WIB)
    assert p.prev_start == datetime(2026, 10, 22, tzinfo=WIB) and p.prev_end == p.start
    # reversed dates are swapped; a future end is clipped to today
    p = reports.period("custom", "2026-12-20", "2026-12-10", now=now)
    assert (p.first, p.last) == (date(2026, 12, 10), date(2026, 12, 18))
    with pytest.raises(reports.Invalid):
        reports.period("custom", "nope", "", now=now)
    with pytest.raises(reports.Invalid):
        reports.period("custom", "2024-01-01", "2026-12-01", now=now)
    with pytest.raises(reports.Invalid):
        reports.period("custom", "2027-01-01", "2027-01-02", now=now)
    assert reports.period("weird", now=now).preset == "7d"
    assert reports.KpiPair.change(150, 100) == 50.0 and reports.KpiPair.change(5, 0) is None


def _move(owner_engine, sale_id, when: datetime):
    with owner_engine.begin() as c:
        c.execute(text("update sales set sold_at = :t where id = :i"), {"t": when, "i": sale_id})


@pytest.fixture
def sold(shop, owner_engine):
    """Three sales yesterday (one flagged), a voided one today, and one two days ago, at the same branch."""
    a, owner, cashier, ids = shop
    latte, tea = str(ids["latte"]), str(ids["tea"])
    s1, _ = _sell(a["id"], cashier, [{"product_id": latte, "quantity": 2}])
    s2, _ = _sell(a["id"], cashier, [{"product_id": tea, "quantity": 1}], method="qris")
    s3, _ = _sell(a["id"], cashier, [{"product_id": latte, "quantity": 1}, {"product_id": tea, "quantity": 3}], method="transfer", pay={"reference": "TRF-1"})
    s4, _ = _sell(a["id"], cashier, [{"product_id": tea, "quantity": 5}])
    old, _ = _sell(a["id"], cashier, [{"product_id": tea, "quantity": 1}])
    with _s(a["id"]) as s:
        pos.void_sale(s, owner, s4.id, "Salah input")
        s.commit()
    with owner_engine.begin() as c:
        c.execute(text("update sales set price_mismatch = true where id = :i"), {"i": s2.id})
    day = now_wib().replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)  # yesterday 00:00
    _move(owner_engine, s1.id, day + timedelta(hours=9, minutes=5))
    _move(owner_engine, s2.id, day + timedelta(hours=9, minutes=40))
    _move(owner_engine, s3.id, day + timedelta(hours=13))
    _move(owner_engine, old.id, day - timedelta(days=1) + timedelta(hours=1))
    return a, owner, cashier, ids, (s1, s2, s3, s4, old)


def test_report_numbers(sold):
    a, owner, cashier, ids, (s1, s2, s3, s4, old) = sold
    with _s(a["id"]) as s:
        p = reports.period("7d")
        k = reports.kpis(s, owner, p)
        assert k.now.transactions == 4  # the void is left out
        assert k.now.sales == s1.total + s2.total + s3.total + old.total
        assert k.now.items == Decimal(2 + 1 + 1 + 3 + 1)
        assert k.now.flagged == 1
        assert k.now.basket == round(k.now.sales / 4)
        assert k.before.transactions == 0 and k.changes()["sales"] is None
        daily = reports.daily(s, owner, p)
        assert len(daily) == 7 and [d for d, _, _ in daily] == p.days
        assert daily[-1][1:] == (0, 0)  # today: only the void
        assert daily[-2][1:] == (s1.total + s2.total + s3.total, 3)
        assert daily[-3][1:] == (old.total, 1)
        assert sum(n for _, _, n in daily[:-3]) == 0
        methods = {m: (v, n) for m, v, n in reports.by_method(s, owner, p)}
        assert methods == {"cash": (s1.total + old.total, 2), "qris": (s2.total, 1), "transfer": (s3.total, 1)}
        hours, grid = reports.by_hour(s, owner, p)
        assert hours[9][1:] == (s1.total + s2.total, 2) and hours[13][1:] == (s3.total, 1) and hours[1][1:] == (old.total, 1)
        assert sum(map(sum, grid)) == k.now.sales
        assert grid[(now_wib() - timedelta(days=1)).isoweekday() - 1][9] == s1.total + s2.total
        top = reports.top_products(s, owner, p)
        assert [(n, q) for n, _, q, _ in top] == [("Latte", Decimal(3)), ("Teh", Decimal(5))]
        (b, total, n), = reports.by_branch(s, owner, p)
        assert b.id == ids["branch"] and (total, n) == (k.now.sales, 4)
        # "today" as seen at 23:00 yesterday, against the day before up to 23:00
        late = (now_wib() - timedelta(days=1)).replace(hour=23, minute=0, second=0, microsecond=0)
        t = reports.kpis(s, owner, reports.period("today", now=late))
        assert t.now.transactions == 3 and t.before.transactions == 1
        assert t.changes()["transactions"] == 200.0
        csv = reports.csv_text("method", reports.by_method(s, owner, p), lambda k, **kw: k)
        assert csv.splitlines()[0] == "sale.payment,rep.sales,rep.transactions"
        assert f"pay.cash,{s1.total + old.total},2" in csv


def test_report_scope(sold):
    a, owner, cashier, ids, _ = sold
    with _s(a["id"]) as s:
        other = branches.create(s, owner, {"name": "Dua", "code": "DUA"}).id
        mid = users.create(s, owner, {"name": "Mira", "role": "manager", "email": f"m-{a['code']}@example.test",
                                      "password": "manager123", "branch_ids": [str(other)]}).id
        s.commit()
        mgr = Actor(kind="user", id=mid, name="Mira", role="manager", company_id=a["id"], branch_ids={other})
        p = reports.period("7d")
        assert reports.kpis(s, mgr, p).now.transactions == 0
        assert reports.by_branch(s, mgr, p) == [] and reports.top_products(s, mgr, p) == []
        assert reports.kpis(s, mgr, p, other).now.transactions == 0
        with pytest.raises(NotFound):
            reports.kpis(s, mgr, p, ids["branch"])
        assert reports.kpis(s, owner, p, other).now.transactions == 0
        assert reports.kpis(s, owner, p, ids["branch"]).now.transactions == 4
        with pytest.raises(Forbidden):
            reports.kpis(s, cashier, p)
        assert reports.dashboard(s, cashier) is None


def test_report_pages(client, sold, make_company):
    a, owner, cashier, ids, (s1, *_rest) = sold
    login_pin(client, a["code"], "kasir1", "123456")
    assert client.get("/reports").status_code == 403
    assert client.get("/reports.csv").status_code == 403
    assert 'data-chart="chart-trend"' not in client.get("/dashboard").text
    client.cookies.clear()
    login_email(client, a["email"], a["password"])
    r = client.get("/reports?preset=7d")
    assert r.status_code == 200
    html = r.text
    for chart in ("chart-daily", "chart-method", "chart-hour", "chart-heat"):
        assert f'data-chart="{chart}"' in html
    assert 'data-chart="chart-branch"' not in html  # one branch: no per-branch chart
    assert "Latte" in html and "/sales?flagged=1" in html
    r = client.get(f"/reports.csv?section=products&preset=7d&branch={ids['branch']}")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert r.text.startswith("\ufeff") and "Latte" in r.text and "-PST.csv" in r.headers["content-disposition"]
    r = client.get("/reports?preset=custom&start=bad&end=")
    assert r.status_code == 200 and "Isi tanggal mulai dan selesai." in r.text
    dash = client.get("/dashboard").text
    assert 'data-chart="chart-trend"' in dash and "Lihat sebagai tabel" in dash
    # another company sees none of it
    b = make_company()
    client.cookies.clear()
    login_email(client, b["email"], b["password"])
    html = client.get("/reports?preset=7d").text
    assert "Latte" not in html and str(ids["branch"]) not in html
    assert "Latte" not in client.get("/reports.csv?section=products&preset=30d").text


def test_report_pages_have_no_n_plus_1(client, shop):
    a, owner, cashier, ids = shop
    set_billing(a["id"], billing_exempt=True)  # more branches than the trial allows
    login_email(client, a["email"], a["password"])

    def count(url):
        r = client.get(url)
        assert r.status_code == 200, url
        return int(r.headers["X-Query-Count"])

    with _s(a["id"]) as s:
        branches.create(s, owner, {"name": "Cabang X", "code": "CX"})
        s.commit()
    _sell(a["id"], cashier, [{"product_id": str(ids["tea"]), "quantity": 1}])
    urls = ("/reports?preset=30d", "/reports?preset=today", "/dashboard")
    few = {u: count(u) for u in urls}
    with _s(a["id"]) as s:
        for i in range(3):
            branches.create(s, owner, {"name": f"Cabang {i}", "code": f"C{i}"})
        s.commit()
    for i in range(12):
        _sell(a["id"], cashier, [{"product_id": str(ids["latte" if i % 2 else "tea"]), "quantity": 1 + i % 3}],
              method=("cash", "qris", "transfer")[i % 3], pay={"reference": f"R{i}"})
    for u, n in few.items():
        assert count(u) == n, f"{u}: query count grew (N+1)"
        assert n <= 25, (u, n)
