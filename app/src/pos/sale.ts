// Shared by the till and the sales pages: totals, receipts, printing and supervisor approval fields.
import { sb, q, type Row } from '../supa';
import { esc, modal, toast, fail } from '../ui';
import { rp } from './common';
import { printSale, afterSale } from './printer';

export const METHODS: Record<string, string> = { cash: 'Cash', qris: 'QRIS', transfer: 'Transfer', card: 'Card' };

export interface Totals { subtotal: number; discount: number; service: number; tax: number; rounding: number; total: number }

/** Same sums as pos_create_sale in the database. The database result is the one that counts. */
export function totals(subtotal: number, discountPct: number, g: Row, taxPct: number): Totals {
  const discount = Math.round((subtotal * discountPct) / 100);
  const net = subtotal - discount;
  const service = Math.round((net * Number(g.service_pct ?? 0)) / 100);
  let tax: number, pre: number;
  if (g.prices_include_tax) { tax = Math.round(((net + service) * taxPct) / (100 + taxPct)); pre = net + service; }
  else { tax = Math.round(((net + service) * taxPct) / 100); pre = net + service + tax; }
  const step = Number(g.rounding || 1);
  const total = Math.round(pre / step) * step;
  return { subtotal, discount, service, tax, rounding: total - pre, total };
}

export const fmtTime = (iso: string) =>
  new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Jakarta' }).format(new Date(iso));

export interface ReceiptData { sale: Row; items: Row[]; payments: Row[]; returns: Row[]; store: Row; storeSet: Row | null; g: Row; cashier: string; note?: string }

export async function loadReceipt(saleId: string): Promise<ReceiptData> {
  const sale = (await q<Row[]>(sb.from('pos_sales').select('*').eq('id', saleId)))[0];
  if (!sale) throw new Error('Sale not found.');
  const [items, payments, returns, stores, storeSet, g, emp] = await Promise.all([
    q<Row[]>(sb.from('pos_sale_items').select('*').eq('sale_id', saleId).order('name')),
    q<Row[]>(sb.from('pos_payments').select('*').eq('sale_id', saleId)),
    q<Row[]>(sb.from('pos_returns').select('*').eq('sale_id', saleId).order('created_at')),
    q<Row[]>(sb.from('stores').select('id, code, name').eq('id', sale.store_id)),
    q<Row[]>(sb.from('pos_store_settings').select('*').eq('store_id', sale.store_id)),
    q<Row[]>(sb.from('pos_settings').select('*')),
    q<Row[]>(sb.from('employees').select('full_name').eq('id', sale.cashier_id)),
  ]);
  return { sale, items, payments, returns, store: stores[0] ?? {}, storeSet: storeSet[0] ?? null, g: g[0] ?? {}, cashier: emp[0]?.full_name ?? '' };
}

/** The receipt as plain HTML (used on screen and for printing on 58 mm paper). */
export function receiptHtml(d: ReceiptData): string {
  const s = d.sale;
  const row = (l: string, r: string, cls = '') => `<div class="rc-row ${cls}"><span>${l}</span><span>${r}</span></div>`;
  return `<div class="receipt">
    <div class="rc-c"><b class="rc-biz">${esc(d.g.business_name ?? '')}</b><div>${esc(d.store.name ?? '')}</div>${d.storeSet?.receipt_header ? `<div class="rc-small">${esc(d.storeSet.receipt_header)}</div>` : ''}</div>
    <div class="rc-hr"></div>
    ${row(esc(s.number), esc(fmtTime(s.created_at)), 'rc-small')}
    ${row('Cashier', esc(d.cashier.split(' ')[0]), 'rc-small')}
    ${s.customer_name ? row('Customer', esc(s.customer_name), 'rc-small') : ''}
    ${s.status === 'voided' ? '<div class="rc-void">CANCELLED</div>' : ''}
    <div class="rc-hr"></div>
    ${d.items.map((i) => `<div class="rc-item"><div>${esc(i.name)}${i.variant ? ` <span class="rc-small">(${esc(i.variant)})</span>` : ''}</div>
      ${row(`${i.quantity} × ${rp(i.unit_price).replace('Rp ', '')}`, rp(i.line_total).replace('Rp ', ''), 'rc-small')}
      ${i.returned_qty ? `<div class="rc-small rc-ret">${i.returned_qty} returned</div>` : ''}</div>`).join('')}
    <div class="rc-hr"></div>
    ${row('Subtotal', rp(s.subtotal))}
    ${Number(s.discount) ? row(`Discount ${Number(s.discount_pct)}%`, '−' + rp(s.discount)) : ''}
    ${Number(s.service) ? row(`Service ${Number(s.service_pct)}%`, rp(s.service)) : ''}
    ${Number(s.tax_pct) ? row(`${esc(s.tax_name)} ${Number(s.tax_pct)}%${s.prices_include_tax ? ' (included)' : ''}`, rp(s.tax), s.prices_include_tax ? 'rc-small' : '') : ''}
    ${Number(s.rounding) ? row('Rounding', rp(s.rounding).replace('Rp -', '−Rp ')) : ''}
    ${row('<b>TOTAL</b>', `<b>${rp(s.total)}</b>`, 'rc-total')}
    ${d.payments.map((p) => row(METHODS[p.method] + (p.reference ? ` <span class="rc-small">${esc(p.reference)}</span>` : ''), rp(p.amount))).join('')}
    ${Number(s.change) ? row('Change', rp(s.change)) : ''}
    ${d.returns.map((r) => row(`Refund (${METHODS[r.method]})`, '−' + rp(r.amount), 'rc-small')).join('')}
    <div class="rc-hr"></div>
    ${d.note ? `<div class="rc-c rc-note">${esc(d.note)}</div>` : ''}
    <div class="rc-c rc-small">${esc(d.g.receipt_footer ?? '')}</div>
  </div>`;
}

