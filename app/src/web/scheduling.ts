// Phase 3 web pages: Change Shift approvals, Manpower Movement, Coverage, Store Captains, Meeting QR.
import QRCode from 'qrcode';
import { sb, q, rpc, wibDate, weekStart, addDays, dayLabel, wibTime, hours, type Row } from '../supa';
import { esc, icon, pill, toast, fail, empty, modal, ask, busy, exportExcel } from '../ui';
import { historyHtml } from '../requests';
import { storeSelect, setParams, badgesChanged, type Page, type Ctx } from './pages';
import { locate } from '../m/camera';

// ── Shared: shift-change status and detail ──────────────────────────────
const CH_LABEL: Record<string, string> = {
  waiting_am: 'Waiting for area manager', waiting_colleague: 'Waiting for colleague', approved: 'Approved',
  rejected: 'Rejected', declined: 'Declined by colleague', cancelled: 'Cancelled',
};
const CH_TONE: Record<string, string> = { waiting_am: 'waiting', waiting_colleague: 'pending', approved: 'approved', rejected: 'rejected', declined: 'rejected', cancelled: 'withdrawn' };
export const changePill = (s: string) => pill(CH_TONE[s] ?? s, CH_LABEL[s] ?? s);
export const changeWhat = (r: Row) => r.kind === 'swap'
  ? `${esc(r.requester_name)} (${esc(r.req_label)}) ⇄ ${esc(r.colleague_name)} (${esc(r.col_label ?? '')})`
  : `${esc(r.colleague_name)} covers ${esc(r.requester_name)}’s ${esc(r.req_label)}`;

export async function openShiftChange(r: Row, onDone: () => void) {
  const hist = await historyHtml('shift_change', r.id);
  const m = modal(`${r.kind === 'swap' ? 'Swap' : 'Cover'} · ${dayLabel(r.work_date, { weekday: 'long', day: 'numeric', month: 'short' })}`, `<div class="detail">
    <div class="kv"><span>Store</span><b>${esc(r.store_name)}</b></div>
    <div class="kv"><span>Change</span><b>${changeWhat(r)}</b></div>
    <div class="kv"><span>Status</span><b>${changePill(r.status)}</b></div>
    ${r.reason ? `<div class="kv"><span>Reason</span><b>${esc(r.reason)}</b></div>` : ''}
    ${r.am_note ? `<div class="kv"><span>Manager note</span><b>${esc(r.am_note)}</b></div>` : ''}
    ${r.colleague_note ? `<div class="kv"><span>Colleague note</span><b>${esc(r.colleague_note)}</b></div>` : ''}
    ${hist}
    ${r.can_decide ? `<p class="muted small">If you approve, ${esc(r.colleague_name)} is asked to accept on their phone. The schedule changes when they accept.</p>
      <div class="actions"><button class="btn" data-no>Reject</button><button class="btn primary" data-ok>Approve</button></div>` : ''}
  </div>`, { wide: true });
  m.el.querySelector<HTMLButtonElement>('[data-ok]')?.addEventListener('click', async (e) => {
    busy(e.currentTarget as HTMLButtonElement, true);
    try { await rpc('decide_shift_change', { p_id: r.id, p_approve: true, p_note: null }); toast(`Approved. Waiting for ${r.colleague_name}.`); m.close(); onDone(); }
    catch (err) { toast((err as Error).message, 'bad'); busy(e.currentTarget as HTMLButtonElement, false); }
  });
  m.el.querySelector('[data-no]')?.addEventListener('click', async () => {
    const note = await ask('Reject shift change', 'Note for the barista (required)', { required: true, ok: 'Reject' });
    if (note === null) return;
    try { await rpc('decide_shift_change', { p_id: r.id, p_approve: false, p_note: note }); toast('Rejected.'); m.close(); onDone(); }
    catch (err) { toast((err as Error).message, 'bad'); }
  });
}

