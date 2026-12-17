import { sb, q, wibDate, dayLabel, type Row } from '../supa';
import { esc, icon, toast, fail, empty, modal, busy } from '../ui';
import { rp } from '../requests';
import type { Page } from './pages';

/** One editable table row per record, with a blank row at the end for adding. */
function editTable(el: HTMLElement, opts: {
  table: string; order: string; head: string[]; note?: string;
  cells: (r: Row | null) => string; read: (tr: HTMLElement) => Row; label: string;
}) {
  el.innerHTML = `<div class="card flush"><div class="tbl-wrap" data-list></div></div>${opts.note ? `<p class="muted small">${opts.note}</p>` : ''}`;
  const list = el.querySelector<HTMLElement>('[data-list]')!;
  async function load() {
    try {
      const rows = await q<Row[]>(sb.from(opts.table).select('*').order(opts.order));
      const line = (r: Row | null) => `<tr data-id="${r?.id ?? ''}">${opts.cells(r)}<td class="r"><button class="btn sm ${r ? '' : 'primary'}" data-save>${r ? 'Save' : 'Add'}</button></td></tr>`;
      list.innerHTML = `<table class="tbl edit"><thead><tr>${opts.head.map((h) => `<th>${h}</th>`).join('')}<th></th></tr></thead><tbody>${rows.map(line).join('')}${line(null)}</tbody></table>`;
      list.querySelectorAll<HTMLButtonElement>('[data-save]').forEach((b) => b.addEventListener('click', async () => {
        const tr = b.closest('tr')!;
        const row = opts.read(tr);
        if (!row.name) return toast('Give it a name.', 'bad');
        busy(b, true);
        try {
          if (tr.dataset.id) await q(sb.from(opts.table).update(row).eq('id', tr.dataset.id));
          else await q(sb.from(opts.table).insert(row));
          toast(`${opts.label} saved.`);
          load();
        } catch (err) { toast((err as Error).message, 'bad'); busy(b, false); }
      }));
    } catch (e) { fail(list, e); }
  }
  load();
}

const val = (tr: HTMLElement, n: string) => tr.querySelector<HTMLInputElement>(`[name=${n}]`)!;
const num = (tr: HTMLElement, n: string) => (val(tr, n).value === '' ? null : Number(val(tr, n).value));
const chk = (n: string, on: boolean, label: string) => `<input type="checkbox" name="${n}" ${on ? 'checked' : ''} aria-label="${label}">`;

export const leaveTypesPage: Page = {
  key: 'leave-types', title: 'Leave Types', icon: 'sun', section: 'Setup',
  render(el) {
    editTable(el, {
      table: 'leave_types', order: 'sort', label: 'Leave type',
      head: ['Code', 'Name', 'Days a year', 'Paid', 'Document needed', 'Uses PH days', 'Active', 'Order'],
      note: 'Leave counts working days: baristas skip their rostered days off; head office skips weekends and holidays. Leave a "Days a year" box empty for no yearly limit. Only Captains, Full-Time and head office can request leave; PH days are earned by every barista who works on a public holiday.',
      cells: (r) => `<td><input name="code" value="${esc(r?.code ?? '')}" maxlength="20" required style="width:130px"></td>
        <td><input name="name" value="${esc(r?.name ?? '')}" placeholder="New leave type"></td>
        <td><input type="number" name="yearly_days" min="0" max="365" step="0.5" value="${r?.yearly_days ?? ''}" style="width:90px"></td>
        <td>${chk('paid', r?.paid ?? true, 'Paid')}</td><td>${chk('doc_required', !!r?.doc_required, 'Document needed')}</td>
        <td>${chk('ph', !!r?.ph, 'Uses PH days')}</td><td>${chk('active', r?.active ?? true, 'Active')}</td>
        <td><input type="number" name="sort" value="${r?.sort ?? 99}" style="width:70px"></td>`,
      read: (tr) => ({
        code: val(tr, 'code').value.trim().toUpperCase(), name: val(tr, 'name').value.trim(), yearly_days: num(tr, 'yearly_days'),
        paid: val(tr, 'paid').checked, doc_required: val(tr, 'doc_required').checked, ph: val(tr, 'ph').checked,
        active: val(tr, 'active').checked, sort: num(tr, 'sort') ?? 99,
      }),
    });
  },
};

export const claimTypesPage: Page = {
  key: 'claim-types', title: 'Claim Types', icon: 'receipt', section: 'Setup',
  render(el) {
    editTable(el, {
      table: 'claim_types', order: 'name', label: 'Claim type',
      head: ['Name', 'Max per receipt (Rp)', 'Photo needed', 'Needs approval', 'Active'],
      note: 'A claim where no receipt type needs approval is approved as soon as it is sent. Leave the maximum empty for no limit. Approved claims are owed to the person and paid through payroll.',
      cells: (r) => `<td><input name="name" value="${esc(r?.name ?? '')}" placeholder="New claim type"></td>
        <td><input type="number" name="max_amount" min="0" step="1000" value="${r?.max_amount ?? ''}" style="width:140px"> <span class="tiny muted">${r?.max_amount ? rp(r.max_amount) : ''}</span></td>
        <td>${chk('receipt_required', r?.receipt_required ?? true, 'Photo needed')}</td>
        <td>${chk('approval_required', r?.approval_required ?? true, 'Needs approval')}</td>
        <td>${chk('active', r?.active ?? true, 'Active')}</td>`,
      read: (tr) => ({
        name: val(tr, 'name').value.trim(), max_amount: num(tr, 'max_amount'),
        receipt_required: val(tr, 'receipt_required').checked, approval_required: val(tr, 'approval_required').checked, active: val(tr, 'active').checked,
      }),
    });
  },
};

