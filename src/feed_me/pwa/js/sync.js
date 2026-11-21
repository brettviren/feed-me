// Talking to the optional feed-me backend: account linking, sync, blobs and the import queue.
import * as db from './db.js';
import * as store from './store.js';
import { debounce, sha256Hex } from './util.js';

export const status = { state: 'unlinked', last: null, error: null, notices: [], queue: [], pending: false };
const listeners = new Set();
export function onStatus(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}
const notify = () => [...listeners].forEach((f) => f(status));

const server = () => (store.meta('server', '') || '').replace(/\/$/, '');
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

export async function api(path, { method = 'GET', body, raw, headers = {}, auth = true } = {}) {
  const h = { ...headers };
  if (auth && token()) h.Authorization = `Bearer ${token()}`;
  let payload = raw;
  if (body !== undefined) {
    h['Content-Type'] = 'application/json';
    payload = JSON.stringify(body);
  }
  const res = await fetch(server() + path, { method, headers: h, body: payload, cache: 'no-store' });
  const ct = res.headers.get('content-type') || '';
  const data = ct.includes('json') ? await res.json() : res;
  if (!res.ok) {
    const err = new Error((data && data.error) || `HTTP ${res.status}`);
    err.status = res.status;
    throw err;
  }
  return data;
}

export async function ping(serverUrl = server()) {
  const res = await fetch((serverUrl || '').replace(/\/$/, '') + '/api/ping', { cache: 'no-store' });
  return res.json();
}

async function adopt({ token: tk, user }, serverUrl) {
  await store.setMeta('server', serverUrl.replace(/\/$/, ''));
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

export async function claim(serverUrl, name, code, label) {
  const res = await fetch(serverUrl.replace(/\/$/, '') + '/api/claim', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name, code, label }),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return adopt(data, serverUrl);
}

export async function register(serverUrl, name, label) {
  const res = await fetch(serverUrl.replace(/\/$/, '') + '/api/register', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name, label }),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return adopt(data, serverUrl);
}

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
      const res = await fetch(server() + `/api/blobs/${sha}`, { headers: { Authorization: `Bearer ${token()}` } });
      if (res.ok) {
        const data = await res.blob();
        rec = { sha, mime: data.type, data, uploaded: true };
        await db.put('blobs', rec);
      }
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
