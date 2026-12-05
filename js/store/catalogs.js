// My catalogs: where I file things (docs/design/library.md, menus-and-editing.md 1 and 5).  A catalog is one class P record holding folders and entries as
// items; every edit writes the record again with a newer stamp and gives every folder a slug that is unique among its siblings, as the backend's library
// does (a port of feed_me/library.py, held to it by tests/js/catalogs.test.mjs and tests/test_js_records.py).  Entries point at a lineage (floating) or pin
// a version (adopted things are pins).  Removing never deletes a version.

import { slugName } from '../core/text.js';
import { whoAmI } from './reference.js';

export class CatalogError extends Error {}

const live = items => (items || []).filter(i => !i.deleted);
const fail = msg => { throw new CatalogError(msg); };

/** A slug made from `name` that is not in `taken` (`-2`, `-3`... are added until it is free). */
export function freeSlug(taken, name) {
  const stem = slugName(name);
  let slug = stem, n = 1;
  while (taken.has(slug)) slug = `${stem}-${++n}`;
  return slug;
}

/** `Map<eid, slug>` for the folders among `items`: the stored slug, or one made from the name (unique among siblings). */
export function folderSlugs(items) {
  const folders = items.filter(i => i.kind === 'folder');
  const out = new Map(folders.filter(i => i.slug).map(i => [i.eid, i.slug]));
  const taken = new Map();
  const bucket = p => { const k = p ?? null; if (!taken.has(k)) taken.set(k, new Set()); return taken.get(k); };
  for (const i of folders) if (i.slug) bucket(i.parent).add(i.slug);
  for (const i of folders) if (!i.slug) { const s = freeSlug(bucket(i.parent), i.name); out.set(i.eid, s); bucket(i.parent).add(s); }
  return out;
}

/** The slugs the folders directly under `parent` use (except the folder `skip`). */
function siblingSlugs(items, parent, skip = null) {
  const names = folderSlugs(items.filter(i => i.eid !== skip));
  return new Set(items.filter(i => i.kind === 'folder' && (i.parent ?? null) === (parent ?? null) && i.eid !== skip && !i.deleted).map(i => names.get(i.eid)));
}

const catalogsOf = async (store, uid) => (await store.db.scan('records', { index: 'type', lower: 'catalog', upper: 'catalog' })).filter(c => c.owner === uid && !c.deleted);

/** `Map<catalog id, slug>`: the stored slug, or one made from the name for a catalog that has none yet (the same every time). */
export function catalogSlugs(cats) {
  const sorted = [...cats].sort((a, b) => ((a.created || '') + a.id < (b.created || '') + b.id ? -1 : 1));
  const out = new Map(sorted.filter(c => c.slug).map(c => [c.id, c.slug]));
  const taken = new Set(out.values());
  for (const c of sorted) if (!out.has(c.id)) { const s = freeSlug(taken, c.name); out.set(c.id, s); taken.add(s); }
  return out;
}

async function me(store) {
  const uid = await whoAmI(store);
  if (!uid) fail('say who you are first (Start here)');
  return uid;
}

/** My catalogs, each with its slug: [{...record, slug}]. */
export async function listCatalogs(store) {
  const uid = await me(store), cats = await catalogsOf(store, uid), slugs = catalogSlugs(cats);
  return cats.map(c => ({ ...c, slug: slugs.get(c.id) })).sort((a, b) => (a.name.toLowerCase() < b.name.toLowerCase() ? -1 : a.name.toLowerCase() > b.name.toLowerCase() ? 1 : 0));
}

/** One of my catalogs by name, made empty if there is none. */
export async function ensureCatalog(store, name = 'Mine') {
  const uid = await me(store);
  const mine = await catalogsOf(store, uid);
  const have = mine.find(c => c.name === name);
  if (have) return have;
  const env = await store.environment();
  const slug = freeSlug(new Set(catalogSlugs(mine).values()), name);
  const rec = { kind: 'record', type: 'catalog', id: env.uuid(), owner: uid, created: env.now(), stamp: env.stamp(), name, slug };
  await store.putRecord(rec);
  return rec;
}

/** A catalog of mine from its slug or ID (as used in an address). */
export async function catalogByRef(store, ref) {
  return (await listCatalogs(store)).find(c => c.slug === ref || c.id === ref) || null;
}