export function tabs(el: HTMLElement, list: [string, string][], active: string, onPick: (k: string) => void) {
  el.innerHTML = list.map(([k, label]) => `<button class="tab ${k === active ? 'on' : ''}" data-tab="${k}">${esc(label)}</button>`).join('');
  el.querySelectorAll<HTMLButtonElement>('[data-tab]').forEach((b) => b.addEventListener('click', () => {
    el.querySelectorAll('.tab').forEach((x) => x.classList.toggle('on', x === b));
    onPick(b.dataset.tab!);
  }));
}

// ── Change Shift ────────────────────────────────────────────────────────
export const shiftChangesPage: Page = {
  key: 'shift-changes', title: 'Shift Changes', icon: 'swap', section: 'Shift & Attendance',
  render(el, _ctx, params) {
    let tab = params.get('tab') || 'waiting';
    el.innerHTML = `<div class="tabs" data-tabs></div><div class="toolbar"><span class="grow"></span><button class="btn sm" data-xls>${icon('download')}Excel</button></div><div class="card flush"><div class="tbl-wrap" data-body></div></div>
      <p class="muted small">Baristas ask on their phone (My Shift → Change). Only shifts from tomorrow on can be changed. Swap: both work that day and trade shifts. Cover: a free colleague works the shift and the asker is off.</p>`;
    const body = el.querySelector<HTMLElement>('[data-body]')!;
    let rows: Row[] = [];
    tabs(el.querySelector('[data-tabs]')!, [['waiting', 'Waiting for you'], ['all', 'All changes']], tab, (k) => { tab = k; load(); });
    async function load() {
      setParams('shift-changes', { tab });
      body.innerHTML = empty('Loading…');
      try {
        rows = await rpc<Row[]>('shift_changes_list', { p_scope: tab === 'waiting' ? 'waiting' : 'all' });
        body.innerHTML = rows.length ? `<table class="tbl"><thead><tr><th>Day</th><th>Store</th><th>Type</th><th>Change</th><th>Status</th><th>Reason</th><th></th></tr></thead><tbody>
          ${rows.map((r, i) => `<tr><td class="nowrap"><b>${esc(dayLabel(r.work_date))}</b></td><td>${esc(r.store_name)}</td><td>${r.kind === 'swap' ? 'Swap' : 'Cover'}</td>
            <td class="small">${changeWhat(r)}</td><td>${changePill(r.status)}</td><td class="small">${esc(r.reason ?? '')}</td>
            <td class="r"><button class="btn sm ${r.can_decide ? 'primary' : ''}" data-i="${i}">${r.can_decide ? 'Decide' : 'Open'}</button></td></tr>`).join('')}</tbody></table>`
          : empty(tab === 'waiting' ? 'Nothing waiting for you. 🎉' : 'No shift changes yet.');
        body.querySelectorAll<HTMLElement>('[data-i]').forEach((b) => b.addEventListener('click', () => openShiftChange(rows[Number(b.dataset.i)], () => { badgesChanged(); load(); })));
      } catch (e) { fail(body, e); }
    }
    el.querySelector('[data-xls]')!.addEventListener('click', () => exportExcel('shift_changes', 'Shift changes', rows.map((r) => ({
      Day: r.work_date, Store: r.store_name, Type: r.kind, Asker: r.requester_name, 'Asker shift': r.req_label, Colleague: r.colleague_name,
      'Colleague shift': r.col_label ?? '', Status: CH_LABEL[r.status] ?? r.status, Reason: r.reason ?? '', 'Manager note': r.am_note ?? '',
    }))));
    load();
  },
};

