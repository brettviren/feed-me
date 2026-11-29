// The sync engine against a small fake backend that can be made to misbehave, and against the recorded pull of the Python backend.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { openMemory } from '../../src/feed_me/pwa/js/store/memory.js';
import { SCHEMA } from '../../src/feed_me/pwa/js/store/layout.js';
import { Store } from '../../src/feed_me/pwa/js/store/store.js';
import { seedAll, pending } from '../../src/feed_me/pwa/js/store/outbox.js';
import { search } from '../../src/feed_me/pwa/js/store/search.js';
import { addTag } from '../../src/feed_me/pwa/js/store/yours.js';
import { testEnv } from '../../src/feed_me/pwa/js/core/env.js';
import { Backend } from '../../src/feed_me/pwa/js/net/client.js';
import { SyncEngine, chunk } from '../../src/feed_me/pwa/js/net/sync.js';
import { FakeHub, U, version } from './fake-hub.mjs';
import { scriptedFetch } from './fake-fetch.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const TESTS = path.join(HERE, '..');
const lines = f => fs.readFileSync(path.join(TESTS, f), 'utf8').split('\n').filter(Boolean).map(l => JSON.parse(l));
const ANN = lines('fodder/data/ann.jsonl');
const ANN_UID = ANN.find(l => l.type === 'user').id;
const hubFor = (o = {}) => new FakeHub({ account: { uid: ANN_UID, handle: 'ann', uids: [ANN_UID] }, ...o });

async function device(hub, { data = [], skipSeed = false } = {}) {
  const store = new Store(await openMemory(SCHEMA));
  store.testEnv = testEnv();
  if (data.length) await store.ingest(data, { enqueue: false });
  if (data.length && !skipSeed) await seedAll(store, [ANN_UID]);
  const link = { account: { uid: ANN_UID, handle: 'ann', uids: [ANN_UID] }, backendId: hub.backendId };
  const events = { lost: 0, states: [] };
  const backend = new Backend({ base: 'http://127.0.0.1:5001', backendId: hub.backendId, token: 'fm_t', fetchFn: hub.fetch, onTime: ms => { store.skewMs = ms; } });
  const engine = new SyncEngine({ store, backend, link, onState: s => events.states.push(s.phase), onLost: () => { events.lost++; } });
  return { store, engine, events, backend };
}
const kinds = hub => [...hub.lines.values()].reduce((a, e) => ({ ...a, [e.line.kind]: (a[e.line.kind] || 0) + 1 }), {});

test('a library made stand-alone is sent on the first pass, the outbox empties, and the second pass is quiet', async () => {
  const hub = hubFor(), a = await device(hub, { data: ANN });
  assert.ok((await pending(a.store)).length > 30);
  await a.engine.run();
  assert.equal(a.engine.state.phase, 'idle'); assert.ok(a.engine.state.lastOk);
  assert.equal((await pending(a.store)).length, 0);
  assert.equal(kinds(hub).version, ANN.filter(l => l.kind === 'version').length);
  assert.ok(kinds(hub).record > 5 && kinds(hub).draft > 5);
  const posts = hub.requests.filter(r => r.path === '/v1/sync').length;
  await a.engine.run();
  const second = hub.requests.filter(r => r.path === '/v1/sync').slice(posts);
  assert.ok(second.every(r => !r.body.push), 'nothing to send the second time');
  assert.equal(a.engine.state.pulled, 0, 'and nothing new came back');
});

test('a second device pulls everything, holds it as mine, finds it, and has nothing to send back', async () => {
  const hub = hubFor();
  await (await device(hub, { data: ANN })).engine.run();
  const b = await device(hub);
  await b.engine.run();
  assert.equal(b.engine.state.phase, 'idle');
  assert.equal((await b.store.counts()).versions, ANN.filter(l => l.kind === 'version').length);
  assert.deepEqual(await b.store.reasonsFor(ANN.find(l => l.kind === 'version').id), ['own']);
  assert.equal((await search(b.store, 'apple pie')).total, 1);
  assert.equal((await pending(b.store)).length, 0, 'what the backend gave me is not mine to send back');
  const sentBack = hub.requests.filter(r => r.path === '/v1/sync' && r.body.push);
  assert.equal(sentBack.length, 1, 'only the first device pushed');
});

test('a change on one device reaches the other, as a delta', async () => {
  const hub = hubFor(), a = await device(hub, { data: ANN }), b = await device(hub);
  await a.engine.run(); await b.engine.run();
  const pie = (await a.store.db.scan('lineages', { index: 'type', lower: 'recipe', upper: 'recipe' })).find(l => l.name === 'Apple pie').lid;
  await addTag(a.store, pie, 'weeknight');
  await a.engine.run(); await b.engine.run();
  assert.equal((await search(b.store, 'tag:weeknight')).total, 1);
  const before = b.engine.state.pulled;
  await b.engine.run();
  assert.equal(b.engine.state.pulled, 0);
  assert.ok(before >= 1 && before <= 3, `only the new annotation came: ${before}`);
});

