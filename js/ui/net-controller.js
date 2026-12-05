// The app's side of the protocol: the link to a backend, when to sync, and looking at what others made available (pwa.md 15.2, protocol.md 6).
// The protocol itself is net/ (no DOM); this file decides *when*: on open, on return to the foreground, when the network comes back, a few seconds after
// a local change, and when the person asks.  There is no timer that polls.
import { Backend, ApiError, NetError, WrongBackend } from '../net/client.js';
import { openCredentials } from '../net/credentials.js';
import { probe, enroll, checkPending, explain, safeToSend } from '../net/link.js';
import { SyncEngine } from '../net/sync.js';
import * as remote from '../net/remote.js';
import * as inbox from '../net/inbox.js';
import { seedAll } from '../store/outbox.js';
import { whoAmI } from '../store/reference.js';
import { toWord } from '../core/text.js';
import * as prefs from './prefs.js';

const COALESCE_MS = 5000;

/** One line for the status chip (pwa.md 15.2). */
export function syncLabel(net, clock = ms => new Date(ms).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })) {
  if (!net.link) return 'stand-alone';
  const s = net.sync, waiting = s.pending ? ` · ${s.pending} change${s.pending === 1 ? '' : 's'} waiting` : '';
  if (net.link.state === 'pending') return 'waiting for approval';
  switch (s.phase) {
    case 'syncing': return 'syncing…';
    case 'offline': return `offline${waiting}`;
    case 'lost': return 'link lost: link again';
    case 'incompatible': return 'cannot talk to this server';
    case 'throttled': return 'too many requests: waiting';
    case 'error': return `sync problem${waiting}`;
    default: return s.lastOk ? `synced ${clock(Date.parse(s.lastOk))}${waiting}` : `linked${waiting}`;
  }
}

