import { rpc, wibDate, wibTime, type Row } from '../supa';
import { esc, pill, fail, empty } from '../ui';
import { storeSelect, type Page } from './pages';

const ORDER = ['Clocked In', 'Late', 'Not in yet', 'Absent', 'Incomplete', 'GPS Issue', 'Present', 'Scheduled', 'Day Off'];

export const homePage: Page = {
  key: 'home', title: 'Today', icon: 'home', section: 'Today',
  render(el, ctx, params) {
    let store = params.get('store') ?? '';
    el.innerHTML = `<div class="toolbar">${storeSelect(ctx, store, { all: true })}<span class="grow"></span><span class="muted tiny" data-upd></span></div>
      <div class="kpis" data-kpis></div>
      <div class="grid2">
        <div class="card"><h2>Today on the floor</h2><div data-floor></div></div>
        <div class="card"><h2>Waiting for you</h2><div data-wait></div>
          <h2 class="mt">Needs attention</h2><div data-att></div></div>
      </div>`;
    const sel = el.querySelector<HTMLSelectElement>('select')!;
    sel.addEventListener('change', () => { store = sel.value; load(); });

    const row = (key: string, label: string, n: number | undefined, qs = '') => ctx.me.pages.includes(key)
      ? `<a class="wait-row" href="#/${key}${qs}"><span>${esc(label)}</span><b class="${n ? 'warn' : ''}">${n ?? 0}</b></a>` : '';
    async function load() {
      try {
        const today = wibDate();
        const [rows, badges, att, hire] = await Promise.all([
          rpc<Row[]>('attendance_days', { p_from: today, p_to: today, p_store: store || null }),
          rpc<Row[]>('my_badges'),
          rpc<Row[]>('needs_attention').catch(() => [] as Row[]),
          rpc<Row[]>('people_badges').catch(() => [] as Row[]),
        ]);
        const scoped = rows.filter((r) => ctx.scopeStores.some((s) => s.id === r.store_id) || !r.store_id);
        const count = (s: string) => scoped.filter((r) => r.status === s).length;
        const onShift = scoped.filter((r) => r.status !== 'Day Off');
        const tiles: [string, number, string][] = [
          ['Rostered today', onShift.length, ''],
          ['In now', count('Clocked In') + count('GPS Issue'), 'Clocked In'],
          ['Late', scoped.filter((r) => r.is_late).length, 'Late'],
          ['Not in yet', count('Not in yet'), 'Not in yet'],
          ['Absent', count('Absent'), 'Absent'],
          ['Done', count('Present'), 'Present'],
        ];
        const link = (status: string) => `#/attendance?from=${today}&to=${today}${store ? `&store=${store}` : ''}${status ? `&status=${encodeURIComponent(status)}` : ''}`;
        el.querySelector('[data-kpis]')!.innerHTML = tiles
          .map(([label, n, st]) => `<a class="kpi ${st === 'Absent' && n ? 'bad' : st === 'Not in yet' && n ? 'warn' : ''}" href="${link(st)}"><span>${esc(label)}</span><b>${n}</b></a>`)
          .join('');

        const byStore = new Map<string, Row[]>();
        for (const r of scoped.sort((a, b) => ORDER.indexOf(a.status) - ORDER.indexOf(b.status) || String(a.sched_start).localeCompare(String(b.sched_start)))) {
          const k = r.store_name ?? 'Head office';
          byStore.set(k, [...(byStore.get(k) ?? []), r]);
        }
        el.querySelector('[data-floor]')!.innerHTML = byStore.size
          ? [...byStore.entries()].map(([name, list]) => `<h3 class="store-h">${esc(name)} <span class="muted">${list.filter((r) => r.status !== 'Day Off').length} on shift</span></h3>
              <table class="tbl compact"><tbody>${list.map((r) => `<tr>
                <td>${esc(r.full_name)} <span class="muted tiny">${esc(r.emp_position)}</span></td>
                <td class="muted">${esc(r.shift_label ?? '')}</td>
                <td>${r.in_at ? `in ${wibTime(r.in_at)}` : ''}${r.out_at ? ` · out ${wibTime(r.out_at)}` : ''}</td>
                <td class="r">${pill(r.status)}${r.is_late && r.status !== 'Late' ? ' ' + pill('Late') : ''}</td></tr>`).join('')}</tbody></table>`).join('')
          : empty('Nobody is rostered today in these stores.');

        const b = badges[0] ?? { review: 0, corrections: 0, leave: 0, claims: 0 };
        const h = hire[0] ?? {};
        el.querySelector('[data-wait]')!.innerHTML = `<a class="wait-row" href="#/review"><span>Punches to review</span><b class="${b.review ? 'warn' : ''}">${b.review}</b></a>
          <a class="wait-row" href="#/corrections"><span>Attendance corrections</span><b class="${b.corrections ? 'warn' : ''}">${b.corrections}</b></a>
          ${ctx.me.pages.includes('shift-changes') ? `<a class="wait-row" href="#/shift-changes"><span>Shift changes</span><b class="${b.shifts ? 'warn' : ''}">${b.shifts ?? 0}</b></a>` : ''}
          ${ctx.me.pages.includes('leave') ? `<a class="wait-row" href="#/leave"><span>Leave requests</span><b class="${b.leave ? 'warn' : ''}">${b.leave}</b></a>` : ''}
          ${ctx.me.pages.includes('claims') ? `<a class="wait-row" href="#/claims"><span>Claims</span><b class="${b.claims ? 'warn' : ''}">${b.claims}</b></a>` : ''}
          ${row('promotions', 'Promotions', b.promotions)}${row('data-updates', 'Data updates', b.data_changes)}
          ${row('photo-requests', 'Profile photos', b.photos)}${row('assets', 'Asset requests', b.asset_requests, '?tab=requests')}
          ${row('recruitment', 'New applicants', h.applications)}${row('onboarding', 'Onboarding forms to review', h.onboarding)}
          ${row('probation-reviews', 'Probations ready to decide', h.reviews)}${row('outbox', 'Messages to send', h.outbox)}`;
        const a = att[0] ?? {};
        const attRows = [row('contracts', 'Contracts ending (30 days)', a.contracts_due, '?tab=due'), row('contracts', 'Probations ending (30 days)', a.probations_due, '?tab=due'),
          row('certificates', 'Certificates expiring', a.certificates_expiring), row('offboarding', 'Leavers not cleared', a.leavers_open)].filter(Boolean);
        el.querySelector('[data-att]')!.innerHTML = attRows.length ? attRows.join('') : '<div class="muted small">Nothing for your role here.</div>';
        el.querySelector('[data-upd]')!.textContent = `Updated ${wibTime(new Date().toISOString())} WIB`;
      } catch (e) {
        fail(el.querySelector('[data-floor]')!, e);
      }
    }
    load();
    const t = window.setInterval(load, 60_000);
    return () => clearInterval(t);
  },
};
