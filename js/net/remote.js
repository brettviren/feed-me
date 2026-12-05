// Looking at what others made available or shared (protocol.md 6.4, 6.5): search, catalogs, one level at a time, one recipe on request, and the explicit
// *Load all*.  Nothing here is automatic: the page calls these when the person searches, descends or presses a button, and everything fetched is held with
// a reason that says why (`viewed`: a cache; `mirrored:<catalog>`: asked for, never evicted, removed by Unload).

const PAGE = 200;

export const search = (backend, q, { scope = ['shared', 'available'], offset = 0, limit = 10 } = {}) => backend.call('search', { q, scope, offset, limit });
export const listCatalogs = (backend, scope, { offset = 0, limit = 20 } = {}) => backend.call('catalogs', { scope, offset, limit });
export const openLevel = (backend, id, path = [], { offset = 0, limit = 50 } = {}) => backend.call('catalog', { id, path, offset, limit });

/** Apply the result of a `get`: store its lines under `reason`, note image stubs.  Returns what was taken. */
async function take(store, r, reason) {
  const sum = await store.ingest(r.lines || [], { reason, enqueue: false });
  for (const stub of r.blobs || []) await store.putBlobStub(stub);
  return sum;
}

/** Fetch one version and what it depends on, held as `viewed` so it can be looked at, searched and cooked from.  Returns the denied list. */
export async function openRemote(backend, store, vid, reason = 'viewed') {
  const held = await store.have([vid]);
  if (held.has(vid)) { await store.hold([vid], reason); return { denied: [], fetched: 0 }; }
  const r = await backend.call('get', { vids: [vid], closure: true });
  const sum = await take(store, r, reason);
  return { denied: r.denied || [], fetched: sum.versions, rejected: sum.rejected };
}

/**
 * *Load all*: every entry at or below `path` of a catalog, fetched in batches and held as `mirrored:<catalogId>`.  Shows nothing by itself: the caller has
 * already asked the person (the `below` totals of `openLevel`).  What the device already holds is not fetched again, only given the new reason.
 * @param {{onProgress?: (p: {done: number, total: number, fetched: number}) => void, shouldStop?: () => boolean}} [o]
 */
export async function loadAll(backend, store, catalogId, path = [], { onProgress = () => {}, shouldStop = () => false } = {}) {
  const reason = `mirrored:${catalogId}`;
  const entries = [];
  for (let offset = 0; ; offset += PAGE) {
    const r = await backend.call('catalog-entries', { id: catalogId, path, offset, limit: PAGE });
    entries.push(...r.entries);
    if (offset + PAGE >= r.total) break;
  }
  const total = entries.length;
  let done = 0, fetched = 0;
  const denied = [], rejected = [];
  for (let i = 0; i < entries.length; i += PAGE) {
    if (shouldStop()) break;
    const vids = entries.slice(i, i + PAGE).map(e => e.vid);
    const held = await store.have(vids);
    await store.hold([...held], reason);
    const need = vids.filter(v => !held.has(v));
    if (need.length) {
      const r = await backend.call('get', { vids: need, closure: true, have: [...held] });
      const sum = await take(store, r, reason);
      fetched += sum.versions; denied.push(...(r.denied || [])); rejected.push(...sum.rejected);
    }
    done += vids.length;
    onProgress({ done, total, fetched });
  }
  return { total, done, fetched, denied, rejected, reason };
}

/** Unload a mirrored catalog or folder: the versions held only for it go; anything kept or mine stays. */
export const unload = (store, catalogId) => store.releaseReason(`mirrored:${catalogId}`);
