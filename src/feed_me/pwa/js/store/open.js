// The boot gate: open the database, say what state it is in, and only then let a screen touch data (evolution.md 13.2, 13.4).
//
//   ready          open, layout current, no migration pending: `store` is usable
//   migrating      layout current but data migrations are pending (run `store.migrate()`; the MIGRATING screen shows progress)
//   newer-layout   the data was written by a newer app than this one: nothing is touched, the page says "Update the app"
//   blocked        another tab holds an older layout open: "Close other feed-me tabs to continue"
//   unavailable    no IndexedDB (a private window, blocked storage): the app runs without a store and says so
//   failed         anything else, with the error, for safe mode (a report to copy and a way to download what is readable)

import { SCHEMA } from './layout.js';
import { Store } from './store.js';
import { MIGRATIONS } from './migrations.js';
import { runMigrations, pendingMigrations } from './migrate.js';
import { openIdb, LayoutNewer } from './idb.js';

/**
 * @param {{name?: string, open?: Function, migrations?: object[], onVersionChange?: () => void, onBlocked?: () => void}} [o]
 *   `open(schema, hooks)` is the adapter's opener (default: IndexedDB); tests pass a memory one.
 */
export async function openStore({ name = 'feed-me', open, migrations = MIGRATIONS, onVersionChange, onBlocked } = {}) {
  if (!open) {
    if (typeof indexedDB === 'undefined') return { status: 'unavailable', store: null };
    open = (schema, hooks) => openIdb(name, schema, hooks);
  }
  let blocked = false;
  let db;
  try {
    db = await open(SCHEMA, { onBlocked: () => { blocked = true; if (onBlocked) onBlocked(); }, onVersionChange });
  } catch (e) {
    if (e instanceof LayoutNewer) return { status: 'newer-layout', store: null, error: e };
    return { status: blocked ? 'blocked' : 'failed', store: null, error: e };
  }
  const store = new Store(db);
  store.migrate = opts => runMigrations(db, migrations, opts);
  try {
    // a database made just now has nothing to migrate: every migration is "done" from the start
    if (!(await db.get('meta', 'layout'))) for (const m of migrations) await db.put('migrations', { name: m.name, cursor: null, done: true });
    await store.stamp();
    const pending = await pendingMigrations(db, migrations);
    return { status: pending.length ? 'migrating' : 'ready', store, pending };
  } catch (e) {
    return { status: 'failed', store: null, error: e };
  }
}
