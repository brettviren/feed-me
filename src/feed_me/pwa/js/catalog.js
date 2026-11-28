// The built-in recipe catalog: choosing what to include and removing what's unchecked.
import * as store from './store.js';
import { api } from './sync.js';
import { nowIso } from './util.js';

export async function fetchIndex() {
  return api('/api/catalog', { auth: false });
}

export function selectionQuery(sel) {
  const q = new URLSearchParams();
  if (sel.ethnicity?.length) q.set('ethnicity', sel.ethnicity.join(','));
  if (sel.diet) q.set('diet', sel.diet);
  if (sel.courses?.length) q.set('course', sel.courses.join(','));
  return q.toString();
}

/** Fetch what the selection would include (recipes and sets plus their ingredients/equipment). */
export async function fetchBundle(sel) {
  return api(`/api/catalog/bundle?${selectionQuery(sel)}`, { auth: false });
}

const hasCatalogParent = (e) => e.catalog === true;

/** Catalog recipes/sets in the store the user has engaged with (so removal needs care). */
export function usedCatalogIds() {
  const used = new Set();
  const mine = store.allIncludingDeleted().filter((e) => !e.catalog && !e.deleted);
  for (const e of mine) {
    if (['note', 'rating'].includes(e.type) && e.target) used.add(e.target);
    if (e.type === 'instance') {
      if (e.of) used.add(e.of);
      (e.recipes || []).forEach((r) => used.add(r));
    }
    if (['meal', 'batch'].includes(e.type)) (e.members || []).forEach((m) => used.add(m));
    if (e.derived_from) used.add(e.derived_from);
    if (['shopping_list', 'prep_timeline'].includes(e.type)) (e.source?.ids || []).forEach((m) => used.add(m));
  }
  return used;
}

const isPart = (e) => ['ingredient', 'equipment'].includes(e.type);

/** Work out what applying ``sel`` would change.  Ingredients and equipment come even without the recipes:
 *  the user's own recipes link to them too. */
export async function plan(sel) {
  const bundle = await fetchBundle(sel);
  if (sel.enabled === false) bundle.entities = bundle.entities.filter(isPart);
  const want = new Map(bundle.entities.map((e) => [e.id, e]));
  const have = store.allIncludingDeleted().filter(hasCatalogParent);
  const used = usedCatalogIds();
  const add = [...want.values()].filter((e) => !store.get(e.id));
  const update = [...want.values()].filter((e) => store.get(e.id) && store.get(e.id).crev !== e.crev);
  const stale = have.filter((e) => ['recipe', 'meal', 'batch'].includes(e.type) && !want.has(e.id));
  const keep = stale.filter((e) => used.has(e.id));
  const remove = stale.filter((e) => !used.has(e.id));
  return { add, update, remove, keep, revision: bundle.revision, want };
}

export async function apply(p, { removeUsed = false } = {}) {
  // remember when each built-in item first arrived (the "time added" sort); updates keep the original time
  const now = nowIso();
  await store.putRaw([...p.add.map((e) => ({ ...e, created: now })), ...p.update.map((e) => ({ ...e, created: store.get(e.id)?.created || now }))]);
  const drop = [...p.remove, ...(removeUsed ? p.keep : [])].map((e) => e.id);
  if (drop.length) await store.dropRaw(drop);
  // sets lose members that were removed; ingredients/equipment are tiny, so they stay
  await store.setMeta('catalogRevision', p.revision);
}

export const catalogCount = () => store.allIncludingDeleted().filter((e) => e.catalog && e.type === 'recipe').length;

/** Quietly refresh catalog entities already selected when the server catalog changed. */
export async function refreshIfStale() {
  const s = store.settings().starter || { enabled: false };
  try {
    const idx = await fetchIndex();
    if (idx.revision === store.meta('catalogRevision')) return null;
    const p = await plan(s);
    await apply({ ...p, remove: [], keep: [] });
    return p;
  } catch {
    return null;
  }
}
