// Phase 4b web pages: Recruitment, Onboarding, Probation Reviews, Contract Documents and Outbox.
// The public side (apply, join, assess, sign) lives in ../public/public.ts.
import { sb, q, rpc, wibDate, wibDateTime, signedUrls, type Row } from '../supa';
import { esc, icon, pill, toast, fail, empty, modal, ask, busy, exportExcel, ymd } from '../ui';
import { historyHtml } from '../requests';
import { setParams, badgesChanged, type Page, type Ctx } from './pages';
import { tabs } from './scheduling';
import { loadPeople, personOptions, isHr } from './people';
import { MANAGER_Q, MANAGER_TEXT, EMPLOYEE_Q, EMPLOYEE_TEXT } from '../public/questions';

const SECTION = 'Hiring';
/** The full address of a public link, e.g. #/join?t=… */
export const fullLink = (path: string) => location.origin + location.pathname + path;
async function copy(text: string, what = 'Link') {
  try { await navigator.clipboard.writeText(text); toast(`${what} copied.`); }
  catch { await ask(`Copy ${what.toLowerCase()}`, 'Select and copy:', { placeholder: text }); }
}
const wa = (text: string) => `https://wa.me/?text=${encodeURIComponent(text)}`;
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
const rupiah = (n: number | null | undefined) => (n == null ? '' : 'Rp ' + Number(n).toLocaleString('id-ID'));
const km = (n: number | null | undefined) => (n == null ? '—' : `${Number(n).toFixed(1)} km`);
/** Links to private files (valid for an hour). */
async function fileLinks(list: [string, string | null | undefined][]): Promise<string> {
  const paths = list.map(([, p]) => p).filter(Boolean) as string[];
  const urls = paths.length ? await signedUrls('documents', paths) : {};
  return list.filter(([, p]) => p).map(([label, p]) => urls[p!] ? `<a class="btn sm" href="${urls[p!]}" target="_blank" rel="noopener">${icon('file')}${esc(label)}</a>` : `<span class="muted small">${esc(label)} (missing)</span>`).join(' ');
}

// ═════════════════════════════════════════════════════════════════════════
// Recruitment (7.2)
// ═════════════════════════════════════════════════════════════════════════
const APP_LABEL: Record<string, string> = { new: 'New', shortlisted: 'Shortlisted', interview: 'Interview', hired: 'Hired', rejected: 'Rejected' };
const APP_FLOW = ['new', 'shortlisted', 'interview', 'hired', 'rejected'];

export const recruitmentPage: Page = {
  key: 'recruitment', title: 'Recruitment', icon: 'users', section: SECTION,
  render(el, ctx, params) {
    let tab = params.get('tab') || 'applicants';
    el.innerHTML = `<div class="tabs" data-tabs></div><div data-pane></div>`;
    const pane = el.querySelector<HTMLElement>('[data-pane]')!;
    tabs(el.querySelector('[data-tabs]')!, [['applicants', 'Applicants'], ['jobs', 'Job openings']], tab, (k) => { tab = k; draw(); });
    const draw = () => { setParams('recruitment', { tab }); tab === 'jobs' ? jobs(pane) : applicants(pane, ctx, params); };
    draw();
  },
};

