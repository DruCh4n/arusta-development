// POS step 5: stock on hand, stock in & out (receive, transfer, waste, count) and purchase orders.
import { sb, q, rpc, wibDate, type Row } from '../supa';
import { esc, icon, fail, toast, empty, busy, modal, exportExcel } from '../ui';
import { setParams, type Page, type Ctx } from '../web/pages';
import { posStores, rp, variantLabel, type PosStore } from './common';

// ── Shared ────────────────────────────────────────────────────────────
export interface StockItem { id: string; name: string; sku: string; unit: string; min: number; cat: string; shop: string | null; cost: number }

const qty = (n: unknown) => new Intl.NumberFormat('id-ID', { maximumFractionDigits: 3 }).format(Number(n ?? 0));
const isAdmin = (ctx: Ctx) => ['admin', 'ops_head'].includes(ctx.me.people_role);
export const canManage = (ctx: Ctx, storeId: string) =>
  isAdmin(ctx) || (ctx.me.people_role === 'am' && ctx.me.store_ids.includes(storeId));
const seesCost = (ctx: Ctx) => ['admin', 'ops_head', 'pt', 'am'].includes(ctx.me.people_role);
const fmtDay = (ts: string) => new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Jakarta' }).format(new Date(ts));

/** Items counted in stock: "tracks stock" and not a frame model with versions (its versions are counted). */
export async function stockItems(ctx: Ctx): Promise<StockItem[]> {
  const [prods, cats, costs] = await Promise.all([
    q<Row[]>(sb.from('pos_products').select('id, name, sku, unit, min_stock, tracks_stock, variant_of, variant_color, variant_size, category_id, active')),
    q<Row[]>(sb.from('pos_categories').select('id, name, shop_type')),
    seesCost(ctx) ? q<Row[]>(sb.from('pos_product_costs').select('product_id, cost')) : Promise.resolve([] as Row[]),
  ]);
  const hasVersions = new Set(prods.filter((p) => p.variant_of).map((p) => p.variant_of));
  return prods.filter((p) => p.active && p.tracks_stock && !hasVersions.has(p.id)).map((p) => {
    const model = p.variant_of ? prods.find((m) => m.id === p.variant_of) : null;
    const cat = cats.find((c) => c.id === (model ?? p).category_id);
    return {
      id: p.id, name: (model ?? p).name + (model ? ` (${variantLabel(p)})` : ''), sku: p.sku ?? '', unit: p.unit,
      min: Number(p.min_stock ?? 0), cat: cat?.name ?? 'Other', shop: cat?.shop_type ?? null,
      cost: Number(costs.find((c) => c.product_id === p.id)?.cost ?? 0),
    };
  }).sort((a, b) => a.cat.localeCompare(b.cat) || a.name.localeCompare(b.name));
}

/** Items that belong to a shop's type (café items for cafés, frames for optical shops). */
const forShop = (items: StockItem[], store: PosStore | Row | undefined) =>
  items.filter((i) => !i.shop || !store?.settings?.shop_type || i.shop === store.settings.shop_type);

const storeSelect = (stores: Row[], cur: string, all = false) =>
  `<select class="sel" data-store>${all ? '<option value="">All my shops</option>' : ''}${stores.map((s) => `<option value="${s.id}" ${s.id === cur ? 'selected' : ''}>${esc(s.name)}</option>`).join('')}</select>`;

/** A list of item lines inside a form: item, quantity, and optionally cost or reason. */
function lineEditor(box: HTMLElement, items: StockItem[], o: { cost?: boolean; reason?: boolean }) {
  const opts = (sel = '') => {
    let last = '';
    return `<option value="">Choose an item…</option>` + items.map((i) => {
      const grp = i.cat !== last ? `${last ? '</optgroup>' : ''}<optgroup label="${esc(i.cat)}">` : '';
      last = i.cat;
      return `${grp}<option value="${i.id}" ${i.id === sel ? 'selected' : ''}>${esc(i.name)}${i.sku ? ` · ${esc(i.sku)}` : ''}</option>`;
    }).join('') + (last ? '</optgroup>' : '');
  };
  box.innerHTML = `<table class="tbl lines"><thead><tr><th>Item</th><th class="r">Quantity</th>${o.cost ? '<th class="r">Cost per unit</th>' : ''}${o.reason ? '<th>Reason</th>' : ''}<th></th></tr></thead><tbody></tbody></table>
    <button type="button" class="btn sm" data-addline>${icon('plus')}Add item</button>`;
  const tb = box.querySelector('tbody')!;
  const unitOf = (id: string) => items.find((i) => i.id === id)?.unit ?? '';
  function add(pid = '', n: number | '' = '', cost: number | '' = '') {
    const tr = document.createElement('tr');
    tr.innerHTML = `<td><select class="sel" data-pid>${opts(pid)}</select></td>
      <td class="r nowrap"><input type="number" class="num" data-qty min="0" step="any" value="${n}"> <span class="tiny muted" data-unit>${esc(unitOf(pid))}</span></td>
      ${o.cost ? `<td class="r"><input type="number" class="num" data-cost min="0" step="1" value="${cost}" placeholder="Rp"></td>` : ''}
      ${o.reason ? `<td><select class="sel" data-reason><option value="">Reason…</option>${['Broken', 'Expired', 'Spilled / made wrong', 'Stale', 'Used for testing', 'Lost', 'Other'].map((r) => `<option>${r}</option>`).join('')}</select></td>` : ''}
      <td class="w0"><button type="button" class="btn sm ghost" data-del title="Remove">${icon('x')}</button></td>`;
    tr.querySelector<HTMLSelectElement>('[data-pid]')!.addEventListener('change', (e) => {
      const id = (e.target as HTMLSelectElement).value;
      tr.querySelector('[data-unit]')!.textContent = unitOf(id);
      const c = tr.querySelector<HTMLInputElement>('[data-cost]');
      if (c && !c.value) { const it = items.find((i) => i.id === id); if (it?.cost) c.value = String(it.cost); }
    });
    tr.querySelector('[data-del]')!.addEventListener('click', () => tr.remove());
    tb.appendChild(tr);
  }
  box.querySelector('[data-addline]')!.addEventListener('click', () => add());
  return {
    add,
    clear: () => { tb.innerHTML = ''; },
    /** The lines, or null after showing what is missing. */
    get(): Row[] | null {
      const out: Row[] = [];
      for (const tr of Array.from(tb.querySelectorAll('tr'))) {
        const pid = tr.querySelector<HTMLSelectElement>('[data-pid]')!.value;
        const n = tr.querySelector<HTMLInputElement>('[data-qty]')!.value;
        if (!pid && !n) continue;
        if (!pid) { toast('Choose the item on every line.', 'bad'); return null; }
        if (!(Number(n) > 0)) { toast(`Enter a quantity for ${items.find((i) => i.id === pid)?.name}.`, 'bad'); return null; }
        const line: Row = { product_id: pid, qty: Number(n) };
        const c = tr.querySelector<HTMLInputElement>('[data-cost]'); if (c) line.cost = c.value ? Number(c.value) : 0;
        const r = tr.querySelector<HTMLSelectElement>('[data-reason]');
        if (r) { if (!r.value) { toast(`Give a reason for ${items.find((i) => i.id === pid)?.name}.`, 'bad'); return null; } line.reason = r.value; }
        out.push(line);
      }
      if (!out.length) { toast('Add at least one item.', 'bad'); return null; }
      return out;
    },
  };
}

