// The query language and the derived facts, tied to the Python engine by tests/vectors/search.json (written by tests/test_search_vectors.py).
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseQuery, toText, describe, parts, query, constrained, withFields } from '../../src/feed_me/pwa/js/core/query.js';
import { tokens, normalizeName, parseDur, fmtDur, slugify } from '../../src/feed_me/pwa/js/core/text.js';
import { indexRows, searchText } from '../../src/feed_me/pwa/js/core/indexrows.js';

const TESTS = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');
const vectors = JSON.parse(fs.readFileSync(path.join(TESTS, 'vectors/search.json'), 'utf8'));
const cases = Object.entries(vectors.libraries).flatMap(([lib, v]) => v.cases.map(c => ({ lib, ...c })));

test('every query reads back as Python reads it: understood-as line, description, parts', () => {
  assert.ok(cases.length > 70);
  for (const c of cases) {
    const { query: q, warnings } = parseQuery(c.query);
    assert.equal(toText(q), c.understood, `${c.lib}: ${c.query}`);
    assert.deepEqual(describe(q), c.describe, `${c.lib}: ${c.query}`);
    assert.deepEqual(parts(q).map(p => p[0]), c.parts, `${c.lib}: ${c.query}`);
    for (const w of warnings) assert.ok(c.warnings.includes(w), `${c.lib}: ${c.query}: warning ${w}`);
  }
});

test('the written form parses back to the same query', () => {
  for (const c of cases) {
    const { query: q } = parseQuery(c.query);
    assert.deepEqual(parseQuery(toText(q)).query, q, c.query);
  }
});

test('mistakes are warnings, not exceptions', () => {
  const { warnings } = parseQuery('diet:keto time<banana -time<5 -course:main course:brunch type:gadget tag:');   // a key with no value is just a word
  assert.equal(warnings.length, 6, warnings.join(' | '));
  assert.deepEqual(parseQuery('note:fast').query.text, 'note:fast');   // not one of ours: an ordinary word
});

test('times: strict and inclusive bounds, bare numbers are minutes', () => {
  assert.equal(parseQuery('time<45m').query.maxTime, 2699);
  assert.equal(parseQuery('time<=45m').query.maxTime, 2700);
  assert.equal(parseQuery('time>1h').query.minTime, 3601);
  assert.equal(parseQuery('time:90').query.maxTime, 5400);
  assert.equal(parseQuery('time>=1h30m').query.minTime, 5400);
});

test('constrained, fields joining a typed query', () => {
  assert.equal(constrained(parseQuery('apple pie').query), false);
  assert.equal(constrained(parseQuery('apple tag:x').query), true);
  assert.equal(constrained(parseQuery('type:ingredient').query), false);
  const q = withFields(parseQuery('apple tag:a').query, { tags: ['a', 'b'], diet: 'vegan', courses: [] });
  assert.deepEqual(q.tags, ['a', 'b']); assert.equal(q.diet, 'vegan');
});

test('words are found as the index finds them: letters and digits, lower case, no accents', () => {
  assert.deepEqual(tokens('Crème Brûlée, 2 cups—brown_sugar!'), ['creme', 'brulee', '2', 'cups', 'brown', 'sugar']);
  assert.deepEqual(tokens(''), []);
});

test('names compare as the reconciler compares them', () => {
  for (const [a, b] of [['Tomatoes.', 'tomato'], ['Brown  Sugar', 'brown sugar'], ['Cherries', 'cherry'], ['Peaches', 'peach'], ['Potatoes', 'potato'], ['Boxes', 'box'],
    ['Molasses', 'molasse'], ['Citrus', 'citrus'], ['Jalapeños', 'jalapeno']]) assert.equal(normalizeName(a), b, a);
  assert.equal(slugify('Brown sugar!'), 'brown-sugar');
});

test('durations', () => {
  assert.equal(parseDur('1h30m'), 5400); assert.equal(parseDur('90s'), 90); assert.equal(parseDur(''), null); assert.equal(parseDur('1x'), null);
  assert.equal(fmtDur(5400), '1h30m'); assert.equal(fmtDur(0), '0s'); assert.equal(fmtDur(3661), '1h1m1s');
});

test('index rows: words by field, uses, tags, and a recipe’s own numbers', () => {
  const body = { type: 'recipe', name: 'Apple pie', description: 'A pie', tags: ['dessert', 'dessert'], notes: 'Serve warm',
    foods: [{ pkey: 'f1', ingredient: 'sha256:aa', qty: { v: '2', u: 'cup' }, description: 'sliced' }, { pkey: 'f2', qty: { v: '8', u: 'portion' } }],
    steps: [{ pkey: 's1', text: 'Bake the pie', duration: 600, active: 120, in: [], out: ['f2'], equipment: [{ akey: 'a1', equipment: 'sha256:bb' }] }] };
  const r = indexRows(body);
  const t = (term, field) => r.terms.find(x => x.term === term && x.field === field);
  assert.equal(t('pie', 'name').n, 1); assert.equal(t('pie', 'text').n, 1); assert.equal(t('pie', 'description').n, 1);
  assert.ok(t('sliced', 'text') && t('serve', 'text') && t('warm', 'text'));
  assert.deepEqual(r.uses.map(u => [u.kind, u.ref, u.pkey, u.v, u.u]), [['ingredient', 'sha256:aa', 'f1', '2', 'cup'], ['equipment', 'sha256:bb', 's1/a1', null, null]]);
  assert.deepEqual(r.tags, ['dessert']);
  assert.deepEqual(r.facts, { time: 600, active: 120, steps: 1 });
  assert.equal(indexRows({ type: 'ingredient', name: 'Flour' }).facts, null);
  assert.equal(searchText(body).text, 'Bake the pie\nsliced\nServe warm');
});
