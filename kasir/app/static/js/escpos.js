// ESC/POS receipt printing for cheap 58/80 mm thermal printers, over Web Serial (USB/COM) or Web Bluetooth.
// Works in Chrome/Edge on Android tablets and laptops. KasirPrinter.encode() is pure and is unit-tested.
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

  function encode(d, width) {
    const cols = width === 80 ? 48 : 32;
    const bytes = [];
    const raw = (...b) => bytes.push(...b);
    const line = (s = '') => { for (const ch of ascii(s)) bytes.push(ch.charCodeAt(0)); bytes.push(0x0a); };
    const rule = () => line('-'.repeat(cols));
    raw(ESC, 0x40);                               // init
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

  async function viaSerial(data) {
    const ports = await navigator.serial.getPorts();
    const port = ports[0] || await navigator.serial.requestPort();
    await port.open({ baudRate: 9600 }).catch((e) => { if (!String(e).includes('already open')) throw e; });
    const w = port.writable.getWriter();
    try { await w.write(data); } finally { w.releaseLock(); await port.close(); }
  }

  function width() { try { return parseInt(localStorage.getItem('kasir.paper') || '58', 10); } catch (e) { return 58; } }
  function setWidth(w) { try { localStorage.setItem('kasir.paper', String(w)); } catch (e) { /* ignore */ } }
  function kind() { try { return localStorage.getItem('kasir.printer') || ''; } catch (e) { return ''; } }

  async function print(receipt, how) {
    const bytes = encode(receipt, width());
    how = how || kind() || ('bluetooth' in navigator ? 'bluetooth' : 'serial');
    if (how === 'bluetooth' && !('bluetooth' in navigator)) throw new Error('Bluetooth?');
    if (how === 'serial' && !('serial' in navigator)) throw new Error('USB?');
    if (how === 'bluetooth') await viaBluetooth(bytes); else await viaSerial(bytes);
    try { localStorage.setItem('kasir.printer', how); } catch (e) { /* ignore */ }
  }

  const api = { encode, print, width, setWidth };
  if (typeof window !== 'undefined') window.KasirPrinter = api;
  if (typeof module !== 'undefined') module.exports = api;
})();
