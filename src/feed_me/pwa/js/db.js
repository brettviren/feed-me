// IndexedDB wrapper.  All user data lives here, in the browser.
//
// While the app is young the schema is disposable: bumping SCHEMA drops every
// store and starts fresh (a warning is kept in meta so the UI can say so).
export const SCHEMA = 1;
const NAME = 'feed-me';
const STORES = ['entities', 'meta', 'blobs'];

let dbp = null;

export function open() {
  if (dbp) return dbp;
  dbp = new Promise((resolve, reject) => {
    const req = indexedDB.open(NAME, SCHEMA);
    req.onupgradeneeded = (ev) => {
      const db = req.result;
      const dropped = ev.oldVersion > 0;
      for (const s of [...db.objectStoreNames]) db.deleteObjectStore(s);
      const ents = db.createObjectStore('entities', { keyPath: 'id' });
      ents.createIndex('type', 'type');
      db.createObjectStore('meta', { keyPath: 'key' });
      db.createObjectStore('blobs', { keyPath: 'sha' });
      if (dropped) req.transaction.objectStore('meta').put({ key: 'schemaReset', value: { from: ev.oldVersion, to: SCHEMA, at: new Date().toISOString() } });
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
    req.onblocked = () => reject(new Error('database upgrade blocked by another tab'));
  });
  return dbp;
}

function wrap(req) {
  return new Promise((resolve, reject) => {
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

async function tx(store, mode, fn) {
  const db = await open();
  const t = db.transaction(store, mode);
  const done = new Promise((resolve, reject) => {
    t.oncomplete = resolve;
    t.onerror = () => reject(t.error);
    t.onabort = () => reject(t.error);
  });
  const result = await fn(t.objectStore(store));
  await done;
  return result;
}

export const getAll = (store) => tx(store, 'readonly', (s) => wrap(s.getAll()));
export const get = (store, key) => tx(store, 'readonly', (s) => wrap(s.get(key)));
export const put = (store, value) => tx(store, 'readwrite', (s) => wrap(s.put(value)));
export const del = (store, key) => tx(store, 'readwrite', (s) => wrap(s.delete(key)));
export const clear = (store) => tx(store, 'readwrite', (s) => wrap(s.clear()));

export function putMany(store, values) {
  return tx(store, 'readwrite', (s) => {
    for (const v of values) s.put(v);
  });
}

export function delMany(store, keys) {
  return tx(store, 'readwrite', (s) => {
    for (const k of keys) s.delete(k);
  });
}

export const getMeta = async (key, dflt) => (await get('meta', key))?.value ?? dflt;
export const setMeta = (key, value) => put('meta', { key, value });

export async function wipeAll() {
  for (const s of STORES) await clear(s);
}

export { STORES };
