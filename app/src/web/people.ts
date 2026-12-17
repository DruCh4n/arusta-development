// Phase 4a web pages: Promotions, Contracts & Probation, Disciplinary, Assets, Offboarding,
// Data Updates, Profile Photo Requests and HO Roles.
import { sb, q, rpc, wibDate, wibDateTime, addDays, signedUrls, type Row } from '../supa';
import { esc, icon, pill, toast, fail, empty, modal, ask, busy, exportExcel, ymd } from '../ui';
import { historyHtml } from '../requests';
import { setParams, badgesChanged, type Page, type Ctx } from './pages';
import { tabs } from './scheduling';

const HR = ['admin', 'pt', 'ops_head'];
export const isHr = (ctx: Ctx) => HR.includes(ctx.me.people_role);
const LADDER = ['Intern', 'PT', 'JB', 'FT', 'Captain'];

/** Active people this login may see (privacy rules decide the list). */
export async function loadPeople(): Promise<Row[]> {
  return q<Row[]>(sb.from('employees').select('id, full_name, kind, position, ho_role, home_store_id, email').eq('active', true).eq('is_test', false).order('full_name'));
}
export const personOptions = (people: Row[], value = '') =>
  `<option value="">Choose a person…</option>${people.map((p) => `<option value="${p.id}" ${p.id === value ? 'selected' : ''}>${esc(p.full_name)} · ${esc(p.position)}${p.ho_role ? ' ' + esc(p.ho_role) : ''}</option>`).join('')}`;

const fd = (form: HTMLFormElement) => {
  const f = new FormData(form);
  return (k: string) => (String(f.get(k) ?? '').trim() || null);
};
async function run(btn: HTMLButtonElement | null, fn: () => Promise<unknown>, ok: string, after: () => void) {
  busy(btn, true);
  try { await fn(); toast(ok); after(); }
  catch (e) { toast((e as Error).message, 'bad'); }
  finally { busy(btn, false); }
}

// ═════════════════════════════════════════════════════════════════════════
// Promotions
// ═════════════════════════════════════════════════════════════════════════
const PROMO_LABEL: Record<string, string> = { pending: 'Waiting for People team', approved: 'Approved', rejected: 'Rejected', cancelled: 'Cancelled' };
const promoTo = (r: Row) => `${esc(r.to_position)}${r.to_ho_role ? ' · ' + esc(r.to_ho_role) : ''}`;
const promoFrom = (r: Row) => `${esc(r.from_position)}${r.from_ho_role ? ' · ' + esc(r.from_ho_role) : ''}`;

export const promotionsPage: Page = {
  key: 'promotions', title: 'Promotions', icon: 'up', section: 'Employees',
  render(el, _ctx, params) {
    let tab = params.get('tab') || 'waiting';
    el.innerHTML = `<div class="tabs" data-tabs></div>
      <div class="toolbar"><span class="grow"></span><button class="btn sm" data-xls>${icon('download')}Excel</button><button class="btn sm primary" data-new>${icon('plus')}Propose a promotion</button></div>
      <div class="card flush"><div class="tbl-wrap" data-body></div></div>
      <p class="muted small">Baristas move up the ladder Intern → PT → JB → FT → Captain (skipping rungs is fine) or into a head-office role. The People team approves. The new position counts from its start date and the old one stays in the position history.</p>`;
    const body = el.querySelector<HTMLElement>('[data-body]')!;
    let rows: Row[] = [];
    tabs(el.querySelector('[data-tabs]')!, [['waiting', 'Waiting'], ['all', 'All promotions']], tab, (k) => { tab = k; load(); });
    async function load() {
      setParams('promotions', { tab });
      body.innerHTML = empty('Loading…');
      try {
        rows = (await rpc<Row[]>('promotions_list', { p_all: tab === 'all' })).filter((r) => tab === 'all' || r.status === 'pending');
        body.innerHTML = rows.length ? `<table class="tbl"><thead><tr><th>Person</th><th>From → To</th><th>Starts</th><th>Reason</th><th>Proposed by</th><th>Status</th><th></th></tr></thead><tbody>
          ${rows.map((r, i) => `<tr><td><b>${esc(r.full_name)}</b><div class="tiny muted">${esc(r.store_name ?? 'Head office')}</div></td>
            <td>${promoFrom(r)} → <b>${promoTo(r)}</b></td><td class="nowrap">${ymd(r.effective_date)}</td><td class="small">${esc(r.reason ?? '')}</td>
            <td class="small">${esc(r.requested_by_name ?? '')}<div class="tiny muted">${wibDateTime(r.requested_at)}</div></td>
            <td>${pill(r.status, PROMO_LABEL[r.status] ?? r.status)}${r.status === 'approved' && !r.applied ? `<div class="tiny muted">Applies on ${ymd(r.effective_date)}</div>` : ''}</td>
            <td class="r"><button class="btn sm ${r.can_decide ? 'primary' : ''}" data-i="${i}">${r.can_decide ? 'Decide' : 'Open'}</button></td></tr>`).join('')}</tbody></table>`
          : empty(tab === 'waiting' ? 'No promotions waiting.' : 'No promotions yet.');
        body.querySelectorAll<HTMLElement>('[data-i]').forEach((b) => b.addEventListener('click', () => open(rows[Number(b.dataset.i)])));
      } catch (e) { fail(body, e); }
    }
    async function open(r: Row) {
      const hist = await historyHtml('promotion', r.id);
      const m = modal(`Promotion · ${r.full_name}`, `<div class="detail">
        <div class="kv"><span>Change</span><b>${promoFrom(r)} → ${promoTo(r)}</b></div>
        <div class="kv"><span>Starts</span><b>${ymd(r.effective_date)}</b></div>
        <div class="kv"><span>Status</span><b>${pill(r.status, PROMO_LABEL[r.status] ?? r.status)}</b></div>
        ${r.reason ? `<div class="kv"><span>Reason</span><b>${esc(r.reason)}</b></div>` : ''}
        ${r.decision_note ? `<div class="kv"><span>Note</span><b>${esc(r.decision_note)}</b></div>` : ''}
        ${hist}
        <div class="actions">${r.can_cancel ? '<button class="btn danger" data-cancel>Cancel request</button>' : ''}
          ${r.can_decide ? '<button class="btn" data-no>Reject</button><button class="btn primary" data-ok>Approve</button>' : ''}</div></div>`, { wide: true });
      const done = () => { m.close(); badgesChanged(); load(); };
      m.el.querySelector<HTMLButtonElement>('[data-ok]')?.addEventListener('click', (e) =>
        run(e.currentTarget as HTMLButtonElement, () => rpc('decide_promotion', { p_id: r.id, p_approve: true, p_note: null }),
          r.effective_date <= wibDate() ? 'Approved. The position has changed.' : `Approved. It applies on ${ymd(r.effective_date)}.`, done));
      m.el.querySelector('[data-no]')?.addEventListener('click', async () => {
        const note = await ask('Reject promotion', 'Reason (required)', { required: true, ok: 'Reject' });
        if (note !== null) run(null, () => rpc('decide_promotion', { p_id: r.id, p_approve: false, p_note: note }), 'Rejected.', done);
      });
      m.el.querySelector<HTMLButtonElement>('[data-cancel]')?.addEventListener('click', (e) =>
        run(e.currentTarget as HTMLButtonElement, () => rpc('cancel_promotion', { p_id: r.id }), 'Cancelled.', done));
    }
    el.querySelector('[data-new]')!.addEventListener('click', async () => {
      const [people, roles] = await Promise.all([loadPeople(), q<Row[]>(sb.from('ho_roles').select('name').eq('active', true).order('name'))]);
      const m = modal('Propose a promotion', `<form class="form">
        <label>Person<select name="emp" required>${personOptions(people, params.get('emp') ?? '')}</select></label>
        <div class="row2"><label>New position<select name="to" required></select></label><label data-role-wrap hidden>HO role<select name="role"><option value="">Choose…</option>${roles.map((x) => `<option>${esc(x.name)}</option>`).join('')}</select></label></div>
        <label>Starts on<input type="date" name="date" value="${wibDate()}" required></label>
        <label>Reason<textarea name="reason" rows="2" placeholder="Why this person is ready"></textarea></label>
        <p class="muted small" data-hint></p>
        <div class="actions"><button type="button" class="btn" data-close>Cancel</button><button class="btn primary">Send to People team</button></div></form>`);
      const form = m.el.querySelector('form')!;
      const empSel = form.elements.namedItem('emp') as HTMLSelectElement, toSel = form.elements.namedItem('to') as HTMLSelectElement;
      const roleWrap = form.querySelector<HTMLElement>('[data-role-wrap]')!;
      const fill = () => {
        const p = people.find((x) => x.id === empSel.value);
        const opts = !p ? [] : p.position === 'HO' ? ['HO'] : [...LADDER.slice(LADDER.indexOf(p.position) + 1), 'HO'];
        toSel.innerHTML = opts.map((o) => `<option value="${o}">${o === 'HO' ? 'Head office role' : o}</option>`).join('');
        roleWrap.hidden = toSel.value !== 'HO';
        form.querySelector('[data-hint]')!.textContent = p ? `Now: ${p.position}${p.ho_role ? ' · ' + p.ho_role : ''}.` : '';
      };
      empSel.addEventListener('change', fill);
      toSel.addEventListener('change', () => { roleWrap.hidden = toSel.value !== 'HO'; });
      fill();
      form.addEventListener('submit', (e) => {
        e.preventDefault();
        const v = fd(form);
        run(form.querySelector<HTMLButtonElement>('.primary'), () => rpc('request_promotion', { p_emp: v('emp'), p_to: v('to'), p_ho_role: v('role'), p_date: v('date'), p_reason: v('reason') }),
          'Sent to the People team.', () => { m.close(); badgesChanged(); load(); });
      });
    });
    el.querySelector('[data-xls]')!.addEventListener('click', () => exportExcel('promotions', 'Promotions', rows.map((r) => ({
      Name: r.full_name, Store: r.store_name ?? '', From: r.from_position + (r.from_ho_role ? ' ' + r.from_ho_role : ''), To: r.to_position + (r.to_ho_role ? ' ' + r.to_ho_role : ''),
      Starts: r.effective_date, Reason: r.reason ?? '', 'Proposed by': r.requested_by_name ?? '', Status: PROMO_LABEL[r.status] ?? r.status, Note: r.decision_note ?? '',
    }))));
    load();
  },
};

