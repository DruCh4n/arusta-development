// Manager pages: every sale, and every shift with its cash count.
import { sb, q, rpc, wibDate, type Row } from '../supa';
import { esc, fail, empty, modal, exportExcel, icon } from '../ui';
import { setParams, type Page } from '../web/pages';
import { posStores, rp, type PosStore } from './common';
import { METHODS, showReceipt, fmtTime } from './sale';

const dayRange = (d: string) => {
  const next = new Date(d + 'T00:00:00Z'); next.setUTCDate(next.getUTCDate() + 1);
  return [`${d}T00:00:00+07:00`, `${next.toISOString().slice(0, 10)}T00:00:00+07:00`];
};
const names = async (ids: string[]) => {
  const u = [...new Set(ids.filter(Boolean))];
  if (!u.length) return {} as Record<string, string>;
  const rows = await q<Row[]>(sb.from('employees').select('id, full_name').in('id', u));
  return Object.fromEntries(rows.map((r) => [r.id, r.full_name])) as Record<string, string>;
};
const storeSelect = (stores: PosStore[], cur: string) =>
  `<select class="sel" data-store><option value="">All shops</option>${stores.map((s) => `<option value="${s.id}" ${s.id === cur ? 'selected' : ''}>${esc(s.name)}</option>`).join('')}</select>`;