const KIND: Record<string, { label: string; icon: string }> = {
  receive: { label: 'Received', icon: 'inbox' }, transfer: { label: 'Transfer', icon: 'swap' },
  waste: { label: 'Waste', icon: 'trash' }, count: { label: 'Stock count', icon: 'list' }, opening: { label: 'Opening stock', icon: 'box' },
};
const MOVE: Record<string, string> = {
  sale: 'Sold', void: 'Sale cancelled', return: 'Returned by customer', receive: 'Received', transfer_out: 'Sent to another shop',
  transfer_in: 'Arrived from another shop', transfer_back: 'Transfer taken back', waste: 'Waste', count: 'Stock count', opening: 'Opening stock',
};

// ── Forms (also used from Purchase Orders) ────────────────────────────
/** Opens the form for one kind of stock document. Calls done() after saving. */
export async function stockForm(ctx: Ctx, kind: 'receive' | 'transfer' | 'waste' | 'count', storeId: string, done: () => void, po?: Row) {
  const [stores, items, allSet, sups] = await Promise.all([
    posStores(ctx), stockItems(ctx), q<Row[]>(sb.from('pos_store_settings').select('store_id, enabled, shop_type')),
    kind === 'receive' ? q<Row[]>(sb.from('pos_suppliers').select('id, name').eq('active', true).order('name')) : Promise.resolve([] as Row[]),
  ]);
  const mine = stores.filter((s) => s.settings?.enabled && canManage(ctx, s.id));
  if (!mine.length) return toast('You do not manage a shop with POS on.', 'bad');
  let store = mine.find((s) => s.id === storeId) ?? mine[0];
  const posOn = ctx.stores.filter((s) => allSet.some((x) => x.store_id === s.id && x.enabled));
  const toOptions = () => `<option value="">Choose a shop…</option>${posOn.filter((s) => s.id !== store.id).map((s) => `<option value="${s.id}">${esc(s.name)}</option>`).join('')}`;
  const titles = { receive: po ? `Receive goods · ${po.number}` : 'Receive goods', transfer: 'Send to another shop', waste: 'Record waste', count: 'Stock count' };
  const m = modal(titles[kind], `<form class="form">
      <div class="row2"><label>Shop<select name="store" class="sel" ${po ? 'disabled' : ''}>${mine.map((s) => `<option value="${s.id}" ${s.id === store.id ? 'selected' : ''}>${esc(s.name)}</option>`).join('')}</select></label>
      ${kind === 'receive' ? `<label>Supplier<select name="supplier" class="sel" ${po ? 'disabled' : ''}><option value="">—</option>${sups.map((x) => `<option value="${x.id}" ${x.id === po?.supplier_id ? 'selected' : ''}>${esc(x.name)}</option>`).join('')}</select></label>` : ''}
      ${kind === 'transfer' ? `<label>Send to<select name="to" class="sel">${toOptions()}</select></label>` : ''}
      ${kind === 'waste' || kind === 'count' ? '<div></div>' : ''}</div>
      ${kind === 'count' ? `<p class="muted small">Type what is on the shelf. Leave an item empty to skip it; its stock stays as it is.</p><div class="tbl-wrap count-sheet" data-sheet></div>` : '<div data-lines></div>'}
      ${kind === 'receive' ? '<p class="muted small">The cost you enter becomes the item\'s cost from now on.</p>' : ''}
      ${kind === 'transfer' ? '<p class="muted small">The stock leaves this shop now and is added to the other shop when they confirm it arrived.</p>' : ''}
      <label>Note<input name="note" maxlength="300" placeholder="${kind === 'receive' ? 'Delivery note number, invoice…' : 'Optional'}"></label>
      <div class="actions"><button type="button" class="btn" data-close>Cancel</button><button class="btn primary" data-ok>Save</button></div></form>`, { wide: true });
  const form = m.el.querySelector<HTMLFormElement>('form')!;
  const okBtn = form.querySelector<HTMLButtonElement>('[data-ok]')!;
  let lines: ReturnType<typeof lineEditor> | null = null;
  let sheet: Row[] = [];

  async function drawBody() {
    const list = forShop(items, store);
    if (kind === 'count') {
      const box = form.querySelector<HTMLElement>('[data-sheet]')!;
      box.innerHTML = empty('Loading…');
      sheet = await q<Row[]>(sb.from('pos_stock').select('product_id, quantity').eq('store_id', store.id));
      box.innerHTML = `<table class="tbl"><thead><tr><th>Item</th><th class="r">System has</th><th class="r">Counted</th><th class="r">Difference</th></tr></thead><tbody>
        ${list.map((i) => { const have = Number(sheet.find((x) => x.product_id === i.id)?.quantity ?? 0);
          return `<tr data-pid="${i.id}" data-have="${have}"><td>${esc(i.name)}<div class="tiny muted">${esc(i.cat)}</div></td><td class="r nowrap">${qty(have)} ${esc(i.unit)}</td>
            <td class="r"><input type="number" class="num" min="0" step="any" data-count></td><td class="r nowrap" data-diff></td></tr>`; }).join('')}</tbody></table>`;
      box.querySelectorAll<HTMLInputElement>('[data-count]').forEach((inp) => inp.addEventListener('input', () => {
        const tr = inp.closest('tr')!; const d = inp.value === '' ? null : Number(inp.value) - Number(tr.dataset.have);
        tr.querySelector('[data-diff]')!.innerHTML = d == null ? '' : d === 0 ? '<span class="ok-t">matches</span>' : `<b class="${d < 0 ? 'bad-t' : 'warn-t'}">${d > 0 ? '+' : ''}${qty(d)}</b>`;
      }));
    } else {
      lines = lineEditor(form.querySelector<HTMLElement>('[data-lines]')!, list, { cost: kind === 'receive' && seesCost(ctx), reason: kind === 'waste' });
      if (po) {
        const left = (po.items as Row[]).filter((x) => Number(x.received_qty) < Number(x.quantity));
        left.forEach((x) => lines!.add(x.product_id, Number(x.quantity) - Number(x.received_qty), Number(x.cost) || ''));
      } else lines.add();
    }
  }
  form.querySelector<HTMLSelectElement>('[name=store]')!.addEventListener('change', (e) => {
    store = mine.find((s) => s.id === (e.target as HTMLSelectElement).value)!;
    const to = form.querySelector<HTMLSelectElement>('[name=to]'); if (to) to.innerHTML = toOptions();
    drawBody();
  });
  await drawBody();

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const f = new FormData(form);
    let its: Row[] | null;
    if (kind === 'count') {
      its = Array.from(form.querySelectorAll<HTMLTableRowElement>('[data-sheet] tr[data-pid]'))
        .filter((tr) => tr.querySelector<HTMLInputElement>('[data-count]')!.value !== '')
        .map((tr) => ({ product_id: tr.dataset.pid, qty: Number(tr.querySelector<HTMLInputElement>('[data-count]')!.value) }));
      if (!its.length) return toast('Type the counted quantity of at least one item.', 'bad');
      if (its.some((x) => x.qty < 0)) return toast('Counts cannot be below zero.', 'bad');
    } else its = lines!.get();
    if (!its) return;
    if (kind === 'transfer' && !f.get('to')) return toast('Choose the shop to send to.', 'bad');
    busy(okBtn, true, 'Saving…');
    try {
      const p: Row = { store_id: store.id, note: f.get('note'), items: its };
      if (kind === 'receive') { p.supplier_id = po?.supplier_id ?? f.get('supplier'); if (po) p.po_id = po.id; }
      if (kind === 'transfer') p.to_store_id = f.get('to');
      const fn = { receive: 'pos_stock_receive', transfer: 'pos_stock_transfer', waste: 'pos_stock_waste', count: 'pos_stock_count' }[kind];
      const r = await rpc<Row>(fn, { p });
      m.close();
      toast(kind === 'count' ? `${r.number} saved: ${r.lines} item(s) changed${Number(r.value) && seesCost(ctx) ? `, ${rp(r.value)}` : ''}.` : `${r.number} saved.`);
      done();
    } catch (err) { toast((err as Error).message, 'bad'); busy(okBtn, false); }
  });
}

