// Start-up: the router, the update flow and the first frame.  Pages and state are in ui/; this file only wires them.
import { render } from './vendor/lit-html.js';
import { APP_VERSION, BUILD, BUILT } from './build.js';
import { parse } from './ui/router.js';
import { shell } from './ui/shell.js';
import { createUpdater, autoApplyNow } from './ui/update.js';
import * as prefs from './ui/prefs.js';
import { openStore } from './store/open.js';
import { search } from './store/search.js';
import { itemView } from './store/views.js';
import { whoAmI } from './store/reference.js';
import * as mine from './store/yours.js';
import { PAGE as SEARCH_PAGE, searchHref } from './ui/search-page.js';
import { ITEM_TYPES, titleOf } from './ui/pages.js';
import { toWord } from './core/text.js';
import { createCookController } from './ui/cook-controller.js';
import { createNetController } from './ui/net-controller.js';
import { createKeepController } from './ui/keep-controller.js';
import { createCatalogController } from './ui/catalog-controller.js';
import { createEditController } from './ui/edit-controller.js';
import { createKitchenController } from './ui/kitchen-controller.js';
import { createPlanController, plannedSessions, activateSession } from './ui/plan-controller.js';
import { createListsController } from './ui/lists-controller.js';
import { defaultKitchen } from './ui/kitchen-controller.js';
import { startSession, listSessions } from './store/sessions.js';
import { LAYOUT, GENERATION } from './store/layout.js';

const root = document.getElementById('app');
const running = { version: APP_VERSION, build: BUILD, built: BUILT };
const view = {
  update: null, laterPressed: false, autoApply: !!prefs.get('autoApply', false), dirty: false,
  store: { status: 'opening', counts: null, layout: LAYOUT, generation: GENERATION },
  browse: { rows: [], next: null, loading: false, error: '' }, importing: null,
  search: { text: '', result: null, loading: false, seq: 0 }, item: { status: 'loading', page: null, key: '' }, back: null,
};
let store = null;
const cook = createCookController({ getStore: () => store, view, draw: () => draw() });
const net = createNetController({ getStore: () => store, view, draw: () => draw(), client: `feed-me-pwa/${APP_VERSION}+${BUILD}` });
const catalogCtl = createCatalogController({ getStore: () => store, view, draw: () => draw(), changed: async () => { await refreshStore(); await loadRoute(); } });
const editCtl = createEditController({ getStore: () => store, view, draw: () => draw(), changed: async () => { await refreshStore(); } });
const kitchenCtl = createKitchenController({ getStore: () => store, view, draw: () => draw(), changed: async () => { await refreshStore(); await loadRoute(); } });
const planCtl = createPlanController({ getStore: () => store, view, draw: () => draw() });
const listsCtl = createListsController({ getStore: () => store, view, draw: () => draw(), changed: async () => { await refreshStore(); const r = parse(location.hash); if (r.name === 'list') await listsCtl.load(r.args[0]); } });
const keepCtl = createKeepController({ getStore: () => store, view, draw: () => draw(), afterKeep: async () => { await refreshStore(); await loadRoute(); } });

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
  view.store.users = await store.users();
  const uid = await whoAmI(store);
  view.store.me = uid ? { uid, handle: (view.store.users.find(u => u.id === uid) || {}).handle || uid.slice(0, 8) } : null;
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
  if (store) { await refreshStore(); await loadRoute(); await net.start(); await loadRoute(); }
}