/** Edit a catalog's items with `fn(items, env)` (on copies) and write it back with a newer stamp, slugs filled in. */
export async function editCatalog(store, name, fn) {
  const cat = await ensureCatalog(store, name);
  const uid = cat.owner, env = await store.environment();
  const items = (cat.items || []).map(i => ({ ...i }));
  const result = await fn(items, env);
  const rec = { ...cat, items, stamp: env.stamp() };
  rec.slug = catalogSlugs(await catalogsOf(store, uid)).get(rec.id);
  for (const [eid, slug] of folderSlugs(items)) items.find(i => i.eid === eid).slug = slug;
  if (!items.length) delete rec.items;
  await store.putRecord(rec);
  return result;
}

const folderIn = (items, eid) => items.some(i => i.eid === eid && i.kind === 'folder' && !i.deleted);

/** The folder at a path of names below `parent`, creating folders as needed.  Works on `items` in place and returns the folder's eid (null for the top). */
export function folderAt(items, path, env, parent = null) {
  for (const name of path.filter(Boolean)) {
    const found = live(items).find(i => i.kind === 'folder' && i.name === name && (i.parent ?? null) === parent);
    if (found) { parent = found.eid; continue; }
    parent = addFolderTo(items, name, parent, env);
  }
  return parent;
}

function addFolderTo(items, name, parent, env) {
  if (parent != null && !folderIn(items, parent)) fail('parent must be a folder of this catalog');
  const item = { eid: env.uuid(), stamp: env.stamp(), kind: 'folder', name, ...(parent ? { parent } : {}) };
  item.slug = freeSlug(siblingSlugs(items, parent), name);
  items.push(item);
  return item.eid;
}

export const addFolder = (store, name, parent = null, catalog = 'Mine') => editCatalog(store, catalog, (items, env) => addFolderTo(items, name, parent, env));

/** File something: `target` is `{lid}` (floating) or `{lid, vid}` (a pin). */
export const addEntry = (store, target, folder = null, { follow = false, catalog = 'Mine' } = {}) => editCatalog(store, catalog, (items, env) => {
  if (folder != null && !folderIn(items, folder)) fail('folder is not in this catalog');
  const item = { eid: env.uuid(), stamp: env.stamp(), kind: 'entry', target: { ...target }, ...(folder ? { parent: folder } : {}), ...(follow ? { follow: true } : {}) };
  items.push(item);
  return item.eid;
});

/** File several lineages (floating) under a path of folder names in one edit; ones already filed there are left alone.  Returns the new eids. */
export const fileMany = (store, lids, path = [], catalog = 'Mine') => editCatalog(store, catalog, (items, env) => {
  const folder = path.length ? folderAt(items, path, env) : null;
  const have = new Set(live(items).filter(i => i.kind === 'entry' && (i.parent ?? null) === folder && !('vid' in i.target)).map(i => i.target.lid));
  const eids = [];
  for (const lid of lids) {
    if (have.has(lid)) continue;
    have.add(lid);
    const item = { eid: env.uuid(), stamp: env.stamp(), kind: 'entry', target: { lid }, ...(folder ? { parent: folder } : {}) };
    items.push(item);
    eids.push(item.eid);
  }
  return eids;
});

export const renameFolder = (store, eid, name, catalog = 'Mine') => editCatalog(store, catalog, (items, env) => {
  const item = items.find(i => i.eid === eid && i.kind === 'folder' && !i.deleted);
  if (!item) fail('no such folder');
  item.name = name; item.stamp = env.stamp();
});

/** Change a catalog's name; its slug stays so addresses keep working. */
export async function renameCatalog(store, ref, name) {
  const cat = await catalogByRef(store, ref);
  if (!cat) fail(`no catalog ${ref}`);
  if ((await listCatalogs(store)).some(c => c.name === name && c.id !== cat.id)) fail(`there is already a catalog named ${name}`);
  const env = await store.environment();
  await store.putRecord({ ...cat, name, stamp: env.stamp() });
}

/** Move an entry or folder into `folder` (null: the top).  A folder cannot move into itself, and takes a free slug among its new neighbours. */
export const move = (store, eid, folder, catalog = 'Mine') => editCatalog(store, catalog, (items, env) => {
  const item = items.find(i => i.eid === eid && !i.deleted);
  if (!item) fail('no such catalog item');
  if (folder != null && !folderIn(items, folder)) fail('folder is not in this catalog');
  for (let cur = folder; cur != null; cur = (items.find(i => i.eid === cur) || {}).parent ?? null) if (cur === eid) fail('a folder cannot move into itself');
  delete item.parent;
  if (folder) item.parent = folder;
  item.stamp = env.stamp();
  if (item.kind === 'folder') item.slug = freeSlug(siblingSlugs(items, item.parent ?? null, eid), item.name);
});

