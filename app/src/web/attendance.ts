import { rpc, wibDate, addDays, wibTime, dayLabel, hours, type Row } from '../supa';
import { esc, icon, pill, fail, empty, exportExcel } from '../ui';
import { storeSelect, setParams, type Page } from './pages';

const STATUSES = ['Scheduled', 'Not in yet', 'Clocked In', 'Present', 'Late', 'Incomplete', 'Absent', 'GPS Issue', 'On Leave', 'Day Off'];

export const attendancePage: Page = {
  key: 'attendance', title: 'Attendance Report', icon: 'list', section: 'Shift & Attendance',
  render(el, ctx, params) {
    const today = wibDate();
    const f = {
      from: params.get('from') || addDays(today, -6),
      to: params.get('to') || today,
      store: params.get('store') || '',
      status: params.get('status') || '',
      search: '',
      test: params.get('test') === '1',
    };
    const canTest = ['admin', 'pt'].includes(ctx.me.people_role);
    el.innerHTML = `<form class="toolbar wrap" data-f>
      <label class="inl">From<input type="date" name="from" value="${f.from}" max="${today}"></label>
      <label class="inl">To<input type="date" name="to" value="${f.to}"></label>
      ${storeSelect(ctx, f.store, { all: true })}
      <select name="status" class="sel"><option value="">All statuses</option>${STATUSES.map((s) => `<option ${s === f.status ? 'selected' : ''}>${s}</option>`).join('')}</select>
      <input type="search" name="search" placeholder="Search name" class="sel">
      ${canTest ? `<label class="inl chk"><input type="checkbox" name="test" ${f.test ? 'checked' : ''}> Include practice stores</label>` : ''}
      <span class="grow"></span><button type="button" class="btn sm" data-xls>${icon('download')}Excel</button></form>
      <div class="chips" data-sum></div>
      <div class="card flush"><div class="tbl-wrap" data-tbl></div></div>`;
    const form = el.querySelector<HTMLFormElement>('[data-f]')!;
    const tbl = el.querySelector<HTMLElement>('[data-tbl]')!;
    let rows: Row[] = [];

    const shown = () => rows.filter((r) => (!f.status || r.status === f.status || (f.status === 'Late' && r.is_late))
      && (!f.search || r.full_name.toLowerCase().includes(f.search.toLowerCase())));

    async function load() {
      setParams('attendance', { from: f.from, to: f.to, store: f.store, status: f.status, test: f.test ? '1' : '' });
      tbl.innerHTML = empty('Loading…');
      try {
        rows = await rpc<Row[]>('attendance_days', { p_from: f.from, p_to: f.to, p_store: f.store || null, p_include_test: f.test });
        draw();
      } catch (e) { fail(tbl, e); }
    }

    function draw() {
      const list = shown();
      const counts = STATUSES.map((s) => [s, rows.filter((r) => r.status === s).length] as const).filter(([, n]) => n);
      const paid = list.reduce((s, r) => s + (r.paid_minutes ?? 0), 0);
      el.querySelector('[data-sum]')!.innerHTML = counts.map(([s, n]) => `<button class="chip ${f.status === s ? 'on' : ''}" data-st="${s}">${pill(s)} ${n}</button>`).join('')
        + `<span class="chip plain">Paid hours (shown rows): <b>${hours(paid)}</b></span>`;
      el.querySelectorAll<HTMLButtonElement>('[data-st]').forEach((b) => b.addEventListener('click', () => {
        f.status = f.status === b.dataset.st ? '' : b.dataset.st!;
        (form.elements.namedItem('status') as HTMLSelectElement).value = f.status;
        setParams('attendance', { from: f.from, to: f.to, store: f.store, status: f.status });
        draw();
      }));
      tbl.innerHTML = list.length ? `<table class="tbl"><thead><tr><th>Date</th><th>Name</th><th>Store</th><th>Shift</th><th>Break</th><th>In</th><th>Out</th><th>Status</th><th>Paid from</th><th class="r">Paid</th><th class="r">OT</th><th>Notes</th></tr></thead><tbody>
        ${list.map((r) => `<tr>
          <td class="nowrap">${esc(dayLabel(r.work_date))}</td>
          <td><b>${esc(r.full_name)}</b> <span class="muted tiny">${esc(r.emp_position)}</span></td>
          <td>${esc(r.store_name ?? '—')}</td>
          <td class="nowrap">${esc(r.shift_label ?? '—')}</td>
          <td class="muted nowrap">${esc(r.break_label ?? '')}</td>
          <td class="nowrap">${wibTime(r.in_at)}${r.in_place && r.in_place !== r.store_name ? `<div class="tiny muted">${esc(r.in_place)}</div>` : ''}</td>
          <td class="nowrap">${wibTime(r.out_at)}</td>
          <td>${pill(r.status)}${r.is_late && r.status !== 'Late' ? ' ' + pill('Late') : ''}</td>
          <td class="nowrap">${r.is_late && r.paid_from ? `<b>${wibTime(r.paid_from)}</b> <span class="tiny muted">(${r.late_minutes} min late)</span>` : r.paid_from ? wibTime(r.paid_from) : '—'}</td>
          <td class="r nowrap">${hours(r.paid_minutes)}</td>
          <td class="r">${r.overtime_minutes ? hours(r.overtime_minutes) : ''}</td>
          <td class="tiny">${[r.leave_type && (r.leave_conflict ? `Worked during ${r.leave_type}` : r.leave_type + (r.leave_paid === false ? ' (unpaid)' : '')), r.corrected && 'Corrected', r.late_out_status === 'pending' && 'Late out: pending', r.late_out_status === 'rejected' && 'Late out: rejected', r.photo_issue && 'No photo'].filter(Boolean).join(' · ')}</td>
        </tr>`).join('')}</tbody></table>` : empty('No attendance for these filters.');
    }

    form.addEventListener('change', (e) => {
      const t = e.target as HTMLInputElement;
      if (t.name === 'search') return;
      f.from = form.from.value; f.to = form.to.value; f.store = (form.elements.namedItem('store') as HTMLSelectElement).value;
      f.status = (form.elements.namedItem('status') as HTMLSelectElement).value;
      f.test = !!(form.elements.namedItem('test') as HTMLInputElement | null)?.checked;
      if (f.to < f.from) { f.to = f.from; form.to.value = f.to; }
      if (t.name === 'status') return draw();
      load();
    });
    form.addEventListener('input', (e) => {
      if ((e.target as HTMLInputElement).name === 'search') { f.search = (e.target as HTMLInputElement).value; draw(); }
    });
    form.addEventListener('submit', (e) => e.preventDefault());
    el.querySelector('[data-xls]')!.addEventListener('click', () => exportExcel(`attendance_${f.from}_${f.to}`, 'Attendance', shown().map((r) => ({
      Date: r.work_date, Name: r.full_name, Position: r.emp_position, Store: r.store_name ?? '', Shift: r.shift_label ?? '',
      Break: r.break_label ?? '', 'Clock in (WIB)': r.in_at ? wibTime(r.in_at) : '', 'Clock out (WIB)': r.out_at ? wibTime(r.out_at) : '',
      'In place': r.in_place ?? '', Status: r.status, Late: r.is_late ? 'Yes' : '', 'Late minutes': r.late_minutes || '',
      'Paid from (WIB)': r.paid_from ? wibTime(r.paid_from) : '', 'Paid to (WIB)': r.paid_to ? wibTime(r.paid_to) : '',
      'Paid hours': r.paid_minutes != null ? +(r.paid_minutes / 60).toFixed(2) : '', 'Overtime hours': r.overtime_minutes ? +(r.overtime_minutes / 60).toFixed(2) : '',
      Leave: r.leave_type ?? '', 'Worked on leave': r.leave_conflict ? 'Yes' : '', Corrected: r.corrected ? 'Yes' : '', 'Late clock-out': r.late_out_status === 'none' ? '' : r.late_out_status,
    }))));

    load();
  },
};
