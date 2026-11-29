// The validator agrees with Python's: the same verdict on every damaged body of tests/vectors/validate.json, the same levels, and the same words for every
// level 2 problem (they are what the editor's checker line shows).
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { schemas } from './schemas.mjs';

const TESTS = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');
const FILES = { ann: 'fodder/data/ann.jsonl', ben: 'fodder/data/ben.jsonl', import: 'fodder/import/feed-me.jsonl' };
const cache = {};
const lines = (lib, kind) => (cache[lib + kind] ||= fs.readFileSync(path.join(TESTS, FILES[lib]), 'utf8').split('\n').filter(Boolean).map(l => JSON.parse(l)).filter(r => r.kind === kind));
const at = (b, p) => p.reduce((x, k) => x[k], b);

function apply(body, [kind, p, value]) {
  const b = structuredClone(body);
  if (kind === 'delete') delete at(b, p.slice(0, -1))[p[p.length - 1]];
  else if (kind === 'set') { if (p.length) at(b, p.slice(0, -1))[p[p.length - 1]] = value; else return value; }
  else if (kind === 'append') { const parent = at(b, p.slice(0, -1)), k = p[p.length - 1]; (parent[k] ||= []).push(value); }
  return b;
}

const vectors = JSON.parse(fs.readFileSync(path.join(TESTS, 'vectors/validate.json'), 'utf8'));

test('the validator gives Python’s verdict, levels and level 2 messages on every vector', () => {
  const wrong = [];
  for (const c of vectors) {
    let body = lines(c.lib, c.kind)[c.n].body;
    for (const op of c.ops) body = apply(body, op);
    const problems = schemas.validateBody(body, c.mode);
    const got = { ok: !problems.length, levels: [...new Set(problems.map(p => p.level))].sort() };
    if (got.levels.length === 1 && got.levels[0] === 2) got.level2 = problems.map(p => [p.path, p.message]);
    if (JSON.stringify(got) !== JSON.stringify(c.expect)) wrong.push({ lib: c.lib, kind: c.kind, n: c.n, mode: c.mode, ops: JSON.stringify(c.ops), want: c.expect, got });
  }
  assert.deepEqual(wrong.slice(0, 5), [], `${wrong.length} of ${vectors.length} differ`);
});

test('there are enough vectors of each kind to mean something', () => {
  assert.ok(vectors.length > 1500);
  for (const levels of [[], [1], [2]]) assert.ok(vectors.filter(v => JSON.stringify(v.expect.levels) === JSON.stringify(levels)).length > 200);
});
