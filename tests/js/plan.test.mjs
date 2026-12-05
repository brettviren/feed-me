// The solver agrees with Python's on every problem of tests/vectors/plan.json: the same starts, units, measures and diagnostics, to the second.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { solve, PlanError } from '../../src/feed_me/pwa/js/core/plan.js';

const TESTS = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');
const vectors = JSON.parse(fs.readFileSync(path.join(TESTS, 'vectors/plan.json'), 'utf8'));

test('every problem of the vectors has Python’s answer', () => {
  const wrong = [];
  for (const v of vectors) {
    let got;
    try { got = solve(structuredClone(v.problem)); } catch (e) { got = { error: e.message }; }
    if (JSON.stringify(got) !== JSON.stringify(v.result)) wrong.push({ name: v.name, want: v.result, got });
  }
  assert.deepEqual(wrong.slice(0, 1), [], `${wrong.length} of ${vectors.length} differ`);
});

test('a cycle is refused', () => {
  assert.throws(() => solve({ cooks: 1, tasks: [{ id: 'a', duration: 1, after: ['b'] }, { id: 'b', duration: 1, after: ['a'] }] }), PlanError);
});

test('there are enough vectors, of every kind', () => {
  assert.ok(vectors.length > 70);
  const codes = new Set(vectors.flatMap(v => v.result.diagnostics.map(d => d.code)));
  for (const c of ['too-many-cooks', 'deadlock', 'hold-exceeded']) assert.ok(codes.has(c), c);
});