test('a big outbox is sent in chunks, and only the last chunk pulls', async () => {
  const hub = hubFor({ limits: { push_lines: 10 } }), a = await device(hub, { data: ANN });
  const n = (await pending(a.store)).length;
  await a.engine.run();
  const posts = hub.requests.filter(r => r.path === '/v1/sync');
  const pushes = posts.filter(r => r.body.push);
  assert.equal(pushes.length, Math.ceil(n / 10));
  assert.ok(pushes.every(r => r.body.push.length <= 10));
  assert.deepEqual(pushes.slice(0, -1).map(r => r.body.limit), new Array(pushes.length - 1).fill(0));
  assert.equal(kinds(hub).version, ANN.filter(l => l.kind === 'version').length);
  assert.equal(chunk([{ push: { a: 1 } }, { push: { a: 2 } }, { push: { a: 3 } }], 2).length, 2);
});

test('a refused line is reported, taken off the outbox, kept here, and not sent again', async () => {
  const hub = hubFor();
  const victim = ANN.find(l => l.kind === 'version' && l.body.name === 'Flour').id;
  hub.refuse = l => (l.id === victim ? { reason: 'invalid', detail: 'no thanks' } : null);
  const a = await device(hub, { data: ANN });
  await a.engine.run();
  assert.deepEqual(a.engine.state.refused.map(r => [r.kind, r.id, r.reason, r.detail]), [['version', victim, 'invalid', 'no thanks']]);
  assert.ok(await a.store.getVersion(victim), 'it is still here');
  assert.equal((await pending(a.store)).length, 0);
  assert.equal(hub.has('version', victim), false);
  hub.requests.length = 0;
  await a.engine.run();
  assert.ok(hub.requests.every(r => !r.body || !r.body.push), 'not resent');
});

test('a version that is not mine is not sent (its author’s backend copy is the one that counts)', async () => {
  const hub = hubFor(), a = await device(hub);
  const theirs = await version(70, 'Their tart', {}, 'u-someone-else');
  await a.store.ingest([theirs]);
  assert.equal((await pending(a.store)).length, 1);
  await a.engine.run();
  assert.equal((await pending(a.store)).length, 0);
  assert.equal(hub.has('version', theirs.id), false);
});

test('a cursor the backend cannot honor starts the subscription over, once', async () => {
  const hub = hubFor(), a = await device(hub, { data: ANN }), b = await device(hub);
  await a.engine.run(); await b.engine.run();
  hub.expired = true;
  await hub.put(await version(71, 'New tart'));
  await b.engine.run();
  assert.equal(b.engine.state.phase, 'idle');
  const nulls = hub.requests.filter(r => r.path === '/v1/sync' && r.body.cursor === null);
  assert.ok(nulls.length >= 2, 'it came back from null');
  assert.equal((await search(b.store, 'new tart')).total, 1);
  assert.equal((await b.store.counts()).versions, ANN.filter(l => l.kind === 'version').length + 1, 'nothing doubled');
});

test('offline is a state: the outbox stays, and the next pass sends it', async () => {
  const hub = hubFor(), a = await device(hub, { data: ANN });
  hub.offline = true;
  await a.engine.run();
  assert.equal(a.engine.state.phase, 'offline');
  assert.ok(a.engine.state.pending > 30 && (await pending(a.store)).length > 30);
  hub.offline = false;
  await a.engine.run();
  assert.equal(a.engine.state.phase, 'idle'); assert.equal((await pending(a.store)).length, 0);
});

test('a revoked device keeps all its data, says the link is lost, and tells the app once', async () => {
  const hub = hubFor(), a = await device(hub, { data: ANN });
  hub.revoked = true;
  await a.engine.run();
  assert.equal(a.engine.state.phase, 'lost'); assert.equal(a.events.lost, 1);
  assert.equal((await a.store.counts()).versions, ANN.filter(l => l.kind === 'version').length);
  assert.ok((await pending(a.store)).length > 30, 'still waiting');
});

test('another backend answering is a stop, not a sync', async () => {
  const hub = hubFor(), a = await device(hub, { data: ANN });
  hub.failNext = reply => reply(200, { protocol: { versions: [1] }, backend_id: 'impostor' });
  await a.engine.run();
  assert.equal(a.engine.state.phase, 'error'); assert.match(a.engine.state.error, /different backend/);
  assert.equal(hub.requests.filter(r => r.headers && r.headers.Authorization).length, 0, 'no credential left the device');
});