function applicants(el: HTMLElement, ctx: Ctx, params: URLSearchParams) {
  el.innerHTML = `<div class="toolbar wrap">
      <select class="sel" data-st><option value="active">Open (new → interview)</option>${APP_FLOW.map((s) => `<option value="${s}">${APP_LABEL[s]}</option>`).join('')}<option value="all">All</option></select>
      <select class="sel" data-job><option value="">All jobs</option></select>
      <label class="chk"><input type="checkbox" data-near> Near a store (≤ 10 km)</label>
      <input type="search" class="sel" placeholder="Search name, email, phone" data-q>
      <span class="grow"></span>
      <button class="btn sm" data-link>${icon('copy')}Copy apply link</button><button class="btn sm" data-xls>${icon('download')}Excel</button></div>
    <div class="card flush"><div class="tbl-wrap" data-body></div></div>
    <p class="muted small">People apply on the public page (no login) and upload a CV. Distance is a straight line from their address to the nearest store. Hire someone by sending them the onboarding form.</p>`;
  const body = el.querySelector<HTMLElement>('[data-body]')!;
  const st = el.querySelector<HTMLSelectElement>('[data-st]')!, jobSel = el.querySelector<HTMLSelectElement>('[data-job]')!;
  const near = el.querySelector<HTMLInputElement>('[data-near]')!, search = el.querySelector<HTMLInputElement>('[data-q]')!;
  st.value = params.get('status') || 'active';
  let rows: Row[] = [], shown: Row[] = [];
  async function load() {
    body.innerHTML = empty('Loading…');
    try {
      rows = await rpc<Row[]>('applications_list');
      const titles = [...new Map(rows.map((r) => [r.opening_id, r.job_title])).entries()];
      const keep = jobSel.value;
      jobSel.innerHTML = `<option value="">All jobs</option>${titles.map(([id, t]) => `<option value="${id}">${esc(t)}</option>`).join('')}`;
      jobSel.value = keep;
      show();
    } catch (e) { fail(body, e); }
  }
  function show() {
    const s = search.value.trim().toLowerCase();
    shown = rows.filter((r) => (st.value === 'all' || (st.value === 'active' ? ['new', 'shortlisted', 'interview'].includes(r.status) : r.status === st.value))
      && (!jobSel.value || r.opening_id === jobSel.value) && (!near.checked || r.near)
      && (!s || [r.full_name, r.email, r.phone].some((x) => String(x ?? '').toLowerCase().includes(s))));
    body.innerHTML = shown.length ? `<table class="tbl"><thead><tr><th>Applicant</th><th>Job</th><th>Nearest store</th><th>Experience</th><th>Applied</th><th>Status</th><th></th></tr></thead><tbody>
      ${shown.map((r, i) => `<tr><td><b>${esc(r.full_name)}</b><div class="tiny muted">${esc(r.phone ?? '')} · ${esc(r.email ?? '')}</div></td>
        <td>${esc(r.job_title)}<div class="tiny muted">${esc(r.availability ?? '')}</div></td>
        <td>${esc(r.nearest_store ?? '—')}<div class="tiny ${r.near ? 'ok-t' : 'muted'}">${km(r.distance_km)}</div></td>
        <td class="small">${esc(r.last_job ?? '')}<div class="tiny muted">${esc(r.education ?? '')}</div></td>
        <td class="nowrap small">${wibDateTime(r.submitted_at)}</td>
        <td>${pill(r.status === 'new' ? 'waiting' : r.status === 'hired' ? 'approved' : r.status === 'rejected' ? 'rejected' : 'Clocked In', APP_LABEL[r.status])}
          ${r.onboarding_status ? `<div class="tiny muted">Onboarding: ${esc(r.onboarding_status)}</div>` : ''}</td>
        <td class="r"><button class="btn sm" data-i="${i}">Open</button></td></tr>`).join('')}</tbody></table>` : empty('No applicants match.');
    body.querySelectorAll<HTMLElement>('[data-i]').forEach((b) => b.addEventListener('click', () => open(shown[Number(b.dataset.i)])));
  }
  async function open(r: Row) {
    const [files, hist] = await Promise.all([fileLinks([['CV', r.cv_path], ['Payslip', r.payslip_path]]), historyHtml('application', r.id)]);
    const m = modal(`Applicant · ${r.full_name}`, `<div class="detail">
      <div class="kv"><span>Job</span><b>${esc(r.job_title)}</b></div>
      <div class="kv"><span>Status</span><b>${esc(APP_LABEL[r.status])}${r.onboarding_status ? ` · onboarding ${esc(r.onboarding_status)}` : ''}</b></div>
      <div class="kv"><span>Contact</span><b>${esc(r.phone ?? '')} · ${esc(r.email ?? '')}</b></div>
      <div class="kv"><span>Birth date</span><b>${ymd(r.birth_date)}</b></div>
      <div class="kv"><span>Address</span><b>${esc(r.address ?? '')}</b></div>
      <div class="kv"><span>Nearest store</span><b>${esc(r.nearest_store ?? 'Unknown')} · ${km(r.distance_km)}${r.near ? ' ✓' : ''}</b></div>
      <div class="kv"><span>Education</span><b>${esc(r.education ?? '—')}</b></div>
      <div class="kv"><span>Last job</span><b>${esc(r.last_job ?? '—')}</b></div>
      ${r.experience ? `<div class="kv"><span>Experience</span><b>${esc(r.experience)}</b></div>` : ''}
      <div class="kv"><span>Available</span><b>${esc(r.availability ?? '—')}</b></div>
      <div class="kv"><span>Expected pay</span><b>${rupiah(r.expected_salary) || '—'}</b></div>
      <div class="kv"><span>Files</span><b>${files || '—'}</b></div>
      ${r.notes ? `<div class="kv"><span>Notes</span><b class="pre">${esc(r.notes)}</b></div>` : ''}
      ${hist}
      <div class="actions"><a class="btn" href="${wa('Halo ' + r.full_name + ', this is the People team of Arusta about your application for ' + r.job_title + '.').replace('wa.me/', 'wa.me/' + waNumber(r.phone))}" target="_blank" rel="noopener">${icon('phone')}WhatsApp</a>
        <select class="sel" data-to>${APP_FLOW.filter((s) => s !== r.status && s !== 'hired').map((s) => `<option value="${s}">Move to ${APP_LABEL[s]}</option>`).join('')}</select>
        <button class="btn" data-move>Move</button>
        ${r.onboarding_status && r.onboarding_status !== 'cancelled' ? '' : `<button class="btn primary" data-hire>${icon('mail')}Send onboarding form</button>`}</div></div>`, { wide: true });
    m.el.querySelector<HTMLButtonElement>('[data-move]')!.addEventListener('click', async () => {
      const to = m.el.querySelector<HTMLSelectElement>('[data-to]')!.value;
      const note = await ask(`Move to ${APP_LABEL[to]}`, to === 'rejected' ? 'Reason (required)' : 'Note (optional)', { required: to === 'rejected', ok: 'Move' });
      if (note === null) return;
      run(null, () => rpc('set_application_status', { p_id: r.id, p_status: to, p_note: note || null }), `Moved to ${APP_LABEL[to]}.`, () => { m.close(); badgesChanged(); load(); });
    });
    m.el.querySelector('[data-hire]')?.addEventListener('click', () => { m.close(); inviteNew(ctx, { application: r }, load); });
  }
  [st, jobSel, near].forEach((x) => x.addEventListener('change', show));
  search.addEventListener('input', show);
  el.querySelector('[data-link]')!.addEventListener('click', () => copy(fullLink('#/apply'), 'Apply link'));
  el.querySelector('[data-xls]')!.addEventListener('click', () => exportExcel('applicants', 'Applicants', shown.map((r) => ({
    Name: r.full_name, Email: r.email, Phone: r.phone, Job: r.job_title, 'Birth date': r.birth_date, Address: r.address, 'Nearest store': r.nearest_store ?? '',
    'Distance km': r.distance_km, Education: r.education ?? '', 'Last job': r.last_job ?? '', Experience: r.experience ?? '', Availability: r.availability ?? '',
    'Expected pay': r.expected_salary, Applied: wibDateTime(r.submitted_at), Status: APP_LABEL[r.status], Notes: r.notes ?? '',
  }))));
  load();
}
/** 08xx → 628xx for wa.me links. */
const waNumber = (p: string | null | undefined) => { const d = String(p ?? '').replace(/\D/g, ''); return d.startsWith('0') ? '62' + d.slice(1) : d; };

function jobs(el: HTMLElement) {
  el.innerHTML = `<div class="toolbar"><span class="grow"></span><button class="btn sm primary" data-new>${icon('plus')}New job opening</button></div>
    <div class="card flush"><div class="tbl-wrap" data-body></div></div><p class="muted small">Active openings show as tabs on the public apply page.</p>`;
  const body = el.querySelector<HTMLElement>('[data-body]')!;
  let rows: Row[] = [];
  async function load() {
    try {
      rows = await q<Row[]>(sb.from('job_openings').select('*').order('sort').order('title'));
      body.innerHTML = rows.length ? `<table class="tbl"><thead><tr><th>Title</th><th>Type</th><th>Where</th><th>Status</th><th></th></tr></thead><tbody>
        ${rows.map((r, i) => `<tr><td><b>${esc(r.title)}</b></td><td>${r.kind === 'ho' ? 'Head office' : 'Barista'}</td><td class="small">${esc(r.location_note ?? '')}</td>
          <td>${pill(r.active ? 'Active' : 'Expired', r.active ? 'Open' : 'Closed')}</td><td class="r"><button class="btn sm" data-i="${i}">Edit</button></td></tr>`).join('')}</tbody></table>` : empty('No job openings.');
      body.querySelectorAll<HTMLElement>('[data-i]').forEach((b) => b.addEventListener('click', () => edit(rows[Number(b.dataset.i)])));
    } catch (e) { fail(body, e); }
  }
  function edit(r: Row | null) {
    const m = modal(r ? 'Edit job opening' : 'New job opening', `<form class="form">
      <label>Title<input name="title" value="${esc(r?.title ?? '')}" required></label>
      <div class="row2"><label>Type<select name="kind"><option value="barista">Barista</option><option value="ho" ${r?.kind === 'ho' ? 'selected' : ''}>Head office</option></select></label>
        <label>Order<input type="number" name="sort" value="${r?.sort ?? 0}"></label></div>
      <label>Where / hours<input name="location_note" value="${esc(r?.location_note ?? '')}" placeholder="e.g. All Jakarta stores · shifts"></label>
      <label>What you do<textarea name="description" rows="4">${esc(r?.description ?? '')}</textarea></label>
      <label>What we look for<textarea name="requirements" rows="4">${esc(r?.requirements ?? '')}</textarea></label>
      <label class="chk"><input type="checkbox" name="active" ${r?.active === false ? '' : 'checked'}> Open for applications</label>
      <div class="actions"><button type="button" class="btn" data-close>Cancel</button><button class="btn primary">Save</button></div></form>`, { wide: true });
    const form = m.el.querySelector('form')!;
    form.addEventListener('submit', (e) => {
      e.preventDefault();
      const v = fd(form);
      const row = { title: v('title'), kind: v('kind'), sort: Number(v('sort') ?? 0), location_note: v('location_note'), description: v('description') ?? '',
        requirements: v('requirements') ?? '', active: (form.elements.namedItem('active') as HTMLInputElement).checked };
      run(form.querySelector('.primary'), () => q(r ? sb.from('job_openings').update(row).eq('id', r.id) : sb.from('job_openings').insert(row)), 'Saved.', () => { m.close(); load(); });
    });
  }
  el.querySelector('[data-new]')!.addEventListener('click', () => edit(null));
  load();
}

