// Recommended Roster (5.5) and Sales data setup.
import { sb, q, rpc, wibDate, weekStart, addDays, dayLabel, type Row } from '../supa';
import { esc, icon, toast, fail, empty, busy, exportExcel, modal } from '../ui';
import { rp } from '../requests';
import { storeSelect, setParams, type Page, type Ctx } from './pages';
import {
  recommend, planWindow, placeBreaks, heads, paidHours, planHours, planCost, planRevenue, breakCount, hh,
  type Settings, type DayPlan, type HourSales, type Shift,
} from '../roster';

export async function loadRosterSettings(): Promise<Settings> {
  const rows = await q<Row[]>(sb.from('app_settings').select('key, value').in('key', ['roster_items_per_person', 'roster_labour_cap_pct', 'hourly_wage', 'paid_leave_hours']));
  const v = (k: string) => rows.find((r) => r.key === k)?.value;
  return { itemsPerPerson: Number(v('roster_items_per_person') ?? 8), capPct: Number(v('roster_labour_cap_pct') ?? 25), wage: v('hourly_wage') ?? { PT: 22000, FT: 26000 }, leaveHours: Number(v('paid_leave_hours') ?? 8) };
}

const RANK: Record<string, number> = { Captain: 0, FT: 1, JB: 2, PT: 3, Intern: 4 };

