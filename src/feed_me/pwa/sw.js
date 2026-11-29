// Service worker: a template, rendered by feed_me/pwa.py with this build's identity and file list.
// It precaches the shell, serves it from the cache, and WAITS when a newer build is installed: it never
// calls skipWaiting by itself.  The page asks for it when the user presses "Update now" (pwa.md 15.3).
const VERSION = '__VERSION__', BUILD = '__BUILD__', BUILT = '__BUILT__';
const FILES = __FILES__;
const PREFIX = 'feed-me-shell-';
const CACHE = PREFIX + BUILD;

self.addEventListener('install', event => {
  // Fetch each file past the browser's HTTP cache: a static host may say "keep for 10 minutes", and a new worker must not install
  // the old files.  One failure fails the install, so a build is never half cached.
  event.waitUntil((async () => {
    const cache = await caches.open(CACHE);
    await Promise.all(FILES.map(async file => {
      const request = new Request(file, { cache: 'reload' });
      const response = await fetch(request);
      if (!response.ok) throw new Error(`${file}: ${response.status}`);
      await cache.put(file, response);
    }));
  })());
});

self.addEventListener('activate', event => {
  event.waitUntil((async () => {
    for (const key of await caches.keys()) if (key.startsWith(PREFIX) && key !== CACHE) await caches.delete(key);
    await self.clients.claim();
  })());
});

self.addEventListener('message', event => {
  const msg = event.data || {};
  if (msg.type === 'skip-waiting') self.skipWaiting();
  if (msg.type === 'about' && event.ports[0]) event.ports[0].postMessage({ version: VERSION, build: BUILD, built: BUILT });
});

self.addEventListener('fetch', event => {
  const req = event.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== location.origin || !url.pathname.startsWith(new URL('./', location).pathname)) return;
  event.respondWith((async () => {
    const hit = await caches.match(req, { cacheName: CACHE, ignoreSearch: true });
    if (hit) return hit;
    if (req.mode === 'navigate') {                      // an address inside the shell, started offline
      const page = await caches.match('./', { cacheName: CACHE });
      if (page) return page;
    }
    return fetch(req);
  })());
});
