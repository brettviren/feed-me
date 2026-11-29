// Keeping what others shared: copy, file, name, reconcile; and reconciliation held to the Python rows.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { openMemory } from '../../src/feed_me/pwa/js/store/memory.js';
import { SCHEMA, GENERATION } from '../../src/feed_me/pwa/js/store/layout.js';
import { Store } from '../../src/feed_me/pwa/js/store/store.js';
import { reconcile, ekeyOf } from '../../src/feed_me/pwa/js/store/reconcile.js';
import { planKeep, keep, dependencies } from '../../src/feed_me/pwa/js/store/adopt.js';
import { entriesFor, ensureCatalog } from '../../src/feed_me/pwa/js/store/catalogs.js';
import { loadReference } from '../../src/feed_me/pwa/js/store/reference.js';
import { search } from '../../src/feed_me/pwa/js/store/search.js';
import { testEnv } from '../../src/feed_me/pwa/js/core/env.js';
import { vidOf } from '../../src/feed_me/pwa/js/core/canon.js';

const TESTS = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');
const lines = f => fs.readFileSync(path.join(TESTS, f), 'utf8').split('\n').filter(Boolean).map(l => JSON.parse(l));
const fresh = async () => { const s = new Store(await openMemory(SCHEMA)); s.testEnv = testEnv(); return s; };

// ---- reconciliation, against the rows the Python library wrote -----------------------------------------------------------------------

for (const file of ['fodder/data/ann.jsonl', 'fodder/data/ben.jsonl', 'fodder/import/feed-me.jsonl']) {
  test(`reconciling ${file} from nothing gives the rows Python wrote`, async () => {
    const all = lines(file);
    const s = await fresh();
    await s.ingest(all.filter(l => l.kind === 'version' || (l.kind === 'record' && l.type === 'user')), { enqueue: false });
    const uid = all.find(l => l.type === 'user').id;
    const want = new Map(all.filter(l => l.kind === 'record' && l.type === 'equiv' && l.scope === uid).map(r => [r.member, r]));
    assert.ok(want.size > 5);
    const rows = await reconcile(s);
    assert.equal(rows.length, want.size);
    const got = new Map(rows.map(r => [r.member, r]));
    // the classes are the same: members are grouped together exactly when Python grouped them
    const classes = m => { const by = new Map(); for (const [k, r] of m) (by.get(r.canonical) || by.set(r.canonical, []).get(r.canonical)).push(k); return new Set([...by.values()].map(v => v.sort().join())); };
    assert.deepEqual([...classes(got)].sort(), [...classes(want)].sort());
    // which member is the canonical one depends on the order things arrived in (Python reconciled as a library grew): from nothing it is the same where
    // the history was simple, and always a member of the same class
    let same = 0;
    for (const [m, w] of want) { const g = got.get(m); assert.equal(g.profile, w.profile); if (g.canonical === w.canonical && g.method === w.method) same++; }
    if (!file.includes('ben')) assert.equal(same, want.size, 'identical where the library was made in one go');
    assert.equal((await reconcile(s)).length, 0, 'a second run writes nothing: rows already there are left alone');
  });
}

test('the equivalence key ignores case, accents, plurals and punctuation, and an ingredient’s declared animal source matters', async () => {
  const a = await ekeyOf({ type: 'ingredient', name: 'Tomatoes.', animal: 'none' }), b = await ekeyOf({ type: 'ingredient', name: 'tomato', animal: 'none' });
  assert.equal(a, b);
  assert.notEqual(a, await ekeyOf({ type: 'ingredient', name: 'tomato', animal: 'dairy' }));
  assert.notEqual(a, await ekeyOf({ type: 'ingredient', name: 'tomato' }));
  assert.equal(await ekeyOf({ type: 'recipe', name: 'x' }), null);
  assert.match(a, /^ekey:[0-9a-f]{64}$/);
});

// ---- keeping ------------------------------------------------------------------------------------------------------------------------

/** A device whose owner has their own Flour, and who was shared Ann's recipes (held for that reason). */
async function me() {
  const s = await fresh();
  await s.createUser('me');
  const uid = (await s.users())[0].id;
  const flourBody = { type: 'ingredient', schema: GENERATION, lid: '00000000-0000-4000-8000-0000000000f1', author: uid, name: 'Flour', aisle: 'baking', prev: [] };
  const mineFlour = { kind: 'version', id: await vidOf(flourBody), body: flourBody };
  await s.ingest([mineFlour], { reason: 'own' });
  await s.putRecord({ kind: 'record', type: 'slug', owner: uid, stamp: 's0', namespace: uid, name: 'ingredient:flour', lid: flourBody.lid });
  await reconcile(s);
  const ann = lines('fodder/data/ann.jsonl');
  await s.ingest(ann.filter(l => l.kind === 'version'), { reason: 'shared:ann', enqueue: false });
  const lidOf = name => ann.find(l => l.kind === 'version' && l.body.name === name).body.lid;
  const vidsOf = name => ann.filter(l => l.kind === 'version' && l.body.name === name).map(l => l.id);
  return { s, uid, mineFlour, lidOf, vidsOf };
}

