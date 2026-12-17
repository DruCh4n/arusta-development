// Phase 5 reports: Labor Cost & IPLH, Monthly Payroll Summary, Barista Report.
// All numbers come from the same attendance calculation as the Attendance Report.
import { rpc, wibDate, addDays, type Row } from '../supa';
import { esc, icon, fail, empty, toast, busy, exportExcel, ymd } from '../ui';
import { setParams, storeSelect, type Page } from './pages';
import { tabs } from './scheduling';

const SECTION = 'Reports';
const rp = (n: number | null | undefined) => 'Rp ' + Math.round(Number(n ?? 0)).toLocaleString('id-ID');
const num = (n: number | null | undefined, d = 0) => Number(n ?? 0).toLocaleString('en-GB', { minimumFractionDigits: d, maximumFractionDigits: d });
const sum = (rows: Row[], k: string) => rows.reduce((a, r) => a + Number(r[k] ?? 0), 0);
const dLabel = (d: string) => new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', timeZone: 'UTC' }).format(new Date(d + 'T00:00:00Z'));
/** IPLH and labour % only count store-days that had both sales and paid hours. */
function totals(list: Row[]) {
  const both = list.filter((d) => Number(d.labour_hours) > 0 && Number(d.items) > 0);
  const items = sum(list, 'items'), hrs = sum(list, 'labour_hours'), cost = sum(list, 'labour_cost'), rev = sum(list, 'revenue');
  const bh = sum(both, 'labour_hours'), bi = sum(both, 'items'), bc = sum(both, 'labour_cost'), br = sum(both, 'revenue');
  return { items, hrs, cost, rev, iplh: bh ? bi / bh : null, pct: br ? (100 * bc) / br : null, days: list.length, gap: list.length - both.length };
}
const monthStart = (d: string) => d.slice(0, 8) + '01';

/** Bars with a value on hover. One series, one axis. */
function barChart(label: string, items: { x: string; v: number | null; tip: string }[], W = 720) {
  const unit = '', H = 220, L = 40, B = 24, T = 12;
  const max = Math.max(1, ...items.map((i) => i.v ?? 0));
  const step = Math.ceil(max / 4 / (max > 20 ? 5 : 1)) * (max > 20 ? 5 : 1);
  const top = step * 4, bw = (W - L) / Math.max(items.length, 1);
  const y = (v: number) => T + (H - T - B) * (1 - v / top);
  const every = Math.ceil(items.length / 12);
  return `<svg class="rchart" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(label)}">
    ${[0, 1, 2, 3, 4].map((i) => `<line class="g" x1="${L}" x2="${W}" y1="${y(i * step)}" y2="${y(i * step)}"/><text class="ax" x="${L - 6}" y="${y(i * step) + 4}" text-anchor="end">${num(i * step)}${unit}</text>`).join('')}
    ${items.map((it, i) => `<g class="hit"><title>${esc(it.tip)}</title><rect class="hov" x="${L + i * bw}" y="${T}" width="${bw}" height="${H - T - B}"/>
      ${it.v != null ? `<rect class="bar" x="${L + i * bw + bw * 0.18}" y="${y(it.v)}" width="${bw * 0.64}" height="${Math.max(0, y(0) - y(it.v))}" rx="2"/>` : ''}
      ${i % every === 0 ? `<text class="ax" x="${L + i * bw + bw / 2}" y="${H - 6}" text-anchor="middle">${esc(it.x)}</text>` : ''}</g>`).join('')}
  </svg>`;
}

