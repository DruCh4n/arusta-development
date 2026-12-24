import { sb, q, rpc, wibDateTime, dayLabel, signedUrls, type Row } from '../supa';
import { esc, icon, modal, toast, fail, empty, exportExcel, busy } from '../ui';
import { bulkImport } from './people-reports';
import { FIELD_LABEL } from './people';

const DOC_KINDS = ['KTP', 'KK', 'NPWP card', 'BPJS card', 'Bank book', 'Diploma', 'Health certificate', 'Other'];
import { roleNameOf } from './roles';
import { WEB_PAGES, areaOf, type Page } from './pages';

const POSITIONS = ['Captain', 'FT', 'JB', 'PT', 'Intern', 'HO'];
const ROLES = ['admin', 'pt', 'ops_head', 'am', 'store_device', 'staff'];

// ── Employees ───────────────────────────────────────────────────────────
export const employeesPage: Page = {
  key: 'employees', title: 'Employees', icon: 'users', section: 'Setup',
  render(el, ctx, params) {
    const f = { search: '', store: '', kind: '' };
    el.innerHTML = `<form class="toolbar wrap" data-f><input type="search" name="search" class="sel" placeholder="Search name or email">
      <select name="kind" class="sel"><option value="">Baristas & HO</option><option value="barista">Baristas</option><option value="ho">Head office</option></select>
      <select name="store" class="sel"><option value="">All stores</option>${ctx.stores.map((s) => `<option value="${s.id}">${esc(s.name)}</option>`).join('')}</select>
      <span class="grow"></span><button type="button" class="btn sm" data-xls>${icon('download')}Excel</button><button type="button" class="btn sm" data-bulk>${icon('file')}Bulk import numbers</button><button type="button" class="btn sm primary" data-new>${icon('plus')}Add employee</button></form>
      <div class="card flush"><div class="tbl-wrap" data-list></div></div>`;
    const list = el.querySelector<HTMLElement>('[data-list]')!;
    let emps: Row[] = [];
    let logins: Row[] = [];
    const storeName = (id: string | null) => ctx.stores.find((s) => s.id === id)?.name ?? '';
    const shown = () => emps.filter((e) => (!f.kind || e.kind === f.kind) && (!f.store || e.home_store_id === f.store)
      && (!f.search || `${e.full_name} ${e.email}`.toLowerCase().includes(f.search.toLowerCase())));

    async function load() {
      try {
        [emps, logins] = await Promise.all([
          q<Row[]>(sb.from('employees').select('*').order('full_name')),
          q<Row[]>(sb.from('user_profiles').select('email, active, people_role')),
        ]);
        draw();
        const want = params.get('edit');
        if (want && emps.some((x) => x.id === want)) { params.delete('edit'); edit(want); }
      } catch (e) { fail(list, e); }
    }
    function draw() {
      const rows = shown();
      list.innerHTML = rows.length ? `<table class="tbl"><thead><tr><th>Name</th><th>Email</th><th>Position</th><th>Home store</th><th>Hired</th><th>Last day</th><th>Login</th><th></th></tr></thead><tbody>
        ${rows.map((e) => {
          const l = logins.find((x) => x.email === e.email);
          return `<tr class="${e.active ? '' : 'dim'}"><td><b>${esc(e.full_name)}</b>${e.is_test ? ' <span class="pill warn">Test</span>' : ''}</td><td class="small">${esc(e.email)}</td>
            <td>${esc(e.position)}${e.ho_role ? `<div class="tiny muted">${esc(e.ho_role)}</div>` : ''}</td><td>${esc(storeName(e.home_store_id) || (e.kind === 'ho' ? 'Head office' : '—'))}</td>
            <td class="nowrap">${e.hire_date ? esc(dayLabel(e.hire_date, { day: 'numeric', month: 'short', year: 'numeric' })) : '—'}</td>
            <td class="nowrap">${e.last_work_day ? esc(dayLabel(e.last_work_day, { day: 'numeric', month: 'short', year: 'numeric' })) : ''}</td>
            <td>${l ? (l.active ? `<span class="pill ok">${esc(roleNameOf(l.people_role))}</span>` : '<span class="pill muted">Off</span>') : '<span class="pill muted">None</span>'}</td>
            <td class="r"><button class="btn sm" data-id="${e.id}">Edit</button></td></tr>`;
        }).join('')}</tbody></table>` : empty('No employees match.');
      list.querySelectorAll<HTMLButtonElement>('[data-id]').forEach((b) => b.addEventListener('click', () => edit(b.dataset.id!)));
    }

    async function edit(id?: string) {
      const e = emps.find((x) => x.id === id);
      const [hist, deps, docs] = await Promise.all([
        e ? q<Row[]>(sb.from('position_history').select('*').eq('employee_id', e.id).order('from_date', { ascending: false })) : Promise.resolve([] as Row[]),
        q<Row[]>(sb.from('departments').select('id, name').order('name')),
        e ? q<Row[]>(sb.from('employee_documents').select('*').eq('employee_id', e.id).order('uploaded_at', { ascending: false })) : Promise.resolve([] as Row[]),
      ]);
      const docUrls = await signedUrls('documents', docs.map((d) => d.path));
      const latest = DOC_KINDS.map((k) => docs.find((d) => d.kind === k)).filter(Boolean) as Row[];
      const fld = (k: string, type = 'text') => `<label>${esc(FIELD_LABEL[k])}<input ${type === 'date' ? 'type="date"' : ''} name="${k}" value="${esc(e?.[k] ?? '')}"></label>`;
      const m = modal(e ? e.full_name : 'Add employee', `<form class="form">
        <div class="row2"><label>Full name<input name="full_name" value="${esc(e?.full_name ?? '')}" required></label>
          <label>Email (= login email)<input type="email" name="email" value="${esc(e?.email ?? '')}" required></label></div>
        <div class="row3"><label>Type<select name="kind"><option value="barista" ${e?.kind === 'barista' ? 'selected' : ''}>Barista</option><option value="ho" ${e?.kind === 'ho' ? 'selected' : ''}>Head office</option></select></label>
          <label>Position<select name="position">${POSITIONS.map((p) => `<option ${e?.position === p ? 'selected' : ''}>${p}</option>`).join('')}</select></label>
          <label>HO role<input name="ho_role" value="${esc(e?.ho_role ?? '')}" placeholder="Only for head office"></label></div>
        <div class="row3"><label>Home store<select name="home_store_id"><option value="">—</option>${ctx.stores.map((s) => `<option value="${s.id}" ${e?.home_store_id === s.id ? 'selected' : ''}>${esc(s.name)}</option>`).join('')}</select></label>
          <label>Phone<input name="phone" value="${esc(e?.phone ?? '')}"></label>
          <label class="chk"><input type="checkbox" name="is_test" ${e?.is_test ? 'checked' : ''}> Test person</label></div>
        <div class="row3"><label>Department<select name="department_id"><option value="">—</option>${deps.map((d) => `<option value="${d.id}" ${e?.department_id === d.id ? 'selected' : ''}>${esc(d.name)}</option>`).join('')}</select></label></div>
        <div class="row3"><label>Hire date<input type="date" name="hire_date" value="${e?.hire_date ?? ''}"></label>
          <label>First working day<input type="date" name="first_work_day" value="${e?.first_work_day ?? ''}"></label>
          <label>Last working day<input type="date" name="last_work_day" value="${e?.last_work_day ?? ''}"></label></div>
        <p class="muted small">Setting a last working day starts offboarding. To change a position with approval and a start date, use Promotions.</p>
        <h4>Personal & statutory</h4>
        <div class="row3">${fld('birth_date', 'date')}${fld('nik')}${fld('npwp')}</div>
        <div class="row3">${fld('bpjs_kes')}${fld('bpjs_tk')}${fld('bank_name')}</div>
        <div class="row3">${fld('bank_account')}${fld('emergency_name')}${fld('emergency_phone')}</div>
        <label>Address<textarea name="address" rows="2">${esc(e?.address ?? '')}</textarea></label>
        ${e ? `<h4>Documents</h4>${latest.length ? `<ul class="small doc-list">${latest.map((d) => `<li><b>${esc(d.kind)}</b> · ${docUrls[d.path] ? `<a href="${docUrls[d.path]}" target="_blank" rel="noopener">View</a>` : 'file'} <span class="muted">${esc(wibDateTime(d.uploaded_at))}</span></li>`).join('')}</ul>` : '<p class="muted small">No documents yet.</p>'}
          <div class="row3 doc-up"><label>Type<select data-dk>${DOC_KINDS.map((k) => `<option>${k}</option>`).join('')}</select></label><label>File<input type="file" data-df accept="image/*,application/pdf"></label><button type="button" class="btn" data-du>${icon('plus')}Upload</button></div>` : ''}
        ${hist.length ? `<h4>Position history</h4><ul class="small">${hist.map((h) => `<li>${esc(h.position)}${h.ho_role ? ' · ' + esc(h.ho_role) : ''}: ${esc(h.from_date)} → ${esc(h.to_date ?? 'now')}</li>`).join('')}</ul>` : ''}
        <div class="actions"><button type="button" class="btn" data-close>Cancel</button><button class="btn primary">Save</button></div></form>`, { wide: true });
      const form = m.el.querySelector('form')!;
      m.el.querySelector<HTMLButtonElement>('[data-du]')?.addEventListener('click', async (ev) => {
        const file = m.el.querySelector<HTMLInputElement>('[data-df]')!.files?.[0];
        if (!file) return toast('Choose a file first.', 'bad');
        const btn = ev.currentTarget as HTMLButtonElement;
        busy(btn, true);
        try {
          const path = `${ctx.me.user_id}/employees/${Date.now()}-${file.name.replace(/[^\w.-]+/g, '_')}`;
          const up = await sb.storage.from('documents').upload(path, file, { contentType: file.type });
          if (up.error) throw new Error(up.error.message);
          await q(sb.from('employee_documents').insert({ employee_id: e!.id, kind: m.el.querySelector<HTMLSelectElement>('[data-dk]')!.value, path }));
          toast('Document saved.');
          m.close();
          edit(e!.id);
        } catch (err) { toast((err as Error).message, 'bad'); busy(btn, false); }
      });
      form.addEventListener('submit', async (ev) => {
        ev.preventDefault();
        const fd = new FormData(form);
        const s = (k: string) => (String(fd.get(k) ?? '').trim() || null);
        const row = { full_name: s('full_name'), email: s('email')!.toLowerCase(), kind: s('kind'), position: s('position'), ho_role: s('ho_role'),
          home_store_id: s('home_store_id'), department_id: s('department_id'), phone: s('phone'), hire_date: s('hire_date'), first_work_day: s('first_work_day'), last_work_day: s('last_work_day'), is_test: fd.has('is_test'),
          birth_date: s('birth_date'), nik: s('nik'), npwp: s('npwp'), bpjs_kes: s('bpjs_kes'), bpjs_tk: s('bpjs_tk'), bank_name: s('bank_name'),
          bank_account: s('bank_account'), emergency_name: s('emergency_name'), emergency_phone: s('emergency_phone'), address: s('address') };
        try {
          if (e) await q(sb.from('employees').update(row).eq('id', e.id));
          else await q(sb.from('employees').insert(row));
          toast('Saved.');
          m.close();
          load();
        } catch (err) { toast((err as Error).message, 'bad'); }
      });
    }

    const form = el.querySelector<HTMLFormElement>('[data-f]')!;
    form.addEventListener('input', () => { f.search = form.search.value; f.kind = (form.elements.namedItem('kind') as HTMLSelectElement).value; f.store = (form.elements.namedItem('store') as HTMLSelectElement).value; draw(); });
    form.addEventListener('submit', (e) => e.preventDefault());
    el.querySelector('[data-new]')!.addEventListener('click', () => edit());
    el.querySelector('[data-bulk]')!.addEventListener('click', () => bulkImport('Bulk import statutory numbers', 'npwp, bpjs_kes, bpjs_tk, nik, bank_name, bank_account, birth_date, hire_date, first_work_day', load));
    el.querySelector('[data-xls]')!.addEventListener('click', () => exportExcel('employees', 'Employees', shown().map((e) => ({
      Name: e.full_name, Email: e.email, Type: e.kind, Position: e.position, 'HO role': e.ho_role ?? '', 'Home store': storeName(e.home_store_id),
      'Hire date': e.hire_date ?? '', 'First working day': e.first_work_day ?? '', 'Last working day': e.last_work_day ?? '',
      Login: logins.find((x) => x.email === e.email)?.active ? 'Yes' : 'No', Active: e.active ? 'Yes' : 'No',
    }))));
    load();
  },
};

