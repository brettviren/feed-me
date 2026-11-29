// The IndexedDB layout: stores and indexes (docs/design/pwa.md 6, evolution.md 13.3).  The IndexedDB version integer IS the layout.
// `onupgradeneeded` only creates stores and indexes (synchronous, additive); data changes are resumable batches in migrate.js.
// Expand/contract: a store is never removed in the release that replaces it.  Before the first release the layout may be rewritten,
// but every change still bumps the integer so a development browser upgrades cleanly.
//
// Layout 2 added the search index and a compact `ord` on every version; layout 3 keeps the word index as posting lists (`postings`); layout 4 added `timers`; layout 5 added `outbox`, `sync` and `shares` for the protocol client.  The index stores (postings, uses, tags, facts) are DERIVED: they
// hold rows only for the current (head) versions, are kept consistent by every write, and can be rebuilt from `versions` at any time
// (migrations.js).  Stores still to come as their features arrive: outbox, sync, recent.

export const LAYOUT = 5;
export const GENERATION = 1;      // the highest schema generation this build reads and writes

export const SCHEMA = {
  version: LAYOUT,
  stores: {
    // an immutable version: the canonical text of its body and the fields the app sorts and walks by
    // `ord` is a small integer given to a version when it arrives, so the index rows below are short
    versions: { keyPath: 'vid', indexes: { lid: { keyPath: 'lid' }, prev: { keyPath: 'prev', multiEntry: true }, type: { keyPath: 'type' }, ord: { keyPath: 'ord', unique: true } } },
    // why a version is on this device: own | adopted | shared:<uid> | pinned-by:<vid> | viewed
    held: { keyPath: ['vid', 'reason'], indexes: { vid: { keyPath: 'vid' }, reason: { keyPath: 'reason' } } },
    // a lineage: its type, its heads, and the name to list it by.  `browse` is unique because it ends in the lid.
    lineages: { keyPath: 'lid', indexes: { browse: { keyPath: ['type', 'sortName', 'lid'] }, type: { keyPath: 'type' } } },
    drafts: { keyPath: 'lid', indexes: {} },
    // class P records, keyed by `rk`: the record's id, or for publication, equiv and slug their natural key (store.js recordKey)
    records: { keyPath: 'rk', indexes: { type: { keyPath: 'type' } } },
    blobs: { keyPath: 'bid', indexes: {} },
    // what has changed here and not yet reached the backend: one row per thing, the latest change wins (protocol 6.3).  {sub, kind, key, seq, at}
    outbox: { keyPath: ['sub', 'kind', 'key'], indexes: {} },
    // where each subscription stands: {sub, cursor, at, status}
    sync: { keyPath: 'sub', indexes: {} },
    // grants in effect, as the grantors structured them: the `share` items of the shared subscription (protocol 7.1)
    shares: { keyPath: 'id', indexes: {} },
    // cook timers that are not recorded in a session (the cook chose not to track): {session, step, until, label}.  This device only.
    timers: { keyPath: ['session', 'step'], indexes: {} },
    // ---- derived, current versions only.  postings: one row per word and SEGMENT of 128 ords: {term, seg, docs: [[ord, type, [name, title, description, text counts]], ...]}
    // (a row per word per document would be 80 rows a recipe; this is a few)
    postings: { keyPath: ['term', 'seg'], indexes: {} },
    // {kind: ingredient|equipment, ref: the pinned version, ord and vid: the using graph, pkey, v, u, type}
    uses: { keyPath: ['kind', 'ref', 'ord', 'pkey'], indexes: { ord: { keyPath: 'ord' } } },
    tags: { keyPath: ['tag', 'ord'], indexes: { ord: { keyPath: 'ord' } } },
    // one row per current recipe or menu: {ord, vid, lid, type, name, sortName, time, courses, cultures}
    facts: { keyPath: 'ord', indexes: { type: { keyPath: ['type', 'sortName', 'lid', 'vid'] }, time: { keyPath: 'time' }, lid: { keyPath: 'lid' } } },
    meta: { keyPath: 'key', indexes: {} },
    migrations: { keyPath: 'name', indexes: {} },
  },
};

/** Every store that holds user data (everything except `meta` and `migrations`). */
export const DERIVED_STORES = ['postings', 'uses', 'tags', 'facts'];
export const SEGMENT = 128;
export const DATA_STORES = ['versions', 'held', 'lineages', 'drafts', 'records', 'blobs', 'timers', 'outbox', 'sync', 'shares', ...DERIVED_STORES];
