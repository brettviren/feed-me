// The IndexedDB layout: stores and indexes (docs/design/pwa.md 6, evolution.md 13.3).  The IndexedDB version integer IS the layout.
// `onupgradeneeded` only creates stores and indexes (synchronous, additive); data changes are resumable batches in migrate.js.
// Expand/contract: a store is never removed in the release that replaces it.  Before the first release the layout may be rewritten,
// but every change still bumps the integer so a development browser upgrades cleanly.
//
// Stores still to come as their features arrive: facts/terms/uses (the search index), outbox, sync, recent.

export const LAYOUT = 1;
export const GENERATION = 1;      // the highest schema generation this build reads and writes

export const SCHEMA = {
  version: LAYOUT,
  stores: {
    // an immutable version: the canonical text of its body and the fields the app sorts and walks by
    versions: { keyPath: 'vid', indexes: { lid: { keyPath: 'lid' }, prev: { keyPath: 'prev', multiEntry: true }, type: { keyPath: 'type' } } },
    // why a version is on this device: own | adopted | shared:<uid> | pinned-by:<vid> | viewed
    held: { keyPath: ['vid', 'reason'], indexes: { vid: { keyPath: 'vid' }, reason: { keyPath: 'reason' } } },
    // a lineage: its type, its heads, and the name to list it by.  `browse` is unique because it ends in the lid.
    lineages: { keyPath: 'lid', indexes: { browse: { keyPath: ['type', 'sortName', 'lid'] }, type: { keyPath: 'type' } } },
    drafts: { keyPath: 'lid', indexes: {} },
    // class P records, keyed by `rk`: the record's id, or for publication, equiv and slug their natural key (store.js recordKey)
    records: { keyPath: 'rk', indexes: { type: { keyPath: 'type' } } },
    blobs: { keyPath: 'bid', indexes: {} },
    meta: { keyPath: 'key', indexes: {} },
    migrations: { keyPath: 'name', indexes: {} },
  },
};

/** Every store that holds user data (everything except `meta` and `migrations`). */
export const DATA_STORES = ['versions', 'held', 'lineages', 'drafts', 'records', 'blobs'];
