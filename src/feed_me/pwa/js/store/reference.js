// The small per-user tables search and the pages need alongside the index: whose library this is, what counts as the same ingredient
// (equiv), names for lineages (slug), catalogs and their folders, and the user's own tags.  A few hundred rows at most for a person,
// so they are read once and kept until the store changes (`store.revision`); everything big stays in IndexedDB.

const live = rows => rows.filter(r => !r.deleted);

/** Rows of one record type. */
const ofType = (store, type) => store.db.scan('records', { index: 'type', lower: type, upper: type });

/** Whose library this is: the chosen user (`meta.uid`), or the only `user` record there is; null when it cannot be told. */
export async function whoAmI(store) {
  const chosen = await store.meta('uid');
  if (chosen) return chosen;
  const users = live(await ofType(store, 'user'));
  return users.length === 1 ? users[0].id : null;
}

/** @returns {Promise<{uid, canon: Map, slugs: Map, lidSlugs: Map, catalogs: object[], tagsOf: Function, closure: Function, annotations: object[]}>} */
export async function loadReference(store) {
  if (store._ref && store._ref.revision === store.revision) return store._ref;
  const uid = await whoAmI(store);
  const mine = rows => live(rows).filter(r => r.owner === uid);
  const canon = new Map(live(await ofType(store, 'equiv')).filter(r => r.scope === uid).map(r => [r.member, r.canonical]));
  const slugs = new Map(live(await ofType(store, 'slug')).filter(r => r.namespace === uid).map(r => [r.name, r.lid]));
  const lidSlugs = new Map();
  for (const [name, lid] of [...slugs].sort()) if (!lidSlugs.has(lid)) lidSlugs.set(lid, name);   // the first, alphabetically
  const catalogs = mine(await ofType(store, 'catalog'));
  const annotations = mine(await ofType(store, 'attribute'));
  const below = new Map();
  for (const r of annotations.filter(a => a.attr === 'tag_rel')) {
    for (const t of r.targets) if ('tag' in t) { if (!below.has(r.value.isa)) below.set(r.value.isa, new Set()); below.get(r.value.isa).add(t.tag); }
  }
  const closure = word => {            // the word and every tag that is, through my tag_rel annotations, a kind of it
    const out = new Set([word]), todo = [word];
    while (todo.length) for (const c of below.get(todo.pop()) || []) if (!out.has(c)) { out.add(c); todo.push(c); }
    return out;
  };
  store._ref = { revision: store.revision, uid, canon, slugs, lidSlugs, catalogs, annotations, closure };
  return store._ref;
}

/** Lineages filed in a catalog called `name`, or anywhere under a folder called `name` (case does not matter). */
export function scopeLids(ref, name) {
  const want = name.toLowerCase(), found = new Set();
  for (const cat of ref.catalogs) {
    const items = (cat.items || []).filter(i => !i.deleted);
    const kids = new Map();
    for (const i of items) { const p = i.parent ?? null; if (!kids.has(p)) kids.set(p, []); kids.get(p).push(i); }
    const walk = (parent, inside) => {
      for (const i of kids.get(parent) || []) {
        if (i.kind === 'folder') walk(i.eid, inside || i.name.toLowerCase() === want);
        else if (inside && i.target) found.add(i.target.lid);
      }
    };
    walk(null, cat.name.toLowerCase() === want);
  }
  return found;
}