// ═════════════════════════════════════════════════════════════════════════
// Onboarding (7.3)
// ═════════════════════════════════════════════════════════════════════════
const ONB_LABEL: Record<string, string> = { invited: 'Link sent', submitted: 'Waiting for review', approved: 'Approved', rejected: 'Sent back', cancelled: 'Cancelled' };
const ONB_TONE: Record<string, string> = { invited: 'Scheduled', submitted: 'waiting', approved: 'approved', cancelled: 'cancelled' };
const DATA_LABEL: [string, string][] = [['full_name', 'Full name'], ['phone', 'Phone'], ['birth_date', 'Birth date'], ['nik', 'NIK'], ['address', 'Address'],
  ['emergency_name', 'Emergency contact'], ['emergency_phone', 'Emergency phone'], ['bank_name', 'Bank'], ['bank_account', 'Account'], ['npwp', 'NPWP'],
  ['bpjs_kes', 'BPJS Kesehatan'], ['bpjs_tk', 'BPJS Ketenagakerjaan']];
const roleText = (r: Row) => (r.emp_position === 'HO' ? `HO · ${esc(r.ho_role ?? '')}` : esc(r.emp_position ?? ''));

/** Invite a new hire (HR). From Recruitment the applicant fills the name and email. */
async function inviteNew(ctx: Ctx, from: { application?: Row }, after: () => void) {
  const a = from.application;
  const roles = await q<Row[]>(sb.from('ho_roles').select('name').eq('active', true).order('name'));
  const ho = a?.job_title?.toLowerCase().includes('officer');
  const m = modal('Send onboarding form · new hire', `<form class="form">
    <div class="row2"><label>Full name<input name="name" value="${esc(a?.full_name ?? '')}" required></label><label>Email<input type="email" name="email" value="${esc(a?.email ?? '')}" required></label></div>
    <div class="row2"><label>Type<select name="kind"><option value="barista">Barista</option><option value="ho" ${ho ? 'selected' : ''}>Head office</option></select></label>
      <label>Position<select name="position"></select></label></div>
    <label data-role hidden>HO role<select name="role"><option value="">Choose…</option>${roles.map((x) => `<option>${esc(x.name)}</option>`).join('')}</select></label>
    <div class="row2"><label data-store>Home store<select name="store"><option value="">Choose…</option>${ctx.stores.filter((s) => !s.is_test).map((s) => `<option value="${s.id}">${esc(s.name)}</option>`).join('')}</select></label>
      <label>Start date<input type="date" name="start" value="${wibDate()}" required></label></div>
    <p class="muted small">They get a link to fill in their data and upload documents. You approve it here, which creates the person, the first contract and (for admin / P&T) the login.</p>
    <div class="actions"><button type="button" class="btn" data-close>Cancel</button><button class="btn primary">Create link</button></div></form>`, { wide: true });
  const form = m.el.querySelector('form')!;
  const kind = form.elements.namedItem('kind') as HTMLSelectElement, pos = form.elements.namedItem('position') as HTMLSelectElement;
  const sync = () => {
    const isHo = kind.value === 'ho';
    pos.innerHTML = (isHo ? ['HO'] : ['PT', 'FT', 'Intern']).map((p) => `<option>${p}</option>`).join('');
    if (!isHo && /full/i.test(a?.job_title ?? '')) pos.value = 'FT';
    form.querySelector<HTMLElement>('[data-role]')!.hidden = !isHo;
    form.querySelector<HTMLElement>('[data-store]')!.hidden = isHo;
  };
  kind.addEventListener('change', sync);
  sync();
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    const v = fd(form), isHo = v('kind') === 'ho';
    if (isHo && !v('role')) return toast('Choose the HO role.', 'bad');
    if (!isHo && !v('store')) return toast('Choose the home store.', 'bad');
    run(form.querySelector('.primary'), () => rpc('create_onboarding', { p_kind: 'new', p_employee: null, p_application: a?.id ?? null, p_email: v('email'), p_name: v('name'),
      p_emp_kind: v('kind'), p_position: v('position'), p_ho_role: isHo ? v('role') : null, p_store: isHo ? null : v('store'), p_start: v('start') }),
      'Link created. Send it from the Outbox.', () => { m.close(); badgesChanged(); after(); });
  });
}