// ── Users & logins ──────────────────────────────────────────────────────
export const usersPage: Page = {
  key: 'users', title: 'Users & Logins', icon: 'key', section: 'Setup',
  render(el, ctx) {
    el.innerHTML = `<div class="toolbar"><span class="grow"></span><button class="btn sm primary" data-new>${icon('plus')}Create login</button></div>
      <div class="card flush"><div class="tbl-wrap" data-list></div></div>`;
    const list = el.querySelector<HTMLElement>('[data-list]')!;
    let users: Row[] = [];
    let scopes: Row[] = [];

    async function load() {
      try {
        [users, scopes] = await Promise.all([
          q<Row[]>(sb.from('user_profiles').select('*').order('people_role').order('email')),
          q<Row[]>(sb.from('user_store_scopes').select('*')),
        ]);
        list.innerHTML = `<table class="tbl"><thead><tr><th>Login</th><th>Name</th><th>People role</th><th>Stores</th><th>Status</th><th></th></tr></thead><tbody>
          ${users.map((u) => `<tr class="${u.active ? '' : 'dim'}"><td>${esc(u.email)}</td><td>${esc(u.display_name ?? '')}</td><td>${esc(roleNameOf(u.people_role))}</td>
            <td class="small">${esc(scopes.filter((s) => s.user_id === u.user_id).map((s) => ctx.stores.find((x) => x.id === s.store_id)?.name).filter(Boolean).join(', ') || (['admin', 'pt', 'ops_head'].includes(u.people_role) ? 'All' : '—'))}</td>
            <td>${u.active ? '<span class="pill ok">Active</span>' : '<span class="pill muted">Off</span>'}</td>
            <td class="r"><button class="btn sm" data-id="${u.user_id}">Edit</button></td></tr>`).join('')}</tbody></table>`;
        list.querySelectorAll<HTMLButtonElement>('[data-id]').forEach((b) => b.addEventListener('click', () => edit(b.dataset.id!)));
      } catch (e) { fail(list, e); }
    }

    const storeChecks = (sel: string[]) => `<div class="checks">${ctx.stores.map((s) => `<label class="chk"><input type="checkbox" name="store" value="${s.id}" ${sel.includes(s.id) ? 'checked' : ''}> ${esc(s.name)}</label>`).join('')}</div>`;
    const roleSelect = (v = 'staff') => `<select name="role">${ROLES.filter((r) => r !== 'admin' || ctx.me.people_role === 'admin').map((r) => `<option value="${r}" ${r === v ? 'selected' : ''}>${esc(roleNameOf(r))}</option>`).join('')}</select>`;

    function create() {
      const m = modal('Create login', `<form class="form">
        <div class="row2"><label>Email<input type="email" name="email" required></label><label>Name<input name="name" required></label></div>
        <div class="row2"><label>People role${roleSelect()}</label><label>Starting password<input name="password" minlength="8" required autocomplete="new-password"></label></div>
        <h4>Stores (Area Manager and store device)</h4>${storeChecks([])}
        <p class="muted small">For staff, the email must equal their employee record email. Share the password privately; they can change it in Profile.</p>
        <div class="actions"><button type="button" class="btn" data-close>Cancel</button><button class="btn primary">Create</button></div></form>`, { wide: true });
      const form = m.el.querySelector('form')!;
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        const fd = new FormData(form);
        const b = form.querySelector<HTMLButtonElement>('.primary');
        busy(b, true);
        try {
          await rpc('admin_create_login', { p_email: fd.get('email'), p_password: fd.get('password'), p_role: fd.get('role'), p_name: fd.get('name'), p_store_ids: fd.getAll('store') });
          toast('Login created.');
          m.close();
          load();
        } catch (err) { toast((err as Error).message, 'bad'); busy(b, false); }
      });
    }

    function edit(id: string) {
      const u = users.find((x) => x.user_id === id)!;
      const m = modal(u.email, `<form class="form">
        <div class="row2"><label>People role${roleSelect(u.people_role)}</label><label class="chk"><input type="checkbox" name="active" ${u.active ? 'checked' : ''}> Login active</label></div>
        <h4>Stores</h4>${storeChecks(scopes.filter((s) => s.user_id === id).map((s) => s.store_id))}
        <label>Reset password (leave empty to keep)<input name="password" minlength="8" autocomplete="new-password"></label>
        <div class="actions"><button type="button" class="btn" data-close>Cancel</button><button class="btn primary">Save</button></div></form>`, { wide: true });
      const form = m.el.querySelector('form')!;
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        const fd = new FormData(form);
        try {
          await rpc('admin_update_login', { p_user: id, p_role: fd.get('role'), p_active: fd.has('active'), p_store_ids: fd.getAll('store'), p_password: String(fd.get('password') || '') || null });
          toast('Saved.');
          m.close();
          load();
        } catch (err) { toast((err as Error).message, 'bad'); }
      });
    }

    el.querySelector('[data-new]')!.addEventListener('click', create);
    load();
  },
};

