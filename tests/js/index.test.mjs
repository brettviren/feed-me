// The derived search index: kept equal to "the current versions" by every write, in any arrival order, and rebuilt from `versions`
// alone by the migration.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { openMemory } from '../../src/feed_me/pwa/js/store/memory.js';
import { SCHEMA, GENERATION, DERIVED_STORES } from '../../src/feed_me/pwa/js/store/layout.js';
import { Store } from '../../src/feed_me/pwa/js/store/store.js';
import { openStore } from '../../src/feed_me/pwa/js/store/open.js';
import { assignOrds, rebuildIndex, MIGRATIONS } from '../../src/feed_me/pwa/js/store/migrations.js';
import { runMigrations } from '../../src/feed_me/pwa/js/store/migrate.js';
import { search } from '../../src/feed_me/pwa/js/store/search.js';
import { vidOf } from '../../src/feed_me/pwa/js/core/canon.js';

const TESTS = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');
const lines = f => fs.readFileSync(path.join(TESTS, f), 'utf8').split('\n').filter(Boolean).map(l => JSON.parse(l));
const fresh = async () => new Store(await openMemory(SCHEMA));
const U = n => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`;
async function recipe(lid, name, prev = [], extra = {}) {
  const body = { type: 'recipe', schema: GENERATION, lid: U(lid), author: U(1), name, prev, ...extra };
  return { kind: 'version', id: await vidOf(body), body };
}
const names = r => r.hits.map(h => h.name);

/** The derived stores as plain data, with ords replaced by the vids they stand for (ords differ between two stores). */
async function derived(store) {
  const vidOf = new Map((await store.db.scan('versions')).map(v => [v.ord, v.vid]));
  const out = {};
  for (const s of DERIVED_STORES) {
    const rows = await store.db.scan(s);
    out[s] = (s === 'postings'
      // posting rows: one line per (word, document), whatever segment it sits in
      ? rows.flatMap(r => r.docs.map(([ord, type, f]) => JSON.stringify({ term: r.term, vid: vidOf.get(ord), type, f })))
      : rows.map(r => JSON.stringify({ ...r, ord: vidOf.get(r.ord) }))).sort();
  }
  return out;
}

test('a successor replaces its predecessor in the index, whichever arrives first', async () => {
  for (const order of [[0, 1], [1, 0]]) {
    const s = await fresh();
    const v1 = await recipe(1, 'Quince tart', [], { tags: ['old'], description: 'zebra' });
    const v2 = await recipe(1, 'Quince tart, revised', [v1.id], { tags: ['new'], description: 'giraffe' });
    await s.ingest(order.map(i => [v1, v2][i]));
    assert.deepEqual(names(await search(s, 'giraffe')), ['Quince tart, revised'], `order ${order}`);
    assert.equal((await search(s, 'zebra')).total, 0, `order ${order}`);
    assert.equal((await search(s, 'tag:new')).total, 1); assert.equal((await search(s, 'tag:old')).total, 0);
    assert.equal((await search(s, 'quince')).total, 1);
    assert.deepEqual((await derived(s)).facts.length, 1);
  }
});

test('a fork is two current versions, and both are found', async () => {
  const s = await fresh();
  const v1 = await recipe(2, 'Soup'), a = await recipe(2, 'Soup with leeks', [v1.id]), b = await recipe(2, 'Soup with kale', [v1.id]);
  await s.ingest([a, b, v1]);
  assert.deepEqual(names(await search(s, 'soup')).sort(), ['Soup with kale', 'Soup with leeks']);
});

test('what arrives in any order gives the same index', async () => {
  const all = lines('fodder/import/feed-me.jsonl');
  const shuffled = [...all].sort((a, b) => (JSON.stringify(a).length * 7919) % 1013 - (JSON.stringify(b).length * 7919) % 1013);
  assert.notDeepEqual(shuffled.map(l => l.id || l.type), all.map(l => l.id || l.type));
  const one = await fresh(), two = await fresh();
  await one.ingest(all); await two.ingest(shuffled, { batch: 37 });
  assert.deepEqual(await derived(one), await derived(two));
  for (const q of ['salt', 'ingredient:flour', 'time<30m', 'equipment:oven']) assert.equal((await search(one, q)).total, (await search(two, q)).total, q);
});

test('rebuilding from the versions gives exactly the index the writes made', async () => {
  const s = await fresh();
  await s.ingest(lines('fodder/import/feed-me.jsonl'));
  const v1 = await recipe(3, 'Plum cake', [], { description: 'plums' });
  await s.ingest([v1, await recipe(3, 'Plum cake II', [v1.id], { description: 'prunes' })]);
  const made = await derived(s);
  assert.ok(made.postings.length > 1000 && made.uses.length > 100 && made.facts.length >= 23);
  // lose the index and rebuild it
  await s.db.tx(DERIVED_STORES, 'readwrite', async t => { for (const x of DERIVED_STORES) await t.clear(x); });
  assert.equal((await search(s, 'prunes')).total, 0);
  await runMigrations(s.db, [rebuildIndex]);
  assert.deepEqual(await derived(s), made);
  assert.equal((await search(s, 'prunes')).total, 1); assert.equal((await search(s, 'plums')).total, 0);
});

test('data stored before layout 2 gets its ords and its index by the migrations, in small resumable steps', async () => {
  const s = await fresh();
  await s.stamp();                      // an existing database: it has a layout on record
  await s.ingest(lines('fodder/import/feed-me.jsonl'));
  const wanted = await derived(s);
  const total = (await s.db.scan('versions')).length;
  // make it look like a database written at layout 1: no ords, no derived rows, migrations not done
  await s.db.tx(['versions', 'meta', 'migrations', ...DERIVED_STORES], 'readwrite', async t => {
    for (const v of await t.scan('versions')) { const { ord, ...old } = v; await t.put('versions', old); }
    for (const x of DERIVED_STORES) await t.clear(x);
    await t.delete('meta', 'nextOrd'); await t.clear('migrations');
  });
  const r = await openStore({ open: async () => s.db });
  assert.equal(r.status, 'migrating'); assert.deepEqual(r.pending, MIGRATIONS.map(m => m.name));
  assert.deepEqual(await r.store.migrate({ maxBatches: 2 }), { pending: true });          // interrupted
  assert.deepEqual(await r.store.migrate(), { pending: false });                          // resumed
  const rows = await s.db.scan('versions');
  assert.equal(rows.length, total); assert.equal(new Set(rows.map(v => v.ord)).size, total);
  assert.equal((await search(r.store, 'type:ingredient salt')).total, 3);
  assert.equal((await derived(r.store)).facts.length, wanted.facts.length);
  assert.equal((await derived(r.store)).postings.length, wanted.postings.length);
  // and a version that arrives afterwards gets an ord that is not taken
  await r.store.ingest([await recipe(9, 'Late recipe')]);
  const ords = (await s.db.scan('versions')).map(v => v.ord);
  assert.equal(new Set(ords).size, ords.length);
});

test('index rows appear only for current versions: counts of facts rows equal current recipes and menus', async () => {
  const s = await fresh();
  await s.ingest(lines('fodder/data/ann.jsonl'));
  const heads = (await s.db.scan('lineages')).filter(l => ['recipe', 'menu'].includes(l.type)).flatMap(l => l.heads);
  const f = await s.db.scan('facts');
  assert.deepEqual(f.map(x => x.vid).sort(), [...heads].sort());
});
