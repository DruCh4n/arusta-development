import { sb, q, rpc, wibDate, addDays, dayLabel, type Row } from '../supa';
import { esc, icon, fail, empty, exportExcel } from '../ui';
import { openLeave, openClaim, statusPill, dateRange, rp, stepName } from '../requests';
import { storeSelect, setParams, badgesChanged, type Page, type Ctx } from './pages';

function tabs(el: HTMLElement, list: [string, string][], active: string, onPick: (k: string) => void) {
  el.innerHTML = list.map(([k, label]) => `<button class="tab ${k === active ? 'on' : ''}" data-tab="${k}">${esc(label)}</button>`).join('');
  el.querySelectorAll<HTMLButtonElement>('[data-tab]').forEach((b) => b.addEventListener('click', () => {
    el.querySelectorAll('.tab').forEach((x) => x.classList.toggle('on', x === b));
    onPick(b.dataset.tab!);
  }));
}

// ── Leave ───────────────────────────────────────────────────────────────
export const leavePage: Page = {
  key: 'leave', title: 'Leave', icon: 'sun', section: 'Time off & Claims',
  render(el, ctx, params) {
    let tab = params.get('tab') || 'waiting';
    let store = params.get('store') || '';
    let status = params.get('status') || '';
    let year = Number(params.get('year')) || Number(wibDate().slice(0, 4));
    el.innerHTML = `<div class="tabs" data-tabs></div><div class="toolbar" data-bar></div><div data-body></div>`;
    const body = el.querySelector<HTMLElement>('[data-body]')!;
    const bar = el.querySelector<HTMLElement>('[data-bar]')!;
    tabs(el.querySelector('[data-tabs]')!, [['waiting', 'Waiting for you'], ['overview', 'Who’s off'], ['all', 'All requests'], ['balances', 'Balances']], tab, (k) => { tab = k; load(); });

    const inStore = (r: Row) => !store || r.home_store_id === store;
    const reload = () => { badgesChanged(); load(); };

    async function load() {
      setParams('leave', { tab, store, status: tab === 'all' ? status : '', year: tab === 'balances' ? String(year) : '' });
      bar.innerHTML = storeSelect(ctx, store, { all: true })
        + (tab === 'all' ? `<select class="sel" data-st><option value="">All statuses</option>${['submitted', 'approved', 'rejected', 'cancelled'].map((s) => `<option value="${s}" ${s === status ? 'selected' : ''}>${s === 'submitted' ? 'Waiting' : s[0].toUpperCase() + s.slice(1)}</option>`).join('')}</select>` : '')
        + (tab === 'balances' ? `<select class="sel" data-yr>${[year - 1, year, year + 1].map((y) => `<option ${y === year ? 'selected' : ''}>${y}</option>`).join('')}</select>` : '')
        + `<span class="grow"></span>${tab === 'all' || tab === 'balances' ? `<button class="btn sm" data-xls>${icon('download')}Excel</button>` : ''}`;
      bar.querySelector<HTMLSelectElement>('select[name=store]')!.addEventListener('change', (e) => { store = (e.target as HTMLSelectElement).value; load(); });
      bar.querySelector<HTMLSelectElement>('[data-st]')?.addEventListener('change', (e) => { status = (e.target as HTMLSelectElement).value; load(); });
      bar.querySelector<HTMLSelectElement>('[data-yr]')?.addEventListener('change', (e) => { year = Number((e.target as HTMLSelectElement).value); load(); });
      body.innerHTML = empty('Loading…');
      try {
        if (tab === 'balances') return await balances();
        let qy = sb.from('leave_view').select('*').neq('status', 'draft');
        if (tab === 'waiting') qy = qy.eq('can_decide', true);
        if (tab === 'overview') qy = qy.eq('status', 'approved').gte('end_date', wibDate()).lte('start_date', addDays(wibDate(), 14));
        if (tab === 'all' && status) qy = qy.eq('status', status);
        const rows = (await q<Row[]>(qy.order('start_date', { ascending: tab !== 'all' }).limit(400))).filter(inStore);
        if (tab === 'overview') return overview(rows);
        body.innerHTML = `<div class="card flush"><div class="tbl-wrap">${rows.length ? table(rows) : empty(tab === 'waiting' ? 'Nothing waiting for you. 🎉' : 'No requests.')}</div></div>`;
        body.querySelectorAll<HTMLElement>('[data-open]').forEach((b) => b.addEventListener('click', () => openLeave(b.dataset.open!, reload)));
        bar.querySelector('[data-xls]')?.addEventListener('click', () => exportExcel('leave_requests', 'Leave', rows.map((r) => ({
          Name: r.full_name, Position: r.emp_position, Store: r.store_name ?? 'Head office', Type: r.type_name, Paid: r.paid ? 'Yes' : 'No',
          From: r.start_date, To: r.end_date, Days: Number(r.days), Status: r.status, Step: stepName(r.step), Reason: r.reason ?? '', Note: r.decision_note ?? '',
        }))));
      } catch (e) { fail(body, e); }
    }

    const table = (rows: Row[]) => `<table class="tbl"><thead><tr><th>Person</th><th>Type</th><th>Dates</th><th class="r">Days</th><th>Status</th><th>Reason</th><th></th></tr></thead><tbody>
      ${rows.map((r) => `<tr><td><b>${esc(r.full_name)}</b><div class="tiny muted">${esc(r.emp_position)} · ${esc(r.store_name ?? 'Head office')}</div></td>
        <td>${esc(r.type_name)}${r.paid ? '' : ' <span class="pill muted">Unpaid</span>'}${r.corrects_id ? ' <span class="pill warn">Correction</span>' : ''}</td>
        <td class="nowrap">${esc(dateRange(r.start_date, r.end_date))}</td><td class="r">${r.days}</td>
        <td>${statusPill(r.status)}${r.status === 'submitted' ? `<div class="tiny muted">${esc(stepName(r.step))}${r.boss_name && r.step === 'boss' ? `: ${esc(r.boss_name)}` : ''}</div>` : ''}</td>
        <td class="small">${esc(r.reason ?? '')}</td>
        <td class="r"><button class="btn sm ${r.can_decide ? 'primary' : ''}" data-open="${r.id}">${r.can_decide ? 'Decide' : 'Open'}</button></td></tr>`).join('')}</tbody></table>`;

    async function overview(rows: Row[]) {
      const today = wibDate();
      const now = rows.filter((r) => r.start_date <= today && r.end_date >= today);
      const soon = rows.filter((r) => r.start_date > today);
      const waiting = (await q<Row[]>(sb.from('leave_view').select('id, home_store_id').eq('status', 'submitted'))).filter(inStore).length;
      const card = (title: string, list: Row[]) => `<div class="card"><h2>${esc(title)} <span class="muted">${list.length}</span></h2>${list.length ? `<div class="plist flat">${list.map((r) => `<button class="prow btnrow" data-open="${r.id}"><div><b>${esc(r.full_name)}</b><small>${esc(r.type_name)} · ${esc(r.store_name ?? 'Head office')}</small></div><div class="r"><b>${esc(dateRange(r.start_date, r.end_date))}</b><small>${r.days} day${r.days == 1 ? '' : 's'}</small></div></button>`).join('')}</div>` : empty('Nobody.')}</div>`;
      body.innerHTML = `<div class="grid3">${card('Off today', now)}${card('Off in the next 14 days', soon)}
        <div class="card"><h2>Waiting for a decision</h2><a class="wait-row" href="#/leave?tab=all&status=submitted"><span>Leave requests waiting</span><b class="${waiting ? 'warn' : ''}">${waiting}</b></a></div></div>`;
      body.querySelectorAll<HTMLElement>('[data-open]').forEach((b) => b.addEventListener('click', () => openLeave(b.dataset.open!, reload)));
    }

    async function balances() {
      const rows = (await rpc<Row[]>('leave_balances_overview', { p_year: year })).filter((r) => !store || ctx.stores.find((s) => s.id === store)?.name === r.store_name);
      body.innerHTML = `<div class="card flush"><div class="tbl-wrap">${rows.length ? `<table class="tbl"><thead><tr><th>Person</th><th>Store</th><th class="r">Annual entitlement</th><th class="r">Used</th><th class="r">Waiting</th><th class="r">Remaining</th><th class="r">Other leave used</th><th class="r">PH days</th><th>PH use by</th></tr></thead><tbody>
        ${rows.map((r) => `<tr><td><b>${esc(r.full_name)}</b> <span class="tiny muted">${esc(r.emp_position)}</span></td><td>${esc(r.store_name ?? 'Head office')}</td>
          ${r.eligible ? `<td class="r">${r.annual_entitlement}</td><td class="r">${r.annual_used}</td><td class="r">${r.annual_pending}</td><td class="r"><b>${r.annual_remaining}</b></td>` : `<td class="r muted" colspan="4">No leave (PT, JB, Intern)</td>`}
          <td class="r">${Number(r.other_used) || ''}</td>
          <td class="r">${r.kind === 'barista' ? `${r.ph_available}${r.ph_expired ? ` <span class="tiny bad-t">(${r.ph_expired} expired)</span>` : ''}` : '—'}</td>
          <td class="nowrap">${r.ph_next_use_by ? esc(dayLabel(r.ph_next_use_by)) : ''}</td></tr>`).join('')}</tbody></table>` : empty('No people.')}</div></div>
        <p class="muted small">Used counts approved leave only. PH days: one per public holiday worked, usable within 30 days.</p>`;
      bar.querySelector('[data-xls]')?.addEventListener('click', () => exportExcel(`leave_balances_${year}`, 'Balances', rows.map((r) => ({
        Name: r.full_name, Position: r.emp_position, Store: r.store_name ?? 'Head office', 'Annual entitlement': r.eligible ? Number(r.annual_entitlement) : 0,
        'Annual used': Number(r.annual_used), 'Annual waiting': Number(r.annual_pending), 'Annual remaining': r.eligible ? Number(r.annual_remaining) : 0,
        'Other leave used': Number(r.other_used), 'PH available': r.ph_available ?? 0, 'PH expired': r.ph_expired ?? 0, 'PH next use-by': r.ph_next_use_by ?? '',
      }))));
    }
    load();
  },
};