test('keeping a recipe copies it and what it needs, files it where the grantor filed it, names it, and treats the same flour as one', async () => {
  const { s, uid, mineFlour, lidOf, vidsOf } = await me();
  const pick = { lid: lidOf('Apple pie'), vids: vidsOf('Apple pie'), path: ['Pies'] };
  const plan = await planKeep(s, [pick]);
  assert.equal(plan.chosen.length, 1); assert.equal(plan.chosen[0].name, 'Apple pie');
  assert.equal(plan.counts.recipe, 1); assert.ok(plan.counts.ingredient >= 3 && plan.counts.equipment >= 2);
  assert.deepEqual(plan.sameAs.map(x => [x.type, x.name, x.mine]), [['ingredient', 'Flour', 'Flour']], 'one of them is the same as mine');
  assert.deepEqual(plan.missing, []);
  const report = await keep(s, plan, { folder: ['From Ann'] });
  assert.equal(report.entries, 1); assert.ok(report.mapped >= 5);
  assert.ok((await s.reasonsFor(plan.chosen[0].vid)).includes('adopted'), 'held for good');
  const [entry] = await entriesFor(s, pick.lid);
  assert.deepEqual([entry.catalog, entry.pin, entry.follow], ['Mine', plan.chosen[0].vid, false]);
  const cat = await ensureCatalog(s, 'Mine');
  const folders = cat.items.filter(i => i.kind === 'folder');
  assert.deepEqual(folders.map(f => [f.name, f.slug]), [['From Ann', 'from-ann'], ['Pies', 'pies']]);
  assert.equal(cat.items.find(i => i.kind === 'entry').parent, folders[1].eid, 'filed in From Ann / Pies');
  assert.equal(folders[1].parent, folders[0].eid);
  const R = await loadReference(s);
  assert.equal(R.slugs.get('recipe:apple-pie'), pick.lid);
  assert.ok([...R.slugs.keys()].includes('ingredient:flour-2'), 'my own flour already has the name flour');
  const adoptedFlour = (await s.db.scan('versions', { index: 'type', lower: 'ingredient', upper: 'ingredient' })).find(v => v.name === 'Flour' && v.vid !== mineFlour.id).vid;
  assert.equal(R.canon.get(adoptedFlour), mineFlour.id, 'treated as the same as my flour');
  assert.equal((await search(s, 'in:Pies')).total, 1, 'and I can search what is filed in it');
  assert.equal((await search(s, 'in:"From Ann"')).total, 1, 'at any depth');
});

test('keeping twice files nothing twice; a kept version outlives the share; following is remembered', async () => {
  const { s, lidOf, vidsOf } = await me();
  const pick = { lid: lidOf('Apple pie'), vids: vidsOf('Apple pie'), path: [] };
  await keep(s, await planKeep(s, [pick]), { follow: true });
  const again = await planKeep(s, [pick]);
  assert.deepEqual(again.alreadyFiled, [pick.lid]);
  assert.equal((await keep(s, again)).entries, 0);
  assert.equal((await entriesFor(s, pick.lid)).length, 1);
  assert.equal((await entriesFor(s, pick.lid))[0].follow, true);
  for (const v of again.closure) await s.release(v, 'shared:*');                 // the grant goes
  assert.ok(await s.getVersion(again.chosen[0].vid), 'kept');
  assert.equal((await search(s, 'apple pie')).total, 1);
  const unkept = lidOf('Pie pan');
  assert.equal((await s.getLineage(unkept)) !== undefined, true, 'what it depends on was kept with it');
});

test('what is not on this device cannot be kept until it is, and nothing half-happens', async () => {
  const s = await fresh();
  await s.createUser('me');
  const ann = lines('fodder/data/ann.jsonl');
  const pie = ann.find(l => l.kind === 'version' && l.body.name === 'Apple pie');
  await s.ingest([pie], { reason: 'viewed', enqueue: false });                  // the recipe without its ingredients
  const plan = await planKeep(s, [{ lid: pie.body.lid, vids: [pie.id], path: [] }]);
  assert.ok(plan.missing.length >= 3);
  await assert.rejects(keep(s, plan), /not on this device/);
  assert.deepEqual(await entriesFor(s, pie.body.lid), []);
  assert.deepEqual(await s.reasonsFor(pie.id), ['viewed']);
});

test('a menu’s members and a dish’s recipe are dependencies', () => {
  const v = 'sha256:' + 'a'.repeat(64), w = 'sha256:' + 'b'.repeat(64);
  assert.deepEqual([...dependencies({ members: [{ recipe: v }, { recipe: 'a-lineage-id' }], of: w, foods: [{ ingredient: v }], steps: [{ equipment: [{ equipment: w }] }] })].sort(), [v, w]);
});

test('without an owner nothing is kept', async () => {
  const s = await fresh();
  await assert.rejects(keep(s, { chosen: [], closure: [], missing: [], fresh: 0 }), /who you are/);
});