// ── Manpower Movement ───────────────────────────────────────────────────
const MOVE_TONE: Record<string, string> = { 'Away now': 'info', 'Starts soon': 'pending', Returned: 'withdrawn', Done: 'approved', Cancelled: 'withdrawn' };
export const movesPage: Page = {
  key: 'moves', title: 'Manpower Movement', icon: 'move', section: 'Shift & Attendance',
  render(el, ctx: Ctx) {
    let all = false;
    el.innerHTML = `<div class="toolbar"><label class="chk"><input type="checkbox" data-all> Show past and cancelled</label><span class="grow"></span>
      <button class="btn sm" data-xls>${icon('download')}Excel</button><button class="btn sm primary" data-new>${icon('plus')}Move a person</button></div>
      <div class="card flush"><div class="tbl-wrap" data-body></div></div>
      <p class="muted small">Temporary: the person appears on the other store’s schedule and clock screen between the two dates, then returns by themselves. Shifts already planned for those days move with them. Permanent: changes their home store from the start date.</p>`;
    const body = el.querySelector<HTMLElement>('[data-body]')!;
    let rows: Row[] = [];
    async function load() {
      body.innerHTML = empty('Loading…');
      try {
        rows = await rpc<Row[]>('moves_list', { p_all: all });
        body.innerHTML = rows.length ? `<table class="tbl"><thead><tr><th>Person</th><th>Type</th><th>From → To</th><th>Dates</th><th>State</th><th>Note</th><th></th></tr></thead><tbody>
          ${rows.map((m) => `<tr><td><b>${esc(m.full_name)}</b> <span class="tiny muted">${esc(m.emp_position)}</span></td><td>${m.kind === 'temporary' ? 'Temporary' : 'Permanent'}</td>
            <td>${esc(m.from_store ?? '—')} → <b>${esc(m.to_store)}</b></td>
            <td class="nowrap">${esc(dayLabel(m.start_date))}${m.end_date && m.kind === 'temporary' ? ` – ${esc(dayLabel(m.end_date))}` : m.kind === 'permanent' ? ' onward' : ''}</td>
            <td>${pill(MOVE_TONE[m.state] ?? 'muted', m.state)}</td><td class="small">${esc(m.note ?? '')}<div class="tiny muted">by ${esc(m.created_by_name ?? '')}</div></td>
            <td class="r">${m.can_cancel ? `<button class="btn sm danger" data-cancel="${m.id}">Cancel</button>` : ''}</td></tr>`).join('')}</tbody></table>`
          : empty('No moves right now.');
        body.querySelectorAll<HTMLButtonElement>('[data-cancel]').forEach((b) => b.addEventListener('click', async () => {
          if (!confirm('Cancel this move? Shifts from tomorrow go back to the home store.')) return;
          try { await rpc('cancel_move', { p_id: b.dataset.cancel }); toast('Move cancelled.'); load(); } catch (e) { toast((e as Error).message, 'bad'); }
        }));
      } catch (e) { fail(body, e); }
    }
    el.querySelector<HTMLInputElement>('[data-all]')!.addEventListener('change', (e) => { all = (e.target as HTMLInputElement).checked; load(); });
    el.querySelector('[data-xls]')!.addEventListener('click', () => exportExcel('manpower_moves', 'Moves', rows.map((m) => ({
      Name: m.full_name, Position: m.emp_position, Type: m.kind, From: m.from_store ?? '', To: m.to_store, Start: m.start_date,
      End: m.kind === 'temporary' ? m.end_date : '', State: m.state, Note: m.note ?? '', By: m.created_by_name ?? '',
    }))));
    el.querySelector('[data-new]')!.addEventListener('click', async () => {
      const scope = new Set(ctx.scopeStores.map((s) => s.id));
      const emps = (await q<Row[]>(sb.from('employees').select('id, full_name, position, home_store_id').eq('active', true).eq('kind', 'barista').eq('is_test', false).order('full_name')))
        .filter((e) => scope.has(e.home_store_id));
      const sname = (id: string) => ctx.stores.find((s) => s.id === id)?.name ?? '';
      const tomorrow = addDays(wibDate(), 1);
      const m = modal('Move a person', `<form class="form">
        <label>Person<select name="emp" required>${emps.map((e) => `<option value="${e.id}">${esc(e.full_name)} · ${esc(e.position)} · ${esc(sname(e.home_store_id))}</option>`).join('')}</select></label>
        <div class="seg" role="radiogroup"><label class="chk"><input type="radio" name="kind" value="temporary" checked> Temporary (lend)</label><label class="chk"><input type="radio" name="kind" value="permanent"> Permanent</label></div>
        <label>To store<select name="to" required>${ctx.scopeStores.filter((s) => !s.is_test).map((s) => `<option value="${s.id}">${esc(s.name)}</option>`).join('')}</select></label>
        <div class="row2"><label>From<input type="date" name="start" min="${wibDate()}" value="${tomorrow}" required></label><label data-endl>Until<input type="date" name="end" min="${wibDate()}" value="${addDays(tomorrow, 2)}"></label></div>
        <label>Note<input name="note" placeholder="e.g. Covering the bazaar weekend"></label>
        <div class="actions"><button type="button" class="btn" data-close>Cancel</button><button class="btn primary">Move</button></div></form>`);
      const f = m.el.querySelector('form')!;
      const sync = () => { (m.el.querySelector('[data-endl]') as HTMLElement).hidden = (f.elements.namedItem('kind') as RadioNodeList).value === 'permanent'; };
      f.addEventListener('change', sync);
      f.addEventListener('submit', async (e) => {
        e.preventDefault();
        const fd = new FormData(f);
        const b = f.querySelector<HTMLButtonElement>('.primary')!;
        busy(b, true);
        try {
          await rpc('move_person', { p_emp: fd.get('emp'), p_kind: fd.get('kind'), p_to: fd.get('to'), p_start: fd.get('start'),
            p_end: fd.get('kind') === 'temporary' ? fd.get('end') : null, p_note: fd.get('note') });
          toast('Moved.'); m.close(); load();
        } catch (err) { toast((err as Error).message, 'bad'); busy(b, false); }
      });
    });
    load();
  },
};

