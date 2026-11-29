import test from 'node:test';
import assert from 'node:assert/strict';
import { openMemory, cmp } from '../../src/feed_me/pwa/js/store/memory.js';
import { contract } from './contract.mjs';

for (const c of contract(openMemory, assert)) test(`memory adapter: ${c.name}`, c.run);

test("memory adapter orders keys as IndexedDB does: numbers, strings, then arrays, element by element", () => {
  assert.ok(cmp(1, 'a') < 0 && cmp('a', ['a']) < 0 && cmp(['a'], ['a', 'b']) < 0 && cmp(['a', 'b'], ['a', []]) < 0 && cmp(['b'], ['a', []]) > 0);
});
