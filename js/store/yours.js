// "Yours": what a person says about a thing without changing it (docs/design/pwa.md 12): tags, ratings and notes.  These are attribute
// records (schema.md 7) owned by me, private, on the lineage so they follow the thing through its revisions.  Removing one writes a
// tombstone, as the backend does; editing writes the same record with a newer stamp.

import { cleanText, toWord } from '../core/text.js';
import { loadReference, whoAmI } from './reference.js';

export const RATING_DIMS = ['enjoyment', 'taste', 'ease', 'repeat'];

async function base(store, attr, lid, value) {
  const uid = await whoAmI(store);
  if (!uid) throw new Error('say who you are first (Start here)');
  const env = await store.environment();
  return { kind: 'record', type: 'attribute', id: env.uuid(), owner: uid, created: env.now(), stamp: env.stamp(), targets: [{ lid }], attr, value, visibility: 'private' };
}

const mineOn = (R, lid, attr) => R.annotations.filter(a => a.attr === attr && a.targets.some(t => t.lid === lid && !('pkey' in t)));

/** Tag a lineage.  Returns the new record's id, or null when it already carries the tag (or the word is empty). */
export async function addTag(store, lid, input) {
  const word = toWord(input);
  if (!word) return null;
  const R = await loadReference(store);
  if (mineOn(R, lid, 'tag').some(a => a.value === word)) return null;
  const rec = await base(store, 'tag', lid, word);
  await store.putRecord(rec);
  return rec.id;
}

/** Remove a tag, rating or note of mine. */
export async function removeAnnotation(store, id) {
  const rec = await store.getRecord(id);
  const uid = await whoAmI(store);
  if (!rec || rec.type !== 'attribute' || rec.owner !== uid || rec.deleted) return false;
  await store.putRecord({ ...rec, deleted: true, stamp: (await store.environment()).stamp() });
  return true;
}

/** Give a lineage a rating on one dimension, 1 to 5; the same score again, or 0, takes it away. */
export async function setRating(store, lid, dim, score) {
  if (!RATING_DIMS.includes(dim) || !Number.isInteger(score) || score < 0 || score > 5) throw new Error('a rating is 1 to 5 on one of ' + RATING_DIMS.join(', '));
  const R = await loadReference(store);
  const have = mineOn(R, lid, 'rating').find(a => a.value.dim === dim);
  if (have && (score === 0 || have.value.score === score)) return removeAnnotation(store, have.id);
  if (score === 0) return false;
  if (have) { await store.putRecord({ ...have, value: { dim, score }, stamp: (await store.environment()).stamp() }); return have.id; }
  const rec = await base(store, 'rating', lid, { dim, score });
  await store.putRecord(rec);
  return rec.id;
}

/** Add a note, or change the text of one of mine (`id`).  Returns its id, or null for empty text. */
export async function saveNote(store, lid, input, id = null) {
  const text = cleanText(input);
  if (!text) return null;
  if (id) {
    const rec = await store.getRecord(id);
    if (!rec || rec.attr !== 'note' || rec.deleted) return null;
    await store.putRecord({ ...rec, value: { ...rec.value, text }, stamp: (await store.environment()).stamp() });
    return id;
  }
  const rec = await base(store, 'note', lid, { text });
  await store.putRecord(rec);
  return rec.id;
}

/** My tags, ratings and notes on a lineage (and on a version of it), for the page. */
export function yoursFor(R, lid, vid) {
  const here = a => a.targets.some(t => !('pkey' in t) && (t.lid === lid || t.vid === vid));
  const mine = attr => R.annotations.filter(a => a.attr === attr && here(a));
  return {
    tags: mine('tag').map(a => ({ id: a.id, word: a.value })).sort((a, b) => (a.word < b.word ? -1 : 1)),
    ratings: Object.fromEntries(mine('rating').map(a => [a.value.dim, { id: a.id, score: a.value.score }])),
    notes: mine('note').map(a => ({ id: a.id, text: a.value.text, at: a.created })).sort((a, b) => (a.at < b.at ? 1 : -1)),
  };
}
