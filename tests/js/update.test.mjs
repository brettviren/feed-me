import test from 'node:test';
import assert from 'node:assert/strict';
import { createUpdater, bannerVisible, autoApplyNow, PHASE } from '../../src/feed_me/pwa/js/ui/update.js';
import { Container, Worker } from './helpers.mjs';

const OLD = { version: '0.1.0', build: 'aaaaaaaaaaaa', built: '2026-11-29T14:02:00Z' };
const NEW = { version: '0.1.1', build: 'bbbbbbbbbbbb', built: '2026-11-30T09:15:00Z' };

function setup({ controlled = true } = {}) {
  const container = new Container({ controller: controlled ? {} : null });
  const reloads = [], flushed = [];
  const u = createUpdater({
    container, reload: () => reloads.push(1), beforeApply: async () => { flushed.push(1); }, timeout: 50, now: () => 1234,
  });
  return { container, u, reloads, flushed, newWorker: () => (container.next = new Worker(NEW, container)) };
}

test('no service worker: the page runs and says so', async () => {
  const u = createUpdater({ container: null, reload() {} });
  await u.init();
  assert.equal(u.state.phase, PHASE.UNSUPPORTED);
  await u.check();                       // nothing to do, no error
});

test('first install is not an update', async () => {
  const { u } = setup({ controlled: false });
  await u.init();
  assert.equal(u.state.phase, PHASE.CURRENT);
});

test('a newer build waits, says what it is, and is not applied by itself', async () => {
  const { u, container, reloads, newWorker } = setup();
  await u.init();
  newWorker();
  await u.check();
  assert.equal(u.state.phase, PHASE.AVAILABLE);
  assert.deepEqual(u.state.waiting, NEW);
  assert.equal(container.reg.waiting.received.includes('skip-waiting'), false);
  assert.equal(reloads.length, 0);
});

test('a check with nothing new is up to date and records when', async () => {
  const { u } = setup();
  await u.init();
  await u.check();
  assert.equal(u.state.phase, PHASE.CURRENT);
  assert.equal(u.state.checkedAt, 1234);
});

test('offline is a result: what runs keeps running, and a waiting build is not forgotten', async () => {
  const { u, container, newWorker } = setup();
  await u.init();
  container.offline = true;
  await u.check();
  assert.equal(u.state.phase, PHASE.OFFLINE);
  container.offline = false; newWorker();
  await u.check();
  assert.equal(u.state.phase, PHASE.AVAILABLE);
  container.offline = true;
  await u.check();
  assert.equal(u.state.phase, PHASE.AVAILABLE);   // still there
});

test('applying flushes first, asks the worker to take over, and reloads once it has', async () => {
  const { u, reloads, flushed, newWorker } = setup();
  await u.init(); newWorker(); await u.check();
  const done = u.apply();
  assert.equal(u.state.phase, PHASE.APPLYING);
  await done;
  await new Promise(r => setTimeout(r, 10));
  assert.deepEqual(flushed, [1]);
  assert.equal(reloads.length, 1);
});

test('a second apply or a stray controller change does not reload twice', async () => {
  const { u, container, reloads, newWorker } = setup();
  await u.init(); newWorker(); await u.check();
  await u.apply(); await u.apply();
  await new Promise(r => setTimeout(r, 10));
  container.dispatchEvent(new Event('controllerchange'));
  assert.equal(reloads.length, 1);
});

test('a controller change nobody asked for (another tab updated) does not reload this page', async () => {
  const { u, container, reloads } = setup();
  await u.init();
  container.dispatchEvent(new Event('controllerchange'));
  assert.equal(reloads.length, 0);
});

test('a worker that does not say what it is is still an update', async () => {
  const { u, container } = setup();
  await u.init();
  const w = new Worker(NEW, container); w.mute = true; container.next = w;
  await u.check();
  assert.equal(u.state.phase, PHASE.AVAILABLE);
  assert.equal(u.state.waiting.version, '?');
});

test('the banner never shows while cooking or over unsaved editing, and Later hides it', () => {
  const base = { phase: PHASE.AVAILABLE, route: 'home' };
  assert.equal(bannerVisible(base), true);
  assert.equal(bannerVisible({ ...base, route: 'cook' }), false);
  assert.equal(bannerVisible({ ...base, dirty: true }), false);
  assert.equal(bannerVisible({ ...base, later: true }), false);
  assert.equal(bannerVisible({ ...base, phase: PHASE.CURRENT }), false);
});

test('idle auto-apply is off unless asked, and never while cooking or editing', () => {
  const base = { enabled: true, phase: PHASE.AVAILABLE, route: 'home' };
  assert.equal(autoApplyNow(base), true);
  assert.equal(autoApplyNow({ ...base, enabled: false }), false);
  assert.equal(autoApplyNow({ ...base, route: 'cook' }), false);
  assert.equal(autoApplyNow({ ...base, dirty: true }), false);
  assert.equal(autoApplyNow({ ...base, phase: PHASE.CURRENT }), false);
});