/** One stock document with its lines; transfers can be confirmed or taken back here. */
async function docBox(ctx: Ctx, id: string, done: () => void) {
  const m = modal('Stock document', empty('Loading…'), { wide: true });
  try {
    const [d] = await q<Row[]>(sb.from('pos_stock_docs').select('*, pos_stock_doc_items(*), from:store_id(name), to:to_store_id(name), sup:supplier_id(name), po:po_id(number)').eq('id', id));
    const items = await stockItems(ctx);
    const name = (pid: string) => items.find((i) => i.id === pid)?.name ?? '—';
    const unit = (pid: string) => items.find((i) => i.id === pid)?.unit ?? '';
    const lines: Row[] = d.pos_stock_doc_items;
    const isCount = d.kind === 'count';
    const cost = seesCost(ctx);
    m.el.querySelector('header h3')?.replaceChildren(document.createTextNode(`${KIND[d.kind].label} · ${d.number}`));
    const body = m.el.querySelector('.modal-body') ?? m.el.querySelector('.modal')!;
    body.innerHTML = `<p><b>${esc(d.from?.name ?? '')}</b>${d.to ? ` → <b>${esc(d.to.name)}</b>` : ''} · ${esc(fmtDay(d.created_at))}
        ${d.sup ? ` · ${esc(d.sup.name)}` : ''}${d.po ? ` · ${esc(d.po.number)}` : ''} ${statusPill(d)}</p>
      ${d.note ? `<p class="muted">${esc(d.note)}</p>` : ''}
      <table class="tbl"><thead><tr><th>Item</th>${isCount ? '<th class="r">System had</th><th class="r">Counted</th><th class="r">Difference</th>' : '<th class="r">Quantity</th>'}
        ${d.kind === 'waste' ? '<th>Reason</th>' : ''}${cost ? '<th class="r">Value</th>' : ''}</tr></thead><tbody>
        ${lines.map((l) => { const diff = Number(l.quantity) - Number(l.expected ?? 0);
          return `<tr><td>${esc(name(l.product_id))}</td>${isCount ? `<td class="r">${qty(l.expected)}</td><td class="r">${qty(l.quantity)}</td><td class="r ${diff < 0 ? 'bad-t' : diff > 0 ? 'warn-t' : ''}">${diff > 0 ? '+' : ''}${qty(diff)}</td>`
            : `<td class="r nowrap">${qty(l.quantity)} ${esc(unit(l.product_id))}</td>`}
            ${d.kind === 'waste' ? `<td>${esc(l.reason ?? '')}</td>` : ''}${cost ? `<td class="r nowrap">${rp(Math.round((isCount ? diff : Number(l.quantity)) * Number(l.cost)))}</td>` : ''}</tr>`; }).join('')}
      </tbody>${cost ? `<tfoot><tr><th colspan="${isCount ? 4 : d.kind === 'waste' ? 3 : 2}">Total</th><th class="r nowrap">${rp(d.value)}</th></tr></tfoot>` : ''}</table>
      <div class="actions">${d.kind === 'transfer' && d.status === 'sent' && canManage(ctx, d.store_id) ? '<button class="btn" data-act="cancel">Take back</button>' : ''}
        ${d.kind === 'transfer' && d.status === 'sent' && canManage(ctx, d.to_store_id) ? '<button class="btn primary" data-act="receive">Confirm it arrived</button>' : ''}
        <button class="btn" data-close>Close</button></div>`;
    body.querySelector('[data-close]')!.addEventListener('click', () => m.close());
    body.querySelectorAll<HTMLButtonElement>('[data-act]').forEach((b) => b.addEventListener('click', async () => {
      if (b.dataset.act === 'cancel' && !confirm('Take this transfer back? The stock returns to the sending shop.')) return;
      busy(b, true);
      try { await rpc('pos_stock_transfer_finish', { p_doc: id, p_action: b.dataset.act }); toast(b.dataset.act === 'receive' ? 'Stock added to this shop.' : 'Transfer taken back.'); m.close(); done(); }
      catch (e) { toast((e as Error).message, 'bad'); busy(b, false); }
    }));
  } catch (e) { fail(m.el.querySelector<HTMLElement>('.modal-body') ?? m.el, e); }
}
const statusPill = (d: Row) => d.kind !== 'transfer' ? '' : d.status === 'sent' ? '<span class="pill warn">On the way</span>'
  : d.status === 'received' ? '<span class="pill ok">Arrived</span>' : '<span class="pill muted">Taken back</span>';

