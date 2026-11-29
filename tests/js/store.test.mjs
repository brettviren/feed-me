// The store's logic over the in-memory adapter, with the real fodder and the frozen corpus as input.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { openMemory } from '../../src/feed_me/pwa/js/store/memory.js';
import { SCHEMA, GENERATION, LAYOUT } from '../../src/feed_me/pwa/js/store/layout.js';
import { Store } from '../../src/feed_me/pwa/js/store/store.js';
import { openStore } from '../../src/feed_me/pwa/js/store/open.js';
import { runMigrations, pendingMigrations } from '../../src/feed_me/pwa/js/store/migrate.js';
import { LayoutNewer } from '../../src/feed_me/pwa/js/store/idb.js';
import { vidOf } from '../../src/feed_me/pwa/js/core/canon.js';

const TESTS = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');
const lines = f => fs.readFileSync(path.join(TESTS, f), 'utf8').split('\n').filter(Boolean).map(l => JSON.parse(l));
const fresh = async () => new Store(await openMemory(SCHEMA), { now: () => new Date('2026-11-29T12:00:00Z') });

// a version line made on the spot: its id is the hash of its body
const U = n => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`;
async function version(lid, name, prev = [], extra = {}) {
  const body = { type: 'recipe', schema: GENERATION, lid: U(lid), author: U(1), name, prev, ...extra };
  return { kind: 'version', id: await vidOf(body), body };
}

test('the import fodder loads whole: every version, record and nothing refused', async () => {
  const s = await fresh();
  const sum = await s.ingest(lines('fodder/import/feed-me.jsonl'));
  assert.deepEqual(sum.rejected, []);
  assert.equal(sum.versions, 174);
  assert.equal(sum.records, 333);
  const c = await s.counts();
  assert.deepEqual(c.lineagesByType, { recipe: 22, ingredient: 139, equipment: 13 });
  assert.equal(c.versions, 174);
  assert.equal(c.held, 174);
});

test('the frozen corpus loads: versions, drafts, records and the blob', async () => {
  const s = await fresh();
  const sum = await s.ingest(lines('corpus/g1/world.jsonl'));
  assert.deepEqual(sum.rejected, []);
  assert.equal(sum.versions, 18); assert.equal(sum.drafts, 17); assert.equal(sum.blobs, 1);
  assert.equal(sum.records, 12);
});

test('loading the same thing again changes nothing', async () => {
  const s = await fresh();
  const all = lines('fodder/import/feed-me.jsonl');
  await s.ingest(all);
  const before = await s.counts();
  const again = await s.ingest(all);
  assert.equal(again.versions, 0); assert.equal(again.duplicates, 174); assert.equal(again.records, 0); assert.equal(again.recordsKept, 333);
  assert.deepEqual(await s.counts(), before);
});

test('a version whose ID is not the hash of its body is refused, and nothing of it is written', async () => {
  const s = await fresh();
  const [v] = lines('fodder/import/feed-me.jsonl').filter(l => l.kind === 'version');
  const forged = { ...v, body: { ...v.body, name: 'Something else' } };
  const sum = await s.ingest([forged, { ...v, id: 'sha256:' + '0'.repeat(64) }, { kind: 'version', id: v.id, body: { ...v.body, tags: [null] } }]);
  assert.equal(sum.versions, 0);
  assert.equal(sum.rejected.length, 3);
  assert.match(sum.rejected[0].why, /not the hash/);
  assert.match(sum.rejected[2].why, /canonical/);
  assert.equal((await s.counts()).versions, 0);
});

test('a blob whose ID is not the hash of its bytes is refused', async () => {
  const s = await fresh();
  const [b] = lines('corpus/g1/world.jsonl').filter(l => l.kind === 'blob');
  const sum = await s.ingest([{ ...b, data: Buffer.from('other bytes').toString('base64') }, b]);
  assert.equal(sum.blobs, 1); assert.equal(sum.rejected.length, 1);
  const stored = await s.db.get('blobs', b.bid);
  assert.equal(stored.mime, 'image/png'); assert.equal(stored.size, stored.data.byteLength);
});

test('an unknown kind of line is skipped, not an error', async () => {
  const s = await fresh();
  const sum = await s.ingest([{ kind: 'hologram', x: 1 }, 'nonsense', null]);
  assert.equal(sum.skipped, 1); assert.equal(sum.rejected.length, 2);
});

test('why a version is here is a label: it is stored once and every reason is kept', async () => {
  const s = await fresh();
  const v = await version(10, 'Pie');
  await s.ingest([v], { reason: 'viewed' });
  await s.ingest([v], { reason: 'own' });
  assert.deepEqual((await s.reasonsFor(v.id)).sort(), ['own', 'viewed']);
  assert.equal((await s.counts()).versions, 1);
});

test('heads: a successor replaces its predecessor whichever arrives first', async () => {
  for (const order of [[0, 1], [1, 0]]) {
    const s = await fresh();
    const v1 = await version(11, 'Pie'), v2 = await version(11, 'Pie, better', [v1.id]);
    await s.ingest(order.map(i => [v1, v2][i]));
    const l = await s.getLineage(U(11));
    assert.deepEqual(l.heads, [v2.id], `order ${order}`);
    assert.equal(l.name, 'Pie, better');
  }
});

test('heads: two successors of one version are two heads (a fork), listed once', async () => {
  const s = await fresh();
  const v1 = await version(12, 'Soup'), a = await version(12, 'Soup A', [v1.id]), b = await version(12, 'Soup B', [v1.id]);
  await s.ingest([a, v1, b]);
  assert.deepEqual((await s.getLineage(U(12))).heads, [a.id, b.id].sort());
  const { rows } = await s.listLineages({ type: 'recipe' });
  assert.equal(rows.filter(r => r.lid === U(12)).length, 1);
});

test('a version from a newer generation is kept, counted, and reads as held', async () => {
  const s = await fresh();
  const v = await version(13, 'From the future', [], { schema: GENERATION + 1, hologram: 'x' });
  const sum = await s.ingest([v]);
  assert.equal(sum.newer, 1); assert.deepEqual(sum.rejected, []);
  const got = await s.getVersion(v.id);
  assert.equal(got.state, 'held'); assert.equal(got.body.hologram, 'x');   // the unknown field survives untouched
  assert.equal((await s.getVersion((await version(10, 'Pie')).id)), null);
});

test('listing is a window by name, case-insensitive, with a cursor that never repeats or skips', async () => {
  const s = await fresh();
  await s.ingest(lines('fodder/import/feed-me.jsonl'));
  const seen = [];
  let after = null, pages = 0;
  do {
    const { rows, next } = await s.listLineages({ type: 'recipe', after, limit: 10 });
    seen.push(...rows); after = next; pages++;
  } while (after);
  assert.equal(pages, 3);
  assert.equal(seen.length, 22); assert.equal(new Set(seen.map(r => r.lid)).size, 22);
  const names = seen.map(r => r.sortName);
  assert.deepEqual(names, [...names].sort());
  assert.ok(seen.every(r => r.type === 'recipe'));
  assert.deepEqual((await s.listLineages({ type: 'recipe', limit: 22 })).next, null);
  assert.deepEqual((await s.listLineages({ type: 'nothing' })).rows, []);
});

test('an older draft or record does not replace a newer one', async () => {
  const s = await fresh();
  const rec = (stamp, name) => ({ kind: 'record', type: 'store', id: U(40), stamp, name });
  await s.ingest([rec('2026-11-29T12:00:00Z-0002-a', 'new')]);
  const sum = await s.ingest([rec('2026-11-29T12:00:00Z-0001-a', 'old')]);
  assert.equal(sum.recordsKept, 1);
  assert.equal((await s.db.get('records', U(40))).name, 'new');
});

test('clear removes the data and keeps the settings', async () => {
  const s = await fresh();
  await s.stamp();
  await s.ingest(lines('corpus/g1/world.jsonl'));
  await s.clear();
  const c = await s.counts();
  assert.equal(c.versions + c.drafts + c.records + c.blobs + c.held + c.lineages, 0);
  assert.equal(await s.meta('layout'), LAYOUT);
});

// ---- the boot gate and migrations -----------------------------------------------------------------------------------------

test('boot gate: a fresh database is ready and remembers its layout', async () => {
  const r = await openStore({ open: openMemory });
  assert.equal(r.status, 'ready');
  assert.equal(await r.store.meta('layout'), LAYOUT); assert.equal(await r.store.meta('generation'), GENERATION);
});

test('boot gate: data from a newer layout is not touched, and the page is told to update', async () => {
  const r = await openStore({ open: async schema => { throw new LayoutNewer('feed-me', schema.version + 1, schema.version); } });
  assert.equal(r.status, 'newer-layout'); assert.equal(r.store, null);
  assert.equal(r.error.have, LAYOUT + 1);
});

test('boot gate: storage that is missing or broken is a state, not a crash', async () => {
  assert.equal((await openStore({ open: async () => { throw new Error('no storage'); } })).status, 'failed');
  const blocked = await openStore({ open: async (schema, hooks) => { hooks.onBlocked(); throw new Error('blocked'); } });
  assert.equal(blocked.status, 'blocked');
});

test('boot gate: a new database has nothing to migrate; an older one with pending work says so, and running it makes it ready', async () => {
  const done = [];
  const migrations = [{ name: 'contrived', step: async (db, cursor) => { done.push(cursor); return { cursor: (cursor || 0) + 1, done: (cursor || 0) + 1 >= 3 }; } }];
  const db = await openMemory(SCHEMA);
  const first = await openStore({ open: async () => db, migrations });
  assert.equal(first.status, 'ready');                                   // made just now: every migration counts as done
  await db.put('migrations', { name: 'contrived', cursor: null, done: false });   // "a database from before this migration existed"
  const r = await openStore({ open: async () => db, migrations });
  assert.equal(r.status, 'migrating'); assert.deepEqual(r.pending, ['contrived']);
  const progress = [];
  assert.deepEqual(await r.store.migrate({ onProgress: (n, c, d) => progress.push([n, c, d]) }), { pending: false });
  assert.deepEqual(done, [null, 1, 2]);
  assert.deepEqual(progress.at(-1), ['contrived', 3, true]);
  assert.deepEqual(await pendingMigrations(r.store.db, migrations), []);
});

test('a migration interrupted mid-way resumes where it stopped and never repeats a finished batch', async () => {
  const db = await openMemory(SCHEMA);
  const seen = [];
  const list = [{ name: 'backfill', step: async (_db, cursor) => { const n = cursor || 0; seen.push(n); return { cursor: n + 3, done: n + 3 >= 10 }; } }];
  assert.deepEqual(await runMigrations(db, list, { maxBatches: 2 }), { pending: true });      // "the tab closed"
  assert.deepEqual(await db.get('migrations', 'backfill'), { name: 'backfill', cursor: 6, done: false });
  assert.deepEqual(await runMigrations(db, list), { pending: false });                         // "the next load"
  assert.deepEqual(seen, [0, 3, 6, 9]);
  assert.deepEqual(await runMigrations(db, list), { pending: false });
  assert.deepEqual(seen, [0, 3, 6, 9]);                                                        // done is done
});
