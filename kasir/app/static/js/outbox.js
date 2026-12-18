// Offline sales: an outbox in IndexedDB that is sent to the server every 15 s, when the internet comes back,
// and on every page load. Each sale keeps the id the tablet gave it, so sending it twice stores it once.
// Also registers the service worker (sw.js) for signed-in users and draws the online/offline badge.
(function () {
  const DB = 'kasir', STORE = 'outbox', EVERY = 15000;
  const user = () => (document.body && document.body.dataset.user) || '';
  const state = { online: navigator.onLine, pending: 0, failed: 0, syncing: false, login: false, items: [] };
  let dbp = null;

  function db() {
    if (!dbp) {
      dbp = new Promise((resolve, reject) => {
        const req = indexedDB.open(DB, 1);
        req.onupgradeneeded = () => {
          const s = req.result.createObjectStore(STORE, { keyPath: 'id' });
          s.createIndex('user', 'user');
        };
        req.onsuccess = () => resolve(req.result);
        req.onerror = () => reject(req.error);
      });
      dbp.catch(() => { dbp = null; });
    }
    return dbp;
  }
  async function tx(mode, fn) {
    const d = await db();
    return new Promise((resolve, reject) => {
      const t = d.transaction(STORE, mode);
      const out = fn(t.objectStore(STORE));
      t.oncomplete = () => resolve(out && 'result' in out ? out.result : undefined);
      t.onerror = () => reject(t.error);
      t.onabort = () => reject(t.error);
    });
  }
  const put = (e) => tx('readwrite', (s) => s.put(e));
  const del = (id) => tx('readwrite', (s) => s.delete(id));
  async function mine() {
    const u = user();
    if (!u) return [];
    const all = await tx('readonly', (s) => s.index('user').getAll(u));
    return (all || []).sort((a, b) => a.created - b.created);
  }

  function csrf() {
    const m = document.cookie.match(/(?:^|; )csrftoken=([^;]+)/);
    if (m) return decodeURIComponent(m[1]);
    try { return JSON.parse(document.body.getAttribute('hx-headers') || '{}')['X-CSRF-Token']; } catch (e) { return ''; }
  }

  async function refresh() {
    try {
      const items = await mine();
      state.items = items;
      state.pending = items.filter((e) => e.status === 'pending').length;
      state.failed = items.filter((e) => e.status === 'failed').length;
    } catch (e) { /* IndexedDB unavailable: nothing stored */ }
    window.dispatchEvent(new CustomEvent('kasir:outbox', { detail: { ...state } }));
    return state;
  }

  function setOnline(v) {
    if (state.online !== v) { state.online = v; refresh(); }
  }

  let running = null;
  function sync() {
    if (!running) running = doSync().finally(() => { running = null; });
    return running;
  }
  async function doSync() {
    if (!user()) return state;
    let items;
    try { items = (await mine()).filter((e) => e.status === 'pending'); } catch (e) { return state; }
    if (!items.length) {
      // Nothing to send: when we think we are offline, check cheaply whether the internet is back.
      if (!state.online && navigator.onLine) {
        try { const r = await fetch('/healthz', { cache: 'no-store' }); setOnline(r.ok); } catch (e) { setOnline(false); }
      }
      return refresh();
    }
    state.syncing = true; refresh();
    try {
      for (const e of items) {
        let r, res;
        try {
          r = await fetch('/pos/sales', {
            method: 'POST', credentials: 'same-origin', cache: 'no-store',
            headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf() }, body: JSON.stringify(e.body),
          });
        } catch (err) {
          state.online = false;  // still offline: try again later, in the same order
          break;
        }
        state.online = true;
        res = await r.json().catch(() => null);
        if (r.redirected || r.status === 401 || r.status === 403 || !res) {
          state.login = true;      // signed out (or the session expired): keep everything, send after login
          break;
        }
        state.login = false;
        if ((r.status === 200 || r.status === 201) && res.ok) {
          await del(e.id);
        } else if (r.status === 422) {
          e.status = 'failed';
          e.error = Object.values(res.errors || {}).join(' ');
          e.tries = (e.tries || 0) + 1;
          await put(e);
        } else {
          break;                   // server trouble (5xx): try again later
        }
      }
    } finally {
      state.syncing = false;
    }
    return refresh();
  }

  async function add(entry) {
    await put({ ...entry, user: user(), status: 'pending', error: '', tries: 0, created: Date.now() });
    return refresh();
  }
  async function retry(id) {
    const e = (await mine()).find((x) => x.id === id);
    if (e) { e.status = 'pending'; e.error = ''; await put(e); }
    await refresh();
    return sync();
  }
  async function discard(id) { await del(id); return refresh(); }

  async function clearCaches() {
    try {
      if ('caches' in window) for (const k of await caches.keys()) if (k.startsWith('kasir-')) await caches.delete(k);
    } catch (e) { /* ignore */ }
  }

  function text() {
    try { return JSON.parse(document.getElementById('outbox-text').textContent); } catch (e) { return {}; }
  }

  window.KasirOutbox = { add, sync, refresh, retry, discard, setOnline, state, clearCaches };

  // Badge + panel (Alpine component): online / offline / N waiting to sync / N failed.
  window.outboxBadge = function () {
    return {
      s: { ...state }, open: false, t: text(),
      init() {
        window.addEventListener('kasir:outbox', (e) => { this.s = e.detail; if (!e.detail.failed && !e.detail.pending) this.open = false; });
        refresh();
      },
      label() {
        if (this.s.failed) return this.t.failed.replace('{n}', this.s.failed);
        if (this.s.pending) return this.t.pending.replace('{n}', this.s.pending);
        return this.s.online ? this.t.online : this.t.offline;
      },
      tone() {
        if (this.s.failed) return 'chip-rose';
        if (this.s.pending || !this.s.online) return 'chip-amber';
        return 'chip-emerald';
      },
      rp: (n) => 'Rp ' + new Intl.NumberFormat('id-ID').format(n || 0),
      async again(id) { await retry(id); },
      async drop(id) { if (window.confirm(this.t.discard_confirm)) await discard(id); },
    };
  };

  function start() {
    if (!user()) {
      if (location.pathname === '/login') clearCaches();  // after sign-out: no copy of the last user's POS screen
      return;
    }
    if ('serviceWorker' in navigator) {
      navigator.serviceWorker.register('/sw.js', { scope: '/' }).catch(() => null);
    }
    window.addEventListener('online', () => { state.online = true; sync(); });
    window.addEventListener('offline', () => setOnline(false));
    setInterval(sync, EVERY);
    sync();

    // Signing out or closing the shift with sales still waiting would hide them: ask first.
    document.addEventListener('submit', (e) => {
      const form = e.target;
      const isLogout = form.getAttribute('action') === '/logout';
      if (!isLogout && !form.hasAttribute('data-outbox-guard')) return;
      const waiting = state.pending + state.failed;
      if (waiting && !window.confirm(text().leave_confirm.replace('{n}', waiting))) {
        e.preventDefault(); e.stopImmediatePropagation(); return;
      }
      if (isLogout) clearCaches();  // the cached POS screen belongs to this user
    }, true);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();
