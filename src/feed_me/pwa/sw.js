// feed-me service worker.  `feed-me serve` renders this template: __BUILD__ is a hash
// of every PWA file and __FILES__ the file list, so any edit yields a new worker.
// A new worker waits until the page asks it to take over (Settings > Update, or
// automatically when "apply updates automatically" is on).
const BUILD = '__BUILD__';
const FILES = __FILES__;
const CACHE = `feed-me-${BUILD}`;

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE).then((cache) => cache.addAll(FILES.map((f) => new Request(f, { cache: 'reload' })))),
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k.startsWith('feed-me-') && k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener('message', (event) => {
  if (event.data?.type === 'SKIP_WAITING') self.skipWaiting();
  if (event.data?.type === 'GET_BUILD') event.source?.postMessage({ type: 'BUILD', build: BUILD });
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  const url = new URL(req.url);
  if (req.method !== 'GET' || url.origin !== self.location.origin) return;
  if (url.pathname.startsWith(new URL('api/', self.registration.scope).pathname)) return; // data is never cached here (the app may sit under a path prefix)
  if (url.pathname.endsWith('/build.json') && url.search) return; // explicit update checks go to the network
  event.respondWith(
    caches.open(CACHE).then(async (cache) => {
      const hit = await cache.match(req, { ignoreSearch: true });
      if (hit) return hit;
      if (req.mode === 'navigate') return (await cache.match('./')) || (await cache.match('index.html')) || fetch(req);
      return fetch(req);
    }),
  );
});