export const onboardingPage: Page = {
  key: 'onboarding', title: 'Onboarding', icon: 'idcard', section: SECTION,
  render(el, ctx, params) {
    let tab = params.get('tab') || 'open';
    const hr = isHr(ctx);
    el.innerHTML = `<div class="tabs" data-tabs></div>
      <div class="toolbar"><span class="grow"></span>
        <button class="btn sm" data-existing>${icon('user')}Update data of an existing person</button>
        ${hr ? `<button class="btn sm primary" data-new>${icon('plus')}New hire</button>` : ''}</div>
      <div class="card flush"><div class="tbl-wrap" data-body></div></div>
      <p class="muted small">${hr ? 'New hires and existing people fill one form from a link. Approving copies the data into Employees and files the documents. Area managers can send the form to baristas in their stores.' : 'Send the form to a barista in your stores to complete their data. You approve it here.'}</p>`;
    const body = el.querySelector<HTMLElement>('[data-body]')!;
    let rows: Row[] = [];
    tabs(el.querySelector('[data-tabs]')!, [['open', 'Open'], ['all', 'All forms']], tab, (k) => { tab = k; load(); });
    async function load() {
      setParams('onboarding', { tab });
      body.innerHTML = empty('Loading…');
      try {
        rows = await rpc<Row[]>('onboarding_list', { p_all: tab === 'all' });
        body.innerHTML = rows.length ? `<table class="tbl"><thead><tr><th>Person</th><th>Form</th><th>Role</th><th>Store · start</th><th>Status</th><th></th></tr></thead><tbody>
          ${rows.map((r, i) => `<tr><td><b>${esc(r.full_name)}</b><div class="tiny muted">${esc(r.email)}</div></td>
            <td>${r.kind === 'new' ? 'New hire' : 'Existing person'}</td><td>${roleText(r)}</td>
            <td class="small">${esc(r.store_name ?? 'Head office')}${r.start_date ? `<div class="tiny muted">from ${ymd(r.start_date)}</div>` : ''}</td>
            <td>${pill(ONB_TONE[r.status] ?? 'muted', r.status === 'invited' && r.note ? 'Sent back' : ONB_LABEL[r.status])}<div class="tiny muted">${r.submitted_at && r.status !== 'invited' ? wibDateTime(r.submitted_at) : 'sent ' + wibDateTime(r.created_at)}</div></td>
            <td class="r"><button class="btn sm ${r.can_decide ? 'primary' : ''}" data-i="${i}">${r.can_decide ? 'Review' : 'Open'}</button></td></tr>`).join('')}</tbody></table>`
          : empty(tab === 'open' ? 'No open forms.' : 'No forms yet.');
        body.querySelectorAll<HTMLElement>('[data-i]').forEach((b) => b.addEventListener('click', () => open(rows[Number(b.dataset.i)])));
      } catch (e) { fail(body, e); }
    }
    async function open(r: Row) {
      const d: Row = r.data ?? {};
      const docs = Object.entries((r.docs ?? {}) as Record<string, string>);
      const [files, hist] = await Promise.all([fileLinks(docs), historyHtml('onboarding', r.id)]);
      const link = fullLink('#/join?t=' + r.token);
      const m = modal(`Onboarding · ${r.full_name}`, `<div class="detail">
        <div class="kv"><span>Form</span><b>${r.kind === 'new' ? 'New hire' : 'Existing person'} · ${esc(ONB_LABEL[r.status])}</b></div>
        <div class="kv"><span>Role</span><b>${roleText(r)} · ${esc(r.store_name ?? 'Head office')}${r.start_date ? ` · from ${ymd(r.start_date)}` : ''}</b></div>
        ${r.status === 'invited' || r.status === 'cancelled' ? '' : DATA_LABEL.map(([k, l]) => d[k] ? `<div class="kv"><span>${l}</span><b>${esc(d[k])}</b></div>` : '').join('')}
        ${r.distance_km != null ? `<div class="kv"><span>Lives</span><b>${km(r.distance_km)} from ${esc(r.store_name ?? 'the store')}</b></div>` : ''}
        ${docs.length ? `<div class="kv"><span>Documents</span><b>${files}</b></div>` : ''}
        ${r.note ? `<div class="kv"><span>Note</span><b>${esc(r.note)}</b></div>` : ''}
        ${hist}
        ${r.can_decide && r.kind === 'new' ? `<form class="form box" data-approve><b>First contract</b>
          <div class="row2"><label>Type<select name="type"><option value="fixed">Fixed term (PKWT)</option><option value="permanent">Permanent (PKWTT)</option></select></label>
          <label data-end>Ends<input type="date" name="end" value="${plusMonths(r.start_date, 6)}"></label></div>
          <label>Probation ends<input type="date" name="probation_end" value="${plusMonths(r.start_date, 3)}"></label>
          <label class="chk"><input type="checkbox" name="login" checked> Create the staff login${isSetup(ctx) ? '' : ' (admin / P&T only — you will be reminded)'}</label></form>` : ''}
        <div class="actions">
          ${['invited', 'submitted'].includes(r.status) ? '<button class="btn danger" data-cancel>Cancel form</button>' : ''}
          ${r.status === 'invited' ? `<button class="btn" data-copy>${icon('copy')}Copy link</button><a class="btn" href="${wa('Halo ' + r.full_name + ', please fill in your Arusta onboarding form: ' + link)}" target="_blank" rel="noopener">${icon('phone')}WhatsApp</a>` : ''}
          ${r.can_decide ? '<button class="btn" data-back>Send back</button><button class="btn primary" data-ok>Approve</button>' : ''}</div></div>`, { wide: true });
      const done = () => { m.close(); badgesChanged(); load(); };
      const af = m.el.querySelector<HTMLFormElement>('[data-approve]');
      if (af) {
        const type = af.elements.namedItem('type') as HTMLSelectElement;
        type.addEventListener('change', () => { af.querySelector<HTMLElement>('[data-end]')!.hidden = type.value !== 'fixed'; });
      }
      m.el.querySelector('[data-copy]')?.addEventListener('click', () => copy(link));
      m.el.querySelector<HTMLButtonElement>('[data-cancel]')?.addEventListener('click', (e) =>
        run(e.currentTarget as HTMLButtonElement, () => rpc('cancel_onboarding', { p_id: r.id }), 'Cancelled.', done));
      m.el.querySelector('[data-back]')?.addEventListener('click', async () => {
        const note = await ask('Send back to fix', 'What should they fix? (they see this)', { required: true, ok: 'Send back' });
        if (note !== null) run(null, () => rpc('decide_onboarding', { p_id: r.id, p_approve: false, p_note: note }), 'Sent back. The message is in the Outbox.', done);
      });
      m.el.querySelector<HTMLButtonElement>('[data-ok]')?.addEventListener('click', async (e) => {
        const v = af ? fd(af) : () => null;
        const btn = e.currentTarget as HTMLButtonElement;
        busy(btn, true);
        try {
          const res = await rpc<Row>('decide_onboarding', { p_id: r.id, p_approve: true, p_note: null,
            p_contract: af ? { type: v('type'), end: v('type') === 'fixed' ? v('end') : null, probation_end: v('probation_end') } : null,
            p_create_login: af ? (af.elements.namedItem('login') as HTMLInputElement).checked : false });
          done();
          showLogin(res, r);
        } catch (err) { toast((err as Error).message, 'bad'); busy(btn, false); }
      });
    }
    el.querySelector('[data-new]')?.addEventListener('click', () => inviteNew(ctx, {}, load));
    el.querySelector('[data-existing]')!.addEventListener('click', async () => {
      const people = (await loadPeople()).filter((p) => hr || p.kind === 'barista');
      const m = modal('Send data form to an existing person', `<form class="form">
        <label>Person<select name="emp" required>${personOptions(people)}</select></label>
        <p class="muted small">They get a link with their current data filled in, add what is missing and upload documents. Changes apply when approved.</p>
        <div class="actions"><button type="button" class="btn" data-close>Cancel</button><button class="btn primary">Create link</button></div></form>`);
      const form = m.el.querySelector('form')!;
      form.addEventListener('submit', (e) => {
        e.preventDefault();
        run(form.querySelector('.primary'), () => rpc('create_onboarding', { p_kind: 'existing', p_employee: fd(form)('emp'), p_application: null, p_email: null, p_name: null,
          p_emp_kind: null, p_position: null, p_ho_role: null, p_store: null, p_start: null }),
          hr ? 'Link created. Send it from the Outbox.' : 'Link created. Copy it from the form and send it by WhatsApp.', () => { m.close(); load(); });
      });
    });
    load();
  },
};
const isSetup = (ctx: Ctx) => ['admin', 'pt'].includes(ctx.me.people_role);
function plusMonths(d: string | null, n: number) {
  const x = new Date((d ?? wibDate()) + 'T00:00:00Z');
  x.setUTCMonth(x.getUTCMonth() + n);
  x.setUTCDate(x.getUTCDate() - 1);
  return x.toISOString().slice(0, 10);
}
/** After approving: the login password is shown once and never stored. */
function showLogin(res: Row, r: Row) {
  if (res.login === 'created') {
    const text = `Halo ${r.full_name}, welcome to Arusta! Your login for the Arusta app:\n${fullLink('')}\nEmail: ${res.email}\nPassword: ${res.password}\nPlease keep it private.`;
    const m = modal('Approved · login created', `<div class="detail"><p>${esc(r.full_name)} is now in Employees with a first contract.</p>
      <div class="note warn">This password is shown <b>only once</b>. Send it now.</div>
      <div class="kv"><span>Email</span><b>${esc(res.email)}</b></div><div class="kv"><span>Password</span><b class="mono">${esc(res.password)}</b></div>
      <div class="actions"><button class="btn" data-copy>${icon('copy')}Copy message</button><a class="btn primary" href="${wa(text)}" target="_blank" rel="noopener">${icon('phone')}Send by WhatsApp</a></div></div>`);
    m.el.querySelector('[data-copy]')!.addEventListener('click', () => copy(text, 'Message'));
  } else if (res.login === 'needs_pt') toast('Approved. Ask admin or P&T to create the login on Users & Logins.');
  else toast(res.login === 'exists' ? 'Approved. The person already has a login.' : 'Approved.');
}