/** Load what the current address needs (a window of a list, a search, an item). */
async function loadRoute() {
  const route = parse(location.hash);
  if (route.name !== 'cook') cook.actions.leave();
  if (route.name === 'browse') return loadBrowse();
  if (route.name === 'available') { const [id, ...path] = route.args.map(decodeURIComponent); return id ? net.loadLevel(id, path) : net.loadCatalogs('available'); }
  if (route.name === 'shared') return net.refreshRemoteState().then(draw);
  if (route.name === 'inbox') return net.loadInbox();
  if (route.name === 'edit') return editCtl.load(route.args[0] || '');
  if (route.name === 'kitchens' || route.name === 'kitchen') return kitchenCtl.load(route.args[0] || null);
  if (route.name === 'plan') return planCtl.load(route.args[0] || '', route.query);
  if (route.name === 'lists' || route.name === 'list') return listsCtl.load(route.args[0] || null, route.query.add || null);
  if (route.name === 'draft') return editCtl.loadDrafts();
  if (route.name === 'catalog') return catalogCtl.load(route.args[0] || null, route.args.slice(1));
  if (route.name === 'search') return runSearch(route);
  if (ITEM_TYPES.includes(route.name)) { catalogCtl.load(null); return loadItem(route); }
  if (route.name === 'cook') return route.args[0] ? cook.actions.open(route.args[0]) : loadSessions();
  if (route.name === 'home') { editCtl.loadDrafts(); return loadSessions(); }
}

/** The sessions I am cooking, with what each is a session of. */
async function loadSessions() {
  if (!store) return;
  const list = await listSessions(store, 'active');
  view.sessions = await Promise.all(list.map(async s => ({ ...s, name: ((await store.getLineage(s.of.lid)) || {}).name || 'a recipe' })));
  view.planned = await plannedSessions(store);
  draw();
}

/** What a finished cooking session already says about the dish: when it began, how long it took (only when the steps were recorded), who cooked, at what scale. */
function cookRecordOf(k) {
  const s = k.session, rec = {};
  if (s.created) rec.began = s.created;
  const times = (s.events || []).map(e => Date.parse(e.at)).filter(Number.isFinite);
  if (times.length && s.created) rec.duration = `${Math.max(60, Math.round((Math.max(...times) - Date.parse(s.created)) / 1000))}s`;
  if (view.store.me) rec.cooks = view.store.me.handle;
  if (s.scale && s.scale !== '1') rec.scale = s.scale;
  return rec;
}

async function startCook(page) {
  if (!store) return;
  const k = await defaultKitchen(store);
  const s = await startSession(store, { lid: page.lid, vid: page.vid, kitchen: k ? k.id : null });
  location.hash = '#/cook/' + s.id;
}

async function runSearch(route) {
  const text = route.query.q || '';
  const s = view.search, seq = ++s.seq;
  if (document.activeElement && document.activeElement.name === 'q') { /* the person is typing: their text wins */ } else s.text = text;
  if (!text.trim() || !store) { s.result = null; s.loading = false; return draw(); }
  s.loading = true; draw();
  try {
    net.searchRemote(text);
    const result = await search(store, text, { limit: SEARCH_PAGE, offset: Number(route.query.from) || 0 });
    if (seq === s.seq) { s.result = result; s.loading = false; }
  } catch (e) {
    if (seq === s.seq) { s.result = { query: null, hits: [], total: 0, warnings: [`Search failed: ${e.message}`], relaxed: [] }; s.loading = false; }
  }
  if (seq === s.seq) draw();
}

async function loadItem(route) {
  const key = location.hash;
  if (!store) { view.item = { status: view.store.status === 'opening' ? 'loading' : 'nostore', page: null, key }; return draw(); }
  view.item = { status: 'loading', page: null, key }; draw();
  let page = null;
  try { page = await itemView(store, route.name, route.args[0] || '', route.query.v || null); } catch (e) { console.error(e); }
  if (view.item.key === key) { view.item = { status: 'ready', page, key }; draw(); }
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

/** Start here (a person with a handle), or say which of several people this device shows. */
async function startHere(e) {
  e.preventDefault();
  const handle = toWord(new FormData(e.target).get('handle') || '');
  if (!handle || !store) return;
  await store.createUser(handle);
  await refreshStore(); await loadRoute();
}
async function iAm(uid) { await store.chooseUser(uid); await refreshStore(); await loadRoute(); }

/** Changes to my own tags, ratings and notes on the item shown: write, then show the page again. */
async function reloadItem() {
  const route = parse(location.hash);
  view.item.page = await itemView(store, route.name, route.args[0] || '', route.query.v || null);
  draw();
}
const yoursHandlers = {
  async addTag(e) { e.preventDefault(); const f = e.target; await mine.addTag(store, view.item.page.lid, new FormData(f).get('tag') || ''); f.reset(); await reloadItem(); },
  async addNote(e) { e.preventDefault(); const f = e.target; await mine.saveNote(store, view.item.page.lid, new FormData(f).get('note') || ''); f.reset(); await reloadItem(); },
  async rate(dim, n) { await mine.setRating(store, view.item.page.lid, dim, n); await reloadItem(); },
  async remove(id) { await mine.removeAnnotation(store, id); await reloadItem(); },
};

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
  await refreshStore(); await loadRoute();
}