export const holidaysPage: Page = {
  key: 'holidays', title: 'Holidays', icon: 'calendar', section: 'Setup',
  render(el, _ctx, params) {
    let year = Number(params.get('year')) || Number(wibDate().slice(0, 4));
    el.innerHTML = `<div class="toolbar"><div class="seg"><button class="icon-btn" data-prev aria-label="Previous year">${icon('left')}</button><b data-yr></b><button class="icon-btn" data-next aria-label="Next year">${icon('right')}</button></div>
      <span class="grow"></span><button class="btn sm" data-sync>${icon('refresh')}Sync national holidays</button><button class="btn sm primary" data-new>${icon('plus')}Add company holiday</button></div>
      <div class="card flush"><div class="tbl-wrap" data-list></div></div>
      <p class="muted small">Holidays are not counted in head-office leave. A barista who clocks in on any holiday here earns one PH day, usable within 30 days.</p>`;
    const list = el.querySelector<HTMLElement>('[data-list]')!;
    async function load() {
      el.querySelector('[data-yr]')!.textContent = String(year);
      history.replaceState(null, '', `#/holidays?year=${year}`);
      try {
        const rows = await q<Row[]>(sb.from('holidays').select('*').gte('holiday_date', `${year}-01-01`).lte('holiday_date', `${year}-12-31`).order('holiday_date'));
        list.innerHTML = rows.length ? `<table class="tbl"><thead><tr><th>Date</th><th>Name</th><th>Kind</th><th></th></tr></thead><tbody>${rows.map((h) => `<tr>
          <td class="nowrap"><b>${esc(dayLabel(h.holiday_date, { weekday: 'short', day: 'numeric', month: 'short' }))}</b></td><td>${esc(h.name)}</td>
          <td>${h.kind === 'company' ? '<span class="pill info">Company</span>' : '<span class="pill muted">National</span>'}</td>
          <td class="r"><button class="btn sm danger" data-del="${h.id}" aria-label="Delete ${esc(h.name)}">${icon('trash')}</button></td></tr>`).join('')}</tbody></table>`
          : empty(`No holidays for ${year} yet. Use "Sync national holidays" or add them by hand.`);
        list.querySelectorAll<HTMLButtonElement>('[data-del]').forEach((b) => b.addEventListener('click', async () => {
          if (!confirm('Delete this holiday?')) return;
          try { await q(sb.from('holidays').delete().eq('id', b.dataset.del!)); toast('Holiday deleted.'); load(); }
          catch (err) { toast((err as Error).message, 'bad'); }
        }));
      } catch (e) { fail(list, e); }
    }
    el.querySelector('[data-prev]')!.addEventListener('click', () => { year--; load(); });
    el.querySelector('[data-next]')!.addEventListener('click', () => { year++; load(); });
    el.querySelector('[data-new]')!.addEventListener('click', () => {
      const m = modal('Add holiday', `<form class="form">
        <div class="row2"><label>Date<input type="date" name="d" value="${year}-${wibDate().slice(5)}" required></label>
        <label>Kind<select name="kind"><option value="company">Company</option><option value="national">National</option></select></label></div>
        <label>Name<input name="name" required placeholder="e.g. Company anniversary"></label>
        <div class="actions"><button type="button" class="btn" data-close>Cancel</button><button class="btn primary">Add</button></div></form>`);
      const form = m.el.querySelector('form')!;
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        const fd = new FormData(form);
        try {
          await q(sb.from('holidays').insert({ holiday_date: fd.get('d'), name: String(fd.get('name')).trim(), kind: fd.get('kind') }));
          toast('Holiday added.'); m.close(); load();
        } catch (err) { toast((err as Error).message, 'bad'); }
      });
    });
    el.querySelector<HTMLButtonElement>('[data-sync]')!.addEventListener('click', async (e) => {
      const b = e.currentTarget as HTMLButtonElement;
      busy(b, true, 'Syncing…');
      try {
        const res = await fetch(`https://date.nager.at/api/v3/PublicHolidays/${year}/ID`);
        if (!res.ok) throw new Error(`The holiday service answered ${res.status}`);
        const list = (await res.json()) as { date: string; localName: string; name: string }[];
        if (!list.length) throw new Error('The holiday service has no list for this year yet');
        await q(sb.from('holidays').upsert(list.map((h) => ({ holiday_date: h.date, name: h.localName || h.name, kind: 'national' })), { onConflict: 'holiday_date,name', ignoreDuplicates: true }));
        toast(`${list.length} national holidays checked for ${year}.`);
        load();
      } catch (err) {
        toast(`Couldn't sync (${(err as Error).message}). Add the holidays by hand instead.`, 'bad');
      } finally { busy(b, false); }
    });
    load();
  },
};

