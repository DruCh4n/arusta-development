/* Kasir service worker. Served from /sw.js (scope "/") with the version and file list filled in by the server.
 *
 * Network first, always: when the internet works the cashier sees today's prices; when it does not,
 * the last copy of the POS screen, its scripts and the product photos come from the cache.
 * Sales made offline do NOT go through here: pos.js keeps them in IndexedDB (outbox.js) and sends them later.
 */
const VERSION = '__VERSION__';
const CACHE = 'kasir-' + VERSION;
const CORE = __CORE__;          // versioned static files (?v=<content hash>)
const OFFLINE_TEXT = __TEXT__;  // {title, body, open_pos}
const NAV_TIMEOUT = 5000;       // a page that has not answered after 5 s on a bad connection: use the copy

self.addEventListener('install', (event) => {
  event.waitUntil((async () => {
    const cache = await caches.open(CACHE);
    await Promise.all(CORE.map((u) => cache.add(u).catch(() => null)));
    await keep(cache, new Request('/pos'), true);
    await self.skipWaiting();
  })());
});

self.addEventListener('activate', (event) => {
  event.waitUntil((async () => {
    for (const k of await caches.keys()) if (k.startsWith('kasir-') && k !== CACHE) await caches.delete(k);
    await self.clients.claim();
  })());
});

self.addEventListener('message', (event) => {
  const msg = event.data || {};
  if (msg.type === 'warm' && Array.isArray(msg.urls)) {
    // The POS page asks us to keep the product photos it shows, so they also appear offline.
    event.waitUntil(caches.open(CACHE).then((c) => Promise.all(msg.urls.slice(0, 500).map(async (u) => {
      if (!(await c.match(u))) await keep(c, new Request(u), false);
    }))));
  } else if (msg.type === 'clear') {
    event.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k.startsWith('kasir-')).map((k) => caches.delete(k)))));
  }
});

// Fetch and store only clean, same-origin answers: never a redirect to the login page or an error page.
async function keep(cache, req, quiet) {
  try {
    const res = await fetch(req, { credentials: 'same-origin' });
    if (res.ok && !res.redirected && res.type === 'basic') await cache.put(req, res.clone());
    return res;
  } catch (e) {
    if (!quiet) throw e;
    return null;
  }
}

function cacheable(url) {
  return url.pathname === '/pos' || url.pathname === '/qris' || url.pathname.startsWith('/static/')
    || /^\/products\/[0-9a-f-]{36}\/image$/.test(url.pathname);
}

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (cacheable(url)) {
    event.respondWith(networkFirst(req, url.pathname === '/pos'));
  } else if (req.mode === 'navigate') {
    event.respondWith(fetch(req).catch(() => offlinePage()));
  }
});

async function networkFirst(req, isPage) {
  const cache = await caches.open(CACHE);
  try {
    const res = await (isPage ? withTimeout(fetch(req), NAV_TIMEOUT) : fetch(req));
    if (res.ok && !res.redirected && res.type === 'basic') {
      // /pos is stored under one key whatever its query string.
      await cache.put(isPage ? '/pos' : req, res.clone());
    }
    return res;
  } catch (e) {
    const hit = await cache.match(isPage ? '/pos' : req, { ignoreVary: true });
    if (hit) return hit;
    if (isPage) return offlinePage();
    return Response.error();
  }
}

function withTimeout(p, ms) {
  return new Promise((resolve, reject) => {
    const t = setTimeout(() => reject(new Error('timeout')), ms);
    p.then((r) => { clearTimeout(t); resolve(r); }, (e) => { clearTimeout(t); reject(e); });
  });
}

function offlinePage() {
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const html = `<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>${esc(OFFLINE_TEXT.title)}</title>
<style>body{font-family:system-ui,sans-serif;display:grid;place-items:center;min-height:100vh;margin:0;background:#f8fafc;color:#0f172a}
main{max-width:22rem;padding:2rem;text-align:center}a{display:inline-block;margin-top:1rem;padding:.8rem 1.4rem;border-radius:.75rem;background:#6236f5;color:#fff;text-decoration:none;font-weight:600}</style>
</head><body><main><h1>${esc(OFFLINE_TEXT.title)}</h1><p>${esc(OFFLINE_TEXT.body)}</p><a href="/pos">${esc(OFFLINE_TEXT.open_pos)}</a></main></body></html>`;
  return new Response(html, { status: 503, headers: { 'Content-Type': 'text/html; charset=utf-8' } });
}
