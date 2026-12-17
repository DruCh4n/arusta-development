import QRCode from 'qrcode';
import { rpc, wibDate, addDays, wibTime, type Row } from '../supa';
import { esc, modal, pill, toast, fail, empty } from '../ui';
import { storeSelect, setParams, type Page } from './pages';

export const clockPage: Page = {
  key: 'clock', title: 'Store Clock In / Out', icon: 'clock', section: 'Shift & Attendance',
  render(el, ctx, params) {
    let store = params.get('store') || ctx.scopeStores[0]?.id || '';
    el.innerHTML = `<div class="counter">
      <div class="counter-head">${ctx.scopeStores.length > 1 ? storeSelect(ctx, store) : `<h2>${esc(ctx.scopeStores[0]?.name ?? 'No store')}</h2>`}
        <div class="big-clock" data-now></div></div>
      <p class="muted">Tap your name, then scan the code with <b>your own phone</b>.</p>
      <div class="name-grid" data-list></div></div>`;
    const list = el.querySelector<HTMLElement>('[data-list]')!;
    el.querySelector('select')?.addEventListener('change', (e) => { store = (e.target as HTMLSelectElement).value; load(); });

    const tick = () => (el.querySelector('[data-now]')!.textContent = wibTime(new Date().toISOString()) + ' WIB');
    tick();

    async function load() {
      if (!store) return (list.innerHTML = empty('No store in your scope.'));
      setParams('clock', { store });
      try {
        // Today plus last night's overnight shifts
        const rows = await rpc<Row[]>('attendance_days', { p_from: addDays(wibDate(), -1), p_to: wibDate(), p_store: store, p_include_test: true });
        const now = Date.now();
        const open = rows.filter((r) => r.sched_start && r.status !== 'Day Off'
          && now >= Date.parse(r.sched_start) - 60 * 60_000 && now <= Date.parse(r.sched_end) + 60 * 60_000);
        const later = rows.filter((r) => r.work_date === wibDate() && r.sched_start && Date.parse(r.sched_start) - 60 * 60_000 > now);
        list.innerHTML = (open.length
          ? open.map((r) => `<button class="name-btn" data-emp="${r.employee_id}"><b>${esc(r.full_name)}</b><small>${esc(r.shift_label)}</small>${pill(r.status)}</button>`).join('')
          : empty('Nobody can clock right now. Clock-in opens 60 minutes before a shift.'))
          + (later.length ? `<div class="later muted small">Later today: ${later.map((r) => `${esc(r.full_name.split(' ')[0])} ${wibTime(r.sched_start)}`).join(' · ')}</div>` : '');
        list.querySelectorAll<HTMLButtonElement>('[data-emp]').forEach((b) => b.addEventListener('click', () => issue(b.dataset.emp!)));
      } catch (e) { fail(list, e); }
    }

    async function issue(emp: string) {
      try {
        const [r] = await rpc<Row[]>('issue_clock_code', { p_employee: emp, p_store: store });
        const url = `${location.origin}${location.pathname}#/m/clock?c=${r.code}`;
        const svg = await QRCode.toString(url, { type: 'svg', margin: 1, width: 260, errorCorrectionLevel: 'M' });
        const m = modal(r.employee_name, `<div class="code-box"><div class="qr">${svg}</div>
          <div class="code">${esc(r.code)}</div><p class="muted">${esc(r.shift_label)} · scan with your phone camera, or type the code in the Arusta app.</p>
          <p class="countdown" data-cd></p></div>`, { onClose: () => { clearInterval(t); load(); } });
        const end = Date.parse(r.expires_at);
        const cd = m.el.querySelector<HTMLElement>('[data-cd]')!;
        const t = window.setInterval(() => {
          const s = Math.max(0, Math.round((end - Date.now()) / 1000));
          cd.textContent = s ? `Expires in ${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}` : 'Expired. Tap your name again.';
          if (!s) clearInterval(t);
        }, 500);
      } catch (e) { toast((e as Error).message, 'bad'); }
    }

    load();
    const t1 = window.setInterval(tick, 1000);
    const t2 = window.setInterval(load, 60_000);
    return () => { clearInterval(t1); clearInterval(t2); };
  },
};