// ═════════════════════════════════════════════════════════════════════════
// Probation reviews (7.8)
// ═════════════════════════════════════════════════════════════════════════
const STAGE_TONE: Record<string, string> = { 'Waiting for objectives': 'warn', 'Objectives set': 'muted', 'Final review open': 'info', 'Ready to decide': 'ok', Decided: 'muted' };
const stagePill = (s: string) => `<span class="pill ${STAGE_TONE[s] ?? 'muted'}">${esc(s)}</span>`;
const ratingsList = (qs: string[], vals: number[] | null) => !vals ? '<p class="muted small">Not answered yet.</p>'
  : `<table class="tbl compact"><tbody>${qs.map((q2, i) => `<tr><td>${esc(q2)}</td><td class="r"><b>${vals[i] ?? '—'}</b> / 5</td></tr>`).join('')}</tbody></table>`;

export const probationReviewsPage: Page = {
  key: 'probation-reviews', title: 'Probation Reviews', icon: 'gauge', section: SECTION,
  render(el) {
    el.innerHTML = `<div class="toolbar"><select class="sel" data-f><option value="open">Not decided</option><option value="all">All</option></select><span class="grow"></span>
      <button class="btn sm" data-xls>${icon('download')}Excel</button></div>
      <div class="card flush"><div class="tbl-wrap" data-body></div></div>
      <p class="muted small">Every head-office person on probation gets a review. The boss sets up to 7 objectives at the start; two weeks before probation ends the boss scores each objective, fills the manager 360 and recommends Pass or Fail, and the employee fills a new-joiner 360. You decide on Contracts & Probation. OKR score = average objective score × 20.</p>`;
    const body = el.querySelector<HTMLElement>('[data-body]')!, f = el.querySelector<HTMLSelectElement>('[data-f]')!;
    let rows: Row[] = [], shown: Row[] = [];
    async function load() {
      body.innerHTML = empty('Loading…');
      try { rows = await rpc<Row[]>('probation_reviews_list'); show(); } catch (e) { fail(body, e); }
    }
    function show() {
      shown = rows.filter((r) => f.value === 'all' || !r.probation_result);
      body.innerHTML = shown.length ? `<table class="tbl"><thead><tr><th>Person</th><th>Boss</th><th>Probation ends</th><th>Stage</th><th class="r">OKR</th><th class="r">Manager 360</th><th class="r">Employee 360</th><th>Boss says</th><th></th></tr></thead><tbody>
        ${shown.map((r, i) => `<tr><td><b>${esc(r.full_name)}</b><div class="tiny muted">${esc(r.ho_role ?? '')}</div></td><td>${esc(r.boss_name ?? '—')}</td>
          <td class="nowrap">${ymd(r.probation_end)}<div class="tiny muted">final opens ${ymd(r.final_opens)}</div></td><td>${stagePill(r.stage)}</td>
          <td class="r">${r.okr_score ?? '—'}</td><td class="r">${r.manager_avg ?? '—'}</td><td class="r">${r.employee_avg ?? '—'}</td>
          <td>${r.recommendation ? pill(r.recommendation === 'pass' ? 'approved' : 'rejected', r.recommendation === 'pass' ? 'Pass' : 'Fail') : '—'}</td>
          <td class="r"><button class="btn sm" data-i="${i}">Open</button></td></tr>`).join('')}</tbody></table>` : empty('No probation reviews.');
      body.querySelectorAll<HTMLElement>('[data-i]').forEach((b) => b.addEventListener('click', () => open(shown[Number(b.dataset.i)])));
    }
    async function open(r: Row) {
      const hist = await historyHtml('probation_review', r.id);
      const objs: Row[] = r.objectives ?? [];
      const bossLink = fullLink('#/assess?t=' + r.boss_token), empLink = fullLink('#/assess?t=' + r.employee_token);
      const m = modal(`Probation review · ${r.full_name}`, `<div class="detail">
        <div class="kv"><span>Stage</span><b>${stagePill(r.stage)}</b></div>
        <div class="kv"><span>Probation ends</span><b>${ymd(r.probation_end)} · final review opens ${ymd(r.final_opens)}</b></div>
        <div class="kv"><span>Boss</span><b>${esc(r.boss_name ?? 'No boss found')}</b></div>
        <h4>Objectives ${r.okr_score != null ? `· OKR score ${r.okr_score}` : ''}</h4>
        ${objs.length ? `<table class="tbl compact"><thead><tr><th>#</th><th>Objective</th><th>Outcome</th><th class="r">Score</th></tr></thead><tbody>${objs.map((o, i) => `<tr><td>${i + 1}</td>
          <td>${esc(o.objective)}${o.how ? `<div class="tiny muted">How: ${esc(o.how)}</div>` : ''}</td><td class="small">${esc(o.outcome ?? '')}</td><td class="r">${o.score ?? '—'}</td></tr>`).join('')}</tbody></table>` : '<p class="muted small">The boss has not set objectives yet.</p>'}
        <h4>Manager 360 ${r.manager_avg != null ? `· average ${r.manager_avg}` : ''} ${r.recommendation ? `· recommends <b>${r.recommendation === 'pass' ? 'Pass' : 'Fail'}</b>` : ''}</h4>
        ${ratingsList(MANAGER_Q, r.manager_ratings)}
        ${r.manager_strengths ? `<div class="kv"><span>${esc(MANAGER_TEXT[0])}</span><b>${esc(r.manager_strengths)}</b></div><div class="kv"><span>${esc(MANAGER_TEXT[1])}</span><b>${esc(r.manager_improve)}</b></div>` : ''}
        <h4>Employee 360 ${r.employee_avg != null ? `· average ${r.employee_avg}` : ''}</h4>
        ${ratingsList(EMPLOYEE_Q, r.employee_ratings)}
        ${r.employee_good ? `<div class="kv"><span>${esc(EMPLOYEE_TEXT[0])}</span><b>${esc(r.employee_good)}</b></div><div class="kv"><span>${esc(EMPLOYEE_TEXT[1])}</span><b>${esc(r.employee_better)}</b></div>` : ''}
        ${hist}
        <div class="actions">
          ${r.manager_done ? '' : `<button class="btn" data-copy="${esc(bossLink)}">${icon('copy')}Boss link</button>`}
          ${r.employee_done ? '' : `<button class="btn" data-copy="${esc(empLink)}">${icon('copy')}Employee link</button>`}
          ${r.probation_result ? '' : `${r.is_final_open ? '' : '<button class="btn" data-early>Open final review now</button>'}<button class="btn" data-resend>${icon('mail')}Send links again</button>
          <a class="btn primary" href="#/contracts?emp=${r.employee_id}">Decide on Contracts</a>`}</div></div>`, { wide: true });
      m.el.querySelectorAll<HTMLElement>('[data-copy]').forEach((b) => b.addEventListener('click', () => copy(b.dataset.copy!)));
      const done = () => { m.close(); badgesChanged(); load(); };
      m.el.querySelector<HTMLButtonElement>('[data-early]')?.addEventListener('click', (e) =>
        run(e.currentTarget as HTMLButtonElement, () => rpc('review_open_early', { p_id: r.id }), 'Final review is open. The links are in the Outbox.', done));
      m.el.querySelector<HTMLButtonElement>('[data-resend]')?.addEventListener('click', (e) =>
        run(e.currentTarget as HTMLButtonElement, () => rpc('review_resend', { p_id: r.id }), 'Queued in the Outbox.', done));
    }
    f.addEventListener('change', show);
    el.querySelector('[data-xls]')!.addEventListener('click', () => exportExcel('probation-reviews', 'Reviews', shown.map((r) => ({
      Name: r.full_name, Role: r.ho_role ?? '', Boss: r.boss_name ?? '', 'Probation ends': r.probation_end, Stage: r.stage, 'OKR score': r.okr_score,
      'Manager 360': r.manager_avg, 'Employee 360': r.employee_avg, 'Boss recommends': r.recommendation ?? '', Strengths: r.manager_strengths ?? '', Improve: r.manager_improve ?? '',
      'Went well': r.employee_good ?? '', 'Do better': r.employee_better ?? '',
    }))));
    load();
  },
};

// ═════════════════════════════════════════════════════════════════════════
// Contract documents (7.9)
// ═════════════════════════════════════════════════════════════════════════
const DOC_LABEL: Record<string, string> = { draft: 'Draft', sent: 'Waiting for signature', signed: 'Signed', cancelled: 'Cancelled' };
const DOC_TONE: Record<string, string> = { draft: 'Scheduled', sent: 'waiting', signed: 'approved', cancelled: 'cancelled' };
const DOC_FIELDS: [string, string, string][] = [['full_name', 'Full name', 'text'], ['email', 'Email', 'email'], ['nik', 'NIK', 'text'], ['address', 'Address', 'text'],
  ['position', 'Position', 'text'], ['store', 'Placement', 'text'], ['start_date', 'Start', 'text'], ['end_date', 'End', 'text'], ['salary', 'Monthly pay', 'text'], ['number', 'Number (empty = next)', 'text']];

export const contractDocsPage: Page = {
  key: 'contract-docs', title: 'Contract Documents', icon: 'file', section: SECTION,
  render(el, ctx, params) {
    let tab = params.get('tab') || 'docs';
    el.innerHTML = `<div class="tabs" data-tabs></div><div data-pane></div>`;
    const pane = el.querySelector<HTMLElement>('[data-pane]')!;
    tabs(el.querySelector('[data-tabs]')!, [['docs', 'Documents'], ['templates', 'Templates']], tab, (k) => { tab = k; draw(); });
    const draw = () => { setParams('contract-docs', { tab }); tab === 'templates' ? templates(pane, ctx) : docs(pane, ctx); };
    draw();
  },
};

function docs(el: HTMLElement, ctx: Ctx) {
  el.innerHTML = `<div class="toolbar"><select class="sel" data-f><option value="open">Draft and waiting</option><option value="all">All</option></select><span class="grow"></span>
    <button class="btn sm" data-xls>${icon('download')}Excel</button><button class="btn sm primary" data-new>${icon('plus')}New contract</button></div>
    <div class="card flush"><div class="tbl-wrap" data-body></div></div>
    <p class="muted small">Fill a row (from an employee or by hand), then Send: the number is given and the person gets a link to read and sign on their phone. The signed PDF is filed under the person’s documents.</p>`;
  const body = el.querySelector<HTMLElement>('[data-body]')!, f = el.querySelector<HTMLSelectElement>('[data-f]')!;
  let rows: Row[] = [], shown: Row[] = [];
  async function load() {
    body.innerHTML = empty('Loading…');
    try { rows = await rpc<Row[]>('contract_docs_list'); show(); } catch (e) { fail(body, e); }
  }
  function show() {
    shown = rows.filter((r) => f.value === 'all' || ['draft', 'sent'].includes(r.status));
    body.innerHTML = shown.length ? `<table class="tbl compact"><thead><tr><th>Number</th><th>Person</th><th>Template</th><th>Position · placement</th><th>Period</th><th class="r">Pay</th><th>Status</th><th></th></tr></thead><tbody>
      ${shown.map((r, i) => { const d: Row = r.data ?? {}; return `<tr><td class="nowrap">${esc(r.number ?? '—')}</td><td><b>${esc(d.full_name ?? '')}</b><div class="tiny muted">${esc(d.email ?? '')}</div></td>
        <td class="small">${esc(r.template_name)}</td><td class="small">${esc(d.position ?? '')}<div class="tiny muted">${esc(d.store ?? '')}</div></td>
        <td class="small nowrap">${esc(d.start_date ?? '')}${d.end_date ? ' – ' + esc(d.end_date) : ''}</td><td class="r small">${esc(d.salary ?? '')}</td>
        <td>${pill(DOC_TONE[r.status], DOC_LABEL[r.status])}${r.signed_at ? `<div class="tiny muted">${wibDateTime(r.signed_at)}</div>` : r.sent_at ? `<div class="tiny muted">sent ${wibDateTime(r.sent_at)}</div>` : ''}</td>
        <td class="r nowrap">${r.status === 'draft' ? `<button class="btn sm" data-edit="${i}">Edit</button><button class="btn sm primary" data-send="${i}">Send</button>`
          : r.status === 'sent' ? `<button class="btn sm" data-copy="${i}">${icon('copy')}Link</button>` : ''}
          ${r.status === 'signed' ? `<button class="btn sm" data-pdf="${i}">${icon('file')}Signed copy</button>` : ''}
          ${['draft', 'sent'].includes(r.status) ? `<button class="btn sm danger" data-cancel="${i}" aria-label="Cancel">${icon('x')}</button>` : ''}</td></tr>`; }).join('')}</tbody></table>` : empty('No contract documents.');
    const on = (attr: string, fn: (r: Row, b: HTMLButtonElement) => void) => body.querySelectorAll<HTMLButtonElement>(`[data-${attr}]`).forEach((b) => b.addEventListener('click', () => fn(shown[Number(b.dataset[attr])], b)));
    on('edit', (r) => edit(r));
    on('send', (r, b) => run(b, () => rpc('send_contract_doc', { p_id: r.id }), 'Sent. The signing link is in the Outbox.', () => { badgesChanged(); load(); }));
    on('copy', (r) => copy(fullLink('#/sign?t=' + r.token)));
    on('cancel', async (r, b) => { if (confirm('Cancel this contract document? The link stops working.')) run(b, () => rpc('cancel_contract_doc', { p_id: r.id }), 'Cancelled.', load); });
    on('pdf', async (r) => {
      const p = r.pdf_path ?? r.upload_path;
      const urls = await signedUrls('documents', [p]);
      if (urls[p]) window.open(urls[p], '_blank', 'noopener'); else toast('File not found.', 'bad');
    });
  }
  async function edit(r: Row | null) {
    const [tpls, people] = await Promise.all([q<Row[]>(sb.from('contract_templates').select('id, name, active').order('name')), loadPeople()]);
    const d: Row = r?.data ?? {};
    const m = modal(r ? 'Edit contract document' : 'New contract document', `<form class="form">
      <div class="row2"><label>Template<select name="template" required>${tpls.filter((t) => t.active || t.id === r?.template_id).map((t) => `<option value="${t.id}" ${t.id === r?.template_id ? 'selected' : ''}>${esc(t.name)}</option>`).join('')}</select></label>
        <label>Fill from employee<select name="emp">${personOptions(people, r?.employee_id ?? '')}</select></label></div>
      <div class="grid2">${DOC_FIELDS.map(([k, l, t]) => `<label>${esc(l)}<input type="${t}" name="${k}" value="${esc(d[k] ?? '')}" ${k === 'full_name' || k === 'email' ? 'required' : ''}></label>`).join('')}</div>
      <p class="muted small">Dates and pay are printed as you type them (e.g. “1 January 2027”, “Rp 5.400.000”).</p>
      <div class="actions"><button type="button" class="btn" data-close>Cancel</button><button class="btn primary">Save draft</button></div></form>`, { wide: true });
    const form = m.el.querySelector('form')!;
    const empSel = form.elements.namedItem('emp') as HTMLSelectElement;
    empSel.addEventListener('change', async () => {
      if (!empSel.value) return;
      const [e] = await q<Row[]>(sb.from('employees').select('full_name, email, nik, address, position, ho_role, home_store_id, hire_date').eq('id', empSel.value));
      const [c] = await q<Row[]>(sb.from('contracts').select('start_date, end_date').eq('employee_id', empSel.value).eq('status', 'active').limit(1));
      const long = (x: string | null | undefined) => (x ? new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' }).format(new Date(x + 'T00:00:00Z')) : '');
      const set = (k: string, v: unknown) => { (form.elements.namedItem(k) as HTMLInputElement).value = String(v ?? ''); };
      set('full_name', e?.full_name); set('email', e?.email); set('nik', e?.nik); set('address', e?.address);
      set('position', e?.position === 'HO' ? e?.ho_role : `Barista (${e?.position})`);
      set('store', ctx.stores.find((s) => s.id === e?.home_store_id)?.name ?? 'Head office');
      set('start_date', long(c?.start_date ?? e?.hire_date)); set('end_date', long(c?.end_date));
    });
    form.addEventListener('submit', (ev) => {
      ev.preventDefault();
      const v = fd(form);
      const data = Object.fromEntries(DOC_FIELDS.map(([k]) => [k, v(k)]).filter(([, x]) => x !== null));
      run(form.querySelector('.primary'), () => rpc('save_contract_doc', { p_id: r?.id ?? null, p_template: v('template'), p_employee: v('emp'), p_data: data }),
        'Saved as draft.', () => { m.close(); load(); });
    });
  }
  f.addEventListener('change', show);
  el.querySelector('[data-new]')!.addEventListener('click', () => edit(null));
  el.querySelector('[data-xls]')!.addEventListener('click', () => exportExcel('contract-documents', 'Contracts', shown.map((r) => ({
    Number: r.number ?? '', Template: r.template_name, ...Object.fromEntries(DOC_FIELDS.filter(([k]) => k !== 'number').map(([k, l]) => [l, r.data?.[k] ?? ''])),
    Status: DOC_LABEL[r.status], Sent: wibDateTime(r.sent_at), Signed: wibDateTime(r.signed_at), 'Signed by': r.signer_name ?? '',
  }))));
  load();
}

function templates(el: HTMLElement, ctx: Ctx) {
  const can = isSetup(ctx);
  el.innerHTML = `<div class="toolbar"><span class="grow"></span>${can ? `<button class="btn sm primary" data-new>${icon('plus')}New template</button>` : ''}</div>
    <div class="card flush"><div class="tbl-wrap" data-body></div></div>
    <p class="muted small">Templates are HTML with placeholders: {{full_name}}, {{email}}, {{nik}}, {{address}}, {{position}}, {{store}}, {{start_date}}, {{end_date}}, {{salary}}, {{number}}, {{today}}. Numbers run PREFIX/0001/YEAR. ${can ? '' : 'Only admin and P&T can edit templates.'}</p>`;
  const body = el.querySelector<HTMLElement>('[data-body]')!;
  let rows: Row[] = [];
  async function load() {
    try {
      rows = await q<Row[]>(sb.from('contract_templates').select('*').order('name'));
      body.innerHTML = `<table class="tbl"><thead><tr><th>Name</th><th>Code</th><th>Number prefix</th><th class="r">Last number</th><th>Status</th><th></th></tr></thead><tbody>
        ${rows.map((r, i) => `<tr><td><b>${esc(r.name)}</b></td><td>${esc(r.code)}</td><td>${esc(r.number_prefix)}</td><td class="r">${r.last_number}</td>
          <td>${pill(r.active ? 'Active' : 'Expired', r.active ? 'In use' : 'Off')}</td><td class="r"><button class="btn sm" data-i="${i}">${can ? 'Edit' : 'View'}</button></td></tr>`).join('')}</tbody></table>`;
      body.querySelectorAll<HTMLElement>('[data-i]').forEach((b) => b.addEventListener('click', () => edit(rows[Number(b.dataset.i)])));
    } catch (e) { fail(body, e); }
  }
  function edit(r: Row | null) {
    const m = modal(r ? `Template · ${r.name}` : 'New template', `<form class="form">
      <div class="row2"><label>Name<input name="name" value="${esc(r?.name ?? '')}" required></label><label>Code<input name="code" value="${esc(r?.code ?? '')}" required ${r ? 'readonly' : ''}></label></div>
      <div class="row2"><label>Number prefix<input name="prefix" value="${esc(r?.number_prefix ?? '')}" required></label><label>Last number used<input type="number" min="0" name="last" value="${r?.last_number ?? 0}"></label></div>
      <label>Body (HTML)<textarea name="body" rows="14" class="mono">${esc(r?.body ?? '<h2>Title</h2>\n<p>This agreement is made on {{today}} between Arusta Development and {{full_name}}.</p>')}</textarea></label>
      <label class="chk"><input type="checkbox" name="active" ${r?.active === false ? '' : 'checked'}> In use</label>
      <details><summary>Preview</summary><article class="contract card" data-prev></article></details>
      <div class="actions"><button type="button" class="btn" data-close>Close</button>${can ? '<button class="btn primary">Save</button>' : ''}</div></form>`, { wide: true });
    const form = m.el.querySelector('form')!;
    const prev = () => { form.querySelector('[data-prev]')!.textContent = ''; form.querySelector('[data-prev]')!.insertAdjacentHTML('beforeend', stripUnsafe((form.elements.namedItem('body') as HTMLTextAreaElement).value)); };
    form.querySelector('details')!.addEventListener('toggle', prev);
    form.addEventListener('submit', (e) => {
      e.preventDefault();
      const v = fd(form);
      const row = { name: v('name'), code: v('code'), number_prefix: v('prefix'), last_number: Number(v('last') ?? 0), body: v('body') ?? '', active: (form.elements.namedItem('active') as HTMLInputElement).checked };
      run(form.querySelector('.primary'), () => q(r ? sb.from('contract_templates').update(row).eq('id', r.id) : sb.from('contract_templates').insert(row)), 'Saved.', () => { m.close(); load(); });
    });
  }
  el.querySelector('[data-new]')?.addEventListener('click', () => edit(null));
  load();
}
function stripUnsafe(html: string) {
  const doc = new DOMParser().parseFromString(`<div>${html}</div>`, 'text/html');
  doc.querySelectorAll('script, style, iframe, object, embed, link, meta').forEach((n) => n.remove());
  doc.querySelectorAll('*').forEach((n) => [...n.attributes].forEach((a) => { if (/^on/i.test(a.name) || /^\s*javascript:/i.test(a.value)) n.removeAttribute(a.name); }));
  return doc.body.firstElementChild!.innerHTML;
}

// ═════════════════════════════════════════════════════════════════════════
// Outbox: every message the system would email
// ═════════════════════════════════════════════════════════════════════════
const KIND_LABEL: Record<string, string> = { onboarding: 'Onboarding link', onboarding_fix: 'Onboarding: please fix', probation_objectives: 'Probation: set objectives',
  probation_final: 'Probation: final review', probation_360: 'Probation: new-joiner 360', contract_sign: 'Contract to sign' };

export const outboxPage: Page = {
  key: 'outbox', title: 'Outbox', icon: 'mail', section: SECTION,
  render(el, _ctx, params) {
    let tab = params.get('tab') || 'due';
    el.innerHTML = `<div class="tabs" data-tabs></div>
      <div class="note info">No email service is connected in this test build. Send each message yourself — email app, WhatsApp or copy — then mark it sent. Messages are timed for 08:00–20:00 WIB.</div>
      <div data-body class="outbox"></div>`;
    const body = el.querySelector<HTMLElement>('[data-body]')!;
    let rows: Row[] = [];
    tabs(el.querySelector('[data-tabs]')!, [['due', 'To send now'], ['later', 'Scheduled'], ['all', 'History']], tab, (k) => { tab = k; load(); });
    async function load() {
      setParams('outbox', { tab });
      body.innerHTML = empty('Loading…');
      try {
        const all = await rpc<Row[]>('outbox_list', { p_all: tab === 'all' });
        rows = all.filter((r) => tab === 'all' ? r.status !== 'queued' : tab === 'due' ? r.due : !r.due).sort((a, b) => tab === 'all' ? b.due_at.localeCompare(a.due_at) : a.due_at.localeCompare(b.due_at));
        body.innerHTML = rows.length ? rows.map((r, i) => {
          const link = r.link_path ? fullLink(r.link_path) : '';
          const text = `${r.body}${link ? `\n\n${link}` : ''}`;
          return `<div class="card ob"><div class="ob-h"><div><b>${esc(r.subject)}</b><div class="tiny muted">${esc(KIND_LABEL[r.kind] ?? r.kind)} · to ${esc(r.to_name ?? '')} &lt;${esc(r.to_email ?? '')}&gt;</div></div>
            <span class="tiny muted nowrap">${r.status === 'queued' ? (r.due ? 'due ' : 'sends ') + wibDateTime(r.due_at) : `${r.status} ${r.sent_at ? wibDateTime(r.sent_at) : ''}${r.sent_by_name ? ' by ' + esc(r.sent_by_name) : ''}`}</span></div>
            <pre class="ob-body">${esc(text)}</pre>
            ${r.status === 'queued' ? `<div class="actions"><a class="btn sm" href="mailto:${encodeURIComponent(r.to_email ?? '')}?subject=${encodeURIComponent(r.subject)}&body=${encodeURIComponent(text)}">${icon('mail')}Email app</a>
              <a class="btn sm" href="${wa(r.subject + '\n\n' + text)}" target="_blank" rel="noopener">${icon('phone')}WhatsApp</a>
              ${link ? `<button class="btn sm" data-copy="${i}">${icon('copy')}Copy link</button>` : ''}<span class="grow"></span>
              <button class="btn sm" data-cancel="${i}">Don’t send</button><button class="btn sm primary" data-sent="${i}">${icon('check')}Mark sent</button></div>` : ''}</div>`;
        }).join('') : `<div class="card">${empty(tab === 'due' ? 'Nothing to send right now.' : 'Nothing here.')}</div>`;
        body.querySelectorAll<HTMLButtonElement>('[data-copy]').forEach((b) => b.addEventListener('click', () => copy(fullLink(rows[Number(b.dataset.copy)].link_path))));
        body.querySelectorAll<HTMLButtonElement>('[data-sent]').forEach((b) => b.addEventListener('click', () => run(b, () => rpc('outbox_mark', { p_id: rows[Number(b.dataset.sent)].id, p_status: 'sent' }), 'Marked sent.', () => { badgesChanged(); load(); })));
        body.querySelectorAll<HTMLButtonElement>('[data-cancel]').forEach((b) => b.addEventListener('click', () => run(b, () => rpc('outbox_mark', { p_id: rows[Number(b.dataset.cancel)].id, p_status: 'cancelled' }), 'Removed.', () => { badgesChanged(); load(); })));
      } catch (e) { fail(body, e); }
    }
    load();
  },
};
