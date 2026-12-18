// Cashier screen (Alpine component). Prices shown here are a preview: the server re-prices every sale.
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
    payOpen: false, method: 'cash', tendered: 0, reference: '', busy: false, error: '', done: null, saleId: null,

    init() {
      try {
        const saved = JSON.parse(localStorage.getItem(KEY) || 'null');
        if (saved) {
          this.cart = (saved.cart || []).filter((l) => byId[l.id]).map((l) => ({ ...l, price: byId[l.id].price, edit: false }));
          this.orderDiscount = saved.orderDiscount || 0; this.note = saved.note || ''; this.saleId = saved.saleId || null;
        }
      } catch (e) { /* storage blocked: start empty */ }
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
    totals() {
      const base = this.subtotal() - Math.min(this.orderDiscount, this.subtotal());
      const r = parseFloat(this.data.tax.rate) || 0;
      if (this.data.tax.mode === 'exclusive') { const tax = rhu(base * r / 100); return { tax, total: base + tax }; }
      if (this.data.tax.mode === 'inclusive') { const net = rhu(base / (1 + r / 100)); return { tax: base - net, total: base }; }
      return { tax: 0, total: base };
    },
    quick() {
      const t = this.totals().total;
      const out = new Set([t]);
      for (const step of [5000, 10000, 20000, 50000, 100000]) { const v = Math.ceil(t / step) * step; if (v > t) out.add(v); }
      return [...out].slice(0, 5);
    },
    openPay() { this.error = ''; this.tendered = 0; this.reference = ''; this.payOpen = true; this.sheet = false; },
    canPay() {
      if (!this.cart.length) return false;
      if (this.method === 'cash') return this.tendered >= this.totals().total;
      if (this.method === 'transfer' || this.method === 'card') return this.reference.trim().length > 0;
      return true;
    },

    async submit() {
      if (this.busy || !this.canPay()) return;
      this.busy = true; this.error = '';
      this.saleId = this.saleId || uuid();  // kept until it succeeds, so a retry never makes a second sale
      this.save();
      const body = {
        id: this.saleId, order_discount: this.orderDiscount, note: this.note,
        lines: this.cart.map((l) => ({ product_id: l.id, quantity: l.qty, discount: Math.min(l.discount, this.gross(l)) })),
        payment: { method: this.method, tendered: this.method === 'cash' ? this.tendered : null, reference: this.reference },
      };
      try {
        const r = await fetch('/pos/sales', {
          method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf() }, body: JSON.stringify(body),
        });
        const res = await r.json().catch(() => ({}));
        if (r.ok && res.ok) {
          this.done = res; this.payOpen = false;
          this.cart = []; this.orderDiscount = 0; this.note = ''; this.saleId = null; this.save();
          this.$nextTick(() => this.$refs.next && this.$refs.next.focus());
        } else if (r.status === 401 || r.redirected) {
          this.error = 'Login?';
        } else {
          this.error = Object.values(res.errors || {}).join(' ') || ('Error ' + r.status);
        }
      } catch (e) {
        this.error = this.text.offline;
      } finally {
        this.busy = false;
      }
    },
    async printDirect() {
      try {
        const r = await fetch(this.done.receipt_url + '.json');
        await window.KasirPrinter.print(await r.json());
      } catch (e) {
        window.toast(this.text.printer_fail + ' ' + (e.message || ''), 'error');
      }
    },
  };
}