// ── Claims ──────────────────────────────────────────────────────────────
export const claimsPage: Page = {
  key: 'claims', title: 'Claims', icon: 'receipt', section: 'Time off & Claims',
  render(el, ctx: Ctx, params) {
    let tab = params.get('tab') || 'waiting';
    let store = params.get('store') || '';
    let status = params.get('status') || '';
    el.innerHTML = `<div class="tabs" data-tabs></div><div class="toolbar" data-bar></div><div class="chips" data-sum></div><div class="card flush"><div class="tbl-wrap" data-body></div></div>`;
    const body = el.querySelector<HTMLElement>('[data-body]')!;
    const bar = el.querySelector<HTMLElement>('[data-bar]')!;
    tabs(el.querySelector('[data-tabs]')!, [['waiting', 'Waiting for you'], ['all', 'All claims']], tab, (k) => { tab = k; load(); });
    const reload = () => { badgesChanged(); load(); };

    async function load() {
      setParams('claims', { tab, store, status: tab === 'all' ? status : '' });
      bar.innerHTML = storeSelect(ctx, store, { all: true })
        + (tab === 'all' ? `<select class="sel" data-st><option value="">All statuses</option>${[['submitted', 'Waiting'], ['store_review', 'Sent back'], ['approved', 'Approved'], ['rejected', 'Rejected'], ['cancelled', 'Cancelled']].map(([s, l]) => `<option value="${s}" ${s === status ? 'selected' : ''}>${l}</option>`).join('')}</select>` : '')
        + `<span class="grow"></span><button class="btn sm" data-xls>${icon('download')}Excel</button>`;
      bar.querySelector<HTMLSelectElement>('select[name=store]')!.addEventListener('change', (e) => { store = (e.target as HTMLSelectElement).value; load(); });
      bar.querySelector<HTMLSelectElement>('[data-st]')?.addEventListener('change', (e) => { status = (e.target as HTMLSelectElement).value; load(); });
      body.innerHTML = empty('Loading…');
      try {
        let qy = sb.from('claims_view').select('*').neq('status', 'draft');
        if (tab === 'waiting') qy = qy.eq('can_decide', true);
        if (tab === 'all' && status) qy = qy.eq('status', status);
        if (store) qy = qy.eq('store_id', store);
        const rows = await q<Row[]>(qy.order('submitted_at', { ascending: false, nullsFirst: false }).limit(400));
        const owed = rows.filter((r) => r.status === 'approved').reduce((s, r) => s + Number(r.total_approved), 0);
        el.querySelector('[data-sum]')!.innerHTML = tab === 'all' ? `<span class="chip plain">Approved (owed): <b>${rp(owed)}</b></span>` : '';
        body.innerHTML = rows.length ? `<table class="tbl"><thead><tr><th>Number</th><th>Person</th><th>Claim</th><th class="r">Receipts</th><th class="r">Claimed</th><th class="r">Approved</th><th>Status</th><th></th></tr></thead><tbody>
          ${rows.map((r) => `<tr><td class="nowrap"><b>${esc(r.number)}</b><div class="tiny muted">${r.submitted_at ? esc(dayLabel(r.submitted_at.slice(0, 10))) : ''}</div></td>
            <td><b>${esc(r.full_name)}</b><div class="tiny muted">${esc(r.emp_position)} · ${esc(r.store_name ?? 'Head office')}</div></td>
            <td>${esc(r.title ?? '')}</td><td class="r">${r.receipts}</td><td class="r nowrap">${rp(r.total_claimed)}</td>
            <td class="r nowrap">${r.status === 'approved' ? rp(r.total_approved) : '—'}</td>
            <td>${statusPill(r.status)}${r.status === 'submitted' ? `<div class="tiny muted">${esc(stepName(r.step))}</div>` : ''}</td>
            <td class="r"><button class="btn sm ${r.can_decide ? 'primary' : ''}" data-open="${r.id}">${r.can_decide ? 'Decide' : 'Open'}</button></td></tr>`).join('')}</tbody></table>`
          : empty(tab === 'waiting' ? 'Nothing waiting for you. 🎉' : 'No claims.');
        body.querySelectorAll<HTMLElement>('[data-open]').forEach((b) => b.addEventListener('click', () => openClaim(b.dataset.open!, reload)));
        bar.querySelector('[data-xls]')!.addEventListener('click', () => exportExcel('claims', 'Claims', rows.map((r) => ({
          Number: r.number, Name: r.full_name, Position: r.emp_position, Store: r.store_name ?? 'Head office', Claim: r.title ?? '',
          Receipts: r.receipts, Claimed: Number(r.total_claimed), Approved: r.status === 'approved' ? Number(r.total_approved) : 0,
          Status: r.status, Step: stepName(r.step), Submitted: r.submitted_at?.slice(0, 10) ?? '', Note: r.decision_note ?? '',
        }))));
      } catch (e) { fail(body, e); }
    }
    load();
  },
};
