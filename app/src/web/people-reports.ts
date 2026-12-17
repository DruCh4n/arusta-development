// Phase 4a employee reports: Service Record, Training & Certificates, Birthdays, Barista Emails,
// Headcount & Turnover, Data Completeness. Plus the shared bulk import.
import { sb, q, rpc, wibDate, addDays, signedUrls, type Row } from '../supa';
import { esc, icon, pill, toast, fail, empty, modal, busy, exportExcel, parseCsv, ymd, span } from '../ui';
import { setParams, type Page } from './pages';
import { tabs } from './scheduling';
import { loadPeople, personOptions } from './people';

// ── Bulk import (statutory numbers, service dates) ──────────────────────
export function bulkImport(title: string, columns: string, onDone: () => void) {
  const m = modal(title, `<div class="form">
    <p class="small">A CSV file with an <code>email</code> column plus any of: <code>${esc(columns)}</code>. Dates as YYYY-MM-DD. Empty cells are skipped, so you can fill only what you have.</p>
    <div class="file-pick"><label class="btn">${icon('download')}Choose CSV<input type="file" accept=".csv,text/csv" data-csv></label><span class="small muted" data-st></span></div>
    <div data-res></div></div>`, { wide: true });
  m.el.querySelector<HTMLInputElement>('[data-csv]')!.addEventListener('change', async (e) => {
    const file = (e.target as HTMLInputElement).files?.[0];
    if (!file) return;
    const st = m.el.querySelector<HTMLElement>('[data-st]')!;
    try {
      const rows = parseCsv(await file.text());
      if (!rows.length || !('email' in rows[0])) throw new Error('The first row must be the column names, including email.');
      st.textContent = `Importing ${rows.length} rows…`;
      const [res] = await rpc<Row[]>('bulk_update_employees', { p_rows: rows });
      st.textContent = '';
      m.el.querySelector('[data-res]')!.innerHTML = `<div class="note ok">${res.updated} people updated.</div>${res.unknown?.length ? `<div class="note warn">Not found (check the email): ${esc(res.unknown.join(', '))}</div>` : ''}`;
      onDone();
    } catch (err) { st.textContent = ''; toast((err as Error).message, 'bad'); }
  });
}

// ── Service record ──────────────────────────────────────────────────────
export const serviceRecordPage: Page = {
  key: 'service-record', title: 'Service Record', icon: 'history', section: 'Employees',
  render(el, ctx) {
    el.innerHTML = `<div class="toolbar"><input type="search" class="sel" placeholder="Search name" data-q><select class="sel" data-k><option value="">Baristas & HO</option><option value="barista">Baristas</option><option value="ho">Head office</option></select>
      <span class="grow"></span><button class="btn sm" data-xls>${icon('download')}Excel</button>${['admin', 'pt'].includes(ctx.me.people_role) ? `<button class="btn sm" data-bulk>${icon('file')}Bulk upload dates</button>` : ''}</div>
      <div class="card flush"><div class="tbl-wrap" data-body></div></div>
      <p class="muted small">Length of service counts from the hire date and never resets. Time in position restarts at every promotion or permanent move to another store.</p>`;
    const body = el.querySelector<HTMLElement>('[data-body]')!;
    const qEl = el.querySelector<HTMLInputElement>('[data-q]')!, kEl = el.querySelector<HTMLSelectElement>('[data-k]')!;
    let rows: Row[] = [];
    const shown = () => rows.filter((r) => (!kEl.value || r.kind === kEl.value) && (!qEl.value || r.full_name.toLowerCase().includes(qEl.value.toLowerCase())));
    async function load() {
      body.innerHTML = empty('Loading…');
      try { rows = await rpc<Row[]>('service_record'); draw(); } catch (e) { fail(body, e); }
    }
    function draw() {
      const list = shown();
      body.innerHTML = list.length ? `<table class="tbl"><thead><tr><th>Person</th><th>Position</th><th>Store</th><th>Hired</th><th class="r">Service</th><th>In position since</th><th class="r">Time in position</th><th>Last change</th></tr></thead><tbody>
        ${list.map((r) => `<tr><td><b>${esc(r.full_name)}</b></td><td>${esc(r.emp_position)}${r.ho_role ? `<div class="tiny muted">${esc(r.ho_role)}</div>` : ''}</td><td>${esc(r.store_name ?? 'Head office')}</td>
          <td class="nowrap">${r.hire_date ? ymd(r.hire_date) : `<a href="#/employees?edit=${r.employee_id}" class="pill warn">Missing</a>`}</td><td class="r"><b>${span(r.tenure_days)}</b></td>
          <td class="nowrap">${ymd(r.position_since)}</td><td class="r">${span(r.position_days)}</td><td class="small muted">${esc(r.last_change)}</td></tr>`).join('')}</tbody></table>`
        : empty('Nobody matches.');
    }
    qEl.addEventListener('input', draw);
    kEl.addEventListener('change', draw);
    el.querySelector('[data-bulk]')?.addEventListener('click', () => bulkImport('Bulk upload service dates', 'hire_date, first_work_day', load));
    el.querySelector('[data-xls]')!.addEventListener('click', () => exportExcel('service_record', 'Service record', shown().map((r) => ({
      Name: r.full_name, Position: r.emp_position, 'HO role': r.ho_role ?? '', Store: r.store_name ?? 'Head office', 'Hire date': r.hire_date ?? '',
      'Service (days)': r.tenure_days ?? '', Service: span(r.tenure_days), 'In position since': r.position_since ?? '', 'Time in position': span(r.position_days), 'Last change': r.last_change,
    }))));
    load();
  },
};

