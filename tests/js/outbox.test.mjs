// What is waiting to be sent, and what happens when a reason for holding something ends.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { openMemory } from '../../src/feed_me/pwa/js/store/memory.js';
import { SCHEMA, GENERATION } from '../../src/feed_me/pwa/js/store/layout.js';
import { Store } from '../../src/feed_me/pwa/js/store/store.js';
import { pending, lineFor, done, seedAll, count } from '../../src/feed_me/pwa/js/store/outbox.js';
import { search } from '../../src/feed_me/pwa/js/store/search.js';
import { testEnv } from '../../src/feed_me/pwa/js/core/env.js';
import { vidOf } from '../../src/feed_me/pwa/js/core/canon.js';

const TESTS = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');
const lines = f => fs.readFileSync(path.join(TESTS, f), 'utf8').split('\n').filter(Boolean).map(l => JSON.parse(l));
const fresh = async () => { const s = new Store(await openMemory(SCHEMA)); s.testEnv = testEnv(); return s; };
const U = n => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`;
const recipe = async (lid, name, prev = [], extra = {}) => { const body = { type: 'recipe', schema: GENERATION, lid: U(lid), author: U(1), name, prev, ...extra }; return { kind: 'version', id: await vidOf(body), body }; };

test('what I load or make is queued; what the backend gives me, or what I only look at, is not', async () => {
  const s = await fresh();
  await s.ingest(lines('fodder/data/ann.jsonl'));
  const mine = await pending(s);
  assert.ok(mine.length > 20);
  assert.deepEqual([...new Set(mine.map(e => e.sub))], ['own']);
  assert.deepEqual([...new Set(mine.map(e => e.kind))].sort(), ['draft', 'record', 'version']);
  const t = await fresh();
  await t.ingest(lines('fodder/data/ann.jsonl'), { reason: 'own', enqueue: false });
  assert.equal(await count(t), 0, 'pulled from the backend: already there');
  const u = await fresh();
  await u.ingest(lines('fodder/data/ann.jsonl'), { reason: 'viewed' });
  assert.equal(await count(u), 0, 'only looked at: not mine to send');
});

test('the order to send: images, versions, drafts, records; and a thing changed twice is one row', async () => {
  const s = await fresh();
  await s.ingest(lines('corpus/g1/world.jsonl'));
  const kinds = (await pending(s)).map(e => e.kind);
  const order = ['blob', 'version', 'draft', 'record'];
  assert.deepEqual(kinds, [...kinds].sort((a, b) => order.indexOf(a) - order.indexOf(b)));
  await s.createUser('cook');
  const rec = (await s.users())[0];
  await s.putRecord({ ...rec, stamp: 'z1' }); await s.putRecord({ ...rec, stamp: 'z2' });
  assert.equal((await pending(s)).filter(e => e.key === rec.id).length, 1);
  assert.equal((await s.getRecord(rec.id)).stamp, 'z2');
});

test('the line for an entry is the line as it should be sent, and a thing that has gone is null', async () => {
  const s = await fresh();
  const v = await recipe(10, 'Tart');
  await s.ingest([v]);
  const [e] = await pending(s);
  assert.deepEqual(await lineFor(s, e), v);
  const all = lines('corpus/g1/world.jsonl');
  const s2 = await fresh();
  await s2.ingest(all);
  const rec = (await pending(s2)).find(x => x.kind === 'record');
  const line = await lineFor(s2, rec);
  assert.equal(line.rk, undefined); assert.equal(line.kind, 'record');
  assert.equal(await lineFor(s2, { kind: 'record', key: 'nothing' }), null);
  const blob = (await pending(s2)).find(x => x.kind === 'blob');
  assert.equal((await lineFor(s2, blob)).data, all.find(l => l.kind === 'blob').data, 'bytes go back as base64');
  await done(s2, [rec]);
  assert.ok(!(await pending(s2)).some(x => x.key === rec.key));
});

test('a record that belongs to another member of a kitchen goes in that kitchen’s stream', async () => {
  const s = await fresh();
  await s.createUser('me');
  const me = (await s.users())[0].id;
  await s.putRecord({ kind: 'record', type: 'shopping_list', id: U(50), owner: U(77), kitchen: U(60), created: 'x', stamp: 's', name: 'Groceries' });
  await s.putRecord({ kind: 'record', type: 'shopping_list', id: U(51), owner: me, kitchen: U(60), created: 'x', stamp: 's', name: 'Mine' });
  const bySub = Object.fromEntries((await pending(s)).filter(e => [U(50), U(51)].includes(e.key)).map(e => [e.key, e.sub]));
  assert.deepEqual(bySub, { [U(50)]: `kitchen:${U(60)}`, [U(51)]: 'own' });
});

test('linking queues everything that is mine, so the first sync sends a library made stand-alone', async () => {
  const s = await fresh();
  await s.ingest(lines('fodder/data/ann.jsonl'), { enqueue: false });
  assert.equal(await count(s), 0);
  const ann = lines('fodder/data/ann.jsonl').find(l => l.type === 'user').id;
  await seedAll(s, [ann, 'whoever']);
  const q = await pending(s);
  assert.ok(q.filter(e => e.kind === 'version').length >= 14 && q.some(e => e.kind === 'draft') && q.some(e => e.kind === 'record'));
});

test('releasing why a version is held removes it only when no reason is left, and the index follows', async () => {
  const s = await fresh();
  const v1 = await recipe(20, 'Quince tart', [], { description: 'zebra' });
  const v2 = await recipe(20, 'Quince tart, revised', [v1.id], { description: 'giraffe' });
  await s.ingest([v1, v2], { reason: 'shared:' + U(1), enqueue: false });
  await s.ingest([v2], { reason: 'viewed' });
  assert.equal((await search(s, 'giraffe')).total, 1);
  assert.equal(await s.release(v1.id, 'shared:*'), true, 'v1 had only that reason');
  assert.equal(await s.release(v2.id, 'shared:*'), false, 'v2 is still being looked at');
  assert.deepEqual(await s.reasonsFor(v2.id), ['viewed']);
  assert.equal(await s.getVersion(v1.id), null);
  assert.deepEqual((await s.getLineage(U(20))).heads, [v2.id]);
  assert.equal((await search(s, 'giraffe')).total, 1);
  assert.equal(await s.release(v2.id, 'viewed'), true);
  assert.equal(await s.getLineage(U(20)), undefined);
  assert.equal((await search(s, 'giraffe')).total, 0); assert.equal((await search(s, 'quince')).total, 0);
});

test('removing a newer version makes the older one current again, and findable', async () => {
  const s = await fresh();
  const v1 = await recipe(21, 'Plum cake', [], { description: 'prunes' });
  const v2 = await recipe(21, 'Plum cake II', [v1.id], { description: 'raisins' });
  await s.ingest([v1], { reason: 'own', enqueue: false });
  await s.ingest([v2], { reason: 'mirrored:cat', enqueue: false });
  assert.equal((await search(s, 'prunes')).total, 0); assert.equal((await search(s, 'raisins')).total, 1);
  await s.release(v2.id, 'mirrored:cat');
  assert.deepEqual((await s.getLineage(U(21))).heads, [v1.id]);
  assert.equal((await search(s, 'prunes')).total, 1); assert.equal((await search(s, 'raisins')).total, 0);
});

test('sync state and shares are kept per subscription and per grant', async () => {
  const s = await fresh();
  assert.deepEqual(await s.getSync('own'), { sub: 'own', cursor: null, at: null, status: 'new' });
  await s.setSync('own', { cursor: 'fm1.x', status: 'ok' });
  await s.setSync('own', { at: 'now' });
  assert.deepEqual(await s.getSync('own'), { sub: 'own', cursor: 'fm1.x', at: 'now', status: 'ok' });
  await s.putShare({ id: 'g1', owner: U(2), tree: [] });
  assert.deepEqual((await s.listShares()).map(x => x.id), ['g1']);
  await s.dropShare('g1');
  assert.deepEqual(await s.listShares(), []);
  await s.clear();
  assert.equal((await s.syncStates()).length, 0);
});
