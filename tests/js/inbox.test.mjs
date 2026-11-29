// The inbox's client side: what is asked of the backend, how notices read, and what reading them records.
import test from 'node:test';
import assert from 'node:assert/strict';
import { openMemory } from '../../src/feed_me/pwa/js/store/memory.js';
import { SCHEMA } from '../../src/feed_me/pwa/js/store/layout.js';
import { Store } from '../../src/feed_me/pwa/js/store/store.js';
import { testEnv } from '../../src/feed_me/pwa/js/core/env.js';
import { loadWaiting, decide, acceptOffer, declineOffer, storedNotices, markRead, describeNotice } from '../../src/feed_me/pwa/js/net/inbox.js';
import { picksFromTree } from '../../src/feed_me/pwa/js/store/adopt.js';

const stub = answers => { const calls = []; return { calls, call: async (name, body, opts) => { calls.push([name, body, opts]); return answers[name] ?? {}; } }; };
const fresh = async () => { const s = new Store(await openMemory(SCHEMA)); s.testEnv = testEnv(); return s; };

test('waiting things are two questions to the backend; deciding carries an idempotency key', async () => {
  const b = stub({ 'approval-list': { approvals: [{ id: 'a1' }] }, 'grant-list': { grants: [{ id: 'g1' }] } });
  assert.deepEqual(await loadWaiting(b), { approvals: [{ id: 'a1' }], offers: [{ id: 'g1' }] });
  assert.deepEqual(b.calls.map(c => c[0]).sort(), ['approval-list', 'grant-list']);
  assert.deepEqual(b.calls.find(c => c[0] === 'grant-list')[1], { direction: 'offered' });
  await decide(b, 'a1', false); await acceptOffer(b, 'g1'); await declineOffer(b, 'g2');
  const writes = b.calls.slice(2);
  assert.deepEqual(writes.map(c => [c[0], c[1]]), [['approval-decide', { id: 'a1', approve: false }], ['grant-accept', { id: 'g1' }], ['grant-decline', { id: 'g2' }]]);
  assert.ok(writes.every(c => c[2].request === true));
});

test('notices are shown newest first, and reading them is recorded here and sent up to the newest', async () => {
  const s = await fresh();
  await s.db.put('meta', { key: 'notices', value: [{ n: 1, kind: 'device-added', data: { label: 'tablet' }, read: null }, { n: 2, kind: 'grant-offered', data: { by_handle: 'bea' }, read: null }] });
  assert.deepEqual((await storedNotices(s)).map(n => n.n), [2, 1]);
  const b = stub({});
  await markRead(b, s);
  assert.deepEqual(b.calls, [['notices-read', { up_to: 2 }, { request: true }]]);
  assert.ok((await s.meta('notices')).every(n => n.read));
  const none = stub({});
  await markRead(none, await fresh());
  assert.deepEqual(none.calls, [], 'nothing to say when there is nothing');
});

test('notices read as sentences, and an unknown kind still reads', () => {
  assert.match(describeNotice({ kind: 'grant-offered', data: { by_handle: 'bea' } }).text, /bea offered you/);
  assert.match(describeNotice({ kind: 'device-revoked', data: { label: 'old phone' } }).text, /old phone was removed/);
  assert.equal(describeNotice({ kind: 'approval-needed', data: { about: 'device', label: 'tablet' } }).to, 'approvals');
  assert.equal(describeNotice({ kind: 'something-new', data: {} }).text, 'something new');
});

test('keeping from a shared tree recreates the folders it was filed under, and the trail above a part of it', () => {
  const tree = [{ kind: 'folder', name: 'Desserts', children: [{ kind: 'folder', name: 'Pies', children: [{ kind: 'entry', lid: 'L1', vids: ['v1'] }] }, { kind: 'entry', lid: 'L2', vids: ['v2'] }] }, { kind: 'entry', lid: 'L3', vids: ['v3'] }];
  assert.deepEqual(picksFromTree(tree).map(p => [p.lid, p.path]), [['L1', ['Desserts', 'Pies']], ['L2', ['Desserts']], ['L3', []]]);
  assert.deepEqual(picksFromTree([tree[0].children[0]], ['Desserts']).map(p => [p.lid, p.path]), [['L1', ['Desserts', 'Pies']]], 'a folder keeps the trail above it');
});
