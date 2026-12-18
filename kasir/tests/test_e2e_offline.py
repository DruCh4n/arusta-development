"""Phase 5 end-to-end, in a real browser against a live server:
open the POS, lose the internet, reload (served by the service worker), make 5 sales, reconnect,
and check that every sale reached the database exactly once, even when the first answer is lost on the way back.

Needs the `playwright` package and Chromium (`python -m playwright install chromium`); skipped otherwise.
"""
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from sqlalchemy import text

from app.db import SessionLocal, set_company
from app.services import catalog, shifts
from tests.test_auth import _add_cashier, _owner_actor
from tests.test_pos import _cashier

sync_api = pytest.importorskip("playwright.sync_api")

ROOT = Path(__file__).resolve().parent.parent
LOCAL_CHROMIUM = "/opt/pw-browsers/chromium"  # pre-installed browser in the dev container


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def live_server():
    port = _free_port()
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
                            cwd=ROOT, env=os.environ.copy(), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    url = f"http://localhost:{port}"  # localhost: service workers need a secure context
    for _ in range(100):
        try:
            if httpx.get(url + "/healthz", timeout=1).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.1)
    else:
        proc.kill()
        pytest.fail("server did not start: " + proc.stderr.read().decode()[-2000:])
    yield url
    proc.terminate()
    proc.wait(10)


def _badge(page):
    return page.get_by_test_id("outbox-badge")


def test_five_offline_sales_arrive_exactly_once(live_server, make_company):
    a = make_company()
    owner = _owner_actor(a["id"])
    _add_cashier(a["id"])
    with SessionLocal() as s:
        set_company(s, a["id"])
        catalog.create_product(s, owner, {"name": "Teh", "price": "8000", "unit": "cup", "emoji": "🍵"})
        branch = s.scalar(text("select id from branches"))
        s.commit()
    cashier = _cashier(a["id"])
    with SessionLocal() as s:
        set_company(s, a["id"])
        shifts.open_shift(s, cashier, {"branch_id": str(branch), "opening_cash": "100.000"})
        s.commit()

    # Sign in over HTTP and hand the cookies to the browser.
    with httpx.Client(base_url=live_server) as c:
        c.get("/login")
        r = c.post("/login/pin", data={"company_code": a["code"], "username": "kasir1", "pin": "123456", "next": "/pos",
                                       "csrf_token": c.cookies["csrftoken"]})
        assert r.status_code in (302, 303)
        cookies = [{"name": k, "value": v, "url": live_server} for k, v in c.cookies.items()]

    with sync_api.sync_playwright() as p:
        kw = {"executable_path": LOCAL_CHROMIUM} if os.path.exists(LOCAL_CHROMIUM) else {}
        browser = p.chromium.launch(**kw)
        ctx = browser.new_context(viewport={"width": 1280, "height": 800})
        ctx.add_cookies(cookies)
        page = ctx.new_page()
        page.on("dialog", lambda d: d.accept())

        page.goto(live_server + "/pos")
        page.wait_for_function("navigator.serviceWorker.ready.then(() => true)")
        page.reload()  # now controlled by the service worker, which stores this copy of /pos
        page.wait_for_function("!!navigator.serviceWorker.controller")
        sync_api.expect(_badge(page)).to_have_text("Online")

        # The internet goes away. The POS still opens (from the service worker's copy).
        ctx.set_offline(True)
        page.reload()
        sync_api.expect(page.get_by_role("button", name="Teh")).to_be_visible()

        refs = []
        for i in range(5):
            page.get_by_role("button", name="Teh").click()
            page.locator("aside").get_by_role("button", name="Bayar").click()
            page.get_by_role("button", name="Uang pas").click()
            page.get_by_role("button", name="Konfirmasi").click()
            sync_api.expect(page.get_by_text("Tersimpan offline")).to_be_visible()
            refs.append(page.get_by_test_id("done-receipt-no").inner_text())
            page.get_by_role("button", name="Transaksi baru").click()
            sync_api.expect(_badge(page)).to_have_text(f"{i + 1} menunggu sinkron")
        assert len(set(refs)) == 5 and all(r.startswith("OFF-PST-") for r in refs)

        with SessionLocal() as s:
            set_company(s, a["id"])
            assert s.scalar(text("select count(*) from sales")) == 0  # nothing has arrived yet

        # The first answer from the server is lost on the way back: the sale is stored, the tablet does not know.
        lost = {"n": 0}

        def drop_first_answer(route):
            if lost["n"] == 0:
                lost["n"] += 1
                route.fetch()  # reaches the server
                route.abort("connectionreset")
            else:
                route.continue_()

        page.route("**/pos/sales", drop_first_answer)
        ctx.set_offline(False)
        sync_api.expect(_badge(page)).to_have_text("Online", timeout=45_000)
        assert lost["n"] == 1

        with SessionLocal() as s:
            set_company(s, a["id"])
            rows = s.execute(text("select offline, offline_ref, total, price_mismatch from sales")).all()
            assert len(rows) == 5
            assert all(r.offline and not r.price_mismatch and r.total == 8000 for r in rows)
            assert sorted(r.offline_ref for r in rows) == sorted(refs)
            assert s.scalar(text("select count(*) from payments")) == 5
        browser.close()
