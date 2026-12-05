// Keeping: copying what others shared with me (or something I opened) into my own library (docs/design/library.md 4, protocol.md 6.5.1).
// Adopting copies the bytes and their dependencies (they must come along), files the chosen items in my catalog, gives each adopted lineage a name in my
// namespace, and lets the reconciliation table treat what is alike as one.  Nothing is taken back if the share is revoked later: an adopted version is
// held for the reason `adopted`.  Port of feed_me/sharing.py `adopt`.

import { slugName } from '../core/text.js';
import { whoAmI, loadReference } from './reference.js';
import { editCatalog, folderAt, entriesFor } from './catalogs.js';
import { reconcile, ekeyOf } from './reconcile.js';

/** The versions a body depends on (ingredients and equipment it pins, a menu's members, a dish's recipe): what must come with it. */
export function dependencies(body) {
  const out = new Set();
  for (const f of body.foods || []) if (typeof f.ingredient === 'string' && f.ingredient.startsWith('sha256:')) out.add(f.ingredient);
  for (const s of body.steps || []) for (const a of s.equipment || []) if (typeof a.equipment === 'string' && a.equipment.startsWith('sha256:')) out.add(a.equipment);
  for (const m of body.members || []) if (typeof m.recipe === 'string' && m.recipe.startsWith('sha256:')) out.add(m.recipe);
  if (typeof body.of === 'string' && body.of.startsWith('sha256:')) out.add(body.of);
  return out;
}

/** `vids` and everything they depend on that is held here; `missing` are dependencies this device does not have. */
async function closureOf(store, vids) {
  const seen = new Set(), missing = new Set(), todo = [...vids];
  while (todo.length) {
    const v = todo.pop();
    if (seen.has(v)) continue;
    const row = await store.db.get('versions', v);
    if (!row) { missing.add(v); continue; }
    seen.add(v);
    for (const d of dependencies(JSON.parse(row.text))) todo.push(d);
  }
  return { seen, missing };
}

/** The current version among a lineage's published ones: the one no other in the set has as a predecessor (the later by history, then by ID). */
async function currentOf(store, vids) {
  const rows = (await store.db.getMany('versions', vids)).filter(Boolean);
  if (!rows.length) return vids[vids.length - 1];
  const superseded = new Set(rows.flatMap(r => r.prev));
  const heads = rows.filter(r => !superseded.has(r.vid));
  const depth = async r => { const seen = new Set(); const walk = async v => { const x = await store.db.get('versions', v); for (const p of (x && x.prev) || []) if (!seen.has(p)) { seen.add(p); await walk(p); } }; await walk(r.vid); return seen.size; };
  let best = null, bestDepth = -1;
  for (const h of heads) { const d = await depth(h); if (d > bestDepth || (d === bestDepth && h.vid > best.vid)) { best = h; bestDepth = d; } }
  return best.vid;
}

/**
 * What keeping these would do, to show before doing it (pwa.md 11.3): the entries to file, what comes with them, how much, and which of the
 * ingredients and equipment are treated as the same as ones I already have.
 * @param {object[]} picks  [{lid, vids: [...], path: [folder names]}]
 */
