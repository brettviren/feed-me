// Talking to the optional feed-me backend: account linking, sync, blobs and the import queue.
import * as db from './db.js';
import * as store from './store.js';
import { debounce, normServer, parseServerList, sha256Hex } from './util.js';

export const status = { state: 'unlinked', last: null, error: null, notices: [], queue: [], pending: false };
const listeners = new Set();
export function onStatus(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}
const notify = () => [...listeners].forEach((f) => f(status));

// A device may know several URLs for the one backend (home LAN, tailnet, a reverse proxy).  `server` is
// the one in use now; `servers` is the whole list, in order of preference.  Unlinked, the backend is
// whoever served this page (which may sit under a path prefix behind a reverse proxy).
export const pwaBase = () => normServer(new URL('./', location.href).href);
const server = () => normServer(store.meta('server', '')) || pwaBase();
export function servers() {
  const l = store.meta('servers', null);
  return Array.isArray(l) && l.length ? l : [server()];
}
const PROBE_MS = 4000; // answering a ping
const CALL_MS = 20000; // answering any call when there is somewhere else to try
const GATEWAY = new Set([502, 503, 504]); // a proxy is up but the backend behind it is not
const token = () => store.meta('token', null);
export const isLinked = () => !!token();

export function init() {
  status.state = isLinked() ? 'idle' : 'unlinked';
  status.notices = store.meta('notices', []);
  window.addEventListener('online', () => autoSync());
  document.addEventListener('visibilitychange', () => document.visibilityState === 'visible' && autoSync());
  store.subscribe((ids) => {
    if ([...ids].some((i) => !String(i).startsWith('meta:'))) autoSync();
  });
  setInterval(() => document.visibilityState === 'visible' && autoSync(), 60000);
  autoSync();
}

async function attempt(path, { method = 'GET', body, raw, headers = {}, auth = true, timeout = true } = {}) {
  const h = { ...headers };
  if (auth && token()) h.Authorization = `Bearer ${token()}`;
  let payload = raw;
  if (body !== undefined) {
    h['Content-Type'] = 'application/json';
    payload = JSON.stringify(body);
  }
  const opts = { method, headers: h, body: payload, cache: 'no-store' };
  if (timeout && raw === undefined && servers().length > 1) opts.signal = AbortSignal.timeout(CALL_MS);
  let res;
  try {
    res = await fetch(server() + path, opts);
  } catch (e) {
    const err = new Error(`Can’t reach ${server()}`);
    err.network = true;
    throw err;
  }
  const ct = res.headers.get('content-type') || '';
  const data = ct.includes('json') ? await res.json() : res;
  if (!res.ok) {
    const err = new Error((data && data.error) || `HTTP ${res.status}`);
    err.status = res.status;
    throw err;
  }
  return data;
}

/** Call the backend; if the URL in use does not answer, find another that does and retry once there. */
export async function api(path, opts = {}) {
  try {
    return await attempt(path, opts);
  } catch (e) {
    if (!(e.network || GATEWAY.has(e.status)) || !(await failover())) throw e;
    return attempt(path, opts);
  }
}

const timed = (url, opts, ms) => fetch(url, { ...opts, cache: 'no-store', signal: AbortSignal.timeout(ms) });

/** Does this URL answer as a feed-me backend, and (given a token) accept the token? */
async function probe(base, tk) {
  try {
    const ping = await (await timed(base + '/api/ping', {}, PROBE_MS)).json();
    if (ping.name !== 'feed-me') return false;
    if (!tk) return true;
    return (await timed(base + '/api/me', { headers: { Authorization: `Bearer ${tk}` } }, PROBE_MS)).ok;
  } catch {
    return false;
  }
}

let finding = null;
/** Switch to the first other known URL that answers and accepts this device's token. */
export function failover() {
  const others = servers().filter((u) => u !== server());
  if (!others.length) return Promise.resolve(false);
  finding ||= (async () => {
    const tk = token();
    const ok = await Promise.all(others.map((u) => probe(u, tk)));
    const next = others.find((_, i) => ok[i]);
    if (!next) return false;
    await store.setMeta('server', next);
    notify();
    return true;
  })().finally(() => { finding = null; });
  return finding;
}

/** Cheap check before a sync: with several URLs, don't wait out a long timeout on a dead one. */
async function ensureServer() {
  if (servers().length > 1 && !(await probe(server(), token()))) await failover();
}

export async function ping(serverUrl = server()) {
  const res = await timed(normServer(serverUrl) + '/api/ping', {}, PROBE_MS);
  return res.json();
}

