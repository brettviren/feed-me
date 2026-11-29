// The same catalog edits as tests/test_js_records.py makes with the Python library, printed as JSON (stamps and IDs reduced to order) for that test to compare.
import { openMemory } from '../../src/feed_me/pwa/js/store/memory.js';
import { SCHEMA } from '../../src/feed_me/pwa/js/store/layout.js';
import { Store } from '../../src/feed_me/pwa/js/store/store.js';
import * as C from '../../src/feed_me/pwa/js/store/catalogs.js';
import { testEnv } from '../../src/feed_me/pwa/js/core/env.js';

const L = n => `11111111-1111-4111-8111-${String(n).padStart(12, '0')}`;
const V = 'sha256:' + 'a'.repeat(64);
const s = new Store(await openMemory(SCHEMA));
s.testEnv = testEnv();
await s.createUser('cy');

const folders = {};
folders.desserts = await C.addFolder(s, 'Desserts');
folders.pies = await C.addFolder(s, 'Pies', folders.desserts);
folders.piesTop = await C.addFolder(s, 'Pies');
folders.pies2 = await C.addFolder(s, 'Pies', folders.desserts);
await C.addEntry(s, { lid: L(1) }, folders.pies);
await C.addEntry(s, { lid: L(2) }, folders.pies);
const pin = await C.addEntry(s, { lid: L(3), vid: V }, folders.desserts, { follow: true });
await C.addEntry(s, { lid: L(4) });
await C.move(s, folders.pies2, null);                  // beside "Pies" at the top: takes the next free slug
await C.renameFolder(s, folders.desserts, 'Sweet things');
await C.setFollow(s, pin, false);
await C.removeItem(s, folders.piesTop);
await C.addFolder(s, 'Soups', null, 'Weeknight');
await C.renameCatalog(s, 'weeknight', 'Quick dinners');
await C.move(s, folders.pies, folders.desserts);        // already there: a no-op that restamps

const out = {};
for (const c of await C.listCatalogs(s)) {
  const index = new Map((c.items || []).map((i, n) => [i.eid, n]));
  out[c.name] = { slug: c.slug, items: (c.items || []).map(i => ({ kind: i.kind, name: i.name ?? null, slug: i.slug ?? null, parent: i.parent ? index.get(i.parent) : null, target: i.target ? { lid: i.target.lid, ...(i.target.vid ? { vid: 'pin' } : {}) } : null, follow: !!i.follow, deleted: !!i.deleted })) };
}
console.log(JSON.stringify(out));
