// The shopping derivation agrees with Python's on every case of tests/vectors/list.json.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { makeShopping } from '../../src/feed_me/pwa/js/core/shopping.js';
import { Q } from '../../src/feed_me/pwa/js/core/ratio.js';
import { schemas } from './schemas.mjs';

const TESTS = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');
const vectors = JSON.parse(fs.readFileSync(path.join(TESTS, 'vectors/list.json'), 'utf8'));
const sh = makeShopping(schemas.units);

test('derive: every case has Python’s items, covered and notes', () => {
  for (const v of vectors.derive) assert.deepEqual(sh.derive(v.demands, v.supply, v.aisles), v.result, v.name);
});
test('refresh: new, changed, gone, unchanged', () => {
  for (const v of vectors.refresh) assert.deepEqual(sh.refresh(v.stored, v.derived), v.result, v.name);
});
test('apply: what is added to the supply', () => {
  for (const v of vectors.apply) assert.deepEqual(sh.applyToSupply(v.supply, v.checked), v.result, v.name);
});
test('exact arithmetic and rounding', () => {
  const ing = { density: '0.5', grams_per: { each: '60' } };
  assert.ok(sh.convert(Q.of(2), 'cup', 'ml', ing).eq(Q.of('473.176473')));
  assert.ok(sh.convert(Q.of(1), 'each', 'g', ing).eq(60) && sh.convert(Q.of(1), 'each', 'g', {}) === null);
  assert.equal(new Q(1n, 3n).decimal(3, true), '0.334');
  assert.equal(new Q(1n, 3n).decimal(6, false), '0.333333');
  assert.equal(Q.of('5').div(2).decimal(3, true), '2.5');
});