// ── Role Access ─────────────────────────────────────────────────────────
export const rolesPage: Page = {
  key: 'roles', title: 'Role Access', icon: 'shield', section: 'Setup',
  render(el, ctx) {
    el.innerHTML = `<div class="card flush"><div class="tbl-wrap" data-list></div></div>
      <div class="actions left"><button class="btn primary" data-save>Save</button></div>`;
    const list = el.querySelector<HTMLElement>('[data-list]')!;
    const editable = ctx.me.people_role === 'admin';
    async function load() {
      try {
        const rows = await q<Row[]>(sb.from('role_page_access').select('*'));
        const has = (r: string, p: string) => rows.some((x) => x.role === r && x.page === p);
        list.innerHTML = `<table class="tbl matrix"><thead><tr><th>Page</th>${ROLES.filter((r) => r !== 'staff').map((r) => `<th>${esc(roleNameOf(r))}</th>`).join('')}</tr></thead><tbody>
          ${WEB_PAGES.map((p, i) => `${i === 0 || areaOf(WEB_PAGES[i - 1]) !== areaOf(p) ? `<tr class="grp"><th colspan="${ROLES.length}">${areaOf(p) === 'pos' ? 'POS pages' : 'HR pages'}</th></tr>` : ''}<tr><td>${icon(p.icon)} ${esc(p.title)}</td>${ROLES.filter((r) => r !== 'staff').map((r) => `<td><input type="checkbox" data-r="${r}" data-p="${p.key}" ${has(r, p.key) ? 'checked' : ''} ${!editable || (r === 'admin' && p.key === 'roles') ? 'disabled' : ''} aria-label="${esc(roleNameOf(r))} can open ${esc(p.title)}"></td>`).join('')}</tr>`).join('')}
          </tbody></table><p class="muted small pad">Staff use the phone app only. ${editable ? '' : 'Only an Admin can change this.'}</p>`;
      } catch (e) { fail(list, e); }
    }
    el.querySelector<HTMLButtonElement>('[data-save]')!.hidden = !editable;
    el.querySelector('[data-save]')!.addEventListener('click', async () => {
      const ticked = [...list.querySelectorAll<HTMLInputElement>('input[data-r]')].filter((i) => i.checked).map((i) => ({ role: i.dataset.r, page: i.dataset.p }));
      try {
        await q(sb.from('role_page_access').delete().neq('page', '__none__'));
        await q(sb.from('role_page_access').insert(ticked));
        toast('Role access saved. People see the change next time they open the app.');
        load();
      } catch (e) { toast((e as Error).message, 'bad'); }
    });
    load();
  },
};

