// The canonical form, tied to the Python implementation: the golden vectors, the frozen corpus and the import fodder must all hash to
// the IDs Python gave them.  This is the test that keeps the two implementations from drifting (docs/design/pwa.md 5).
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { canonicalString, vidOf, bidOf, checkCanonical, checkText, CanonError } from '../../src/feed_me/pwa/js/core/canon.js';

const HERE = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');   // tests/
const lines = file => fs.readFileSync(path.join(HERE, file), 'utf8').split('\n').filter(Boolean).map(l => JSON.parse(l));

test('every golden vector has the same canonical text and ID as Python', async () => {
  const cases = JSON.parse(fs.readFileSync(path.join(HERE, 'vectors/canon.json'), 'utf8'));
  assert.ok(cases.length >= 8);
  for (const c of cases) {
    const body = JSON.parse(c.input);
    assert.equal(canonicalString(body), c.canonical, c.name);
    assert.equal(await vidOf(body), c.vid, c.name);
  }
});

for (const file of ['corpus/g1/world.jsonl', 'fodder/import/feed-me.jsonl', 'fodder/import/open-recipe-archive.jsonl', 'fodder/data/ann.jsonl', 'fodder/data/ben.jsonl', 'fodder/data/cy.jsonl', 'fodder/data/hub.jsonl']) {
  test(`every version in ${file} has the ID Python gave its body`, async () => {
    const versions = lines(file).filter(o => o.kind === 'version');
    for (const v of versions) assert.equal(await vidOf(v.body), v.id, `${v.body.type} ${v.body.name || v.body.lid}`);
    assert.ok(versions.length > 0 || file.includes('open-recipe'), `${file} has versions`);
  });
}

test('every blob in the corpus has the ID of its bytes', async () => {
  for (const b of lines('corpus/g1/world.jsonl').filter(o => o.kind === 'blob')) {
    assert.equal(await bidOf(Buffer.from(b.data, 'base64')), b.bid);
  }
});

test('text rules: NFC, no carriage return, no trailing newline or whitespace, no lone surrogate', () => {
  assert.equal(checkText('plain'), null);
  assert.equal(checkText('café'), null);
  assert.match(checkText('café'), /NFC/);
  assert.match(checkText('a\rb'), /carriage/);
  assert.match(checkText('a\n'), /newline/);
  assert.match(checkText('a \nb'), /trailing/);
  assert.match(checkText('a\t'), /trailing/);
  assert.match(checkText('x\ud800y'), /surrogate/);
  assert.equal(checkText('line one\nline two'), null);
});

test('what has no canonical form is refused: null, floats, unsafe integers, bad text, odd types', () => {
  for (const bad of [{ a: null }, { a: 1.5 }, { a: 2 ** 53 }, { a: 'x\n' }, { 'k ': 1 }, { a: undefined }, { a: () => 1 }, { a: 10n }, { a: new Date(0) }, [1, [2, { b: null }]]]) {
    assert.ok(checkCanonical(bad).length > 0, String(typeof bad === "object" ? Object.keys(bad) : bad));
    assert.throws(() => canonicalString(bad), CanonError);
  }
  assert.deepEqual(checkCanonical({ a: [null] }).map(p => p.path), ['/a/0']);
  assert.equal(canonicalString({ a: 9007199254740991, b: -9007199254740991 }), '{"a":9007199254740991,"b":-9007199254740991}');
});

test('keys sort by UTF-16 code unit, not code point', () => {
  assert.equal(canonicalString({ '': 2, '𐀀': 1 }), '{"𐀀":1,"":2}');
});
