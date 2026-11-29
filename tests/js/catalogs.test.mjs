// The catalog editor's store side: filing, folders, slugs, moving, removing, and the refusals.  (Equality with the Python library is
// tests/test_js_records.py.)
import test from 'node:test';
import assert from 'node:assert/strict';
import { openMemory } from '../../src/feed_me/pwa/js/store/memory.js';
import { SCHEMA } from '../../src/feed_me/pwa/js/store/layout.js';
import { Store } from '../../src/feed_me/pwa/js/store/store.js';
import * as C from '../../src/feed_me/pwa/js/store/catalogs.js';
import { testEnv } from '../../src/feed_me/pwa/js/core/env.js';
import { GENERATION } from '../../src/feed_me/pwa/js/store/layout.js';
import { vidOf } from '../../src/feed_me/pwa/js/core/canon.js';

const fresh = async () => { const s = new Store(await openMemory(SCHEMA)); s.testEnv = testEnv(); await s.createUser('cy'); return s; };
const L = n => `11111111-1111-4111-8111-${String(n).padStart(12, '0')}`;

test('nothing can be filed before there is a person', async () => {
  const s = new Store(await openMemory(SCHEMA)); s.testEnv = testEnv();
  await assert.rejects(C.ensureCatalog(s), /who you are/);
});

test('filing under a path makes the folders once, with slugs that are unique among siblings, and does not file twice', async () => {
  const s = await fresh();
  const eids = await C.fileMany(s, [L(1), L(2)], ['Dessert', 'Pies']);
  assert.equal(eids.length, 2);
  assert.deepEqual(await C.fileMany(s, [L(1), L(3)], ['Dessert', 'Pies']), [(await C.entriesFor(s, L(3)))[0].eid], 'L1 is already there; only L3 is new');
  const [mine] = await C.listCatalogs(s);
  assert.deepEqual(mine.items.filter(i => i.kind === 'folder').map(f => [f.name, f.slug]), [['Dessert', 'dessert'], ['Pies', 'pies']]);
  await C.addFolder(s, 'Pies', null);
  await C.addFolder(s, 'Pies', mine.items.find(i => i.name === 'Dessert').eid);
  const after = (await C.listCatalogs(s))[0];
  assert.deepEqual(after.items.filter(i => i.kind === 'folder').map(f => f.slug), ['dessert', 'pies', 'pies', 'pies-2'], 'the same slug under another parent is free; beside Pies it is not');
  assert.deepEqual(C.folderPaths(after).map(p => p.path), ['Dessert', 'Dessert/Pies', 'Dessert/Pies', 'Pies']);
});

test('a catalog is found by its slug, which survives a rename; two catalogs cannot share a name', async () => {
  const s = await fresh();
  await C.ensureCatalog(s, 'Weeknight dinners');
  const cat = await C.catalogByRef(s, 'weeknight-dinners');
  assert.equal(cat.name, 'Weeknight dinners');
  await C.renameCatalog(s, 'weeknight-dinners', 'Quick');
  assert.equal((await C.catalogByRef(s, 'weeknight-dinners')).name, 'Quick', 'same address');
  await C.ensureCatalog(s, 'Mine');
  await assert.rejects(C.renameCatalog(s, 'mine', 'Quick'), /already a catalog named/);
  await assert.rejects(C.renameCatalog(s, 'nope', 'X'), /no catalog/);
});

test('moving: into a folder, to the top, never into itself or a folder of another catalog; a moved folder takes a free slug', async () => {
  const s = await fresh();
  const a = await C.addFolder(s, 'A'), b = await C.addFolder(s, 'B', a), c = await C.addFolder(s, 'B');
  await assert.rejects(C.move(s, a, b), /into itself/);
  await assert.rejects(C.move(s, a, a), /into itself/);
  await assert.rejects(C.move(s, a, 'nope'), /not in this catalog/);
  await assert.rejects(C.move(s, 'nope', null), /no such/);
  await C.move(s, b, null);
  const items = (await C.listCatalogs(s))[0].items;
  assert.equal(items.find(i => i.eid === b).slug, 'b-2', 'beside the other B at the top');
  assert.equal(items.find(i => i.eid === c).slug, 'b');
});

test('removing a folder removes what is inside it and nothing else; versions are untouched', async () => {
  const s = await fresh();
  const f = await C.addFolder(s, 'Old'), g = await C.addFolder(s, 'Older', f);
  await C.addEntry(s, { lid: L(1) }, g); const keep = await C.addEntry(s, { lid: L(2) });
  await C.removeItem(s, f);
  const cat = (await C.listCatalogs(s))[0];
  assert.deepEqual(cat.items.filter(i => i.deleted).length, 3);
  assert.deepEqual((await C.entriesFor(s, L(1))), []);
  assert.deepEqual((await C.entriesFor(s, L(2))).map(e => e.eid), [keep]);
  await assert.rejects(C.removeItem(s, 'nope'), /no such/);
  const rows = await C.level(s, cat, null);
  assert.deepEqual(rows.map(r => r.eid), [keep], 'a removed folder is not shown');
});

test('follow and repin: pins move only to versions of the same lineage', async () => {
  const s = await fresh();
  const uid = (await s.users())[0].id;
  const body = n => ({ type: 'ingredient', schema: GENERATION, lid: L(9), author: uid, name: 'Salt', prev: n ? [n] : [] });
  const v1 = { kind: 'version', id: await vidOf(body(0)), body: body(0) };
  await s.ingest([v1], { reason: 'own' });
  const b2 = body(v1.id), v2 = { kind: 'version', id: await vidOf(b2), body: b2 };
  await s.ingest([v2], { reason: 'own' });
  const e = await C.addEntry(s, { lid: L(9), vid: v1.id });
  await C.setFollow(s, e, true);
  assert.equal((await C.entriesFor(s, L(9)))[0].follow, true);
  await C.repin(s, e, v2.id);
  assert.equal((await C.entriesFor(s, L(9)))[0].pin, v2.id);
  await C.setFollow(s, e, false);
  assert.equal((await C.entriesFor(s, L(9)))[0].follow, false);
  await assert.rejects(C.repin(s, e, 'sha256:' + 'b'.repeat(64)), /not a version of the same/);
  const level = await C.level(s, (await C.listCatalogs(s))[0], null);
  assert.deepEqual([level[0].name, level[0].type, level[0].held], ['Salt', 'ingredient', true]);
});

test('folders are found by the slugs of an address, and an unknown slug is nothing', async () => {
  const s = await fresh();
  await C.fileMany(s, [L(1)], ['Dessert', 'Cooked pies']);
  const cat = (await C.listCatalogs(s))[0];
  assert.equal(C.folderBySlugs(cat, []).eid, null, 'the top');
  assert.equal(C.folderBySlugs(cat, ['dessert', 'cooked-pies']).name, 'Cooked pies');
  assert.equal(C.folderBySlugs(cat, ['dessert', 'nope']), null);
});