async function clearData() {
  if (!store || !confirm('Delete everything feed-me holds on this device?  This cannot be undone.')) return;
  await store.clear();
  view.importing = null;
  await refreshStore(); await loadRoute();
}

let searchTimer = null;
/** Typing: wait for a pause (200 ms), put the text in the address without making a history entry per letter, and search. */
function searchInput(e) {
  const text = e.target.value;
  view.search.text = text;
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => { history.replaceState(history.state, '', searchHref(text)); runSearch(parse(location.hash)); }, 200);
}
function searchSubmit(e) {
  e.preventDefault();
  clearTimeout(searchTimer);
  const text = new FormData(e.target).get('q') || '';
  history.replaceState(history.state, '', searchHref(text)); runSearch(parse(location.hash));
}
function homeSearch(e) {
  e.preventDefault();
  location.hash = searchHref(new FormData(e.target).get('q') || '');
}

const clock = ms => new Date(ms).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });

function draw() {
  const route = parse(location.hash);
  const checked = view.update.checkedAt || prefs.get('checkedAt');
  render(shell(route, {
    ...view, running,
    checkedAtText: checked ? clock(checked) : '',
    importFile, clearData, startHere, iAm, yours: yoursHandlers, startCook, netActions: net, netLinked: net.linked, keepActions: keepCtl, catalogActions: catalogCtl, editActions: editCtl, kitchenActions: kitchenCtl, planActions: planCtl, listsActions: listsCtl, startPlanned: async id => { await activateSession(store, id); location.hash = '#/cook/' + id; },
    cookActions: cook.actions, cookRecord: k => cookRecordOf(k), cookDerived: cook.derived, cookTracked: cook.tracked,
    searchInput, searchSubmit, homeSearch,
    check: () => updater.check(),
    apply: () => updater.apply(),
    later: () => { view.laterPressed = true; draw(); },
    setAutoApply: e => { view.autoApply = e.target.checked; prefs.set('autoApply', view.autoApply); draw(); },
  }), root);
  document.title = `feed-me`;
}

// The Back chip names the page I came from (pwa.md 8): remembered in the history entry, so the system Back button and reloads keep it.
let pendingFrom = null;
document.addEventListener('click', e => {
  const a = e.target.closest && e.target.closest('a[href^="#/"]');
  if (!a || e.defaultPrevented) return;
  if (a.classList.contains('backchip')) { e.preventDefault(); history.back(); return; }   // Back goes back: it does not add a page
  pendingFrom = a.closest('nav.tool') || a.hasAttribute('data-nochip') || a.classList.contains('backchip') ? null : { href: location.hash || '#/', title: currentTitle() };
  if (!pendingFrom) pendingNoChip = true;
}, true);
let pendingNoChip = false;
const currentTitle = () => titleOf(parse(location.hash), view);

function syncBack() {
  const from = history.state && history.state.from;
  view.back = from && from.href !== (location.hash || '#/') ? from : null;
}

addEventListener('hashchange', () => {
  if (pendingFrom) history.replaceState({ from: pendingFrom }, '');
  else if (pendingNoChip) history.replaceState({}, '');
  pendingFrom = null; pendingNoChip = false;
  syncBack(); draw(); document.getElementById('main')?.scrollTo(0, 0); loadRoute();
});
addEventListener('popstate', () => { syncBack(); draw(); });
// Check when the page opens (init) and when it returns to the foreground; there is no timer (pwa.md 15.3).
document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') { updater.check(); net.wake(); } });
addEventListener('online', () => { updater.check(); net.wake(); });

root.replaceChildren();   // the "Starting…" text of index.html: lit-html adds to a container, it does not clear it
syncBack();
draw();
updater.init();
startStore();
