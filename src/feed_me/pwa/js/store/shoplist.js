// Shopping lists in the store (docs/design/derived-plans.md 4): expand the sources of a list into demands, derive the items against a kitchen's supply, and keep the stored
// `shopping_list` record in step with them (refresh, edit, apply to the supply).  A port of feed_me/shoplist.py, held to it by tests/vectors/prepare.json (the lists).  The
// arithmetic is core/shopping.js.

import { Q } from '../core/ratio.js';
import { VID } from '../core/refs.js';
import { resolveThrough } from './reconcile.js';
import { versionOf } from './derive.js';
import { LibraryError } from './drafts.js';
import { loadReference } from './reference.js';

const exact = (v, scale) => Q.of(v).mul(Q.of(scale)).exact();

async function canonical(store, vid, scopes) {
  const c = await resolveThrough(store, vid, scopes);
  return (await store.db.get('versions', c)) ? c : vid;
}

async function kindInfo(store, vid) {
  const row = await store.getVersion(vid), b = row.body;
  const info = { ingredient: vid, lid: row.lid, name: b.name ?? '?', aisle: b.aisle ?? 'other' };
  for (const k of ['staple', 'density', 'grams_per']) if (k in b) info[k] = b[k];
  return info;
}

async function pinVid(store, pin) {
  let vid = pin.vid;
  if (!vid) { const l = await store.getLineage(pin.lid); vid = l && l.heads.length ? l.heads[l.heads.length - 1] : null; }
  return vid && (await store.db.get('versions', vid)) ? vid : null;
}

/** `{demands, skipped}` for a list's sources (`{eid, target: pin, scale?}`): each recipe's initial ingredient foods at the source's scale, a menu's members' at their multiplier times it, plus the menu's own. */
export async function demands(store, sources, scopes) {
  const out = [], skipped = [], kinds = new Map();
  const add = async (body, scale, source) => {
    const foods = [...(body.foods || [])].sort((a, b) => ((a.seq ?? 0) - (b.seq ?? 0)) || (a.pkey < b.pkey ? -1 : a.pkey > b.pkey ? 1 : 0));
    for (const f of foods) {
      if (typeof f.ingredient !== 'string' || !('qty' in f) || f.virtual) continue;
      const canon = VID.test(f.ingredient) ? await canonical(store, f.ingredient, scopes) : null;
      if (canon === null || !(await store.db.get('versions', canon))) { skipped.push({ source, reason: 'an ingredient is not on this device' }); continue; }
      if (!kinds.has(canon)) kinds.set(canon, await kindInfo(store, canon));
      out.push({ ...kinds.get(canon), qty: { v: exact(f.qty.v, scale), u: f.qty.u }, source });
    }
  };
  for (const src of sources) {
    const vid = await pinVid(store, src.target);
    if (vid === null) { skipped.push({ source: src.eid, reason: 'not on this device' }); continue; }
    const view = await store.getVersion(vid);
    if (view.state !== 'ready') { skipped.push({ source: src.eid, reason: 'needs a newer version of the app' }); continue; }
    const scale = src.scale ?? '1', body = view.body;
    if (!['recipe', 'menu'].includes(body.type)) { skipped.push({ source: src.eid, reason: `a ${body.type} has nothing to buy` }); continue; }
    await add(body, scale, src.eid);
    for (const m of [...(body.members || [])].sort((a, b) => (a.mkey < b.mkey ? -1 : 1))) {
      let mvid = m.recipe;
      if (!VID.test(mvid)) { const l = await store.getLineage(mvid); mvid = l && l.heads.length ? l.heads[l.heads.length - 1] : null; }
      const mv = mvid && await store.getVersion(mvid);
      if (!mv || mv.state !== 'ready') { skipped.push({ source: src.eid, reason: `member ${m.mkey} is not on this device` }); continue; }
      await add(mv.body, exact(m.scale ?? '1', scale), src.eid);
    }
  }
  return { demands: out, skipped };
}

/** The kitchen's supply as [{eid, ingredient, qty, ...kind data}] (the canonical ingredient), or [] without a kitchen. */
export async function supplyOf(store, kitchen, scopes) {
  const out = [];
  for (const s of (kitchen && kitchen.supply) || []) {
    const vid = await pinVid(store, s.ingredient);
    if (s.deleted || vid === null) continue;
    out.push({ ...(await kindInfo(store, await canonical(store, vid, scopes))), eid: s.eid, qty: s.qty });
  }
  return out;
}