export function createNetController({ getStore, view, draw, client }) {
  const sessionKey = 'feed-me.available';
  const fresh = () => ({
    ready: false, link: null, sync: { phase: 'idle', lastOk: null, error: null, refused: [], problems: [], pending: 0, unread: 0, subscriptions: [] },
    form: { base: guessBase(), code: '', handle: '', step: 'form', probe: null, error: '', working: false },
    chips: { shared: !!prefs.get('searchShared', false), available: sessionGet(sessionKey) === '1' },
    inbox: { loaded: false, loading: false, offline: false, error: '', approvals: [], offers: [], notices: [], working: null },
    remote: { results: { shared: null, available: null }, seq: 0, loading: false, error: '', catalogs: null, level: null, loadAll: null, mirrored: [], shares: [] },
  });
  view.net = fresh();
  const n = () => view.net;
  let creds = null, backend = null, engine = null, timer = null, inboxSeq = 0;

  function sessionGet(k) { try { return sessionStorage.getItem(k); } catch { return null; } }
  function sessionSet(k, v) { try { sessionStorage.setItem(k, v); } catch { /* fine */ } }
  /** If this page was served by a backend (under /app/), that backend's base URL is the likely answer. */
  function guessBase() {
    try { const m = /^(.*\/)app\//.exec(location.pathname); return m ? location.origin + m[1] : ''; } catch { return ''; }
  }

  const makeBackend = link => new Backend({
    base: link.base, backendId: link.backendId, token: link.token, client, fetchFn: (...a) => fetch(...a),
    onTime: ms => { const s = getStore(); if (s) s.skewMs = Math.abs(ms) > 1000 ? ms : 0; },
  });

  function attach(link) {
    backend = makeBackend(link);
    engine = new SyncEngine({
      store: getStore(), backend, link,
      onState: s => { n().sync = s; draw(); },
      onLost: async () => { await creds.patch({ state: 'lost' }); n().link = { ...n().link, state: 'lost' }; draw(); },
    });
  }

  async function answer(id, fn, after) {
    const box = n().inbox;
    box.working = id; box.error = ''; draw();
    try { await fn(); await after?.(); await actions.loadInbox(); }
    catch (e) { box.error = e instanceof NetError ? 'You are offline: that needs the backend.' : explain(e); }
    box.working = null; draw();
  }

  const actions = {
    /** Open the credential store, restore a link, and sync once. */
    async start() {
      try { creds = await openCredentials(); } catch { creds = null; }
      const link = creds ? await creds.get() : null;
      n().ready = true;
      if (link) {
        n().link = link;
        if (link.state === 'active') { attach(link); getStore().onChange = () => actions.syncSoon(COALESCE_MS); actions.syncSoon(0); }
      }
      await actions.refreshRemoteState();
      draw();
    },

    syncSoon(ms = COALESCE_MS) {
      if (!engine || n().link.state !== 'active') return;
      clearTimeout(timer);
      timer = setTimeout(() => actions.syncNow(), ms);
    },
    async syncNow() {
      if (!engine || n().link.state !== 'active') return;
      clearTimeout(timer);
      await engine.run();
      await actions.refreshRemoteState();
      draw();
    },
    /** Called from the page's own events: foreground, online. */
    wake() { actions.syncSoon(0); },

    // ---- linking --------------------------------------------------------------------------------------------------------------
    setForm(patch) { Object.assign(n().form, patch); draw(); },
    async lookAt(e) {
      e && e.preventDefault();
      const f = n().form;
      f.error = ''; f.working = true; draw();
      try { f.probe = await probe(f.base.trim()); f.step = 'probe'; } catch (err) { f.error = err instanceof NetError ? `Could not reach that address: ${err.message}` : explain(err); }
      f.working = false; draw();
    },
    async link(e) {
      e && e.preventDefault();
      const f = n().form, store = getStore();
      f.error = ''; f.working = true; draw();
      try {
        let uid = await whoAmI(store);
        if (!uid) {
          const handle = toWord(f.handle || 'me') || 'me';
          uid = (await store.createUser(handle)).id;
          view.store.me = { uid, handle }; view.store.users = await store.users();      // the page now knows who owns this device
        }
        const link = await enroll({ base: f.base.trim(), code: f.code.trim(), uid, handle: f.handle.trim() || null, label: deviceLabel(), fetchFn: (...a) => fetch(...a) });
        await creds.save(link);
        n().link = link;
        if (link.state === 'active') await actions.activate(link); else f.step = 'pending';
      } catch (err) { f.error = explain(err); }
      f.working = false; draw();
    },
    async checkApproval() {
      const f = n().form;
      f.working = true; draw();
      try {
        const link = await checkPending(n().link, { backend: makeBackend(n().link) });
        await creds.save(link); n().link = link;
        if (link.state === 'active') await actions.activate(link);
      } catch (err) { f.error = explain(err); }
      f.working = false; draw();
    },
    /** A linked device starts by queueing what it already has, so the first pass sends a library made stand-alone. */
    async activate(link) {
      const store = getStore();
      if (!(await store.meta(`seeded:${link.backendId}`))) { await seedAll(store, link.account.uids); await store.db.put('meta', { key: `seeded:${link.backendId}`, value: true }); }
      attach(link);
      store.onChange = () => actions.syncSoon(COALESCE_MS);
      n().form = { ...fresh().form };
      await actions.syncNow();
    },
    /** Unlink: the credential goes; the library stays.  Sync state restarts if the device is linked again. */
    async unlink() {
      const store = getStore();
      await creds.clear();
      store.onChange = null;
      for (const s of await store.syncStates()) await store.db.delete('sync', s.sub);
      for (const s of await store.listShares()) await store.dropShare(s.id);
      engine = backend = null;
      view.net = { ...fresh(), ready: true, form: { ...fresh().form } };
      draw();
    },

    // ---- looking at what others made available -----------------------------------------------------------------------------------
    get linked() { return !!(n().link && n().link.state === 'active' && backend); },
    toggleChip(which) {
      const c = n().chips;
      c[which] = !c[which];
      if (which === 'shared') prefs.set('searchShared', c.shared);
      if (which === 'available') sessionSet(sessionKey, c.available ? '1' : '0');     // remembered for this session only (pwa.md 11.1)
      if (n().remote.lastText) actions.searchRemote(n().remote.lastText); else draw();
    },

    /** Search the chosen sources on the backend.  The person's own library is searched locally and never sent. */
    async searchRemote(text, { offset = { shared: 0, available: 0 } } = {}) {
      const r = n().remote, scopes = ['shared', 'available'].filter(s => n().chips[s]);
      const seq = ++r.seq;
      r.lastText = text;
      if (!actions.linked || !text.trim() || !scopes.length) { r.results = { shared: null, available: null }; r.error = ''; r.loading = false; draw(); return; }
      r.loading = true; draw();
      try {
        const out = { shared: null, available: null };
        for (const scope of scopes) {
          const first = scope === 'available' ? 10 : 20;
          const res = await remote.search(backend, text, { scope: [scope], offset: offset[scope], limit: offset[scope] ? 20 : first });
          out[scope] = { ...res, offset: offset[scope] };
        }
        if (seq === r.seq) { r.results = out; r.error = ''; }
      } catch (e) {
        if (seq === r.seq) r.error = e instanceof NetError ? `${scopes.join(' and ')} not searched: offline` : explain(e);
      }
      if (seq === r.seq) r.loading = false;
      draw();
    },
    async moreRemote(scope, text) {
      const cur = n().remote.results[scope];
      if (!cur) return;
      const res = await remote.search(backend, text, { scope: [scope], offset: cur.hits.length + cur.offset, limit: 20 });
      n().remote.results[scope] = { ...res, hits: [...cur.hits, ...res.hits], offset: cur.offset };
      draw();
    },
    /** A remote hit is opened by fetching it; afterwards it is an ordinary local recipe. */
    async openHit(hit) {
      const r = n().remote;
      r.opening = hit.vid; draw();
      try {
        const res = await remote.openRemote(backend, getStore(), hit.vid);
        r.opening = null;
        if (res.denied.length) r.error = 'This recipe needs something you may not read.';
        else location.hash = `#/${hit.type}/${hit.lid}`;
      } catch (e) { r.opening = null; r.error = e instanceof NetError ? 'You are offline: that recipe is not on this device.' : explain(e); }
      draw();
    },

    async loadCatalogs(scope = 'available') {
      const r = n().remote;
      r.level = null; r.error = '';
      if (!actions.linked) { r.catalogs = null; draw(); return; }
      try { r.catalogs = await remote.listCatalogs(backend, scope); } catch (e) { r.catalogs = null; r.error = e instanceof NetError ? 'offline' : explain(e); }
      draw();
    },
    async loadLevel(id, path, offset = 0) {
      const r = n().remote;
      r.error = '';
      if (!actions.linked) { r.level = null; draw(); return; }
      try { r.level = { ...(await remote.openLevel(backend, id, path, { offset, limit: 50 })), id, offset }; } catch (e) { r.level = null; r.error = e instanceof NetError ? 'offline' : explain(e); }
      draw();
    },
    /** Load all at or below a level: asked first (the totals are on the page), then fetched with progress. */
    async loadAll(id, path) {
      const r = n().remote;
      r.loadAll = { id, running: true, done: 0, total: 0, fetched: 0, error: '' }; draw();
      try {
        const res = await remote.loadAll(backend, getStore(), id, path, { onProgress: p => { Object.assign(r.loadAll, p); draw(); }, shouldStop: () => r.loadAll && r.loadAll.stop });
        r.loadAll = { ...r.loadAll, running: false, ...res };
      } catch (e) { r.loadAll = { ...r.loadAll, running: false, error: e instanceof NetError ? 'offline: stopped; press Load all to continue' : explain(e) }; }
      await actions.refreshRemoteState();
      draw();
    },
    stopLoadAll() { if (n().remote.loadAll) n().remote.loadAll.stop = true; },
    async unload(id) { await remote.unload(getStore(), id); await actions.refreshRemoteState(); draw(); },

    // ---- the inbox ---------------------------------------------------------------------------------------------------------------
    /** Notices are on the device; what is waiting on me is asked of the backend, and the last answer is kept for when it is out of reach. */
    async loadInbox() {
      const box = n().inbox, store = getStore(), seq = ++inboxSeq;      // a slower, older answer never overwrites a newer one
      box.loading = true; box.error = '';
      box.notices = await inbox.storedNotices(store);
      const cached = await store.meta('inboxWaiting', null);
      if (cached) { box.approvals = cached.approvals; box.offers = cached.offers; }
      box.loaded = true; draw();
      if (actions.linked) {
        try {
          const waiting = await inbox.loadWaiting(backend);
          if (seq !== inboxSeq) return;
          Object.assign(box, waiting, { offline: false });
          await store.db.put('meta', { key: 'inboxWaiting', value: waiting });
        } catch (e) { if (seq === inboxSeq) { box.offline = true; box.error = e instanceof NetError ? '' : explain(e); } }
      }
      if (seq === inboxSeq) box.loading = false;
      draw();
    },
    decideApproval(id, approve) { return answer(id, () => inbox.decide(backend, id, approve)); },
    /** Accepting makes the share arrive through the next sync of `shared`, so the sync is started at once. */
    acceptOffer(id) { return answer(id, () => inbox.acceptOffer(backend, id), () => actions.syncNow()); },
    declineOffer(id) { return answer(id, () => inbox.declineOffer(backend, id)); },
    async markAllRead() {
      try { await inbox.markRead(backend, getStore()); n().sync = { ...n().sync, unread: 0 }; await actions.loadInbox(); } catch (e) { n().inbox.error = e instanceof NetError ? 'You are offline: reading is recorded when you are back.' : explain(e); }
      draw();
    },

    /** What is held for a reason other than being mine: mirrored catalogs, and the shares in effect. */
    async refreshRemoteState() {
      const store = getStore();
      if (!store) return;
      const held = await store.db.scan('held', { index: 'reason', lower: 'mirrored:', upper: 'mirrored:￿' });
      const by = {};
      for (const h of held) by[h.reason] = (by[h.reason] || 0) + 1;
      n().remote.mirrored = Object.entries(by).map(([reason, count]) => ({ id: reason.slice(9), count }));
      n().remote.shares = await store.listShares();
    },
  };
  return actions;
}

function deviceLabel() {
  const ua = (typeof navigator !== 'undefined' && navigator.userAgent) || '';
  const kind = /Android|iPhone|iPad|Mobile/.test(ua) ? 'phone or tablet' : 'computer';
  return `${kind} (${(/(Firefox|Edg|Chrome|Safari)/.exec(ua) || [, 'browser'])[1]})`;
}

export { ApiError, WrongBackend, safeToSend };
