// feed-me PWA entry point: boot, shell and hash router.
import * as store from './store.js';
import * as sync from './sync.js';
import * as update from './update.js';
import * as catalog from './catalog.js';
import { h, clear, fmtDateTime } from './util.js';
import { toast, $ } from './ui/common.js';
import { routes } from './ui/routes.js';

const TABS = [
  ['/', 'Home', '🏠'], ['/myfood', 'My food', '🗂️'], ['/recipes', 'Recipes', '📖'], ['/sets', 'Plan', '🍽️'],
  ['/lists', 'Shop', '🛒'], ['/preps', 'Prep', '⏱️'], ['/tags', 'Tags', '🏷️'], ['/more', 'More', '⋯'],
];

let current = { destroy: null, live: false, rerender: null };
let dirtyWhileTyping = false;

function renderShell() {
  const app = $('#app');
  clear(app);
  app.append(
    h('header', { class: 'topbar' },
      h('a', { href: '#/' }, 'feed-me'),
      h('span', { class: 'grow' }),
      h('button', { class: 'syncdot', id: 'syncdot', onclick: () => (sync.isLinked() ? sync.syncNow().catch((e) => toast(e.message, 'error')) : (location.hash = '#/settings')) }, '')),
    h('div', { id: 'banners' }),
    h('main', { id: 'view', tabindex: '-1' }),
    h('footer', { class: 'version', id: 'version' }),
    h('nav', { class: 'tabs', 'aria-label': 'Main' }, TABS.map(([p, l, ic]) =>
      h('a', { href: '#' + p, dataset: { path: p } }, h('span', { class: 'ic', 'aria-hidden': 'true' }, ic), l))),
  );
}

function paintChrome() {
  const v = $('#version');
  if (v) v.textContent = update.versionText();
  for (const id of ['home-version', 'ver-line']) { const e = document.getElementById(id); if (e) e.textContent = update.versionText(); }
  const dot = $('#syncdot');
  if (dot) {
    const s = sync.status;
    const dirty = store.dirtyCount();
    dot.textContent = { unlinked: 'local only', idle: dirty ? `● ${dirty} unsynced` : '✓ synced', syncing: '⟳ syncing…', error: '⚠ offline?', unauthorized: '⚠ sign in again' }[s.state] || s.state;
    dot.title = s.error || (s.last ? `last sync ${fmtDateTime(new Date(s.last))}` : 'tap to sync');
  }
  const box = $('#banners');
  if (!box) return;
  clear(box);
  if (update.updateAvailable()) {
    box.append(h('div', { class: 'banner', role: 'alert' },
      h('span', 'A new version of feed-me is ready.'),
      h('button', { class: 'btn primary small', onclick: () => update.apply() }, 'Update now')));
  }
  if (sync.status.notices.length) {
    box.append(h('div', { class: 'banner' }, h('span', `${sync.status.notices.length} change${sync.status.notices.length > 1 ? 's' : ''} to shared items.`),
      h('a', { href: '#/share' }, 'Review')));
  }
  const reset = store.meta('schemaReset');
  if (reset && !store.meta('schemaResetSeen')) {
    box.append(h('div', { class: 'banner warn' }, h('span', 'The app data format changed during development, so older local data was cleared.'),
      h('button', { class: 'btn small', onclick: () => store.setMeta('schemaResetSeen', true).then(paintChrome) }, 'OK')));
  }
}

function matchRoute(path) {
  for (const [re, view] of routes) {
    const m = re.exec(path);
    if (m) return [view, m.slice(1).map(decodeURIComponent)];
  }
  return [null, []];
}

async function render() {
  const [path, query = ''] = (location.hash.slice(1) || '/').split('?');
  const view = $('#view');
  if (!view) return;
  current.destroy?.();
  current = { destroy: null, live: false };
  const ctx = {
    path, query,
    live() { current.live = true; },
    onDestroy(fn) { const prev = current.destroy; current.destroy = () => { prev?.(); fn(); }; },
    rerender: () => render(),
  };
  const [fn, params] = matchRoute(path);
  document.querySelectorAll('.tabs a').forEach((a) => {
    const p = a.dataset.path;
    const group = { '/': ['/'], '/myfood': ['/myfood'], '/recipes': ['/recipe', '/ingredient'], '/sets': ['/set', '/find'], '/lists': ['/list'], '/preps': ['/prep'], '/tags': ['/tag'], '/more': ['/more', '/kitchen', '/share', '/import', '/settings'] }[p] || [];
    const on = p === '/' ? path === '/' : path.startsWith(p) || group.some((g) => path.startsWith(g));
    a.classList.toggle('on', on);
    on ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current');
  });
  try {
    const node = fn ? await fn(ctx, ...params) : h('div', { class: 'empty' }, h('p', 'Page not found.'), h('a', { href: '#/' }, 'Home'));
    clear(view);
    view.append(node);
  } catch (e) {
    console.error(e);
    clear(view);
    view.append(h('div', { class: 'card' }, h('h2', 'Something went wrong'), h('pre', { class: 'code' }, String(e.stack || e))));
  }
  paintChrome();
}

// Re-render live views when data changes, but never while the user is typing in one.
function onChange(ids) {
  paintChrome();
  if (!current.live) return;
  const a = document.activeElement;
  if (a && a.matches('textarea, input:not([type=checkbox]):not([type=radio]):not([type=button]):not([type=submit])') && $('#view')?.contains(a)) {
    if (!dirtyWhileTyping) {
      dirtyWhileTyping = true;
      // The field also gets a blur when the whole window loses focus (switching desktops, say), yet it stays the active
      // element and the user is still mid-edit, so only redraw once focus has really moved on.
      const onBlur = () => {
        if (document.activeElement === a && a.isConnected) { a.addEventListener('blur', onBlur, { once: true }); return; }
        dirtyWhileTyping = false;
        render();
      };
      a.addEventListener('blur', onBlur, { once: true });
    }
    return;
  }
  render();
}

async function boot() {
  renderShell();
  try {
    await store.init();
  } catch (e) {
    $('#view').append(h('div', { class: 'card' }, h('h2', 'Cannot open local storage'), h('p', String(e.message || e))));
    return;
  }
  window.addEventListener('hashchange', render);
  store.subscribe(onChange);
  update.onUpdate(paintChrome);
  sync.onStatus(paintChrome);
  update.init().then(paintChrome);
  sync.init();
  catalog.refreshIfStale();
  await render();
  window.feedme = { store, sync, update, catalog }; // handy for debugging in the console
}

boot();