/** The derivation for a list's sources against a kitchen's supply and a store's aisles: `derive`'s result plus `skipped`. */
export async function deriveList(store, shop, sources, kitchen = null, aisleStore = null) {
  const uid = (await loadReference(store)).uid, scopes = [...(kitchen ? [kitchen.id] : []), uid];
  const { demands: ds, skipped } = await demands(store, sources, scopes);
  return { ...shop.derive(ds, await supplyOf(store, kitchen, scopes), (aisleStore && aisleStore.aisles) || []), skipped };
}

// ---- the stored record -----------------------------------------------------------------------------------------------------------------

const newItem = (env, d) => ({ eid: env.uuid(), stamp: env.stamp(), ingredient: { lid: d.lid, vid: d.ingredient }, qty: d.qty, from: d.from });
const comparable = item => ({ ...item, lid: item.ingredient.lid });

/** A new shopping list for `sources` (`[recipe or menu, scale]`: a lineage or a version), derived and stored.  Returns the record. */
export async function makeList(store, shop, name, sources, { kitchen = null, aisleStore = null } = {}) {
  const env = await store.environment(), R = await loadReference(store);
  const src = [];
  for (const [target, scale] of sources) {
    const vid = await versionOf(store, target), row = await store.db.get('versions', vid), lin = await store.getLineage(row.lid);
    const pin = lin.author !== R.uid ? { lid: row.lid, vid } : { lid: row.lid };
    src.push({ eid: env.uuid(), stamp: env.stamp(), target: pin, ...(scale && scale !== '1' ? { scale } : {}) });
  }
  const rec = { kind: 'record', type: 'shopping_list', id: env.uuid(), owner: R.uid, created: env.now(), stamp: env.stamp(), name, sources: src, ...(kitchen ? { kitchen: kitchen.id } : {}), ...(aisleStore ? { store: aisleStore.id } : {}) };
  const r = await deriveList(store, shop, src, kitchen, aisleStore);
  const items = r.items.map(d => newItem(env, d));
  if (items.length) rec.items = items;
  await store.putRecord(rec);
  return rec;
}

/**
 * What a refresh would change in a stored list ({add, change, gone, same, skipped}); with `apply` it is made: new items added, changed ones rewritten (keeping their eid and
 * checked), gone ones removed (as a tombstone); manual and removed items are left alone.
 */
export async function refreshList(store, shop, rec, { kitchen = null, aisleStore = null, apply = false } = {}) {
  const env = await store.environment();
  const src = (rec.sources || []).filter(s => !s.deleted);
  const fresh = await deriveList(store, shop, src, kitchen, aisleStore);
  const stored = rec.items || [];
  const diff = shop.refresh(stored.map(comparable), fresh.items);
  if (apply) {
    const items = stored.map(i => ({ ...i })), byEid = new Map(items.map(i => [i.eid, i]));
    for (const c of diff.change) Object.assign(byEid.get(c.old.eid), { qty: c.new.qty, from: c.new.from, stamp: env.stamp() });
    for (const g of diff.gone) Object.assign(byEid.get(g.eid), { deleted: true, stamp: env.stamp() });
    items.push(...diff.add.map(d => newItem(env, d)));
    await store.putRecord({ ...rec, items, stamp: env.stamp() });
  }
  return { ...diff, skipped: fresh.skipped };
}

/** Change one item of a stored list.  Editing a derived item makes it manual (refresh will not touch it); removing one keeps a tombstone; `checkedBy` ticks it ('' unticks). */
export async function editItem(store, rec, eid, { qty = null, note = null, remove = false, checkedBy = null } = {}) {
  const env = await store.environment();
  const items = (rec.items || []).map(i => ({ ...i }));
  const it = items.find(i => i.eid === eid);
  if (!it) throw new LibraryError('no such item');
  if (remove) it.deleted = true;
  if (qty !== null) { it.qty = qty; it.manual = true; }
  if (note !== null) { it.note = note; it.manual = true; }
  if (checkedBy !== null) { if (checkedBy) it.checked = { by: checkedBy, at: env.now() }; else delete it.checked; }
  it.stamp = env.stamp();
  const out = { ...rec, items, stamp: env.stamp() };
  await store.putRecord(out);
  return out;
}

