// My kitchens as the planner and the shopping list read them (docs/design/kitchens.md 5, derived-plans.md 3.3 and 4): the cooks, the equipment each with its own count and
// capacity, and the supply.  Every edit writes the record again with a newer stamp and item stamps, as the library does; who may edit what in a shared kitchen is the backend's merge.

import { ensureKitchen } from './sessions.js';
import { whoAmI } from './reference.js';

export class KitchenError extends Error {}

const live = items => (items || []).filter(i => !i.deleted);
const fail = m => { throw new KitchenError(m); };

/** My kitchens (the ones I own or am an active member of), by name; made "Home" when there is none. */
export async function listKitchens(store) {
  const uid = await whoAmI(store);
  if (!uid) fail('say who you are first (Start here)');
  await ensureKitchen(store);
  const now = (await store.environment()).now();
  return (await store.db.scan('records', { index: 'type', lower: 'kitchen', upper: 'kitchen' }))
    .filter(k => !k.deleted && (k.members || []).some(m => m.uid === uid && !m.deleted && (m.until === undefined || m.until > now)))
    .sort((a, b) => (a.name.toLowerCase() < b.name.toLowerCase() ? -1 : 1));
}

export async function getKitchen(store, id) { const k = await store.getRecord(id); return k && k.type === 'kitchen' && !k.deleted ? k : null; }

/** A new kitchen of mine with me as its owner. */
export async function newKitchen(store, name) {
  const uid = await whoAmI(store), env = await store.environment(), n = String(name).trim();
  if (!uid) fail('say who you are first (Start here)');
  if (!n) fail('a kitchen needs a name');
  if ((await listKitchens(store)).some(k => k.name === n)) fail(`there is already a kitchen named ${n}`);
  const rec = { kind: 'record', type: 'kitchen', id: env.uuid(), owner: uid, created: env.now(), stamp: env.stamp(), name: n, members: [{ eid: env.uuid(), stamp: env.stamp(), uid, role: 'owner' }] };
  await store.putRecord(rec);
  return rec;
}

async function edit(store, id, fn) {
  const rec = await getKitchen(store, id);
  if (!rec) fail('no such kitchen');
  const env = await store.environment();
  const out = { ...rec, equipment: (rec.equipment || []).map(i => ({ ...i })), supply: (rec.supply || []).map(i => ({ ...i })) };
  const result = await fn(out, env);
  if (!out.equipment.length) delete out.equipment;
  if (!out.supply.length) delete out.supply;
  out.stamp = env.stamp();
  await store.putRecord(out);
  return result ?? out;
}

const headVid = async (store, lid) => { const l = await store.getLineage(lid); if (!l || !l.heads.length) fail('that is not on this device'); return l.heads[l.heads.length - 1]; };

export const rename = (store, id, name) => edit(store, id, rec => { const n = String(name).trim(); if (!n) fail('a kitchen needs a name'); rec.name = n; });

/** How many people cook at once (empty: the number of owners and cooks). */
export const setCooks = (store, id, text) => edit(store, id, rec => {
  const t = String(text).trim();
  if (!t) delete rec.cooks;
  else if (/^[1-9][0-9]*$/.test(t)) rec.cooks = parseInt(t, 10);
  else fail('cooks is a whole number, 1 or more');
});

/** Add equipment: `lid` of an equipment kind, how many of it, and what one holds (empty: what the kind says). */
export const addEquipment = (store, id, lid, count = 1, capacity = null) => edit(store, id, async (rec, env) => {
  const item = { eid: env.uuid(), stamp: env.stamp(), equipment: { lid, vid: await headVid(store, lid) } };
  Object.assign(item, intField('count', count, 1), intField('capacity', capacity, null));
  rec.equipment.push(item);
});

function intField(name, v, dflt) {
  if (v === null || v === undefined || String(v).trim() === '') return {};
  if (!/^[1-9][0-9]*$/.test(String(v).trim())) fail(`${name} is a whole number, 1 or more`);
  const n = parseInt(String(v).trim(), 10);
  return n === dflt ? {} : { [name]: n };
}

/** Change an equipment item's count or capacity ('' removes the capacity: the kind's own is used again). */
export const setEquipment = (store, id, eid, { count, capacity } = {}) => edit(store, id, (rec, env) => {
  const it = live(rec.equipment).find(i => i.eid === eid);
  if (!it) fail('no such item');
  if (count !== undefined) { delete it.count; Object.assign(it, intField('count', count, 1)); }
  if (capacity !== undefined) { delete it.capacity; Object.assign(it, intField('capacity', capacity, null)); }
  it.stamp = env.stamp();
});

export const removeEquipment = (store, id, eid) => edit(store, id, (rec, env) => { const it = rec.equipment.find(i => i.eid === eid); if (!it) fail('no such item'); it.deleted = true; it.stamp = env.stamp(); });

/** Add something to the supply: an ingredient and an amount like `500 g`. */
export const addSupply = (store, id, lid, qty) => edit(store, id, async (rec, env) => {
  const q = parseAmount(qty);
  rec.supply.push({ eid: env.uuid(), stamp: env.stamp(), ingredient: { lid, vid: await headVid(store, lid) }, qty: q, acquired: env.now() });
});

export const setSupply = (store, id, eid, qty) => edit(store, id, (rec, env) => {
  const it = live(rec.supply).find(i => i.eid === eid);
  if (!it) fail('no such item');
  it.qty = parseAmount(qty); it.stamp = env.stamp();
});

export const removeSupply = (store, id, eid) => edit(store, id, (rec, env) => { const it = rec.supply.find(i => i.eid === eid); if (!it) fail('no such item'); it.deleted = true; it.stamp = env.stamp(); });

import { parseQty, TextError } from '../core/text.js';
function parseAmount(text) {
  try { return parseQty(String(text)); } catch (e) { if (e instanceof TextError) fail(e.message); throw e; }
}
