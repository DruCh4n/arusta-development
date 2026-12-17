import { sb, q, rpc, wibDate, weekStart, addDays, dayLabel, hours, type Row } from '../supa';
import { esc, icon, modal, toast, fail, busy } from '../ui';
import { storeSelect, setParams, type Page } from './pages';

const RANK: Record<string, number> = { Captain: 0, FT: 1, JB: 2, PT: 3, Intern: 4, HO: 5 };

export const schedulePage: Page = {
  key: 'schedule', title: 'Work Schedule', icon: 'calendar', section: 'Shift & Attendance',
  render(el, ctx, params) {
    let store = params.get('store') || ctx.scopeStores[0]?.id || '';
    let week = weekStart(params.get('week') || wibDate());
    let templates: Row[] = [];
    let extra: string[] = [];

    el.innerHTML = `<div class="toolbar">${storeSelect(ctx, store)}
      <div class="seg"><button class="icon-btn" data-wk="-7" aria-label="Previous week">${icon('left')}</button><button class="btn sm" data-wk="0">This week</button><button class="icon-btn" data-wk="7" aria-label="Next week">${icon('right')}</button></div>
      <b data-range></b><span class="grow"></span>
      <button class="btn sm" data-add>${icon('plus')}Add person</button>
      <button class="btn sm" data-copy>${icon('copy')}Copy last week</button>
      <button class="btn sm" data-lock></button></div>
      <div class="card flush"><div class="sched-wrap" data-grid></div></div>
      <p class="muted small">Click a cell to set a shift. Breaks follow the break rule automatically. Hours shown are paid hours (shift minus breaks).</p>`;

    const grid = el.querySelector<HTMLElement>('[data-grid]')!;
    const sel = el.querySelector<HTMLSelectElement>('select')!;
    sel.addEventListener('change', () => { store = sel.value; extra = []; load(); });
    el.querySelectorAll<HTMLButtonElement>('[data-wk]').forEach((b) => b.addEventListener('click', () => {
      const d = Number(b.dataset.wk);
      week = d ? addDays(week, d) : weekStart(wibDate());
      load();
    }));

    let locked = false;
    let state: { cells: Row[]; people: Row[]; hours: Row[]; allEmps: Row[]; moves: Row[] } = { cells: [], people: [], hours: [], allEmps: [], moves: [] };
    // A temporary move on a day: lent in (to this store) or lent out (to another store).
    const moveOn = (empId: string, d: string) => state.moves.find((m) => m.employee_id === empId && d >= m.start_date && d <= m.end_date);

    async function load() {
      if (!store) { grid.innerHTML = '<div class="empty">No stores in your scope.</div>'; return; }
      setParams('schedule', { store, week });
      el.querySelector('[data-range]')!.textContent = `${dayLabel(week, { day: 'numeric', month: 'short' })} – ${dayLabel(addDays(week, 6), { day: 'numeric', month: 'short', year: 'numeric' })}`;
      grid.innerHTML = '<div class="empty">Loading…</div>';
      try {
        const [cells, emps, wk, hrs, tpl, moves] = await Promise.all([
          rpc<Row[]>('schedule_week', { p_store: store, p_week: week }),
          q<Row[]>(sb.from('employees').select('id, full_name, position, home_store_id, kind').eq('active', true).order('full_name')),
          q<Row[]>(sb.from('schedule_weeks').select('locked_at').eq('store_id', store).eq('week_start', week)),
          q<Row[]>(sb.from('store_hours').select('*').eq('store_id', store)),
          q<Row[]>(sb.from('shift_templates').select('*').eq('active', true).order('start_time')),
          q<Row[]>(sb.from('manpower_moves').select('*').eq('kind', 'temporary').eq('status', 'active')
            .lte('start_date', addDays(week, 6)).gte('end_date', week).or(`to_store_id.eq.${store},from_store_id.eq.${store}`)),
        ]);
        templates = tpl;
        locked = !!wk[0]?.locked_at;
        const ids = new Set([...emps.filter((e) => e.home_store_id === store && e.kind === 'barista').map((e) => e.id), ...cells.map((c) => c.employee_id), ...moves.filter((m) => m.to_store_id === store).map((m) => m.employee_id), ...extra]);
        const people = emps.filter((e) => ids.has(e.id)).sort((a, b) => (RANK[a.position] ?? 9) - (RANK[b.position] ?? 9) || a.full_name.localeCompare(b.full_name));
        state = { cells, people, hours: hrs, allEmps: emps, moves };
        draw();
      } catch (e) { fail(grid, e); }
    }

    function draw() {
      const lockBtn = el.querySelector<HTMLButtonElement>('[data-lock]')!;
      lockBtn.innerHTML = locked ? `${icon('unlock')}Unlock week` : `${icon('lock')}Lock week`;
      lockBtn.classList.toggle('primary', !locked);
      el.querySelector<HTMLButtonElement>('[data-copy]')!.disabled = locked;
      el.querySelector<HTMLButtonElement>('[data-add]')!.disabled = locked;
      const days = [...Array(7)].map((_, i) => addDays(week, i));
      const today = wibDate();
      const head = days.map((d, i) => {
        const h = state.hours.find((x) => x.isodow === i + 1);
        const open = !h || h.closed ? '<span class="bad-t">Closed</span>' : `${h.open_time.slice(0, 5)}–${h.close_time.slice(0, 5)}`;
        const plan = h && !h.closed ? `plan ${shiftHour(h.open_time, -1)}–${shiftHour(h.close_time, 1)}` : '';
        const n = state.cells.filter((c) => c.work_date === d && !c.is_day_off).length;
        return `<th class="${d === today ? 'today' : ''}"><b>${esc(dayLabel(d))}</b><small>${open}</small><small class="muted">${plan}</small><small class="muted">${n} on</small></th>`;
      }).join('');
      const rows = state.people.map((p) => {
        const mine = state.cells.filter((c) => c.employee_id === p.id);
        const total = mine.reduce((s, c) => s + (c.planned_minutes ?? 0), 0);
        const away = p.home_store_id !== store;
        const lentIn = state.moves.some((m) => m.employee_id === p.id && m.to_store_id === store);
        const sname = (id: string) => ctx.stores.find((x) => x.id === id)?.name ?? 'another store';
        return `<tr><th class="who-c"><b>${esc(p.full_name)}</b><small>${esc(p.position)}${lentIn ? ` · lent from ${esc(sname(p.home_store_id))}` : away ? ' · other store' : ''}</small></th>${days.map((d) => {
          const c = mine.find((x) => x.work_date === d);
          const mv = moveOn(p.id, d);
          if (!c && mv && mv.to_store_id !== store) return `<td><span class="cell ro away-cell" title="Lent to ${esc(sname(mv.to_store_id))}">At ${esc(sname(mv.to_store_id))}</span></td>`;
          if (!c && lentIn && !mv) return `<td><span class="cell ro away-cell">—</span></td>`;
          const inner = !c ? '<span class="add">+</span>'
            : c.is_day_off ? '<span class="off">Off</span>'
            : `<span class="shift" style="--c:${esc(c.color)}"><b>${esc(c.label)}</b><small>${esc(c.template_name ?? 'Custom')}</small>${c.break_label ? `<small class="muted">${esc(c.break_label)}</small>` : ''}</span>`;
          return `<td><button class="cell ${locked ? 'ro' : ''}" data-emp="${p.id}" data-day="${d}" ${locked ? 'disabled' : ''}>${inner}</button></td>`;
        }).join('')}<td class="tot">${hours(total)}</td></tr>`;
      }).join('');
      grid.innerHTML = `<table class="sched"><thead><tr><th class="who-c">${locked ? `${icon('lock')} Locked` : 'Person'}</th>${head}<th>Paid hrs</th></tr></thead>
        <tbody>${rows || `<tr><td colspan="9" class="empty">Nobody here yet. Use “Add person”.</td></tr>`}</tbody></table>`;
      grid.querySelectorAll<HTMLButtonElement>('.cell').forEach((b) => b.addEventListener('click', () => editCell(b.dataset.emp!, b.dataset.day!)));
    }

    function editCell(empId: string, day: string) {
      const p = state.people.find((x) => x.id === empId)!;
      const c = state.cells.find((x) => x.employee_id === empId && x.work_date === day);
      const m = modal(`${p.full_name} · ${dayLabel(day, { weekday: 'long', day: 'numeric', month: 'short' })}`, `
        <div class="tpl-pick">${templates.map((t) => `<button class="tpl ${c?.template_id === t.id ? 'on' : ''}" data-tpl="${t.id}" style="--c:${esc(t.color)}"><b>${esc(t.name)}</b><small>${t.start_time.slice(0, 5)}–${t.end_time.slice(0, 5)}</small></button>`).join('')}</div>
        <form class="form row-form" data-custom><label>Custom start<input type="time" name="s" value="${c && !c.template_id && !c.is_day_off ? c.start_time.slice(0, 5) : ''}" required></label>
          <label>Custom end<input type="time" name="e" value="${c && !c.template_id && !c.is_day_off ? c.end_time.slice(0, 5) : ''}" required></label><button class="btn">Set custom</button></form>
        <div class="actions"><button class="btn" data-off>Day off</button>${c ? `<button class="btn danger" data-clear>Clear</button>` : ''}</div>`);
      const save = async (patch: Row | null) => {
        try {
          if (patch === null) { if (c) await q(sb.from('schedule_cells').delete().eq('id', c.cell_id)); }
          else if (c) await q(sb.from('schedule_cells').update(patch).eq('id', c.cell_id));
          else await q(sb.from('schedule_cells').insert({ employee_id: empId, work_date: day, store_id: store, ...patch }));
          m.close();
          load();
        } catch (e) { toast((e as Error).message, 'bad'); }
      };
      m.el.querySelectorAll<HTMLButtonElement>('[data-tpl]').forEach((b) => b.addEventListener('click', () => save({ template_id: b.dataset.tpl, start_time: null, end_time: null, is_day_off: false })));
      m.el.querySelector('[data-off]')!.addEventListener('click', () => save({ template_id: null, start_time: null, end_time: null, is_day_off: true }));
      m.el.querySelector('[data-clear]')?.addEventListener('click', () => save(null));
      m.el.querySelector('[data-custom]')!.addEventListener('submit', (e) => {
        e.preventDefault();
        const fd = new FormData(e.target as HTMLFormElement);
        if (fd.get('s') === fd.get('e')) return toast('Start and end can’t be the same.', 'bad');
        save({ template_id: null, start_time: fd.get('s'), end_time: fd.get('e'), is_day_off: false });
      });
    }

    el.querySelector('[data-lock]')!.addEventListener('click', async (e) => {
      const b = e.currentTarget as HTMLButtonElement;
      busy(b, true);
      try { await rpc('set_week_lock', { p_store: store, p_week: week, p_lock: !locked }); toast(locked ? 'Week unlocked.' : 'Week locked.'); }
      catch (err) { toast((err as Error).message, 'bad'); }
      busy(b, false);
      load();
    });
    el.querySelector('[data-copy]')!.addEventListener('click', async (e) => {
      const b = e.currentTarget as HTMLButtonElement;
      busy(b, true);
      try { const n = await rpc<number>('copy_last_week', { p_store: store, p_week: week }); toast(n ? `Copied ${n} cells from last week.` : 'Nothing to copy: cells are already filled or last week was empty.'); }
      catch (err) { toast((err as Error).message, 'bad'); }
      busy(b, false);
      load();
    });
    el.querySelector('[data-add]')!.addEventListener('click', () => {
      const shown = new Set(state.people.map((p) => p.id));
      const options = state.allEmps.filter((e) => !shown.has(e.id));
      if (!options.length) return toast('Everyone you can see is already on this sheet.', 'bad');
      const m = modal('Add a person to this week', `<form class="form"><label>Person<select name="p">${options.map((o) => `<option value="${o.id}">${esc(o.full_name)} · ${esc(o.position)}${o.home_store_id ? ` · ${esc(ctx.stores.find((s) => s.id === o.home_store_id)?.name ?? '')}` : ''}</option>`).join('')}</select></label>
        <div class="actions"><button class="btn primary">Add row</button></div></form>`);
      m.el.querySelector('form')!.addEventListener('submit', (ev) => {
        ev.preventDefault();
        extra.push(String(new FormData(ev.target as HTMLFormElement).get('p')));
        m.close();
        load();
      });
    });

    load();
  },
};

function shiftHour(t: string, d: number) {
  const h = (Number(t.slice(0, 2)) + d + 24) % 24;
  return `${String(h).padStart(2, '0')}${t.slice(2, 5)}`;
}
