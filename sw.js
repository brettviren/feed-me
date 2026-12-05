// Service worker: a template, rendered by feed_me/pwa.py with this build's identity and file list.
// It precaches the shell, serves it from the cache, and WAITS when a newer build is installed: it never
// calls skipWaiting by itself.  The page asks for it when the user presses "Update now" (pwa.md 15.3).
const VERSION = '0.1.0', BUILD = '504f4d1f8f14', BUILT = '2026-12-05T13:19:01Z';
const FILES = ["./", "css/app.css", "index.html", "js/app.js", "js/build.js", "js/core/canon.js", "js/core/cook.js", "js/core/draft.js", "js/core/env.js", "js/core/facts.js", "js/core/graph.js", "js/core/indexrows.js", "js/core/plan.js", "js/core/query.js", "js/core/ratio.js", "js/core/refs.js", "js/core/shopping.js", "js/core/snippet.js", "js/core/text.js", "js/core/validate.js", "js/net/blobs.js", "js/net/client.js", "js/net/credentials.js", "js/net/inbox.js", "js/net/link.js", "js/net/remote.js", "js/net/sync.js", "js/store/adopt.js", "js/store/catalogs.js", "js/store/derive.js", "js/store/drafts.js", "js/store/edit.js", "js/store/idb.js", "js/store/indexing.js", "js/store/kitchens.js", "js/store/layout.js", "js/store/memory.js", "js/store/migrate.js", "js/store/migrations.js", "js/store/open.js", "js/store/outbox.js", "js/store/planning.js", "js/store/reconcile.js", "js/store/records.js", "js/store/reference.js", "js/store/search.js", "js/store/sessions.js", "js/store/shoplist.js", "js/store/store.js", "js/store/views.js", "js/store/yours.js", "js/ui/available-page.js", "js/ui/backend-page.js", "js/ui/catalog-controller.js", "js/ui/catalog-page.js", "js/ui/cook-controller.js", "js/ui/cook-page.js", "js/ui/edit-controller.js", "js/ui/edit-page.js", "js/ui/inbox-page.js", "js/ui/item-page.js", "js/ui/keep-card.js", "js/ui/keep-controller.js", "js/ui/kitchen-controller.js", "js/ui/kitchen-page.js", "js/ui/label.js", "js/ui/lists-controller.js", "js/ui/lists-page.js", "js/ui/net-controller.js", "js/ui/pages.js", "js/ui/picker.js", "js/ui/plan-controller.js", "js/ui/plan-page.js", "js/ui/prefs.js", "js/ui/router.js", "js/ui/search-page.js", "js/ui/shell.js", "js/ui/update.js", "js/vendor/json-schema.LICENSE", "js/vendor/json-schema.js", "js/vendor/lit-html.LICENSE", "js/vendor/lit-html.js", "manifest.webmanifest", "schema/g1/canon.json", "schema/g1/json/body.json", "schema/g1/json/defs.json", "schema/g1/json/draft.json", "schema/g1/json/final.json", "schema/g1/json/graph.json", "schema/g1/units.json", "sw.js"];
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
