// The IndexedDB adapter: a thin promise wrapper with the interface memory.js mirrors.  The only file that touches `indexedDB`.
//
//   db.tx(storeNames, 'readonly'|'readwrite', async t => ...)   t.get/put/delete/count/scan; all awaits inside must be on t.*
//   db.get / put / delete / count / scan                         one-store shorthands
//
// A transaction commits as soon as nothing is pending, so work that waits on anything but `t.*` (hashing, a fetch) must be done
// before `tx` is called.  Requests may be issued together and awaited together (`Promise.all`): that is much faster than one at a time.  A range is `{index?, lower?, upper?, lowerOpen?, upperOpen?}`; `scan` adds `dir` ('next'|'prev') and `limit`.

export class LayoutNewer extends Error {
  constructor(name, have, want) { super(`the database ${name} is layout ${have}, newer than this app's ${want}`); this.have = have; this.want = want; }
}

const asRequest = r => new Promise((res, rej) => { r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error); });
const toRange = ({ lower, upper, lowerOpen = false, upperOpen = false } = {}) => {
  if (lower !== undefined && upper !== undefined) return IDBKeyRange.bound(lower, upper, lowerOpen, upperOpen);
  if (lower !== undefined) return IDBKeyRange.lowerBound(lower, lowerOpen);
  if (upper !== undefined) return IDBKeyRange.upperBound(upper, upperOpen);
  return undefined;
};

function upgrade(db, tx, schema) {
  for (const [name, def] of Object.entries(schema.stores)) {
    const store = db.objectStoreNames.contains(name) ? tx.objectStore(name) : db.createObjectStore(name, { keyPath: def.keyPath });
    for (const [ix, d] of Object.entries(def.indexes)) {
      if (!store.indexNames.contains(ix)) store.createIndex(ix, d.keyPath, { multiEntry: !!d.multiEntry, unique: !!d.unique });
    }
  }
}

class IdbDb {
  constructor(raw) { this.raw = raw; }

  tx(names, mode, fn) {
    return new Promise((resolve, reject) => {
      let result, failure;
      const t = this.raw.transaction(names, mode);
      t.oncomplete = () => resolve(result);
      t.onabort = () => reject(failure || t.error || new Error('transaction aborted'));
      const store = s => t.objectStore(s);
      const api = {
        get: (s, k) => asRequest(store(s).get(k)),
        put: (s, v) => asRequest(store(s).put(v)),
        getMany: (s, keys) => Promise.all(keys.map(k => asRequest(store(s).get(k)))),
        delete: (s, k) => asRequest(store(s).delete(k)),
        clear: s => asRequest(store(s).clear()),
        count: (s, o = {}) => asRequest((o.index ? store(s).index(o.index) : store(s)).count(toRange(o))),
        scan: (s, o = {}) => new Promise((res, rej) => {
          const out = [];
          const req = (o.index ? store(s).index(o.index) : store(s)).openCursor(toRange(o), o.dir || 'next');
          req.onerror = () => rej(req.error);
          req.onsuccess = () => {
            const c = req.result;
            if (!c || (o.limit && out.length >= o.limit)) return res(out);
            out.push(c.value);
            c.continue();
          };
        }),
      };
      Promise.resolve().then(() => fn(api)).then(r => { result = r; }, e => { failure = e; try { t.abort(); } catch { /* already finished */ } });
    });
  }

  get(store, key) { return this.tx([store], 'readonly', t => t.get(store, key)); }
  getMany(store, keys) { return this.tx([store], 'readonly', t => t.getMany(store, keys)); }
  put(store, value) { return this.tx([store], 'readwrite', t => t.put(store, value)); }
  delete(store, key) { return this.tx([store], 'readwrite', t => t.delete(store, key)); }
  count(store, o) { return this.tx([store], 'readonly', t => t.count(store, o)); }
  scan(store, o) { return this.tx([store], 'readonly', t => t.scan(store, o)); }
  close() { this.raw.close(); }
}

/**
 * Open (creating or upgrading) the database.  `hooks.onBlocked`: another tab holds an older layout open.
 * `hooks.onVersionChange`: another tab wants to upgrade; this connection has already been closed.
 * Rejects with LayoutNewer when the stored layout is newer than `schema.version` (this app is the old one).
 */
export function openIdb(name, schema, hooks = {}) {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(name, schema.version);
    req.onupgradeneeded = e => upgrade(req.result, req.transaction, schema);
    req.onblocked = () => hooks.onBlocked && hooks.onBlocked();
    req.onerror = () => {
      const err = req.error;
      if (err && err.name === 'VersionError') {
        // ask what is there, to say it: open without a version
        const probe = indexedDB.open(name);
        probe.onsuccess = () => { const have = probe.result.version; probe.result.close(); reject(new LayoutNewer(name, have, schema.version)); };
        probe.onerror = () => reject(err);
      } else reject(err);
    };
    req.onsuccess = () => {
      const raw = req.result;
      raw.onversionchange = () => { raw.close(); hooks.onVersionChange && hooks.onVersionChange(); };
      resolve(new IdbDb(raw));
    };
  });
}

export function deleteIdb(name) {
  return new Promise((resolve, reject) => {
    const req = indexedDB.deleteDatabase(name);
    req.onsuccess = () => resolve();
    req.onerror = () => reject(req.error);
    req.onblocked = () => resolve();   // closes when the other tabs do
  });
}
