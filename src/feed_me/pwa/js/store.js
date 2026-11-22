// In-memory view of the IndexedDB data plus all the ways the UI changes it.
import * as db from './db.js';
import { isSet, TYPES } from './model.js';
import { nowIso, uid } from './util.js';

export const state = {
  ready: false,
  user: null, // backend username once linked
  entities: new Map(),
  meta: {},
};

const listeners = new Set();
let pending = null;

export function subscribe(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

function emit(ids = []) {
  (pending ||= { ids: new Set(), timer: null });
  ids.forEach((i) => pending.ids.add(i));
  if (pending.timer) return;
  pending.timer = setTimeout(() => {
    const batch = pending;
    pending = null;
    for (const fn of [...listeners]) {
      try { fn(batch.ids); } catch (e) { console.error(e); }
    }
  }, 30);
}

const byType = new Map();
let taggingIdx = null;
const invalidate = () => { byType.clear(); taggingIdx = null; };

export async function init() {
  const [ents, metas] = await Promise.all([db.getAll('entities'), db.getAll('meta')]);
  for (const e of ents) state.entities.set(e.id, e);
  for (const m of metas) state.meta[m.key] = m.value;
  state.user = state.meta.user || null;
  state.ready = true;
  invalidate();
}

export const get = (id) => state.entities.get(id) ?? null;
export const lookup = (id) => state.entities.get(id) ?? null;

/** Live (not deleted) entities of a type. */
export function all(type) {
  if (!byType.has(type)) byType.set(type, [...state.entities.values()].filter((e) => e.type === type));
  return byType.get(type).filter((e) => !e.deleted);
}

export const allIncludingDeleted = () => [...state.entities.values()];

export function meta(key, dflt) {
  return key in state.meta ? state.meta[key] : dflt;
}

export async function setMeta(key, value) {
  state.meta[key] = value;
  await db.setMeta(key, value);
  emit([`meta:${key}`]);
}

/** Write entity records without marking them dirty (used by sync and the catalog). */
export async function putRaw(ents) {
  for (const e of ents) state.entities.set(e.id, e);
  invalidate();
  await db.putMany('entities', ents);
  emit(ents.map((e) => e.id));
}

export async function dropRaw(ids) {
  for (const id of ids) state.entities.delete(id);
  invalidate();
  await db.delMany('entities', ids);
  emit(ids);
}

/** Create a new user entity (not yet saved). */
export function make(type, fields = {}) {
  if (!TYPES.includes(type)) throw new Error(`unknown type ${type}`);
  const now = nowIso();
  return { id: uid(), type, owner: state.user || 'local', rev: 0, _base: 0, created: now, updated: now, deleted: false, tags: [], ...fields };
}

/** Persist a change to a user entity, marking it for the next sync. */
export async function save(ent) {
  if (ent.catalog) throw new Error('catalog entities are read-only; fork them first');
  const rec = { ...ent, updated: nowIso(), _dirty: true };
  if (rec._base == null) rec._base = rec.rev ?? 0;
  delete rec._rejected;
  state.entities.set(rec.id, rec);
  invalidate();
  await db.put('entities', rec);
  emit([rec.id]);
  return rec;
}

export async function remove(id) {
  const e = get(id);
  if (!e) return;
  if (e.catalog) return dropRaw([id]);
  if (!e.rev) {
    // never reached the server: really delete
    return dropRaw([id]);
  }
  return save({ ...e, deleted: true });
}

/** Copy an entity under a new id, remembering where it came from. */
export async function fork(id, overrides = {}) {
  const src = structuredClone(stripLocal(get(id)));
  delete src.catalog;
  delete src.crev;
  delete src.suggest; // a copy is not itself suggested for the catalog
  const copy = make(src.type, {
    ...src, id: uid(), owner: state.user || 'local', rev: 0, _base: 0, derived_from: id,
    created: nowIso(), tags: tagsOf(get(id)), name: `${src.name} (copy)`, origin: { ...(src.origin || {}), forked_from: id, forked_at: nowIso() },
    ...overrides,
  });
  return save(copy);
}

export function stripLocal(e) {
  const out = {};
  for (const [k, v] of Object.entries(e)) if (!k.startsWith('_')) out[k] = v;
  return out;
}

// --- singletons: settings and inventory ----------------------------------------------------
export const DEFAULT_SETTINGS = {
  units: 'us', cooks: 2, prepAhead: true, prepEvening: '19:00', friends: [],
  starter: { enabled: false, ethnicity: [], diet: 'beef', courses: [] },
};

function newest(type) {
  return all(type).sort((a, b) => (b.updated || '').localeCompare(a.updated || ''))[0] || null;
}

export function settings() {
  return newest('settings') || { ...DEFAULT_SETTINGS, type: 'settings', id: null };
}

export async function updateSettings(patch) {
  let s = newest('settings');
  if (!s) s = make('settings', { ...DEFAULT_SETTINGS });
  return save({ ...s, ...patch });
}

export function inventory() {
  return newest('inventory') || { type: 'inventory', id: null, items: [], equipment: [], products: {} };
}

export async function updateInventory(fn) {
  let inv = newest('inventory');
  if (!inv) inv = make('inventory', { items: [], equipment: [], products: {} });
  const next = structuredClone(stripLocal(inv));
  fn(next);
  return save({ ...inv, ...next });
}

// --- derived lookups -------------------------------------------------------------------------
export function recipesAndSets() {
  return [...all('recipe'), ...all('meal'), ...all('batch')];
}

export function tagName(id) {
  return get(id)?.name || '';
}

// --- tags on things you cannot edit ---------------------------------------------------------------
// Catalog (and other people's) entities are read-only, so the user's own tags on them live in a separate
// 'tagging' entity {target, applied:[tag ids]}, the same way notes do.  Effective tags are both sets together.
function taggingsByTarget() {
  if (!taggingIdx) {
    taggingIdx = new Map();
    const me = state.user || 'local';
    for (const t of all('tagging')) if (t.owner === me) taggingIdx.set(t.target, t);
  }
  return taggingIdx;
}

/** The tag ids you have added to ``id`` through a tagging entity. */
export const overlayTags = (id) => taggingsByTarget().get(id)?.applied || [];

/** Every tag on an entity: its own plus the ones you added on top. */
export function tagsOf(e) {
  const mine = overlayTags(e.id);
  if (!mine.length) return e.tags || [];
  return [...new Set([...(e.tags || []), ...mine])];
}

/** Replace your added tags on ``targetId`` (an entity you cannot edit directly). */
export async function setOverlayTags(targetId, applied) {
  const cur = taggingsByTarget().get(targetId);
  if (cur) return applied.length ? save({ ...cur, applied }) : remove(cur.id);
  if (!applied.length) return null;
  return save(make('tagging', { target: targetId, applied }));
}

export function haveRefs() {
  return new Set(inventory().items.filter((i) => i.have !== false && i.ref).map((i) => i.ref));
}

export function equipmentOwned() {
  return new Set(inventory().equipment || []);
}

export function ratingsFor(id) {
  return all('rating').filter((r) => r.target === id);
}

export function notesFor(id) {
  return all('note').filter((n) => n.target === id);
}

export function instancesFor(id) {
  return all('instance').filter((i) => i.of === id || (i.recipes || []).includes(id));
}

/** Entities that mention ``id`` (member of a set, tag, ...) - used to warn before deleting. */
export function referencedBy(id) {
  return [...state.entities.values()].filter((e) => !e.deleted && (e.tags?.includes(id) || e.applied?.includes(id) || e.members?.includes(id)));
}

export function dirtyCount() {
  return [...state.entities.values()].filter((e) => e._dirty && !e.catalog).length;
}

export function isOwn(e) {
  return !e.catalog && (e.owner === 'local' || e.owner === state.user);
}

export { isSet };
