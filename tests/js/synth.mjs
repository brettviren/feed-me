// A synthetic library for measuring: N recipes made from the fodder's 22, each with its own lineage, a distinct name and a correct ID.
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { vidOf } from '../../src/feed_me/pwa/js/core/canon.js';

const TESTS = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');

export const fodderLines = (file = 'fodder/import/feed-me.jsonl') =>
  fs.readFileSync(path.join(TESTS, file), 'utf8').split('\n').filter(Boolean).map(l => JSON.parse(l));

const uuid = n => `5e000000-0000-4000-8000-${String(n).padStart(12, '0')}`;

/** @returns {Promise<object[]>} `n` version lines of recipes */
export async function syntheticRecipes(n) {
  const templates = fodderLines().filter(l => l.kind === 'version' && l.body.type === 'recipe');
  const out = [];
  for (let i = 0; i < n; i++) {
    const t = templates[i % templates.length].body;
    const body = { ...t, lid: uuid(i), name: `${t.name} ${String(i).padStart(5, '0')}`, prev: [] };
    out.push({ kind: 'version', id: await vidOf(body), body });
  }
  return out;
}