// ── Training & certificates ─────────────────────────────────────────────
export const certificatesPage: Page = {
  key: 'certificates', title: 'Training & Certificates', icon: 'award', section: 'Employees',
  render(el, ctx) {
    let tab = 'expiring';
    el.innerHTML = `<div class="tabs" data-tabs></div>
      <div class="toolbar"><input type="search" class="sel" placeholder="Search name or certificate" data-q><span class="grow"></span><button class="btn sm" data-xls>${icon('download')}Excel</button><button class="btn sm primary" data-new>${icon('plus')}Add certificate</button></div>
      <div class="card flush"><div class="tbl-wrap" data-body></div></div>
      <p class="muted small">Certificates expiring in the next 30 days (or already expired) show here and on Today.</p>`;
    const body = el.querySelector<HTMLElement>('[data-body]')!;
    const qEl = el.querySelector<HTMLInputElement>('[data-q]')!;
    let rows: Row[] = [];
    const today = wibDate(), soon = addDays(today, 30);
    const state = (r: Row) => !r.expires_on ? 'none' : r.expires_on < today ? 'expired' : r.expires_on <= soon ? 'soon' : 'ok';
    const shown = () => rows.filter((r) => (tab === 'all' || ['expired', 'soon'].includes(state(r))) && r.employees?.active
      && (!qEl.value || `${r.employees?.full_name} ${r.name}`.toLowerCase().includes(qEl.value.toLowerCase())));
    tabs(el.querySelector('[data-tabs]')!, [['expiring', 'Expiring / expired'], ['all', 'All certificates']], tab, (k) => { tab = k; draw(); });
    async function load() {
      body.innerHTML = empty('Loading…');
      try { rows = await q<Row[]>(sb.from('certificates').select('*, employees(full_name, position, active)').order('expires_on', { nullsFirst: false })); draw(); }
      catch (e) { fail(body, e); }
    }
    async function draw() {
      const list = shown();
      const urls = await signedUrls('documents', list.map((r) => r.path));
      body.innerHTML = list.length ? `<table class="tbl"><thead><tr><th>Person</th><th>Certificate</th><th>Issuer</th><th>Issued</th><th>Expires</th><th>File</th><th></th></tr></thead><tbody>
        ${list.map((r) => { const s = state(r); return `<tr><td><b>${esc(r.employees?.full_name)}</b></td><td>${esc(r.name)}</td><td class="small">${esc(r.issuer ?? '')}</td>
          <td class="nowrap">${ymd(r.issued_on)}</td><td class="nowrap">${r.expires_on ? ymd(r.expires_on) : 'No expiry'} ${s === 'expired' ? pill('Overdue', 'Expired') : s === 'soon' ? pill('Due', 'Expiring') : ''}</td>
          <td>${r.path && urls[r.path] ? `<a href="${urls[r.path]}" target="_blank" rel="noopener">${icon('file')}View</a>` : ''}</td>
          <td class="r nowrap"><button class="btn sm" data-ed="${r.id}">Edit</button></td></tr>`; }).join('')}</tbody></table>`
        : empty(tab === 'expiring' ? 'Nothing expiring in the next 30 days.' : 'No certificates yet.');
      body.querySelectorAll<HTMLButtonElement>('[data-ed]').forEach((b) => b.addEventListener('click', () => edit(rows.find((r) => r.id === b.dataset.ed))));
    }
    async function edit(c?: Row) {
      const people = await loadPeople();
      const m = modal(c ? 'Edit certificate' : 'Add certificate', `<form class="form">
        <label>Person<select name="emp" required ${c ? 'disabled' : ''}>${personOptions(people, c?.employee_id)}</select></label>
        <div class="row2"><label>Certificate<input name="name" value="${esc(c?.name ?? '')}" required placeholder="e.g. Food handling"></label><label>Issuer<input name="issuer" value="${esc(c?.issuer ?? '')}"></label></div>
        <div class="row2"><label>Issued on<input type="date" name="issued" value="${c?.issued_on ?? ''}"></label><label>Expires on<input type="date" name="exp" value="${c?.expires_on ?? ''}"></label></div>
        <label>File (optional, image or PDF)<input type="file" name="file" accept="image/*,application/pdf"></label>
        <div class="actions">${c ? '<button type="button" class="btn danger" data-del>Delete</button>' : ''}<span class="grow"></span><button type="button" class="btn" data-close>Cancel</button><button class="btn primary">Save</button></div></form>`);
      const form = m.el.querySelector('form')!;
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        const f = new FormData(form);
        const v = (k: string) => String(f.get(k) ?? '').trim() || null;
        const btn = form.querySelector<HTMLButtonElement>('.primary');
        busy(btn, true);
        try {
          let path = c?.path ?? null;
          const file = f.get('file') as File | null;
          if (file && file.size) {
            path = `${ctx.me.user_id}/certificates/${Date.now()}-${file.name.replace(/[^\w.-]+/g, '_')}`;
            const { error } = await sb.storage.from('documents').upload(path, file, { contentType: file.type });
            if (error) throw new Error(error.message);
          }
          const row = { name: v('name'), issuer: v('issuer'), issued_on: v('issued'), expires_on: v('exp'), path };
          if (c) await q(sb.from('certificates').update(row).eq('id', c.id));
          else await q(sb.from('certificates').insert({ ...row, employee_id: v('emp') }));
          toast('Saved.');
          m.close();
          load();
        } catch (err) { toast((err as Error).message, 'bad'); busy(btn, false); }
      });
      m.el.querySelector('[data-del]')?.addEventListener('click', async () => {
        if (!confirm('Delete this certificate?')) return;
        try { await q(sb.from('certificates').delete().eq('id', c!.id)); toast('Deleted.'); m.close(); load(); } catch (err) { toast((err as Error).message, 'bad'); }
      });
    }
    qEl.addEventListener('input', draw);
    el.querySelector('[data-new]')!.addEventListener('click', () => edit());
    el.querySelector('[data-xls]')!.addEventListener('click', () => exportExcel('certificates', 'Certificates', shown().map((r) => ({
      Name: r.employees?.full_name, Certificate: r.name, Issuer: r.issuer ?? '', Issued: r.issued_on ?? '', Expires: r.expires_on ?? '',
      State: { expired: 'Expired', soon: 'Expiring', ok: 'Valid', none: 'No expiry' }[state(r)],
    }))));
    load();
  },
};

