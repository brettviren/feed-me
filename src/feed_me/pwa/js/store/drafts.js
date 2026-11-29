// Working copies and finalizing, over the store: start a thing, keep editing it, make versions from it (docs/design/identity.md 5.5, library.md 3).  A port of
// feed_me/library.py (create, draft, save, discard, revise) and feed_me/finalize.py (the plan, then the commit), held to them by tests/vectors/finalize.json.
//
// Finalizing is a plan, then a commit: `planFinalize` is pure and says what versions would be made (or what is wrong) in the words the checker shows; `finalize` makes exactly
// those.  The working copy stays, floating on its references, and its `base` moves to the new version.  It is idempotent: finalizing an unchanged copy makes nothing.

import { Draft, DraftError } from '../core/draft.js';
import { mapRefs, refSlots, UUID, VID } from '../core/refs.js';
import { vidOf } from '../core/canon.js';
import { slugName } from '../core/text.js';
import { loadReference, whoAmI } from './reference.js';
import { entriesFor } from './catalogs.js';
import { reconcile } from './reconcile.js';

export class LibraryError extends Error {}
export const ENTITY_TYPES = ['ingredient', 'equipment', 'recipe', 'menu', 'dish', 'meal'];
const ROLE_TYPES = { ingredient: ['ingredient'], equipment: ['equipment'], recipe: ['recipe'], graph: ['recipe', 'menu'] };

async function me(store) {
  const uid = await whoAmI(store);
  if (!uid) throw new LibraryError('say who you are first (Start here)');
  return uid;
}

/** Everything about a lineage the editor needs: its type, author and heads, from its versions or, for one never finalized, its working copy. */
export async function lineageInfo(store, lid) {
  const row = await store.getLineage(lid);
  if (row) return { lid, type: row.type, author: row.author, heads: row.heads, name: row.name };
  const d = await store.db.get('drafts', lid);
  return d ? { lid, type: d.body.type, author: d.body.author, heads: [], name: d.body.name } : null;
}

/** A display name for a lineage: the working copy's name, else the head's. */
export async function nameOf(store, lid) {
  const d = await store.db.get('drafts', lid);
  if (d) return d.body.name ?? null;
  const info = await store.getLineage(lid);
  return info ? info.name : null;
}

/** Every part key the lineage has ever used in a finalized version (identity 5.6: never reused). */
export async function usedKeys(store, lid) {
  const keys = new Set();
  for (const r of await store.db.scan('versions', { index: 'lid', lower: lid, upper: lid })) {
    const b = JSON.parse(r.text);
    for (const f of b.foods || []) keys.add(f.pkey);
    for (const s of b.steps || []) { keys.add(s.pkey); for (const a of s.equipment || []) keys.add(a.akey); }
    for (const m of b.members || []) keys.add(m.mkey);
  }
  return keys;
}

/** The first (alphabetical) slug bound to a lineage, e.g. `recipe:apple-pie`, or null. */
export async function slugOf(store, lid) { return (await loadReference(store)).lidSlugs.get(lid) || null; }

/** `type:base`, or `type:base-2`... if that is taken in my namespace. */
export async function uniqueSlug(store, type, base) {
  const taken = (await loadReference(store)).slugs, stem = slugName(base);
  let name = `${type}:${stem}`, n = 1;
  while (taken.has(name)) name = `${type}:${stem}-${++n}`;
  return name;
}

async function slugRow(store, name, lid, deleted = false) {
  const env = await store.environment(), uid = await me(store);
  return { kind: 'record', type: 'slug', owner: uid, stamp: env.stamp(), namespace: uid, name, lid, ...(deleted ? { deleted: true } : {}) };
}

/** Bind a name in my namespace to a lineage. */
export async function putSlug(store, name, lid) { await store.putRecord(await slugRow(store, name, lid)); }

/** Make a draft of a stored working copy for editing; null when there is none.  `schemas` brings the sort rules. */
export async function loadDraft(store, lid, schemas) {
  const line = await store.db.get('drafts', lid);
  if (!line) return null;
  const env = await store.environment();
  return new Draft(structuredClone(line.body), { keygen: env.key, usedKeys: await usedKeys(store, lid), base: line.base ?? null, normalize: schemas.normalize });
}

/** Store a draft (replacing the previous working copy of its lineage). */
export async function saveDraft(store, d, { base } = {}) {
  const uid = await me(store);
  if (d.body.author !== uid) throw new LibraryError('only the author can keep a working copy of a lineage');
  if (base !== undefined) d.base = base;
  const env = await store.environment();
  const line = { kind: 'draft', lid: d.lid, stamp: env.stamp(), body: d.snapshot(), ...(d.base ? { base: d.base } : {}) };
  const sum = await store.ingest([line], { reason: 'own' });
  if (sum.rejected.length) throw new LibraryError(`the working copy was not kept: ${sum.rejected[0].why}`);
  store.revision++;
}

