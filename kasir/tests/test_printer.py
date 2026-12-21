"""USB receipt printer + cash drawer.

- escpos.js byte checks with node: the drawer kick goes first only when asked; the USB interface picker.
- "Buka laci" (drawer opened without a sale) is written to the activity log and shown on the shift.
- In a real browser with a pretend WebUSB printer: a cash sale prints by itself and kicks the drawer,
  a QRIS sale prints without the kick, and the "Buka laci" button reaches the log.
"""
import json
import os
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest
from sqlalchemy import text

from app.db import SessionLocal, set_company
from app.services import shifts
from tests.conftest import csrf, login_email, login_pin
from tests.test_e2e_offline import LOCAL_CHROMIUM, live_server  # noqa: F401 - fixture
from tests.test_pos import _s, shop  # noqa: F401 - fixture

ROOT = Path(__file__).resolve().parent.parent
JS = ROOT / "app" / "static" / "js" / "escpos.js"
KICK = [27, 112, 0, 25, 250]
NODE = shutil.which("node")


def _node(code: str):
    out = subprocess.run([NODE, "-e", f"const P = require({json.dumps(str(JS))}); console.log(JSON.stringify(({code})))"],
                         capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_escpos_bytes():
    d = "{store: 'Kopi', branch: 'SDR', receipt_no: 'R1', time: 't', cashier: 'Sari', lines: [], subtotal: 0, total: 0, payments: []}"
    with_kick = _node(f"Array.from(P.encode({d}, 58, {{drawer: true}}))")
    plain = _node(f"Array.from(P.encode({d}, 58))")
    assert with_kick[:2] == [27, 64] and with_kick[2:7] == KICK and with_kick[7:] == plain[2:]
    assert not any(plain[i:i + 2] == [27, 112] for i in range(len(plain)))
    assert _node("Array.from(P.drawerBytes())") == [27, 64, *KICK]


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_usb_interface_picker():
    vendor = "{interfaceNumber: 0, alternates: [{alternateSetting: 0, interfaceClass: 255, endpoints: [{direction: 'out', type: 'bulk', endpointNumber: 2}]}]}"
    printer = "{interfaceNumber: 1, alternates: [{alternateSetting: 0, interfaceClass: 7, endpoints: [{direction: 'in', type: 'bulk', endpointNumber: 1}, {direction: 'out', type: 'bulk', endpointNumber: 3}]}]}"
    hid = "{interfaceNumber: 2, alternates: [{alternateSetting: 0, interfaceClass: 3, endpoints: [{direction: 'in', type: 'interrupt', endpointNumber: 4}]}]}"
    assert _node(f"P.usbTarget({{interfaces: [{vendor}, {printer}]}})") == {"iface": 1, "alt": 0, "ep": 3}
    assert _node(f"P.usbTarget({{interfaces: [{vendor}, {hid}]}})") == {"iface": 0, "alt": 0, "ep": 2}
    assert _node(f"P.usbTarget({{interfaces: [{hid}]}})") is None


def test_drawer_log(client, shop):
    a, owner, cashier, ids = shop
    login_pin(client, a["code"], "kasir1", "123456")
    h = {"X-CSRF-Token": csrf(client)}
    assert client.post("/pos/drawer", json={"nope": 1}, headers=h).status_code == 422
    r = client.post("/pos/drawer", json={"shift_id": str(ids["shift"]), "times": ["2001-01-01T00:00:00Z", "bad"]}, headers=h)
    assert r.json() == {"ok": True, "logged": 2}  # odd times become "now"
    with _s(a["id"]) as s:
        rows = shifts.drawer_opens(s, ids["shift"])
        assert len(rows) == 2 and rows[0].by == "Kasir Satu" and not rows[0].offline
        assert s.scalar(text("select count(*) from audit_log where action = 'drawer_open'")) == 2
    client.cookies.clear()
    login_email(client, a["email"], "demo12345")
    page = client.get(f"/shifts/{ids['shift']}").text
    assert 'id="drawer"' in page and page.count("· Kasir Satu") >= 2


def test_drawer_log_other_cashiers_shift_is_refused(client, shop):
    a, owner, cashier, ids = shop
    from tests.test_auth import _add_cashier
    _add_cashier(a["id"], username="kasir2")
    login_pin(client, a["code"], "kasir2", "123456")
    r = client.post("/pos/drawer", json={"shift_id": str(ids["shift"])}, headers={"X-CSRF-Token": csrf(client)})
    assert r.status_code == 404


# ── Real browser with a pretend USB printer ─────────────────────────────────
FAKE_USB = """
window.__printed = [];
const dev = {
  opened: false, configuration: null,
  async open() { this.opened = true; },
  async selectConfiguration() { this.configuration = { interfaces: [{ interfaceNumber: 0, alternates: [{ alternateSetting: 0,
    interfaceClass: 7, endpoints: [{ direction: 'out', type: 'bulk', endpointNumber: 1 }] }] }] }; },
  async claimInterface() {}, async releaseInterface() {}, async selectAlternateInterface() {},
  async transferOut(ep, data) { window.__printed.push(Array.from(data)); return { status: 'ok' }; },
};
let granted = localStorage.getItem('fake.usb') === '1';
Object.defineProperty(navigator, 'usb', { value: {
  async getDevices() { return granted ? [dev] : []; },
  async requestDevice() { granted = true; localStorage.setItem('fake.usb', '1'); return dev; },
} });
"""


def _jobs(page) -> list[list[int]]:
    return page.evaluate("window.__printed")


def _has_kick(job: list[int]) -> bool:
    return any(job[i:i + 5] == KICK for i in range(len(job)))


def test_browser_usb_printer_and_drawer(live_server, shop):
    sync_api = pytest.importorskip("playwright.sync_api")
    a, owner, cashier, ids = shop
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
        ctx.add_init_script(FAKE_USB)
        page = ctx.new_page()
        page.goto(live_server + "/pos")

        page.get_by_test_id("printer-button").click()
        sync_api.expect(page.get_by_test_id("printer-status")).to_contain_text("Belum ada printer")
        page.get_by_test_id("connect-usb").click()
        sync_api.expect(page.get_by_test_id("printer-status")).to_contain_text("Printer siap")
        assert _jobs(page) == [[27, 64]]
        page.get_by_test_id("open-drawer").click()
        sync_api.expect(page.get_by_text("Laci dibuka")).to_be_visible()
        assert _jobs(page)[-1] == [27, 64, *KICK]
        page.keyboard.press("Escape")

        page.reload()  # the printer is remembered by the browser
        for pick, confirm, kick in ((("button", "Uang pas"), "Konfirmasi", True), (("radio", "QRIS"), "Sudah dibayar", False)):
            n = len(_jobs(page))
            page.get_by_role("button", name="Teh").click()
            page.locator("aside").get_by_role("button", name="Bayar").click()
            page.get_by_role(pick[0], name=pick[1], exact=True).click()
            page.get_by_role("button", name=confirm).click()
            sync_api.expect(page.get_by_test_id("done-printed")).to_be_visible()
            jobs = _jobs(page)
            assert len(jobs) == n + 1 and _has_kick(jobs[-1]) is kick, pick
            assert bytes(jobs[-1]).find(b"TOTAL") > 0
            page.get_by_role("button", name="Transaksi baru").click()
        browser.close()
    with SessionLocal() as s:
        set_company(s, a["id"])
        assert s.scalar(text("select count(*) from audit_log where action = 'drawer_open'")) == 1
        assert s.scalar(text("select count(*) from sales")) == 2