// ═════════════════════════════════════════════════════════════════════════
// Contracts & probation
// ═════════════════════════════════════════════════════════════════════════
const contractText = (r: Row) => !r.contract_id ? '<span class="muted">No contract</span>'
  : r.contract_type === 'permanent' ? `Permanent · from ${ymd(r.start_date)}` : `Fixed term · ${ymd(r.start_date)} – ${ymd(r.end_date)}`;
const probationText = (r: Row) => !r.probation_end ? '<span class="muted">—</span>'
  : r.probation_result === 'passed' ? `${pill('approved', 'Passed')}` : r.probation_result === 'ended' ? pill('rejected', 'Ended') : `Until ${ymd(r.probation_end)}`;

export const contractsPage: Page = {
  key: 'contracts', title: 'Contracts & Probation', icon: 'file', section: 'Employees',
  render(el, ctx, params) {
    let tab = params.get('tab') || (params.get('emp') ? 'all' : 'due');
    const focus = params.get('emp');
    el.innerHTML = `<div class="tabs" data-tabs></div>
      <div class="toolbar"><input type="search" class="sel" placeholder="Search name" data-q><span class="grow"></span><button class="btn sm" data-xls>${icon('download')}Excel</button></div>
      <div class="card flush"><div class="tbl-wrap" data-body></div></div>
      <p class="muted small">Due: contracts and probations ending in the next 30 days, or already past with no decision. Extending or making permanent keeps the old contract as “Superseded”. Ending sets the last working day, which starts offboarding.</p>`;
    const body = el.querySelector<HTMLElement>('[data-body]')!;
    const search = el.querySelector<HTMLInputElement>('[data-q]')!;
    let rows: Row[] = [];
    const hr = isHr(ctx);
    const shown = () => rows.filter((r) => (tab === 'due' ? r.contract_due || r.probation_due : tab === 'none' ? !r.contract_id : true)
      && (!search.value || r.full_name.toLowerCase().includes(search.value.toLowerCase())));
    tabs(el.querySelector('[data-tabs]')!, [['due', 'Due'], ['all', 'Everyone'], ['none', 'No contract']], tab, (k) => { tab = k; setParams('contracts', { tab }); draw(); });
    async function load() {
      body.innerHTML = empty('Loading…');
      try { rows = await rpc<Row[]>('contracts_overview'); draw(); if (focus) { const r = rows.find((x) => x.employee_id === focus); if (r) open(r); } }
      catch (e) { fail(body, e); }
    }
    function draw() {
      const list = shown();
      body.innerHTML = list.length ? `<table class="tbl"><thead><tr><th>Person</th><th>Contract</th><th>Probation</th><th>Due</th><th></th></tr></thead><tbody>
        ${list.map((r) => `<tr><td><b>${esc(r.full_name)}</b><div class="tiny muted">${esc(r.emp_position)} · ${esc(r.store_name ?? 'Head office')}</div></td>
          <td>${contractText(r)}${r.history_count > 1 ? `<div class="tiny muted">${r.history_count - 1} earlier</div>` : ''}</td><td>${probationText(r)}</td>
          <td>${r.past_due ? pill('Overdue', 'Past, no decision') : ''}${r.contract_due && !r.past_due ? pill('Due', 'Contract ends soon') : ''}${r.probation_due && !r.past_due ? ' ' + pill('Due', 'Probation ends soon') : ''}${r.last_work_day ? ` <span class="pill muted">Leaving ${ymd(r.last_work_day)}</span>` : ''}</td>
          <td class="r"><button class="btn sm ${hr && (r.contract_due || r.probation_due || !r.contract_id) ? 'primary' : ''}" data-id="${r.employee_id}">${hr ? 'Manage' : 'Open'}</button></td></tr>`).join('')}</tbody></table>`
        : empty(tab === 'due' ? 'Nothing due in the next 30 days.' : 'Nobody here.');
      body.querySelectorAll<HTMLElement>('[data-id]').forEach((b) => b.addEventListener('click', () => open(rows.find((r) => r.employee_id === b.dataset.id)!)));
    }
    async function open(r: Row) {
      const all = await q<Row[]>(sb.from('contracts').select('*').eq('employee_id', r.employee_id).order('created_at', { ascending: false }));
      const cur = all.find((c) => c.status === 'active');
      const hist = cur ? await historyHtml('contract', cur.id) : '';
      const openProb = cur?.probation_end && !cur.probation_result;
      const m = modal(`${r.full_name} · contract`, `<div class="detail">
        <div class="kv"><span>Current</span><b>${contractText(r)}</b></div>
        <div class="kv"><span>Probation</span><b>${probationText(r)}</b></div>
        ${hr && cur ? `<h4>Contract</h4><div class="actions left">
            ${cur.contract_type === 'fixed' ? '<button class="btn" data-act="extend">Extend</button>' : ''}
            ${cur.contract_type === 'fixed' ? '<button class="btn" data-act="permanent">Make permanent</button>' : ''}
            <button class="btn danger" data-act="end">End</button></div>` : ''}
        ${hr && openProb ? `<h4>Probation (ends ${ymd(cur.probation_end)})</h4><div class="actions left">
            <button class="btn primary" data-act="probation_pass">Passed</button><button class="btn" data-act="probation_extend">Extend</button><button class="btn danger" data-act="probation_end">End</button></div>` : ''}
        ${hr ? `<details ${cur ? '' : 'open'}><summary>${cur ? 'Start a new contract instead' : 'Add the first contract'}</summary>
          <form class="form" data-new>
            <div class="row3"><label>Type<select name="type"><option value="fixed">Fixed term</option><option value="permanent">Permanent</option></select></label>
              <label>Start<input type="date" name="start" value="${r.hire_date ?? wibDate()}" required></label>
              <label data-endw>End<input type="date" name="end" value="${addDays(r.hire_date ?? wibDate(), 182)}"></label></div>
            <div class="row2"><label>Probation ends (optional)<input type="date" name="prob" value="${cur ? '' : addDays(r.hire_date ?? wibDate(), 90)}"></label><label>Note<input name="note"></label></div>
            <div class="actions"><button class="btn primary">Save contract</button></div></form></details>` : ''}
        ${all.length ? `<h4>All contracts</h4><table class="tbl compact"><tbody>${all.map((c) => `<tr><td>${c.contract_type === 'permanent' ? 'Permanent' : 'Fixed term'}</td>
          <td class="nowrap">${ymd(c.start_date)} – ${c.end_date ? ymd(c.end_date) : 'open'}</td><td>${pill(c.status === 'active' ? 'Active' : c.status === 'superseded' ? 'withdrawn' : 'rejected', c.status === 'active' ? 'Active' : c.status === 'superseded' ? 'Superseded' : 'Ended')}</td>
          <td class="small muted">${esc(c.note ?? '')}</td></tr>`).join('')}</tbody></table>` : ''}
        ${hist}</div>`, { wide: true });
      const done = () => { m.close(); load(); };
      const newForm = m.el.querySelector<HTMLFormElement>('[data-new]');
      if (newForm) {
        const typeSel = newForm.elements.namedItem('type') as HTMLSelectElement;
        typeSel.addEventListener('change', () => { newForm.querySelector<HTMLElement>('[data-endw]')!.hidden = typeSel.value === 'permanent'; });
        newForm.addEventListener('submit', (e) => {
          e.preventDefault();
          const v = fd(newForm);
          run(newForm.querySelector('button'), () => rpc('add_contract', { p_emp: r.employee_id, p_type: v('type'), p_start: v('start'), p_end: v('type') === 'fixed' ? v('end') : null, p_probation_end: v('prob'), p_note: v('note') }),
            'Contract saved.', done);
        });
      }
      m.el.querySelectorAll<HTMLButtonElement>('[data-act]').forEach((b) => b.addEventListener('click', () => action(b.dataset.act!, cur!, r, done)));
    }
    function action(act: string, c: Row, r: Row, done: () => void) {
      const cfg: Record<string, { title: string; label?: string; def?: string; ok: string; warn?: string }> = {
        extend: { title: 'Extend contract', label: 'New end date', def: addDays(c.end_date ?? wibDate(), 182), ok: 'Extend' },
        permanent: { title: 'Make permanent', label: 'Permanent from', def: c.end_date && c.end_date >= wibDate() ? addDays(c.end_date, 1) : wibDate(), ok: 'Make permanent' },
        end: { title: 'End contract', label: 'Last working day', def: c.end_date ?? wibDate(), ok: 'End contract', warn: 'This sets the last working day and starts offboarding. The login switches off the day after.' },
        probation_pass: { title: 'Probation passed', ok: 'Confirm passed' },
        probation_extend: { title: 'Extend probation', label: 'New probation end', def: c.probation_end ? addDays(c.probation_end, 30) : wibDate(), ok: 'Extend' },
        probation_end: { title: 'End at probation', label: 'Last working day', def: c.probation_end ?? wibDate(), ok: 'End employment', warn: 'This ends the contract and starts offboarding.' },
      };
      const k = cfg[act];
      const m = modal(`${k.title} · ${r.full_name}`, `<form class="form">${k.label ? `<label>${esc(k.label)}<input type="date" name="d" value="${k.def}" required></label>` : ''}
        <label>Note<input name="note"></label>${k.warn ? `<p class="note warn">${esc(k.warn)}</p>` : ''}
        <div class="actions"><button type="button" class="btn" data-close>Cancel</button><button class="btn ${act.endsWith('end') ? 'danger' : 'primary'}">${esc(k.ok)}</button></div></form>`);
      const form = m.el.querySelector('form')!;
      form.addEventListener('submit', (e) => {
        e.preventDefault();
        const v = fd(form);
        run(form.querySelector<HTMLButtonElement>('.actions button:last-child'), () => rpc('contract_action', { p_id: c.id, p_action: act, p_date: v('d'), p_note: v('note') }),
          'Saved.', () => { m.close(); done(); });
      });
    }
    search.addEventListener('input', draw);
    el.querySelector('[data-xls]')!.addEventListener('click', () => exportExcel('contracts', 'Contracts', shown().map((r) => ({
      Name: r.full_name, Position: r.emp_position, Store: r.store_name ?? 'Head office', 'Contract type': r.contract_type ?? 'none', Start: r.start_date ?? '', End: r.end_date ?? '',
      'Probation end': r.probation_end ?? '', 'Probation result': r.probation_result ?? '', 'Contract due': r.contract_due ? 'Yes' : '', 'Probation due': r.probation_due ? 'Yes' : '', 'Past, no decision': r.past_due ? 'Yes' : '',
    }))));
    load();
  },
};

