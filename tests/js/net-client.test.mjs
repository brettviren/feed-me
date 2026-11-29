// The protocol client: the rules of protocol.md 3, 4 and 10 that a frontend owns, and its conversations replayed from the Python backend's transcripts.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { Backend, ApiError, NetError, WrongBackend, Incompatible, chooseVersion } from '../../src/feed_me/pwa/js/net/client.js';
import { enroll, probe, makeDevice, safeToSend, explain, checkPending } from '../../src/feed_me/pwa/js/net/link.js';
import { openCredentials } from '../../src/feed_me/pwa/js/net/credentials.js';
import { openMemory } from '../../src/feed_me/pwa/js/store/memory.js';
import { replayFetch, scriptedFetch } from './fake-fetch.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const transcript = name => JSON.parse(fs.readFileSync(path.join(HERE, '..', 'vectors', 'protocol', `${name}.json`), 'utf8'));
const BASE = 'http://127.0.0.1:5001';
const PING = { protocol: { versions: [1], preferred: 1 }, backend_id: 'b-1', name: 'feed-me', software: 'feed-me 0', registration: 'invite', generation: 1 };
// the Python fake PWA derives its token from the device ID, so a recorded enrollment can be reproduced here
const deviceFor = id => { const token = 'fm_' + crypto.createHash('sha256').update('token:' + id).digest('hex').slice(0, 43); return { deviceId: id, token, credHash: crypto.createHash('sha256').update(token).digest('hex') }; };

// ---- the rules a frontend owns ---------------------------------------------------------------------------------------------------

test('a version is chosen from the backend’s list, and no common version is a clear refusal', () => {
  assert.equal(chooseVersion([1, 2, 3]), 1);
  assert.equal(chooseVersion([2, 3], [1, 2]), 2);
  assert.throws(() => chooseVersion([2, 3]), Incompatible);
});

test('every message carries the headers, a changing one its idempotency key, and the same key on a retry', async () => {
  const f = scriptedFetch(url => (url.endsWith('/ping') ? { body: PING, headers: { 'FM-Backend': 'b-1' } } : { body: {}, headers: { 'FM-Backend': 'b-1' } }));
  const b = new Backend({ base: BASE + '/', backendId: 'b-1', token: 'fm_secret', fetchFn: f, client: 'test/1' });
  await b.call('me');
  await b.call('device-rename', { device_id: 'd', label: 'x' }, { request: 'key-1' });
  await b.call('device-rename', { device_id: 'd', label: 'x' }, { request: 'key-1' });
  await b.call('device-rename', { device_id: 'd', label: 'y' }, { request: true });
  const posts = f.log.filter(l => l.init.method === 'POST');
  assert.equal(posts[0].url, `${BASE}/v1/me`);
  assert.deepEqual([posts[0].init.headers.Authorization, posts[0].init.headers['FM-Client'], posts[0].init.headers['FM-Generation'], posts[0].init.headers['FM-Request']], ['Bearer fm_secret', 'test/1', '1', undefined]);
  assert.equal(posts[1].init.headers['FM-Request'], 'key-1'); assert.equal(posts[2].init.headers['FM-Request'], 'key-1');
  assert.match(posts[3].init.headers['FM-Request'], /^[0-9a-f-]{36}$/); assert.notEqual(posts[3].init.headers['FM-Request'], 'key-1');
  assert.equal(f.log.filter(l => l.url.endsWith('/ping')).length, 1, 'the backend is checked once per session, not per message');
});

test('the credential is never sent to a backend that is not the one enrolled with', async () => {
  const f = scriptedFetch(url => (url.endsWith('/ping') ? { body: { ...PING, backend_id: 'someone-else' } } : { body: {} }));
  const b = new Backend({ base: BASE, backendId: 'b-1', token: 'fm_secret', fetchFn: f });
  await assert.rejects(b.call('me'), WrongBackend);
  assert.equal(f.log.filter(l => l.init.headers && l.init.headers.Authorization).length, 0, 'no request carried the credential');
});

