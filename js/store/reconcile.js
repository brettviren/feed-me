// Treating near-identical ingredients (or equipment) from different authors as one (docs/design/identity.md 8).  Versions never change: each user has a
// flat table of `equiv` rows mapping every ingredient and equipment version they hold to a canonical one (itself when alone).  Search, shopping and
// nutrition read through it.  Port of feed_me/reconcile.py `reconcile`, held to it by tests/js/adopt.test.mjs over the fodder's own rows.

import { canonicalBytes } from '../core/canon.js';
import { normalizeName } from '../core/text.js';
import { whoAmI } from './reference.js';

const PROFILES = { ingredient: 'ingredient/1', equipment: 'equipment/1' };
const hex = buf => Array.from(new Uint8Array(buf), b => b.toString(16).padStart(2, '0')).join('');

/** The equivalence key of an ingredient or equipment body: the same normalized name (and, for ingredients, the same declared `animal`). */
export async function ekeyOf(body) {
  if (!PROFILES[body.type]) return null;
  const key = { profile: PROFILES[body.type], name: normalizeName(body.name) };
  if (body.type === 'ingredient' && 'animal' in body) key.animal = body.animal;
  return 'ekey:' + hex(await crypto.subtle.digest('SHA-256', canonicalBytes(key)));
}

/**
 * Give every ingredient and equipment version I hold a row.  Existing rows (especially manual ones) are left alone.  A new version of a lineage that was
 * mapped inherits the mapping if its key is unchanged; if the key changed it stands alone; otherwise it joins the class with the same key, if any.
 * @param {object} store  @param {string[]|null} [vids]  default: every one held
 * @returns {Promise<object[]>} the rows written
 */
export async function reconcile(store, vids = null) {
  const uid = await whoAmI(store);
  if (!uid) return [];
  const env = await store.environment();
  const rows = new Map((await store.db.scan('records', { index: 'type', lower: 'equiv', upper: 'equiv' })).filter(r => r.scope === uid && !r.deleted).map(r => [r.member, r]));
  const bodies = new Map();
  const body = async vid => {
    if (!bodies.has(vid)) { const r = await store.db.get('versions', vid); bodies.set(vid, r ? JSON.parse(r.text) : null); }
    return bodies.get(vid);
  };
  if (!vids) vids = (await Promise.all(Object.keys(PROFILES).map(t => store.db.scan('versions', { index: 'type', lower: t, upper: t })))).flat().map(r => r.vid);
  const keys = new Map();
  for (const [member, r] of [...rows].sort((a, b) => (a[0] < b[0] ? -1 : 1))) {
    const b = await body(member), k = b && await ekeyOf(b);
    if (k && !keys.has(k)) keys.set(k, r.canonical);
  }
  const depth = async (vid, seen = new Set()) => {                 // ancestors, so predecessors are processed before successors
    const b = await body(vid);
    if (!b) return 0;
    let n = 0;
    for (const p of b.prev || []) if (!seen.has(p)) { seen.add(p); n += 1 + await depth(p, seen); }
    return n;
  };
  const ordered = [];
  for (const v of vids) ordered.push([await depth(v), v]);
  ordered.sort((a, b) => a[0] - b[0] || (a[1] < b[1] ? -1 : 1));
  const written = [];
  for (const [, vid] of ordered) {
    const b = await body(vid);
    if (rows.has(vid) || !b) continue;
    const k = await ekeyOf(b);
    if (k === null) continue;
    let canonical = vid, method = 'self', followed = false;
    for (const p of b.prev || []) {
      const pr = rows.get(p);
      if (!pr) continue;
      followed = true;
      const pb = await body(p);
      if (pb && await ekeyOf(pb) === k) { canonical = pr.canonical; method = pr.method === 'manual' ? 'manual' : (canonical !== vid ? 'ekey' : 'self'); }
      break;                                                       // (a changed key stands alone, for review)
    }
    if (!followed && keys.has(k)) { canonical = keys.get(k); method = 'ekey'; }
    const row = { kind: 'record', type: 'equiv', owner: uid, stamp: env.stamp(), scope: uid, member: vid, canonical, method, profile: PROFILES[b.type], decided: env.now() };
    await store.putRecord(row);
    rows.set(vid, row);
    if (!keys.has(k)) keys.set(k, canonical);
    written.push(row);
  }
  return written;
}

/** The canonical version of `vid` in the first of `scopes` (a kitchen's ID, then the person's) that has a row for it: itself if none does (reconcile.py `resolve_through`). */
export async function resolveThrough(store, vid, scopes) {
  const rows = (await store.db.scan('records', { index: 'type', lower: 'equiv', upper: 'equiv' })).filter(r => !r.deleted && r.member === vid);
  for (const scope of scopes) { const r = rows.find(x => x.scope === scope); if (r) return r.canonical; }
  return vid;
}
