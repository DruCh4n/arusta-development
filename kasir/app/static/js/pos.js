// Cashier screen (Alpine component). Prices shown here are a preview: the server re-prices every sale.
// Without internet the sale is kept in the outbox (outbox.js) with a temporary number and sent later;
// then the server keeps the price shown here (the customer already paid it) and flags it if prices changed.
function posScreen() {
  const data = JSON.parse(document.getElementById('pos-data').textContent);
  const text = JSON.parse(document.getElementById('pos-text').textContent);
  const KEY = 'kasir.cart.' + data.shift;
  const byId = Object.fromEntries(data.items.map((p) => [p.id, p]));
  const fmt = new Intl.NumberFormat('id-ID');
  // Round half up, like app/tax.py (the server is the one that counts).
  const rhu = (x) => Math.floor(x + 0.5 + 1e-9);
  const uuid = () => (crypto.randomUUID ? crypto.randomUUID()
    : '10000000-1000-4000-8000-100000000000'.replace(/[018]/g, (c) => (c ^ (crypto.getRandomValues(new Uint8Array(1))[0] & (15 >> (c / 4)))).toString(16)));
  const csrf = () => JSON.parse(document.body.getAttribute('hx-headers') || '{}')['X-CSRF-Token'];

  return {
    data, text, q: '', cat: '', cart: [], orderDiscount: 0, note: '', sheet: false,
    payOpen: false, method: 'cash', tendered: 0, reference: '', parts: [], splitOpen: false, partAmount: 0, apUser: '', apPin: '', apError: '', busy: false, error: '', done: null, saleId: null,
    printerOpen: false, pr: { kind: '', paper: 58, auto: true, drawer: true }, prOk: false, prBusy: false, can: {},

    init() {
      try {
        const saved = JSON.parse(localStorage.getItem(KEY) || 'null');
        if (saved) {
          this.cart = (saved.cart || []).filter((l) => byId[l.id]).map((l) => ({ ...l, price: byId[l.id].price, edit: false }));
          this.orderDiscount = saved.orderDiscount || 0; this.note = saved.note || ''; this.saleId = saved.saleId || null;
        }
      } catch (e) { /* storage blocked: start empty */ }
      this.loadPrinter();
      this.flushDrawerLog();
      // Keep the product photos for offline use (the service worker stores them).
      const imgs = this.data.items.map((p) => p.image).filter(Boolean);
      if (this.data.qris) imgs.push(this.data.qris);
      if (imgs.length && navigator.serviceWorker) {
        navigator.serviceWorker.ready.then((reg) => reg.active && reg.active.postMessage({ type: 'warm', urls: imgs })).catch(() => null);
      }
    },
    save() {
      try {
        localStorage.setItem(KEY, JSON.stringify({ cart: this.cart.map(({ edit, ...l }) => l), orderDiscount: this.orderDiscount, note: this.note, saleId: this.saleId }));
      } catch (e) { /* ignore */ }
    },
    rp: (n) => 'Rp ' + fmt.format(n || 0),
    dots: (n) => (n ? fmt.format(n) : ''),
    num: (s) => parseInt(String(s).replace(/\D/g, '') || '0', 10),
    pct: (base, p) => rhu(base * p / 100),

    shown() {
      const q = this.q.trim().toLowerCase();
      return this.data.items.filter((p) => (!this.cat || p.category_id === this.cat)
        && (!q || p.name.toLowerCase().includes(q) || p.sku.toLowerCase().includes(q)));
    },
    // Tiles: variants (a frame in several colours/sizes) share one tile; tapping it opens the picker.
    tiles() {
      const out = []; const groups = {};
      for (const p of this.shown()) {
        if (!p.model) { out.push(p); continue; }
        let g = groups[p.model];
        if (!g) {
          g = groups[p.model] = { id: p.model, group: true, name: p.model_name, emoji: p.emoji, image: p.image,
            price: p.price, max: p.price, low: false, variants: [] };
          out.push(g);
        }
        g.variants.push(p); g.price = Math.min(g.price, p.price); g.max = Math.max(g.max, p.price);
        g.low = g.low || p.low; g.image = g.image || p.image;
      }
      return out;
    },
    pick: null,
    tap(p) {
      if (!p.group) this.add(p);
      else if (p.variants.length === 1) this.add(p.variants[0]);
      else this.pick = p;
    },
    choose(v) { this.add(v); this.pick = null; },
    tileQty(p) { return p.group ? +p.variants.reduce((a, v) => a + this.qtyOf(v.id), 0).toFixed(3) : this.qtyOf(p.id); },
    tilePrice(p) { return p.group && p.max !== p.price ? this.text.from + ' ' + this.rp(p.price) : this.rp(p.price); },
    qtyOf(id) { const l = this.cart.find((x) => x.id === id); return l ? +l.qty.toFixed(3) : 0; },
    count() { return +this.cart.reduce((a, l) => a + l.qty, 0).toFixed(3); },
    add(p) {
      const l = this.cart.find((x) => x.id === p.id);
      if (l) l.qty = +(l.qty + 1).toFixed(3);
      else this.cart.push({ id: p.id, name: p.name, unit: p.unit, price: p.price, qty: 1, discount: 0, edit: false });
      this.saleId = null; this.save();
    },
    dec(i) {
      const l = this.cart[i];
      if (l.qty > 1) l.qty = +(l.qty - 1).toFixed(3); else this.cart.splice(i, 1);
      this.saleId = null; this.save();
    },
    setQty(i, v) {
      const n = Math.round(parseFloat(String(v).replace(',', '.')) * 1000) / 1000;
      if (n > 0) this.cart[i].qty = n; else this.cart.splice(i, 1);
      this.saleId = null; this.save();
    },
    clear() { this.cart = []; this.orderDiscount = 0; this.note = ''; this.saleId = null; this.sheet = false; this.save(); },

    gross(l) { return rhu(l.price * l.qty); },
    lineTotal(l) { return this.gross(l) - Math.min(l.discount, this.gross(l)); },
    subtotal() { return this.cart.reduce((a, l) => a + this.lineTotal(l), 0); },
    // Discount limit for this cashier's role: above it an owner/manager types their PIN (checked by the server).
    discountPct() {
      const gross = this.cart.reduce((a, l) => a + this.gross(l), 0);
      const disc = gross - this.subtotal() + Math.min(this.orderDiscount, this.subtotal());
      return gross ? Math.round(disc * 10000 / gross) / 100 : 0;
    },
    overLimit() { return this.data.discount_limit !== null && this.discountPct() > parseFloat(this.data.discount_limit); },
    needsApproval() { return this.overLimit() && navigator.onLine !== false; },
    totals() {
      const base = this.subtotal() - Math.min(this.orderDiscount, this.subtotal());
      const r = parseFloat(this.data.tax.rate) || 0;
      if (this.data.tax.mode === 'exclusive') { const tax = rhu(base * r / 100); return { tax, total: base + tax }; }
      if (this.data.tax.mode === 'inclusive') { const net = rhu(base / (1 + r / 100)); return { tax: base - net, total: base }; }
      return { tax: 0, total: base };
    },
    // Split payment: parts already taken (other methods); the method chosen now pays what is still due.
    paidParts() { return this.parts.reduce((a, p) => a + p.amount, 0); },
    due() { return Math.max(0, this.totals().total - this.paidParts()); },
    hasCash() { return this.parts.some((p) => p.method === 'cash'); },
    pick(m) { if (m === 'cash' && this.hasCash()) return; this.method = m; },
    canAddPart() {
      if (this.parts.length >= 3 || this.partAmount <= 0 || this.partAmount >= this.due()) return false;
      if (this.method === 'cash' && this.hasCash()) return false;
      return !((this.method === 'transfer' || this.method === 'card') && !this.reference.trim());
    },
    addPart() {
      if (!this.canAddPart()) return;
      this.parts.push({ method: this.method, amount: this.partAmount, tendered: this.method === 'cash' ? this.partAmount : null, reference: this.reference.trim() });
      this.partAmount = 0; this.reference = ''; this.tendered = 0; this.splitOpen = false;
      this.method = this.method === 'cash' ? 'qris' : (this.hasCash() ? 'qris' : 'cash');
    },
    removePart(i) { this.parts.splice(i, 1); this.tendered = 0; },
    quick() {
      const t = this.due();
      const out = new Set([t]);
      for (const step of [5000, 10000, 20000, 50000, 100000]) { const v = Math.ceil(t / step) * step; if (v > t) out.add(v); }
      return [...out].slice(0, 5);
    },
    openPay() {
      this.error = ''; this.tendered = 0; this.reference = ''; this.parts = []; this.splitOpen = false; this.partAmount = 0;
      this.method = 'cash'; this.payOpen = true; this.sheet = false; this.apUser = ''; this.apPin = ''; this.apError = '';
    },
    canPay() {
      if (!this.cart.length) return false;
      if (this.needsApproval() && !(this.apUser.trim() && this.apPin.trim())) return false;
      if (this.method === 'cash' && this.hasCash()) return false;
      if (this.method === 'cash') return this.tendered >= this.due();
      if (this.method === 'transfer' || this.method === 'card') return this.reference.trim().length > 0;
      return true;
    },

    async submit() {
      if (this.busy || !this.canPay()) return;
      this.busy = true; this.error = ''; this.apError = '';
      this.saleId = this.saleId || uuid();  // kept until it succeeds, so a retry never makes a second sale
      this.save();
      const body = {
        id: this.saleId, order_discount: this.orderDiscount, note: this.note,
        lines: this.cart.map((l) => ({ product_id: l.id, quantity: l.qty, discount: Math.min(l.discount, this.gross(l)) })),
        payments: [...this.parts, { method: this.method, amount: this.due(), tendered: this.method === 'cash' ? this.tendered : null, reference: this.reference.trim() }],
      };
      if (this.totals().total === 0) body.payments = [];
      if (this.overLimit() && this.apUser.trim()) body.approval = { username: this.apUser.trim(), pin: this.apPin.trim() };
      if (navigator.onLine === false) { await this.saveOffline(body); this.busy = false; return; }
      const ctl = new AbortController();
      const timer = setTimeout(() => ctl.abort(), 10000);  // a hanging connection counts as offline
      try {
        const r = await fetch('/pos/sales', {
          method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf() }, body: JSON.stringify(body),
          signal: ctl.signal,
        });
        clearTimeout(timer);
        const res = await r.json().catch(() => ({}));
        if (r.ok && res.ok) {
          this.done = res; this.payOpen = false;
          this.cart = []; this.orderDiscount = 0; this.note = ''; this.saleId = null; this.save();
          this.$nextTick(() => this.$refs.next && this.$refs.next.focus());
          this.autoPrint(body.payments);
        } else if (r.status === 401 || r.redirected) {
          this.error = 'Login?';
        } else {
          const errs = res.errors || {};
          if (errs.approval) { this.apError = errs.approval; this.apPin = ''; delete errs.approval; }
          this.error = Object.values(errs).join(' ') || (this.apError ? '' : 'Error ' + r.status);
        }
      } catch (e) {
        // No answer: maybe the sale reached the server, maybe not. The outbox resends it with the same id,
        // so it is stored exactly once either way.
        clearTimeout(timer);
        await this.saveOffline(body);
      } finally {
        this.busy = false;
      }
    },

    async saveOffline(body) {
      delete body.approval;  // a PIN is never stored on the tablet; the server flags the sale instead
      const now = new Date();
      const p2 = (n) => String(n).padStart(2, '0');
      const ymd = now.getFullYear() + p2(now.getMonth() + 1) + p2(now.getDate());
      const hms = p2(now.getHours()) + p2(now.getMinutes()) + p2(now.getSeconds());
      const ref = ('OFF-' + this.data.branch.code + '-' + ymd + '-' + hms + '-' + body.id.slice(0, 4)).toUpperCase().slice(0, 40);
      const t = this.totals();
      const lines = this.cart.map((l) => ({ ...l, discount: Math.min(l.discount, this.gross(l)) }));
      const offline = {
        ...body, offline: true, shift_id: this.data.shift, sold_at: now.toISOString(), offline_ref: ref,
        lines: lines.map((l) => ({ product_id: l.id, quantity: l.qty, discount: l.discount, unit_price: l.price })),
        tax: { mode: this.data.tax.mode, rate: this.data.tax.rate, name: this.data.tax.name },
        totals: { subtotal: this.subtotal(), tax: t.tax, total: t.total },
      };
      try {
        await window.KasirOutbox.add({ id: body.id, ref, total: t.total, body: offline });
        window.KasirOutbox.setOnline(false);
      } catch (e) {
        this.error = this.text.storage_fail;  // nothing saved: the cart stays, the cashier can try again
        return;
      }
      const change = body.payments.reduce((a, p) => a + (p.method === 'cash' ? Math.max(0, (p.tendered || 0) - p.amount) : 0), 0);
      const rc = this.data.receipt;
      const receipt = {
        store: rc.store, branch: this.data.branch.name, address: this.data.branch.address, header: rc.header, footer: rc.footer,
        receipt_no: ref, time: p2(now.getDate()) + '-' + p2(now.getMonth() + 1) + '-' + now.getFullYear() + ' ' + p2(now.getHours()) + ':' + p2(now.getMinutes()),
        cashier: rc.cashier, status: 'completed', offline_note: this.text.offline_note,
        lines: lines.map((l) => ({ name: l.name, qty: String(+l.qty.toFixed(3)), unit: l.unit, price: l.price, discount: l.discount, total: this.gross(l) - l.discount })),
        subtotal: this.subtotal(), order_discount: body.order_discount, tax: t.tax,
        tax_label: this.data.tax.mode === 'none' ? '' : this.data.tax.label + (this.data.tax.mode === 'inclusive' ? ' (' + this.text.included + ')' : ''),
        tax_mode: this.data.tax.mode, total: t.total,
        payments: body.payments.map((p) => ({ ...p, label: this.text.methods[p.method] })),
        change, balance: 0,
      };
      this.done = { offline: true, receipt_no: ref, total: t.total, change, receipt };
      this.payOpen = false;
      this.cart = []; this.orderDiscount = 0; this.note = ''; this.saleId = null; this.save();
      this.$nextTick(() => this.$refs.next && this.$refs.next.focus());
      this.autoPrint(body.payments);
    },
    async receiptData(done) {
      if (done.offline) return done.receipt;
      const r = await fetch(done.receipt_url + '.json');
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return r.json();
    },
    async printDirect() {  // the "print" button: a reprint never opens the drawer
      try {
        await window.KasirPrinter.print(await this.receiptData(this.done));
        this.done.printed = true; this.loadPrinter();
      } catch (e) {
        window.toast(this.text.printer_fail + ' ' + (e.message || ''), 'error');
      }
    },

    // ── Printer & cash drawer (settings are per device) ──
    async loadPrinter() {
      const P = window.KasirPrinter;
      if (!P) return;
      this.pr = P.settings(); this.can = P.supported();
      this.prOk = await P.ready();
    },
    savePrinter() { window.KasirPrinter && window.KasirPrinter.save(this.pr); },
    // After a paid sale: print by itself on a remembered printer, and open the drawer when cash changed hands.
    async autoPrint(payments) {
      const P = window.KasirPrinter;
      const done = this.done;
      if (!P || !done) return;
      const st = P.settings();
      if (!st.auto || !st.kind || !(await P.ready())) return;
      const cash = (payments || []).some((p) => p.method === 'cash');
      try {
        await P.print(await this.receiptData(done), null, { auto: true, drawer: st.drawer && cash });
        done.printed = true;
      } catch (e) {
        window.toast(this.text.printer_fail + ' ' + (e.message || ''), 'error');
      }
    },
    async connectPrinter(how) {
      this.prBusy = true;
      try {
        await window.KasirPrinter.connect(how);
        await this.loadPrinter();
        window.toast(this.text.printer_ok, 'success');
      } catch (e) {
        if (e && e.name === 'NotFoundError') return;  // the cashier closed the chooser
        window.toast(this.text.printer_fail + ' ' + (e.message || '') + (how === 'usb' ? ' ' + this.text.printer_usb_help : ''), 'error');
      } finally { this.prBusy = false; }
    },
    async testPrint() {
      this.prBusy = true;
      try { await window.KasirPrinter.test(this.data.receipt.store); await this.loadPrinter(); } catch (e) {
        window.toast(this.text.printer_fail + ' ' + (e.message || ''), 'error');
      } finally { this.prBusy = false; }
    },
    // "Buka laci": open the drawer without a sale. Always written to the activity log (later, if offline).
    async openDrawer() {
      this.prBusy = true;
      try {
        await window.KasirPrinter.openDrawer();
        await this.logDrawer(new Date().toISOString());
        window.toast(this.text.drawer_opened, 'success');
      } catch (e) {
        window.toast(this.text.printer_fail + ' ' + (e.message || ''), 'error');
      } finally { this.prBusy = false; }
    },
    drawerKey() { return 'kasir.drawerlog.' + this.data.shift; },
    async logDrawer(at) {
      let q = [];
      try { q = JSON.parse(localStorage.getItem(this.drawerKey()) || '[]'); } catch (e) { /* ignore */ }
      q.push(at);
      try { localStorage.setItem(this.drawerKey(), JSON.stringify(q.slice(-20))); } catch (e) { /* ignore */ }
      await this.flushDrawerLog();
    },
    async flushDrawerLog() {
      let q = [];
      try { q = JSON.parse(localStorage.getItem(this.drawerKey()) || '[]'); } catch (e) { return; }
      if (!q.length || navigator.onLine === false) return;
      try {
        const r = await fetch('/pos/drawer', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf() },
          body: JSON.stringify({ shift_id: this.data.shift, times: q }) });
        if (r.ok) localStorage.removeItem(this.drawerKey());
      } catch (e) { /* offline: kept for the next try */ }
    },
  };
}
