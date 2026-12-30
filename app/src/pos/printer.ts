// Receipt printer and cash drawer for this tablet or computer.
// "Browser" prints through the normal print window (any printer the device knows).
// "USB" talks straight to an ESC/POS receipt printer over WebUSB (Chrome on Android or a computer),
// and opens the cash drawer plugged into the printer.
import type { ReceiptData } from './sale';
import { printReceipt, METHODS } from './sale';
import { rp } from './common';

export interface PrinterCfg { mode: 'browser' | 'usb'; width: 58 | 80; auto: boolean; drawer: boolean; vendorId?: number; productId?: number; name?: string }
const KEY = 'pragma.printer';

export function getCfg(): PrinterCfg {
  try { return { mode: 'browser', width: 58, auto: false, drawer: true, ...JSON.parse(localStorage.getItem(KEY) ?? '{}') }; }
  catch { return { mode: 'browser', width: 58, auto: false, drawer: true }; }
}
export const saveCfg = (c: PrinterCfg) => localStorage.setItem(KEY, JSON.stringify(c));

// eslint-disable-next-line @typescript-eslint/no-explicit-any
const usb = (): any => (navigator as any).usb;
export const usbSupported = () => !!usb();

// ── ESC/POS ────────────────────────────────────────────────────────
const ESC = 0x1b, GS = 0x1d;
const plain = (s: string) => s.replace(/−/g, '-').replace(/×/g, 'x').replace(/[·•]/g, '-').normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/[^\x20-\x7e]/g, '?');
const money = (n: unknown) => rp(n as number).replace('Rp ', '');

