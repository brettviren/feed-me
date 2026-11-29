import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { openMemory } from '../../src/feed_me/pwa/js/store/memory.js';
import { SCHEMA } from '../../src/feed_me/pwa/js/store/layout.js';
import { Store } from '../../src/feed_me/pwa/js/store/store.js';
import { ensureKitchen, startSession, getSession, listSessions, addEvent, endSession, setLocalTimer, localTimers, clearLocalTimer } from '../../src/feed_me/pwa/js/store/sessions.js';
import { testEnv } from '../../src/feed_me/pwa/js/core/env.js';
import { whoAmI } from '../../src/feed_me/pwa/js/store/reference.js';

const TESTS = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');
const lines = f => fs.readFileSync(path.join(TESTS, f), 'utf8').split('\n').filter(Boolean).map(l => JSON.parse(l));
async function ann() { const s = new Store(await openMemory(SCHEMA)); s.testEnv = testEnv(); await s.ingest(lines('fodder/data/ann.jsonl')); return s; }
const pie = async s => { const l = (await s.db.scan('lineages', { index: 'type', lower: 'recipe', upper: 'recipe' })).find(x => x.name === 'Apple pie'); return { lid: l.lid, vid: l.heads[0] }; };

test('a kitchen is made once, named Home, owned by me', async () => {
  const s = await ann();
  const k = await ensureKitchen(s), again = await ensureKitchen(s);
  assert.equal(k.id, again.id);
  const uid = await whoAmI(s);
  assert.equal(k.name, 'Home'); assert.deepEqual(k.members.map(m => [m.uid, m.role]), [[uid, 'owner']]);
});

test('starting a session pins the version, names the kitchen, and begins with no events', async () => {
  const s = await ann(), p = await pie(s);
  const sess = await startSession(s, { ...p, scale: '2' });
  assert.deepEqual([sess.state, sess.scale, sess.of, sess.events], ['active', '2', p, []]);
  assert.equal(sess.kitchen, (await ensureKitchen(s)).id);
  assert.equal((await listSessions(s, 'active')).length, 1);
});

test('events accumulate with an ID, a stamp and my ID; the session stamp moves on', async () => {
  const s = await ann(), p = await pie(s), sess = await startSession(s, p);
  const e1 = await addEvent(s, sess.id, { step: 'abcdefgh', kind: 'wait', until: '2030-01-01T00:30:00Z' });
  const e2 = await addEvent(s, sess.id, { step: 'abcdefgh', kind: 'done' });
  const got = await getSession(s, sess.id);
  assert.deepEqual(got.events.map(e => e.kind), ['wait', 'done']);
  assert.equal(e1.by, await whoAmI(s)); assert.ok(e1.stamp < e2.stamp); assert.ok(got.stamp > sess.stamp);
  assert.equal(e1.until, '2030-01-01T00:30:00Z');
});

test('a finished session takes no more events and keeps the ones it has', async () => {
  const s = await ann(), p = await pie(s), sess = await startSession(s, p);
  await addEvent(s, sess.id, { step: 'abcdefgh', kind: 'done' });
  assert.equal(await endSession(s, sess.id), true);
  assert.equal(await endSession(s, sess.id), false);
  await assert.rejects(addEvent(s, sess.id, { step: 'abcdefgh', kind: 'done' }), /over/);
  assert.equal((await getSession(s, sess.id)).events.length, 1);
  assert.equal((await listSessions(s, 'active')).length, 0); assert.equal((await listSessions(s, 'finished')).length, 1);
  await assert.rejects(endSession(s, sess.id, 'exploded'));
});

test('timers kept only on this device are kept per session and step', async () => {
  const s = await ann();
  await setLocalTimer(s, 'sess1', 's1', '2030-01-01T00:30:00Z', 'Toast'); await setLocalTimer(s, 'sess1', 's2', '2030-01-01T00:20:00Z', 'Tea'); await setLocalTimer(s, 'sess2', 's1', 'x', 'y');
  assert.deepEqual((await localTimers(s, 'sess1')).map(t => t.step), ['s1', 's2']);
  await clearLocalTimer(s, 'sess1', 's1');
  assert.deepEqual((await localTimers(s, 'sess1')).map(t => t.step), ['s2']);
});

test('without an owner nothing is started', async () => {
  const s = new Store(await openMemory(SCHEMA)); s.testEnv = testEnv();
  await assert.rejects(startSession(s, { lid: 'x', vid: 'y' }), /who you are/);
});