// ═════════════════════════════════════════════════════════════════════════
// Disciplinary
// ═════════════════════════════════════════════════════════════════════════
const LEVEL: Record<string, string> = { VERBAL: 'Verbal warning', SP1: 'SP1', SP2: 'SP2', SP3: 'SP3' };
export const disciplinaryPage: Page = {
  key: 'disciplinary', title: 'Disciplinary', icon: 'alert', section: 'Employees',
  render(el, ctx) {
    let tab = 'active';
    el.innerHTML = `<div class="tabs" data-tabs></div>
      <div class="toolbar"><input type="search" class="sel" placeholder="Search name" data-q><span class="grow"></span><button class="btn sm" data-xls>${icon('download')}Excel</button><button class="btn sm primary" data-new>${icon('plus')}Give a warning</button></div>
      <div class="card flush"><div class="tbl-wrap" data-body></div></div>
      <p class="muted small">Each letter counts for 6 months from its issue date. The SP number is automatic: none in force → SP1, SP1 → SP2, SP2 → SP3. A new letter replaces the one in force. After a letter expires the count restarts at SP1.</p>`;
    const body = el.querySelector<HTMLElement>('[data-body]')!;
    const search = el.querySelector<HTMLInputElement>('[data-q]')!;
    let rows: Row[] = [];
    const shown = () => rows.filter((r) => (tab === 'all' || r.state === 'Active') && (!search.value || r.full_name.toLowerCase().includes(search.value.toLowerCase())));
    tabs(el.querySelector('[data-tabs]')!, [['active', 'In force'], ['all', 'All letters']], tab, (k) => { tab = k; draw(); });
    async function load() {
      body.innerHTML = empty('Loading…');
      try { rows = await rpc<Row[]>('warnings_list'); draw(); } catch (e) { fail(body, e); }
    }
    function draw() {
      const list = shown();
      body.innerHTML = list.length ? `<table class="tbl"><thead><tr><th>Person</th><th>Letter</th><th>Issued</th><th>Counts until</th><th>Reason</th><th>State</th><th></th></tr></thead><tbody>
        ${list.map((r) => `<tr><td><b>${esc(r.full_name)}</b><div class="tiny muted">${esc(r.store_name ?? 'Head office')}</div></td><td><b>${esc(LEVEL[r.level])}</b></td>
          <td class="nowrap">${ymd(r.issue_date)}<div class="tiny muted">by ${esc(r.issued_by ?? '')}</div></td><td class="nowrap">${ymd(r.valid_until)}</td>
          <td class="small">${esc(r.reason)}</td><td>${pill(r.state)}${r.revoked_reason ? `<div class="tiny muted">${esc(r.revoked_reason)}</div>` : ''}</td>
          <td class="r">${isHr(ctx) && r.state === 'Active' ? `<button class="btn sm" data-rev="${r.id}">Revoke</button>` : ''}</td></tr>`).join('')}</tbody></table>`
        : empty(tab === 'active' ? 'No letters in force.' : 'No letters yet.');
      body.querySelectorAll<HTMLButtonElement>('[data-rev]').forEach((b) => b.addEventListener('click', async () => {
        const why = await ask('Revoke letter', 'Only when it was given in error. Why? (required)', { required: true, ok: 'Revoke' });
        if (why !== null) run(b, () => rpc('revoke_warning', { p_id: b.dataset.rev, p_reason: why }), 'Revoked.', load);
      }));
    }
    el.querySelector('[data-new]')!.addEventListener('click', async () => {
      const people = await loadPeople();
      const m = modal('Give a warning', `<form class="form">
        <label>Person<select name="emp" required>${personOptions(people)}</select></label>
        <div class="seg-row"><label class="chk"><input type="radio" name="kind" value="sp" checked> Warning letter (SP)</label><label class="chk"><input type="radio" name="kind" value="verbal"> Verbal warning</label></div>
        <div class="note" data-next>Pick a person to see which letter it will be.</div>
        <label>Issue date<input type="date" name="date" value="${wibDate()}" max="${wibDate()}" min="${addDays(wibDate(), -30)}" required></label>
        <label>Reason<textarea name="reason" rows="3" required></textarea></label>
        <div class="actions"><button type="button" class="btn" data-close>Cancel</button><button class="btn primary">Save</button></div></form>`);
      const form = m.el.querySelector('form')!;
      const nextEl = form.querySelector<HTMLElement>('[data-next]')!;
      const btn = form.querySelector<HTMLButtonElement>('.primary')!;
      async function preview() {
        const v = fd(form);
        if (!v('emp')) return;
        if (v('kind') === 'verbal') { nextEl.className = 'note'; nextEl.textContent = 'A verbal warning counts for 6 months and does not change the SP count.'; btn.disabled = false; return; }
        const [n] = await rpc<Row[]>('next_sp', { p_emp: v('emp') });
        btn.disabled = !n.next_level;
        nextEl.className = `note ${n.next_level ? '' : 'bad'}`;
        nextEl.innerHTML = n.next_level
          ? `This will be <b>${n.next_level}</b>.${n.in_force ? ` ${esc(n.in_force)} is in force until ${ymd(n.in_force_until)}; it becomes “Revoked – replaced by ${n.next_level}”.` : ' No letter is in force.'}`
          : `SP3 is in force until ${ymd(n.in_force_until)}. The next step is ending the contract (Contracts & Probation).`;
      }
      form.addEventListener('change', preview);
      form.addEventListener('submit', (e) => {
        e.preventDefault();
        const v = fd(form);
        run(btn, () => rpc('issue_warning', { p_emp: v('emp'), p_verbal: v('kind') === 'verbal', p_date: v('date'), p_reason: v('reason') }), 'Saved.', () => { m.close(); load(); });
      });
    });
    search.addEventListener('input', draw);
    el.querySelector('[data-xls]')!.addEventListener('click', () => exportExcel('disciplinary', 'Letters', shown().map((r) => ({
      Name: r.full_name, Store: r.store_name ?? '', Letter: LEVEL[r.level], Issued: r.issue_date, 'Counts until': r.valid_until, Reason: r.reason, State: r.state, Note: r.revoked_reason ?? '', By: r.issued_by ?? '',
    }))));
    load();
  },
};