test('an answer from another backend is discarded, even after the check passed', async () => {
  let n = 0;
  const f = scriptedFetch(url => (url.endsWith('/ping') ? { body: PING, headers: { 'FM-Backend': 'b-1' } } : { body: {}, headers: { 'FM-Backend': ++n > 1 ? 'impostor' : 'b-1' } }));
  const b = new Backend({ base: BASE, backendId: 'b-1', token: 't', fetchFn: f });
  await b.call('me');
  await assert.rejects(b.call('me'), WrongBackend);
});

test('errors are the error model: status, code, reason, and Retry-After', async () => {
  const f = scriptedFetch(url => (url.endsWith('/ping') ? { body: PING } : { status: 429, headers: { 'Retry-After': '30' }, body: { error: { code: 'rate-limited', reason: 'attempts', message: 'slow down', retry_after: null, problems: null } } }));
  const b = new Backend({ base: BASE, fetchFn: f });
  await assert.rejects(b.call('enroll', {}, { auth: false }), e => e instanceof ApiError && e.status === 429 && e.code === 'rate-limited' && e.reason === 'attempts' && e.retryAfter === 30);
});

test('no answer at all is a NetError, not a crash; a page that is not JSON is an error too', async () => {
  const dead = scriptedFetch(() => new TypeError('Failed to fetch'));
  await assert.rejects(new Backend({ base: BASE, fetchFn: dead }).ping(), NetError);
  const junk = scriptedFetch(() => ({ status: 502, body: '<html>bad gateway</html>' }));
  await assert.rejects(new Backend({ base: BASE, fetchFn: junk }).ping(), e => e instanceof ApiError && e.status === 502);
});

test('the clock skew is measured from FM-Time', async () => {
  let skew = null;
  const f = scriptedFetch(() => ({ body: PING, headers: { 'FM-Time': '2030-01-01T00:10:00Z' } }));
  await new Backend({ base: BASE, fetchFn: f, now: () => Date.parse('2030-01-01T00:00:00Z'), onTime: s => { skew = s; } }).ping();
  assert.equal(skew, 600000);
});

test('a backend that speaks only another protocol is Incompatible, and nothing credentialed is sent', async () => {
  const f = scriptedFetch(() => ({ body: { ...PING, protocol: { versions: [7], preferred: 7 } } }));
  const b = new Backend({ base: BASE, backendId: 'b-1', token: 't', fetchFn: f });
  await assert.rejects(b.call('me'), Incompatible);
  assert.equal(f.log.length, 1);
});

test('a credential goes only over https or to this machine', () => {
  for (const ok of ['https://feed.example/', 'http://127.0.0.1:5001', 'http://localhost:5001', 'http://[::1]:5001']) assert.equal(safeToSend(ok), true, ok);
  for (const bad of ['http://feed.example', 'http://192.168.1.5:5001', 'ftp://x', 'not a url', 'javascript:alert(1)']) assert.equal(safeToSend(bad), false, bad);
});

test('a new device makes its own secret and sends only the hash of it', async () => {
  const d = await makeDevice(), e = await makeDevice();
  assert.match(d.token, /^fm_[A-Za-z0-9_-]{43}$/);
  assert.equal(d.credHash, crypto.createHash('sha256').update(d.token).digest('hex'));
  assert.notEqual(d.token, e.token); assert.notEqual(d.deviceId, e.deviceId);
});

test('the credential store keeps one link, apart from the library, and clears it', async () => {
  const creds = await openCredentials({ open: openMemory });
  assert.equal(await creds.get(), null);
  await creds.save({ base: BASE, token: 'fm_x', backendId: 'b-1' });
  await creds.patch({ state: 'lost' });
  assert.deepEqual(await creds.get(), { base: BASE, token: 'fm_x', backendId: 'b-1', state: 'lost', id: 'current' });
  await creds.clear();
  assert.equal(await creds.get(), null);
});

test('a refusal to enroll is explained without saying which part was wrong', () => {
  assert.match(explain(new ApiError(403, { reason: 'bad-code' })), /may have been used, have expired/);
  assert.match(explain(new ApiError(429, { reason: 'attempts' }, 600)), /10 minutes/);
  assert.equal(explain(new NetError('offline')), 'offline');
});

// ---- conversations replayed from the Python backend ----------------------------------------------------------------------------

