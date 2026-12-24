import { sb, q, rpc, type Row } from '../supa';
import { esc, icon, fail, toast, modal, empty, busy, exportExcel } from '../ui';
import { setParams, type Page } from '../web/pages';
import { shrink } from '../m/camera';
import { rp, thumb, UNITS, variantLabel, SHOP_TYPES } from './common';

const KINDS: Record<string, string> = { menu: 'Sold on the till', stock: 'Ingredients & supplies', '': 'All products' };

export const posProductsPage: Page = {
  key: 'pos-products', title: 'Products', icon: 'tag', section: 'Products', area: 'pos',
  render(el, ctx, params) {
    const admin = ['admin', 'ops_head'].includes(ctx.me.people_role);
    const manager = ['admin', 'ops_head', 'am', 'pt'].includes(ctx.me.people_role);
    el.innerHTML = `<div class="toolbar wrap">
        <input class="sel" type="search" placeholder="Search name or code" data-q value="${esc(params.get('q') ?? '')}">
        <select class="sel" data-cat></select>
        <select class="sel" data-kind>${Object.entries(KINDS).map(([k, l]) => `<option value="${k}" ${(params.get('kind') ?? 'menu') === k ? 'selected' : ''}>${l}</option>`).join('')}</select>
        <label class="chk"><input type="checkbox" data-off ${params.get('off') ? 'checked' : ''}> Show switched off</label>
        <span class="grow"></span>
        <button class="btn sm" data-xls>${icon('download')}Excel</button>
        ${admin ? `<button class="btn sm primary" data-new>${icon('plus')}Add product</button>` : ''}</div>
      <div class="card flush"><div class="tbl-wrap" data-list>${empty('Loading…')}</div></div>`;
    const list = el.querySelector<HTMLElement>('[data-list]')!;
    const qEl = el.querySelector<HTMLInputElement>('[data-q]')!;
    const catEl = el.querySelector<HTMLSelectElement>('[data-cat]')!;
    const kindEl = el.querySelector<HTMLSelectElement>('[data-kind]')!;
    const offEl = el.querySelector<HTMLInputElement>('[data-off]')!;
    let cats: Row[] = [], prods: Row[] = [], recipe: Row[] = [], costs: Row[] = [];
    let shown: Row[] = [];

    const costOf = (id: string) => costs.find((c) => c.product_id === id)?.cost;
    const versionsOf = (id: string) => prods.filter((p) => p.variant_of === id);
    const catName = (id: string | null) => cats.find((c) => c.id === id)?.name ?? '—';

    async function load() {
      try {
        [cats, prods, recipe, costs] = await Promise.all([
          q<Row[]>(sb.from('pos_categories').select('*').order('sort_order').order('name')),
          q<Row[]>(sb.from('pos_products').select('*').order('name')),
          q<Row[]>(sb.from('pos_recipe_items').select('*')),
          manager ? q<Row[]>(sb.from('pos_product_costs').select('product_id, cost')) : Promise.resolve([]),
        ]);
        const cur = catEl.value || params.get('cat') || '';
        catEl.innerHTML = `<option value="">All categories</option>${cats.map((c) => `<option value="${c.id}" ${c.id === cur ? 'selected' : ''}>${esc(c.name)}${c.active ? '' : ' (off)'}</option>`).join('')}`;
        draw();
      } catch (e) { fail(list, e); }
    }

    function draw() {
      setParams('pos-products', { q: qEl.value.trim(), cat: catEl.value, kind: kindEl.value, off: offEl.checked ? '1' : '' });
      const term = qEl.value.trim().toLowerCase();
      shown = prods.filter((p) => !p.variant_of
        && (!catEl.value || p.category_id === catEl.value)
        && (kindEl.value === '' || (kindEl.value === 'menu' ? p.on_menu : !p.on_menu))
        && (offEl.checked || p.active)
        && (!term || p.name.toLowerCase().includes(term) || (p.sku ?? '').toLowerCase().includes(term)
            || versionsOf(p.id).some((v) => (v.sku ?? '').toLowerCase().includes(term))));
      if (!shown.length) { list.innerHTML = empty(prods.length ? 'Nothing matches.' : 'No products yet.'); return; }
      list.innerHTML = `<table class="tbl"><thead><tr><th></th><th>Name</th><th>Category</th><th class="r">Price</th>${manager ? '<th class="r">Cost</th>' : ''}<th>Made from</th><th>Stock</th><th></th></tr></thead><tbody>
        ${shown.map((p) => {
          const vs = versionsOf(p.id).filter((v) => v.active || offEl.checked);
          const rec = recipe.filter((r) => r.product_id === p.id);
          return `<tr class="${p.active ? '' : 'off'}"><td class="w0">${thumb(p)}</td>
            <td><b>${esc(p.name)}</b>${p.active ? '' : ' <span class="pill muted">Off</span>'}<div class="tiny muted">${esc(p.sku ?? '')}${vs.length ? ` · ${vs.length} version${vs.length > 1 ? 's' : ''}` : ''}</div></td>
            <td>${esc(catName(p.category_id))}</td>
            <td class="r nowrap">${p.on_menu ? rp(p.price) : '<span class="muted">not sold</span>'}</td>
            ${manager ? `<td class="r nowrap muted">${costOf(p.id) != null ? rp(costOf(p.id)) + (p.on_menu ? '' : ` / ${esc(p.unit)}`) : '—'}</td>` : ''}
            <td class="small">${rec.length ? rec.map((r) => `${esc(prods.find((x) => x.id === r.component_id)?.name ?? '?')} ${Number(r.quantity)} ${esc(prods.find((x) => x.id === r.component_id)?.unit ?? '')}`).join(', ') : vs.length ? vs.map((v) => esc(variantLabel(v))).join(', ') : '<span class="muted">—</span>'}</td>
            <td>${p.tracks_stock ? `<span class="pill info">Counted</span>${Number(p.min_stock) ? `<div class="tiny muted">alert under ${Number(p.min_stock)} ${esc(p.unit)}</div>` : ''}` : rec.length ? '<span class="tiny muted">from recipe</span>' : '<span class="tiny muted">not counted</span>'}</td>
            <td class="r">${admin ? `<button class="btn sm" data-edit="${p.id}">${icon('edit')}Edit</button>` : `<button class="btn sm" data-edit="${p.id}">View</button>`}</td></tr>`;
        }).join('')}</tbody></table>`;
      list.querySelectorAll<HTMLButtonElement>('[data-edit]').forEach((b) => b.addEventListener('click', () => edit(prods.find((p) => p.id === b.dataset.edit))));
    }

    function edit(p?: Row) {
      const ro = !admin;
      const dis = ro ? 'disabled' : '';
      const vs = p ? versionsOf(p.id) : [];
      const rec = p ? recipe.filter((r) => r.product_id === p.id) : [];
      const comps = prods.filter((x) => x.tracks_stock && !x.variant_of && x.id !== p?.id && !recipe.some((r) => r.product_id === x.id));
      let photo: string | null = p?.photo_path ?? null;
      const uploaded: string[] = [];   // files uploaded in this window: the unsaved ones are removed again
      let saved = false;
      const dropFiles = (paths: string[]) => { const list = paths.filter(Boolean); if (list.length) sb.storage.from('pos-products').remove(list).catch(() => {}); };
      const recRow = (r?: Row) => `<div class="rec-row"><select class="sel" name="rc" ${dis}><option value="">Pick an ingredient…</option>${comps.map((c) => `<option value="${c.id}" ${c.id === r?.component_id ? 'selected' : ''}>${esc(c.name)} (${esc(c.unit)})</option>`).join('')}</select>
        <input name="rq" type="number" min="0.001" step="0.001" placeholder="Amount" value="${r ? Number(r.quantity) : ''}" ${dis}>${ro ? '' : `<button type="button" class="icon-btn" data-del aria-label="Remove">${icon('x')}</button>`}</div>`;
      const verRow = (v?: Row) => `<div class="ver-row${v && !v.active ? ' off' : ''}" data-vid="${v?.id ?? ''}"><input name="vc" placeholder="Colour" value="${esc(v?.variant_color ?? '')}" ${dis}>
        <input name="vs" placeholder="Size" value="${esc(v?.variant_size ?? '')}" ${dis}><input name="vk" placeholder="Code (SKU)" value="${esc(v?.sku ?? '')}" ${dis}>
        <input name="vp" type="number" min="0" step="500" placeholder="Same price" value="${v?.price ?? ''}" ${dis}>
        ${manager ? `<input name="vcost" type="number" min="0" step="500" placeholder="Same cost" value="${v && costOf(v.id) != null && costOf(v.id) !== costOf(p!.id) ? costOf(v.id) : ''}" ${dis}>` : ''}
        ${ro ? '' : `<label class="chk tiny"><input type="checkbox" name="va" ${v ? (v.active ? 'checked' : '') : 'checked'}> On</label>`}</div>`;

      const m = modal(p ? (ro ? p.name : `Edit ${p.name}`) : 'Add product', `<form class="form prod-form">
        <div class="prod-top"><div class="photo-box" data-photo>${thumb(p ?? {}, 88)}</div>
          <div class="grow-col">
            <div class="row2"><label>Name<input name="name" value="${esc(p?.name ?? '')}" required maxlength="80" ${dis}></label>
              <label>Category<select name="category_id" class="sel" ${dis}><option value="">—</option>${cats.map((c) => `<option value="${c.id}" ${c.id === p?.category_id ? 'selected' : ''}>${esc(c.name)}${c.shop_type ? ` · ${esc(SHOP_TYPES[c.shop_type])}` : ''}</option>`).join('')}</select></label></div>
            ${ro ? '' : `<div class="photo-actions"><label class="btn sm">${icon('camera')}Photo<input type="file" accept="image/*" data-file hidden></label>
              <button type="button" class="btn sm" data-nophoto ${photo ? '' : 'hidden'}>Remove photo</button>
              <label class="inline">Emoji <input name="emoji" value="${esc(p?.emoji ?? '')}" maxlength="8" class="emo-in"></label></div>`}
          </div></div>
        <div class="row3"><label>Code (SKU)<input name="sku" value="${esc(p?.sku ?? '')}" maxlength="40" ${dis}></label>
          <label>Price (Rp)<input name="price" type="number" min="0" step="500" value="${p?.price ?? 0}" required ${dis}></label>
          ${manager ? `<label>Cost per unit (Rp)<input name="cost" type="number" min="0" step="1" value="${p ? (costOf(p.id) ?? 0) : 0}" ${dis}></label>` : '<span></span>'}</div>
        <div class="row3"><label>Unit<select name="unit" class="sel" ${dis}>${UNITS.map((u) => `<option ${u === (p?.unit ?? 'pcs') ? 'selected' : ''}>${u}</option>`).join('')}</select></label>
          <label class="chk"><input type="checkbox" name="on_menu" ${p ? (p.on_menu ? 'checked' : '') : 'checked'} ${dis}> Sold on the till</label>
          <label class="chk"><input type="checkbox" name="active" ${p ? (p.active ? 'checked' : '') : 'checked'} ${dis}> On</label></div>
        <div class="row3"><label class="chk"><input type="checkbox" name="tracks_stock" ${p?.tracks_stock ? 'checked' : ''} ${dis}> Count this in stock</label>
          <label>Low-stock alert below<input name="min_stock" type="number" min="0" step="0.001" value="${p ? Number(p.min_stock) : 0}" ${dis}></label><span></span></div>

        <fieldset class="sub"><legend>Recipe: what one sale uses up</legend>
          <p class="tiny muted">For drinks and dishes made from ingredients. Each sale takes these from stock (step 5). Leave empty for items counted as they are, and for frame models with versions.</p>
          <div data-recipe>${rec.map((r) => recRow(r)).join('')}</div>
          ${ro ? '' : `<button type="button" class="btn sm" data-addrec>${icon('plus')}Add ingredient</button>`}</fieldset>

        <fieldset class="sub"><legend>Versions: colours and sizes</legend>
          <p class="tiny muted">For frames and other items sold in versions. Each version has its own code and stock; the cashier picks one on the till. Empty price or cost = same as above.</p>
          <div data-vers>${vs.length ? `<div class="ver-row head"><span>Colour</span><span>Size</span><span>Code</span><span>Price</span>${manager ? '<span>Cost</span>' : ''}${ro ? '' : '<span></span>'}</div>` : ''}${vs.map((v) => verRow(v)).join('')}</div>
          ${ro ? '' : `<button type="button" class="btn sm" data-addver>${icon('plus')}Add version</button>`}</fieldset>
        ${ro ? '<p class="muted small">Only an Admin or Ops Head can change products.</p>' : `<div class="actions"><button type="button" class="btn" data-close>Cancel</button><button class="btn primary">Save</button></div>`}
      </form>`, { wide: true, onClose: () => { if (!saved) dropFiles(uploaded); } });

      const form = m.el.querySelector<HTMLFormElement>('form')!;
      const recEl = form.querySelector<HTMLElement>('[data-recipe]')!;
      const verEl = form.querySelector<HTMLElement>('[data-vers]')!;
      const wireDel = () => form.querySelectorAll<HTMLButtonElement>('[data-del]').forEach((b) => (b.onclick = () => b.closest('.rec-row')?.remove()));
      wireDel();
      form.querySelector('[data-addrec]')?.addEventListener('click', () => {
        if (!comps.length) return toast('Add ingredients first: a product with “Count this in stock” and not sold on the till.', 'bad');
        recEl.insertAdjacentHTML('beforeend', recRow()); wireDel();
      });
      form.querySelector('[data-addver]')?.addEventListener('click', () => {
        if (!verEl.querySelector('.head')) verEl.insertAdjacentHTML('afterbegin', `<div class="ver-row head"><span>Colour</span><span>Size</span><span>Code</span><span>Price</span>${manager ? '<span>Cost</span>' : ''}<span></span></div>`);
        verEl.insertAdjacentHTML('beforeend', verRow());
      });
      const photoBox = form.querySelector<HTMLElement>('[data-photo]')!;
      const noPhoto = form.querySelector<HTMLButtonElement>('[data-nophoto]');
      const emoIn = form.querySelector<HTMLInputElement>('[name=emoji]');
      emoIn?.addEventListener('input', () => { if (!photo) photoBox.innerHTML = thumb({ emoji: emoIn.value }, 88); });
      noPhoto?.addEventListener('click', () => { photo = null; noPhoto.hidden = true; photoBox.innerHTML = thumb({ emoji: emoIn?.value }, 88); });
      form.querySelector<HTMLInputElement>('[data-file]')?.addEventListener('change', async (e) => {
        const f = (e.target as HTMLInputElement).files?.[0];
        if (!f) return;
        try {
          photoBox.innerHTML = '<span class="pthumb emo" style="width:88px;height:88px">…</span>';
          const blob = await shrink(f, 640, 0.82);
          const path = `${crypto.randomUUID()}.jpg`;
          const { error } = await sb.storage.from('pos-products').upload(path, blob, { contentType: 'image/jpeg', upsert: false });
          if (error) throw new Error(error.message);
          uploaded.push(path);
          photo = path;
          photoBox.innerHTML = thumb({ photo_path: path }, 88);
          if (noPhoto) noPhoto.hidden = false;
        } catch (err) { toast((err as Error).message, 'bad'); photoBox.innerHTML = thumb({ photo_path: photo, emoji: emoIn?.value }, 88); }
      });

      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        if (ro) return;
        const f = new FormData(form);
        const recipeRows = [...recEl.querySelectorAll('.rec-row')].map((r) => ({
          component_id: (r.querySelector('[name=rc]') as HTMLSelectElement).value, quantity: Number((r.querySelector('[name=rq]') as HTMLInputElement).value),
        })).filter((r) => r.component_id);
        if (recipeRows.some((r) => !(r.quantity > 0))) return toast('Give every ingredient an amount.', 'bad');
        const val = (r: Element, n: string) => (r.querySelector(`[name=${n}]`) as HTMLInputElement | null)?.value.trim() ?? '';
        const versions = [...verEl.querySelectorAll('.ver-row:not(.head)')].map((r) => ({
          id: (r as HTMLElement).dataset.vid || undefined, color: val(r, 'vc'), size: val(r, 'vs'), sku: val(r, 'vk'),
          price: val(r, 'vp') === '' ? null : Number(val(r, 'vp')), cost: val(r, 'vcost') === '' ? null : Number(val(r, 'vcost')),
          active: (r.querySelector('[name=va]') as HTMLInputElement | null)?.checked ?? true,
        })).filter((v) => v.id || v.color || v.size || v.sku);
        if (versions.some((v) => !v.color && !v.size)) return toast('Each version needs a colour or a size.', 'bad');
        if (versions.length && recipeRows.length) return toast('A product with versions has no recipe: remove one of them.', 'bad');
        const btn = form.querySelector<HTMLButtonElement>('button.primary');
        busy(btn, true, 'Saving…');
        try {
          await rpc('pos_save_product', { p: {
            id: p?.id, name: String(f.get('name')).trim(), category_id: f.get('category_id') || null, sku: String(f.get('sku') ?? '').trim(),
            price: Number(f.get('price') || 0), cost: manager ? Number(f.get('cost') || 0) : (p ? costOf(p.id) ?? 0 : 0),
            unit: f.get('unit'), on_menu: !!f.get('on_menu'), active: !!f.get('active'), tracks_stock: !!f.get('tracks_stock'),
            min_stock: Number(f.get('min_stock') || 0), emoji: String(f.get('emoji') ?? '').trim(), photo_path: photo,
            recipe: recipeRows, variants: versions,
          } });
          saved = true;
          // The old photo and any other upload from this window are no longer used.
          dropFiles([...uploaded.filter((x) => x !== photo), p?.photo_path && p.photo_path !== photo ? p.photo_path : '']);
          toast(`${String(f.get('name')).trim()} saved.`);
          m.close();
          load();
        } catch (err) { toast((err as Error).message, 'bad'); busy(btn, false); }
      });
    }

    [qEl].forEach((x) => x.addEventListener('input', draw));
    [catEl, kindEl, offEl].forEach((x) => x.addEventListener('change', draw));
    el.querySelector('[data-new]')?.addEventListener('click', () => edit());
    el.querySelector('[data-xls]')!.addEventListener('click', () => {
      const rows = shown.flatMap((p) => {
        const vs = versionsOf(p.id);
        const base = { Name: p.name, Category: catName(p.category_id), Code: p.sku ?? '', 'Price (Rp)': p.price, ...(manager ? { 'Cost (Rp)': costOf(p.id) ?? '' } : {}), Unit: p.unit, 'Sold on till': p.on_menu ? 'Yes' : 'No', Counted: p.tracks_stock ? 'Yes' : 'No', On: p.active ? 'Yes' : 'No' };
        return vs.length ? vs.map((v) => ({ ...base, Version: variantLabel(v), Code: v.sku ?? '', 'Price (Rp)': v.price ?? p.price, ...(manager ? { 'Cost (Rp)': costOf(v.id) ?? '' } : {}), On: v.active ? 'Yes' : 'No' })) : [{ ...base, Version: '' }];
      });
      exportExcel('products', 'Products', rows);
    });
    load();
  },
};