// ═════════════════════════════════════════════════════════════════════════
// Assets
// ═════════════════════════════════════════════════════════════════════════
const A_LABEL: Record<string, string> = { available: 'Available', assigned: 'Assigned', in_repair: 'In repair', lost: 'Lost', retired: 'Retired' };
export const assetPill = (s: string) => pill(s, A_LABEL[s] ?? s);

export const assetsPage: Page = {
  key: 'assets', title: 'Assets', icon: 'box', section: 'Employees',
  render(el, ctx, params) {
    let tab = params.get('tab') || 'assets';
    const hr = isHr(ctx);
    el.innerHTML = `<div class="tabs" data-tabs></div><div class="toolbar" data-tools></div><div class="card flush"><div class="tbl-wrap" data-body></div></div>
      <p class="muted small">Company equipment and who holds it. Staff ask to take or return an item on their phone (Assets). Approving moves the item. Anything a leaver still holds keeps their clearance open.</p>`;
    const body = el.querySelector<HTMLElement>('[data-body]')!;
    const tools = el.querySelector<HTMLElement>('[data-tools]')!;
    let assets: Row[] = [], reqs: Row[] = [], people: Row[] = [];
    tabs(el.querySelector('[data-tabs]')!, [['assets', 'Assets'], ['requests', 'Requests']], tab, (k) => { tab = k; setParams('assets', { tab }); load(); });
    const holder = (id: string | null) => people.find((p) => p.id === id)?.full_name ?? (id ? 'Someone outside your stores' : '');
    async function load() {
      body.innerHTML = empty('Loading…');
      try {
        if (tab === 'requests') {
          tools.innerHTML = '';
          reqs = await rpc<Row[]>('asset_requests_list', { p_mine: false });
          body.innerHTML = reqs.length ? `<table class="tbl"><thead><tr><th>Asked</th><th>Person</th><th>Item</th><th>Wants to</th><th>Note</th><th>Status</th><th></th></tr></thead><tbody>
            ${reqs.map((r, i) => `<tr><td class="nowrap">${wibDateTime(r.created_at)}</td><td><b>${esc(r.full_name)}</b></td><td>${esc(r.tag)} · ${esc(r.asset_name)}</td>
              <td>${r.kind === 'take' ? 'Take' : 'Return'}</td><td class="small">${esc(r.note ?? '')}${r.decision_note ? `<div class="tiny muted">${esc(r.decision_note)}</div>` : ''}</td>
              <td>${pill(r.status, r.status === 'pending' ? 'Waiting' : r.status[0].toUpperCase() + r.status.slice(1))}</td>
              <td class="r nowrap">${r.can_decide ? `<button class="btn sm" data-no="${i}">Reject</button> <button class="btn sm primary" data-ok="${i}">Approve</button>` : ''}</td></tr>`).join('')}</tbody></table>`
            : empty('No requests.');
          body.querySelectorAll<HTMLButtonElement>('[data-ok]').forEach((b) => b.addEventListener('click', async () => {
            const r = reqs[Number(b.dataset.ok)];
            let cond: string | null = null;
            if (r.kind === 'return') { cond = await ask('Condition on return', `How is ${r.tag} ${r.asset_name}?`, { required: true, ok: 'Approve return', placeholder: 'e.g. Good, small scratch on lid' }); if (cond === null) return; }
            run(b, () => rpc('decide_asset_request', { p_id: r.id, p_approve: true, p_note: null, p_condition: cond }), 'Approved.', () => { badgesChanged(); load(); });
          }));
          body.querySelectorAll<HTMLButtonElement>('[data-no]').forEach((b) => b.addEventListener('click', async () => {
            const note = await ask('Reject request', 'Reason (required)', { required: true, ok: 'Reject' });
            if (note !== null) run(b, () => rpc('decide_asset_request', { p_id: reqs[Number(b.dataset.no)].id, p_approve: false, p_note: note }), 'Rejected.', () => { badgesChanged(); load(); });
          }));
          return;
        }
        tools.innerHTML = `<input type="search" class="sel" placeholder="Search tag, name or holder" data-q><select class="sel" data-st><option value="">All statuses</option>${Object.entries(A_LABEL).map(([k, v]) => `<option value="${k}">${v}</option>`).join('')}</select>
          <span class="grow"></span><button class="btn sm" data-xls>${icon('download')}Excel</button>${hr ? `<button class="btn sm primary" data-new>${icon('plus')}Add asset</button>` : ''}`;
        [assets, people] = await Promise.all([q<Row[]>(sb.from('assets').select('*').order('tag')), people.length ? Promise.resolve(people) : loadPeople()]);
        const qEl = tools.querySelector<HTMLInputElement>('[data-q]')!, stEl = tools.querySelector<HTMLSelectElement>('[data-st]')!;
        const shown = () => assets.filter((a) => (!stEl.value || a.status === stEl.value) && (!qEl.value || `${a.tag} ${a.name} ${holder(a.holder_id)}`.toLowerCase().includes(qEl.value.toLowerCase())));
        const draw = () => {
          const list = shown();
          body.innerHTML = list.length ? `<table class="tbl"><thead><tr><th>Tag</th><th>Item</th><th>Category</th><th>Serial</th><th>Status</th><th>Holder</th><th></th></tr></thead><tbody>
            ${list.map((a) => `<tr><td><b>${esc(a.tag)}</b></td><td>${esc(a.name)}</td><td>${esc(a.category)}</td><td class="small">${esc(a.serial ?? '')}</td><td>${assetPill(a.status)}</td>
              <td>${esc(holder(a.holder_id))}</td><td class="r"><button class="btn sm" data-a="${a.id}">Open</button></td></tr>`).join('')}</tbody></table>`
            : empty('No assets yet.');
          body.querySelectorAll<HTMLButtonElement>('[data-a]').forEach((b) => b.addEventListener('click', () => openAsset(assets.find((a) => a.id === b.dataset.a)!)));
        };
        qEl.addEventListener('input', draw);
        stEl.addEventListener('change', draw);
        tools.querySelector('[data-new]')?.addEventListener('click', () => editAsset());
        tools.querySelector('[data-xls]')!.addEventListener('click', () => exportExcel('assets', 'Assets', shown().map((a) => ({
          Tag: a.tag, Item: a.name, Category: a.category, Serial: a.serial ?? '', Status: A_LABEL[a.status], Holder: holder(a.holder_id), Note: a.note ?? '',
        }))));
        draw();
      } catch (e) { fail(body, e); }
    }
    function editAsset(a?: Row) {
      const m = modal(a ? `Edit ${a.tag}` : 'Add asset', `<form class="form">
        <div class="row2"><label>Tag<input name="tag" value="${esc(a?.tag ?? '')}" required placeholder="LAP-002"></label><label>Name<input name="name" value="${esc(a?.name ?? '')}" required></label></div>
        <div class="row2"><label>Category<input name="cat" value="${esc(a?.category ?? '')}" list="asset-cats"><datalist id="asset-cats"><option>Laptop</option><option>Phone</option><option>Tablet</option><option>Uniform</option><option>Key</option><option>Other</option></datalist></label>
          <label>Serial number<input name="serial" value="${esc(a?.serial ?? '')}"></label></div>
        <label>Note<input name="note" value="${esc(a?.note ?? '')}"></label>
        <div class="actions"><button type="button" class="btn" data-close>Cancel</button><button class="btn primary">Save</button></div></form>`);
      const form = m.el.querySelector('form')!;
      form.addEventListener('submit', (e) => {
        e.preventDefault();
        const v = fd(form);
        run(form.querySelector<HTMLButtonElement>('.primary'), () => rpc('save_asset', { p_id: a?.id ?? null, p_tag: v('tag'), p_name: v('name'), p_category: v('cat'), p_serial: v('serial'), p_note: v('note') }),
          'Saved.', () => { m.close(); load(); });
      });
    }
    async function openAsset(a: Row) {
      const ev = await q<Row[]>(sb.from('asset_events').select('*').eq('asset_id', a.id).order('at', { ascending: false }));
      const m = modal(`${a.tag} · ${a.name}`, `<div class="detail">
        <div class="kv"><span>Status</span><b>${assetPill(a.status)}${a.holder_id ? ` with ${esc(holder(a.holder_id))}` : ''}</b></div>
        ${a.serial ? `<div class="kv"><span>Serial</span><b>${esc(a.serial)}</b></div>` : ''}
        ${a.status === 'available' ? `<form class="form inline" data-assign><label>Hand to<select name="emp" required>${personOptions(people)}</select></label><button class="btn primary">Assign</button></form>` : ''}
        ${a.status === 'assigned' ? `<form class="form" data-return><h4>Take back</h4><div class="row2"><label>Condition<input name="cond" required placeholder="e.g. Good"></label>
            <label>Goes to<select name="st"><option value="available">Available</option><option value="in_repair">In repair</option><option value="lost">Lost</option></select></label></div>
            <button class="btn">Record return</button></form>` : ''}
        ${hr && a.status !== 'assigned' ? `<div class="actions left">${['available', 'in_repair', 'lost', 'retired'].filter((s) => s !== a.status).map((s) => `<button class="btn sm" data-st="${s}">Mark ${A_LABEL[s].toLowerCase()}</button>`).join('')}
            <button class="btn sm" data-edit>Edit details</button></div>` : ''}
        <h4>History</h4><ol class="hist">${ev.map((x) => `<li><b>${esc(x.action[0].toUpperCase() + x.action.slice(1).replace('_', ' '))}</b>${x.employee_id ? ` · ${esc(holder(x.employee_id))}` : ''} · <span class="muted">${wibDateTime(x.at)}</span>
          ${x.condition ? `<div class="small">Condition: ${esc(x.condition)}</div>` : ''}${x.note ? `<div class="small muted">${esc(x.note)}</div>` : ''}</li>`).join('')}</ol></div>`, { wide: true });
      const done = () => { m.close(); load(); };
      m.el.querySelector<HTMLFormElement>('[data-assign]')?.addEventListener('submit', (e) => {
        e.preventDefault();
        const v = fd(e.target as HTMLFormElement);
        run((e.target as HTMLElement).querySelector('button'), () => rpc('asset_assign', { p_asset: a.id, p_emp: v('emp'), p_note: null }), 'Assigned.', done);
      });
      m.el.querySelector<HTMLFormElement>('[data-return]')?.addEventListener('submit', (e) => {
        e.preventDefault();
        const v = fd(e.target as HTMLFormElement);
        run((e.target as HTMLElement).querySelector('button'), () => rpc('asset_return', { p_asset: a.id, p_condition: v('cond'), p_status: v('st'), p_note: null }), 'Return recorded.', done);
      });
      m.el.querySelectorAll<HTMLButtonElement>('[data-st]').forEach((b) => b.addEventListener('click', () =>
        run(b, () => rpc('asset_set_status', { p_asset: a.id, p_status: b.dataset.st, p_note: null }), 'Updated.', done)));
      m.el.querySelector('[data-edit]')?.addEventListener('click', () => { m.close(); editAsset(a); });
    }
    load();
  },
};