// ── Birthdays ───────────────────────────────────────────────────────────
function nextBirthday(birth: string, today: string): { date: string; days: number; age: number } {
  const y = Number(today.slice(0, 4));
  let d = `${y}${birth.slice(4)}`;
  if (birth.slice(5) === '02-29' && !(y % 4 === 0 && (y % 100 !== 0 || y % 400 === 0))) d = `${y}-03-01`;
  if (d < today) d = `${y + 1}${birth.slice(4)}`;
  const days = Math.round((Date.parse(d) - Date.parse(today)) / 86_400_000);
  return { date: d, days, age: Number(d.slice(0, 4)) - Number(birth.slice(0, 4)) };
}

export const birthdaysPage: Page = {
  key: 'birthdays', title: 'Birthdays', icon: 'cake', section: 'Employees',
  async render(el) {
    el.innerHTML = empty('Loading…');
    try {
      const today = wibDate();
      const all = await q<Row[]>(sb.from('employees').select('id, full_name, ho_role, birth_date, department_id, departments!employees_department_id_fkey(name)').eq('kind', 'ho').eq('active', true).eq('is_test', false));
      const missing = all.filter((e) => !e.birth_date);
      const list: Row[] = all.filter((e) => e.birth_date).map((e) => ({ ...e, ...nextBirthday(e.birth_date, today) } as Row)).sort((a, b) => a.days - b.days);
      // "This week": Monday to Sunday of the current WIB week.
      const dow = (new Date(today + 'T00:00:00Z').getUTCDay() + 6) % 7;
      const weekEnd = addDays(today, 6 - dow);
      const week = list.filter((e) => e.date <= weekEnd);
      const rest = list.filter((e) => e.date > weekEnd);
      const row = (e: Row) => `<tr><td><b>${esc(e.full_name)}</b><div class="tiny muted">${esc(e.ho_role ?? '')}${e.departments?.name ? ' · ' + esc(e.departments.name) : ''}</div></td>
        <td class="nowrap">${ymd(e.date).replace(/ \d{4}$/, '')}</td><td>${e.days === 0 ? pill('approved', 'Today 🎂') : e.days === 1 ? 'Tomorrow' : `in ${e.days} days`}</td><td class="r">turns ${e.age}</td></tr>`;
      el.innerHTML = `<div class="toolbar"><span class="muted small">Head-office birthdays, this week first.</span><span class="grow"></span><button class="btn sm" data-xls>${icon('download')}Excel</button></div>
        <div class="card"><h2>This week</h2>${week.length ? `<table class="tbl compact"><tbody>${week.map(row).join('')}</tbody></table>` : empty('No birthdays this week.')}</div>
        <div class="card"><h2>Coming up</h2>${rest.length ? `<table class="tbl compact"><tbody>${rest.map(row).join('')}</tbody></table>` : empty('Nothing else on record.')}</div>
        ${missing.length ? `<p class="muted small">No birth date yet: ${missing.map((e) => `<a href="#/employees?edit=${e.id}">${esc(e.full_name)}</a>`).join(', ')}.</p>` : ''}
        <p class="muted small">The automatic post to a group chat (Lark in the original) is not part of this test build.</p>`;
      el.querySelector('[data-xls]')!.addEventListener('click', () => exportExcel('birthdays', 'Birthdays', list.map((e) => ({
        Name: e.full_name, Role: e.ho_role ?? '', Birthday: e.date.slice(5), 'Next birthday': e.date, 'Turns': e.age,
      }))));
    } catch (e) { fail(el, e); }
  },
};

