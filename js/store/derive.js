// Deriving: menus of recipes, and the record of cooking a recipe or a menu (a dish or a meal).  A port of feed_me/derive.py (`final_foods`, `compose_menu`, `new_dish`,
// and `_version_of`), held to it by tests/vectors/menus.json.  Nothing here changes a finalized version: each creates or edits a working copy.

import { Draft } from '../core/draft.js';
import { UUID, VID } from '../core/refs.js';
import { loadReference } from './reference.js';
import { entriesFor } from './catalogs.js';
import { LibraryError, createDraft, lineageInfo, nameOf, saveDraft, uniqueSlug, putSlug } from './drafts.js';

/** A version to start from: `source` is a version ID, or a lineage (its single head, or the catalog pin for someone else's). */
export async function versionOf(store, source) {
  if (VID.test(source)) {
    if (!(await store.db.get('versions', source))) throw new LibraryError(`this library does not hold ${source.slice(0, 19)}…`);
    return source;
  }
  const info = await lineageInfo(store, source);
  if (!info) throw new LibraryError(`unknown lineage ${source}`);
  const uid = (await loadReference(store)).uid;
  const pins = (await entriesFor(store, source)).filter(e => e.pin).map(e => e.pin);
  if (info.author !== uid && pins.length) return pins[pins.length - 1];
  if (info.heads.length === 1) return info.heads[0];
  throw new LibraryError(`${source} has ${info.heads.length} heads; give a version ID`);
}

/** The foods a recipe (a lineage or version) ends with: what a menu can consume.  [{pkey, name, qty}]. */
export async function finalFoods(store, recipe) {
  const body = (await store.getVersion(await versionOf(store, recipe))).body;
  const consumed = new Set((body.steps || []).flatMap(s => s.in || []));
  const produced = new Set((body.steps || []).flatMap(s => s.out || []));
  return (body.foods || []).filter(f => !consumed.has(f.pkey) && !f.virtual && produced.has(f.pkey)).map(f => ({ pkey: f.pkey, name: f.name ?? null, qty: f.qty ?? null }));
}

/** A menu draft with recipes as members.  Each member is `[recipe, scale]`: a lineage of mine (kept floating), or a version or someone else's lineage (pinned). */
export async function composeMenu(store, name, members, schemas, { slug = null } = {}) {
  const uid = (await loadReference(store)).uid;
  const d = await createDraft(store, 'menu', name, schemas, { slug });
  for (const [recipe, scale] of members) {
    const info = UUID.test(recipe) ? await lineageInfo(store, recipe) : null;
    const ref = info && info.author === uid ? recipe : await versionOf(store, recipe);
    const lid = VID.test(ref) ? (await store.db.get('versions', ref)).lid : ref;
    if ((await lineageInfo(store, lid)).type !== 'recipe') throw new LibraryError('only recipes can be members of a menu');
    d.addMember(ref, scale);
  }
  await saveDraft(store, d);
  return d;
}

/** A dish (of a recipe) or meal (of a menu) draft: the record of cooking it.  `fields` are set on it (`prepare`, `product`). */
export async function newDish(store, of, schemas, { name = null, slug = null, fields = {} } = {}) {
  const uid = (await loadReference(store)).uid, env = await store.environment();
  const vid = await versionOf(store, of), lid = (await store.db.get('versions', vid)).lid, kind = (await lineageInfo(store, lid)).type;
  if (!['recipe', 'menu'].includes(kind)) throw new LibraryError('a dish is made from a recipe and a meal from a menu');
  const type = kind === 'recipe' ? 'dish' : 'meal';
  // a dish pins the exact version cooked (identity 10.5); naming one of my own lineages leaves it floating until finalize pins it
  const ref = UUID.test(of) && (await lineageInfo(store, lid)).author === uid ? lid : vid;
  const dishName = name || `${await nameOf(store, lid)} (cooked)`;
  const d = Draft.create(type, dishName, uid, env.uuid(), { keygen: env.key, normalize: schemas.normalize }, { of: ref, of_lid: lid, ...fields });
  await saveDraft(store, d);
  await putSlug(store, slug ? `${type}:${slug}` : await uniqueSlug(store, type, dishName), d.lid);
  return d;
}