// ═════════════════════════════════════════════════════════════════════════
// Offboarding
// ═════════════════════════════════════════════════════════════════════════
export const offboardingPage: Page = {
  key: 'offboarding', title: 'Offboarding', icon: 'door', section: 'Employees',
  render(el, ctx) {
    let showCleared = false;
    const hr = isHr(ctx);
    el.innerHTML = `<div class="toolbar"><label class="chk"><input type="checkbox" data-all> Show cleared</label><span class="grow"></span><button class="btn sm" data-xls>${icon('download')}Excel</button></div>
      <div data-body></div>
      <p class="muted small">Setting a last working day (on Employees, or by ending a contract) starts pre-offboarding. After that day the clearance checklist opens. Assets and the login are checked by themselves; the People team ticks leave and final attendance, then signs off. Unticking an item reopens the clearance.</p>`;
    const body = el.querySelector<HTMLElement>('[data-body]')!;
    let rows: Row[] = [];
    const check = (ok: boolean, label: string, sub = '', item = '') => `<li class="${ok ? 'ok' : ''}">${item && hr
      ? `<label class="chk"><input type="checkbox" data-item="${item}" ${ok ? 'checked' : ''}> ${esc(label)}</label>`
      : `<span class="tick">${icon(ok ? 'check' : 'x')}</span> ${esc(label)}`}${sub ? `<div class="tiny muted">${esc(sub)}</div>` : ''}</li>`;
    async function load() {
      body.innerHTML = empty('Loading…');
      try {
        rows = (await rpc<Row[]>('offboarding_list')).filter((r) => showCleared || r.stage !== 'Cleared');
        body.innerHTML = rows.length ? `<div class="cards">${rows.map((r) => {
          const open = r.stage === 'Offboarding';
          const ready = r.assets_held === 0 && r.login_off && r.leave_settled && r.attendance_checked;
          return `<div class="card ob" data-emp="${r.employee_id}"><div class="ob-h"><div><b>${esc(r.full_name)}</b><div class="tiny muted">${esc(r.emp_position)} · ${esc(r.store_name ?? 'Head office')}</div></div>${pill(r.stage)}</div>
            <div class="small">Last working day <b>${ymd(r.last_work_day)}</b></div>
            ${r.stage === 'Pre-offboarding' ? `<p class="muted small">Clearance opens after ${ymd(r.last_work_day)}.</p>${r.assets_held ? `<p class="small">Still holding: ${esc(r.asset_names)}</p>` : ''}` : `
            <ul class="checklist">
              ${check(r.assets_held === 0, 'Assets returned', r.assets_held ? `Still holding: ${r.asset_names}` : 'Checked automatically')}
              ${check(r.login_off, 'Login switched off', 'Automatic, the day after the last day')}
              ${check(r.leave_settled, 'Leave settled', '', open ? 'leave' : '')}
              ${check(r.attendance_checked, 'Final attendance checked', '', open ? 'attendance' : '')}
            </ul>
            ${r.stage === 'Cleared' ? `<p class="small">Cleared ${wibDateTime(r.cleared_at)} by ${esc(r.cleared_by_name ?? '')}</p>${hr ? '<p class="tiny muted">Untick an item to reopen.</p>' : ''}`
              : hr ? `<button class="btn ${ready ? 'primary' : ''} block" data-clear ${ready ? '' : 'disabled'}>Sign off clearance</button>` : ''}`}</div>`;
        }).join('')}</div>` : `<div class="card">${empty('Nobody is leaving.')}</div>`;
        body.querySelectorAll<HTMLElement>('[data-emp]').forEach((card) => {
          const emp = card.dataset.emp!;
          card.querySelectorAll<HTMLInputElement>('[data-item]').forEach((c) => c.addEventListener('change', async () => {
            try { await rpc('offboarding_tick', { p_emp: emp, p_item: c.dataset.item, p_value: c.checked }); load(); }
            catch (e) { toast((e as Error).message, 'bad'); c.checked = !c.checked; }
          }));
          card.querySelector<HTMLButtonElement>('[data-clear]')?.addEventListener('click', (e) =>
            run(e.currentTarget as HTMLButtonElement, () => rpc('offboarding_clear', { p_emp: emp }), 'Clearance signed off.', load));
        });
      } catch (e) { fail(body, e); }
    }
    el.querySelector<HTMLInputElement>('[data-all]')!.addEventListener('change', (e) => { showCleared = (e.target as HTMLInputElement).checked; load(); });
    el.querySelector('[data-xls]')!.addEventListener('click', () => exportExcel('offboarding', 'Offboarding', rows.map((r) => ({
      Name: r.full_name, Position: r.emp_position, Store: r.store_name ?? 'Head office', 'Last working day': r.last_work_day, Stage: r.stage,
      'Assets held': r.asset_names ?? '', 'Login off': r.login_off ? 'Yes' : 'No', 'Leave settled': r.leave_settled ? 'Yes' : 'No', 'Attendance checked': r.attendance_checked ? 'Yes' : 'No',
      Cleared: r.cleared_at ? wibDateTime(r.cleared_at) : '',
    }))));
    load();
  },
};