test('linking, as the Python backend recorded it: ping, enroll, a repeated enroll that is refused, me', async () => {
  const t = transcript('linking');
  const enrollBody = t[1].request.body;
  const f = replayFetch(t);
  const link = await enroll({ base: BASE, code: '<code>', uid: enrollBody.uid, handle: 'ann', label: 'phone', device: deviceFor(enrollBody.device_id), fetchFn: f });
  assert.equal(link.state, 'active'); assert.equal(link.account.handle, 'ann'); assert.equal(link.scope, 'full'); assert.equal(link.backendId, t[0].response.body.backend_id);
  assert.equal(link.token.startsWith('fm_'), true);
  const b = new Backend({ base: BASE, backendId: link.backendId, token: link.token, fetchFn: f });
  b.verified = true; b.version = 1;
  await assert.rejects(b.call('enroll', t[2].request.body, { auth: false }), e => e instanceof ApiError && e.status === 403 && e.reason === 'bad-code');
  const me = await b.call('me');
  assert.equal(me.account.handle, 'ann'); assert.deepEqual(me.subscriptions.map(s => s.id), ['own', 'shared']);
  assert.equal(f.remaining(), 0);
});

const IDEMPOTENT = new Set(['device-rename', 'invite-create', 'approval-decide', 'grant-offer', 'publish']);
const UNAUTHENTICATED = new Set(['enroll', 'register', 'recover']);

/** Drive a whole recorded conversation through the client: same requests out, and every answer comes back as data or as the right error. */
async function replay(name, { link = {} } = {}) {
  const t = transcript(name);
  const entries = t.filter(e => e.request && /^\/(ping$|v1\/)/.test(e.request.path));
  const f = replayFetch(entries);
  const b = new Backend({ base: BASE, fetchFn: f, backendId: entries[0].response.body.backend_id, token: 'fm_replayed', version: 1, verified: true, ...link });
  const outcomes = [];
  for (const e of entries) {
    const { method, path: p, body } = e.request;
    const want = e.response;
    try {
      const got = method === 'GET' ? await b.ping() : await b.call(p.replace(/^\/v1\//, ''), body ?? {}, { request: IDEMPOTENT.has(p.replace(/^\/v1\//, '')) ? true : null, auth: !UNAUTHENTICATED.has(p.replace(/^\/v1\//, '')) });
      assert.ok(want.status >= 200 && want.status < 300, `${p} answered ${want.status} but the client saw success`);
      assert.deepEqual(got, want.body, p);
      outcomes.push('ok');
    } catch (err) {
      assert.ok(err instanceof ApiError, `${p}: ${err}`);
      assert.equal(err.status, want.status, p); assert.equal(err.reason, want.body.error.reason, p); assert.equal(err.code, want.body.error.code, p);
      outcomes.push(err.status);
    }
  }
  assert.equal(f.remaining(), 0);
  return outcomes;
}

test('every recorded refusal in the error transcript comes back as the right ApiError', async () => {
  const out = await replay('errors');
  assert.deepEqual(out.filter(x => x !== 'ok').sort(), [400, 400, 400, 401, 409, 410]);
});

test('the approval conversation: pending, polled, approved', async () => {
  const t = transcript('approval');
  const tablet = t.slice(0, t.findIndex(e => e.note));
  const enrollBody = tablet[1].request.body;
  const f = replayFetch(tablet);
  const link = await enroll({ base: BASE, code: '<code>', uid: enrollBody.uid, handle: 'ann', label: 'tablet', device: deviceFor(enrollBody.device_id), fetchFn: f });
  assert.equal(link.state, 'pending'); assert.match(link.check, /^\d{4}$/); assert.ok(link.approval);
  const b = new Backend({ base: BASE, backendId: link.backendId, token: link.token, fetchFn: f }); b.verified = true; b.version = 1;
  await assert.rejects(b.call('me'), e => e.status === 403 && e.reason === 'pending-approval');
  const still = await checkPending(link, { backend: b });
  assert.equal(still.state, 'pending');
  const now = await checkPending(link, { backend: b });
  assert.equal(now.state, 'active');
});

test('what a person browses and searches in available content, replayed', async () => {
  const out = await replay('available');
  assert.ok(out.length >= 5 && out.every(x => x === 'ok'));
});
