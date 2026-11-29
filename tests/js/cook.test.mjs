import test from 'node:test';
import assert from 'node:assert/strict';
import { cookSteps, statuses, view, currentStep, due, nextEnd, doneAction, doneEvent, fmtClock, remaining, isoPlus, waitSeconds, ordered } from '../../src/feed_me/pwa/js/core/cook.js';

// toast: s1 put bread in toaster (2 s hands-on, 30 s wait) -> f1 -> s2 butter it; s3 pours tea (auto partition between)
const body = {
  foods: [{ pkey: 'f1', name: 'toast' }, { pkey: 'f2', name: 'half' }, { pkey: 'f3', name: 'other half' }],
  steps: [
    { pkey: 's1', seq: 1, name: 'Toast', text: 'Toast the bread', duration: 1832, active: 32, in: [], out: ['f1'] },
    { pkey: 'sp', seq: 2, auto: true, duration: 0, in: ['f1'], out: ['f2', 'f3'] },
    { pkey: 's2', seq: 3, name: 'Butter', text: 'Butter it', duration: 60, active: 60, in: ['f2'], out: [] },
    { pkey: 's3', seq: 4, name: 'Tea', duration: 120, in: [], out: [] },
  ],
};
const T0 = '2026-03-01T12:00:00Z';

test('the steps a cook sees: automatic ones are left out and never block, waits are passive time', () => {
  const s = cookSteps(body);
  assert.deepEqual(s.map(x => [x.pkey, x.n, x.wait]), [['s1', 1, 1800], ['s2', 2, 0], ['s3', 3, 120]]);
  assert.deepEqual(s[1].producers, ['s1']);                          // through the automatic partition step
  assert.deepEqual(s[0].producers, []);
});

test('waits do not scale by default and scale by the recipe’s own exponent', () => {
  assert.equal(waitSeconds({ duration: 1800, active: 0 }, 4), 1800);
  assert.equal(waitSeconds({ duration: 1800, active: 0, scaling: { passive: '0.5' } }, 4), 3600);
  assert.equal(waitSeconds({ duration: 60, active: 60 }, 2), 0);
});

test('a step is open until its events say otherwise; the latest event wins; start reopens', () => {
  const steps = cookSteps(body);
  const ev = (step, kind, at, more = {}) => ({ step, kind, at, stamp: at, ...more });
  assert.equal(statuses(steps, []).get('s1').state, 'open');
  assert.equal(statuses(steps, [ev('s1', 'done', T0)]).get('s1').state, 'done');
  assert.equal(statuses(steps, [ev('s1', 'done', T0), ev('s1', 'start', isoPlus(T0, 5))]).get('s1').state, 'open');
  const w = statuses(steps, [ev('s1', 'wait', T0, { until: isoPlus(T0, 1800) })]).get('s1');
  assert.deepEqual([w.state, w.until], ['wait', '2026-03-01T12:30:00Z']);
  assert.equal(statuses(steps, [ev('s1', 'skip', T0)]).get('s1').state, 'skip');
  assert.equal(statuses(steps, [ev('nope', 'done', T0)]).size, 3);                              // an event for a step this recipe lacks is ignored
  assert.deepEqual(ordered([ev('a', 'done', '2026-03-01T12:00:02Z'), ev('a', 'start', '2026-03-01T12:00:01Z')]).map(e => e.kind), ['start', 'done']);   // merged from two devices
});

test('what is blocked, what is current, what is due, and when to wake', () => {
  const steps = cookSteps(body);
  const wait = { step: 's1', kind: 'wait', at: T0, stamp: T0, until: isoPlus(T0, 1800) };
  let v = view(steps, [wait]);
  assert.deepEqual(v.map(s => [s.pkey, s.state, s.blockedBy.map(b => b.pkey)]), [['s1', 'wait', []], ['s2', 'open', ['s1']], ['s3', 'open', []]]);
  assert.equal(currentStep(v).pkey, 's3');                           // the tea can be made while the toast toasts
  assert.deepEqual(due(v, isoPlus(T0, 1799)), []);
  assert.deepEqual(due(v, isoPlus(T0, 1800)).map(s => s.pkey), ['s1']);
  assert.equal(nextEnd(v), '2026-03-01T12:30:00Z');
  v = view(steps, [wait, { step: 's1', kind: 'done', at: isoPlus(T0, 1800), stamp: 'z' }]);
  assert.equal(currentStep(v).pkey, 's2'); assert.equal(nextEnd(v), null);
  assert.equal(currentStep(view(steps, [{ step: 's1', kind: 'skip', at: T0 }, { step: 's2', kind: 'done', at: T0 }, { step: 's3', kind: 'done', at: T0 }])), null);
});

test('Done says what it will do: start the wait, or just finish', () => {
  const [s1, s2, s3] = view(cookSteps(body), []);
  assert.equal(doneAction(s1).label, '✓ Done · start 30:00 timer');
  assert.equal(doneAction(s2).label, '✓ Done');
  assert.equal(doneAction({ state: 'open', wait: 1200, active: 0 }).label, 'Start 20:00 timer');
  assert.equal(doneAction({ state: 'wait', wait: 1800, active: 32 }).kind, 'done');                 // a step already waiting is finished, not restarted
  assert.deepEqual(doneEvent(s1, T0, isoPlus), { step: 's1', kind: 'wait', at: T0, until: '2026-03-01T12:30:00Z' });
  assert.deepEqual(doneEvent(s2, T0, isoPlus), { step: 's2', kind: 'done', at: T0 });
});

test('clock text and remaining time', () => {
  assert.equal(fmtClock(1800), '30:00'); assert.equal(fmtClock(65), '1:05'); assert.equal(fmtClock(3725), '1:02:05'); assert.equal(fmtClock(-3), '0:00');
  assert.equal(remaining('2026-03-01T12:30:00Z', T0), 1800); assert.equal(remaining(T0, '2026-03-01T12:00:09Z'), 0);
});