// ═════════════════════════════════════════════════════════════════════════
// Labor Cost & IPLH
// ═════════════════════════════════════════════════════════════════════════
export const laborPage: Page = {
  key: 'labor', title: 'Labor Cost & IPLH', icon: 'bars', section: SECTION,
  render(el, ctx, params) {
    const today = wibDate();
    let tab = params.get('tab') || 'summary';
    let from = params.get('from') || monthStart(today), to = params.get('to') || today, store = params.get('store') || '';
    el.innerHTML = `<div class="toolbar wrap"><label class="inline">From <input type="date" class="sel" data-from value="${from}"></label>
        <label class="inline">To <input type="date" class="sel" data-to value="${to}"></label>${storeSelect(ctx, store, { all: true })}
        <span class="grow"></span><button class="btn sm" data-xls>${icon('download')}Excel</button></div>
      <div class="tabs" data-tabs></div><div data-body></div>
      <p class="muted small">IPLH = items sold ÷ paid barista hours. A barista’s IPLH is the IPLH of the store-days they worked, weighted by their hours. Paid hours and statuses are the same as the Attendance Report. Earnings = paid hours × the hourly wage of the position (Sales Data), plus paid leave days × the leave hours setting. Practice stores and test people are left out. Up to 92 days at a time.</p>`;
    const body = el.querySelector<HTMLElement>('[data-body]')!;
    const fromI = el.querySelector<HTMLInputElement>('[data-from]')!, toI = el.querySelector<HTMLInputElement>('[data-to]')!, storeS = el.querySelector<HTMLSelectElement>('select[name=store]')!;
    let days: Row[] = [], people: Row[] = [];
    tabs(el.querySelector('[data-tabs]')!, [['summary', 'Summary'], ['stores', 'Stores'], ['days', 'Store-days'], ['baristas', 'Baristas']], tab, (k) => { tab = k; draw(); });
    async function load() {
      from = fromI.value; to = toI.value; store = storeS.value;
      if (!from || !to || from > to) return toast('Pick a valid date range.', 'bad');
      if (addDays(from, 92) < to) return toast('Pick up to 92 days.', 'bad');
      body.innerHTML = empty('Loading…');
      try {
        [days, people] = await Promise.all([rpc<Row[]>('labor_store_days', { p_from: from, p_to: to, p_store: store || null }), rpc<Row[]>('labor_baristas', { p_from: from, p_to: to, p_store: store || null })]);
        draw();
      } catch (e) { fail(body, e); }
    }
    function byStore() {
      const m = new Map<string, Row[]>();
      days.forEach((d) => m.set(d.store_name, [...(m.get(d.store_name) ?? []), d]));
      return [...m.entries()].map(([name, list]) => ({ name, ...totals(list) }));
    }
    function draw() {
      setParams('labor', { tab, from, to, store });
      if (tab === 'summary') {
        const { items, hrs, cost, iplh, pct, gap } = totals(days);
        const byDate = new Map<string, { items: number; hrs: number }>();
        days.forEach((d) => { const x = byDate.get(d.work_date) ?? { items: 0, hrs: 0 }; if (Number(d.labour_hours) > 0 && Number(d.items) > 0) { x.items += Number(d.items); x.hrs += Number(d.labour_hours); } byDate.set(d.work_date, x); });
        const dates = [...byDate.entries()].sort(([a], [b]) => a.localeCompare(b));
        const stores = byStore();
        body.innerHTML = `<div class="kpis five"><div class="kpi"><span>Items sold</span><b>${num(items)}</b></div><div class="kpi"><span>Paid barista hours</span><b>${num(hrs)}</b></div>
          <div class="kpi"><span>IPLH</span><b>${iplh == null ? '—' : num(iplh, 1)}</b></div><div class="kpi"><span>Labour cost</span><b class="sm">${rp(cost)}</b></div>
          <div class="kpi"><span>Labour % of sales</span><b>${pct == null ? '—' : num(pct, 1) + '%'}</b></div></div>
          ${gap ? `<div class="note warn">${gap} store-day${gap > 1 ? 's have' : ' has'} sales but no paid hours, or hours but no sales. They are left out of IPLH and labour %. Check the schedule, attendance or Sales Data for those days (Store-days tab).</div>` : ''}
          ${days.length ? `<div class="grid2"><div class="card"><div class="chart-h"><h2>IPLH by day</h2><span class="muted small">hover for details</span></div>
            ${barChart('IPLH by day', dates.map(([d, x]) => ({ x: dLabel(d), v: x.hrs ? Math.round((10 * x.items) / x.hrs) / 10 : null, tip: `${dLabel(d)}: IPLH ${x.hrs ? num(x.items / x.hrs, 1) : '—'} · ${num(x.items)} items · ${num(x.hrs)} h` })))}</div>
            <div class="card"><div class="chart-h"><h2>IPLH by store</h2><span class="muted small">hover for details</span></div>
            ${barChart('IPLH by store', stores.map((s) => ({ x: s.name, v: s.iplh == null ? null : Math.round(10 * s.iplh) / 10, tip: `${s.name}: IPLH ${s.iplh == null ? '—' : num(s.iplh, 1)} · ${num(s.items)} items · ${num(s.hrs)} h · ${rp(s.cost)}` })), 380)}</div></div>` : empty('No sales or attendance in this range.')}`;
      } else if (tab === 'stores') {
        const rows = byStore();
        body.innerHTML = rows.length ? `<div class="card flush"><div class="tbl-wrap"><table class="tbl"><thead><tr><th>Store</th><th class="r">Days</th><th class="r">Items</th><th class="r">Sales</th><th class="r">Paid hours</th><th class="r">IPLH</th><th class="r">Labour cost</th><th class="r">Labour %</th></tr></thead><tbody>
          ${rows.map((s) => `<tr><td><b>${esc(s.name)}</b></td><td class="r">${s.days}</td><td class="r">${num(s.items)}</td><td class="r">${rp(s.rev)}</td><td class="r">${num(s.hrs)}</td><td class="r"><b>${s.iplh == null ? '—' : num(s.iplh, 1)}</b></td><td class="r">${rp(s.cost)}</td><td class="r">${s.pct == null ? '—' : num(s.pct, 1) + '%'}</td></tr>`).join('')}</tbody></table></div></div>` : empty('No data in this range.');
      } else if (tab === 'days') {
        body.innerHTML = days.length ? `<div class="card flush"><div class="tbl-wrap"><table class="tbl compact"><thead><tr><th>Date</th><th>Store</th><th class="r">Items</th><th class="r">Sales</th><th class="r">Baristas</th><th class="r">Paid hours</th><th class="r">IPLH</th><th class="r">Labour cost</th><th class="r">Labour %</th></tr></thead><tbody>
          ${days.map((d) => `<tr class="${Number(d.labour_hours) > 0 && Number(d.items) > 0 ? '' : 'dim'}"><td class="nowrap"><a href="#/attendance?from=${d.work_date}&to=${d.work_date}&store=${d.store_id}">${ymd(d.work_date)}</a></td><td>${esc(d.store_name)}</td><td class="r">${num(d.items)}</td><td class="r">${rp(d.revenue)}</td><td class="r">${d.baristas}</td><td class="r">${num(d.labour_hours)}</td><td class="r"><b>${d.iplh == null ? '—' : num(d.iplh, 1)}</b></td><td class="r">${rp(d.labour_cost)}</td><td class="r">${d.cost_pct == null || !Number(d.labour_hours) ? '—' : num(d.cost_pct, 1) + '%'}</td></tr>`).join('')}</tbody></table></div></div>` : empty('No data in this range.');
      } else {
        body.innerHTML = people.length ? `<div class="card flush"><div class="tbl-wrap"><table class="tbl compact"><thead><tr><th>Barista</th><th>Home store</th><th class="r">Shifts</th><th class="r">Present</th><th class="r">Late</th><th class="r">Absent</th><th class="r">Incomplete</th><th class="r">Paid leave</th><th class="r">Unpaid leave</th><th class="r">Paid hours</th><th class="r">IPLH</th><th class="r">Earnings</th></tr></thead><tbody>
          ${people.map((p) => `<tr><td><b>${esc(p.full_name)}</b> <span class="tiny muted">${esc(p.emp_position)}</span></td><td class="small">${esc(p.home_store ?? '')}</td><td class="r">${p.shifts}</td><td class="r">${p.present}</td>
            <td class="r ${p.late ? 'warn-t' : ''}">${p.late}</td><td class="r ${p.absent ? 'bad-t' : ''}">${p.absent}</td><td class="r">${p.incomplete}</td><td class="r">${p.leave_paid}</td><td class="r">${p.leave_unpaid}</td>
            <td class="r">${num(p.paid_hours)}</td><td class="r"><b>${p.iplh == null ? '—' : num(p.iplh, 1)}</b></td><td class="r">${rp(p.earnings)}</td></tr>`).join('')}</tbody></table></div></div>` : empty('No baristas worked in this range.');
      }
    }
    [fromI, toI, storeS].forEach((x) => x.addEventListener('change', load));
    el.querySelector('[data-xls]')!.addEventListener('click', () => exportExcel(`labor-${from}-${to}`, 'Labor', tab === 'baristas'
      ? people.map((p) => ({ Barista: p.full_name, Position: p.emp_position, 'Home store': p.home_store ?? '', Shifts: p.shifts, Present: p.present, Late: p.late, Absent: p.absent, Incomplete: p.incomplete,
        'Paid leave days': p.leave_paid, 'Unpaid leave days': p.leave_unpaid, 'Paid hours': Number(p.paid_hours), IPLH: p.iplh == null ? '' : Number(p.iplh), Earnings: Number(p.earnings) }))
      : tab === 'days' ? days.map((d) => ({ Date: d.work_date, Store: d.store_name, Items: Number(d.items), Sales: Number(d.revenue), Baristas: d.baristas, 'Paid hours': Number(d.labour_hours),
        IPLH: d.iplh == null ? '' : Number(d.iplh), 'Labour cost': Number(d.labour_cost), 'Labour %': d.cost_pct == null ? '' : Number(d.cost_pct) }))
      : byStore().map((s) => ({ Store: s.name, Days: s.days, Items: s.items, Sales: s.rev, 'Paid hours': s.hrs, IPLH: s.iplh == null ? '' : Math.round(10 * s.iplh) / 10, 'Labour cost': s.cost, 'Labour %': s.pct == null ? '' : Math.round(10 * s.pct) / 10 }))));
    load();
  },
};

