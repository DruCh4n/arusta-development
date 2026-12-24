import { sb, q, type Row } from '../supa';
import { esc, icon, fail, empty } from '../ui';
import type { Page } from '../web/pages';
import { posStores, SHOP_TYPES, CASHIER_COLS } from './common';

// POS overview. Sales figures arrive with the till (step 3) and reports (step 6).
export const posHomePage: Page = {
  key: 'pos-home', title: 'POS Today', icon: 'home', section: 'Overview', area: 'pos',
  async render(el, ctx) {
    el.innerHTML = `<div data-body>${empty('Loading…')}</div>`;
    const body = el.querySelector<HTMLElement>('[data-body]')!;
    try {
      const [stores, settings, cashiers, emps, prods] = await Promise.all([
        posStores(ctx),
        q<Row[]>(sb.from('pos_settings').select('*')),
        q<Row[]>(sb.from('pos_cashiers').select(CASHIER_COLS)),
        q<Row[]>(sb.from('employees').select('id, home_store_id, active').eq('active', true)),
        q<Row[]>(sb.from('pos_products').select('id').eq('active', true).eq('on_menu', true).limit(1)),
      ]);
      const on = stores.filter((s) => s.settings?.enabled);
      const storeOf = (id: string) => emps.find((e) => e.id === id)?.home_store_id;
      const inStore = (sid: string) => cashiers.filter((c) => storeOf(c.employee_id) === sid && c.can_sell);
      const withPin = (sid: string) => inStore(sid).filter((c) => c.pin_set_at).length;
      const sellers = on.reduce((n, s) => n + inStore(s.id).length, 0);
      const ready = on.reduce((n, s) => n + withPin(s.id), 0);
      const can = (k: string) => ctx.me.pages.includes(k);
      const st = settings[0];

      const steps = [
        { done: !!st, label: 'Shop settings: tax, service charge, payment methods, receipt text', link: 'pos-settings' },
        { done: on.length > 0, label: 'Switch POS on for your shops', link: 'pos-settings' },
        { done: ready > 0 && ready === sellers, label: 'Give every cashier a 6-digit PIN', link: 'pos-cashiers' },
        { done: prods.length > 0, label: 'Add products, recipes and prices', link: 'pos-products' },
        { done: false, label: 'Start selling on the shop tablet (coming with the till)', link: '' },
      ];

      body.innerHTML = `<div class="kpis pos-kpis">
          <div class="kpi"><span>Shops with POS on</span><b>${on.length}</b></div>
          <div class="kpi"><span>Cashiers</span><b>${sellers}</b></div>
          <div class="kpi ${ready < sellers ? 'warn' : ''}"><span>With a PIN</span><b>${ready}</b></div>
          <div class="kpi"><span>Sales today</span><b>—</b></div>
        </div>
        <div class="grid2">
          <div class="card flush"><table class="tbl"><thead><tr><th>Shop</th><th>Type</th><th>POS</th><th>Cashiers</th><th>With PIN</th></tr></thead><tbody>
            ${stores.map((s) => `<tr><td><b>${esc(s.name)}</b> <span class="shop-code">${esc(s.code)}</span>${s.is_test ? ' <span class="pill warn">Practice</span>' : ''}</td>
              <td>${esc(SHOP_TYPES[s.settings?.shop_type ?? ''] ?? '—')}</td>
              <td>${s.settings?.enabled ? '<span class="pill ok">On</span>' : '<span class="pill muted">Off</span>'}</td>
              <td>${inStore(s.id).length}</td>
              <td>${inStore(s.id).length ? (withPin(s.id) === inStore(s.id).length ? `<span class="pill ok">${withPin(s.id)}</span>` : `<span class="pill warn">${withPin(s.id)}</span>`) : '—'}</td></tr>`).join('')}
          </tbody></table></div>
          <div class="card"><h2>Getting started</h2><ol class="pos-steps">
            ${steps.map((x) => `<li class="${x.done ? 'done' : ''}">${icon(x.done ? 'check' : 'waiting')}<span>${x.link && can(x.link) ? `<a href="#/${x.link}">${esc(x.label)}</a>` : esc(x.label)}</span></li>`).join('')}
          </ol><p class="muted small">Staff clock in with the HR clock-in as usual. The POS uses the same stores and people.</p></div>
        </div>`;
    } catch (e) { fail(body, e); }
  },
};