test('a throttled or broken backend is a state too', async () => {
  const hub = hubFor(), a = await device(hub);
  hub.failNext = (reply, err) => err(429, 'rate-limited', 'quota', 'slow down');
  hub.failNext = null;
  const sf = scriptedFetch(u => (u.endsWith('/ping') ? { body: { protocol: { versions: [1] }, backend_id: hub.backendId, limits: {} }, headers: { 'FM-Backend': hub.backendId } } : { status: 503, body: { error: { code: 'unavailable', reason: null, message: 'down' } }, headers: { 'FM-Backend': hub.backendId } }));
  a.backend.fetchFn = sf;
  await a.engine.run();
  assert.equal(a.engine.state.phase, 'error');
});

test('what a grant makes visible arrives with its structure, and a revoked grant takes its versions back', async () => {
  const hub = hubFor(), a = await device(hub);
  const v = await version(80, 'Bea’s bread', {}, 'u-bea');
  hub.shared.versions.push(v);
  hub.shared.shares.push({ id: 'g1', owner: 'u-bea', handle: 'bea', tree: [{ kind: 'folder', name: 'Breads', slug: 'breads', children: [{ kind: 'entry', lid: U(80), name: 'Bea’s bread', type: 'recipe', vids: [v.id] }] }] });
  await a.engine.run();
  assert.deepEqual(await a.store.reasonsFor(v.id), ['shared:u-bea']);
  assert.equal((await a.store.listShares())[0].tree[0].name, 'Breads');
  assert.equal((await search(a.store, 'bread')).total, 1);
  hub.shared.drops.push({ kind: 'version', id: v.id, reason: 'access-ended' }, { kind: 'share', id: 'g1', reason: 'access-ended' });
  await a.engine.run();
  assert.equal(await a.store.getVersion(v.id), null); assert.deepEqual(await a.store.listShares(), []);
  assert.equal((await search(a.store, 'bread')).total, 0);
});

test('what was adopted from a share stays when the share goes', async () => {
  const hub = hubFor(), a = await device(hub);
  const v = await version(81, 'Kept tart', {}, 'u-bea');
  hub.shared.versions.push(v);
  await a.engine.run();
  await a.store.ingest([v], { reason: 'adopted', enqueue: false });
  hub.shared.drops.push({ kind: 'version', id: v.id, reason: 'access-ended' });
  await a.engine.run();
  assert.ok(await a.store.getVersion(v.id));
  assert.deepEqual(await a.store.reasonsFor(v.id), ['adopted']);
});

test('a kitchen subscription that is gone ends cleanly: what was held for it goes, my own records stay', async () => {
  const hub = hubFor(), a = await device(hub);
  hub.subscriptions.push({ id: `kitchen:${U(90)}` });
  const v = await version(90, 'Kitchen tart', {}, 'u-bea');
  hub.put(v, `kitchen:${U(90)}`);
  hub.put({ kind: 'record', type: 'shopping_list', id: U(91), owner: 'u-bea', kitchen: U(90), stamp: 's1', created: 'x', name: 'Theirs' }, `kitchen:${U(90)}`);
  hub.put({ kind: 'record', type: 'shopping_list', id: U(92), owner: ANN_UID, kitchen: U(90), stamp: 's1', created: 'x', name: 'Mine' }, `kitchen:${U(90)}`);
  await a.engine.run();
  assert.deepEqual(await a.store.reasonsFor(v.id), [`kitchen:${U(90)}`]);
  hub.subscriptions = hub.subscriptions.filter(s => !s.id.startsWith('kitchen:'));
  await a.engine.run();
  assert.equal(await a.store.getVersion(v.id), null);
  assert.equal(await a.store.getRecord(U(91)), undefined, 'a record someone else owns goes');
  assert.ok(await a.store.getRecord(U(92)), 'mine stays');
  assert.equal((await a.store.getSync(`kitchen:${U(90)}`)).cursor, null);
});

test('a line from the backend whose ID is not its hash is refused and reported, never stored', async () => {
  const hub = hubFor(), a = await device(hub);
  const good = await version(95, 'Good'), forged = { ...(await version(96, 'Forged')), id: 'sha256:' + '0'.repeat(64) };
  hub.put(good); hub.put(forged);
  await a.engine.run();
  assert.ok(await a.store.getVersion(good.id)); assert.equal(await a.store.getVersion(forged.id), null);
  assert.equal(a.engine.state.problems.length, 1); assert.match(a.engine.state.problems[0].why, /not the hash/);
});

test('the hub names a blob it lacks and the engine uploads it', async () => {
  const hub = hubFor(), a = await device(hub);
  const bytes = new TextEncoder().encode('photo').buffer;
  await a.store.db.put('blobs', { bid: 'sha256:' + 'ab'.repeat(32), mime: 'image/png', size: 5, data: bytes });
  hub.wantBlobs = ['sha256:' + 'ab'.repeat(32)];
  await a.store.ingest([await version(97, 'Pic', {}, ANN_UID)]);
  await a.engine.run();
  assert.ok(hub.blobs.has('sha256:' + 'ab'.repeat(32)));
});

