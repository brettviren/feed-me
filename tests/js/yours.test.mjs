// Writing my own records: who I am, tags, ratings and notes, and that search sees them at once.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { openMemory } from '../../src/feed_me/pwa/js/store/memory.js';
import { SCHEMA } from '../../src/feed_me/pwa/js/store/layout.js';
import { Store } from '../../src/feed_me/pwa/js/store/store.js';
import { whoAmI } from '../../src/feed_me/pwa/js/store/reference.js';
import { addTag, removeAnnotation, setRating, saveNote } from '../../src/feed_me/pwa/js/store/yours.js';
import { itemView } from '../../src/feed_me/pwa/js/store/views.js';
import { search } from '../../src/feed_me/pwa/js/store/search.js';
import { testEnv, makeEnv } from '../../src/feed_me/pwa/js/core/env.js';
import { cleanText, toWord } from '../../src/feed_me/pwa/js/core/text.js';

const TESTS = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');
const lines = f => fs.readFileSync(path.join(TESTS, f), 'utf8').split('\n').filter(Boolean).map(l => JSON.parse(l));
async function ann() {
  const s = new Store(await openMemory(SCHEMA));
  s.testEnv = testEnv();
  await s.ingest(lines('fodder/data/ann.jsonl'));
  return s;
}
const pie = async s => (await s.db.scan('lineages', { index: 'type', lower: 'recipe', upper: 'recipe' })).find(l => l.name === 'Apple pie').lid;

test('start here: a person is made once, owns the device, and is who the library belongs to', async () => {
  const s = new Store(await openMemory(SCHEMA)); s.testEnv = testEnv();
  assert.equal(await whoAmI(s), null);
  const u = await s.createUser('cook', 'A Cook');
  assert.equal(u.owner, u.id); assert.equal(u.handle, 'cook'); assert.match(u.stamp, /^2026-01-01T00:0\d:00Z-0001-dev00000$/);
  assert.equal(await whoAmI(s), u.id);
  assert.equal((await s.users()).length, 1);
});

test('stamps order changes, and an environment names its device', () => {
  const env = testEnv();
  const a = env.stamp(), b = env.stamp();
  assert.ok(a < b);
  const real = makeEnv({ device: 'abcdef12-0000-4000-8000-000000000000' });
  assert.match(real.stamp(), /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ-0001-abcdef12$/);
  assert.match(real.uuid(), /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
});

test('what a person types becomes a tag or text the schema accepts', () => {
  assert.equal(toWord('  Quick Dinner! '), 'quick-dinner'); assert.equal(toWord('Crème brûlée'), 'creme-brulee'); assert.equal(toWord('---'), ''); assert.equal(toWord('_x'), 'x');
  assert.equal(cleanText('  two \r\nlines  \n\n'), 'two\nlines'); assert.equal(cleanText(' \n '), '');
});

test('tags: added once, shown on the page, found by search at once, removed again', async () => {
  const s = await ann(), lid = await pie(s);
  assert.equal((await search(s, 'tag:weeknight')).total, 0);
  const id = await addTag(s, lid, 'Weeknight');
  assert.ok(id);
  assert.equal(await addTag(s, lid, 'weeknight'), null);                      // already there
  assert.equal(await addTag(s, lid, '!!!'), null);                            // nothing left of it
  assert.deepEqual((await itemView(s, 'recipe', lid)).yours.tags.map(t => t.word), ['favorite', 'weeknight']);   // the fodder already tags it favorite
  assert.equal((await search(s, 'tag:weeknight')).total, 1);
  assert.equal((await search(s, '-tag:weeknight')).total, (await search(s, '')).total - 1);
  assert.equal(await removeAnnotation(s, id), true);
  assert.equal(await removeAnnotation(s, id), false);
  assert.equal((await search(s, 'tag:weeknight')).total, 0);
  assert.deepEqual((await itemView(s, 'recipe', lid)).yours.tags.map(t => t.word), ['favorite']);
});

test('ratings: one per dimension, changed in place, the same score again takes it away', async () => {
  const s = await ann(), lid = await pie(s);
  await setRating(s, lid, 'taste', 4);
  await setRating(s, lid, 'taste', 5);
  await setRating(s, lid, 'ease', 2);
  let y = (await itemView(s, 'recipe', lid)).yours;
  assert.equal(y.ratings.taste.score, 5); assert.equal(y.ratings.ease.score, 2);
  assert.equal((await s.db.scan('records', { index: 'type', lower: 'attribute', upper: 'attribute' })).filter(a => a.attr === 'rating' && !a.deleted && a.targets[0].lid === lid).length, 3);   // the fodder's enjoyment rating is the third
  await setRating(s, lid, 'taste', 5);
  y = (await itemView(s, 'recipe', lid)).yours;
  assert.equal(y.ratings.taste, undefined); assert.equal(y.ratings.ease.score, 2);
  await assert.rejects(setRating(s, lid, 'flavor', 3)); await assert.rejects(setRating(s, lid, 'taste', 6));
});

test('notes: added, edited, newest first, removed; empty text makes none', async () => {
  const s = await ann(), lid = await pie(s);
  assert.equal(await saveNote(s, lid, '   '), null);
  const a = await saveNote(s, lid, 'Less sugar next time  ');
  const b = await saveNote(s, lid, 'Use Granny Smith');
  await saveNote(s, lid, 'Use Granny Smith and Braeburn', b);
  let y = (await itemView(s, 'recipe', lid)).yours;
  assert.deepEqual(y.notes.map(n => n.text), ['Use Granny Smith and Braeburn', 'Less sugar next time']);
  await removeAnnotation(s, a);
  assert.equal((await itemView(s, 'recipe', lid)).yours.notes.length, 1);
});

test('without an owner nothing is written', async () => {
  const s = new Store(await openMemory(SCHEMA)); s.testEnv = testEnv();
  await assert.rejects(addTag(s, 'some-lid', 'x'), /who you are/);
});

test('my records are mine alone: they carry my id as owner, are private, and sit on the lineage', async () => {
  const s = await ann(), lid = await pie(s), uid = await whoAmI(s);
  const id = await addTag(s, lid, 'x');
  const r = await s.getRecord(id);
  assert.deepEqual([r.owner, r.visibility, r.targets, r.attr, r.value], [uid, 'private', [{ lid }], 'tag', 'x']);
});