/** Start a new lineage with an empty draft, and give it a name in my namespace.  `fields` are the descriptive fields to set. */
export async function createDraft(store, type, name, schemas, { slug = null, fields = {} } = {}) {
  if (!ENTITY_TYPES.includes(type)) throw new LibraryError(`unknown entity type '${type}'`);
  const uid = await me(store), env = await store.environment(), lid = env.uuid();
  const d = Draft.create(type, name, uid, lid, { keygen: env.key, normalize: schemas.normalize }, fields);
  await saveDraft(store, d);
  await store.putRecord(await slugRow(store, slug ? `${type}:${slug}` : await uniqueSlug(store, type, name), lid));
  return d;
}

/**
 * The working copy of one of my lineages; if there is none, start one from a version (the head, or `base`).  A lineage with several heads needs `base` to say
 * which to continue from (finalize with `merge` to join them).
 */
export async function reviseDraft(store, lid, schemas, { base = null } = {}) {
  const uid = await me(store), info = await lineageInfo(store, lid);
  if (!info) throw new LibraryError(`unknown lineage ${lid}`);
  if (info.author !== uid) throw new LibraryError('that belongs to someone else; fork it instead');
  const have = await loadDraft(store, lid, schemas);
  if (have && base === null) return have;
  if (base === null) {
    if (info.heads.length > 1) throw new LibraryError(`this has ${info.heads.length} heads; choose one to continue from`);
    if (!info.heads.length) throw new LibraryError('there is no version to revise');
    base = info.heads[0];
  }
  const row = await store.db.get('versions', base);
  if (!row || row.lid !== lid) throw new LibraryError(`${base} is not a version of this`);
  const body = JSON.parse(row.text);
  if (body.schema > schemas.current) throw new LibraryError(`generation ${body.schema} is newer than this software understands`);
  delete body.prev;
  const env = await store.environment();
  const d = new Draft(body, { keygen: env.key, usedKeys: await usedKeys(store, lid), base, normalize: schemas.normalize });
  await saveDraft(store, d);
  return d;
}

/** Throw the working copy away.  Finalized versions stay; a lineage that never had one disappears with its names. */
export async function discardDraft(store, lid) {
  await store.deleteDraft(lid);
  if (!(await store.getLineage(lid))) {
    const R = await loadReference(store);
    for (const [name, l] of R.slugs) if (l === lid) await store.putRecord(await slugRow(store, name, lid, true));
  }
}

/** My working copies: [{lid, type, name, base, slug}]. */
export async function listDrafts(store) {
  const R = await loadReference(store), out = [];
  for (const d of await store.db.scan('drafts')) out.push({ lid: d.lid, type: d.body.type, name: d.body.name, base: d.base ?? null, schema: d.body.schema, slug: R.lidSlugs.get(d.lid) || null, author: d.body.author });
  return out.filter(d => d.author === R.uid);
}

/**
 * A new lineage of mine that starts as a copy of a version (mine or someone else's) and cites it in `from`.  The original is untouched; references inside the copy stay
 * pinned to the exact versions the original used (feed_me/derive.py `fork`).
 */
export async function forkDraft(store, vid, schemas, { name = null, slug = null } = {}) {
  const uid = await me(store), row = await store.db.get('versions', vid);
  if (!row) throw new LibraryError('that version is not on this device');
  const body = JSON.parse(row.text);
  if (body.schema > schemas.current) throw new LibraryError(`generation ${body.schema} is newer than this software understands; it cannot be forked`);
  const env = await store.environment();
  delete body.prev;
  Object.assign(body, { lid: env.uuid(), author: uid, from: [vid] });
  if (name) body.name = name;
  const d = new Draft(body, { keygen: env.key, normalize: schemas.normalize });
  await saveDraft(store, d);
  await store.putRecord(await slugRow(store, slug ? `${body.type}:${slug}` : await uniqueSlug(store, body.type, body.name), body.lid));
  return d;
}

// ---- finalizing -------------------------------------------------------------------------------------------------------------------------

/** The final body for a draft: every lineage reference replaced by its pinned version, `prev` set, collections sorted.  Throws on an unresolved reference or a lineage with no pin. */
export function pinBody(draftBody, pins, prev, schemas) {
  const body = mapRefs(draftBody, (_role, ref) => {
    if (ref && typeof ref === 'object') throw new LibraryError(`unresolved reference '${ref.unresolved}'`);
    if (UUID.test(ref)) { if (!(ref in pins)) throw new LibraryError(`no pin for ${ref}`); return pins[ref]; }
    return ref;
  });
  body.prev = [...prev];
  return schemas.normalize(body);
}

