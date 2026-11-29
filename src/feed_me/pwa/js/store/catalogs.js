// My catalogs: where I file things (docs/design/library.md).  A catalog is one class P record holding folders and entries as items; every edit writes the
// record again with a newer stamp, as the backend's library does.  Entries point at a lineage (floating) or pin a version (adopted things are pins).

import { slugName } from '../core/text.js';
import { whoAmI } from './reference.js';

const live = items => (items || []).filter(i => !i.deleted);

/** One of my catalogs by name, made empty if there is none. */
export async function ensureCatalog(store, name = 'Mine') {
  const uid = await whoAmI(store);
  if (!uid) throw new Error('say who you are first (Start here)');
  const mine = (await store.db.scan('records', { index: 'type', lower: 'catalog', upper: 'catalog' })).filter(c => c.owner === uid && !c.deleted);
  const have = mine.find(c => c.name === name);
  if (have) return have;
  const env = await store.environment();
  const taken = new Set(mine.map(c => c.slug));
  let slug = slugName(name), n = 1;
  while (taken.has(slug)) slug = `${slugName(name)}-${++n}`;
  const rec = { kind: 'record', type: 'catalog', id: env.uuid(), owner: uid, created: env.now(), stamp: env.stamp(), name, slug };
  await store.putRecord(rec);
  return rec;
}

/** The folder at a path of names below `parent`, creating folders as needed.  Works on `items` in place and returns the folder's eid. */
export function folderAt(items, path, env, parent = null) {
  for (const name of path.filter(Boolean)) {
    const found = live(items).find(i => i.kind === 'folder' && i.name === name && (i.parent ?? null) === parent);
    if (found) { parent = found.eid; continue; }
    const siblings = new Set(live(items).filter(i => i.kind === 'folder' && (i.parent ?? null) === parent).map(i => i.slug));
    let slug = slugName(name), n = 1;
    while (siblings.has(slug)) slug = `${slugName(name)}-${++n}`;
    const folder = { eid: env.uuid(), stamp: env.stamp(), kind: 'folder', name, slug, ...(parent ? { parent } : {}) };
    items.push(folder);
    parent = folder.eid;
  }
  return parent;
}

/** Edit a catalog's items with `fn(items, env)` and write it back with a newer stamp. */
export async function editCatalog(store, name, fn) {
  const cat = await ensureCatalog(store, name);
  const env = await store.environment();
  const items = (cat.items || []).map(i => ({ ...i }));
  const result = await fn(items, env);
  const rec = { ...cat, items, stamp: env.stamp() };
  if (!items.length) delete rec.items;
  await store.putRecord(rec);
  return result;
}

/** Entries in my catalogs that point at a lineage: [{catalog, eid, pin, follow}]. */
export async function entriesFor(store, lid) {
  const uid = await whoAmI(store);
  const out = [];
  for (const c of (await store.db.scan('records', { index: 'type', lower: 'catalog', upper: 'catalog' })).filter(r => r.owner === uid && !r.deleted)) {
    for (const i of live(c.items)) if (i.kind === 'entry' && i.target && i.target.lid === lid) out.push({ catalog: c.name, eid: i.eid, pin: i.target.vid || null, follow: !!i.follow });
  }
  return out;
}