// ── Stock on hand ─────────────────────────────────────────────────────
export const posStockPage: Page = {
  key: 'pos-stock', title: 'Stock', icon: 'box', section: 'Stock', area: 'pos',
  async render(el, ctx, params) {
    el.innerHTML = `<div data-body>${empty('Loading…')}</div>`;
    const body = el.querySelector<HTMLElement>('[data-body]')!;
    try {
      const stores = (await posStores(ctx)).filter((s) => s.settings?.enabled);
      if (!stores.length) { body.innerHTML = empty('No shop in your list has POS on.'); return; }
      const items = await stockItems(ctx);
      const cost = seesCost(ctx);
      const cur = stores.find((s) => s.id === params.get('store')) ?? stores[0];
      body.innerHTML = `<div class="toolbar wrap">${storeSelect(stores, cur.id)}<input class="sel" data-term placeholder="Search item">
          <label class="chk"><input type="checkbox" data-low ${params.get('low') ? 'checked' : ''}> Low or out only</label><span class="grow"></span>
          ${canManage(ctx, cur.id) ? `<a class="btn sm" href="#/pos-stock-docs?store=${cur.id}">${icon('swap')}Stock In &amp; Out</a>` : ''}
          <button class="btn sm" data-xl>${icon('download')}Excel</button></div>
        <div class="kpis" data-kpis></div><div class="card flush"><div class="tbl-wrap" data-list></div></div>
        <p class="muted small">Sales take stock by themselves: the item and its recipe ingredients. “Low” means at or below the minimum set on the product.</p>`;
      const sEl = body.querySelector<HTMLSelectElement>('[data-store]')!, tEl = body.querySelector<HTMLInputElement>('[data-term]')!, lEl = body.querySelector<HTMLInputElement>('[data-low]')!;
      const list = body.querySelector<HTMLElement>('[data-list]')!, kpis = body.querySelector<HTMLElement>('[data-kpis]')!;
      let rows: Row[] = [];

      const status = (r: Row) => r.qty < 0 ? ['bad', 'Below zero'] : r.qty === 0 ? ['bad', 'Out'] : r.qty <= r.min ? ['warn', 'Low'] : ['ok', 'OK'];
      function draw() {
        const t = tEl.value.trim().toLowerCase();
        const shown = rows.filter((r) => (!t || (r.name + ' ' + r.sku + ' ' + r.cat).toLowerCase().includes(t)) && (!lEl.checked || r.qty <= r.min));
        const low = rows.filter((r) => r.qty > 0 && r.qty <= r.min).length, out = rows.filter((r) => r.qty <= 0).length;
        kpis.innerHTML = `<div class="kpi"><span>Items</span><b>${rows.length}</b></div>
          <div class="kpi ${low ? 'warn' : ''}"><span>Low</span><b>${low}</b></div><div class="kpi ${out ? 'bad' : ''}"><span>Out or below zero</span><b>${out}</b></div>
          ${cost ? `<div class="kpi"><span>Stock value at cost</span><b>${rp(rows.reduce((a, r) => a + Math.max(0, r.qty) * r.cost, 0))}</b></div>` : ''}`;
        let last = '';
        list.innerHTML = shown.length ? `<table class="tbl"><thead><tr><th>Item</th><th class="r">On hand</th><th class="r">Minimum</th><th>Status</th>${cost ? '<th class="r">Value</th>' : ''}</tr></thead><tbody>
          ${shown.map((r) => { const [tone, label] = status(r); const head = r.cat !== last ? `<tr class="grp"><th colspan="${cost ? 5 : 4}">${esc(r.cat)}</th></tr>` : ''; last = r.cat;
            return `${head}<tr ${cost ? `class="click" data-pid="${r.id}"` : ''}><td><b>${esc(r.name)}</b><div class="tiny muted">${esc(r.sku)}</div></td>
              <td class="r nowrap ${r.qty < 0 ? 'bad-t' : ''}"><b>${qty(r.qty)}</b> ${esc(r.unit)}</td><td class="r nowrap muted">${qty(r.min)} ${esc(r.unit)}</td>
              <td><span class="pill ${tone}">${label}</span></td>${cost ? `<td class="r nowrap">${rp(Math.round(Math.max(0, r.qty) * r.cost))}</td>` : ''}</tr>`; }).join('')}
          </tbody></table>` : empty(lEl.checked ? 'Nothing is low. 👍' : 'No stock-counted items for this shop.');
        list.querySelectorAll<HTMLElement>('[data-pid]').forEach((tr) => tr.addEventListener('click', () => history(tr.dataset.pid!)));
      }
      async function load() {
        setParams('pos-stock', { store: sEl.value, low: lEl.checked ? '1' : '' });
        list.innerHTML = empty('Loading…');
        try {
          const st = await q<Row[]>(sb.from('pos_stock').select('product_id, quantity').eq('store_id', sEl.value));
          const store = stores.find((s) => s.id === sEl.value);
          const inShop = forShop(items, store);
          rows = inShop.map((i) => ({ ...i, qty: Number(st.find((x) => x.product_id === i.id)?.quantity ?? 0) }));
          // Items from another shop type that still have stock here are shown too.
          st.filter((x) => Number(x.quantity) !== 0 && !inShop.some((i) => i.id === x.product_id)).forEach((x) => {
            const i = items.find((y) => y.id === x.product_id); if (i) rows.push({ ...i, qty: Number(x.quantity) });
          });
          draw();
        } catch (e) { fail(list, e); }
      }
      async function history(pid: string) {
        const it = rows.find((r) => r.id === pid)!;
        const m = modal(`${it.name} · history`, empty('Loading…'), { wide: true });
        try {
          const mv = await q<Row[]>(sb.from('pos_stock_moves').select('*, doc:doc_id(number), sale:sale_id(number)').eq('store_id', sEl.value).eq('product_id', pid).order('id', { ascending: false }).limit(60));
          (m.el.querySelector('.modal-body') ?? m.el.querySelector('.modal')!).innerHTML = mv.length ? `<table class="tbl"><thead><tr><th>When</th><th>What</th><th>Ref.</th><th class="r">Change</th><th class="r">Balance</th></tr></thead><tbody>
            ${mv.map((x) => `<tr><td class="nowrap">${esc(fmtDay(x.created_at))}</td><td>${esc(MOVE[x.kind] ?? x.kind)}</td><td class="tiny">${esc(x.doc?.number ?? x.sale?.number ?? '')}</td>
              <td class="r ${Number(x.change) < 0 ? 'bad-t' : 'ok-t'}">${Number(x.change) > 0 ? '+' : ''}${qty(x.change)}</td><td class="r"><b>${qty(x.balance)}</b> ${esc(it.unit)}</td></tr>`).join('')}
            </tbody></table><p class="muted small">Latest 60 changes.</p><div class="actions"><button class="btn" data-close>Close</button></div>` : empty('No changes yet.') + '<div class="actions"><button class="btn" data-close>Close</button></div>';
          m.el.querySelector('.actions [data-close]')?.addEventListener('click', () => m.close());
        } catch (e) { fail(m.el, e); }
      }
      sEl.addEventListener('change', () => render2());
      const render2 = () => { setParams('pos-stock', { store: sEl.value, low: lEl.checked ? '1' : '' }); posStockPage.render(el, ctx, new URLSearchParams({ store: sEl.value, low: lEl.checked ? '1' : '' })); };
      tEl.addEventListener('input', draw);
      lEl.addEventListener('change', () => { setParams('pos-stock', { store: sEl.value, low: lEl.checked ? '1' : '' }); draw(); });
      body.querySelector('[data-xl]')!.addEventListener('click', () => {
        const store = stores.find((s) => s.id === sEl.value)!;
        exportExcel(`stock-${store.code}`, 'Stock', rows.map((r) => ({ Category: r.cat, Item: r.name, SKU: r.sku, 'On hand': r.qty, Unit: r.unit, Minimum: r.min, Status: status(r)[1],
          ...(cost ? { 'Cost per unit (Rp)': r.cost, 'Value (Rp)': Math.round(Math.max(0, r.qty) * r.cost) } : {}) })));
      });
      await load();
    } catch (e) { fail(body, e); }
  },
};