export const posSalesPage: Page = {
  key: 'pos-sales', title: 'Sales', icon: 'list', section: 'Selling', area: 'pos',
  async render(el, ctx, params) {
    el.innerHTML = empty('Loading…');
    let stores: PosStore[];
    try { stores = (await posStores(ctx)).filter((s) => s.settings?.enabled); } catch (e) { return fail(el, e); }
    el.innerHTML = `<div class="toolbar wrap">${storeSelect(stores, params.get('store') ?? '')}
        <input type="date" class="sel" data-day value="${esc(params.get('day') ?? wibDate())}">
        <select class="sel" data-status><option value="">All sales</option><option value="completed">Completed</option><option value="voided">Cancelled</option></select>
        <span class="grow"></span><button class="btn sm" data-xls>${icon('download')}Excel</button></div>
      <div class="kpis" data-kpis></div>
      <div class="card flush"><div class="tbl-wrap" data-list>${empty('Loading…')}</div></div>`;
    const sEl = el.querySelector<HTMLSelectElement>('[data-store]')!, dEl = el.querySelector<HTMLInputElement>('[data-day]')!, stEl = el.querySelector<HTMLSelectElement>('[data-status]')!;
    stEl.value = params.get('status') ?? '';
    const list = el.querySelector<HTMLElement>('[data-list]')!, kpis = el.querySelector<HTMLElement>('[data-kpis]')!;
    let rows: Row[] = [];

    async function load() {
      setParams('pos-sales', { store: sEl.value, day: dEl.value, status: stEl.value });
      const ids = sEl.value ? [sEl.value] : stores.map((s) => s.id);
      if (!ids.length) { list.innerHTML = empty('No shop has POS on yet.'); return; }
      const [from, to] = dayRange(dEl.value || wibDate());
      try {
        let qb = sb.from('pos_sales').select('*').in('store_id', ids).gte('created_at', from).lt('created_at', to).order('created_at', { ascending: false }).limit(1000);
        if (stEl.value) qb = qb.eq('status', stEl.value);
        const sales = await q<Row[]>(qb);
        const saleIds = sales.map((s) => s.id);
        const [pays, rets, who] = await Promise.all([
          saleIds.length ? q<Row[]>(sb.from('pos_payments').select('sale_id, method, amount').in('sale_id', saleIds)) : Promise.resolve([]),
          q<Row[]>(sb.from('pos_returns').select('sale_id, amount').in('store_id', ids).gte('created_at', from).lt('created_at', to)),
          names(sales.map((s) => s.cashier_id)),
        ]);
        const done = sales.filter((s) => s.status === 'completed');
        const gross = done.reduce((a, s) => a + Number(s.total), 0);
        const refunds = rets.reduce((a, r) => a + Number(r.amount), 0);
        const byM: Record<string, number> = {};
        pays.filter((p) => done.some((s) => s.id === p.sale_id)).forEach((p) => { byM[p.method] = (byM[p.method] ?? 0) + Number(p.amount); });
        kpis.innerHTML = `<div class="kpi"><small>Sales</small><b>${done.length}</b></div>
          <div class="kpi"><small>Takings</small><b>${rp(gross - refunds)}</b>${refunds ? `<small>after ${rp(refunds)} refunds</small>` : ''}</div>
          <div class="kpi"><small>Average sale</small><b>${done.length ? rp(Math.round(gross / done.length)) : '—'}</b></div>
          <div class="kpi ${sales.length - done.length ? 'warn' : ''}"><small>Cancelled</small><b>${sales.length - done.length}</b></div>
          <div class="kpi"><small>By method</small><b class="small">${Object.entries(byM).map(([k, v]) => `${METHODS[k]} ${rp(v)}`).join('<br>') || '—'}</b></div>`;
        const shop = (id: string) => stores.find((s) => s.id === id)?.name ?? '';
        rows = sales.map((s) => ({ ...s, shop: shop(s.store_id), cashier: who[s.cashier_id] ?? '', methods: [...new Set(pays.filter((p) => p.sale_id === s.id).map((p) => METHODS[p.method]))].join(' + '),
          refund: rets.filter((r) => r.sale_id === s.id).reduce((a, r) => a + Number(r.amount), 0) }));
        list.innerHTML = rows.length ? `<table class="tbl"><thead><tr><th>Receipt</th><th>Time</th><th>Shop</th><th>Cashier</th><th>Paid by</th><th class="r">Total</th><th></th></tr></thead><tbody>
          ${rows.map((s) => `<tr class="${s.status === 'voided' ? 'off' : ''}"><td><button class="linkish" data-view="${s.id}"><b>${esc(s.number)}</b></button></td>
            <td>${esc(fmtTime(s.created_at).split(', ')[1] ?? '')}</td><td>${esc(s.shop)}</td><td>${esc(s.cashier)}</td><td>${esc(s.methods)}</td>
            <td class="r nowrap">${rp(s.total)}${Number(s.discount) ? `<div class="tiny muted">${Number(s.discount_pct)}% off</div>` : ''}</td>
            <td class="nowrap">${s.status === 'voided' ? `<span class="pill bad" title="${esc(s.void_reason ?? '')}">Cancelled</span>` : s.refund ? `<span class="pill warn">Refund ${rp(s.refund)}</span>` : ''}
              ${s.sold_offline ? '<span class="pill info">Offline</span>' : ''}
              ${s.price_mismatch ? `<span class="pill bad" title="The offline till charged ${esc(rp(s.till_total))}; the price list says ${esc(rp(s.total))}. Paid ${esc(rp(s.paid))}.">Price check</span>` : ''}</td></tr>`).join('')}</tbody></table>`
          : empty('No sales on this day.');
        list.querySelectorAll<HTMLButtonElement>('[data-view]').forEach((b) => b.addEventListener('click', () => showReceipt(b.dataset.view!)));
      } catch (e) { fail(list, e); }
    }
    [sEl, dEl, stEl].forEach((x) => x.addEventListener('change', load));
    el.querySelector('[data-xls]')!.addEventListener('click', () => exportExcel(`sales-${dEl.value}`, 'Sales', rows.map((s) => ({
      Receipt: s.number, Time: fmtTime(s.created_at), Shop: s.shop, Cashier: s.cashier, Customer: s.customer_name, 'Subtotal (Rp)': s.subtotal,
      'Discount %': Number(s.discount_pct), 'Discount (Rp)': s.discount, 'Service (Rp)': s.service, [`Tax (Rp)`]: s.tax, 'Total (Rp)': s.total,
      'Paid by': s.methods, 'Refund (Rp)': s.refund, Status: s.status === 'voided' ? 'Cancelled' : 'Completed', 'Cancel reason': s.void_reason ?? '', 'Sold offline': s.sold_offline ? 'Yes' : '', 'Offline till total (Rp)': s.till_total ?? '', 'Price check': s.price_mismatch ? 'Yes' : '',
    }))));
    load();
  },
};