// ═════════════════════════════════════════════════════════════════════════
// Monthly Payroll Summary
// ═════════════════════════════════════════════════════════════════════════
export const payrollPage: Page = {
  key: 'payroll', title: 'Monthly Payroll Summary', icon: 'receipt', section: SECTION,
  render(el, ctx, params) {
    let month = params.get('month') || wibDate().slice(0, 7);
    el.innerHTML = `<div class="toolbar"><label class="inline">Month <input type="month" class="sel" data-m value="${month}"></label><span class="grow"></span>
        <button class="btn sm" data-xls>${icon('download')}Excel</button></div>
      <div data-body></div>
      <p class="muted small">Hours are paid hours from attendance (same as the Attendance Report). Each store’s incentive is shared out by the hours each barista worked at that store this month, so someone who helped at another store gets a share there too. Leave hours don’t count toward the share. Pay is calculated here as a summary; payment itself happens in payroll.</p>`;
    const body = el.querySelector<HTMLElement>('[data-body]')!, mI = el.querySelector<HTMLInputElement>('[data-m]')!;
    let rows: Row[] = [], people: Row[] = [];
    async function load() {
      month = mI.value; setParams('payroll', { month });
      body.innerHTML = empty('Loading…');
      try {
        rows = await rpc<Row[]>('payroll_month', { p_month: month + '-01' });
        const m = new Map<string, Row>();
        rows.forEach((r) => {
          const p = m.get(r.employee_id) ?? { full_name: r.full_name, emp_position: r.emp_position, stores: [] as Row[], hours: 0, earnings: 0, share: 0, lp: 0, lu: 0 };
          p.stores.push(r); p.hours += Number(r.hours); p.earnings += Number(r.earnings); p.share += Number(r.incentive_share); p.lp += r.leave_paid; p.lu += r.leave_unpaid;
          m.set(r.employee_id, p);
        });
        people = [...m.values()];
        const stores = ctx.stores.filter((s) => !s.is_test);
        const inc = new Map(rows.map((r) => [r.store_id, r]));
        body.innerHTML = `<div class="kpis four"><div class="kpi"><span>Baristas paid</span><b>${people.length}</b></div><div class="kpi"><span>Paid hours</span><b>${num(sum(people, 'hours'))}</b></div>
          <div class="kpi"><span>Wages</span><b class="sm">${rp(sum(people, 'earnings'))}</b></div><div class="kpi"><span>Incentives shared</span><b class="sm">${rp(sum(people, 'share'))}</b></div></div>
          <div class="card"><h2>Store incentives · ${esc(new Intl.DateTimeFormat('en-GB', { month: 'long', year: 'numeric', timeZone: 'UTC' }).format(new Date(month + '-01T00:00:00Z')))}</h2>
            <div class="inc-grid">${stores.map((s) => { const r = inc.get(s.id); return `<form class="inc" data-store="${s.id}"><b>${esc(s.name)}</b>
              <input name="amount" inputmode="numeric" placeholder="Rp 0" value="${r && Number(r.incentive) ? Number(r.incentive) : ''}"><span class="tiny muted">${r ? num(r.store_hours) + ' h worked' : 'no hours'}</span>
              <button class="btn sm">Save</button></form>`; }).join('')}</div>
            <p class="muted small">Type the store’s incentive for the month and Save. Empty or 0 removes it.</p></div>
          ${people.length ? `<div class="card flush"><div class="tbl-wrap"><table class="tbl"><thead><tr><th>Barista</th><th>Hours by store</th><th class="r">Paid hours</th><th class="r">Leave (paid / unpaid)</th><th class="r">Wages</th><th class="r">Incentive</th><th class="r">Total</th></tr></thead><tbody>
            ${people.map((p) => `<tr><td><b>${esc(p.full_name)}</b> <span class="tiny muted">${esc(p.emp_position)}</span></td>
              <td class="small">${p.stores.filter((s: Row) => Number(s.hours) > 0).map((s: Row) => `${esc(s.store_name ?? '—')} ${num(s.hours)} h${Number(s.incentive_share) ? ` <span class="muted">(${rp(s.incentive_share)})</span>` : ''}`).join('<br>') || '—'}</td>
              <td class="r">${num(p.hours)}</td><td class="r">${p.lp} / ${p.lu}</td><td class="r">${rp(p.earnings)}</td><td class="r">${rp(p.share)}</td><td class="r"><b>${rp(p.earnings + p.share)}</b></td></tr>`).join('')}</tbody></table></div></div>` : empty('No barista hours this month.')}`;
        body.querySelectorAll<HTMLFormElement>('form.inc').forEach((f) => f.addEventListener('submit', async (e) => {
          e.preventDefault();
          const amount = Number(String(new FormData(f).get('amount')).replace(/\D/g, '') || 0), btn = f.querySelector('button');
          busy(btn, true);
          try { await rpc('set_store_incentive', { p_store: f.dataset.store, p_month: month + '-01', p_amount: amount, p_note: null }); toast('Saved.'); load(); }
          catch (err) { toast((err as Error).message, 'bad'); busy(btn, false); }
        }));
      } catch (e) { fail(body, e); }
    }
    mI.addEventListener('change', load);
    el.querySelector('[data-xls]')!.addEventListener('click', () => exportExcel(`payroll-${month}`, 'Payroll', rows.filter((r) => Number(r.hours) > 0 || Number(r.earnings) > 0).map((r) => ({
      Barista: r.full_name, Position: r.emp_position, Store: r.store_name ?? '', Hours: Number(r.hours), 'Store hours': Number(r.store_hours), 'Store incentive': Number(r.incentive),
      'Incentive share': Number(r.incentive_share), Wages: Number(r.earnings), 'Paid leave days': r.leave_paid, 'Unpaid leave days': r.leave_unpaid,
    }))));
    load();
  },
};

