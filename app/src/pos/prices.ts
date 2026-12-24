import { sb, q, rpc, type Row } from '../supa';
import { esc, fail, toast, empty, busy } from '../ui';
import { setParams, type Page } from '../web/pages';
import { posStores, rp, thumb, variantLabel, SHOP_TYPES } from './common';

export const posPricesPage: Page = {
  key: 'pos-prices', title: 'Store Prices', icon: 'receipt', section: 'Products', area: 'pos',
  async render(el, ctx, params) {
    const admin = ['admin', 'ops_head'].includes(ctx.me.people_role);
    el.innerHTML = `<div class="toolbar"><select class="sel" data-store></select><span class="muted small" data-type></span><span class="grow"></span>
        ${admin ? `<button class="btn sm primary" data-save>Save prices</button>` : ''}</div>
      <div class="card flush"><div class="tbl-wrap" data-list>${empty('Loading…')}</div></div>
      <p class="muted small">Empty = the normal price from Products. Untick “Sold here” to hide an item from this shop's till.</p>`;
    const list = el.querySelector<HTMLElement>('[data-list]')!;
    const sel = el.querySelector<HTMLSelectElement>('[data-store]')!;
    const typeEl = el.querySelector<HTMLElement>('[data-type]')!;
    try {
      const stores = (await posStores(ctx)).filter((s) => s.settings?.enabled || s.id === params.get('store'));
      if (!stores.length) { list.innerHTML = empty('No shop has POS on yet. Switch it on in Shop Settings.'); return; }
      sel.innerHTML = stores.map((s) => `<option value="${s.id}" ${s.id === params.get('store') ? 'selected' : ''}>${esc(s.name)}</option>`).join('');
      const [cats, prods] = await Promise.all([
        q<Row[]>(sb.from('pos_categories').select('*').order('sort_order').order('name')),
        q<Row[]>(sb.from('pos_products').select('*').eq('active', true).order('name')),
      ]);
      let sp: Row[] = [];

      async function load() {
        setParams('pos-prices', { store: sel.value });
        const store = stores.find((s) => s.id === sel.value)!;
        const type = store.settings?.shop_type ?? 'cafe';
        typeEl.textContent = SHOP_TYPES[type] ?? '';
        try {
          sp = await q<Row[]>(sb.from('pos_store_prices').select('*').eq('store_id', sel.value));
          const okCats = cats.filter((c) => c.active && (!c.shop_type || c.shop_type === type));
          // Items on the till here: menu items and the versions of frame models.
          const sellable = (p: Row) => p.on_menu && !p.variant_of && okCats.some((c) => c.id === p.category_id);
          const rows: Row[] = okCats.flatMap((c) => prods.filter((p) => p.category_id === c.id && sellable(p)).flatMap((p): Row[] => {
            const vs = prods.filter((v) => v.variant_of === p.id);
            return vs.length ? vs.map((v) => ({ ...v, _model: p, _cat: c })) : [{ ...p, _cat: c }];
          }));
          const unCat = prods.filter((p) => p.on_menu && !p.variant_of && !p.category_id);
          if (!rows.length && !unCat.length) { list.innerHTML = empty('Nothing on the menu for this shop type yet. Add products, or check the categories.'); return; }
          const dis = admin ? '' : 'disabled';
          let lastCat = '';
          list.innerHTML = `<table class="tbl prices"><thead><tr><th></th><th>Item</th><th class="r">Normal price</th><th>Price here</th><th>Sold here</th></tr></thead><tbody>
            ${rows.map((p) => {
              const own = sp.find((x) => x.product_id === p.id);
              const normal = p.price ?? p._model?.price;
              const head = p._cat.id !== lastCat ? `<tr class="grp"><th colspan="5">${esc(p._cat.name)}</th></tr>` : '';
              lastCat = p._cat.id;
              return `${head}<tr data-pid="${p.id}" class="${own && !own.available ? 'off' : ''}"><td class="w0">${thumb(p._model ?? p, 32)}</td>
                <td><b>${esc(p.name)}</b>${p._model ? ` <span class="pill muted">${esc(variantLabel(p))}</span>` : ''}<div class="tiny muted">${esc(p.sku ?? '')}</div></td>
                <td class="r nowrap">${rp(normal)}</td>
                <td><input type="number" min="0" step="500" class="price-in" placeholder="${esc(normal)}" value="${own?.price ?? ''}" ${dis}>${own?.price != null && own.price !== normal ? ` <span class="tiny ${own.price > normal ? 'warn-t' : 'ok-t'}">${own.price > normal ? '+' : ''}${rp(own.price - normal).replace('Rp -', '−Rp ')}</span>` : ''}</td>
                <td><label class="chk"><input type="checkbox" class="avail" ${own && !own.available ? '' : 'checked'} ${dis}> Sold here</label></td></tr>`;
            }).join('')}</tbody></table>`;
          list.querySelectorAll<HTMLInputElement>('.avail').forEach((c) => c.addEventListener('change', () => c.closest('tr')!.classList.toggle('off', !c.checked)));
        } catch (e) { fail(list, e); }
      }

      el.querySelector<HTMLButtonElement>('[data-save]')?.addEventListener('click', async (e) => {
        const btn = e.currentTarget as HTMLButtonElement;
        const rows = [...list.querySelectorAll<HTMLTableRowElement>('tr[data-pid]')].map((tr) => ({
          product_id: tr.dataset.pid, price: tr.querySelector<HTMLInputElement>('.price-in')!.value.trim(), available: tr.querySelector<HTMLInputElement>('.avail')!.checked,
        }));
        busy(btn, true, 'Saving…');
        try {
          await rpc('pos_save_store_prices', { p_store: sel.value, p_rows: rows.map((r) => ({ ...r, price: r.price === '' ? null : Number(r.price) })) });
          toast(`Prices for ${stores.find((s) => s.id === sel.value)?.name} saved.`);
          load();
        } catch (err) { toast((err as Error).message, 'bad'); }
        busy(btn, false);
      });
      sel.addEventListener('change', load);
      load();
    } catch (e) { fail(list, e); }
  },
};
