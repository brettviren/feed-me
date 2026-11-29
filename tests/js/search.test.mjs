// Search over the local store, held to the Python engine: for every query of tests/vectors/search.json the same understood-as line, the
// same warnings, the same total and the same set of hits, each with the same why and derived facts.  Keyword RANK may differ (own weights).
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { openMemory } from '../../src/feed_me/pwa/js/store/memory.js';
import { SCHEMA } from '../../src/feed_me/pwa/js/store/layout.js';
import { Store } from '../../src/feed_me/pwa/js/store/store.js';
import { search } from '../../src/feed_me/pwa/js/store/search.js';
import { whoAmI } from '../../src/feed_me/pwa/js/store/reference.js';
import { toText } from '../../src/feed_me/pwa/js/core/query.js';

const TESTS = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');
const vectors = JSON.parse(fs.readFileSync(path.join(TESTS, 'vectors/search.json'), 'utf8'));
const lines = f => fs.readFileSync(path.join(TESTS, f), 'utf8').split('\n').filter(Boolean).map(l => JSON.parse(l));

async function load(files) {
  const s = new Store(await openMemory(SCHEMA));
  for (const f of files) { const sum = await s.ingest(lines(f)); assert.deepEqual(sum.rejected, [], f); }
  return s;
}

const factsRow = f => f && {
  total_time: f.totalTime, active_time: f.activeTime, steps: f.steps, diet: f.diet, declared: f.declared, total: f.total,
  animals: [...f.animals].sort(), allergens: [...f.allergens].sort(), ingredients: [...new Set(f.ingredients.map(i => i.kind.name))].sort(),
  equipment: [...new Set(f.equipment.map(e => e.kind.name))].sort(), portions: f.portions,
};

for (const [name, lib] of Object.entries(vectors.libraries)) {
  test(`search over ${name} gives Python's answers: reading, warnings, hits and their facts`, async () => {
    const store = await load(lib.files);
    assert.equal(await whoAmI(store), lib.uid, 'whose library');
    const bad = [];
    for (const c of lib.cases) {
      const r = await search(store, c.query, { limit: 100000 });
      const label = `${name}: ${JSON.stringify(c.query)}`;
      try {
        assert.equal(toText(r.query), c.understood, 'understood');
        assert.deepEqual([...r.warnings].sort(), c.warnings, 'warnings');
        assert.equal(r.total, c.total, 'total');
        const got = r.hits.map(h => ({ vid: h.vid, lid: h.lid, type: h.type, name: h.name, why: [...h.why].sort(), facts: factsRow(h.facts) })).sort((a, b) => (a.vid < b.vid ? -1 : 1));
        assert.deepEqual(got, c.hits, 'hits');
        assert.deepEqual(r.relaxed, c.relaxed, 'relaxed');
      } catch (e) { bad.push(`${label}: ${e.message.split('\n').slice(0, 12).join('\n')}`); }
    }
    assert.equal(bad.length, 0, `${bad.length} of ${lib.cases.length} queries differ:\n${bad.slice(0, 3).join('\n---\n')}`);
  });
}
