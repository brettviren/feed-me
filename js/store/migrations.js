// The migrations of this build, in order (migrate.js, evolution.md 13.3).  Each is resumable and idempotent.
//
//  assign-ords-1     layout 2 gave every version a small integer `ord`: give one to versions stored before it existed
//  rebuild-index-1   fill the derived stores from the current versions.  Change the name when core/indexrows.js changes what it produces
//                    (INDEX_VERSION), and every device rebuilds once on its next open.

import { indexVersion, clearDerived, PostingWriter } from './indexing.js';
import { INDEX_VERSION } from '../core/indexrows.js';

const BATCH = 100;

export const assignOrds = {
  name: 'assign-ords-1',
  async step(db, cursor) {
    return db.tx(['versions', 'meta'], 'readwrite', async t => {
      const rows = await t.scan('versions', cursor === null ? { limit: BATCH } : { lower: cursor, lowerOpen: true, limit: BATCH });
      let next = ((await t.get('meta', 'nextOrd')) || { value: 1 }).value;
      for (const r of rows) if (r.ord === undefined) { await t.put('versions', { ...r, ord: next++ }); }
      await t.put('meta', { key: 'nextOrd', value: next });
      return { cursor: rows.length ? rows[rows.length - 1].vid : cursor, done: rows.length < BATCH };
    });
  },
};

export const rebuildIndex = {
  name: `rebuild-index-${INDEX_VERSION}`,
  async step(db, cursor) {
    return db.tx(['versions', 'lineages', 'postings', 'uses', 'tags', 'facts'], 'readwrite', async t => {
      if (cursor === null) await clearDerived(t);
      const writer = new PostingWriter(t);
      const lineages = await t.scan('lineages', cursor === null ? { limit: BATCH } : { lower: cursor, lowerOpen: true, limit: BATCH });
      for (const l of lineages) {
        for (const vid of l.heads) {
          const row = await t.get('versions', vid);
          if (row && row.ord !== undefined) await indexVersion(t, row, JSON.parse(row.text), writer);
        }
      }
      await writer.flush();
      return { cursor: lineages.length ? lineages[lineages.length - 1].lid : cursor, done: lineages.length < BATCH };
    });
  },
};

export const MIGRATIONS = [assignOrds, rebuildIndex];