test('a draft is pushed with the stamp of the hub copy last seen, and the clock skew is learned', async () => {
  const hub = hubFor(), a = await device(hub);
  const draft = { kind: 'draft', lid: U(98), stamp: '2026-01-01T00:00:00Z-0001-x', body: { type: 'recipe', schema: 1, lid: U(98), author: ANN_UID, name: 'Draft' } };
  await a.store.ingest([draft]);
  await a.engine.run();
  const push = hub.requests.find(r => r.body && r.body.push).body.push[0];
  assert.equal(push.base, null);
  await a.store.ingest([{ ...draft, stamp: '2026-01-01T00:00:01Z-0002-x' }]);
  await a.engine.run();
  const second = hub.requests.filter(r => r.body && r.body.push).at(-1).body.push[0];
  assert.equal(second.base, '2026-01-01T00:00:00Z-0001-x', 'based on what the hub had last time');
  assert.ok(Math.abs(a.store.skewMs) < 5000);
});

test('notices are fetched when the count in `me` is ahead of the cursor', async () => {
  const hub = hubFor(), a = await device(hub);
  hub.notices.push({ n: 1, kind: 'device-added', subject: 'd', data: {}, at: 'x', read: null }, { n: 2, kind: 'approval-needed', subject: 'a', data: {}, at: 'x', read: null });
  await a.engine.run();
  assert.deepEqual((await a.store.meta('notices')).map(n => n.n), [1, 2]);
  assert.equal(await a.store.meta('noticeCursor'), 2); assert.equal(a.engine.state.unread, 2);
  const before = hub.requests.filter(r => r.path === '/v1/notices').length;
  await a.engine.run();
  assert.equal(hub.requests.filter(r => r.path === '/v1/notices').length, before, 'nothing new, nothing fetched');
});

test('two passes started together are one pass', async () => {
  const hub = hubFor(), a = await device(hub, { data: ANN });
  const p1 = a.engine.run(), p2 = a.engine.run();
  assert.equal(p1, p2);
  await p1;
  assert.equal(hub.requests.filter(r => r.path === '/v1/me').length, 1);
});

// ---- the pull of the Python backend, recorded -------------------------------------------------------------------------------------

test('the Python backend’s own pull is applied, every ID verified, and the library is complete', async () => {
  const t = JSON.parse(fs.readFileSync(path.join(TESTS, 'vectors', 'protocol', 'own-sync.json'), 'utf8'));
  const tablet = t.slice(t.findIndex(e => e.note) + 1).filter(e => e.request && e.request.path === '/v1/sync');
  const backendId = 'py-hub';
  const queue = [...tablet];
  const f = scriptedFetch((url, init) => {
    const p = new URL(url).pathname;
    const h = { 'FM-Backend': backendId };
    if (p === '/ping') return { body: { protocol: { versions: [1] }, backend_id: backendId, limits: {} }, headers: h };
    if (p === '/v1/me') return { body: { subscriptions: [{ id: 'own' }], notices: 0, unread: 0 }, headers: h };
    const next = queue.shift();
    assert.ok(next, 'a request beyond the recording');
    assert.deepEqual(JSON.parse(init.body), next.request.body, 'the same request as the Python client sent');
    return { status: next.response.status, body: next.response.body, headers: h };
  });
  const store = new Store(await openMemory(SCHEMA)); store.testEnv = testEnv();
  const link = { account: { uid: 'x', handle: 'ann', uids: ['x'] }, backendId };
  const engine = new SyncEngine({ store, backend: new Backend({ base: 'http://127.0.0.1:5001', backendId, token: 't', fetchFn: f }), link });
  // the recording is the pull pages followed by a quiet delta: the engine runs the first snapshot to its end, then asks again from the cursor it kept
  await engine.run({ limit: 4 });
  assert.equal(engine.state.phase, 'idle', engine.state.error);
  assert.equal(engine.state.problems.length, 0, JSON.stringify(engine.state.problems));
  const c = await store.counts();
  assert.equal(c.versions, 3); assert.deepEqual(c.lineagesByType, { recipe: 1, ingredient: 1, equipment: 1 });
  assert.equal((await search(store, 'apple pie')).total, 1);
  assert.equal((await pending(store)).length, 0);
  await engine.run({ limit: 4 });                        // the delta after the Python side tagged the recipe
  assert.equal((await search(store, 'tag:weeknight')).total, 1);
  await engine.run({ limit: 4 });                        // and a quiet one
  assert.equal(queue.length, 0);
  assert.equal(engine.state.phase, 'idle');
});
