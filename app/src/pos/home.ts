import { sb, q, type Row } from '../supa';
import { esc, icon, fail, empty } from '../ui';
import type { Page } from '../web/pages';
import { posStores, SHOP_TYPES, CASHIER_COLS, rp } from './common';
import { stockItems } from './stock';
import { wibDate } from '../supa';

// POS overview: today's sales, low stock, transfers on the way, and the setup checklist.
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
      const can = (k: string) => ctx.me.pages.includes(k);
      const ids = stores.filter((s) => s.settings?.enabled).map((s) => s.id);
      const today = wibDate();
      const dayStart = new Date(today + 'T00:00:00+07:00').toISOString();
      const [sales, anySale, stock, items, incoming] = await Promise.all([
        can('pos-sales') && ids.length ? q<Row[]>(sb.from('pos_sales').select('total, store_id').eq('status', 'completed').gte('created_at', dayStart).in('store_id', ids)) : Promise.resolve(null),
        can('pos-sales') ? q<Row[]>(sb.from('pos_sales').select('id').limit(1)) : Promise.resolve([] as Row[]),
        can('pos-stock') && ids.length ? q<Row[]>(sb.from('pos_stock').select('store_id, product_id, quantity').in('store_id', ids)) : Promise.resolve([] as Row[]),
        can('pos-stock') ? stockItems(ctx) : Promise.resolve([]),
        can('pos-stock-docs') && ids.length ? q<Row[]>(sb.from('pos_stock_docs').select('id').eq('kind', 'transfer').eq('status', 'sent').in('to_store_id', ids)) : Promise.resolve([] as Row[]),
      ]);
      const low = stock.map((x: Row) => ({ store_id: x.store_id as string, it: items.find((i) => i.id === x.product_id), qty: Number(x.quantity) }))
        .filter((x) => x.it && x.qty <= x.it.min).sort((a, b) => a.qty / (a.it!.min || 1) - b.qty / (b.it!.min || 1));
      const nameOf = (id: string) => stores.find((s) => s.id === id)?.name ?? '';
      const on = stores.filter((s) => s.settings?.enabled);
      const storeOf = (id: string) => emps.find((e) => e.id === id)?.home_store_id;
      const inStore = (sid: string) => cashiers.filter((c) => storeOf(c.employee_id) === sid && c.can_sell);
      const withPin = (sid: string) => inStore(sid).filter((c) => c.pin_set_at).length;
      const sellers = on.reduce((n, s) => n + inStore(s.id).length, 0);
      const ready = on.reduce((n, s) => n + withPin(s.id), 0);
      const st = settings[0];

      const steps = [
        { done: !!st, label: 'Shop settings: tax, service charge, payment methods, receipt text', link: 'pos-settings' },
        { done: on.length > 0, label: 'Switch POS on for your shops', link: 'pos-settings' },
        { done: ready > 0 && ready === sellers, label: 'Give every cashier a 6-digit PIN', link: 'pos-cashiers' },
        { done: prods.length > 0, label: 'Add products, recipes and prices', link: 'pos-products' },
        { done: anySale.length > 0, label: 'Start selling on the shop tablet', link: 'pos-till' },
        { done: stock.length > 0, label: 'Enter your stock (Stock In & Out → Count or Receive)', link: 'pos-stock-docs' },
      ];

      body.innerHTML = `<div class="kpis pos-kpis">
          <div class="kpi"><span>Shops with POS on</span><b>${on.length}</b></div>
          <div class="kpi"><span>Cashiers</span><b>${sellers}</b></div>
          <div class="kpi ${ready < sellers ? 'warn' : ''}"><span>With a PIN</span><b>${ready}</b></div>
          <div class="kpi"><span>Sales today</span><b>${sales ? rp(sales.reduce((a, x) => a + Number(x.total), 0)) : '—'}</b>${sales ? `<small>${sales.length} sale${sales.length === 1 ? '' : 's'}</small>` : ''}</div>
          ${can('pos-stock') ? `<div class="kpi ${low.length ? 'warn' : ''}"><span>Low stock</span><b>${low.length}</b></div>` : ''}
        </div>
        ${incoming.length ? `<div class="card notice"><div class="row-between"><b>${icon('swap')} ${incoming.length} stock transfer${incoming.length > 1 ? 's' : ''} on the way to your shops</b><a class="btn sm primary" href="#/pos-stock-docs">Check and confirm</a></div></div>` : ''}
        ${can('pos-stock') && low.length ? `<div class="card"><div class="row-between"><h2>${icon('alert')} Low stock</h2><a class="btn sm" href="#/pos-stock?low=1">See all</a></div>
          <ul class="low-list">${low.slice(0, 8).map((x) => `<li><span><b>${esc(x.it!.name)}</b> <span class="muted small">· ${esc(nameOf(x.store_id))}</span></span>
            <span class="nowrap ${x.qty <= 0 ? 'bad-t' : 'warn-t'}"><b>${new Intl.NumberFormat('id-ID', { maximumFractionDigits: 3 }).format(x.qty)}</b> ${esc(x.it!.unit)} <span class="muted small">(min ${new Intl.NumberFormat('id-ID').format(x.it!.min)})</span></span></li>`).join('')}</ul>
          ${low.length > 8 ? `<p class="muted small">And ${low.length - 8} more.</p>` : ''}</div>` : ''}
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
