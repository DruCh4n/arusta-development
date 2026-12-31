// The till: a shop tablet (or a manager's screen) where a cashier signs in with their PIN and sells.
import { sb, q, rpc, type Row } from '../supa';
import { esc, icon, toast, modal, empty, busy, fail } from '../ui';
import { setParams, type Page } from '../web/pages';
import { posStores, rp, thumb, variantLabel, photoUrl, CASHIER_COLS, type PosStore } from './common';
import { totals, METHODS, showReceipt, approverFields, readApprover, fmtTime, type ReceiptData } from './sale';
import { outbox, enqueue, dropQueued, isNetErr, syncOutbox, startSync, cachedRead } from './outbox';
import { getCfg, saveCfg, connectUsb, testPrint, openDrawer, usbSupported } from './printer';

// One live till at a time: window events (connection, outbox) refresh whichever till is on screen.
let refreshTill: (() => void) | null = null;
window.addEventListener('pragma-outbox', () => refreshTill?.());
window.addEventListener('online', () => refreshTill?.());
window.addEventListener('offline', () => refreshTill?.());

interface Sess { session: string; employee_id: string; name: string; is_supervisor: boolean; max_discount_pct: number }
interface Line { p: Row; model: Row | null; price: number; qty: number }

const sessKey = (store: string) => `pragma.till.${store}`;
const ENDED = /Sign in with your PIN again/;

