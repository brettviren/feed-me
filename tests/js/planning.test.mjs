// Preparing a problem from a recipe, a scale and a kitchen, and the shopping derivation for sources, agree with Python's on the fodder (tests/vectors/prepare.json):
// the same problem task for task and allocation for allocation (capacity planning, rounds in series), the same plan, the same list.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { openMemory } from '../../src/feed_me/pwa/js/store/memory.js';
import { SCHEMA } from '../../src/feed_me/pwa/js/store/layout.js';
import { Store } from '../../src/feed_me/pwa/js/store/store.js';
import { testEnv } from '../../src/feed_me/pwa/js/core/env.js';
import { prepare } from '../../src/feed_me/pwa/js/store/planning.js';
import { solve } from '../../src/feed_me/pwa/js/core/plan.js';

const TESTS = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');
const FILES = { ann: 'fodder/data/ann.jsonl', ben: 'fodder/data/ben.jsonl' };
const vectors = JSON.parse(fs.readFileSync(path.join(TESTS, 'vectors/prepare.json'), 'utf8'));

async function open(lib) {
  const s = new Store(await openMemory(SCHEMA));
  s.testEnv = testEnv({ start: '2026-01-02T00:00:00Z' });
  await s.ingest(fs.readFileSync(path.join(TESTS, FILES[lib]), 'utf8').split('\n').filter(Boolean).map(l => JSON.parse(l)), { enqueue: false });
  await s.chooseUser((await s.users()).find(u => u.handle === lib).id);
  return s;
}
export async function lidOf(s, type, name) {
  const drafts = (await s.db.scan('drafts')).filter(d => d.body.type === type).map(d => ({ lid: d.lid, name: d.body.name }));
  const lins = (await s.db.scan('lineages', { index: 'type', lower: type, upper: type })).map(l => ({ lid: l.lid, name: l.name }));
  return [...new Map([...lins, ...drafts].map(x => [x.lid, x])).values()].filter(x => x.name === name).map(x => x.lid).sort()[0];
}

const stores = {};
const storeOf = async lib => (stores[lib] ||= await open(lib));

for (const [n, v] of vectors.filter(x => x.kind === 'plan').entries()) {
  test(`prepare and solve #${n}: ${v.of.name} x${v.scale} in ${v.kitchen ? v.kitchen.name : 'no kitchen'}`, async () => {
    const s = await storeOf(v.lib);
    if (v.kitchen) await s.putRecord(structuredClone(v.kitchen));
    const problem = await prepare(s, await lidOf(s, v.of.type, v.of.name), { kitchen: v.kitchen, scale: v.scale, cooks: v.cooks, style: v.style });
    assert.deepEqual(problem, v.problem);
    assert.deepEqual(solve(problem), v.result);
  });
}

for (const v of vectors.filter(x => x.kind === 'replan')) {
  test(`replan ${v.of.name}`, async () => {
    const s = await storeOf(v.lib);
    const lid = await lidOf(s, v.of.type, v.of.name);
    const full = await prepare(s, lid, { kitchen: v.kitchen });
    const ids = Object.fromEntries(full.tasks.filter(t => t.name).map(t => [t.name, t.id]));
    const problem = await prepare(s, lid, { kitchen: v.kitchen, done: v.done.map(n => ids[n]), running: Object.fromEntries(Object.entries(v.running).map(([n, sec]) => [ids[n], sec])) });
    assert.deepEqual(problem, v.problem);
    assert.deepEqual(solve(problem), v.result);
  });
}

import { makeShopping } from '../../src/feed_me/pwa/js/core/shopping.js';
import * as SL from '../../src/feed_me/pwa/js/store/shoplist.js';
import { schemas } from './schemas.mjs';

const shop = makeShopping(schemas.units);

for (const [n, v] of vectors.filter(x => x.kind === 'list').entries()) {
  test(`shopping list #${n}: ${v.sources.map(s => s.of.name).join(', ')} in ${v.kitchen ? v.kitchen.name : 'no kitchen'}`, async () => {
    const s = await storeOf(v.lib);
    if (v.kitchen) await s.putRecord(structuredClone(v.kitchen));
    const sources = v.sources.map(({ of, ...rest }) => rest);
    for (const [i, src] of sources.entries()) src.target = { lid: await lidOf(s, v.sources[i].of.type, v.sources[i].of.name) };
    assert.deepEqual(await SL.deriveList(s, shop, sources, v.kitchen), v.result);
  });
}