// ── Stock in & out ────────────────────────────────────────────────────
export const posStockDocsPage: Page = {
  key: 'pos-stock-docs', title: 'Stock In & Out', icon: 'swap', section: 'Stock', area: 'pos',
  async render(el, ctx, params) {
    el.innerHTML = `<div data-body>${empty('Loading…')}</div>`;
    const body = el.querySelector<HTMLElement>('[data-body]')!;
    try {
      const stores = (await posStores(ctx)).filter((s) => s.settings?.enabled);
      if (!stores.length) { body.innerHTML = empty('No shop in your list has POS on.'); return; }
      const month = params.get('month') ?? wibDate().slice(0, 7);
      body.innerHTML = `<div class="toolbar wrap">${storeSelect(stores, params.get('store') ?? '', true)}<input type="month" class="sel" data-month value="${esc(month)}">
          <select class="sel" data-kind><option value="">All kinds</option>${Object.entries(KIND).map(([k, v]) => `<option value="${k}" ${params.get('kind') === k ? 'selected' : ''}>${v.label}</option>`).join('')}</select>
          <span class="grow"></span>
          <button class="btn sm primary" data-new="receive">${icon('inbox')}Receive</button><button class="btn sm" data-new="transfer">${icon('swap')}Transfer</button>
          <button class="btn sm" data-new="waste">${icon('trash')}Waste</button><button class="btn sm" data-new="count">${icon('list')}Count</button></div>
        <div data-incoming></div><div class="card flush"><div class="tbl-wrap" data-list></div></div>`;
      const sEl = body.querySelector<HTMLSelectElement>('[data-store]')!, mEl = body.querySelector<HTMLInputElement>('[data-month]')!, kEl = body.querySelector<HTMLSelectElement>('[data-kind]')!;
      const list = body.querySelector<HTMLElement>('[data-list]')!, inc = body.querySelector<HTMLElement>('[data-incoming]')!;
      const cost = seesCost(ctx);
      let docs: Row[] = [];
      async function load() {
        setParams('pos-stock-docs', { store: sEl.value, month: mEl.value, kind: kEl.value });
        list.innerHTML = empty('Loading…');
        try {
          const [y, mo] = mEl.value.split('-').map(Number);
          const from = new Date(Date.UTC(y, mo - 1, 1, -7)).toISOString(), to = new Date(Date.UTC(y, mo, 1, -7)).toISOString();
          const ids = sEl.value ? [sEl.value] : stores.map((s) => s.id);
          let qy = sb.from('pos_stock_docs').select('*, pos_stock_doc_items(count), from:store_id(name, code), to:to_store_id(name, code), sup:supplier_id(name)')
            .gte('created_at', from).lt('created_at', to).order('created_at', { ascending: false }).limit(500)
            .or(`store_id.in.(${ids.join(',')}),to_store_id.in.(${ids.join(',')})`);
          if (kEl.value) qy = qy.eq('kind', kEl.value);
          const [rows, waiting] = await Promise.all([q<Row[]>(qy),
            q<Row[]>(sb.from('pos_stock_docs').select('id, number, created_at, store_id, to_store_id, from:store_id(name), to:to_store_id(name)').eq('kind', 'transfer').eq('status', 'sent').in('to_store_id', ids))]);
          docs = rows;
          const mineWaiting = waiting.filter((w) => canManage(ctx, w.to_store_id));
          inc.innerHTML = mineWaiting.length ? `<div class="card notice"><b>${icon('swap')} ${mineWaiting.length} transfer${mineWaiting.length > 1 ? 's' : ''} on the way to you</b>
            ${mineWaiting.map((w) => `<div class="row-between"><span>${esc(w.number)} · from <b>${esc(w.from?.name)}</b> to ${esc(w.to?.name)} · ${esc(fmtDay(w.created_at))}</span><button class="btn sm primary" data-open="${w.id}">Check and confirm</button></div>`).join('')}</div>` : '';
          list.innerHTML = docs.length ? `<table class="tbl"><thead><tr><th>When</th><th>Number</th><th>What</th><th>Shop</th><th class="r">Lines</th>${cost ? '<th class="r">Value</th>' : ''}<th></th></tr></thead><tbody>
            ${docs.map((d) => `<tr class="click" data-open="${d.id}"><td class="nowrap">${esc(fmtDay(d.created_at))}</td><td class="nowrap"><b>${esc(d.number)}</b></td>
              <td class="nowrap">${icon(KIND[d.kind].icon)} ${KIND[d.kind].label}</td>
              <td>${esc(d.from?.name ?? '')}${d.to ? ` → ${esc(d.to.name)}` : ''}${d.sup ? `<div class="tiny muted">${esc(d.sup.name)}</div>` : ''}</td>
              <td class="r">${d.pos_stock_doc_items?.[0]?.count ?? ''}</td>${cost ? `<td class="r nowrap ${Number(d.value) < 0 ? 'bad-t' : ''}">${rp(d.value)}</td>` : ''}<td>${statusPill(d)}</td></tr>`).join('')}
            </tbody></table>` : empty('Nothing recorded this month.');
          body.querySelectorAll<HTMLElement>('[data-open]').forEach((r) => r.addEventListener('click', () => docBox(ctx, r.dataset.open!, load)));
        } catch (e) { fail(list, e); }
      }
      [sEl, mEl, kEl].forEach((x) => x.addEventListener('change', load));
      body.querySelectorAll<HTMLButtonElement>('[data-new]').forEach((b) => b.addEventListener('click', () =>
        stockForm(ctx, b.dataset.new as 'receive', sEl.value || stores[0].id, load).catch((e) => toast((e as Error).message, 'bad'))));
      if (!stores.some((s) => canManage(ctx, s.id))) body.querySelectorAll<HTMLButtonElement>('[data-new]').forEach((b) => b.remove());
      await load();
    } catch (e) { fail(body, e); }
  },
};