export const rosterPage: Page = {
  key: 'roster', title: 'Recommended Roster', icon: 'wand', section: 'Shift & Attendance',
  render(el, ctx: Ctx, params) {
    let store = params.get('store') || ctx.scopeStores.find((s) => !s.is_test)?.id || '';
    let week = weekStart(params.get('week') || addDays(wibDate(), 7));
    let day = Number(params.get('day')) || 1;
    let tab = params.get('tab') || 'plan';
    let settings: Settings;
    let hoursRows: Row[] = [];
    let people: Row[] = [];
    let leaveDays: Row[] = [];
    const profiles = new Map<number, { rows: HourSales[]; days: number }>();
    const plans = new Map<number, DayPlan>();

    el.innerHTML = `<div class="toolbar">${storeSelect(ctx, store)}
      <div class="seg"><button class="icon-btn" data-wk="-7" aria-label="Previous week">${icon('left')}</button><b data-range></b><button class="icon-btn" data-wk="7" aria-label="Next week">${icon('right')}</button></div>
      <span class="grow"></span><button class="btn sm" data-set>${icon('info')}Rules</button></div>
      <div class="tabs" data-tabs></div><div data-body></div>`;
    const body = el.querySelector<HTMLElement>('[data-body]')!;
    el.querySelector<HTMLSelectElement>('select[name=store]')!.addEventListener('change', (e) => { store = (e.target as HTMLSelectElement).value; reload(); });
    el.querySelectorAll<HTMLButtonElement>('[data-wk]').forEach((b) => b.addEventListener('click', () => { week = addDays(week, Number(b.dataset.wk)); reload(); }));
    el.querySelector('[data-set]')!.addEventListener('click', () => modal('How the roster is worked out', `<div class="detail small">
      <p>Sales are the average of the last 4 same weekdays with data (see Setup → Sales Data).</p>
      <ul><li>One person for every <b>${settings.itemsPerPerson} items</b> sold in an hour.</li>
      <li>Capped so that wages stay within <b>${settings.capPct}%</b> of that hour’s sales, but the store is never left with nobody.</li>
      <li>The planned window is 1 hour before opening to 1 hour after closing.</li>
      <li>Hours are grouped into shifts of <b>5–8 hours on site</b>. 8-hour shifts go to full-timers (FT, Captain); shorter ones to PT and JB.</li>
      <li>Breaks follow the break rule and go at the shift’s quietest hour that doesn’t leave the bar short.</li></ul>
      <p class="muted">Hourly wages used for the wage %: ${Object.entries(settings.wage).map(([k, v]) => `${esc(k)} ${rp(v)}`).join(' · ')}.</p></div>`));

    const date = (d = day) => addDays(week, d - 1);
    const sname = (id: string) => ctx.stores.find((s) => s.id === id)?.name ?? '';

    async function reload() {
      setParams('roster', { store, week, day: String(day), tab });
      el.querySelector('[data-range]')!.textContent = `${dayLabel(week, { day: 'numeric', month: 'short' })} – ${dayLabel(addDays(week, 6), { day: 'numeric', month: 'short' })}`;
      profiles.clear(); plans.clear();
      body.innerHTML = empty('Loading…');
      if (!store) return void (body.innerHTML = empty('No stores in your scope.'));
      try {
        const [s, hrs, emps, moves, leave, ...prof] = await Promise.all([
          loadRosterSettings(),
          q<Row[]>(sb.from('store_hours').select('*').eq('store_id', store)),
          q<Row[]>(sb.from('employees').select('id, full_name, position, home_store_id').eq('active', true).eq('kind', 'barista').order('full_name')),
          q<Row[]>(sb.from('manpower_moves').select('employee_id, start_date, end_date').eq('kind', 'temporary').eq('status', 'active').eq('to_store_id', store).lte('start_date', addDays(week, 6)).gte('end_date', week)),
          q<Row[]>(sb.from('leave_requests').select('employee_id, start_date, end_date').eq('status', 'approved').lte('start_date', addDays(week, 6)).gte('end_date', week)),
          ...[1, 2, 3, 4, 5, 6, 7].map((d) => rpc<Row[]>('sales_profile', { p_store: store, p_isodow: d })),
        ]);
        settings = s; hoursRows = hrs; leaveDays = leave;
        people = emps.filter((e) => e.home_store_id === store || moves.some((m) => m.employee_id === e.id))
          .sort((a, b) => (RANK[a.position] ?? 9) - (RANK[b.position] ?? 9) || a.full_name.localeCompare(b.full_name));
        prof.forEach((rows, i) => profiles.set(i + 1, { rows: rows.map((r) => ({ hour: r.hour, items: Number(r.items), revenue: Number(r.revenue) })), days: rows[0]?.days ?? 0 }));
        drawTabs();
      } catch (e) { fail(body, e); }
    }

    const available = (d: number) => {
      const dt = date(d);
      return people.filter((p) => !leaveDays.some((l) => l.employee_id === p.id && l.start_date <= dt && l.end_date >= dt))
        .filter((p) => p.home_store_id === store || true);
    };
    function planFor(d: number, fresh = false): DayPlan {
      if (!fresh && plans.has(d)) return plans.get(d)!;
      const h = hoursRows.find((x) => x.isodow === d);
      const win = planWindow(h?.open_time ?? null, h?.close_time ?? null, !!h?.closed);
      const p = recommend(win, profiles.get(d)?.rows ?? [], settings, available(d).map((x) => ({ id: x.id, position: x.position })));
      plans.set(d, p);
      return p;
    }

    function drawTabs() {
      const t = el.querySelector<HTMLElement>('[data-tabs]')!;
      t.innerHTML = [1, 2, 3, 4, 5, 6, 7].map((d) => `<button class="tab ${tab === 'plan' && d === day ? 'on' : ''}" data-day="${d}">${esc(dayLabel(date(d), { weekday: 'short', day: 'numeric' }))}</button>`).join('')
        + `<button class="tab ${tab === 'compare' ? 'on' : ''}" data-cmp>Recommended vs Scheduled</button>`;
      t.querySelectorAll<HTMLButtonElement>('[data-day]').forEach((b) => b.addEventListener('click', () => { tab = 'plan'; day = Number(b.dataset.day); setParams('roster', { store, week, day: String(day), tab }); drawTabs(); }));
      t.querySelector('[data-cmp]')!.addEventListener('click', () => { tab = 'compare'; setParams('roster', { store, week, day: String(day), tab }); drawTabs(); });
      if (tab === 'compare') compare(); else drawDay();
    }

    function drawDay() {
      const plan = planFor(day);
      const dt = date(day);
      const prof = profiles.get(day)!;
      if (!plan.window) return void (body.innerHTML = empty(`${sname(store)} is closed on ${dayLabel(dt, { weekday: 'long' })}.`));
      const [w0, w1] = plan.window;
      const onFloor = heads(plan.window, plan.shifts);
      const rev = planRevenue(plan), cost = planCost(plan, settings);
      const pct = rev ? (cost / rev) * 100 : 0;
      const short = onFloor.map((n, i) => n < plan.need[i]).filter(Boolean).length;
      const pool = available(day);
      const opts = (sel: number, from: number, to: number) => { let o = ''; for (let h = from; h <= to; h++) o += `<option value="${h}" ${h === sel ? 'selected' : ''}>${hh(h)}</option>`; return o; };
      body.innerHTML = `${prof.days ? '' : `<div class="note warn">No sales data for ${esc(dayLabel(dt, { weekday: 'long' }))}s yet, so every hour gets the minimum of one person. Add sales on Setup → Sales Data.</div>`}
        <div class="kpis four">
          <div class="kpi"><span>Paid hours</span><b>${planHours(plan)}</b></div>
          <div class="kpi"><span>Expected sales</span><b>${rp(Math.round(rev))}</b></div>
          <div class="kpi"><span>Wage cost</span><b>${rp(Math.round(cost))}</b></div>
          <div class="kpi ${pct > settings.capPct ? 'warn' : ''}"><span>Wage % (limit ${settings.capPct}%)</span><b>${pct.toFixed(1)}%</b></div>
        </div>
        <div class="card"><div class="chart-h"><h2>People on the floor vs needed</h2>
          <div class="legend"><span><i class="sw floor"></i>On the floor (after breaks)</span><span><i class="sw need"></i>Needed for sales</span></div></div>
          ${chart(plan, onFloor)}
          ${plan.shifts.some((x) => !x.employeeId) ? `<p class="small warn-t">${icon('info')} ${plan.shifts.filter((x) => !x.employeeId).length} shift(s) have nobody: this store has ${pool.length} people free that day. Lend someone with Manpower Movement.</p>` : ''}
          <p class="small ${short ? 'warn-t' : 'muted'}">${short ? `${icon('info')} ${short} hour${short === 1 ? '' : 's'} below what sales need.` : `${icon('check')} Every hour has what sales need.`} ${prof.days ? `Based on ${prof.days} past ${esc(dayLabel(dt, { weekday: 'long' }))}${prof.days === 1 ? '' : 's'}.` : ''}</p></div>
        <div class="card flush mt"><div class="tbl-wrap"><table class="tbl edit"><thead><tr><th>Person</th><th>Start</th><th>End</th><th>On site</th><th>Break</th><th class="r">Paid</th><th></th></tr></thead><tbody>
          ${plan.shifts.map((s) => `<tr data-id="${s.id}">
            <td><select class="sel" name="emp"><option value="">— Pick someone —</option>${pool.map((p) => `<option value="${p.id}" ${p.id === s.employeeId ? 'selected' : ''}>${esc(p.full_name)} · ${esc(p.position)}${p.home_store_id !== store ? ' (lent)' : ''}</option>`).join('')}</select></td>
            <td><select class="sel short" name="start">${opts(s.start, w0, w1 - 1)}</select></td>
            <td><select class="sel short" name="end">${opts(s.end, w0 + 1, w1)}</select></td>
            <td>${s.end - s.start} h${s.end - s.start < 5 || s.end - s.start > 8 ? ` <span class="pill warn">not 5–8 h</span>` : ''}</td>
            <td class="small">${s.breaks.length ? s.breaks.map((b) => hh(b)).join(' · ') : '<span class="muted">No break</span>'}</td>
            <td class="r">${paidHours(s)} h</td>
            <td class="r"><button class="icon-btn" data-rm aria-label="Remove shift">${icon('trash')}</button></td></tr>`).join('')}
        </tbody></table></div></div>
        <div class="toolbar mt"><button class="btn sm" data-add>${icon('plus')}Add shift</button><button class="btn sm" data-reset>${icon('refresh')}Back to recommended</button><span class="grow"></span>
          <button class="btn primary" data-send ${dt < wibDate() ? 'disabled' : ''}>${icon('calendar')}Send to work schedule</button></div>
        <p class="muted small">Sending writes these shifts onto the Work Schedule for ${esc(dayLabel(dt, { weekday: 'long', day: 'numeric', month: 'short' }))}, replacing what the chosen people had that day. You can still edit it there.</p>`;
      const changed = () => { placeBreaks(plan); drawDay(); };
      body.querySelectorAll<HTMLTableRowElement>('tr[data-id]').forEach((tr) => {
        const s = plan.shifts.find((x) => x.id === Number(tr.dataset.id))!;
        tr.querySelector<HTMLSelectElement>('[name=emp]')!.addEventListener('change', (e) => {
          const id = (e.target as HTMLSelectElement).value || null;
          const other = plan.shifts.find((x) => x !== s && x.employeeId === id);
          if (id && other) return toast('That person already has a shift this day.', 'bad'), drawDay();
          s.employeeId = id; s.position = pool.find((p) => p.id === id)?.position ?? (s.end - s.start >= 8 ? 'FT' : 'PT'); changed();
        });
        tr.querySelector<HTMLSelectElement>('[name=start]')!.addEventListener('change', (e) => { const v = Number((e.target as HTMLSelectElement).value); if (v >= s.end) return toast('Start must be before the end.', 'bad'), drawDay(); s.start = v; changed(); });
        tr.querySelector<HTMLSelectElement>('[name=end]')!.addEventListener('change', (e) => { const v = Number((e.target as HTMLSelectElement).value); if (v <= s.start) return toast('End must be after the start.', 'bad'), drawDay(); s.end = v; changed(); });
        tr.querySelector('[data-rm]')!.addEventListener('click', () => { plan.shifts.splice(plan.shifts.indexOf(s), 1); changed(); });
      });
      body.querySelector('[data-add]')!.addEventListener('click', () => {
        const st = Math.min(w1 - 5, w0 + 4);
        plan.shifts.push({ id: Date.now(), start: st, end: st + 5, employeeId: null, position: 'PT', breaks: [] } as Shift);
        changed();
      });
      body.querySelector('[data-reset]')!.addEventListener('click', () => { planFor(day, true); drawDay(); });
      body.querySelector<HTMLButtonElement>('[data-send]')!.addEventListener('click', async (e) => {
        const missing = plan.shifts.filter((s) => !s.employeeId).length;
        if (missing && !confirm(`${missing} shift${missing === 1 ? ' has' : 's have'} nobody picked and will be skipped. Send the rest?`)) return;
        const b = e.currentTarget as HTMLButtonElement;
        busy(b, true, 'Sending…');
        try {
          const n = await rpc<number>('apply_roster_day', { p_store: store, p_date: dt, p_shifts: plan.shifts.filter((s) => s.employeeId).map((s) => ({ employee_id: s.employeeId, start: hh(s.start), end: hh(s.end) })) });
          toast(`${n} shift${n === 1 ? '' : 's'} written to the Work Schedule.`);
        } catch (err) { toast((err as Error).message, 'bad'); }
        busy(b, false);
      });
    }

    // Bars: people on the floor; tick: people needed. One axis (headcount).
    function chart(plan: DayPlan, onFloor: number[]) {
      const n = plan.need.length, max = Math.max(1, ...plan.need, ...onFloor);
      const W = 720, H = 200, padL = 28, padB = 26, bw = (W - padL) / n, scale = (H - padB - 10) / max;
      let grid = '';
      for (let v = 0; v <= max; v++) grid += `<line x1="${padL}" x2="${W}" y1="${H - padB - v * scale}" y2="${H - padB - v * scale}" class="g"/><text x="${padL - 6}" y="${H - padB - v * scale + 4}" class="ax" text-anchor="end">${v}</text>`;
      const bars = plan.need.map((need, i) => {
        const x = padL + i * bw, f = onFloor[i], hTop = H - padB - f * scale;
        const short = f < need;
        const tip = `${hh(plan.window![0] + i)} · ${Math.round(plan.items[i])} items · needs ${need} · ${f} on the floor${short ? ' (short)' : ''}`;
        return `<g class="hit"><title>${esc(tip)}</title><rect x="${x}" y="0" width="${bw}" height="${H - padB}" class="hov"/>
          ${f ? `<path d="M${x + 3},${H - padB} V${hTop + 4} q0,-4 4,-4 h${bw - 14} q4,0 4,4 V${H - padB} Z" class="bar"/>` : ''}
          <line x1="${x + 2}" x2="${x + bw - 2}" y1="${H - padB - need * scale}" y2="${H - padB - need * scale}" class="need"/>
          ${short ? `<text x="${x + bw / 2}" y="${H - padB - need * scale - 5}" class="short" text-anchor="middle">!</text>` : ''}
          ${i % 2 === 0 ? `<text x="${x + bw / 2}" y="${H - 8}" class="ax" text-anchor="middle">${String((plan.window![0] + i) % 24).padStart(2, '0')}</text>` : ''}</g>`;
      }).join('');
      return `<svg class="rchart" viewBox="0 0 ${W} ${H}" role="img" aria-label="People on the floor and people needed, by hour">${grid}${bars}</svg>`;
    }

    async function compare() {
      body.innerHTML = empty('Loading…');
      try {
        const sched = await rpc<Row[]>('schedule_week', { p_store: store, p_week: week });
        const rows = [1, 2, 3, 4, 5, 6, 7].map((d) => {
          const p = planFor(d);
          const dt = date(d);
          const s = sched.filter((c) => c.work_date === dt && !c.is_day_off);
          const sh = s.reduce((t, c) => t + (c.planned_minutes ?? 0), 0) / 60;
          return { d, dt, closed: !p.window, rec: planHours(p), sched: sh, people: s.length, recPeople: p.shifts.length };
        });
        const tot = rows.reduce((a, r) => ({ rec: a.rec + r.rec, sched: a.sched + r.sched }), { rec: 0, sched: 0 });
        body.innerHTML = `<div class="toolbar"><span class="grow"></span><button class="btn sm" data-xls>${icon('download')}Excel</button></div>
          <div class="card flush"><div class="tbl-wrap"><table class="tbl"><thead><tr><th>Day</th><th class="r">Recommended hours</th><th class="r">Scheduled hours</th><th class="r">Difference</th><th class="r">Shifts (rec. / sched.)</th><th></th></tr></thead><tbody>
          ${rows.map((r) => `<tr><td><b>${esc(dayLabel(r.dt))}</b></td>${r.closed ? '<td colspan="4" class="muted">Closed</td><td></td>' : `
            <td class="r">${r.rec.toFixed(1)}</td><td class="r">${r.sched.toFixed(1)}</td>
            <td class="r ${Math.abs(r.sched - r.rec) >= 4 ? (r.sched > r.rec ? 'warn-t' : 'bad-t') : ''}"><b>${r.sched - r.rec > 0 ? '+' : ''}${(r.sched - r.rec).toFixed(1)}</b></td>
            <td class="r">${r.recPeople} / ${r.people}</td><td class="r"><button class="btn sm" data-open="${r.d}">Open day</button></td>`}</tr>`).join('')}
          <tr class="tot"><td><b>Week</b></td><td class="r"><b>${tot.rec.toFixed(1)}</b></td><td class="r"><b>${tot.sched.toFixed(1)}</b></td><td class="r"><b>${tot.sched - tot.rec > 0 ? '+' : ''}${(tot.sched - tot.rec).toFixed(1)}</b></td><td></td><td></td></tr>
          </tbody></table></div></div>
          <p class="muted small">Paid hours (shift minus breaks). Plus = more rostered than sales call for; minus = fewer. A difference of 4 hours or more is highlighted.</p>`;
        body.querySelectorAll<HTMLButtonElement>('[data-open]').forEach((b) => b.addEventListener('click', () => { tab = 'plan'; day = Number(b.dataset.open); drawTabs(); }));
        body.querySelector('[data-xls]')!.addEventListener('click', () => exportExcel(`recommended_vs_scheduled_${week}`, 'Hours', rows.map((r) => ({
          Store: sname(store), Date: r.dt, Closed: r.closed ? 'Yes' : '', 'Recommended hours': +r.rec.toFixed(1), 'Scheduled hours': +r.sched.toFixed(1), Difference: +(r.sched - r.rec).toFixed(1),
        }))));
      } catch (e) { fail(body, e); }
    }
    void breakCount;
    reload();
  },
};