// ── Barista emails ──────────────────────────────────────────────────────
export const baristaEmailsPage: Page = {
  key: 'barista-emails', title: 'Barista Emails', icon: 'mail', section: 'Employees',
  async render(el) {
    el.innerHTML = empty('Loading…');
    try {
      const rows = await rpc<Row[]>('barista_emails');
      const LOGIN: Record<string, string> = { yes: 'Yes', off: 'Switched off', none: 'No login' };
      const noLogin = rows.filter((r) => r.login_state !== 'yes').length;
      el.innerHTML = `<div class="toolbar"><span class="small"><b>${rows.length}</b> active baristas · <b class="${noLogin ? 'warn-t' : ''}">${noLogin}</b> without a working login</span><span class="grow"></span><button class="btn sm" data-xls>${icon('download')}Excel</button></div>
        <div class="card flush"><div class="tbl-wrap">${rows.length ? `<table class="tbl"><thead><tr><th>Name</th><th>Email</th><th>Position</th><th>Store</th><th>Login with this email</th></tr></thead><tbody>
        ${rows.map((r) => `<tr><td><b>${esc(r.full_name)}</b></td><td>${esc(r.email)}</td><td>${esc(r.emp_position)}</td><td>${esc(r.store_name ?? '')}</td>
          <td>${pill(r.login_state === 'yes' ? 'approved' : r.login_state === 'off' ? 'withdrawn' : 'rejected', LOGIN[r.login_state])}</td></tr>`).join('')}</tbody></table>` : empty('No active baristas.')}</div></div>
        <p class="muted small">A person is linked to their login by email, so the two must match exactly.</p>`;
      el.querySelector('[data-xls]')!.addEventListener('click', () => exportExcel('barista_emails', 'Barista emails', rows.map((r) => ({
        Name: r.full_name, Email: r.email, Position: r.emp_position, Store: r.store_name ?? '', Login: LOGIN[r.login_state],
      }))));
    } catch (e) { fail(el, e); }
  },
};

