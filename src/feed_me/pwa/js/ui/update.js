// Updating the app is always a button the user presses (pwa.md 15.3, evolution.md 13.2).
//
// The service worker installs a newer build and WAITS.  This module watches for the waiting worker, asks it what it is
// (version, build, date), and applies it only when `apply()` is called: it tells the worker to take over and reloads once.
// Nothing here touches the DOM or a global, so it runs under Node with a fake `container`.

export const PHASE = Object.freeze({
  UNSUPPORTED: 'unsupported',   // no service worker: the page runs, but not offline
  STARTING: 'starting',
  CURRENT: 'current',           // up to date as of the last check
  CHECKING: 'checking',
  AVAILABLE: 'available',       // a newer build is installed and waiting
  OFFLINE: 'offline',           // the check could not reach the server; what runs still works
  APPLYING: 'applying',
});

/**
 * @param {object} o
 * @param {{register: Function, controller: any, addEventListener: Function}|null} o.container  navigator.serviceWorker
 * @param {string} [o.script]       the worker's address
 * @param {() => number} [o.now]
 * @param {() => void} o.reload     reload the page (called once, after the new worker has taken over)
 * @param {() => Promise<void>} [o.beforeApply]   flush unsaved work to storage
 * @param {(s: object) => void} [o.onChange]
 * @param {number} [o.timeout]      how long to wait for the waiting worker to say what it is, ms
 */
export function createUpdater({ container, script = 'sw.js', now = Date.now, reload, beforeApply = async () => {}, onChange = () => {}, timeout = 2000 }) {
  const state = { phase: container ? PHASE.STARTING : PHASE.UNSUPPORTED, checkedAt: null, waiting: null, error: null };
  let reg = null, applying = false, reloaded = false;
  const set = patch => { Object.assign(state, patch); onChange({ ...state }); };

  /** Ask a worker what it is.  A worker that does not answer still counts as an update: the label is then unknown. */
  function about(worker) {
    return new Promise(resolve => {
      const ch = new MessageChannel();
      const done = v => { clearTimeout(t); ch.port1.close(); resolve(v); };
      const t = setTimeout(() => done(null), timeout);
      ch.port1.onmessage = e => done(e.data);
      worker.postMessage({ type: 'about' }, [ch.port2]);
    });
  }

  async function offer(worker) {
    const info = await about(worker);
    set({ phase: PHASE.AVAILABLE, waiting: info || { version: '?', build: '?', built: '?' }, error: null });
  }

  function watch(worker) {
    worker.addEventListener('statechange', () => {
      // `container.controller` is null on the very first install: that is not an update, the page just becomes controlled.
      if (worker.state === 'installed' && container.controller) offer(worker);
    });
  }

  /** Resolves when an installing worker has installed or failed. */
  const settled = worker => new Promise(resolve => {
    if (worker.state === 'installed' || worker.state === 'redundant') return resolve(worker.state);
    worker.addEventListener('statechange', () => { if (worker.state === 'installed' || worker.state === 'redundant') resolve(worker.state); });
  });

  async function init() {
    if (!container) return;
    container.addEventListener('controllerchange', () => {
      if (applying && !reloaded) { reloaded = true; reload(); }
    });
    try {
      reg = await container.register(script);
    } catch (e) {
      return set({ phase: PHASE.UNSUPPORTED, error: String(e && e.message || e) });
    }
    reg.addEventListener('updatefound', () => reg.installing && watch(reg.installing));
    if (reg.waiting && container.controller) await offer(reg.waiting);
    else set({ phase: PHASE.CURRENT });
  }

  /** Look for a newer build now.  Offline is a result, not an error. */
  async function check() {
    if (!reg || applying) return;
    const before = state.phase;
    set({ phase: PHASE.CHECKING });
    try {
      await reg.update();
      if (reg.installing) await settled(reg.installing);
      if (reg.waiting && container.controller) {
        if (before !== PHASE.AVAILABLE) await offer(reg.waiting); else set({ phase: PHASE.AVAILABLE });
      } else set({ phase: PHASE.CURRENT, waiting: null, error: null });
      set({ checkedAt: now() });
    } catch (e) {
      set({ phase: state.waiting ? PHASE.AVAILABLE : PHASE.OFFLINE, error: String(e && e.message || e) });
    }
  }

  /** Take the waiting build: save unsaved work, tell the worker to take over, reload once it has. */
  async function apply() {
    if (!reg || !reg.waiting || applying) return;
    applying = true;
    set({ phase: PHASE.APPLYING });
    try { await beforeApply(); } catch { /* a failed flush must not trap the user on an old build: the drafts are already in storage */ }
    reg.waiting.postMessage({ type: 'skip-waiting' });
  }

  return { state, init, check, apply };
}

/**
 * Is the "Update available" banner shown now?  Never while cooking and never over unsaved editing: it waits, and the
 * Settings row carries the same button.  "Later" hides it until the next launch.
 */
export function bannerVisible({ phase, route, dirty = false, later = false }) {
  return phase === PHASE.AVAILABLE && !later && !dirty && route !== 'cook';
}

/** The development convenience: apply a waiting build by itself, but only when nothing could be lost. */
export function autoApplyNow({ enabled, phase, route, dirty = false }) {
  return !!enabled && phase === PHASE.AVAILABLE && !dirty && route !== 'cook';
}