// ═════════════════════════════════════════════════════════════════════════
// Data updates (self-service changes waiting for P&T)
// ═════════════════════════════════════════════════════════════════════════
export const FIELD_LABEL: Record<string, string> = {
  phone: 'Phone', address: 'Address', birth_date: 'Birth date', nik: 'NIK (KTP number)', emergency_name: 'Emergency contact name',
  emergency_phone: 'Emergency contact phone', bank_name: 'Bank', bank_account: 'Bank account', npwp: 'NPWP', bpjs_kes: 'BPJS Kesehatan', bpjs_tk: 'BPJS Ketenagakerjaan',
};
export const fieldLabel = (f: string) => (f.startsWith('doc:') ? `Document: ${f.slice(4)}` : FIELD_LABEL[f] ?? f);

export const dataUpdatesPage: Page = {
  key: 'data-updates', title: 'Data Updates', icon: 'idcard', section: 'Employees',
  render(el, _ctx, params) {
    let tab = params.get('tab') || 'waiting';
    el.innerHTML = `<div class="tabs" data-tabs></div><div class="card flush"><div class="tbl-wrap" data-body></div></div>
      <p class="muted small">Staff change their own data in My Data on the phone. Each change shows old vs new and is approved or rejected on its own; approving writes it onto the record. A document type uploaded for the first time goes in straight away; only replacements come here.</p>`;
    const body = el.querySelector<HTMLElement>('[data-body]')!;
    tabs(el.querySelector('[data-tabs]')!, [['waiting', 'Waiting'], ['all', 'Last 60 days']], tab, (k) => { tab = k; setParams('data-updates', { tab }); load(); });
    async function load() {
      body.innerHTML = empty('Loading…');
      try {
        const rows = (await rpc<Row[]>('data_changes_list', { p_mine: false })).filter((r) => tab === 'all' || r.status === 'pending');
        const docs = rows.filter((r) => r.field.startsWith('doc:')).flatMap((r) => [r.old_value, r.new_value]);
        const urls = await signedUrls('documents', docs);
        const val = (r: Row, v: string | null) => (r.field.startsWith('doc:') && v ? (urls[v] ? `<a href="${urls[v]}" target="_blank" rel="noopener">${icon('file')}View file</a>` : 'File') : v ? esc(v) : '<span class="muted">empty</span>');
        body.innerHTML = rows.length ? `<table class="tbl"><thead><tr><th>Person</th><th>Field</th><th>Old</th><th>New</th><th>Asked</th><th>Status</th><th></th></tr></thead><tbody>
          ${rows.map((r) => `<tr><td><b>${esc(r.full_name)}</b><div class="tiny muted">${esc(r.store_name ?? 'Head office')}</div></td><td>${esc(fieldLabel(r.field))}</td>
            <td class="small">${val(r, r.old_value)}</td><td class="small"><b>${val(r, r.new_value)}</b></td><td class="nowrap small">${wibDateTime(r.created_at)}</td>
            <td>${pill(r.status, r.status === 'pending' ? 'Waiting' : r.status[0].toUpperCase() + r.status.slice(1))}${r.decision_note ? `<div class="tiny muted">${esc(r.decision_note)}</div>` : ''}</td>
            <td class="r nowrap">${r.status === 'pending' ? `<button class="btn sm" data-no="${r.id}">Reject</button> <button class="btn sm primary" data-ok="${r.id}">Approve</button>` : ''}</td></tr>`).join('')}</tbody></table>`
          : empty(tab === 'waiting' ? 'No changes waiting.' : 'No changes in the last 60 days.');
        body.querySelectorAll<HTMLButtonElement>('[data-ok]').forEach((b) => b.addEventListener('click', () =>
          run(b, () => rpc('decide_data_change', { p_id: b.dataset.ok, p_approve: true, p_note: null }), 'Approved and saved on the record.', () => { badgesChanged(); load(); })));
        body.querySelectorAll<HTMLButtonElement>('[data-no]').forEach((b) => b.addEventListener('click', async () => {
          const note = await ask('Reject change', 'Reason the person will see (required)', { required: true, ok: 'Reject' });
          if (note !== null) run(b, () => rpc('decide_data_change', { p_id: b.dataset.no, p_approve: false, p_note: note }), 'Rejected.', () => { badgesChanged(); load(); });
        }));
      } catch (e) { fail(body, e); }
    }
    load();
  },
};