// ── Headcount & turnover ────────────────────────────────────────────────
export const headcountPage: Page = {
  key: 'headcount', title: 'Headcount & Turnover', icon: 'trend', section: 'Employees',
  async render(el) {
    el.innerHTML = empty('Loading…');
    try {
      const rows = await rpc<Row[]>('headcount_monthly', { p_months: 12 });
      const last = rows[rows.length - 1] ?? {};
      const joiners = rows.reduce((a, r) => a + r.joiners, 0), leavers = rows.reduce((a, r) => a + r.leavers, 0);
      const avg = rows.reduce((a, r) => a + r.headcount, 0) / Math.max(rows.length, 1);
      const turnover = avg ? Math.round((1000 * leavers) / avg) / 10 : 0;
      const mLabel = (d: string) => new Intl.DateTimeFormat('en-GB', { month: 'short', year: '2-digit', timeZone: 'UTC' }).format(new Date(d + 'T00:00:00Z'));
      // One series (headcount at month end): bars on one axis, value on hover.
      const W = 720, H = 220, L = 34, B = 24, T = 10;
      const max = Math.max(5, ...rows.map((r) => r.headcount));
      const step = Math.ceil(max / 4);
      const top = step * 4;
      const bw = (W - L) / rows.length;
      const y = (v: number) => T + (H - T - B) * (1 - v / top);
      const svg = `<svg class="rchart" viewBox="0 0 ${W} ${H}" role="img" aria-label="Headcount at each month end">
        ${[0, 1, 2, 3, 4].map((i) => `<line class="g" x1="${L}" x2="${W}" y1="${y(i * step)}" y2="${y(i * step)}"/><text class="ax" x="${L - 6}" y="${y(i * step) + 4}" text-anchor="end">${i * step}</text>`).join('')}
        ${rows.map((r, i) => `<g class="hit"><title>${mLabel(r.month)}: ${r.headcount} people (${r.baristas} baristas, ${r.ho} HO) · ${r.joiners} joined, ${r.leavers} left</title>
          <rect class="hov" x="${L + i * bw}" y="${T}" width="${bw}" height="${H - T - B}"/>
          <rect class="bar" x="${L + i * bw + bw * 0.2}" y="${y(r.headcount)}" width="${bw * 0.6}" height="${Math.max(0, y(0) - y(r.headcount))}" rx="2"/>
          <text class="ax" x="${L + i * bw + bw / 2}" y="${H - 6}" text-anchor="middle">${mLabel(r.month)}</text></g>`).join('')}
      </svg>`;
      el.innerHTML = `<div class="kpis four"><div class="kpi"><span>Headcount now</span><b>${last.headcount ?? 0}</b></div><div class="kpi"><span>Joined (12 months)</span><b>${joiners}</b></div>
        <div class="kpi"><span>Left (12 months)</span><b>${leavers}</b></div><div class="kpi"><span>Turnover (12 months)</span><b>${turnover}%</b></div></div>
        <div class="card"><div class="chart-h"><h2>Headcount at month end</h2><span class="muted small">Test people excluded · hover a bar for details</span></div>${svg}</div>
        <div class="card flush"><div class="toolbar pad"><b>By month</b><span class="grow"></span><button class="btn sm" data-xls>${icon('download')}Excel</button></div><div class="tbl-wrap"><table class="tbl"><thead><tr><th>Month</th><th class="r">Headcount</th><th class="r">Baristas</th><th class="r">HO</th><th class="r">Joined</th><th class="r">Left</th><th class="r">Turnover</th></tr></thead><tbody>
          ${[...rows].reverse().map((r) => `<tr><td>${mLabel(r.month)}</td><td class="r"><b>${r.headcount}</b></td><td class="r">${r.baristas}</td><td class="r">${r.ho}</td><td class="r">${r.joiners}</td><td class="r">${r.leavers}</td><td class="r">${r.turnover_pct ?? 0}%</td></tr>`).join('')}</tbody></table></div></div>
        <p class="muted small">Headcount counts people hired on or before the month end who had not left yet. Turnover = leavers ÷ average headcount (start and end of the month). Uses hire dates and last working days, so missing hire dates are left out.</p>`;
      el.querySelector('[data-xls]')!.addEventListener('click', () => exportExcel('headcount', 'Headcount', rows.map((r) => ({
        Month: r.month.slice(0, 7), Headcount: r.headcount, Baristas: r.baristas, HO: r.ho, Joined: r.joiners, Left: r.leavers, 'Turnover %': r.turnover_pct ?? 0,
      }))));
    } catch (e) { fail(el, e); }
  },
};