export async function planKeep(store, picks) {
  const chosen = [];
  for (const p of picks) {
    const held = (await store.have(p.vids));
    const vids = p.vids.filter(v => held.has(v));
    if (!vids.length) continue;
    const vid = await currentOf(store, vids);
    const row = await store.db.get('versions', vid);
    chosen.push({ lid: p.lid, vid, path: p.path || [], name: row.name, type: row.type });
  }
  const { seen, missing } = await closureOf(store, chosen.map(c => c.vid));
  const counts = {}, kinds = [];
  let bytes = 0;
  const reasonsOf = async v => store.reasonsFor(v);
  let fresh = 0;
  for (const v of seen) {
    const r = await store.db.get('versions', v);
    counts[r.type] = (counts[r.type] || 0) + 1;
    const reasons = await reasonsOf(v);
    if (!reasons.some(x => x === 'own' || x === 'adopted')) fresh++;
    if (r.type === 'ingredient' || r.type === 'equipment') kinds.push(r);
  }
  for (const v of seen) {
    const body = JSON.parse((await store.db.get('versions', v)).text);
    for (const m of JSON.stringify(body).match(/"bid":"sha256:[0-9a-f]{64}"/g) || []) { const b = await store.db.get('blobs', m.slice(7, -1)); if (b) bytes += b.size || 0; }
  }
  // what is alike: kinds of mine whose key equals the key of one I am about to keep (and that are not the same lineage)
  const sameAs = [];
  const mineKeys = new Map();
  for (const t of ['ingredient', 'equipment']) {
    for (const r of await store.db.scan('versions', { index: 'type', lower: t, upper: t })) {
      if (!(await reasonsOf(r.vid)).some(x => x === 'own' || x === 'adopted')) continue;
      mineKeys.set(await ekeyOf(JSON.parse(r.text)), r);
    }
  }
  for (const r of kinds) {
    if ((await reasonsOf(r.vid)).some(x => x === 'own' || x === 'adopted')) continue;
    const k = await ekeyOf(JSON.parse(r.text)), mine = mineKeys.get(k);
    if (mine && mine.lid !== r.lid) sameAs.push({ type: r.type, name: r.name, mine: mine.name });
  }
  const filed = [];
  for (const c of chosen) if ((await entriesFor(store, c.lid)).some(e => e.pin === c.vid)) filed.push(c.lid);
  return { chosen, closure: [...seen], missing: [...missing], counts, bytes, fresh, sameAs, alreadyFiled: filed };
}

/**
 * Do it.  `destination` is where the shared structure is recreated: a catalog name and a path of folder names below which each pick's own path goes.
 * @returns {Promise<{entries: number, versions: number, aliases: object, mapped: number}>}
 */
export async function keep(store, plan, { catalog = 'Mine', folder = [], follow = false } = {}) {
  const uid = await whoAmI(store);
  if (!uid) throw new Error('say who you are first (Start here)');
  if (plan.missing.length) throw new Error('some of what this needs is not on this device yet: open it while online first');
  await store.hold(plan.closure, 'adopted');
  const env = await store.environment();
  // a name for each adopted lineage in my own namespace, so text and pickers can name it
  const R = await loadReference(store);
  const taken = new Set(R.slugs.keys());
  const aliases = {};
  const lids = new Map();
  for (const v of plan.closure) { const r = await store.db.get('versions', v); if (!lids.has(r.lid)) lids.set(r.lid, r); }
  for (const [lid, r] of [...lids].sort((a, b) => (a[0] < b[0] ? -1 : 1))) {
    if (R.lidSlugs.has(lid)) continue;
    const stem = slugName(r.name || 'item');
    let name = `${r.type}:${stem}`, n = 1;
    while (taken.has(name)) name = `${r.type}:${stem}-${++n}`;
    taken.add(name);
    await store.putRecord({ kind: 'record', type: 'slug', owner: uid, stamp: env.stamp(), namespace: uid, name, lid });
    aliases[lid] = name;
  }
  let entries = 0;
  await editCatalog(store, catalog, (items, e) => {
    for (const c of plan.chosen) {
      if (items.some(i => !i.deleted && i.kind === 'entry' && i.target && i.target.lid === c.lid && i.target.vid === c.vid)) continue;
      const parent = folderAt(items, [...folder, ...c.path], e);
      items.push({ eid: e.uuid(), stamp: e.stamp(), kind: 'entry', target: { lid: c.lid, vid: c.vid }, ...(parent ? { parent } : {}), ...(follow ? { follow: true } : {}) });
      entries++;
    }
  });
  const mapped = (await reconcile(store, plan.closure)).length;
  return { entries, versions: plan.fresh, aliases, mapped };
}

/** Is this lineage already in my library as something I kept or made? */
export async function isKept(store, lid) { return (await entriesFor(store, lid)).length > 0; }

/** The picks for a shared tree (or a folder of it): each entry with the folder names it was filed under, the grantor's structure carried along. */
export function picksFromTree(nodes, path = []) {
  const out = [];
  for (const n of nodes) {
    if (n.kind === 'folder') out.push(...picksFromTree(n.children, [...path, n.name]));
    else out.push({ lid: n.lid, vids: n.vids, path });
  }
  return out;
}