/** Builds the receipt as printer bytes: 32 characters a line on 58 mm paper, 48 on 80 mm. */
export function escpos(d: ReceiptData, width: 58 | 80, kick: boolean): Uint8Array {
  const cols = width === 80 ? 48 : 32;
  const out: number[] = [];
  const raw = (...b: number[]) => out.push(...b);
  const text = (s: string) => { for (const ch of plain(s)) out.push(ch.charCodeAt(0)); };
  const line = (s = '') => { text(s); raw(0x0a); };
  const wrap = (s: string) => { const words = plain(s).split(/\s+/); let cur = ''; const res: string[] = [];
    for (const w of words) { if ((cur + ' ' + w).trim().length > cols) { if (cur) res.push(cur); cur = w.slice(0, cols); } else cur = (cur + ' ' + w).trim(); }
    if (cur) res.push(cur); return res; };
  const lr = (l: string, r: string) => { const L = plain(l), R = plain(r); const space = cols - L.length - R.length;
    line(space >= 1 ? L + ' '.repeat(space) + R : L.slice(0, Math.max(0, cols - R.length - 1)) + ' ' + R); };
  const hr = () => line('-'.repeat(cols));
  const align = (n: 0 | 1) => raw(ESC, 0x61, n);
  const bold = (on: boolean) => raw(ESC, 0x45, on ? 1 : 0);
  const s = d.sale;

  raw(ESC, 0x40);                       // reset
  align(1); bold(true); raw(GS, 0x21, 0x01); wrap(d.g.business_name ?? '').forEach((x) => line(x)); raw(GS, 0x21, 0x00); bold(false);
  line(d.store.name ?? '');
  if (d.storeSet?.receipt_header) wrap(d.storeSet.receipt_header).forEach((x) => line(x));
  align(0); hr();
  lr(s.number, new Intl.DateTimeFormat('en-GB', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Jakarta' }).format(new Date(s.created_at)));
  lr('Cashier', d.cashier.split(' ')[0] ?? '');
  if (s.customer_name) lr('Customer', s.customer_name);
  if (s.status === 'voided') { align(1); bold(true); line('*** CANCELLED ***'); bold(false); align(0); }
  hr();
  for (const i of d.items) {
    wrap(i.name + (i.variant ? ` (${i.variant})` : '')).forEach((x) => line(x));
    lr(`  ${i.quantity} x ${money(i.unit_price)}`, money(i.line_total));
    if (i.returned_qty) line(`  ${i.returned_qty} returned`);
  }
  hr();
  lr('Subtotal', money(s.subtotal));
  if (Number(s.discount)) lr(`Discount ${Number(s.discount_pct)}%`, '-' + money(s.discount));
  if (Number(s.service)) lr(`Service ${Number(s.service_pct)}%`, money(s.service));
  if (Number(s.tax_pct)) lr(`${s.tax_name} ${Number(s.tax_pct)}%${s.prices_include_tax ? ' incl.' : ''}`, money(s.tax));
  if (Number(s.rounding)) lr('Rounding', money(s.rounding));
  bold(true); raw(GS, 0x21, 0x01); lr('TOTAL', 'Rp ' + money(s.total)); raw(GS, 0x21, 0x00); bold(false);
  for (const p of d.payments) lr(METHODS[p.method] + (p.reference ? ' ' + p.reference : ''), money(p.amount));
  if (Number(s.change)) lr('Change', money(s.change));
  for (const r of d.returns) lr(`Refund ${METHODS[r.method]}`, '-' + money(r.amount));
  hr();
  align(1);
  if (d.note) wrap(d.note).forEach((x) => line(x));
  wrap(d.g.receipt_footer ?? '').forEach((x) => line(x));
  align(0);
  raw(0x0a, 0x0a, 0x0a);
  raw(GS, 0x56, 0x41, 0x03);            // feed and cut
  if (kick) raw(ESC, 0x70, 0x00, 0x19, 0xfa);   // open the cash drawer
  return new Uint8Array(out);
}

// ── USB ────────────────────────────────────────────────────────────
// eslint-disable-next-line @typescript-eslint/no-explicit-any
async function device(): Promise<any> {
  const c = getCfg();
  if (!usbSupported() || !c.vendorId) return null;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const list: any[] = await usb().getDevices();
  return list.find((x) => x.vendorId === c.vendorId && x.productId === c.productId) ?? null;
}

/** Asks the browser for a USB printer and remembers it on this device. */
export async function connectUsb(): Promise<string> {
  if (!usbSupported()) throw new Error('This browser cannot reach USB printers. Use Chrome on Android or a computer, or choose Browser print.');
  const d = await usb().requestDevice({ filters: [] });
  const c = getCfg();
  const name = [d.manufacturerName, d.productName].filter(Boolean).join(' ') || 'USB printer';
  saveCfg({ ...c, mode: 'usb', vendorId: d.vendorId, productId: d.productId, name });
  return name;
}

async function sendUsb(bytes: Uint8Array) {
  const d = await device();
  if (!d) throw new Error('The USB printer is not connected. Open Printer & drawer and connect it.');
  if (!d.opened) await d.open();
  if (d.configuration === null) await d.selectConfiguration(1);
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  let ep: any = null, iface: any = null;
  for (const i of d.configuration.interfaces) {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const e = i.alternates[0].endpoints.find((x: any) => x.direction === 'out' && x.type === 'bulk');
    if (e) { ep = e; iface = i; break; }
  }
  if (!ep) throw new Error('This USB device does not look like a receipt printer.');
  if (!iface.claimed) await d.claimInterface(iface.interfaceNumber);
  for (let i = 0; i < bytes.length; i += 4096) await d.transferOut(ep.endpointNumber, bytes.slice(i, i + 4096));
}

/** Prints a receipt the way this device is set up. Cash sales also open the drawer (USB only). */
export async function printSale(d: ReceiptData, cash: boolean) {
  const c = getCfg();
  if (c.mode === 'usb') return sendUsb(escpos(d, c.width, cash && c.drawer));
  printReceipt(d, c.width);
}

export async function openDrawer() {
  const c = getCfg();
  if (c.mode !== 'usb') throw new Error('The cash drawer opens through a USB receipt printer. Choose USB in Printer & drawer.');
  await sendUsb(new Uint8Array([ESC, 0x40, ESC, 0x70, 0x00, 0x19, 0xfa]));
}

/** After each sale: print if set to, and open the drawer for cash. Errors are returned, not thrown. */
export async function afterSale(d: ReceiptData, cash: boolean): Promise<string | null> {
  const c = getCfg();
  try {
    if (c.auto) await printSale(d, cash);
    else if (cash && c.drawer && c.mode === 'usb') await openDrawer();
    return null;
  } catch (e) { return (e as Error).message; }
}

export async function testPrint() {
  const c = getCfg();
  const now = new Date().toISOString();
  const d: ReceiptData = {
    sale: { number: 'TEST', created_at: now, status: 'completed', subtotal: 25000, discount: 0, service: 0, tax_pct: 0, rounding: 0, total: 25000, paid: 25000, change: 0 },
    items: [{ name: 'Test print', variant: '', quantity: 1, unit_price: 25000, line_total: 25000, returned_qty: 0 }],
    payments: [{ method: 'cash', amount: 25000, reference: '' }], returns: [], store: { name: 'Printer test' }, storeSet: null,
    g: { business_name: 'Pragma', receipt_footer: `Paper ${c.width} mm · ${c.mode === 'usb' ? 'USB' : 'browser'}` }, cashier: '',
  };
  await printSale(d, false);
}