// ── Coverage ────────────────────────────────────────────────────────────
export const coveragePage: Page = {
  key: 'coverage', title: 'Coverage', icon: 'grid', section: 'Shift & Attendance',
  render(el, ctx, params) {
    let tab = params.get('tab') || 'store';
    let week = weekStart(params.get('week') || wibDate());
    let store = params.get('store') || '';
    el.innerHTML = `<div class="tabs" data-tabs></div><div class="toolbar" data-bar></div><div class="card flush"><div class="tbl-wrap" data-body></div></div><p class="muted small" data-note></p>`;
    const body = el.querySelector<HTMLElement>('[data-body]')!;
    const bar = el.querySelector<HTMLElement>('[data-bar]')!;
    let rows: Row[] = [];
    tabs(el.querySelector('[data-tabs]')!, [['store', 'Store coverage'], ['barista', 'Barista coverage']], tab, (k) => { tab = k; load(); });
    const days = () => [...Array(7)].map((_, i) => addDays(week, i));
    async function load() {
      setParams('coverage', { tab, week, store: tab === 'barista' ? store : '' });
      bar.innerHTML = `<div class="seg"><button class="icon-btn" data-wk="-7" aria-label="Previous week">${icon('left')}</button><button class="btn sm" data-wk="0">This week</button><button class="icon-btn" data-wk="7" aria-label="Next week">${icon('right')}</button></div>
        <b>${esc(dayLabel(week, { day: 'numeric', month: 'short' }))} – ${esc(dayLabel(addDays(week, 6), { day: 'numeric', month: 'short', year: 'numeric' }))}</b>
        ${tab === 'barista' ? storeSelect(ctx, store, { all: true }) : ''}<span class="grow"></span><button class="btn sm" data-xls>${icon('download')}Excel</button>`;
      bar.querySelectorAll<HTMLButtonElement>('[data-wk]').forEach((b) => b.addEventListener('click', () => { const d = Number(b.dataset.wk); week = d ? addDays(week, d) : weekStart(wibDate()); load(); }));
      bar.querySelector<HTMLSelectElement>('select[name=store]')?.addEventListener('change', (e) => { store = (e.target as HTMLSelectElement).value; load(); });
      body.innerHTML = empty('Loading…');
      const today = wibDate();
      try {
        if (tab === 'store') {
          rows = await rpc<Row[]>('store_coverage', { p_from: week, p_to: addDays(week, 6) });
          const stores = [...new Map(rows.map((r) => [r.store_id, r.store_name])).entries()];
          body.innerHTML = stores.length ? `<table class="tbl matrix cov"><thead><tr><th>Store</th>${days().map((d) => `<th class="${d === today ? 'today' : ''}">${esc(dayLabel(d))}</th>`).join('')}</tr></thead><tbody>
            ${stores.map(([id, name]) => `<tr><td><a class="link" href="#/schedule?store=${id}&week=${week}"><b>${esc(name)}</b></a></td>${days().map((d) => {
              const r = rows.find((x) => x.store_id === id && x.work_date === d);
              if (!r || r.closed) return '<td class="muted">Closed</td>';
              const bad = r.headcount === 0 || r.gap_hours > 0;
              return `<td><a class="cov-cell ${r.headcount === 0 ? 'bad' : bad ? 'warn' : 'ok'}" href="#/schedule?store=${id}&week=${week}" title="${esc(bad ? `Nobody on: ${r.gap_text ?? 'all day'}` : `Covered ${r.plan_from}–${r.plan_to}`)}">
                <b>${r.headcount} ${r.headcount === 1 ? 'person' : 'people'}</b><small>${hours(r.planned_minutes)}</small>
                ${bad ? `<small>${icon('info')} ${r.gap_hours}h uncovered</small>` : `<small>${icon('check')} covered</small>`}${r.on_leave ? `<small>${r.on_leave} on leave</small>` : ''}</a></td>`;
            }).join('')}</tr>`).join('')}</tbody></table>` : empty('No stores.');
          el.querySelector('[data-note]')!.textContent = 'Each day is checked hour by hour across the planned window (1 hour before opening to 1 hour after closing). People on leave are not counted. Click a store or day to fix it on the Work Schedule; lend someone with Manpower Movement.';
        } else {
          rows = await rpc<Row[]>('barista_coverage', { p_from: week, p_to: addDays(week, 6), p_store: store || null });
          body.innerHTML = rows.length ? `<table class="tbl matrix cov"><thead><tr><th>Barista</th>${days().map((d) => `<th class="${d === today ? 'today' : ''}">${esc(dayLabel(d))}</th>`).join('')}<th>Shifts</th><th>Paid hrs</th><th>Check</th></tr></thead><tbody>
            ${rows.map((r) => {
              const flags = [r.days_off === 0 && r.leave_days === 0 ? 'No day off' : '', r.planned_minutes > 48 * 60 ? 'Over 48 h' : '', r.shifts === 0 && r.leave_days < 7 ? 'No shifts' : ''].filter(Boolean);
              return `<tr><td><b>${esc(r.full_name)}</b><div class="tiny muted">${esc(r.emp_position)} · ${esc(r.home_store ?? '')}</div></td>
                ${(r.days as Row[]).map((d) => `<td class="small ${d.l === 'Off' ? 'muted' : ''}">${d.l ? esc(d.l) : '<span class="muted">—</span>'}${d.away ? `<div class="tiny muted">at ${esc(d.away)}</div>` : ''}</td>`).join('')}
                <td>${r.shifts}</td><td>${hours(r.planned_minutes)}</td><td>${flags.length ? flags.map((f) => pill('pending', f)).join(' ') : pill('approved', 'OK')}</td></tr>`;
            }).join('')}</tbody></table>` : empty('No baristas.');
          el.querySelector('[data-note]')!.textContent = 'A sensible week has at least one day off and no more than 48 paid hours. Fix it on the Work Schedule.';
        }
      } catch (e) { fail(body, e); }
      bar.querySelector('[data-xls]')!.addEventListener('click', () => exportExcel(`coverage_${tab}_${week}`, 'Coverage', tab === 'store'
        ? rows.map((r) => ({ Store: r.store_name, Date: r.work_date, Closed: r.closed ? 'Yes' : '', People: r.headcount, 'Paid hours': +(r.planned_minutes / 60).toFixed(2), 'Uncovered hours': r.gap_hours, Uncovered: r.gap_text ?? '', 'On leave': r.on_leave }))
        : rows.map((r) => ({ Name: r.full_name, Position: r.emp_position, Store: r.home_store ?? '', ...Object.fromEntries((r.days as Row[]).map((d) => [d.d, d.l ?? ''])), Shifts: r.shifts, 'Paid hours': +(r.planned_minutes / 60).toFixed(2) }))));
    }
    load();
  },
};