export async function setServers(urls) {
  if (!urls.length) throw new Error('At least one backend URL is needed');
  await store.setMeta('servers', urls);
  if (!urls.includes(server())) await store.setMeta('server', urls[0]);
  notify();
}

async function adopt({ token: tk, user }, serverUrl) {
  await store.setMeta('server', normServer(serverUrl));
  await store.setMeta('token', tk);
  await store.setMeta('user', user);
  await store.setMeta('cursor', 0);
  await store.setMeta('vis', null);
  store.state.user = user;
  // Everything created offline now belongs to this user; mark it for upload.
  const mine = store.allIncludingDeleted().filter((e) => !e.catalog && (e.owner === 'local' || !e.owner));
  await store.putRaw(mine.map((e) => ({ ...e, owner: user, _dirty: true, _base: 0, rev: 0 })));
  status.state = 'idle';
  notify();
  return syncNow();
}

/** Ask each URL in turn to accept this claim/registration; the first that answers and says yes wins. */
async function linkVia(urls, path, body) {
  const why = [];
  for (const u of urls) {
    try {
      const res = await timed(u + path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }, 8000);
      // a proxy's error page is not JSON
      const data = await res.json().catch(() => ({}));
      if (res.ok) {
        await store.setMeta('servers', urls);
        return adopt(data, u);
      }
      why.push(`${u}: ${data.error || `HTTP ${res.status}`}`);
    } catch {
      why.push(`${u}: no answer`);
    }
  }
  throw new Error(urls.length > 1 ? `No URL worked. ${why.join('; ')}` : why[0].replace(/^[^ ]+ /, ''));
}

const asList = (urls) => (Array.isArray(urls) ? urls : parseServerList(urls));

export const claim = (urls, name, code, label) => linkVia(asList(urls), '/api/claim', { name, code, label });
export const register = (urls, name, label) => linkVia(asList(urls), '/api/register', { name, label });

export async function unlink() {
  for (const k of ['token', 'user', 'cursor', 'vis', 'notices']) await store.setMeta(k, k === 'cursor' ? 0 : null);
  // data shared by others is only meaningful while linked
  const foreign = store.allIncludingDeleted().filter((e) => !e.catalog && e.owner !== 'local' && e.owner !== store.state.user);
  await store.dropRaw(foreign.map((e) => e.id));
  const mine = store.allIncludingDeleted().filter((e) => !e.catalog);
  await store.putRaw(mine.map((e) => ({ ...e, owner: 'local', _dirty: false, rev: 0, _base: 0 })));
  store.state.user = null;
  status.state = 'unlinked';
  status.notices = [];
  notify();
}

let running = null;
export function syncNow() {
  if (!isLinked()) return Promise.resolve(false);
  if (running) { status.pending = true; return running; }
  running = doSync().finally(() => {
    running = null;
    if (status.pending) { status.pending = false; autoSync(); }
  });
  return running;
}

export const autoSync = debounce(() => { if (isLinked() && navigator.onLine !== false) syncNow().catch(() => {}); }, 2500);

async function doSync() {
  status.state = 'syncing';
  status.error = null;
  notify();
  try {
    await ensureServer();
    const sent = store.allIncludingDeleted().filter((e) => e._dirty && !e.catalog && !e._rejected);
    const snapshot = new Map(sent.map((e) => [e.id, e.updated]));
    const res = await api('/api/sync', {
      method: 'POST',
      body: {
        since: store.meta('cursor', 0), vis: store.meta('vis', null),
        push: sent.map((e) => ({ ...store.stripLocal(e), base: e._base ?? 0 })),
        ack: store.meta('ack', []),
      },
    });
    await store.setMeta('ack', []);
    const writes = [];
    for (const a of res.accepted) {
      const e = store.get(a.id);
      if (!e) continue;
      const changedMeanwhile = e.updated !== snapshot.get(a.id);
      writes.push({ ...e, owner: store.state.user, rev: a.rev, _base: a.rev, _dirty: changedMeanwhile });
    }
    for (const c of res.conflicts) {
      if (c.entity) writes.push({ ...c.entity, _base: c.entity.rev, _dirty: false });
    }
    for (const r of res.rejected) {
      const e = store.get(r.id);
      if (e) writes.push({ ...e, _rejected: r.reason, _dirty: false });
    }
    for (const p of res.pull) {
      const local = store.get(p.id);
      if (local && local._dirty && p.rev > (local._base ?? 0) && !res.accepted.some((a) => a.id === p.id)) continue;
      const { _access, ...rest } = p;
      writes.push({ ...rest, _base: p.rev, _dirty: false, _access });
    }
    // later writes win when an id appears twice
    const uniq = new Map(writes.map((w) => [w.id, w]));
    await store.putRaw([...uniq.values()]);
    if (res.visible_ids) {
      const keep = new Set(res.visible_ids);
      const gone = store.allIncludingDeleted().filter((e) => !e.catalog && e.owner !== store.state.user && e.owner !== 'local' && !keep.has(e.id));
      if (gone.length) await store.dropRaw(gone.map((e) => e.id));
    }
    await store.setMeta('cursor', res.cursor);
    await store.setMeta('vis', res.vis);
    status.notices = res.notices;
    await store.setMeta('notices', res.notices);
    status.last = new Date().toISOString();
    status.state = 'idle';
    notify();
    await syncBlobs().catch((e) => console.warn('blob sync', e));
    return res;
  } catch (e) {
    status.error = e.message;
    status.state = e.status === 401 ? 'unauthorized' : 'error';
    notify();
    throw e;
  }
}