// ── Purchase orders ───────────────────────────────────────────────────
const PO_STATUS: Record<string, [string, string]> = {
  draft: ['muted', 'Draft'], ordered: ['info', 'Ordered'], partly_received: ['warn', 'Partly received'], received: ['ok', 'Received'], cancelled: ['muted', 'Cancelled'],
};

export const posPurchasePage: Page = {
  key: 'pos-purchase', title: 'Purchase Orders', icon: 'file', section: 'Stock', area: 'pos',
  async render(el, ctx, params) {
    el.innerHTML = `<div data-body>${empty('Loading…')}</div>`;
    const body = el.querySelector<HTMLElement>('[data-body]')!;
    try {
      const stores = (await posStores(ctx)).filter((s) => s.settings?.enabled);
      if (!stores.length) { body.innerHTML = empty('No shop in your list has POS on.'); return; }
      const items = await stockItems(ctx);
      body.innerHTML = `<div class="toolbar wrap">${storeSelect(stores, params.get('store') ?? '', true)}
          <select class="sel" data-status><option value="open">Open orders</option><option value="">All orders</option>${Object.entries(PO_STATUS).map(([k, v]) => `<option value="${k}">${v[1]}</option>`).join('')}</select>
          <span class="grow"></span><button class="btn sm" data-sups>${icon('users')}Suppliers</button><button class="btn sm primary" data-new>${icon('plus')}New order</button></div>
        <div class="card flush"><div class="tbl-wrap" data-list></div></div>
        <p class="muted small">Order from a supplier, then use “Receive goods” when the delivery comes: stock goes up and the order shows what is still missing.</p>`;
      const sEl = body.querySelector<HTMLSelectElement>('[data-store]')!, stEl = body.querySelector<HTMLSelectElement>('[data-status]')!;
      if (params.get('status') != null) stEl.value = params.get('status')!;
      const list = body.querySelector<HTMLElement>('[data-list]')!;
      const name = (pid: string) => items.find((i) => i.id === pid)?.name ?? '—';
      const unit = (pid: string) => items.find((i) => i.id === pid)?.unit ?? '';
      let pos: Row[] = [];
      async function load() {
        setParams('pos-purchase', { store: sEl.value, status: stEl.value });
        list.innerHTML = empty('Loading…');
        try {
          let qy = sb.from('pos_purchase_orders').select('*, items:pos_po_items(*), sup:supplier_id(name, phone), shop:store_id(name)').order('created_at', { ascending: false }).limit(300)
            .in('store_id', sEl.value ? [sEl.value] : stores.map((s) => s.id));
          if (stEl.value === 'open') qy = qy.in('status', ['draft', 'ordered', 'partly_received']);
          else if (stEl.value) qy = qy.eq('status', stEl.value);
          pos = await q<Row[]>(qy);
          list.innerHTML = pos.length ? `<table class="tbl"><thead><tr><th>Number</th><th>Supplier</th><th>Shop</th><th>Expected</th><th class="r">Value</th><th>Arrived</th><th>Status</th></tr></thead><tbody>
            ${pos.map((o) => { const tot = (o.items as Row[]).reduce((a, x) => a + Number(x.quantity) * Number(x.cost), 0);
              const done = (o.items as Row[]).filter((x) => Number(x.received_qty) >= Number(x.quantity)).length;
              return `<tr class="click" data-open="${o.id}"><td class="nowrap"><b>${esc(o.number)}</b><div class="tiny muted">${esc(fmtDay(o.created_at))}</div></td><td>${esc(o.sup?.name)}</td><td>${esc(o.shop?.name)}</td>
                <td class="nowrap">${o.expected_date ? esc(new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short' }).format(new Date(o.expected_date + 'T00:00:00'))) : '—'}</td>
                <td class="r nowrap">${rp(Math.round(tot))}</td><td>${done}/${o.items.length} items</td><td><span class="pill ${PO_STATUS[o.status][0]}">${PO_STATUS[o.status][1]}</span></td></tr>`; }).join('')}
            </tbody></table>` : empty(stEl.value === 'open' ? 'No open orders.' : 'No orders.');
          list.querySelectorAll<HTMLElement>('[data-open]').forEach((r) => r.addEventListener('click', () => detail(pos.find((o) => o.id === r.dataset.open)!)));
        } catch (e) { fail(list, e); }
      }

      function orderText(o: Row) {
        return `Purchase order ${o.number}\nShop: ${o.shop?.name}\n${o.expected_date ? `Needed by: ${o.expected_date}\n` : ''}\n` +
          (o.items as Row[]).map((x) => `- ${name(x.product_id)}: ${qty(x.quantity)} ${unit(x.product_id)}`).join('\n') + (o.note ? `\n\n${o.note}` : '') + '\n\nThank you.';
      }

      function detail(o: Row) {
        const tot = (o.items as Row[]).reduce((a, x) => a + Number(x.quantity) * Number(x.cost), 0);
        const manage = canManage(ctx, o.store_id);
        const open = ['draft', 'ordered', 'partly_received'].includes(o.status);
        const received = (o.items as Row[]).some((x) => Number(x.received_qty) > 0);
        const m = modal(`${o.number} · ${o.sup?.name}`, `<p><b>${esc(o.shop?.name)}</b> · ${esc(fmtDay(o.created_at))} <span class="pill ${PO_STATUS[o.status][0]}">${PO_STATUS[o.status][1]}</span>
            ${o.expected_date ? ` · needed by ${esc(o.expected_date)}` : ''}</p>${o.note ? `<p class="muted">${esc(o.note)}</p>` : ''}
          <table class="tbl"><thead><tr><th>Item</th><th class="r">Ordered</th><th class="r">Arrived</th><th class="r">Cost</th><th class="r">Total</th></tr></thead><tbody>
            ${(o.items as Row[]).map((x) => `<tr><td>${esc(name(x.product_id))}</td><td class="r nowrap">${qty(x.quantity)} ${esc(unit(x.product_id))}</td>
              <td class="r ${Number(x.received_qty) >= Number(x.quantity) ? 'ok-t' : Number(x.received_qty) ? 'warn-t' : ''}">${qty(x.received_qty)}</td>
              <td class="r nowrap">${rp(x.cost)}</td><td class="r nowrap">${rp(Math.round(Number(x.quantity) * Number(x.cost)))}</td></tr>`).join('')}
          </tbody><tfoot><tr><th colspan="4">Total</th><th class="r nowrap">${rp(Math.round(tot))}</th></tr></tfoot></table>
          <div class="actions left"><button class="btn sm" data-a="copy">${icon('copy')}Copy order text</button>
            ${o.sup?.phone ? `<a class="btn sm" target="_blank" rel="noopener" href="https://wa.me/${esc(waNum(o.sup.phone))}?text=${encodeURIComponent(orderText(o))}">${icon('phone')}WhatsApp supplier</a>` : ''}</div>
          <div class="actions">${manage && open ? `<button class="btn" data-a="cancel">${o.status === 'partly_received' ? 'Close order' : 'Cancel order'}</button>` : ''}
            ${manage && open && !received ? '<button class="btn" data-a="edit">Edit</button>' : ''}
            ${manage && o.status === 'draft' ? '<button class="btn primary" data-a="order">Mark as ordered</button>' : ''}
            ${manage && ['ordered', 'partly_received'].includes(o.status) ? `<button class="btn primary" data-a="receive">${icon('inbox')}Receive goods</button>` : ''}
            <button class="btn" data-close>Close</button></div>`, { wide: true });
        m.el.querySelectorAll<HTMLButtonElement>('[data-a]').forEach((b) => b.addEventListener('click', async () => {
          const a = b.dataset.a;
          if (a === 'copy') { await navigator.clipboard.writeText(orderText(o)).then(() => toast('Order text copied.'), () => toast('Could not copy.', 'bad')); return; }
          if (a === 'edit') { m.close(); return editor(o); }
          if (a === 'receive') { m.close(); return stockForm(ctx, 'receive', o.store_id, load, o); }
          if (a === 'order') {
            busy(b, true);
            try { await rpc('pos_save_po', { p: { id: o.id, store_id: o.store_id, supplier_id: o.supplier_id, expected_date: o.expected_date, note: o.note, status: 'ordered',
              items: (o.items as Row[]).map((x) => ({ product_id: x.product_id, qty: Number(x.quantity), cost: Number(x.cost) })) } }); toast('Marked as ordered.'); m.close(); load(); }
            catch (e) { toast((e as Error).message, 'bad'); busy(b, false); }
            return;
          }
          if (a === 'cancel') {
            if (!confirm(o.status === 'partly_received' ? 'Close this order? What arrived stays; the rest is no longer expected.' : 'Cancel this order?')) return;
            busy(b, true);
            try { await rpc('pos_cancel_po', { p_id: o.id }); toast('Done.'); m.close(); load(); } catch (e) { toast((e as Error).message, 'bad'); busy(b, false); }
          }
        }));
      }

      async function editor(o?: Row) {
        const sups = await q<Row[]>(sb.from('pos_suppliers').select('id, name').eq('active', true).order('name'));
        const mine = stores.filter((s) => canManage(ctx, s.id));
        if (!mine.length) return toast('You do not manage a shop with POS on.', 'bad');
        if (!sups.length) return toast(isAdmin(ctx) ? 'Add a supplier first (Suppliers button).' : 'Ask an Admin or Ops Head to add suppliers first.', 'bad');
        const m = modal(o ? `Edit ${o.number}` : 'New purchase order', `<form class="form">
            <div class="row2"><label>Shop<select name="store" class="sel">${mine.map((s) => `<option value="${s.id}" ${s.id === (o?.store_id ?? sEl.value) ? 'selected' : ''}>${esc(s.name)}</option>`).join('')}</select></label>
              <label>Supplier<select name="supplier" class="sel" required><option value="">Choose…</option>${sups.map((x) => `<option value="${x.id}" ${x.id === o?.supplier_id ? 'selected' : ''}>${esc(x.name)}</option>`).join('')}</select></label></div>
            <div class="row2"><label>Needed by<input type="date" name="date" value="${esc(o?.expected_date ?? '')}"></label><label>Note<input name="note" maxlength="300" value="${esc(o?.note ?? '')}"></label></div>
            <div data-lines></div>
            <div class="actions"><button type="button" class="btn" data-close>Cancel</button><button type="button" class="btn" data-draft>Save as draft</button><button class="btn primary" data-ok>Save as ordered</button></div></form>`, { wide: true });
        const form = m.el.querySelector<HTMLFormElement>('form')!;
        const storeSel = form.querySelector<HTMLSelectElement>('[name=store]')!;
        let ed = lineEditor(form.querySelector<HTMLElement>('[data-lines]')!, forShop(items, stores.find((s) => s.id === storeSel.value)), { cost: true });
        if (o) (o.items as Row[]).forEach((x) => ed.add(x.product_id, Number(x.quantity), Number(x.cost))); else ed.add();
        storeSel.addEventListener('change', () => { ed = lineEditor(form.querySelector<HTMLElement>('[data-lines]')!, forShop(items, stores.find((s) => s.id === storeSel.value)), { cost: true }); ed.add(); });
        async function save(status: 'draft' | 'ordered', btn: HTMLButtonElement) {
          const f = new FormData(form);
          if (!f.get('supplier')) return toast('Choose a supplier.', 'bad');
          const its = ed.get(); if (!its) return;
          busy(btn, true, 'Saving…');
          try {
            const r = await rpc<Row>('pos_save_po', { p: { id: o?.id ?? null, store_id: f.get('store'), supplier_id: f.get('supplier'), expected_date: f.get('date'), note: f.get('note'), status, items: its } });
            toast(`${r.number} saved.`); m.close(); load();
          } catch (e) { toast((e as Error).message, 'bad'); busy(btn, false); }
        }
        form.addEventListener('submit', (e) => { e.preventDefault(); save('ordered', form.querySelector<HTMLButtonElement>('[data-ok]')!); });
        form.querySelector<HTMLButtonElement>('[data-draft]')!.addEventListener('click', (e) => save('draft', e.target as HTMLButtonElement));
      }

      async function suppliers() {
        const admin = isAdmin(ctx);
        const sups = await q<Row[]>(sb.from('pos_suppliers').select('*').order('name'));
        const m = modal('Suppliers', `${sups.length ? `<table class="tbl"><thead><tr><th>Name</th><th>Phone</th><th>Note</th><th></th></tr></thead><tbody>
            ${sups.map((s) => `<tr class="${s.active ? '' : 'off'}"><td><b>${esc(s.name)}</b></td><td>${esc(s.phone ?? '')}</td><td class="small">${esc(s.note ?? '')}</td>
              <td class="r">${admin ? `<button class="btn sm" data-edit="${s.id}">Edit</button>` : ''}</td></tr>`).join('')}</tbody></table>` : empty('No suppliers yet.')}
          ${admin ? '' : '<p class="muted small">Only an Admin or Ops Head can add or change suppliers.</p>'}
          <div class="actions">${admin ? `<button class="btn" data-edit="">${icon('plus')}Add supplier</button>` : ''}<button class="btn primary" data-close>Done</button></div>`, { wide: true });
        m.el.querySelectorAll<HTMLButtonElement>('[data-edit]').forEach((b) => b.addEventListener('click', () => {
          const s = sups.find((x) => x.id === b.dataset.edit);
          m.close();
          const e = modal(s ? 'Edit supplier' : 'Add supplier', `<form class="form"><label>Name<input name="name" required maxlength="80" value="${esc(s?.name ?? '')}"></label>
              <label>Phone / WhatsApp<input name="phone" maxlength="30" value="${esc(s?.phone ?? '')}"></label><label>Note<input name="note" maxlength="300" value="${esc(s?.note ?? '')}" placeholder="What they deliver, when"></label>
              <label class="chk"><input type="checkbox" name="active" ${s?.active === false ? '' : 'checked'}> Active</label>
              <div class="actions"><button type="button" class="btn" data-close>Cancel</button><button class="btn primary">Save</button></div></form>`);
          const form = e.el.querySelector<HTMLFormElement>('form')!;
          form.addEventListener('submit', async (ev) => {
            ev.preventDefault(); const f = new FormData(form); const btn = form.querySelector<HTMLButtonElement>('button.primary')!; busy(btn, true);
            try { await rpc('pos_save_supplier', { p_id: s?.id ?? null, p_name: f.get('name'), p_phone: f.get('phone'), p_note: f.get('note'), p_active: !!f.get('active') }); toast('Saved.'); e.close(); suppliers(); }
            catch (err) { toast((err as Error).message, 'bad'); busy(btn, false); }
          });
        }));
      }

      [sEl, stEl].forEach((x) => x.addEventListener('change', load));
      body.querySelector('[data-new]')!.addEventListener('click', () => editor());
      body.querySelector('[data-sups]')!.addEventListener('click', () => suppliers());
      if (!stores.some((s) => canManage(ctx, s.id))) body.querySelector('[data-new]')!.remove();
      await load();
    } catch (e) { fail(body, e); }
  },
};

const waNum = (p: string) => { const d = p.replace(/\D/g, ''); return d.startsWith('0') ? '62' + d.slice(1) : d; };
