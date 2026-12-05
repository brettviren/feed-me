// Data migrations after the open, in resumable batches (evolution.md 13.3).  `onupgradeneeded` cannot wait for work, so it only
// creates stores; anything that rewrites data is a migration here, with its progress in the `migrations` store so that closing the
// tab mid-way resumes on the next load.  There are none yet: the list is in migrations.js.
//
// A migration is {name, step(db, cursor) -> Promise<{cursor, done}>}: one batch, atomic in itself, idempotent if repeated.

/**
 * Run every migration that is not done.  Returns {pending: boolean}: true when `maxBatches` ran out (a test hook; the app runs to the end).
 * @param {object} db   the adapter
 * @param {{name: string, step: Function}[]} list
 * @param {{onProgress?: (name: string, cursor: any, done: boolean) => void, maxBatches?: number}} [opts]
 */
export async function runMigrations(db, list, { onProgress, maxBatches = Infinity } = {}) {
  let batches = 0;
  for (const m of list) {
    const row = await db.get('migrations', m.name);
    if (row && row.done) continue;
    let cursor = row ? row.cursor : null;
    for (;;) {
      if (batches >= maxBatches) return { pending: true };
      const r = await m.step(db, cursor);
      batches++;
      cursor = r.cursor;
      await db.put('migrations', { name: m.name, cursor, done: !!r.done });
      if (onProgress) onProgress(m.name, cursor, !!r.done);
      if (r.done) break;
    }
  }
  return { pending: false };
}

/** Which migrations still have work to do (for the MIGRATING screen to show only when needed). */
export async function pendingMigrations(db, list) {
  const out = [];
  for (const m of list) { const row = await db.get('migrations', m.name); if (!row || !row.done) out.push(m.name); }
  return out;
}
