import test from 'node:test';
import assert from 'node:assert/strict';
import { parse, href } from '../../src/feed_me/pwa/js/ui/router.js';
import { label, short, formatBuilt } from '../../src/feed_me/pwa/js/ui/label.js';

test('routes mirror the backend paths', () => {
  assert.deepEqual(parse(''), { name: 'home', args: [], query: {} });
  assert.deepEqual(parse('#/'), { name: 'home', args: [], query: {} });
  assert.deepEqual(parse('#/recipe/apple-pie?v=3'), { name: 'recipe', args: ['apple-pie'], query: { v: '3' } });
  assert.deepEqual(parse('#/catalog/mine/dinner/mains').args, ['mine', 'dinner', 'mains']);
  assert.deepEqual(parse('#/search?q=apple%20pie').query, { q: 'apple pie' });
});

test('a malformed address is the home page, not an exception', () => {
  assert.equal(parse('#/recipe/%E0%A4%A').name, 'home');
});

test('href gives only a hash on this page', () => {
  assert.equal(href('recipe', 'apple pie'), '#/recipe/apple%20pie');
  assert.ok(href('javascript:alert(1)').startsWith('#/'));
});

test('the version label states version, build and date', () => {
  const v = { version: '0.1.0', build: 'a1b2c3d4e5f6', built: '2026-11-29T14:02:11Z' };
  assert.equal(label(v), 'feed-me 0.1.0 · build a1b2c3d4e5f6 · built 2026-11-29 14:02 UTC');
  assert.equal(short({ version: '0.1.1', build: 'bbbbbbbbbbbb', built: '2026-11-30T09:15:00Z' }), '0.1.1 · build bbbbbbbbbbbb · built 2026-11-30 09:15 UTC');
  assert.equal(formatBuilt('not a date'), 'not a date');
});
