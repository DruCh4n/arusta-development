// ESC/POS receipt printing for cheap 58/80 mm thermal printers, over WebUSB, Web Serial (USB/COM) or Web Bluetooth,
// plus the cash drawer plugged into the printer (RJ11 "DK" port). Works in Chrome/Edge on Android tablets and laptops.
// The printer chosen once is remembered by the browser (per device); settings live in localStorage.
// encode(), drawerBytes() and usbTarget() are pure and are unit-tested (tests/test_printer.py, with node).
(function () {
  const ESC = 0x1b, GS = 0x1d;
  const fmt = (n) => 'Rp' + String(Math.round(n || 0)).replace(/\B(?=(\d{3})+(?!\d))/g, '.');
  const ascii = (s) => String(s || '').normalize('NFKD').replace(/[\u0300-\u036f]/g, '').replace(/[^\x20-\x7e\n]/g, '?');
  const METHOD = { cash: 'Tunai', qris: 'QRIS', transfer: 'Transfer', card: 'Kartu' };

  function wrap(text, cols) {
    const out = [];
    for (const para of ascii(text).split('\n')) {
      let line = '';
      for (const word of para.split(' ')) {
        if ((line + (line ? ' ' : '') + word).length > cols) { if (line) out.push(line); line = word.slice(0, cols); }
        else line += (line ? ' ' : '') + word;
      }
      out.push(line);
    }
    return out;
  }
  const lr = (l, r, cols) => { l = ascii(l); r = ascii(r); const room = cols - r.length - 1; return (l.length > room ? l.slice(0, room) : l).padEnd(room) + ' ' + r; };

  // Drawer kick: pulse pin 2 for 50 ms on, 500 ms off (ESC p 0 25 250), the standard for drawers on the printer's DK port.
  const KICK = [ESC, 0x70, 0x00, 25, 250];
  const drawerBytes = () => new Uint8Array([ESC, 0x40, ...KICK]);

  function encode(d, width, opts) {
    const cols = width === 80 ? 48 : 32;
    const bytes = [];
    const raw = (...b) => bytes.push(...b);
    const line = (s = '') => { for (const ch of ascii(s)) bytes.push(ch.charCodeAt(0)); bytes.push(0x0a); };
    const rule = () => line('-'.repeat(cols));
    raw(ESC, 0x40);                               // init
    if (opts && opts.drawer) raw(...KICK);        // open the drawer first, while the receipt prints
    raw(ESC, 0x61, 1);                            // center
    raw(GS, 0x21, 0x11); wrap(d.store, cols / 2).forEach((s) => line(s)); raw(GS, 0x21, 0x00);
    line(d.branch);
    if (d.address) wrap(d.address, cols).forEach((s) => line(s));
    if (d.header) wrap(d.header, cols).forEach((s) => line(s));
    raw(ESC, 0x61, 0);                            // left
    rule();
    line(lr(d.receipt_no, '', cols).trimEnd());
    line(lr(d.time, d.cashier, cols));
    if (d.status === 'void') { raw(ESC, 0x61, 1); line('*** BATAL / VOID ***'); raw(ESC, 0x61, 0); }
    if (d.offline_note) { raw(ESC, 0x61, 1); wrap(d.offline_note, cols).forEach((s) => line(s)); raw(ESC, 0x61, 0); }
    rule();
    for (const l of d.lines) {
      wrap(l.name, cols).forEach((s) => line(s));
      line(lr('  ' + l.qty + ' x ' + fmt(l.price), fmt(l.total + l.discount), cols));
      if (l.discount) line(lr('  Diskon', '-' + fmt(l.discount), cols));
    }
    rule();
    line(lr('Subtotal', fmt(d.subtotal), cols));
    if (d.order_discount) line(lr('Diskon', '-' + fmt(d.order_discount), cols));
    if (d.tax_label) line(lr(d.tax_label + (d.tax_mode === 'inclusive' ? ' (termasuk)' : ''), fmt(d.tax), cols));
    raw(ESC, 0x45, 1); line(lr('TOTAL', fmt(d.total), cols)); raw(ESC, 0x45, 0);
    for (const p of d.payments) {
      line(lr(METHOD[p.method] || p.method, fmt(p.tendered || p.amount), cols));
      if (p.reference) line('  Ref: ' + p.reference);
    }
    if (d.change) line(lr('Kembali', fmt(d.change), cols));
    if (d.balance) line(lr('Sisa bayar', fmt(d.balance), cols));
    rule();
    raw(ESC, 0x61, 1);
    if (d.footer) wrap(d.footer, cols).forEach((s) => line(s));
    raw(ESC, 0x64, 4);                            // feed 4 lines
    raw(GS, 0x56, 0x42, 0x00);                    // partial cut (ignored by printers without a cutter)
    return new Uint8Array(bytes);
  }

  let bt = null;  // remembered Bluetooth characteristic for this page
  const BT_SERVICES = ['000018f0-0000-1000-8000-00805f9b34fb', 'e7810a71-73ae-499d-8c15-faa9aef0c3f2',
    '0000ff00-0000-1000-8000-00805f9b34fb', '49535343-fe7d-4ae5-8fa9-9fafd205e455'];

  async function viaBluetooth(data) {
    if (!bt) {
      const dev = await navigator.bluetooth.requestDevice({ acceptAllDevices: true, optionalServices: BT_SERVICES });
      const server = await dev.gatt.connect();
      for (const s of await server.getPrimaryServices()) {
        for (const c of await s.getCharacteristics()) {
          if (c.properties.write || c.properties.writeWithoutResponse) { bt = c; break; }
        }
        if (bt) break;
      }
      if (!bt) throw new Error('no writable characteristic');
      dev.addEventListener('gattserverdisconnected', () => { bt = null; });
    }
    for (let i = 0; i < data.length; i += 100) {
      const chunk = data.slice(i, i + 100);
      if (bt.properties.writeWithoutResponse) await bt.writeValueWithoutResponse(chunk); else await bt.writeValue(chunk);
    }
  }

  async function viaSerial(data, pick) {
    const ports = await navigator.serial.getPorts();
    if (!ports[0] && !pick) throw new Error('no printer');
    const port = ports[0] || await navigator.serial.requestPort();
    await port.open({ baudRate: 9600 }).catch((e) => { if (!String(e).includes('already open')) throw e; });
    const w = port.writable.getWriter();
    try { await w.write(data); } finally { w.releaseLock(); await port.close(); }
  }

  // WebUSB: the interface to talk to is the printer-class one (class 7); cheap printers that call themselves
  // "vendor specific" are used through the first interface with a bulk OUT endpoint. Pure, for the tests.
  function usbTarget(config) {
    let best = null;
    for (const iface of (config && config.interfaces) || []) {
      for (const alt of iface.alternates || []) {
        const ep = (alt.endpoints || []).find((e) => e.direction === 'out' && e.type === 'bulk');
        if (!ep) continue;
        const t = { iface: iface.interfaceNumber, alt: alt.alternateSetting, ep: ep.endpointNumber };
        if (alt.interfaceClass === 7) return t;
        if (!best) best = t;
      }
    }
    return best;
  }

  async function viaUsb(data, pick) {
    let dev = (await navigator.usb.getDevices())[0];
    if (!dev) {
      if (!pick) throw new Error('no printer');
      dev = await navigator.usb.requestDevice({ filters: [] });  // every USB device: many printers are "vendor specific"
    }
    if (!dev.opened) await dev.open();
    if (dev.configuration === null) await dev.selectConfiguration(1);
    const t = usbTarget(dev.configuration);
    if (!t) throw new Error('not a printer');
    await dev.claimInterface(t.iface);
    try {
      if (t.alt) await dev.selectAlternateInterface(t.iface, t.alt);
      for (let i = 0; i < data.length; i += 4096) await dev.transferOut(t.ep, data.slice(i, i + 4096));
    } finally {
      await dev.releaseInterface(t.iface).catch(() => null);
    }
  }

  // ── Settings on this device ──
  const get = (k, d) => { try { const v = localStorage.getItem('kasir.' + k); return v === null ? d : v; } catch (e) { return d; } };
  const put = (k, v) => { try { localStorage.setItem('kasir.' + k, String(v)); } catch (e) { /* ignore */ } };
  function width() { return parseInt(get('paper', '58'), 10) === 80 ? 80 : 58; }
  function setWidth(w) { put('paper', w); }
  function kind() { return get('printer', ''); }
  function settings() {
    return { kind: kind(), paper: width(), auto: get('autoprint', '1') === '1', drawer: get('drawer', '1') === '1' };
  }
  function save(o) {
    if ('paper' in o) put('paper', o.paper);
    if ('auto' in o) put('autoprint', o.auto ? '1' : '0');
    if ('drawer' in o) put('drawer', o.drawer ? '1' : '0');
    if ('kind' in o) put('printer', o.kind || '');
  }
  function supported() {
    const n = typeof navigator !== 'undefined' ? navigator : {};
    return { usb: 'usb' in n, serial: 'serial' in n, bluetooth: 'bluetooth' in n };
  }

  // Send bytes to the printer. `pick` = this came from a tap, so the browser may ask which printer to use.
  async function send(bytes, how, pick) {
    how = how || kind() || (supported().usb ? 'usb' : supported().bluetooth ? 'bluetooth' : 'serial');
    if (!supported()[how]) throw new Error(how === 'bluetooth' ? 'Bluetooth?' : 'USB?');
    if (how === 'usb') await viaUsb(bytes, pick);
    else if (how === 'bluetooth') await viaBluetooth(bytes);
    else await viaSerial(bytes, pick);
    put('printer', how);
  }

  // Remembered printer that can be used without a tap (USB / serial). Bluetooth needs a tap after every page load.
  async function ready() {
    const k = kind();
    try {
      if (k === 'usb' && supported().usb) return (await navigator.usb.getDevices()).length > 0;
      if (k === 'serial' && supported().serial) return (await navigator.serial.getPorts()).length > 0;
      if (k === 'bluetooth') return bt !== null;
    } catch (e) { /* blocked by policy */ }
    return false;
  }

  // Ask the browser for a printer (must be called from a tap), then print a short test slip.
  async function connect(how) {
    const init = new Uint8Array([ESC, 0x40]);
    if (how === 'usb') {
      const dev = await navigator.usb.requestDevice({ filters: [] });  // cancelled: the old printer stays
      for (const d of await navigator.usb.getDevices()) if (d !== dev && d.forget) await d.forget().catch(() => null);
      await viaUsb(init, false);
    } else if (how === 'serial') {
      const port = await navigator.serial.requestPort();
      for (const p of await navigator.serial.getPorts()) if (p !== port && p.forget) await p.forget().catch(() => null);
      await viaSerial(init, false);
    } else {
      bt = null;
      await viaBluetooth(init);
    }
    put('printer', how);
  }

  function testBytes(store) {
    const now = new Date();
    const p2 = (n) => String(n).padStart(2, '0');
    return encode({ store: store || 'Kasir', branch: 'TES PRINTER / PRINTER TEST', lines: [{ name: 'Tes', qty: '1', price: 1000, total: 1000, discount: 0 }],
      receipt_no: 'TEST', time: p2(now.getDate()) + '-' + p2(now.getMonth() + 1) + '-' + now.getFullYear() + ' ' + p2(now.getHours()) + ':' + p2(now.getMinutes()),
      cashier: '', subtotal: 1000, total: 1000, payments: [], footer: 'OK ' + width() + ' mm' }, width());
  }

  async function print(receipt, how, opts) { await send(encode(receipt, width(), opts), how, !(opts && opts.auto)); }
  async function test(store) { await send(testBytes(store), null, true); }
  async function openDrawer() { await send(drawerBytes(), null, true); }

  const api = { encode, drawerBytes, usbTarget, print, test, openDrawer, connect, ready, settings, save, supported, width, setWidth };
  if (typeof window !== 'undefined') window.KasirPrinter = api;
  if (typeof module !== 'undefined') module.exports = api;
})();