export const departmentsPage: Page = {
  key: 'departments', title: 'Departments', icon: 'tree', section: 'Setup',
  render(el) {
    el.innerHTML = `<div class="toolbar"><span class="grow"></span><button class="btn sm primary" data-new>${icon('plus')}Add department</button></div>
      <div class="card flush"><div class="tbl-wrap" data-list></div></div>
      <p class="muted small">Head-office leave and claims go to the person's direct boss first: the leader of their department, or of the department above it if they lead their own. If that boss has no login, the step is skipped and it goes straight to the People team. Put people into a department on the Employees page.</p>`;
    const list = el.querySelector<HTMLElement>('[data-list]')!;
    let deps: Row[] = [];
    let emps: Row[] = [];
    async function load() {
      try {
        [deps, emps] = await Promise.all([
          q<Row[]>(sb.from('departments').select('*').order('name')),
          q<Row[]>(sb.from('employees').select('id, full_name, position, department_id, active').eq('active', true).order('full_name')),
        ]);
        const name = (id: string | null) => deps.find((d) => d.id === id)?.name ?? '';
        const person = (id: string | null) => emps.find((e) => e.id === id)?.full_name ?? '';
        // Show as a tree: roots first, children indented under them.
        const ordered: [Row, number][] = [];
        const walk = (parent: string | null, depth: number) => deps.filter((d) => (d.parent_id ?? null) === parent).forEach((d) => { ordered.push([d, depth]); if (depth < 8) walk(d.id, depth + 1); });
        walk(null, 0);
        deps.filter((d) => !ordered.some(([o]) => o.id === d.id)).forEach((d) => ordered.push([d, 0]));
        list.innerHTML = deps.length ? `<table class="tbl"><thead><tr><th>Department</th><th>Part of</th><th>Leader</th><th class="r">People</th><th></th></tr></thead><tbody>${ordered.map(([d, depth]) => `<tr>
          <td><span style="padding-left:${depth * 18}px">${depth ? '└ ' : ''}<b>${esc(d.name)}</b></span></td><td>${esc(name(d.parent_id)) || '<span class="muted">—</span>'}</td>
          <td>${esc(person(d.leader_employee_id)) || '<span class="muted">No leader</span>'}</td>
          <td class="r">${emps.filter((e) => e.department_id === d.id).length}</td>
          <td class="r"><button class="btn sm" data-edit="${d.id}">Edit</button></td></tr>`).join('')}</tbody></table>` : empty('No departments yet.');
        list.querySelectorAll<HTMLElement>('[data-edit]').forEach((b) => b.addEventListener('click', () => edit(b.dataset.edit!)));
      } catch (e) { fail(list, e); }
    }
    function edit(id?: string) {
      const d = deps.find((x) => x.id === id);
      const m = modal(d ? `Edit ${d.name}` : 'Add department', `<form class="form">
        <label>Name<input name="name" value="${esc(d?.name ?? '')}" required></label>
        <label>Part of<select name="parent"><option value="">— Top level —</option>${deps.filter((x) => x.id !== id).map((x) => `<option value="${x.id}" ${x.id === d?.parent_id ? 'selected' : ''}>${esc(x.name)}</option>`).join('')}</select></label>
        <label>Leader (the direct boss)<select name="leader"><option value="">— None —</option>${emps.map((e) => `<option value="${e.id}" ${e.id === d?.leader_employee_id ? 'selected' : ''}>${esc(e.full_name)} · ${esc(e.position)}</option>`).join('')}</select></label>
        <div class="actions">${d ? `<button type="button" class="btn danger" data-del>Delete</button><span class="grow"></span>` : ''}<button type="button" class="btn" data-close>Cancel</button><button class="btn primary">Save</button></div></form>`);
      const form = m.el.querySelector('form')!;
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        const fd = new FormData(form);
        const row = { name: String(fd.get('name')).trim(), parent_id: fd.get('parent') || null, leader_employee_id: fd.get('leader') || null };
        try {
          if (d) await q(sb.from('departments').update(row).eq('id', d.id));
          else await q(sb.from('departments').insert(row));
          toast('Department saved.'); m.close(); load();
        } catch (err) { toast((err as Error).message, 'bad'); }
      });
      form.querySelector('[data-del]')?.addEventListener('click', async () => {
        if (!confirm('Delete this department? Its people stay, without a department.')) return;
        try { await q(sb.from('departments').delete().eq('id', d!.id)); toast('Department deleted.'); m.close(); load(); }
        catch (err) { toast((err as Error).message, 'bad'); }
      });
    }
    el.querySelector('[data-new]')!.addEventListener('click', () => edit());
    load();
  },
};
