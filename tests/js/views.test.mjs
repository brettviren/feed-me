// The item pages' data, held to Python's pages.item (tests/vectors/pages.json): every recipe, menu, dish, meal, ingredient and equipment of
// the fodder libraries shows the same things.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { openMemory } from '../../src/feed_me/pwa/js/store/memory.js';
import { SCHEMA } from '../../src/feed_me/pwa/js/store/layout.js';
import { Store } from '../../src/feed_me/pwa/js/store/store.js';
import { vidOf } from '../../src/feed_me/pwa/js/core/canon.js';
import { itemView, resolveRef, qtyText, timeText } from '../../src/feed_me/pwa/js/store/views.js';

const TESTS = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');
const vectors = JSON.parse(fs.readFileSync(path.join(TESTS, 'vectors/pages.json'), 'utf8'));
const lines = f => fs.readFileSync(path.join(TESTS, f), 'utf8').split('\n').filter(Boolean).map(l => JSON.parse(l));

/** The same reduction tests/test_page_vectors.py makes of a Python page. */
function summary(p) {
  const out = {
    type: p.type, lid: p.lid, vid: p.vid, name: p.name, title: p.title, slug: p.slug, heads: p.heads.length, diverged: p.diverged, mine: p.mine, author: p.author.handle,
    tags: p.tags, description: p.description, notes: p.notes, links: p.links, credits: p.credits, history: p.history.map(h => h.vid), derived_from: p.derivedFrom.map(d => d.vid),
    filed: p.filed.map(f => ({ catalog: f.catalog, path: f.path, pinned: f.pinned, follow: f.follow })),
  };
  if (p.facts) {
    const f = p.facts;
    out.graph = {
      course: p.course, origin: p.origin, difficulty: p.difficulty,
      facts: { total_time: f.totalTime, active_time_text: f.activeTimeText, portions: f.portions, steps: f.steps, diet: f.diet, diet_known: f.dietKnown, declared: f.declared, ingredient_count: f.ingredientCount, allergens: f.allergens, animals: f.animals },
      ingredients: p.ingredients.map(i => ({ name: i.name, qty: i.qty, description: i.description, lid: i.lid, food: i.food })),
      equipment: p.equipment.map(e => ({ name: e.name, lid: e.lid, states: e.states })),
      steps: p.steps.map(s => ({ pkey: s.pkey, name: s.name, text: s.text, auto: s.auto, duration: s.durationText, active: s.activeText, inputs: s.inputs, outputs: s.outputs, equipment: s.equipment.map(e => e.name) })),
      products: p.products.map(x => ({ name: x.name, qty: x.qty, virtual: x.virtual, max_hold: x.maxHold })),
      members: p.members.map(m => ({ mkey: m.mkey, name: m.name, scale: m.scale })), of: p.of && p.of.name,
    };
  } else {
    out.kind = { fields: p.fields, nutrition: p.nutrition, canonical: p.canonical, equivalents: p.equivalents.map(e => ({ name: e.name, canonical: e.canonical })), used_by: p.usedBy.map(u => ({ name: u.name, qty: u.qty, type: u.type })) };
  }
  return out;
}

for (const [name, lib] of Object.entries(vectors.libraries)) {
  test(`every item of ${name} shows what Python shows`, async () => {
    const store = new Store(await openMemory(SCHEMA));
    for (const f of lib.files) await store.ingest(lines(f));
    assert.ok(lib.items.length > 5);
    const bad = [];
    for (const want of lib.items) {
      const page = await itemView(store, want.type, want.lid);
      try { assert.deepEqual(summary(page), want); } catch (e) { bad.push(`${want.type} ${want.name}: ${e.message.split('\n').slice(0, 14).join('\n')}`); }
    }
    assert.equal(bad.length, 0, `${bad.length} of ${lib.items.length} differ:\n${bad.slice(0, 2).join('\n---\n')}`);
  });
}

test('an item is found by its slug as well as its lineage ID; a wrong type or an unknown thing is not found', async () => {
  const store = new Store(await openMemory(SCHEMA));
  await store.ingest(lines('fodder/data/ann.jsonl'));
  const apple = vectors.libraries.ann.items.find(i => i.type === 'recipe' && i.slug);
  assert.equal(await resolveRef(store, 'recipe', apple.slug.split(':')[1]), apple.lid);
  assert.equal(await resolveRef(store, 'recipe', apple.lid), apple.lid);
  assert.equal(await resolveRef(store, 'ingredient', apple.lid), null);
  assert.equal(await resolveRef(store, 'recipe', 'nothing-here'), null);
  assert.equal(await itemView(store, 'recipe', apple.lid, 'sha256:' + '0'.repeat(64)), null);
});

test('an older version is shown as older, with the history; a version from a newer generation is held, not opened', async () => {
  const store = new Store(await openMemory(SCHEMA));
  const U = n => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`;
  const make = async (name, prev, extra = {}) => { const body = { type: 'recipe', schema: 1, lid: U(5), author: U(1), name, prev, ...extra }; return { kind: 'version', id: await vidOf(body), body }; };
  const v1 = await make('Tart', []), v2 = await make('Tart, better', [v1.id]);
  const future = await make('From later', [v2.id], { schema: 2, mystery: true });
  await store.ingest([v1, v2]);
  const old = await itemView(store, 'recipe', U(5), v1.id), cur = await itemView(store, 'recipe', U(5));
  assert.equal(old.isHead, false); assert.equal(old.name, 'Tart'); assert.equal(cur.isHead, true); assert.equal(cur.name, 'Tart, better');
  assert.deepEqual(cur.history.map(h => [h.name, h.current, h.shown]), [['Tart', false, false], ['Tart, better', true, true]]);
  await store.ingest([future]);
  const held = await itemView(store, 'recipe', U(5));
  assert.equal(held.unreadable, true); assert.equal(held.generation, 2); assert.equal(held.body, undefined);
});

test('amounts and times read as a person writes them', () => {
  assert.equal(qtyText({ v: '2', u: 'cup' }), '2 cup'); assert.equal(qtyText({ v: '4', u: 'each' }), '4');
  assert.equal(qtyText({ v: '0', u: 'to_taste' }), 'to taste'); assert.equal(qtyText(null), '');
  assert.equal(timeText(0), 'none stated'); assert.equal(timeText(4500), '1h15m');
});