const printCss = (w: number) => `@page { size: ${w}mm auto; margin: 2mm; } body { margin: 0; font: 11px/1.35 ui-monospace, Menlo, Consolas, monospace; color: #000; width: ${w - 4}mm; }
.rc-c { text-align: center; } .rc-biz { font-size: 13px; } .rc-small { font-size: 10px; } .rc-hr { border-top: 1px dashed #000; margin: 5px 0; }
.rc-row { display: flex; justify-content: space-between; gap: 6px; } .rc-total { font-size: 13px; margin: 3px 0; } .rc-item { margin-bottom: 3px; }
.rc-void { text-align: center; font-weight: 700; border: 1px solid #000; margin: 4px 0; } .rc-ret { font-style: italic; } .rc-note { font-weight: 700; margin-bottom: 4px; }`;

/** Prints the receipt through the browser (a USB receipt printer works as a normal printer; step 4 adds direct printing). */
export function printReceipt(d: ReceiptData, width = 58) {
  const f = document.createElement('iframe');
  f.style.cssText = 'position:fixed;width:0;height:0;border:0;right:0;bottom:0';
  document.body.appendChild(f);
  const doc = f.contentDocument!;
  doc.open();
  doc.write(`<!doctype html><html><head><meta charset="utf-8"><title>${esc(d.sale.number)}</title><style>${printCss(width)}</style></head><body>${receiptHtml(d)}</body></html>`);
  doc.close();
  setTimeout(() => { f.contentWindow?.focus(); f.contentWindow?.print(); setTimeout(() => f.remove(), 1500); }, 150);
}

/** Opens a receipt (by sale id, or already built) with a Print button. With `after`, it also runs the
 * after-sale printer step (auto print / open the drawer for cash). */
export async function showReceipt(sale: string | ReceiptData, extra = '', after?: { cash: boolean }) {
  const m = modal('Receipt', `<div data-rc>Loading…</div><div class="actions">${extra}<button type="button" class="btn" data-close>Close</button><button type="button" class="btn primary" data-print>Print</button></div>`);
  const box = m.el.querySelector<HTMLElement>('[data-rc]')!;
  try {
    const d = typeof sale === 'string' ? await loadReceipt(sale) : sale;
    box.innerHTML = receiptHtml(d);
    const cash = d.payments.some((p) => p.method === 'cash');
    m.el.querySelector('[data-print]')!.addEventListener('click', () => printSale(d, false).catch((e) => toast((e as Error).message, 'bad')));
    if (after) afterSale(d, after.cash && cash).then((err) => err && toast(`Printer: ${err}`, 'bad'));
  } catch (e) { fail(box, e); }
  return m;
}

/** Supervisor picker + PIN, for discounts above a cashier's limit, cancelled sales and returns. */
export const approverFields = (supervisors: Row[], selfId?: string) => `<div class="approve">
  <div class="lbl">Supervisor approval</div>
  <div class="row2"><select name="approver" class="sel" required><option value="">Supervisor…</option>${supervisors.map((s) => `<option value="${s.employee_id}" ${s.employee_id === selfId ? 'selected' : ''}>${esc(s.name)}</option>`).join('')}</select>
  <input name="approver_pin" type="password" inputmode="numeric" pattern="[0-9]{6}" maxlength="6" placeholder="Supervisor PIN" autocomplete="off" class="pin-in" required></div></div>`;

export function readApprover(form: HTMLFormElement): { id: string; pin: string } | null {
  const id = (form.querySelector('[name=approver]') as HTMLSelectElement | null)?.value ?? '';
  const pin = (form.querySelector('[name=approver_pin]') as HTMLInputElement | null)?.value ?? '';
  if (!id || !/^\d{6}$/.test(pin)) { toast('Pick a supervisor and enter their 6-digit PIN.', 'bad'); return null; }
  return { id, pin };
}