export async function ackNotices() {
  if (!status.notices.length) return;
  await store.setMeta('ack', status.notices.map((n) => n.id));
  status.notices = [];
  await store.setMeta('notices', []);
  notify();
  autoSync();
}

// --- blobs (photos) --------------------------------------------------------------------------
const SHA = /sha256:([0-9a-f]{64})/g;

export async function putBlob(file) {
  const buf = await file.arrayBuffer();
  const sha = await sha256Hex(buf);
  await db.put('blobs', { sha, mime: file.type || 'image/jpeg', data: new Blob([buf], { type: file.type || 'image/jpeg' }), uploaded: false });
  return `sha256:${sha}`;
}

const urlCache = new Map();
export async function blobUrl(ref) {
  const sha = String(ref).replace('sha256:', '');
  if (urlCache.has(sha)) return urlCache.get(sha);
  let rec = await db.get('blobs', sha);
  if (!rec && isLinked()) {
    try {
      const data = await (await api(`/api/blobs/${sha}`, { timeout: false })).blob();
      rec = { sha, mime: data.type, data, uploaded: true };
      await db.put('blobs', rec);
    } catch { /* offline */ }
  }
  if (!rec) return null;
  const url = URL.createObjectURL(rec.data);
  urlCache.set(sha, url);
  return url;
}

async function syncBlobs() {
  const mine = store.allIncludingDeleted().filter((e) => !e.catalog && e.owner === store.state.user);
  const shas = new Set();
  for (const e of mine) for (const m of JSON.stringify(e).matchAll(SHA)) shas.add(m[1]);
  if (!shas.size) return;
  const { missing } = await api('/api/blobs/missing', { method: 'POST', body: { shas: [...shas] } });
  for (const sha of missing) {
    const rec = await db.get('blobs', sha);
    if (!rec) continue;
    await api(`/api/blobs/${sha}`, { method: 'PUT', raw: rec.data, headers: { 'Content-Type': rec.mime } });
  }
}

// --- import queue ------------------------------------------------------------------------------
export async function enqueue(kind, payload) {
  const res = await api('/api/queue', { method: 'POST', body: { kind, ...payload } });
  await refreshQueue();
  return res;
}

export async function enqueuePhoto(file) {
  const ref = await putBlob(file);
  const sha = ref.replace('sha256:', '');
  const rec = await db.get('blobs', sha);
  await api(`/api/blobs/${sha}`, { method: 'PUT', raw: rec.data, headers: { 'Content-Type': rec.mime } });
  return enqueue('photo', { sha });
}

export async function refreshQueue() {
  if (!isLinked()) return [];
  try {
    status.queue = (await api('/api/queue')).items;
    notify();
  } catch { /* offline */ }
  return status.queue;
}

// --- sharing ------------------------------------------------------------------------------------
export const grants = () => api('/api/grants');
export const grant = (g) => api('/api/grants', { method: 'PUT', body: g });
export const revokeGrant = (id) => api(`/api/grants/${id}`, { method: 'DELETE' });
export const userExists = (name) => api(`/api/users/${encodeURIComponent(name)}`).then(() => true, () => false);
export const newInvite = () => api('/api/invite', { method: 'POST', body: {} });
export const me = () => api('/api/me');
export const revokeDevice = (id) => api(`/api/devices/${id}`, { method: 'DELETE' });