test('a stored list: made, edited, refreshed with its checks kept, and applied to the supply', async () => {
  const s = await open('ann');
  const flour = (await s.db.scan('lineages', { index: 'type', lower: 'ingredient', upper: 'ingredient' })).find(l => l.name === 'Flour');
  const uid = await s.meta('uid');
  const kitchen = { kind: 'record', type: 'kitchen', id: '00000000-0000-4000-8000-0000000000c1', owner: uid, created: '2026-01-01T00:00:00Z', stamp: '2026-01-01T00:00:00Z-0001-x', name: 'Home',
    members: [{ eid: '00000000-0000-4000-8000-0000000000c2', stamp: 'x', uid, role: 'owner' }],
    supply: [{ eid: '00000000-0000-4000-8000-0000000000c3', stamp: 'x', ingredient: { lid: flour.lid, vid: flour.heads[0] }, qty: { v: '100', u: 'g' } }] };
  await s.putRecord(kitchen);
  const pie = await lidOf(s, 'recipe', 'Apple pie');
  let rec = await SL.makeList(s, shop, 'Pie', [[pie, null]], { kitchen });
  const q = lid => rec.items.find(i => i.ingredient.lid === lid).qty;
  assert.equal(q(flour.lid).v, '150', '250 g less the 100 g in the kitchen');
  rec = await SL.editItem(s, rec, rec.items[0].eid, { checkedBy: uid });
  const edited = rec.items[1];
  rec = await SL.editItem(s, rec, edited.eid, { qty: { v: '9', u: edited.qty.u } });
  rec = { ...rec, sources: [{ ...rec.sources[0], scale: '2' }] };
  await s.putRecord({ ...rec, stamp: 'z' + rec.stamp });
  rec = await s.getRecord(rec.id);
  const diff = await SL.refreshList(s, shop, rec, { kitchen });
  assert.ok(diff.change.length >= 1 && diff.add.length === 0 && !diff.change.some(c => c.old.eid === edited.eid));
  await SL.refreshList(s, shop, rec, { kitchen, apply: true });
  rec = await s.getRecord(rec.id);
  assert.ok(rec.items[0].checked && rec.items[0].qty.v !== '', 'the tick survives a refresh');
  for (const i of rec.items) rec = await SL.editItem(s, await s.getRecord(rec.id), i.eid, { checkedBy: uid });
  const k2 = await SL.applyList(s, shop, await s.getRecord(rec.id), kitchen);
  const flourSupply = k2.supply.find(x => x.ingredient.lid === flour.lid);
  assert.equal(flourSupply.qty.v, String(100 + Number(rec.items.find(i => i.ingredient.lid === flour.lid).qty.v)));
  assert.ok((await s.getRecord(rec.id)).applied_at);
});

test('lists: sources added and changed bring the items with them, manual items stay, progress counts', async () => {
  const s = await open('ann');
  const uid = await s.meta('uid');
  const pie = await lidOf(s, 'recipe', 'Apple pie'), gobi = await lidOf(s, 'recipe', 'Aloo gobi');
  let rec = await SL.newList(s, shop, 'Week', { kitchen: null });
  assert.deepEqual(SL.progress(rec), { done: 0, total: 0 });
  rec = await SL.addSource(s, shop, rec, pie, '1');
  const n1 = rec.items.length;
  assert.ok(n1 >= 4);
  rec = await SL.addSource(s, shop, rec, pie, '1');
  assert.equal(rec.items.length, n1, 'the same recipe at the same scale is not added twice');
  rec = await SL.addSource(s, shop, rec, gobi, '1');
  assert.ok(rec.items.length > n1);
  const flour = (await s.db.scan('lineages', { index: 'type', lower: 'ingredient', upper: 'ingredient' })).find(l => l.name === 'Salt' || l.name === 'Flour');
  rec = await SL.addManual(s, rec, flour.lid, '1 kg', 'the good one');
  const manual = rec.items.find(i => i.manual);
  rec = await SL.editItem(s, rec, rec.items[0].eid, { checkedBy: uid });
  assert.deepEqual(SL.progress(rec), { done: 1, total: rec.items.length });
  const pieSrc = rec.sources.find(x => x.target.lid === pie);
  rec = await SL.changeSource(s, shop, rec, pieSrc.eid, '2');
  assert.ok(rec.items.some(i => i.manual && i.eid === manual.eid), 'what was added by hand stays');
  const before = rec.items.filter(i => !i.deleted).length;
  rec = await SL.changeSource(s, shop, rec, rec.sources.find(x => x.target.lid === gobi).eid, null);
  assert.ok(rec.items.filter(i => !i.deleted).length < before && rec.items.some(i => i.deleted), 'what only that recipe asked for is dropped, and stays dropped');
  assert.equal((await SL.listLists(s)).length, 1);
  await assert.rejects(SL.addManual(s, rec, flour.lid, 'lots'), /quantity is/);
});