// ── Data completeness ───────────────────────────────────────────────────
const FIX: Record<string, (id: string) => string> = { Contract: (id) => `#/contracts?emp=${id}` };
const fixLink = (field: string, id: string) => (FIX[field] ? FIX[field](id) : `#/employees?edit=${id}`);
const meter = (pct: number) => `<span class="meter" title="${pct}%"><i style="width:${pct}%"></i></span> <b>${pct}%</b>`;

export const completenessPage: Page = {
  key: 'completeness', title: 'Data Completeness', icon: 'gauge', section: 'Employees',
  render(el, _ctx, params) {
    let tab = params.get('tab') || 'store';
    el.innerHTML = `<div class="tabs" data-tabs></div><div class="toolbar"><span class="muted small" data-sum></span><span class="grow"></span><button class="btn sm" data-xls>${icon('download')}Excel</button></div>
      <div class="card flush"><div class="tbl-wrap" data-body></div></div>
      <p class="muted small">Tenure, contract reminders, leave and payroll depend on these fields. Click a missing item to go where it is filled. Staff can fill their own data and documents in My Data on the phone.</p>`;
    const body = el.querySelector<HTMLElement>('[data-body]')!;
    let rows: Row[] = [];
    const pct = (list: Row[]) => Math.round((100 * list.reduce((a, r) => a + r.filled, 0)) / Math.max(1, list.reduce((a, r) => a + r.total, 0)));
    tabs(el.querySelector('[data-tabs]')!, [['store', 'By store'], ['am', 'By area manager'], ['people', 'People']], tab, (k) => { tab = k; setParams('completeness', { tab }); draw(); });
    async function load() {
      body.innerHTML = empty('Loading…');
      try { rows = await rpc<Row[]>('data_completeness'); draw(); } catch (e) { fail(body, e); }
    }
    function group(key: (r: Row) => string) {
      const m = new Map<string, Row[]>();
      for (const r of rows) m.set(key(r), [...(m.get(key(r)) ?? []), r]);
      return [...m.entries()].map(([name, list]) => ({ name, list, pct: pct(list) })).sort((a, b) => a.pct - b.pct);
    }
    function draw() {
      el.querySelector('[data-sum]')!.textContent = `${rows.length} people · ${pct(rows)}% complete overall`;
      if (tab === 'people') {
        const list = [...rows].sort((a, b) => a.filled / a.total - b.filled / b.total);
        body.innerHTML = list.length ? `<table class="tbl"><thead><tr><th>Person</th><th>Store</th><th>Complete</th><th>Missing</th></tr></thead><tbody>
          ${list.map((r) => `<tr><td><b>${esc(r.full_name)}</b></td><td>${esc(r.store_name ?? 'Head office')}</td><td class="nowrap">${meter(Math.round((100 * r.filled) / r.total))}</td>
            <td>${r.missing?.length ? r.missing.map((f: string) => `<a class="chip" href="${fixLink(f, r.employee_id)}">${esc(f)}</a>`).join(' ') : pill('approved', 'Complete')}</td></tr>`).join('')}</tbody></table>`
          : empty('Nobody here.');
        return;
      }
      const groups = group((r) => (tab === 'store' ? r.store_name ?? 'Head office' : r.am_names ?? (r.kind === 'ho' ? 'Head office (no AM)' : 'No area manager')));
      body.innerHTML = groups.length ? `<table class="tbl"><thead><tr><th>${tab === 'store' ? 'Store' : 'Area manager'}</th><th class="r">People</th><th>Complete</th><th>Most often missing</th></tr></thead><tbody>
        ${groups.map((g) => {
          const counts = new Map<string, number>();
          g.list.forEach((r) => (r.missing ?? []).forEach((f: string) => counts.set(f, (counts.get(f) ?? 0) + 1)));
          const top = [...counts.entries()].sort((a, b) => b[1] - a[1]).slice(0, 4);
          return `<tr><td><b>${esc(g.name)}</b></td><td class="r">${g.list.length}</td><td class="nowrap">${meter(g.pct)}</td>
            <td class="small">${top.map(([f, n]) => `${esc(f)} <span class="muted">(${n})</span>`).join(' · ') || pill('approved', 'Complete')}</td></tr>`;
        }).join('')}</tbody></table>` : empty('Nobody here.');
    }
    el.querySelector('[data-xls]')!.addEventListener('click', () => exportExcel('data_completeness', 'Completeness', rows.map((r) => ({
      Name: r.full_name, Store: r.store_name ?? 'Head office', 'Area manager': r.am_names ?? '', 'Complete %': Math.round((100 * r.filled) / r.total), Missing: (r.missing ?? []).join(', '),
    }))));
    load();
  },
};