export const posShiftsPage: Page = {
  key: 'pos-shifts', title: 'Shifts & Cash', icon: 'door', section: 'Selling', area: 'pos',
  async render(el, ctx, params) {
    el.innerHTML = empty('Loading…');
    let stores: PosStore[];
    try { stores = (await posStores(ctx)).filter((s) => s.settings?.enabled); } catch (e) { return fail(el, e); }
    el.innerHTML = `<div class="toolbar">${storeSelect(stores, params.get('store') ?? '')}<input type="month" class="sel" data-month value="${esc(params.get('month') ?? wibDate().slice(0, 7))}">
        <span class="grow"></span><button class="btn sm" data-xls>${icon('download')}Excel</button></div>
      <div class="card flush"><div class="tbl-wrap" data-list>${empty('Loading…')}</div></div>
      <p class="muted small">Difference = cash counted at closing minus what should have been in the drawer.</p>`;
    const sEl = el.querySelector<HTMLSelectElement>('[data-store]')!, mEl = el.querySelector<HTMLInputElement>('[data-month]')!;
    const list = el.querySelector<HTMLElement>('[data-list]')!;
    let rows: Row[] = [];
    const diffPill = (d: number | null) => d == null ? '<span class="pill info">Open</span>' : d === 0 ? '<span class="pill ok">Matches</span>' : `<span class="pill ${d < 0 ? 'bad' : 'warn'}">${d < 0 ? 'Short' : 'Over'} ${rp(Math.abs(d))}</span>`;

    async function load() {
      setParams('pos-shifts', { store: sEl.value, month: mEl.value });
      const ids = sEl.value ? [sEl.value] : stores.map((s) => s.id);
      if (!ids.length) { list.innerHTML = empty('No shop has POS on yet.'); return; }
      const m = mEl.value || wibDate().slice(0, 7);
      const [y, mo] = m.split('-').map(Number);
      const end = `${mo === 12 ? y + 1 : y}-${String(mo === 12 ? 1 : mo + 1).padStart(2, '0')}`;
      try {
        const shifts = await q<Row[]>(sb.from('pos_shifts').select('*').in('store_id', ids).gte('opened_at', `${m}-01T00:00:00+07:00`).lt('opened_at', `${end}-01T00:00:00+07:00`).order('opened_at', { ascending: false }));
        const who = await names(shifts.flatMap((s) => [s.opened_by, s.closed_by]));
        rows = shifts.map((s) => ({ ...s, shop: stores.find((x) => x.id === s.store_id)?.name ?? '', opener: who[s.opened_by] ?? '', closer: who[s.closed_by] ?? '',
          diff: s.closed_at ? Number(s.counted_cash) - Number(s.expected_cash) : null }));
        list.innerHTML = rows.length ? `<table class="tbl"><thead><tr><th>Shop</th><th>Opened</th><th>Closed</th><th class="r">Start cash</th><th class="r">Expected</th><th class="r">Counted</th><th>Difference</th></tr></thead><tbody>
          ${rows.map((s) => `<tr><td><button class="linkish" data-view="${s.id}"><b>${esc(s.shop)}</b></button></td>
            <td>${esc(fmtTime(s.opened_at))}<div class="tiny muted">${esc(s.opener)}</div></td>
            <td>${s.closed_at ? `${esc(fmtTime(s.closed_at))}<div class="tiny muted">${esc(s.closer)}</div>` : '—'}</td>
            <td class="r">${rp(s.opening_cash)}</td><td class="r">${rp(s.expected_cash)}</td><td class="r">${rp(s.counted_cash)}</td><td>${diffPill(s.diff)}${s.close_note ? `<div class="tiny muted">${esc(s.close_note)}</div>` : ''}</td></tr>`).join('')}</tbody></table>`
          : empty('No shifts this month.');
        list.querySelectorAll<HTMLButtonElement>('[data-view]').forEach((b) => b.addEventListener('click', () => detail(rows.find((s) => s.id === b.dataset.view)!)));
      } catch (e) { fail(list, e); }
    }

    async function detail(s: Row) {
      const m = modal(`${s.shop} · ${fmtTime(s.opened_at)}`, `<div data-d>${empty('Loading…')}</div><div class="actions"><button class="btn" data-close>Close</button></div>`, { wide: true });
      const box = m.el.querySelector<HTMLElement>('[data-d]')!;
      try {
        const [sm, moves] = await Promise.all([rpc<Row>('pos_shift_summary', { p_shift: s.id }), q<Row[]>(sb.from('pos_cash_moves').select('*').eq('shift_id', s.id).order('created_at'))]);
        const who = await names(moves.map((x) => x.employee_id));
        const by = sm.by_method ?? {}, ret = sm.returns ?? {};
        const row = (l: string, v: number, cls = '') => `<div class="${cls}"><span>${l}</span><span>${rp(v)}</span></div>`;
        box.innerHTML = `<div class="grid2"><div class="sum-rows">${row('Cash at the start', sm.opening_cash)}${row('+ Cash payments', Number(by.cash ?? 0))}${row('− Change given', sm.change_given)}
            ${row('+ Cash in', sm.cash_in)}${row('− Cash out', sm.cash_out)}${row('− Cash refunds', Number(ret.cash ?? 0))}${row('Should be in the drawer', sm.expected_cash, 'sum-total')}
            ${s.closed_at ? row('Counted', s.counted_cash) : ''}</div>
          <div><p><b>${sm.sales_count}</b> sales · <b>${rp(sm.sales_total)}</b>${sm.voided_count ? ` · ${sm.voided_count} cancelled` : ''}</p>
            <p class="small">${Object.entries(by).map(([k, v]) => `${METHODS[k]}: ${rp(v as number)}`).join('<br>') || 'No payments'}</p>
            ${Object.keys(ret).length ? `<p class="small">Refunds: ${Object.entries(ret).map(([k, v]) => `${METHODS[k]} ${rp(v as number)}`).join(', ')}</p>` : ''}</div></div>
          <h3>Cash in / out</h3>${moves.length ? `<table class="tbl"><tbody>${moves.map((x) => `<tr><td>${esc(fmtTime(x.created_at).split(', ')[1] ?? '')}</td><td>${x.kind === 'in' ? '<span class="pill ok">In</span>' : '<span class="pill warn">Out</span>'}</td><td>${esc(x.reason)}</td><td>${esc(who[x.employee_id] ?? '')}</td><td class="r">${rp(x.amount)}</td></tr>`).join('')}</tbody></table>` : '<p class="muted small">None.</p>'}`;
      } catch (e) { fail(box, e); }
    }

    [sEl, mEl].forEach((x) => x.addEventListener('change', load));
    el.querySelector('[data-xls]')!.addEventListener('click', () => exportExcel(`shifts-${mEl.value}`, 'Shifts', rows.map((s) => ({
      Shop: s.shop, Opened: fmtTime(s.opened_at), 'Opened by': s.opener, Closed: s.closed_at ? fmtTime(s.closed_at) : 'Open', 'Closed by': s.closer,
      'Start cash (Rp)': s.opening_cash, 'Expected (Rp)': s.expected_cash ?? '', 'Counted (Rp)': s.counted_cash ?? '', 'Difference (Rp)': s.diff ?? '', Note: s.close_note,
    }))));
    load();
  },
};