// ── Store Captains ──────────────────────────────────────────────────────
export const captainsPage: Page = {
  key: 'captains', title: 'Store Captains', icon: 'star', section: 'Setup',
  render(el) {
    el.innerHTML = `<div class="card flush"><div class="tbl-wrap" data-body></div></div>
      <p class="muted small">Someone with the Captain position is their store’s captain automatically. Where there isn’t one, or to override, pick someone who works there. Picking a captain does not change anyone’s position; only promotions do.</p>`;
    const body = el.querySelector<HTMLElement>('[data-body]')!;
    async function load() {
      body.innerHTML = empty('Loading…');
      try {
        const [rows, emps] = await Promise.all([
          rpc<Row[]>('store_captains'),
          q<Row[]>(sb.from('employees').select('id, full_name, position, home_store_id').eq('active', true).eq('kind', 'barista').order('full_name')),
        ]);
        const SRC: Record<string, string> = { picked: 'Picked', position: 'By position', none: 'None' };
        body.innerHTML = `<table class="tbl edit"><thead><tr><th>Store</th><th>Captain now</th><th>How</th><th>Pick a captain</th><th></th></tr></thead><tbody>
          ${rows.map((r) => `<tr data-store="${r.store_id}"><td><b>${esc(r.store_name)}</b>${r.is_test ? ' <span class="pill warn">Practice</span>' : ''}</td>
            <td>${r.captain_name ? esc(r.captain_name) : '<span class="bad-t">No captain</span>'}</td>
            <td>${pill(r.source === 'none' ? 'rejected' : r.source === 'picked' ? 'pending' : 'approved', SRC[r.source])}${r.source === 'picked' && r.auto_names ? `<div class="tiny muted">Captain by position: ${esc(r.auto_names)}</div>` : ''}</td>
            <td><select class="sel" name="emp"><option value="">— By position —</option>${emps.filter((e) => e.home_store_id === r.store_id).map((e) => `<option value="${e.id}" ${e.id === r.override_id ? 'selected' : ''}>${esc(e.full_name)} · ${esc(e.position)}</option>`).join('')}</select></td>
            <td class="r"><button class="btn sm" data-save>Save</button></td></tr>`).join('')}</tbody></table>`;
        body.querySelectorAll<HTMLButtonElement>('[data-save]').forEach((b) => b.addEventListener('click', async () => {
          const tr = b.closest('tr')!;
          try {
            await rpc('set_store_captain', { p_store: tr.dataset.store, p_emp: tr.querySelector<HTMLSelectElement>('select')!.value || null });
            toast('Captain saved.'); load();
          } catch (e) { toast((e as Error).message, 'bad'); }
        }));
      } catch (e) { fail(body, e); }
    }
    load();
  },
};