class Planner {
  constructor(store, schemas, uid, choices, merge) {
    this.store = store; this.schemas = schemas; this.uid = uid; this.choices = choices || {}; this.merge = merge;
    this.plan = { root: '', items: [], problems: [] };
    this.done = new Map(); this.stack = [];
  }
  problem(msg) { this.plan.problems.push(msg); }

  /** The version of someone else's lineage that a draft of mine should pin. */
  async pinForOther(lid, name) {
    const pins = (await entriesFor(this.store, lid)).filter(e => e.pin).map(e => e.pin);
    if (pins.length) return pins[pins.length - 1];
    const heads = (await this.store.getLineage(lid))?.heads || [];
    if (heads.length === 1) return heads[0];
    this.problem(!heads.length ? `${name}: no version of ${lid} to pin` : `${name}: ${lid} has several heads and no catalog pin`);
    return null;
  }

  async visit(lid, asDep = false) {
    if (this.done.has(lid)) return this.done.get(lid);
    if (this.stack.includes(lid)) { this.problem(`dependency cycle through ${lid}`); return null; }
    const info = await lineageInfo(this.store, lid);
    if (!info) { this.problem(`unknown lineage ${lid}`); this.done.set(lid, null); return null; }
    const name = await nameOf(this.store, lid);
    if (info.author !== this.uid) {
      const vid = await this.pinForOther(lid, name || lid);
      const item = { lid, type: info.type, name, action: 'unchanged', vid, base: null, prev: [], reason: "someone else's lineage", body: null, own: false };
      this.done.set(lid, vid ? item : null);
      if (vid) this.plan.items.push(item);
      return this.done.get(lid);
    }
    this.stack.push(lid);
    let item;
    try { item = await this.own(lid, info, name, asDep); } finally { this.stack.pop(); }
    this.done.set(lid, item);
    if (item) this.plan.items.push(item);
    return item;
  }

  async own(lid, info, name, asDep) {
    const { store, schemas } = this, heads = info.heads;
    const d = await loadDraft(store, lid, schemas);
    const unchanged = (vid, reason, extra = {}) => ({ lid, type: info.type, name, action: 'unchanged', vid, base: null, prev: [], reason, body: null, own: true, ...extra });
    if (d === null || (asDep && this.choices[lid] === 'head')) {
      if (heads.length === 1) return unchanged(heads[0], d === null ? 'no changes' : 'pinned to its last version');
      this.problem(`${name || lid}: ` + (heads.length ? 'has diverged heads; merge them first' : 'has never been finalized'));
      return null;
    }
    const body = d.snapshot();
    if (!(await slugOf(store, lid))) this.problem(`${name || lid}: needs a slug before it can be finalized`);
    const pins = {};
    for (const { container, key, role } of refSlots(body)) {
      const ref = container[key];
      const where = `${name || lid}: ${key} of ${container.pkey || container.mkey || 'the body'}`;
      if (ref && typeof ref === 'object') this.problem(`${where} is unresolved ('${ref.unresolved}')`);
      else if (VID.test(ref)) {
        const row = await store.db.get('versions', ref);
        if (!row) this.problem(`${where} pins ${ref.slice(0, 19)}…, a version this library does not hold`);
        else await this.checkType(where, row.lid, role);
      } else if (UUID.test(ref)) {
        const child = await this.visit(ref, true);
        if (child !== null) { await this.checkType(where, ref, role); pins[ref] = child.vid; }
      } else this.problem(`${where} is not a reference`);
    }
    if ((info.type === 'dish' || info.type === 'meal') && 'of' in body) {
      const ofLid = UUID.test(body.of) ? body.of : (await store.db.get('versions', body.of))?.lid;
      if (ofLid && ofLid !== body.of_lid) this.problem(`${name || lid}: of_lid does not match the lineage of 'of'`);
    }
    const base = d.base && await store.db.get('versions', d.base) ? d.base : null;
    const prev = (this.merge && lid === this.plan.root) ? [...heads].sort() : (base ? [base] : []);
    if (this.plan.problems.length) return { lid, type: info.type, name, action: 'unchanged', vid: null, base, prev, reason: 'blocked by problems', body: null, own: true };
    let final;
    try {
      if (base) {                                   // unchanged means: the same content as the version it grew from, with that version's own prev
        const baseBody = JSON.parse((await store.db.get('versions', base)).text);
        const same = pinBody(body, pins, baseBody.prev || [], schemas);
        if (await vidOf(same) === base && prev.length <= 1) return { lid, type: info.type, name, action: 'unchanged', vid: base, base, prev: [], reason: 'no changes', body: null, own: true };
      }
      final = pinBody(body, pins, prev, schemas);
    } catch (e) {
      if (e instanceof LibraryError) { this.problem(`${name || lid}: ${e.message}`); return null; }
      throw e;
    }
    for (const p of schemas.validateBody(final, 'final')) this.problem(`${name || lid}: L${p.level} ${p.path || '/'}: ${p.message}`);
    const vid = await vidOf(final);
    if (await store.db.get('versions', vid)) return { lid, type: info.type, name, action: 'unchanged', vid, base, prev, reason: 'this content is already a version', body: null, own: true };
    const action = base || heads.length ? 'revise' : 'new';
    let why = (action === 'new' ? 'first version' : 'changed') + (prev.length > 1 ? ' (merging heads)' : '');
    if (asDep) why += '; finalized because something that depends on it is being finalized';
    return { lid, type: info.type, name, action, vid, base, prev, reason: why, body: final, own: true };
  }

