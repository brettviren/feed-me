// The kitchen editor's store side: equipment with its own count and capacity, supply, cooks; and what planning makes of it.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { openMemory } from '../../src/feed_me/pwa/js/store/memory.js';
import { SCHEMA } from '../../src/feed_me/pwa/js/store/layout.js';
import { Store } from '../../src/feed_me/pwa/js/store/store.js';
import { testEnv } from '../../src/feed_me/pwa/js/core/env.js';
import * as K from '../../src/feed_me/pwa/js/store/kitchens.js';
import { prepare } from '../../src/feed_me/pwa/js/store/planning.js';

const TESTS = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');
async function open() {
  const s = new Store(await openMemory(SCHEMA));
  s.testEnv = testEnv({ start: '2026-01-02T00:00:00Z' });
  await s.ingest(fs.readFileSync(path.join(TESTS, 'fodder/data/ann.jsonl'), 'utf8').split('\n').filter(Boolean).map(l => JSON.parse(l)), { enqueue: false });
  await s.chooseUser((await s.users()).find(u => u.handle === 'ann').id);
  return s;
}
const lin = async (s, type, name) => (await s.db.scan('lineages', { index: 'type', lower: type, upper: type })).find(l => l.name === name);

test('a first kitchen is Home, and more can be made; names are unique', async () => {
  const s = await open();
  assert.deepEqual((await K.listKitchens(s)).map(k => k.name), ['Home']);
  await K.newKitchen(s, 'Cabin');
  assert.deepEqual((await K.listKitchens(s)).map(k => k.name), ['Cabin', 'Home']);
  await assert.rejects(K.newKitchen(s, 'Cabin'), /already a kitchen/);
  await assert.rejects(K.newKitchen(s, '  '), /needs a name/);
});

test('equipment keeps its own count and capacity, and the planner sees each unit', async () => {
  const s = await open();
  const k = (await K.listKitchens(s))[0], oven = await lin(s, 'equipment', 'Oven'), pan = await lin(s, 'equipment', 'Pie pan');
  await K.addEquipment(s, k.id, oven.lid, 1, 3);
  await K.addEquipment(s, k.id, oven.lid, 1, 1);
  await K.addEquipment(s, k.id, pan.lid, 2);
  await K.setCooks(s, k.id, '2');
  const rec = await K.getKitchen(s, k.id);
  assert.deepEqual(rec.equipment.map(e => [e.count ?? 1, e.capacity ?? null]), [[1, 3], [1, 1], [2, null]]);
  const pie = (await lin(s, 'recipe', 'Apple pie')).lid;
  const p = await prepare(s, pie, { kitchen: rec, scale: '4' });
  assert.equal(p.cooks, 2);
  const kind = Object.values(p.kinds).find(x => x.units.length === 2 && x.units[0].capacity === 3);
  assert.deepEqual(kind.units, [{ capacity: 3 }, { capacity: 1 }], 'the big oven first');
  await K.setEquipment(s, k.id, rec.equipment[1].eid, { capacity: '' });
  assert.equal(('capacity' in (await K.getKitchen(s, k.id)).equipment[1]), false);
  await K.removeEquipment(s, k.id, rec.equipment[0].eid);
  assert.equal((await K.getKitchen(s, k.id)).equipment[0].deleted, true);
});

test('refusals say why', async () => {
  const s = await open();
  const k = (await K.listKitchens(s))[0], oven = await lin(s, 'equipment', 'Oven');
  await assert.rejects(K.addEquipment(s, k.id, oven.lid, 'two'), /count is a whole number/);
  await assert.rejects(K.addEquipment(s, k.id, oven.lid, 1, '0'), /capacity is a whole number/);
  await assert.rejects(K.setCooks(s, k.id, 'many'), /cooks is a whole number/);
  await assert.rejects(K.addSupply(s, k.id, (await lin(s, 'ingredient', 'Flour')).lid, 'lots'), /quantity is/);
  await assert.rejects(K.addEquipment(s, k.id, '99999999-9999-4999-8999-999999999999'), /not on this device/);
});

test('supply: added, changed, removed; and the list derivation reads it', async () => {
  const s = await open();
  const k = (await K.listKitchens(s))[0], flour = await lin(s, 'ingredient', 'Flour');
  await K.addSupply(s, k.id, flour.lid, '1 kg');
  const rec = await K.getKitchen(s, k.id);
  assert.deepEqual(rec.supply[0].qty, { v: '1', u: 'kg' });
  await K.setSupply(s, k.id, rec.supply[0].eid, '250 g');
  assert.deepEqual((await K.getKitchen(s, k.id)).supply[0].qty, { v: '250', u: 'g' });
  await K.removeSupply(s, k.id, rec.supply[0].eid);
  assert.equal((await K.getKitchen(s, k.id)).supply[0].deleted, true);
});
