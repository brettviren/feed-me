// Service worker registration and the explicit "update the app" flow.
export const info = {
  running: null, // {version, build, built} of the code this page is running
  latest: null, // what the server has now (after Check)
  waiting: false, // a newer worker is installed and ready
  checking: false,
  error: null,
  supported: 'serviceWorker' in navigator,
};
const listeners = new Set();
export const onUpdate = (fn) => { listeners.add(fn); return () => listeners.delete(fn); };
const notify = () => [...listeners].forEach((f) => f(info));

let reg = null;
let applying = false;
const autoApply = () => localStorage.getItem('autoUpdate') === '1';
export const setAutoApply = (v) => { localStorage.setItem('autoUpdate', v ? '1' : '0'); if (v && info.waiting) apply(); };
export const getAutoApply = autoApply;

export async function init() {
  try {
    info.running = await (await fetch('build.json')).json(); // served from the worker's cache: the running build
  } catch { info.running = null; }
  notify();
  if (!info.supported) return;
  try {
    reg = await navigator.serviceWorker.register('sw.js');
  } catch (e) {
    info.error = `service worker: ${e.message}`;
    notify();
    return;
  }
  navigator.serviceWorker.addEventListener('controllerchange', () => {
    if (applying) location.reload();
  });
  const watch = (sw) => sw?.addEventListener('statechange', () => {
    if (sw.state === 'installed' && navigator.serviceWorker.controller) gotWaiting();
  });
  if (reg.waiting && navigator.serviceWorker.controller) gotWaiting();
  reg.addEventListener('updatefound', () => watch(reg.installing));
  watch(reg.installing);
  document.addEventListener('visibilitychange', () => document.visibilityState === 'visible' && check({ quiet: true }));
  check({ quiet: true });
}

function gotWaiting() {
  info.waiting = true;
  notify();
  if (autoApply()) apply();
}

/** Ask the server for the latest build and let the browser fetch a new worker if there is one. */
export async function check({ quiet = false } = {}) {
  if (info.checking) return info;
  info.checking = true;
  info.error = null;
  notify();
  try {
    const res = await fetch(`build.json?check=${Date.now()}`, { cache: 'no-store' });
    info.latest = await res.json();
    if (reg) await reg.update();
  } catch (e) {
    if (!quiet) info.error = navigator.onLine === false ? 'offline' : e.message;
  }
  info.checking = false;
  notify();
  return info;
}

export function versionText() {
  const r = info.running;
  if (!r) return 'feed-me (version unknown)';
  const d = new Date(r.built);
  return `feed-me v${r.version} · build ${r.build} · built ${d.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' })} ${d.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })}`;
}

export const updateAvailable = () => info.waiting || (info.latest && info.running && info.latest.build !== info.running.build);

/** Activate the waiting worker and reload into the new version. */
export async function apply() {
  if (!reg?.waiting) {
    await check();
    if (!reg?.waiting) { location.reload(); return; }
  }
  applying = true;
  reg.waiting.postMessage({ type: 'SKIP_WAITING' });
}

/** Last resort: drop all caches and workers, then reload. User data in IndexedDB is untouched. */
export async function hardRefresh() {
  for (const k of await caches.keys()) await caches.delete(k);
  for (const r of await navigator.serviceWorker.getRegistrations()) await r.unregister();
  location.reload();
}

