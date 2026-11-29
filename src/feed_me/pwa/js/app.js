// Start-up: the router, the update flow and the first frame.  Pages and state are in ui/; this file only wires them.
import { render } from './vendor/lit-html.js';
import { APP_VERSION, BUILD, BUILT } from './build.js';
import { parse } from './ui/router.js';
import { shell } from './ui/shell.js';
import { createUpdater, autoApplyNow } from './ui/update.js';
import * as prefs from './ui/prefs.js';
import { openStore } from './store/open.js';
import { LAYOUT, GENERATION } from './store/layout.js';

const root = document.getElementById('app');
const running = { version: APP_VERSION, build: BUILD, built: BUILT };
const view = {
  update: null, laterPressed: false, autoApply: !!prefs.get('autoApply', false), dirty: false,
  store: { status: 'opening', counts: null, layout: LAYOUT, generation: GENERATION },
  browse: { rows: [], next: null, loading: false, error: '' }, importing: null,
};
let store = null;

const updater = createUpdater({
  container: 'serviceWorker' in navigator ? navigator.serviceWorker : null,
  reload: () => location.reload(),
  beforeApply: async () => { /* unsaved drafts are written on every change; the storage layer will flush here */ },
  onChange: s => {
    view.update = s;
    if (s.checkedAt) prefs.set('checkedAt', s.checkedAt);
    draw();
    if (autoApplyNow({ enabled: view.autoApply, phase: s.phase, route: parse(location.hash).name, dirty: view.dirty })) updater.apply();
  },
});
view.update = { ...updater.state };

// ---- the local store -----------------------------------------------------------------------------------------------------------

async function refreshStore() {
  if (!store) return;
  view.store.counts = await store.counts();
  try { const e = await navigator.storage.estimate(); view.store.usage = e.usage; view.store.quota = e.quota; } catch { /* not offered here */ }
  draw();
}

async function startStore() {
  const r = await openStore({
    onVersionChange: () => { view.store = { ...view.store, status: 'closed' }; store = null; draw(); },
    onBlocked: () => { view.store = { ...view.store, status: 'blocked' }; draw(); },
  });
  view.store = { ...view.store, status: r.status, error: r.error };
  store = r.store;
  draw();
  if (r.status === 'migrating') { await store.migrate(); view.store.status = 'ready'; }
  if (store) { await refreshStore(); await loadBrowse(); }
}

/** Load the window the address asks for (`#/browse?type=recipe&after=[...]`), so Back and bookmarks work. */
async function loadBrowse() {
  const route = parse(location.hash);
  if (route.name !== 'browse' || !store) return;
  const type = route.query.type || 'recipe';
  let after = null;
  try { after = route.query.after ? JSON.parse(route.query.after) : null; } catch { after = null; }
  view.browse.loading = true;
  try {
    const { rows, next } = await store.listLineages({ type, after, limit: 50 });
    view.browse = { rows, next, loading: false, error: '' };
  } catch (e) { view.browse = { rows: [], next: null, loading: false, error: String(e.message || e) }; }
  draw();
}

async function importFile(e) {
  const file = e.target.files && e.target.files[0];
  e.target.value = '';
  if (!file || !store) return;
  const imp = view.importing = { name: file.name, running: true, done: 0, total: 0, sum: null, error: '', ms: 0 };
  draw();
  const t0 = performance.now();
  try {
    const lines = [];
    for (const raw of (await file.text()).split('\n')) if (raw.trim()) lines.push(JSON.parse(raw));
    imp.total = lines.length;
    imp.sum = await store.ingest(lines, { onProgress: (done, total) => { imp.done = done; draw(); } });
  } catch (err) { imp.error = err instanceof SyntaxError ? `not JSON Lines: ${err.message}` : String(err.message || err); }
  imp.running = false; imp.ms = performance.now() - t0;
  await refreshStore(); await loadBrowse();
}

async function clearData() {
  if (!store || !confirm('Delete everything feed-me holds on this device?  This cannot be undone.')) return;
  await store.clear();
  view.importing = null;
  await refreshStore(); await loadBrowse();
}

const clock = ms => new Date(ms).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });

function draw() {
  const route = parse(location.hash);
  const checked = view.update.checkedAt || prefs.get('checkedAt');
  render(shell(route, {
    ...view, running,
    checkedAtText: checked ? clock(checked) : '',
    importFile, clearData,
    check: () => updater.check(),
    apply: () => updater.apply(),
    later: () => { view.laterPressed = true; draw(); },
    setAutoApply: e => { view.autoApply = e.target.checked; prefs.set('autoApply', view.autoApply); draw(); },
  }), root);
  document.title = `feed-me`;
}

addEventListener('hashchange', () => { draw(); document.getElementById('main')?.scrollTo(0, 0); loadBrowse(); });
// Check when the page opens (init) and when it returns to the foreground; there is no timer (pwa.md 15.3).
document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') updater.check(); });
addEventListener('online', () => updater.check());

root.replaceChildren();   // the "Starting…" text of index.html: lit-html adds to a container, it does not clear it
draw();
updater.init();
startStore();
