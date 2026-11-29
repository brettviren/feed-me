// An in-memory database with the same interface and behavior as idb.js, for tests under Node and for the contract the two share.
// Not for the app: nothing here persists.

/** IndexedDB's key order: numbers, then strings, then arrays (compared element by element). */
export function cmp(a, b) {
  const rank = x => (Array.isArray(x) ? 2 : typeof x === 'string' ? 1 : 0);
  if (rank(a) !== rank(b)) return rank(a) - rank(b);
  if (Array.isArray(a)) {
    for (let i = 0; i < Math.min(a.length, b.length); i++) { const c = cmp(a[i], b[i]); if (c) return c; }
    return a.length - b.length;
  }
  return a < b ? -1 : a > b ? 1 : 0;
}

const pick = (v, kp) => (Array.isArray(kp) ? kp.map(k => v[k]) : v[kp]);
const inRange = (k, { lower, upper, lowerOpen, upperOpen }) =>
  (lower === undefined || (lowerOpen ? cmp(k, lower) > 0 : cmp(k, lower) >= 0)) && (upper === undefined || (upperOpen ? cmp(k, upper) < 0 : cmp(k, upper) <= 0));

export class MemoryDb {
  constructor(schema) {
    this.schema = schema;
    this.stores = Object.fromEntries(Object.keys(schema.stores).map(n => [n, new Map()]));
    this.closed = false;
  }

  entries(store, index) {
    const def = this.schema.stores[store];
    const out = [];
    for (const v of this.stores[store].values()) {
      const pk = pick(v, def.keyPath);
      if (!index) { out.push([pk, pk, v]); continue; }
      const idx = def.indexes[index];
      const raw = pick(v, idx.keyPath);
      if (idx.multiEntry) for (const k of raw || []) out.push([k, pk, v]);
      else if (raw !== undefined && !(Array.isArray(raw) && raw.some(x => x === undefined))) out.push([raw, pk, v]);
    }
    return out.sort((x, y) => cmp(x[0], y[0]) || cmp(x[1], y[1]));
  }

  /** @param {string[]} names @param {'readonly'|'readwrite'} mode @param {(t: object) => Promise<any>} fn */
  async tx(names, mode, fn) {
    if (this.closed) throw new Error('the database is closed');
    const snap = mode === 'readwrite' ? Object.fromEntries(names.map(n => [n, new Map(this.stores[n])])) : null;
    const allowed = new Set(names);
    const need = s => { if (!allowed.has(s)) throw new Error(`store ${s} is not in this transaction`); return this.stores[s]; };
    const t = {
      get: async (s, k) => { const v = need(s).get(JSON.stringify(k)); return v === undefined ? v : structuredClone(v); },
      getMany: async (s, keys) => keys.map(k => { const v = need(s).get(JSON.stringify(k)); return v === undefined ? v : structuredClone(v); }),
      put: async (s, v) => {
        if (mode !== 'readwrite') throw new Error('read-only transaction');
        need(s).set(JSON.stringify(pick(v, this.schema.stores[s].keyPath)), structuredClone(v));
      },
      delete: async (s, k) => { if (mode !== 'readwrite') throw new Error('read-only transaction'); need(s).delete(JSON.stringify(k)); },
      clear: async s => { if (mode !== 'readwrite') throw new Error('read-only transaction'); need(s).clear(); },
      count: async (s, o = {}) => { need(s); return this.entries(s, o.index).filter(([k]) => inRange(k, o)).length; },
      scan: async (s, o = {}) => {
        need(s);
        let rows = this.entries(s, o.index).filter(([k]) => inRange(k, o));
        if (o.dir === 'prev') rows.reverse();
        if (o.limit) rows = rows.slice(0, o.limit);
        return rows.map(r => structuredClone(r[2]));
      },
    };
    try { return await fn(t); } catch (e) { if (snap) for (const n of names) this.stores[n] = snap[n]; throw e; }
  }

  get(store, key) { return this.tx([store], 'readonly', t => t.get(store, key)); }
  getMany(store, keys) { return this.tx([store], 'readonly', t => t.getMany(store, keys)); }
  put(store, value) { return this.tx([store], 'readwrite', t => t.put(store, value)); }
  delete(store, key) { return this.tx([store], 'readwrite', t => t.delete(store, key)); }
  count(store, o) { return this.tx([store], 'readonly', t => t.count(store, o)); }
  scan(store, o) { return this.tx([store], 'readonly', t => t.scan(store, o)); }
  close() { this.closed = true; }
}

export async function openMemory(schema) { return new MemoryDb(schema); }