// ═════════════════════════════════════════════════════════════════════════
// Profile photo requests
// ═════════════════════════════════════════════════════════════════════════
export const photoRequestsPage: Page = {
  key: 'photo-requests', title: 'Profile Photo Requests', icon: 'camera', section: 'Employees',
  render(el) {
    el.innerHTML = `<div data-body></div><p class="muted small">Every clock-in selfie is checked against the profile photo, so a new photo needs approval. Compare the two, then approve (the new photo becomes the reference) or reject.</p>`;
    const body = el.querySelector<HTMLElement>('[data-body]')!;
    async function load() {
      body.innerHTML = empty('Loading…');
      try {
        const rows = await q<Row[]>(sb.from('photo_requests').select('*, employees(full_name, position)').eq('status', 'pending').order('created_at'));
        const urls = await signedUrls('profiles', rows.flatMap((r) => [r.path, r.old_path]));
        body.innerHTML = rows.length ? `<div class="cards">${rows.map((r) => `<div class="card photo-req"><b>${esc(r.employees?.full_name ?? '')}</b> <span class="tiny muted">${esc(r.employees?.position ?? '')} · ${wibDateTime(r.created_at)}</span>
          <div class="pair"><figure>${urls[r.old_path] ? `<img src="${urls[r.old_path]}" alt="Current photo">` : icon('user')}<figcaption>Current</figcaption></figure>
            <figure>${urls[r.path] ? `<img src="${urls[r.path]}" alt="New photo">` : icon('user')}<figcaption>New</figcaption></figure></div>
          <div class="actions"><button class="btn" data-no="${r.id}">Reject</button><button class="btn primary" data-ok="${r.id}">Approve</button></div></div>`).join('')}</div>`
          : `<div class="card">${empty('No photo requests waiting.')}</div>`;
        body.querySelectorAll<HTMLButtonElement>('[data-ok]').forEach((b) => b.addEventListener('click', () =>
          run(b, () => rpc('decide_photo', { p_id: b.dataset.ok, p_approve: true, p_note: null }), 'Approved. It is now the reference photo.', () => { badgesChanged(); load(); })));
        body.querySelectorAll<HTMLButtonElement>('[data-no]').forEach((b) => b.addEventListener('click', async () => {
          const note = await ask('Reject photo', 'Reason the person will see (required)', { required: true, ok: 'Reject', placeholder: 'e.g. Face not clear, please retake in good light' });
          if (note !== null) run(b, () => rpc('decide_photo', { p_id: b.dataset.no, p_approve: false, p_note: note }), 'Rejected.', () => { badgesChanged(); load(); });
        }));
      } catch (e) { fail(body, e); }
    }
    load();
  },
};

