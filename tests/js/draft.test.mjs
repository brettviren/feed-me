// Draft editing makes the bodies Python's makes, refuses what Python refuses, and validates them with the same words (tests/vectors/draft.json).
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { Draft, DraftError } from '../../src/feed_me/pwa/js/core/draft.js';
import { testEnv } from '../../src/feed_me/pwa/js/core/env.js';
import { schemas } from './schemas.mjs';

const TESTS = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');
const vectors = JSON.parse(fs.readFileSync(path.join(TESTS, 'vectors/draft.json'), 'utf8'));
const AUTHOR = '1e2feb89-414c-443c-9027-c4d1c386bbc4', LID = '33333333-3333-4333-8333-333333333333';
const camel = s => s.replace(/_([a-z])/g, (_, c) => c.toUpperCase());
const camelKeys = o => Object.fromEntries(Object.entries(o).map(([k, v]) => [camel(k), v]));
const resolve = (v, names) => (typeof v === 'string' && v.startsWith('$') ? names[v.slice(1)] : Array.isArray(v) ? v.map(x => resolve(x, names)) : v);

/** Apply one vector operation the way Python's keyword arguments spell it. */
function call(d, { op, args, kwargs }, names) {
  const a = args.map(x => resolve(x, names)), k = Object.fromEntries(Object.entries(kwargs).map(([key, v]) => [key, resolve(v, names)]));
  switch (op) {
    case 'set': return d.set(k);
    case 'add_ingredient': return d.addIngredient(a[0], a[1], k);
    case 'add_food': return d.addFood(camelKeys(k));
    case 'add_step': return d.addStep(camelKeys(k));
    case 'add_alloc': return d.addAlloc(a[0], a[1], camelKeys(k));
    default: return d[camel(op)](...a);
  }
}

for (const v of vectors) {
  test(`draft: ${v.name}`, () => {
    const env = testEnv();
    const d = Draft.create(v.type, 'Thing', AUTHOR, LID, { keygen: env.key, usedKeys: v.used, normalize: schemas.normalize });
    const names = {};
    v.ops.forEach((o, i) => {
      let res = null, error = false;
      try { res = call(d, o, names); } catch (e) { if (!(e instanceof DraftError)) throw e; error = true; }
      if (o.as) names[o.as] = res;
      assert.equal(error, v.steps[i].error, `step ${i} (${o.op}): refused or not`);
      assert.deepEqual(d.snapshot(), v.steps[i].snapshot, `step ${i} (${o.op}): the body`);
    });
    const words = mode => { const b = d.snapshot(); if (mode === 'final') b.prev = []; return schemas.validateBody(b, mode); };
    for (const mode of ['draft', 'final']) {
      const want = v[mode], got = words(mode);
      assert.equal(got.length === 0, want.length === 0, `${mode}: valid or not`);
      assert.deepEqual([...new Set(got.map(p => p.level))], [...new Set(want.map(p => p[0]))], `${mode}: levels`);
      if (want.length && want.every(p => p[0] === 2)) assert.deepEqual(got.map(p => [p.level, p.path, p.message]), want, `${mode}: level 2 messages`);
    }
  });
}