  async checkType(where, depLid, role) {
    const t = await lineageInfo(this.store, depLid);
    if (t && !ROLE_TYPES[role].includes(t.type)) this.problem(`${where} must be a ${ROLE_TYPES[role].join(' or ')}, not a ${t.type}`);
  }
}

/** What finalizing `lid` would do: `{root, items, problems}`; items are dependencies first, the root last.  `choices` maps a dependency's lineage to "head" to pin its last
 *  version instead of finalizing its changes; `merge` makes the new version list every current head of `lid` in `prev`. */
export async function planFinalize(store, lid, schemas, { choices = null, merge = false } = {}) {
  const uid = await me(store), p = new Planner(store, schemas, uid, choices, merge);
  p.plan.root = lid;
  await p.visit(lid);
  return p.plan;
}

export const planCreates = plan => plan.items.filter(i => i.action !== 'unchanged');

/** Finalize `lid` and whatever it depends on that has changes.  Throws a LibraryError listing the problems if the plan has any.  Returns `{plan, versions}`. */
export async function finalize(store, lid, schemas, opts = {}) {
  const plan = opts.plan || await planFinalize(store, lid, schemas, opts);
  if (plan.problems.length) throw new LibraryError('cannot finalize: ' + plan.problems.join('; '));
  const env = await store.environment(), made = [];
  for (const item of planCreates(plan)) {
    const slug = await slugOf(store, item.lid);
    const line = { kind: 'version', id: item.vid, body: item.body, env: { finalized_at: env.now(), device: env.device, ...(slug ? { slug } : {}) } };
    const sum = await store.ingest([line], { reason: 'own' });
    if (sum.rejected.length) throw new LibraryError(`the plan and the finalized version disagree: ${sum.rejected[0].why}`);
    made.push(item.vid);
  }
  for (const item of plan.items) {                 // a working copy whose content is now a version grew from that version
    if (item.own && item.vid && (item.body !== null || item.reason === 'this content is already a version')) {
      const d = await loadDraft(store, item.lid, schemas);
      if (d !== null && d.base !== item.vid) await saveDraft(store, d, { base: item.vid });
    }
  }
  if (made.length) await reconcile(store, made);
  return { plan, versions: made };
}

export { DraftError };

// ---- what the editor picks from ----------------------------------------------------------------------------------------------------------

/** The things of one type a reference can point at, by name: [{lid, name, mine}].  Lineages I hold, and my own working copies of ones never finalized. */
export async function kindsOf(store, type) {
  const uid = await me(store), out = new Map();
  for (const l of await store.db.scan('lineages', { index: 'type', lower: type, upper: type })) out.set(l.lid, { lid: l.lid, name: l.name, mine: l.author === uid });
  for (const d of await store.db.scan('drafts')) if (d.body.type === type && d.body.author === uid) out.set(d.lid, { lid: d.lid, name: d.body.name, mine: true });
  return [...out.values()].sort((a, b) => a.name.toLowerCase().localeCompare(b.name.toLowerCase()) || (a.lid < b.lid ? -1 : 1));
}

/** The names of what a body's references point at: `Map<reference, name>` (a lineage ID, a version ID, or the text of an unresolved reference). */
export async function refNames(store, body) {
  const out = new Map();
  for (const { container, key } of refSlots(body)) {
    const ref = container[key];
    if (ref && typeof ref === 'object') out.set(JSON.stringify(ref), `${ref.unresolved} (not found)`);
    else if (UUID.test(ref)) out.set(ref, (await nameOf(store, ref)) || '(not on this device)');
    else if (VID.test(ref)) { const r = await store.db.get('versions', ref); out.set(ref, r ? r.name : '(not on this device)'); }
  }
  return out;
}