// ═════════════════════════════════════════════════════════════════════════
// HO roles (setup)
// ═════════════════════════════════════════════════════════════════════════
export const hoRolesPage: Page = {
  key: 'ho-roles', title: 'HO Roles', icon: 'award', section: 'Setup',
  render(el) {
    el.innerHTML = `<form class="toolbar" data-add><input name="name" class="sel" placeholder="New HO role" required><button class="btn sm primary">${icon('plus')}Add</button></form>
      <div class="card flush"><div class="tbl-wrap" data-body></div></div>
      <p class="muted small">The head-office roles a promotion can target. Renaming a role updates it everywhere (people, position history, promotions).</p>`;
    const body = el.querySelector<HTMLElement>('[data-body]')!;
    async function load() {
      try {
        const [roles, emps] = await Promise.all([q<Row[]>(sb.from('ho_roles').select('*').order('name')), q<Row[]>(sb.from('employees').select('ho_role').eq('active', true))]);
        body.innerHTML = roles.length ? `<table class="tbl"><thead><tr><th>Role</th><th>People</th><th>Status</th><th></th></tr></thead><tbody>
          ${roles.map((r) => `<tr class="${r.active ? '' : 'dim'}"><td><b>${esc(r.name)}</b></td><td>${emps.filter((e) => e.ho_role === r.name).length}</td>
            <td>${r.active ? pill('Active') : pill('withdrawn', 'Hidden')}</td>
            <td class="r nowrap"><button class="btn sm" data-ren="${r.id}" data-name="${esc(r.name)}">Rename</button> <button class="btn sm" data-tog="${r.id}" data-on="${r.active}">${r.active ? 'Hide' : 'Show'}</button></td></tr>`).join('')}</tbody></table>`
          : empty('No HO roles yet.');
        body.querySelectorAll<HTMLButtonElement>('[data-ren]').forEach((b) => b.addEventListener('click', async () => {
          const name = prompt('New name', b.dataset.name);
          if (name && name.trim() !== b.dataset.name) run(b, () => rpc('rename_ho_role', { p_id: b.dataset.ren, p_name: name }), 'Renamed everywhere.', load);
        }));
        body.querySelectorAll<HTMLButtonElement>('[data-tog]').forEach((b) => b.addEventListener('click', () =>
          run(b, () => q(sb.from('ho_roles').update({ active: b.dataset.on !== 'true' }).eq('id', b.dataset.tog!)), 'Saved.', load)));
      } catch (e) { fail(body, e); }
    }
    el.querySelector<HTMLFormElement>('[data-add]')!.addEventListener('submit', (e) => {
      e.preventDefault();
      const f = e.target as HTMLFormElement;
      const name = String(new FormData(f).get('name')).trim();
      run(f.querySelector('button'), () => q(sb.from('ho_roles').insert({ name })), 'Added.', () => { f.reset(); load(); });
    });
    load();
  },
};
