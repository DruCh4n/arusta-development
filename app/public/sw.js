// Network-first app shell. Never caches database, auth or storage calls.
const CACHE = 'arusta-app-v6';
// Face-check models (~7 MB) never change for a given file name: cache-first, kept across app updates.
const MODELS = 'arusta-models-v1';
self.addEventListener('install', (e) => {
  // Also keep the app's own script and style files, so the shop till opens without internet.
  e.waitUntil(caches.open(CACHE).then(async (c) => {
    await c.addAll(['./', './index.html', './icon.svg', './manifest.webmanifest']);
    const html = await (await c.match('./index.html')).text();
    const assets = [...html.matchAll(/(?:src|href)="([^"]*assets\/[^"]+)"/g)].map((m) => m[1]);
    await c.addAll(assets);
  }).then(() => self.skipWaiting()));
});
self.addEventListener('activate', (e) => {
  e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== CACHE && k !== MODELS).map((k) => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener('fetch', (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== 'GET' || url.origin !== self.location.origin) return;
  if (url.pathname.includes('/models/')) {
    e.respondWith(caches.open(MODELS).then((c) => c.match(e.request).then((m) => m || fetch(e.request).then((r) => { if (r.ok) c.put(e.request, r.clone()); return r; }))));
    return;
  }
  e.respondWith(
    fetch(e.request)
      .then((r) => {
        if (r.ok) { const copy = r.clone(); caches.open(CACHE).then((c) => c.put(e.request, copy)); }
        return r;
      })
      .catch(() => caches.match(e.request, { ignoreVary: true }).then((m) => m || (e.request.mode === 'navigate' ? caches.match('./index.html') : Response.error())))
  );
});