/** Done shopping: each checked item (its list amount, or `amounts[eid]`) is added to the kitchen's supply; the list records `applied_at`.  Returns the kitchen. */
export async function applyList(store, shop, rec, kitchen, amounts = {}) {
  const env = await store.environment(), uid = (await loadReference(store)).uid, scopes = [kitchen.id, uid];
  const supply = await supplyOf(store, kitchen, scopes), checked = [];
  for (const i of rec.items || []) {
    if (i.deleted || !i.checked) continue;
    const vid = await pinVid(store, i.ingredient);
    if (vid === null) continue;
    checked.push({ ...(await kindInfo(store, await canonical(store, vid, scopes))), qty: amounts[i.eid] ?? i.qty });
  }
  const updates = shop.applyToSupply(supply, checked), now = env.now();
  const items = (kitchen.supply || []).map(s => ({ ...s }));
  for (const u of updates) {
    if (u.eid !== null) Object.assign(items.find(s => s.eid === u.eid), { qty: u.qty, stamp: env.stamp() });
    else items.push({ eid: env.uuid(), stamp: env.stamp(), ingredient: { lid: (await store.db.get('versions', u.ingredient)).lid, vid: u.ingredient }, qty: u.qty, acquired: now });
  }
  const k = { ...kitchen, supply: items, stamp: env.stamp() };
  await store.putRecord(k);
  await store.putRecord({ ...rec, applied_at: now, stamp: env.stamp() });
  return k;
}

// ---- what the shopping pages do -------------------------------------------------------------------------------------------------------------

/** My shopping lists, newest first. */
export async function listLists(store) {
  const uid = (await loadReference(store)).uid;
  return (await store.db.scan('records', { index: 'type', lower: 'shopping_list', upper: 'shopping_list' })).filter(r => !r.deleted && r.owner === uid).sort((a, b) => (a.created < b.created ? 1 : -1));
}

/** Add a recipe or menu to a list (a pin when it is someone else's), then bring the items up to date.  Returns the record. */
export async function addSource(store, shop, rec, target, scale, opts = {}) {
  const env = await store.environment(), R = await loadReference(store);
  const vid = await versionOf(store, target), row = await store.db.get('versions', vid), lin = await store.getLineage(row.lid);
  const same = (rec.sources || []).find(s => !s.deleted && s.target.lid === row.lid && (s.scale ?? '1') === (scale || '1'));
  if (same) return rec;
  const src = { eid: env.uuid(), stamp: env.stamp(), target: lin.author !== R.uid ? { lid: row.lid, vid } : { lid: row.lid }, ...(scale && scale !== '1' ? { scale } : {}) };
  await store.putRecord({ ...rec, sources: [...(rec.sources || []), src], stamp: env.stamp() });
  await refreshList(store, shop, await store.getRecord(rec.id), { ...opts, apply: true });
  return store.getRecord(rec.id);
}

/** Take a recipe or menu off a list (and what it alone asked for), or change its scale (`scale` null removes it). */
export async function changeSource(store, shop, rec, eid, scale, opts = {}) {
  const env = await store.environment();
  const sources = (rec.sources || []).map(s => (s.eid !== eid ? s : scale === null ? { ...s, deleted: true, stamp: env.stamp() } : { ...s, ...(scale === '1' ? {} : { scale }), stamp: env.stamp() }));
  if (scale === '1') delete sources.find(s => s.eid === eid).scale;
  await store.putRecord({ ...rec, sources, stamp: env.stamp() });
  await refreshList(store, shop, await store.getRecord(rec.id), { ...opts, apply: true });
  return store.getRecord(rec.id);
}

/** An item the person adds by hand: an ingredient and an amount (manual, so a refresh leaves it alone). */
export async function addManual(store, rec, lid, qtyText, note = null) {
  const env = await store.environment();
  const l = await store.getLineage(lid);
  if (!l || !l.heads.length) throw new LibraryError('that is not on this device');
  const { parseQty } = await import('../core/text.js');
  let qty;
  try { qty = parseQty(qtyText); } catch (e) { throw new LibraryError(e.message); }
  const item = { eid: env.uuid(), stamp: env.stamp(), ingredient: { lid, vid: l.heads[l.heads.length - 1] }, qty, manual: true, ...(note ? { note } : {}) };
  const out = { ...rec, items: [...(rec.items || []), item], stamp: env.stamp() };
  await store.putRecord(out);
  return out;
}

/** An empty list (no sources yet), for a kitchen. */
export async function newList(store, shop, name, { kitchen = null } = {}) { return makeList(store, shop, name, [], { kitchen }); }

/** How much of a list is ticked: {done, total} over the items still on it. */
export function progress(rec) { const items = (rec.items || []).filter(i => !i.deleted); return { done: items.filter(i => i.checked).length, total: items.length }; }