// ── Meeting QR ──────────────────────────────────────────────────────────
export const meetingPage: Page = {
  key: 'meeting', title: 'Meeting QR', icon: 'qr', section: 'Shift & Attendance',
  async render(el, ctx) {
    let timer = 0;
    let lastCode = '';
    const stop = () => clearInterval(timer);
    async function load() {
      stop();
      el.innerHTML = empty('Loading…');
      try {
        const [open] = await q<Row[]>(sb.from('meetings').select('*').eq('started_by', ctx.me.user_id).is('ended_at', null).order('started_at', { ascending: false }).limit(1));
        if (!open) return startView();
        runView(open);
      } catch (e) { fail(el, e); }
    }
    function startView() {
      el.innerHTML = `<div class="card meet-start"><h2>Clock baristas into a meeting</h2>
        <p class="muted">Open this page on your phone where the meeting happens and tap Start. Baristas from your stores scan the code with their phone camera, take the usual selfie, and must be within 200 m of you. No shift is needed.</p>
        <form class="form" data-f><label>Meeting name<input name="title" placeholder="e.g. Monthly area briefing" maxlength="60"></label>
        <button class="btn primary big">${icon('pin')}Start meeting here</button></form>
        <p class="muted small">Keep this page open until everyone has clocked out: clocking out needs the code too.</p></div>`;
      el.querySelector('form')!.addEventListener('submit', async (e) => {
        e.preventDefault();
        const b = el.querySelector<HTMLButtonElement>('.primary')!;
        busy(b, true, 'Getting your location…');
        const fix = await locate();
        if (fix.lat == null) { busy(b, false); return toast(fix.error ?? 'Location is needed to start a meeting.', 'bad'); }
        try {
          await rpc('start_meeting', { p_lat: fix.lat, p_lng: fix.lng, p_title: new FormData(e.target as HTMLFormElement).get('title') });
          load();
        } catch (err) { toast((err as Error).message, 'bad'); busy(b, false); }
      });
    }
    function runView(m: Row) {
      el.innerHTML = `<div class="grid2"><div class="card code-box"><h2>${esc(m.title || 'Meeting')}</h2><p class="muted small">Started ${wibTime(m.started_at)} · scan with your phone camera</p>
          <div class="qr" data-qr></div><div class="code" data-code>······</div><p class="countdown" data-cd></p>
          <button class="btn danger" data-end>End meeting</button></div>
        <div class="card"><h2>Attendance <span class="muted" data-count></span></h2><div data-people>${empty('Nobody yet.')}</div></div></div>`;
      el.querySelector('[data-end]')!.addEventListener('click', async () => {
        if (!confirm('End the meeting? The code stops working, so make sure everyone has clocked out.')) return;
        try { await rpc('end_meeting', { p_id: m.id }); toast('Meeting ended.'); load(); } catch (e) { toast((e as Error).message, 'bad'); }
      });
      let expires = 0;
      const tick = async () => {
        if (!document.body.contains(el)) return stop();
        const left = Math.max(0, Math.round((expires - Date.now()) / 1000));
        const cd = el.querySelector('[data-cd]');
        if (cd) cd.textContent = `New code in ${left}s`;
        if (left > 2 && lastCode) return;
        try {
          const [c] = await rpc<Row[]>('meeting_code', { p_id: m.id });
          expires = Date.parse(c.expires_at);
          if (c.code !== lastCode) {
            lastCode = c.code;
            const url = `${location.origin}${location.pathname}#/m/clock?m=${c.code}`;
            el.querySelector('[data-qr]')!.innerHTML = await QRCode.toString(url, { type: 'svg', margin: 1, width: 260, errorCorrectionLevel: 'M' });
            el.querySelector('[data-code]')!.textContent = c.code;
            const ppl = await rpc<Row[]>('meeting_people', { p_id: m.id });
            el.querySelector('[data-count]')!.textContent = `${c.ins} in · ${c.outs} out`;
            el.querySelector('[data-people]')!.innerHTML = ppl.length ? `<div class="plist flat">${ppl.map((p) => `<div class="prow"><div><b>${esc(p.full_name)}</b><small>${esc(p.emp_position)} · ${esc(p.store_name ?? '')}</small></div>
              <div class="r"><b>${p.in_at ? wibTime(p.in_at) : '—'} → ${p.out_at ? wibTime(p.out_at) : '…'}</b><small>${p.out_at ? 'Clocked out' : 'In the meeting'}</small></div></div>`).join('')}</div>` : empty('Nobody yet.');
          }
        } catch (e) { stop(); toast((e as Error).message, 'bad'); }
      };
      tick();
      timer = window.setInterval(tick, 1000);
    }
    await load();
    return stop;
  },
};