export const posCategoriesPage: Page = {
  key: 'pos-categories', title: 'Categories', icon: 'layers', section: 'Products', area: 'pos',
  render(el, ctx) {
    const admin = ['admin', 'ops_head'].includes(ctx.me.people_role);
    el.innerHTML = `<div class="toolbar"><span class="grow"></span>${admin ? `<button class="btn sm primary" data-new>${icon('plus')}Add category</button>` : ''}</div>
      <div class="card flush"><div class="tbl-wrap" data-list>${empty('Loading…')}</div></div>
      <p class="muted small">A category for one shop type shows only on that type's till: coffee stays off the optical shop's screen.</p>`;
    const list = el.querySelector<HTMLElement>('[data-list]')!;
    let cats: Row[] = [], prods: Row[] = [];
    async function load() {
      try {
        [cats, prods] = await Promise.all([
          q<Row[]>(sb.from('pos_categories').select('*').order('sort_order').order('name')),
          q<Row[]>(sb.from('pos_products').select('id, category_id, active, variant_of')),
        ]);
        list.innerHTML = cats.length ? `<table class="tbl"><thead><tr><th>Order</th><th>Name</th><th>Shops</th><th>Products</th><th></th></tr></thead><tbody>
          ${cats.map((c) => `<tr class="${c.active ? '' : 'off'}"><td>${c.sort_order}</td><td><b>${esc(c.name)}</b>${c.active ? '' : ' <span class="pill muted">Off</span>'}</td>
            <td>${c.shop_type ? esc(SHOP_TYPES[c.shop_type]) : 'Every shop'}</td>
            <td>${prods.filter((p) => p.category_id === c.id && p.active && !p.variant_of).length}</td>
            <td class="r">${admin ? `<button class="btn sm" data-edit="${c.id}">${icon('edit')}Edit</button>` : ''}</td></tr>`).join('')}</tbody></table>` : empty('No categories yet.');
        list.querySelectorAll<HTMLButtonElement>('[data-edit]').forEach((b) => b.addEventListener('click', () => edit(cats.find((c) => c.id === b.dataset.edit))));
      } catch (e) { fail(list, e); }
    }
    function edit(c?: Row) {
      const m = modal(c ? `Edit ${c.name}` : 'Add category', `<form class="form">
        <div class="row2"><label>Name<input name="name" value="${esc(c?.name ?? '')}" required maxlength="40"></label>
          <label>Order on the till<input name="sort" type="number" step="1" value="${c?.sort_order ?? (cats.length + 1)}"></label></div>
        <label>Shown at<select name="shop_type" class="sel"><option value="">Every shop</option>${Object.entries(SHOP_TYPES).map(([k, l]) => `<option value="${k}" ${c?.shop_type === k ? 'selected' : ''}>${l}s only</option>`).join('')}</select></label>
        <label class="chk"><input type="checkbox" name="active" ${c ? (c.active ? 'checked' : '') : 'checked'}> On</label>
        <div class="actions"><button type="button" class="btn" data-close>Cancel</button><button class="btn primary">Save</button></div></form>`);
      m.el.querySelector('form')!.addEventListener('submit', async (e) => {
        e.preventDefault();
        const f = new FormData(e.target as HTMLFormElement);
        try {
          await rpc('pos_save_category', { p_id: c?.id ?? null, p_name: String(f.get('name')), p_shop_type: String(f.get('shop_type')), p_sort: Number(f.get('sort') || 0), p_active: !!f.get('active') });
          toast('Category saved.'); m.close(); load();
        } catch (err) { toast((err as Error).message, 'bad'); }
      });
    }
    el.querySelector('[data-new]')?.addEventListener('click', () => edit());
    load();
  },
};