export const posTillPage: Page = {
  key: 'pos-till', title: 'Till', icon: 'receipt', section: 'Selling', area: 'pos',
  async render(el, ctx, params) {
    el.innerHTML = `<div class="till-wrap" data-root>${empty('Loading…')}</div>`;
    const root = el.querySelector<HTMLElement>('[data-root]')!;
    let stores: PosStore[] = [];
    try { stores = (await cachedRead('pragma.till.stores', () => posStores(ctx))).data.filter((s) => s.settings?.enabled); } catch (e) { return fail(root, e); }
    if (!stores.length) { root.innerHTML = empty('No shop in your list has POS on. Switch it on in Shop Settings.'); return; }
    let store = stores.find((s) => s.id === params.get('store')) ?? stores[0];

    let g: Row = {}, cashiers: Row[] = [], cats: Row[] = [], prods: Row[] = [], sprices: Row[] = [];
    let shift: Row | null = null;
    let stockQ: Row[] = [], recipes: Row[] = [];
    let sess: Sess | null = null;
    let cart: Line[] = [];
    let discountPct = 0;
    let approver: { id: string; pin: string } | null = null;
    let customer = '';
    let catFilter = '', term = '';
    let offline = false;
    const cacheKey = `pragma.till.cache.${store.id}`;
    startSync();

    const taxPct = () => Number(store.settings?.tax_pct ?? g.tax_pct ?? 0);
    const supervisors = () => cashiers.filter((c) => c.is_supervisor && c.can_sell && c.pin_set_at);
    const saveSess = (s: Sess | null) => { sess = s; s ? localStorage.setItem(sessKey(store.id), JSON.stringify(s)) : localStorage.removeItem(sessKey(store.id)); };
    try { sess = JSON.parse(localStorage.getItem(sessKey(store.id)) ?? 'null'); } catch { sess = null; }

    /** Calls a till function; undefined means it failed (and was shown). A session that ended sends the cashier back to the PIN screen. */
    async function call<T = Row>(fn: string, args: Row): Promise<T | null | undefined> {
      try { return await rpc<T>(fn, args); } catch (e) {
        const msg = (e as Error).message;
        if (isNetErr(e)) { offline = true; syncPill(); toast('No internet. This needs a connection: try again when it is back.', 'bad'); return undefined; }
        toast(msg, 'bad');
        if (ENDED.test(msg)) { saveSess(null); draw(); }
        return undefined;
      }
    }

    /** Loads the menu, cashiers and shift. Offline, the copy saved on this device is used. */
    async function load() {
      const r = await cachedRead(cacheKey, async () => { await loadLive(); return { g, cashiers, cats, prods, sprices, shift, stockQ, recipes }; });
      ({ g, cashiers, cats, prods, sprices, shift } = r.data);
      stockQ = r.data.stockQ ?? []; recipes = r.data.recipes ?? [];
      offline = r.offline;
    }
    async function loadLive() {
      const [gs, cs, emps, cat, pr, sp, sh, stq, rec] = await Promise.all([
        q<Row[]>(sb.from('pos_settings').select('*')),
        q<Row[]>(sb.from('pos_cashiers').select(CASHIER_COLS)),
        q<Row[]>(sb.from('employees').select('id, full_name, position, home_store_id, active').eq('active', true)),
        q<Row[]>(sb.from('pos_categories').select('*').eq('active', true).order('sort_order').order('name')),
        q<Row[]>(sb.from('pos_products').select('*').eq('active', true).order('name')),
        q<Row[]>(sb.from('pos_store_prices').select('*').eq('store_id', store.id)),
        q<Row[]>(sb.from('pos_shifts').select('*').eq('store_id', store.id).is('closed_at', null)),
        q<Row[]>(sb.from('pos_stock').select('product_id, quantity').eq('store_id', store.id)),
        q<Row[]>(sb.from('pos_recipe_items').select('product_id, component_id, quantity')),
      ]);
      g = gs[0] ?? {};
      cashiers = cs.flatMap((c): Row[] => { const e = emps.find((x) => x.id === c.employee_id); return e ? [{ ...c, name: e.full_name, position: e.position, home: e.home_store_id }] : []; })
        .sort((a, b) => a.name.localeCompare(b.name));
      const type = store.settings?.shop_type ?? 'cafe';
      cats = cat.filter((c) => !c.shop_type || c.shop_type === type);
      prods = pr; sprices = sp; shift = sh[0] ?? null; stockQ = stq; recipes = rec;
    }

    const spOf = (id: string) => sprices.find((x) => x.product_id === id);
    const priceOf = (p: Row, model: Row | null) => Number(spOf(p.id)?.price ?? p.price ?? model?.price ?? 0);
    const soldHere = (p: Row) => spOf(p.id)?.available !== false;
    const versionsOf = (p: Row) => prods.filter((v) => v.variant_of === p.id);
    // Stock: how many of an item can still be made or sold here (the database checks again on every sale).
    const counted = (id: string) => { const x = prods.find((p) => p.id === id); return !!x?.tracks_stock && !prods.some((v) => v.variant_of === id); };
    const onHand = (id: string) => Number(stockQ.find((x) => x.product_id === id)?.quantity ?? 0);
    function canMake(p: Row): number {
      if (offline || !navigator.onLine) return Infinity;
      let n = counted(p.id) ? onHand(p.id) : Infinity;
      for (const r of recipes.filter((x) => x.product_id === p.id && counted(x.component_id))) n = Math.min(n, Math.floor(onHand(r.component_id) / Number(r.quantity)));
      return n;
    }
    const left = (p: Row) => canMake(p) - (cart.find((l) => l.p.id === p.id)?.qty ?? 0);
    async function refreshStock() {
      try { stockQ = await q<Row[]>(sb.from('pos_stock').select('product_id, quantity').eq('store_id', store.id)); if (root.querySelector('[data-grid]')) drawGrid(); } catch { /* keep the last copy */ }
    }
    /** What this shop's till sells: menu items in this shop type's categories, sold here. */
    function menu(): Row[] {
      return prods.filter((p) => p.on_menu && !p.variant_of && (!p.category_id || cats.some((c) => c.id === p.category_id))).filter((p) => {
        const vs = versionsOf(p);
        return vs.length ? vs.some(soldHere) : soldHere(p);
      });
    }

    function header(title: string, right = '') {
      return `<div class="till-bar"><div class="till-store">${icon('store')}${stores.length > 1
        ? `<select class="sel" data-store>${stores.map((s) => `<option value="${s.id}" ${s.id === store.id ? 'selected' : ''}>${esc(s.name)}</option>`).join('')}</select>`
        : `<b>${esc(store.name)}</b>`}<span class="muted small">${esc(title)}</span></div><div class="till-bar-r"><button class="sync-pill" data-sync hidden></button>${right}</div></div>`;
    }
    const mine = () => outbox().filter((x) => x.store_id === store.id);
    function syncPill() {
      const b = root.querySelector<HTMLButtonElement>('[data-sync]');
      if (!b) return;
      const n = mine().length, bad = mine().filter((x) => x.error).length;
      const off = offline || !navigator.onLine;
      b.hidden = !off && !n;
      b.className = `sync-pill ${bad ? 'bad' : off ? 'off' : 'wait'}`;
      b.innerHTML = `${icon(off ? 'alert' : 'refresh')}${off ? 'Offline' : ''}${off && n ? ' · ' : ''}${n ? `${n} sale${n > 1 ? 's' : ''} ${bad ? 'need attention' : 'waiting to send'}` : ''}`;
    }
    refreshTill = () => { if (!root.isConnected) return; if (navigator.onLine && offline) { offline = false; } syncPill(); };
    function wireHeader() {
      syncPill();
      root.querySelector('[data-sync]')?.addEventListener('click', outboxBox);
      root.querySelector<HTMLSelectElement>('[data-store]')?.addEventListener('change', (e) => {
        setParams('pos-till', { store: (e.target as HTMLSelectElement).value });
        location.reload();
      });
    }

    function draw() {
      if (!sess) return drawLock();
      if (!shift) return drawOpenShift();
      drawSell();
    }

    // ── 1. PIN screen ─────────────────────────────────────────────────
    function drawLock() {
      const ok = cashiers.filter((c) => c.can_sell && c.pin_set_at);
      const here = ok.filter((c) => c.home === store.id), others = ok.filter((c) => c.home !== store.id);
      const card = (c: Row) => `<button class="cashier-btn" data-emp="${c.employee_id}"><span class="cav">${esc(c.name.split(' ').map((w: string) => w[0]).slice(0, 2).join(''))}</span>
        <b>${esc(c.name)}</b><small>${esc(c.position ?? '')}${c.is_supervisor ? ' · Supervisor' : ''}</small></button>`;
      root.innerHTML = `${header('Till locked')}
        <div class="till-lock"><h2>Who is selling?</h2><p class="muted">Tap your name and enter your 6-digit PIN.</p>
          ${here.length ? `<div class="cashier-grid">${here.map(card).join('')}</div>` : empty('No cashier with a PIN at this shop yet. Set PINs on the Cashiers page.')}
          ${others.length ? `<details class="others"><summary>Staff from other shops (${others.length})</summary><div class="cashier-grid">${others.map(card).join('')}</div></details>` : ''}
        </div>`;
      wireHeader();
      root.querySelectorAll<HTMLButtonElement>('[data-emp]').forEach((b) => b.addEventListener('click', () => pinPad(cashiers.find((c) => c.employee_id === b.dataset.emp)!)));
    }

    function pinPad(c: Row) {
      const m = modal(c.name, `<form class="pinpad"><p class="muted small">Enter your 6-digit PIN</p>
        <input name="pin" type="password" inputmode="numeric" pattern="[0-9]{6}" maxlength="6" autocomplete="off" class="pin-in big" autofocus>
        <div class="pin-msg" data-msg></div>
        <div class="keys">${[1, 2, 3, 4, 5, 6, 7, 8, 9].map((n) => `<button type="button" data-k="${n}">${n}</button>`).join('')}
          <button type="button" data-k="c">Clear</button><button type="button" data-k="0">0</button><button type="button" data-k="b" aria-label="Back">⌫</button></div></form>`);
      const input = m.el.querySelector<HTMLInputElement>('[name=pin]')!;
      const msg = m.el.querySelector<HTMLElement>('[data-msg]')!;
      let sending = false;
      async function submit() {
        if (sending || !/^\d{6}$/.test(input.value)) return;
        sending = true; msg.textContent = 'Checking…'; msg.className = 'pin-msg';
        try {
          const r = await rpc<Row>('pos_till_login', { p_store: store.id, p_employee: c.employee_id, p_pin: input.value });
          if (r.error) { msg.textContent = r.error; msg.className = 'pin-msg bad'; input.value = ''; }
          else { saveSess({ session: r.session, employee_id: r.employee_id, name: r.name, is_supervisor: r.is_supervisor, max_discount_pct: Number(r.max_discount_pct) }); m.close(); draw(); }
        } catch (e) {
          msg.textContent = isNetErr(e) ? 'No internet: PINs are checked online. Try again when the connection is back.' : (e as Error).message;
          msg.className = 'pin-msg bad'; input.value = '';
        }
        sending = false;
      }
      m.el.querySelectorAll<HTMLButtonElement>('[data-k]').forEach((b) => b.addEventListener('click', () => {
        const k = b.dataset.k!;
        input.value = k === 'c' ? '' : k === 'b' ? input.value.slice(0, -1) : (input.value + k).slice(0, 6);
        if (input.value.length === 6) submit();
      }));
      input.addEventListener('input', () => { input.value = input.value.replace(/\D/g, '').slice(0, 6); if (input.value.length === 6) submit(); });
      m.el.querySelector('form')!.addEventListener('submit', (e) => { e.preventDefault(); submit(); });
      setTimeout(() => input.focus(), 50);
    }

    async function lock() {
      if ((offline || !navigator.onLine) && !confirm('No internet: after locking, nobody can sign in until the connection is back. Lock anyway?')) return;
      if (sess) await rpc('pos_till_logout', { p_session: sess.session }).catch(() => {});
      saveSess(null); cart = []; discountPct = 0; approver = null; customer = '';
      draw();
    }

    // ── 2. Open a shift ───────────────────────────────────────────────
    function drawOpenShift() {
      root.innerHTML = `${header('No shift open', `<span class="small">${icon('user')}${esc(sess!.name)}</span><button class="btn sm" data-lock>${icon('lock')}Lock</button>`)}
        <div class="till-lock"><div class="card open-shift"><h2>Open the shift</h2>
          <p class="muted">Count the cash in the drawer before the first sale.</p>
          <form class="form"><label>Cash in the drawer (Rp)<input name="cash" type="number" min="0" step="1" required value="0" class="big-in"></label>
          <div class="actions left"><button class="btn primary">Open shift</button></div></form></div></div>`;
      wireHeader();
      root.querySelector('[data-lock]')!.addEventListener('click', lock);
      root.querySelector('form')!.addEventListener('submit', async (e) => {
        e.preventDefault();
        const btn = root.querySelector<HTMLButtonElement>('button.primary'); busy(btn, true, 'Opening…');
        const id = await call<string>('pos_open_shift', { p_session: sess!.session, p_cash: Number(new FormData(e.target as HTMLFormElement).get('cash') || 0) });
        if (id) { toast('Shift opened.'); await load(); draw(); } else busy(btn, false);
      });
    }

    // ── 3. Selling ────────────────────────────────────────────────────
    function drawSell() {
      root.innerHTML = `${header(`Shift since ${fmtTime(shift!.opened_at).split(', ')[1] ?? ''}`, `<span class="small">${icon('user')}${esc(sess!.name)}</span>
          <button class="btn sm" data-tillmenu>${icon('menu')}Till</button><button class="btn sm" data-lock>${icon('lock')}Lock</button>`)}
        <div class="till">
          <section class="till-menu">
            <div class="till-filters"><input type="search" class="sel" placeholder="Search menu" data-q value="${esc(term)}">
              <div class="chips" data-cats><button class="chip ${catFilter ? '' : 'on'}" data-cat="">All</button>${cats.filter((c) => menu().some((p) => p.category_id === c.id)).map((c) => `<button class="chip ${catFilter === c.id ? 'on' : ''}" data-cat="${c.id}">${esc(c.name)}</button>`).join('')}</div></div>
            <div class="till-grid" data-grid></div>
          </section>
          <aside class="till-cart">
            <div class="cart-lines" data-lines></div>
            <div class="cart-foot" data-foot></div>
          </aside>
        </div>`;
      wireHeader();
      root.querySelector('[data-lock]')!.addEventListener('click', lock);
      root.querySelector('[data-tillmenu]')!.addEventListener('click', tillMenu);
      root.querySelector<HTMLInputElement>('[data-q]')!.addEventListener('input', (e) => { term = (e.target as HTMLInputElement).value.trim().toLowerCase(); drawGrid(); });
      root.querySelectorAll<HTMLButtonElement>('[data-cat]').forEach((b) => b.addEventListener('click', () => {
        catFilter = b.dataset.cat!; root.querySelectorAll('[data-cat]').forEach((x) => x.classList.toggle('on', x === b)); drawGrid();
      }));
      drawGrid(); drawCart();
    }

    function drawGrid() {
      const grid = root.querySelector<HTMLElement>('[data-grid]')!;
      const items = menu().filter((p) => (!catFilter || p.category_id === catFilter) && (!term || p.name.toLowerCase().includes(term) || (p.sku ?? '').toLowerCase().includes(term)));
      grid.innerHTML = items.length ? items.map((p) => {
        const vs = versionsOf(p).filter(soldHere);
        const prices = vs.length ? vs.map((v) => priceOf(v, p)) : [priceOf(p, null)];
        const lo = Math.min(...prices), hi = Math.max(...prices);
        const out = vs.length ? vs.every((v) => canMake(v) < 1) : canMake(p) < 1;
        return `<button class="tile ${out ? 'out' : ''}" data-p="${p.id}" ${out ? 'disabled title="Out of stock"' : ''}>${out ? '<span class="out-tag">Out</span>' : ''}${thumb(p, 56)}<b>${esc(p.name)}</b><span>${lo === hi ? rp(lo) : `from ${rp(lo)}`}</span>${vs.length ? `<small>${vs.length} versions</small>` : ''}</button>`;
      }).join('') : empty('Nothing on the menu matches.');
      grid.querySelectorAll<HTMLButtonElement>('[data-p]').forEach((b) => b.addEventListener('click', () => pick(prods.find((p) => p.id === b.dataset.p)!)));
    }

    function pick(p: Row) {
      const vs = versionsOf(p);
      if (!vs.length) return add(p, null);
      const m = modal(`${p.name}: pick a version`, `<div class="ver-pick">${vs.map((v) => { const ok = soldHere(v) && canMake(v) >= 1; const n = canMake(v);
        return `<button class="tile ${ok ? '' : 'out'}" data-v="${v.id}" ${ok ? '' : 'disabled'}>
        <b>${esc(variantLabel(v))}</b><span>${rp(priceOf(v, p))}</span><small>${esc(v.sku ?? '')}${!soldHere(v) ? ' · not sold here' : n < 1 ? ' · out of stock' : n !== Infinity ? ` · ${n} left` : ''}</small></button>`; }).join('')}</div>`);
      m.el.querySelectorAll<HTMLButtonElement>('[data-v]').forEach((b) => b.addEventListener('click', () => { add(vs.find((v) => v.id === b.dataset.v)!, p); m.close(); }));
    }

    function add(p: Row, model: Row | null) {
      if (left(p) < 1) { const n = canMake(p); toast(n < 1 ? `${model?.name ?? p.name} is out of stock here.` : `Only ${n} left in stock.`, 'bad'); return; }
      const l = cart.find((x) => x.p.id === p.id);
      if (l) l.qty = Math.min(999, l.qty + 1); else cart.push({ p, model, price: priceOf(p, model), qty: 1 });
      drawCart();
    }

    const subtotal = () => cart.reduce((s, l) => s + l.price * l.qty, 0);
    const sums = () => totals(subtotal(), discountPct, g, taxPct());

    function drawCart() {
      const lines = root.querySelector<HTMLElement>('[data-lines]')!;
      const foot = root.querySelector<HTMLElement>('[data-foot]')!;
      lines.innerHTML = cart.length ? cart.map((l, i) => `<div class="cart-line"><div class="cl-name"><b>${esc(l.model?.name ?? l.p.name)}</b>${l.model ? `<small>${esc(variantLabel(l.p))}</small>` : ''}<small>${rp(l.price)}</small></div>
        <div class="qty"><button data-dec="${i}" aria-label="Less">−</button><span>${l.qty}</span><button data-inc="${i}" aria-label="More">+</button></div>
        <div class="cl-total">${rp(l.price * l.qty)}</div></div>`).join('') : `<div class="cart-empty">${icon('receipt')}<p>Tap items on the menu to add them.</p></div>`;
      const t = sums();
      foot.innerHTML = `<input class="sel" placeholder="Customer name (optional)" maxlength="80" data-cust value="${esc(customer)}">
        <div class="sum-rows">
          <div><span>Subtotal</span><span>${rp(t.subtotal)}</span></div>
          <div><button class="linkish" data-disc ${cart.length ? '' : 'disabled'}>${icon('tag')}${discountPct ? `Discount ${discountPct}%${approver ? ' (approved)' : ''}` : 'Add discount'}</button><span>${t.discount ? '−' + rp(t.discount) : ''}</span></div>
          ${t.service ? `<div><span>Service ${Number(g.service_pct)}%</span><span>${rp(t.service)}</span></div>` : ''}
          ${taxPct() ? `<div class="muted small"><span>${esc(g.tax_name ?? 'Tax')} ${taxPct()}%${g.prices_include_tax ? ' included' : ''}</span><span>${rp(t.tax)}</span></div>` : ''}
          ${t.rounding ? `<div class="muted small"><span>Rounding</span><span>${rp(t.rounding).replace('Rp -', '−Rp ')}</span></div>` : ''}
          <div class="sum-total"><span>Total</span><span>${rp(t.total)}</span></div></div>
        <div class="cart-actions"><button class="btn" data-clear ${cart.length ? '' : 'disabled'}>Clear</button><button class="btn primary big" data-pay ${cart.length ? '' : 'disabled'}>Pay ${rp(t.total)}</button></div>`;
      lines.querySelectorAll<HTMLButtonElement>('[data-inc]').forEach((b) => b.addEventListener('click', () => { const l = cart[Number(b.dataset.inc)]; if (left(l.p) < 1) return toast(`Only ${canMake(l.p)} left in stock.`, 'bad'); l.qty = Math.min(999, l.qty + 1); drawCart(); }));
      lines.querySelectorAll<HTMLButtonElement>('[data-dec]').forEach((b) => b.addEventListener('click', () => {
        const i = Number(b.dataset.dec); cart[i].qty -= 1; if (cart[i].qty <= 0) cart.splice(i, 1);
        if (!cart.length) { discountPct = 0; approver = null; }
        drawCart();
      }));
      foot.querySelector<HTMLInputElement>('[data-cust]')!.addEventListener('input', (e) => { customer = (e.target as HTMLInputElement).value; });
      foot.querySelector('[data-disc]')!.addEventListener('click', discountBox);
      foot.querySelector('[data-clear]')!.addEventListener('click', () => { cart = []; discountPct = 0; approver = null; customer = ''; drawCart(); });
      foot.querySelector('[data-pay]')!.addEventListener('click', payBox);
    }

    function discountBox() {
      const limit = sess!.max_discount_pct;
      const m = modal('Discount', `<form class="form"><label>Discount on the whole sale (%)<input name="pct" type="number" min="0" max="100" step="0.5" value="${discountPct || ''}" class="big-in" required></label>
        <div class="chips">${[5, 10, 15, 20, 25, 50].map((n) => `<button type="button" class="chip" data-n="${n}">${n}%</button>`).join('')}</div>
        <p class="muted small">You can give up to ${limit}% yourself. More needs a supervisor's PIN.</p>
        <div data-appr hidden>${approverFields(supervisors())}</div>
        <div class="actions"><button type="button" class="btn" data-none>No discount</button><button class="btn primary">Apply</button></div></form>`);
      const form = m.el.querySelector<HTMLFormElement>('form')!;
      const pct = form.querySelector<HTMLInputElement>('[name=pct]')!;
      const appr = form.querySelector<HTMLElement>('[data-appr]')!;
      const sync = () => { const need = Number(pct.value || 0) > limit; appr.hidden = !need; appr.querySelectorAll<HTMLInputElement | HTMLSelectElement>('select, input').forEach((x) => (x.required = need)); };
      pct.addEventListener('input', sync); sync();
      form.querySelectorAll<HTMLButtonElement>('[data-n]').forEach((b) => b.addEventListener('click', () => { pct.value = b.dataset.n!; sync(); }));
      form.querySelector('[data-none]')!.addEventListener('click', () => { discountPct = 0; approver = null; m.close(); drawCart(); });
      form.addEventListener('submit', (e) => {
        e.preventDefault();
        const v = Number(pct.value || 0);
        if (v < 0 || v > 100) return toast('Between 0 and 100%.', 'bad');
        if (v > limit && (offline || !navigator.onLine)) return toast(`No internet: above ${limit}% needs a supervisor PIN, which is checked online.`, 'bad');
        if (v > limit) { const a = readApprover(form); if (!a) return; approver = a; } else approver = null;
        discountPct = v; m.close(); drawCart();
      });
    }

    function payBox() {
      const t = sums();
      const clientId = crypto.randomUUID();   // the same id on a retry, so a sale is never saved twice
      const on = Object.keys(METHODS).filter((k) => g[`pay_${k}`]);
      const qris = store.settings?.qris_path ? photoUrl(store.settings.qris_path) : '';
      const m = modal('Payment', `<form class="pay">
        <div class="pay-total"><small>Total</small><b>${rp(t.total)}</b></div>
        <div data-pays></div>
        <div class="chips">${on.map((k) => `<button type="button" class="chip" data-add="${k}">${icon('plus')}${METHODS[k]}</button>`).join('')}</div>
        <div class="pay-sum" data-sum></div>
        <div class="actions"><button type="button" class="btn" data-close>Back</button><button class="btn primary big" data-ok>Complete sale</button></div></form>`, { wide: true });
      const form = m.el.querySelector<HTMLFormElement>('form')!;
      const box = form.querySelector<HTMLElement>('[data-pays]')!;
      const sumEl = form.querySelector<HTMLElement>('[data-sum]')!;
      const okBtn = form.querySelector<HTMLButtonElement>('[data-ok]')!;
      const amounts = () => [...box.querySelectorAll<HTMLElement>('.pay-line')].map((r) => ({
        method: r.dataset.m!, amount: Number((r.querySelector('[name=amt]') as HTMLInputElement).value || 0),
        reference: (r.querySelector('[name=ref]') as HTMLInputElement | null)?.value.trim() ?? '',
      }));
      function recalc() {
        const ps = amounts(); const paid = ps.reduce((s, p) => s + p.amount, 0);
        const cash = ps.filter((p) => p.method === 'cash').reduce((s, p) => s + p.amount, 0);
        const left = t.total - paid; const over = paid - t.total;
        const nonCashOver = paid - cash > t.total;
        sumEl.innerHTML = `<div><span>Paid</span><b>${rp(paid)}</b></div>${left > 0 ? `<div class="bad-t"><span>Still to pay</span><b>${rp(left)}</b></div>` : `<div class="${over > cash ? 'bad-t' : 'ok-t'}"><span>Change</span><b>${rp(over)}</b></div>`}
          ${nonCashOver ? '<p class="bad-t small">QRIS, transfer and card cannot be more than the total. Only cash gives change.</p>' : ''}`;
        okBtn.disabled = !ps.length || left > 0 || nonCashOver || ps.some((p) => p.amount <= 0);
      }
      function addLine(method: string, amount: number) {
        const extra = method === 'qris' ? (qris ? `<img src="${qris}" alt="QRIS" class="qris-img">` : '<p class="muted small">No QRIS picture for this shop yet (Shop Settings). Ask the customer to scan the stand.</p>')
          : method === 'transfer' ? `<p class="small transfer-note">${esc(g.transfer_note || 'Add the bank details in Shop Settings.')}</p>` : '';
        const cashBtns = method === 'cash' ? `<div class="chips">${[...new Set([t.total, Math.ceil(t.total / 50000) * 50000, Math.ceil(t.total / 100000) * 100000, Math.ceil(t.total / 100000) * 100000 + 100000])].filter((n) => n >= t.total).map((n) => `<button type="button" class="chip" data-cash="${n}">${n === t.total ? 'Exact' : rp(n)}</button>`).join('')}</div>` : '';
        box.insertAdjacentHTML('beforeend', `<div class="pay-line" data-m="${method}"><div class="pl-head"><b>${METHODS[method]}</b><button type="button" class="icon-btn" data-rm aria-label="Remove">${icon('x')}</button></div>
          <div class="row2"><label>Amount (Rp)<input name="amt" type="number" min="0" step="1" value="${amount}" class="big-in"></label>
          ${method === 'card' || method === 'transfer' ? `<label>Reference (optional)<input name="ref" maxlength="60" placeholder="${method === 'card' ? 'Approval code' : 'Sender name'}"></label>` : ''}</div>${cashBtns}${extra}</div>`);
        const line = box.lastElementChild as HTMLElement;
        line.querySelector('[data-rm]')!.addEventListener('click', () => { line.remove(); recalc(); });
        line.querySelector('[name=amt]')!.addEventListener('input', recalc);
        line.querySelectorAll<HTMLButtonElement>('[data-cash]').forEach((b) => b.addEventListener('click', () => { (line.querySelector('[name=amt]') as HTMLInputElement).value = b.dataset.cash!; recalc(); }));
        recalc();
      }
      form.querySelectorAll<HTMLButtonElement>('[data-add]').forEach((b) => b.addEventListener('click', () => {
        const left = Math.max(0, t.total - amounts().reduce((s, p) => s + p.amount, 0));
        addLine(b.dataset.add!, left);
      }));
      addLine(on.includes('cash') ? 'cash' : on[0], t.total);

      /** No connection: keep the sale on this device and give the customer an offline receipt. */
      function queue(payments: Row[]) {
        if (discountPct > sess!.max_discount_pct) { toast('No internet: a discount above your limit needs a supervisor PIN, which is checked online.', 'bad'); busy(okBtn, false); return; }
        const paid = payments.reduce((a, x) => a + x.amount, 0);
        enqueue({ client_id: clientId, store_id: store.id, session: sess!.session, created: new Date().toISOString(), total: t.total, cashier: sess!.name,
          p: { offline: true, sold_at: new Date().toISOString(), client_id: clientId, expected_total: t.total, discount_pct: discountPct,
            customer_name: customer, items: cart.map((l) => ({ product_id: l.p.id, quantity: l.qty })), payments } });
        const d: ReceiptData = {
          sale: { number: 'OFFLINE', created_at: new Date().toISOString(), status: 'completed', subtotal: t.subtotal, discount_pct: discountPct, discount: t.discount,
            service_pct: g.service_pct, service: t.service, tax_name: g.tax_name, tax_pct: taxPct(), prices_include_tax: g.prices_include_tax, tax: t.tax,
            rounding: t.rounding, total: t.total, paid, change: Math.max(0, paid - t.total), customer_name: customer },
          items: cart.map((l) => ({ name: l.model?.name ?? l.p.name, variant: l.model ? variantLabel(l.p) : '', quantity: l.qty, unit_price: l.price, line_total: l.price * l.qty, returned_qty: 0 })),
          payments, returns: [], store, storeSet: store.settings, g, cashier: sess!.name,
          note: 'Offline receipt: the receipt number is given when the tablet is back online.',
        };
        offline = true;
        m.close(); cart = []; discountPct = 0; approver = null; customer = '';
        drawCart(); syncPill();
        toast('No internet: the sale is saved on this tablet and sent when the connection is back.');
        const change = Math.max(0, paid - t.total);
        showReceipt(d, change ? `<span class="change-big">Change ${rp(change)}</span>` : '', { cash: true }).then((rm) => { rm.el.querySelector('.actions [data-close]')!.textContent = 'New sale'; });
      }

      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        busy(okBtn, true, 'Saving…');
        const payments = amounts().filter((p) => p.amount > 0);
        if (!navigator.onLine) return queue(payments);
        let r: Row | undefined;
        try {
          r = await rpc<Row>('pos_create_sale', { p_session: sess!.session, p: {
            client_id: clientId, expected_total: t.total, discount_pct: discountPct,
            approver_id: approver?.id ?? null, approver_pin: approver?.pin ?? null,
            customer_name: customer, items: cart.map((l) => ({ product_id: l.p.id, quantity: l.qty })), payments,
          } });
        } catch (err) {
          if (isNetErr(err)) return queue(payments);
          const msg = (err as Error).message;
          toast(msg, 'bad'); busy(okBtn, false);
          if (/Not enough/.test(msg)) refreshStock();
          if (ENDED.test(msg)) { m.close(); saveSess(null); draw(); }
          return;
        }
        if (!r) { busy(okBtn, false); return; }
        if (r.error) {
          toast(r.error, 'bad'); m.close();
          if (r.price_changed) { await load(); cart = cart.filter((l) => prods.some((p) => p.id === l.p.id)).map((l) => ({ ...l, price: priceOf(l.p, l.model) })); }
          if (r.need_approval) approver = null;
          drawSell();
          return;
        }
        m.close();
        cart = []; discountPct = 0; approver = null; customer = '';
        drawCart();
        refreshStock();
        const rm = await showReceipt(r.id, Number(r.change) ? `<span class="change-big">Change ${rp(r.change)}</span>` : '', { cash: true });
        rm.el.querySelector('.actions [data-close]')!.textContent = 'New sale';
      });
    }

    // ── Till menu: today's sales, cash in/out, close shift ────────────
    function tillMenu() {
      const m = modal('Till', `<div class="till-actions">
        <button class="btn" data-a="sales">${icon('list')}Sales this shift</button>
        <button class="btn" data-a="cash">${icon('swap')}Cash in / out</button>
        <button class="btn" data-a="close">${icon('door')}Close shift</button>
        <button class="btn" data-a="printer">${icon('receipt')}Printer &amp; drawer</button>
        ${getCfg().mode === 'usb' ? `<button class="btn" data-a="drawer">${icon('box')}Open cash drawer</button>` : ''}</div>`);
      m.el.querySelectorAll<HTMLButtonElement>('[data-a]').forEach((b) => b.addEventListener('click', () => {
        m.close();
        ({ sales: shiftSales, cash: cashBox, close: closeShift, printer: printerBox,
          drawer: () => openDrawer().catch((e) => toast((e as Error).message, 'bad')) } as Record<string, () => void>)[b.dataset.a!]();
      }));
    }

    async function shiftSales() {
      const m = modal('Sales this shift', `<div data-list>${empty('Loading…')}</div>`, { wide: true });
      const list = m.el.querySelector<HTMLElement>('[data-list]')!;
      try {
        const [sales, rets] = await Promise.all([
          q<Row[]>(sb.from('pos_sales').select('id, number, created_at, total, status, cashier_id').eq('shift_id', shift!.id).order('created_at', { ascending: false })),
          q<Row[]>(sb.from('pos_returns').select('sale_id, amount').eq('store_id', store.id).gte('created_at', shift!.opened_at)),
        ]);
        list.innerHTML = sales.length ? `<table class="tbl"><thead><tr><th>Receipt</th><th>Time</th><th class="r">Total</th><th></th><th></th></tr></thead><tbody>
          ${sales.map((s) => { const back = rets.filter((x) => x.sale_id === s.id).reduce((a, x) => a + Number(x.amount), 0);
            return `<tr><td><b>${esc(s.number)}</b></td><td>${esc(fmtTime(s.created_at).split(', ')[1] ?? '')}</td><td class="r">${rp(s.total)}</td>
            <td>${s.status === 'voided' ? '<span class="pill bad">Cancelled</span>' : back ? `<span class="pill warn">Refund ${rp(back)}</span>` : ''}</td>
            <td class="r nowrap"><button class="btn sm" data-view="${s.id}">Receipt</button>${s.status === 'completed' ? `<button class="btn sm" data-ret="${s.id}">Return</button>${back ? '' : `<button class="btn sm" data-void="${s.id}">Cancel</button>`}` : ''}</td></tr>`; }).join('')}</tbody></table>` : empty('No sales yet this shift.');
        list.querySelectorAll<HTMLButtonElement>('[data-view]').forEach((b) => b.addEventListener('click', () => showReceipt(b.dataset.view!)));
        list.querySelectorAll<HTMLButtonElement>('[data-void]').forEach((b) => b.addEventListener('click', () => { m.close(); voidBox(sales.find((s) => s.id === b.dataset.void)!); }));
        list.querySelectorAll<HTMLButtonElement>('[data-ret]').forEach((b) => b.addEventListener('click', () => { m.close(); returnBox(b.dataset.ret!); }));
      } catch (e) { fail(list, e); }
    }

    function voidBox(s: Row) {
      const m = modal(`Cancel ${s.number}`, `<form class="form"><p>The whole sale of <b>${rp(s.total)}</b> is cancelled. Give the money back the way it was paid.</p>
        <label>Reason<input name="reason" required maxlength="200" placeholder="e.g. wrong order, customer changed mind"></label>
        ${approverFields(supervisors(), sess!.is_supervisor ? sess!.employee_id : undefined)}
        <div class="actions"><button type="button" class="btn" data-close>Back</button><button class="btn primary">Cancel sale</button></div></form>`);
      const form = m.el.querySelector<HTMLFormElement>('form')!;
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        const a = readApprover(form); if (!a) return;
        const r = await call<Row>('pos_void_sale', { p_session: sess!.session, p_sale: s.id, p_reason: String(new FormData(form).get('reason')), p_approver: a.id, p_pin: a.pin });
        if (!r) return;
        if (r.error) return toast(r.error, 'bad');
        toast(`${s.number} cancelled.`); m.close();
      });
    }

    async function returnBox(saleId: string) {
      const [sale] = await q<Row[]>(sb.from('pos_sales').select('*').eq('id', saleId));
      const items = await q<Row[]>(sb.from('pos_sale_items').select('*').eq('sale_id', saleId).order('name'));
      const on = Object.keys(METHODS).filter((k) => g[`pay_${k}`]);
      const share = (i: Row, n: number) => Math.round((Number(i.line_total) * n / i.quantity) * Number(sale.total) / Math.max(1, Number(sale.subtotal)));
      const m = modal(`Return from ${sale.number}`, `<form class="form">
        <table class="tbl"><thead><tr><th>Item</th><th>Bought</th><th>Return</th><th class="r">Refund</th></tr></thead><tbody>
          ${items.map((i) => { const left = i.quantity - i.returned_qty; return `<tr><td>${esc(i.name)}${i.variant ? ` <small class="muted">${esc(i.variant)}</small>` : ''}</td><td>${i.quantity}${i.returned_qty ? ` <small class="muted">(${i.returned_qty} back)</small>` : ''}</td>
            <td><input type="number" min="0" max="${left}" value="0" data-item="${i.id}" class="qty-in" ${left ? '' : 'disabled'}></td><td class="r" data-amt="${i.id}">—</td></tr>`; }).join('')}</tbody></table>
        <div class="row2"><label>Money back by<select name="method" class="sel">${on.map((k) => `<option value="${k}">${METHODS[k]}</option>`).join('')}</select></label>
          <label>Reason<input name="reason" required maxlength="200" placeholder="e.g. faulty, wrong size"></label></div>
        <p class="small">Refund: <b data-total>Rp 0</b> <span class="muted">(the items' share of what was paid, discount included)</span></p>
        ${approverFields(supervisors(), sess!.is_supervisor ? sess!.employee_id : undefined)}
        <div class="actions"><button type="button" class="btn" data-close>Back</button><button class="btn primary">Return items</button></div></form>`, { wide: true });
      const form = m.el.querySelector<HTMLFormElement>('form')!;
      const picks = () => [...form.querySelectorAll<HTMLInputElement>('[data-item]')].map((x) => ({ sale_item_id: x.dataset.item!, quantity: Number(x.value || 0) })).filter((x) => x.quantity > 0);
      form.querySelectorAll<HTMLInputElement>('[data-item]').forEach((x) => x.addEventListener('input', () => {
        let sum = 0;
        items.forEach((i) => { const n = Number((form.querySelector(`[data-item="${i.id}"]`) as HTMLInputElement).value || 0); const a = n ? share(i, n) : 0; sum += a; form.querySelector(`[data-amt="${i.id}"]`)!.textContent = n ? rp(a) : '—'; });
        form.querySelector('[data-total]')!.textContent = rp(sum);
      }));
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        if (!picks().length) return toast('Choose at least one item to return.', 'bad');
        const a = readApprover(form); if (!a) return;
        const f = new FormData(form);
        const r = await call<Row>('pos_return_sale', { p_session: sess!.session, p_sale: saleId, p_items: picks(), p_method: String(f.get('method')), p_reason: String(f.get('reason')), p_approver: a.id, p_pin: a.pin });
        if (!r) return;
        if (r.error) return toast(r.error, 'bad');
        toast(`Returned. Give back ${rp(r.amount)} by ${METHODS[String(f.get('method'))]}.`); m.close();
      });
    }

    function cashBox() {
      const m = modal('Cash in / out', `<form class="form"><div class="chk-row"><label class="chk"><input type="radio" name="kind" value="out" checked> Cash out (e.g. buying ice, petty cash)</label>
        <label class="chk"><input type="radio" name="kind" value="in"> Cash in (e.g. extra change from the office)</label></div>
        <div class="row2"><label>Amount (Rp)<input name="amount" type="number" min="1" step="1" required class="big-in"></label><label>Reason<input name="reason" required maxlength="200"></label></div>
        <div class="actions"><button type="button" class="btn" data-close>Back</button><button class="btn primary">Save</button></div></form>`);
      m.el.querySelector('form')!.addEventListener('submit', async (e) => {
        e.preventDefault();
        const f = new FormData(e.target as HTMLFormElement);
        const ok = await call('pos_cash_move', { p_session: sess!.session, p_kind: String(f.get('kind')), p_amount: Number(f.get('amount')), p_reason: String(f.get('reason')) });
        if (ok !== undefined) { toast('Saved.'); m.close(); }
      });
    }

    async function closeShift() {
      if (mine().length) return toast(`${mine().length} offline sale(s) are still waiting to be sent. Close the shift after they are sent.`, 'bad');
      const sm = await call<Row>('pos_shift_summary', { p_shift: shift!.id });
      if (!sm) return;
      const by = sm.by_method ?? {}, ret = sm.returns ?? {};
      const row = (l: string, v: number, cls = '') => `<div class="${cls}"><span>${l}</span><span>${rp(v)}</span></div>`;
      const m = modal('Close shift', `<form class="form">
        <div class="sum-rows">
          ${row('Cash at the start', sm.opening_cash)}
          ${row('+ Cash payments', Number(by.cash ?? 0))}${row('− Change given', sm.change_given)}
          ${row('+ Cash in', sm.cash_in)}${row('− Cash out', sm.cash_out)}${row('− Cash refunds', Number(ret.cash ?? 0))}
          ${row('Should be in the drawer', sm.expected_cash, 'sum-total')}</div>
        <p class="muted small">${sm.sales_count} sales · ${rp(sm.sales_total)} · ${Object.entries(by).map(([k, v]) => `${METHODS[k]} ${rp(v as number)}`).join(' · ') || 'no payments'}${sm.voided_count ? ` · ${sm.voided_count} cancelled` : ''}</p>
        <label>Cash counted in the drawer (Rp)<input name="counted" type="number" min="0" step="1" required class="big-in"></label>
        <label>Note (optional)<input name="note" maxlength="200"></label>
        <div class="actions"><button type="button" class="btn" data-close>Back</button><button class="btn primary">Close shift</button></div></form>`);
      m.el.querySelector('form')!.addEventListener('submit', async (e) => {
        e.preventDefault();
        const f = new FormData(e.target as HTMLFormElement);
        const r = await call<Row>('pos_close_shift', { p_session: sess!.session, p_counted: Number(f.get('counted')), p_note: String(f.get('note') ?? '') });
        if (!r) return;
        m.close();
        const d = Number(r.difference);
        modal('Shift closed', `<div class="shift-result ${d === 0 ? 'ok' : d < 0 ? 'bad' : 'warn'}"><b>${d === 0 ? 'Cash matches' : d < 0 ? `Short ${rp(-d)}` : `Over ${rp(d)}`}</b>
          <p>Expected ${rp(r.expected_cash)} · counted ${rp(r.counted_cash)}</p></div><div class="actions"><button class="btn primary" data-close>OK</button></div>`);
        saveSess(null); shift = null; cart = [];
        draw();
      });
    }

    function outboxBox() {
      const list = mine();
      const m = modal('Offline sales on this tablet', `<p class="muted small">${offline || !navigator.onLine ? 'No internet right now. ' : ''}These sales were made without internet and are sent automatically when the connection is back.</p>
        ${list.length ? `<table class="tbl"><tbody>${list.map((x) => `<tr><td>${esc(fmtTime(x.created))}<div class="tiny muted">${esc(x.cashier)}</div></td><td class="r">${rp(x.total)}</td>
          <td>${x.error ? `<span class="bad-t small">${esc(x.error)}</span>` : '<span class="pill info">Waiting</span>'}</td>
          <td class="r">${x.error ? `<button class="btn sm" data-drop="${x.client_id}">Remove</button>` : ''}</td></tr>`).join('')}</tbody></table>` : empty('Nothing waiting.')}
        <div class="actions"><button class="btn" data-close>Close</button><button class="btn primary" data-send ${list.length ? '' : 'disabled'}>Send now</button></div>`);
      m.el.querySelector('[data-send]')?.addEventListener('click', async () => {
        const r = await syncOutbox();
        toast(navigator.onLine ? `${r.sent} sent${r.failed ? `, ${r.failed} need attention` : ''}.` : 'Still no internet.', r.failed ? 'bad' : 'ok');
        m.close(); if (mine().length) outboxBox();
      });
      m.el.querySelectorAll<HTMLButtonElement>('[data-drop]').forEach((b) => b.addEventListener('click', () => {
        if (!confirm('Remove this sale from the tablet? It will not be recorded. Only do this after writing it down for your manager.')) return;
        dropQueued(b.dataset.drop!); m.close(); outboxBox();
      }));
    }

    function printerBox() {
      const c = getCfg();
      const m = modal('Printer & drawer (this device)', `<form class="form">
        <label>How to print<select name="mode" class="sel"><option value="browser" ${c.mode === 'browser' ? 'selected' : ''}>Browser print (any printer)</option>
          <option value="usb" ${c.mode === 'usb' ? 'selected' : ''} ${usbSupported() ? '' : 'disabled'}>USB receipt printer (also opens the cash drawer)</option></select></label>
        ${usbSupported() ? '' : '<p class="muted small">This browser cannot reach USB printers directly. Use Chrome on an Android tablet or a computer for USB printing and the cash drawer.</p>'}
        <div class="row2"><label>Paper<select name="width" class="sel"><option value="58" ${c.width === 58 ? 'selected' : ''}>58 mm</option><option value="80" ${c.width === 80 ? 'selected' : ''}>80 mm</option></select></label>
          <div><div class="lbl">USB printer</div><p class="small">${esc(c.name ?? 'Not connected')}</p></div></div>
        <label class="chk"><input type="checkbox" name="auto" ${c.auto ? 'checked' : ''}> Print the receipt after every sale</label>
        <label class="chk"><input type="checkbox" name="drawer" ${c.drawer ? 'checked' : ''}> Open the cash drawer for cash payments (USB printer with drawer)</label>
        <div class="actions left"><button type="button" class="btn" data-connect ${usbSupported() ? '' : 'disabled'}>${icon('plus')}Connect USB printer</button>
          <button type="button" class="btn" data-test>Test print</button>${c.mode === 'usb' ? '<button type="button" class="btn" data-drawer>Open drawer</button>' : ''}</div>
        <div class="actions"><button class="btn primary" data-close>Done</button></div></form>`);
      const form = m.el.querySelector<HTMLFormElement>('form')!;
      const store_ = () => { const f = new FormData(form); saveCfg({ ...getCfg(), mode: (f.get('mode') as 'browser' | 'usb') ?? 'browser', width: Number(f.get('width')) === 80 ? 80 : 58, auto: !!f.get('auto'), drawer: !!f.get('drawer') }); };
      form.addEventListener('change', store_);
      form.addEventListener('submit', (e) => e.preventDefault());
      form.querySelector('[data-connect]')?.addEventListener('click', async () => {
        try { const n = await connectUsb(); toast(`Connected: ${n}`); m.close(); printerBox(); } catch (e) { if ((e as Error).name !== 'NotFoundError') toast((e as Error).message, 'bad'); }
      });
      form.querySelector('[data-test]')!.addEventListener('click', () => { store_(); testPrint().catch((e) => toast((e as Error).message, 'bad')); });
      form.querySelector('[data-drawer]')?.addEventListener('click', () => openDrawer().catch((e) => toast((e as Error).message, 'bad')));
    }

    try { await load(); draw(); if (offline) toast('No internet: using the menu saved on this tablet.', 'bad'); } catch (e) { fail(root, e); }
  },
};