/** Remove an entry or a folder (with everything inside it).  Versions are never deleted. */
export const removeItem = (store, eid, catalog = 'Mine') => editCatalog(store, catalog, (items, env) => {
  if (!items.some(i => i.eid === eid)) fail('no such catalog item');
  const dead = new Set([eid]);
  for (let grew = true; grew;) { grew = false; for (const i of items) if (i.parent != null && dead.has(i.parent) && !dead.has(i.eid)) { dead.add(i.eid); grew = true; } }
  for (const i of items) if (dead.has(i.eid)) { i.deleted = true; i.stamp = env.stamp(); }
});

export const setFollow = (store, eid, follow, catalog = 'Mine') => editCatalog(store, catalog, (items, env) => {
  const item = items.find(i => i.eid === eid);
  if (!item) fail('no such catalog item');
  delete item.follow;
  if (follow) item.follow = true;
  item.stamp = env.stamp();
});

/** Move a pinned entry to another version of the same lineage. */
export const repin = (store, eid, vid, catalog = 'Mine') => editCatalog(store, catalog, async (items, env) => {
  const item = items.find(i => i.eid === eid);
  const row = await store.db.get('versions', vid);
  if (!item || !item.target) fail('no such catalog item');
  if (!row || row.lid !== item.target.lid) fail('that is not a version of the same thing');
  item.target = { ...item.target, vid };
  item.stamp = env.stamp();
});

/** Entries in my catalogs that point at a lineage: [{catalog, eid, pin, follow}]. */
export async function entriesFor(store, lid) {
  const out = [];
  for (const c of await listCatalogs(store)) {
    for (const i of live(c.items)) if (i.kind === 'entry' && i.target && i.target.lid === lid) out.push({ catalog: c.name, eid: i.eid, pin: i.target.vid || null, follow: !!i.follow, folder: i.parent || null });
  }
  return out;
}

/** The items directly inside a folder of a catalog (null: the top), folders first, each group by name, with the names of what they point at. */
export async function level(store, cat, parent) {
  const items = live(cat.items).filter(i => (i.parent ?? null) === (parent ?? null));
  const slugs = folderSlugs(live(cat.items));
  const out = [];
  for (const i of items) {
    if (i.kind === 'folder') out.push({ ...i, slug: slugs.get(i.eid), below: below(live(cat.items), i.eid) });
    else {
      const l = i.target && await store.db.get('lineages', i.target.lid);
      out.push({ ...i, name: l ? l.name : '(not on this device)', type: l ? l.type : null, held: !!l });
    }
  }
  return out.sort((a, b) => (a.kind === b.kind ? 0 : a.kind === 'folder' ? -1 : 1) || a.name.toLowerCase().localeCompare(b.name.toLowerCase()));
}

function below(items, eid) {
  let n = 0;
  const kids = items.filter(i => i.parent === eid);
  for (const k of kids) n += k.kind === 'entry' ? 1 : below(items, k.eid);
  return n;
}

/** The folder reached by a path of slugs from the top of a catalog, or null.  `[]` is the top itself ({eid: null}). */
export function folderBySlugs(cat, slugs) {
  const items = live(cat.items), names = folderSlugs(items);
  let parent = null, found = { eid: null };
  for (const s of slugs) {
    found = items.find(i => i.kind === 'folder' && (i.parent ?? null) === parent && names.get(i.eid) === s);
    if (!found) return null;
    parent = found.eid;
  }
  return found;
}

/** Every folder of a catalog as a path of names, for a picker: [{eid, path: 'Dessert/Pies'}]. */
export function folderPaths(cat) {
  const items = live(cat.items), by = new Map(items.map(i => [i.eid, i]));
  return items.filter(i => i.kind === 'folder').map(f => {
    const names = [];
    for (let c = f; c; c = c.parent ? by.get(c.parent) : null) names.unshift(c.name);
    return { eid: f.eid, path: names.join('/') };
  }).sort((a, b) => (a.path < b.path ? -1 : 1));
}