// ═════════════════════════════════════════════════════════════════════════
// Barista Report
// ═════════════════════════════════════════════════════════════════════════
export const baristaReportPage: Page = {
  key: 'barista-report', title: 'Barista Report', icon: 'users', section: SECTION,
  async render(el) {
    el.innerHTML = `<div class="toolbar wrap"><select class="sel" data-store><option value="">All stores</option></select><select class="sel" data-am><option value="">All area managers</option></select>
      <input type="search" class="sel" placeholder="Search name or email" data-q><span class="grow"></span><span class="muted small" data-n></span><button class="btn sm" data-xls>${icon('download')}Excel</button></div>
      <div class="card flush"><div class="tbl-wrap" data-body></div></div>
      <p class="muted small">Every active barista, their parent (home) store and that store’s area manager. Test people are left out.</p>`;
    const body = el.querySelector<HTMLElement>('[data-body]')!;
    const sS = el.querySelector<HTMLSelectElement>('[data-store]')!, aS = el.querySelector<HTMLSelectElement>('[data-am]')!, qI = el.querySelector<HTMLInputElement>('[data-q]')!;
    let rows: Row[] = [], shown: Row[] = [];
    function show() {
      const s = qI.value.trim().toLowerCase();
      shown = rows.filter((r) => (!sS.value || r.store_name === sS.value) && (!aS.value || (r.area_managers ?? 'No area manager').split(', ').includes(aS.value))
        && (!s || `${r.full_name} ${r.email}`.toLowerCase().includes(s)));
      el.querySelector('[data-n]')!.textContent = `${shown.length} baristas`;
      body.innerHTML = shown.length ? `<table class="tbl"><thead><tr><th>Barista</th><th>Position</th><th>Store</th><th>Area</th><th>Area manager</th><th>Hired</th><th>Phone</th></tr></thead><tbody>
        ${shown.map((r) => `<tr><td><b>${esc(r.full_name)}</b>${r.captain ? ' <span class="pill info">Captain of store</span>' : ''}<div class="tiny muted">${esc(r.email)}</div></td><td>${esc(r.emp_position)}</td>
          <td>${esc(r.store_name ?? '—')}</td><td class="small">${esc(r.area ?? '')}</td><td>${r.area_managers ? esc(r.area_managers) : '<span class="muted">No area manager</span>'}</td>
          <td class="nowrap small">${ymd(r.hire_date)}</td><td class="small nowrap">${esc(r.phone ?? '')}</td></tr>`).join('')}</tbody></table>` : empty('No baristas match.');
    }
    try {
      rows = await rpc<Row[]>('barista_report');
      const uniq = (xs: string[]) => [...new Set(xs)].sort();
      sS.innerHTML += uniq(rows.map((r) => r.store_name).filter(Boolean)).map((s) => `<option>${esc(s)}</option>`).join('');
      aS.innerHTML += uniq(rows.flatMap((r) => (r.area_managers ?? 'No area manager').split(', '))).map((s) => `<option>${esc(s)}</option>`).join('');
      [sS, aS].forEach((x) => x.addEventListener('change', show));
      qI.addEventListener('input', show);
      show();
    } catch (e) { fail(body, e); }
    el.querySelector('[data-xls]')!.addEventListener('click', () => exportExcel('barista-report', 'Baristas', shown.map((r) => ({
      Barista: r.full_name, Email: r.email, Position: r.emp_position, Store: r.store_name ?? '', Area: r.area ?? '', 'Area manager': r.area_managers ?? '', 'Store captain': r.captain ? 'Yes' : '',
      Hired: r.hire_date ?? '', Phone: r.phone ?? '',
    }))));
  },
};