// ── Audit log ───────────────────────────────────────────────────────────
export const auditPage: Page = {
  key: 'audit', title: 'Audit Log', icon: 'history', section: 'Setup',
  render(el) {
    const ENT = ['', 'punches', 'attendance_corrections', 'schedule_cells', 'schedule_weeks', 'employees', 'user_profiles', 'stores', 'attendance_locations', 'shift_templates', 'app_settings'];
    el.innerHTML = `<div class="toolbar"><select class="sel" data-ent>${ENT.map((e) => `<option value="${e}">${e ? e.replace(/_/g, ' ') : 'All records'}</option>`).join('')}</select></div>
      <div class="card flush"><div class="tbl-wrap" data-list></div></div>`;
    const list = el.querySelector<HTMLElement>('[data-list]')!;
    const sel = el.querySelector<HTMLSelectElement>('[data-ent]')!;
    async function load() {
      try {
        let qy = sb.from('audit_log').select('*').order('at', { ascending: false }).limit(200);
        if (sel.value) qy = qy.eq('entity', sel.value);
        const [rows, users] = await Promise.all([q<Row[]>(qy), q<Row[]>(sb.from('user_profiles').select('user_id, email'))]);
        list.innerHTML = rows.length ? `<table class="tbl"><thead><tr><th>When (WIB)</th><th>Who</th><th>Record</th><th>Action</th><th></th></tr></thead><tbody>
          ${rows.map((r) => `<tr><td class="nowrap">${wibDateTime(r.at)}</td><td>${esc(users.find((u) => u.user_id === r.actor)?.email ?? (r.actor ? r.actor.slice(0, 8) : 'system'))}</td>
            <td>${esc(r.entity.replace(/_/g, ' '))}</td><td>${esc(r.action)}</td><td class="r"><button class="btn sm" data-id="${r.id}">Details</button></td></tr>`).join('')}</tbody></table>` : empty('No entries.');
        list.querySelectorAll<HTMLButtonElement>('[data-id]').forEach((b) => b.addEventListener('click', () => {
          const r = rows.find((x) => String(x.id) === b.dataset.id)!;
          const keys = [...new Set([...Object.keys(r.before ?? {}), ...Object.keys(r.after ?? {})])]
            .filter((k) => JSON.stringify(r.before?.[k]) !== JSON.stringify(r.after?.[k]) || !r.before || !r.after);
          modal(`${r.entity} · ${r.action}`, `<table class="tbl compact"><thead><tr><th>Field</th><th>Before</th><th>After</th></tr></thead><tbody>
            ${keys.map((k) => `<tr><td>${esc(k)}</td><td class="small">${esc(JSON.stringify(r.before?.[k] ?? ''))}</td><td class="small">${esc(JSON.stringify(r.after?.[k] ?? ''))}</td></tr>`).join('')}</tbody></table>`, { wide: true });
        }));
      } catch (e) { fail(list, e); }
    }
    sel.addEventListener('change', load);
    load();
  },
};