// ── Sales Data (setup) ──────────────────────────────────────────────────
export const salesPage: Page = {
  key: 'sales', title: 'Sales Data', icon: 'bars', section: 'Setup',
  render(el, ctx) {
    el.innerHTML = `<div class="grid2"><div><div class="card flush"><div class="tbl-wrap" data-list></div></div>
        <div class="card mt"><h2>Import sales by hour</h2>
        <p class="muted small">A CSV file with the columns <code>store_code, date, hour, items, revenue</code> (date as YYYY-MM-DD, hour 0–23, revenue in Rupiah). Rows for the same store, date and hour are replaced.</p>
        <div class="file-pick"><label class="btn">${icon('download')}Choose CSV<input type="file" accept=".csv,text/csv" data-csv></label><span class="small muted" data-st></span></div></div></div>
      <div class="card"><h2>Roster rules</h2><form class="form" data-f>
        <div class="row2"><label>Items per person per hour<input type="number" name="ipp" min="1" max="100" required></label>
        <label>Wage limit (% of sales)<input type="number" name="cap" min="1" max="100" step="0.5" required></label></div>
        <h4>Hourly wage (Rp)</h4><div class="row3">${['PT', 'JB', 'Intern', 'FT', 'Captain'].map((p) => `<label>${p}<input type="number" name="w_${p}" min="0" step="500" required></label>`).join('')}</div>
        <label>Hours a paid leave day counts for (earnings)<input type="number" name="leave_h" min="0" max="12" step="0.5" required></label>
        <div class="actions"><button class="btn primary">Save rules</button></div></form>
        <p class="muted small">Used by the Recommended Roster: one person per this many items in an hour, capped so wages stay within the limit. Wages and leave hours also give the earnings on Labor Cost and Payroll.</p></div></div>`;
    const list = el.querySelector<HTMLElement>('[data-list]')!;
    async function load() {
      try {
        const [rows, s] = await Promise.all([rpc<Row[]>('sales_overview'), loadRosterSettings()]);
        list.innerHTML = `<table class="tbl"><thead><tr><th>Store</th><th class="r">Days (90 d)</th><th>Latest day</th><th class="r">Items</th><th class="r">Sales</th></tr></thead><tbody>
          ${rows.map((r) => `<tr><td><b>${esc(r.store_name)}</b></td><td class="r">${r.days}</td><td>${r.last_date ? esc(dayLabel(r.last_date)) : '<span class="bad-t">No data</span>'}</td><td class="r">${r.items ?? 0}</td><td class="r">${rp(r.revenue ?? 0)}</td></tr>`).join('')}</tbody></table>`;
        const f = el.querySelector<HTMLFormElement>('[data-f]')!;
        (f.elements.namedItem('ipp') as HTMLInputElement).value = String(s.itemsPerPerson);
        (f.elements.namedItem('cap') as HTMLInputElement).value = String(s.capPct);
        for (const p of ['PT', 'JB', 'Intern', 'FT', 'Captain']) (f.elements.namedItem(`w_${p}`) as HTMLInputElement).value = String(s.wage[p] ?? '');
        (f.elements.namedItem('leave_h') as HTMLInputElement).value = String(s.leaveHours ?? 8);
      } catch (e) { fail(list, e); }
    }
    el.querySelector<HTMLFormElement>('[data-f]')!.addEventListener('submit', async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target as HTMLFormElement);
      try {
        await rpc('save_setting', { p_key: 'roster_items_per_person', p_value: Number(fd.get('ipp')) });
        await rpc('save_setting', { p_key: 'roster_labour_cap_pct', p_value: Number(fd.get('cap')) });
        await rpc('save_setting', { p_key: 'hourly_wage', p_value: Object.fromEntries(['PT', 'JB', 'Intern', 'FT', 'Captain'].map((p) => [p, Number(fd.get(`w_${p}`))])) });
        await rpc('save_setting', { p_key: 'paid_leave_hours', p_value: Number(fd.get('leave_h')) });
        toast('Rules saved.');
      } catch (err) { toast((err as Error).message, 'bad'); }
    });
    el.querySelector<HTMLInputElement>('[data-csv]')!.addEventListener('change', async (e) => {
      const file = (e.target as HTMLInputElement).files?.[0];
      const st = el.querySelector('[data-st]')!;
      if (!file) return;
      try {
        const lines = (await file.text()).split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
        const head = lines[0].toLowerCase().split(',').map((x) => x.trim());
        const col = (n: string) => head.indexOf(n);
        if (['store_code', 'date', 'hour', 'items'].some((n) => col(n) < 0)) throw new Error('The first line must name the columns: store_code, date, hour, items, revenue');
        const byCode = new Map(ctx.scopeStores.map((s) => [String(s.code).toUpperCase(), s.id]));
        const rows: Row[] = []; const bad: number[] = [];
        lines.slice(1).forEach((l, i) => {
          const c = l.split(',').map((x) => x.trim());
          const sid = byCode.get(c[col('store_code')]?.toUpperCase());
          const h = Number(c[col('hour')]), it = Number(c[col('items')]), rev = col('revenue') >= 0 ? Number(c[col('revenue')] || 0) : 0;
          if (!sid || !/^\d{4}-\d{2}-\d{2}$/.test(c[col('date')]) || !(h >= 0 && h <= 23) || !(it >= 0)) bad.push(i + 2);
          else rows.push({ store_id: sid, sale_date: c[col('date')], hour: h, items: Math.round(it), revenue: Math.round(rev) });
        });
        if (!rows.length) throw new Error('No usable rows found.');
        st.textContent = `Importing ${rows.length} rows…`;
        for (let i = 0; i < rows.length; i += 500) await q(sb.from('store_sales_hourly').upsert(rows.slice(i, i + 500)));
        st.textContent = '';
        toast(`${rows.length} rows imported${bad.length ? `; ${bad.length} skipped (lines ${bad.slice(0, 5).join(', ')}${bad.length > 5 ? '…' : ''})` : ''}.`, bad.length ? 'bad' : 'ok');
        load();
      } catch (err) { st.textContent = ''; toast((err as Error).message, 'bad'); }
      (e.target as HTMLInputElement).value = '';
    });
    load();
  },
};
