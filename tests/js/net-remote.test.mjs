// Search, browsing, opening one recipe and Load all, over the Python backend's recorded answers.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { openMemory } from '../../src/feed_me/pwa/js/store/memory.js';
import { SCHEMA } from '../../src/feed_me/pwa/js/store/layout.js';
import { Store } from '../../src/feed_me/pwa/js/store/store.js';
import { search as localSearch } from '../../src/feed_me/pwa/js/store/search.js';
import { itemView } from '../../src/feed_me/pwa/js/store/views.js';
import { Backend } from '../../src/feed_me/pwa/js/net/client.js';
import { search, listCatalogs, openLevel, openRemote, loadAll, unload } from '../../src/feed_me/pwa/js/net/remote.js';
import { scriptedFetch } from './fake-fetch.mjs';
import { testEnv } from '../../src/feed_me/pwa/js/core/env.js';

const T = JSON.parse(fs.readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'vectors', 'protocol', 'available.json'), 'utf8'));
const answer = (p, n = 0) => T.filter(e => e.request.path === p)[n].response;
const ID = 'py-hub';

/** A backend that answers each message with what the Python backend recorded for it (matched by message and, where it matters, by body). */
function recorded() {
  const f = scriptedFetch((url, init) => {
    const p = new URL(url).pathname, h = { 'FM-Backend': ID };
    if (p === '/ping') return { body: { protocol: { versions: [1] }, backend_id: ID, limits: {} }, headers: h };
    const body = JSON.parse(init.body);
    const hit = T.find(e => e.request.path === p && (p !== '/v1/catalog' || JSON.stringify(e.request.body.path || []) === JSON.stringify(body.path || [])));
    if (p === '/v1/get') {
      const have = new Set(body.have || []);
      const lines = hit.response.body.lines.filter(l => !have.has(l.id) && (body.vids.includes(l.id) || body.closure));
      return { body: { ...hit.response.body, lines }, headers: h };
    }
    return { status: hit.response.status, body: hit.response.body, headers: h };
  });
  return { f, backend: new Backend({ base: 'http://127.0.0.1:5001', backendId: ID, token: 't', fetchFn: f, version: 1, verified: true }) };
}
const fresh = async () => { const s = new Store(await openMemory(SCHEMA)); s.testEnv = testEnv(); return s; };

test('search of available content comes back labelled, with why and a snippet, and is paged by the caller', async () => {
  const { backend } = recorded();
  const r = await search(backend, 'apple pie time<2h', { scope: ['available'], limit: 10 });
  assert.equal(r.total, 1); assert.equal(r.hits[0].source, 'available'); assert.equal(r.hits[0].owner.handle, 'ann'); assert.ok(r.hits[0].why.length);
});

test('catalogs, then one level at a time, with what is below', async () => {
  const { backend, f } = recorded();
  const cs = await listCatalogs(backend, 'available');
  assert.equal(cs.catalogs[0].name, 'Mine');
  const top = await openLevel(backend, cs.catalogs[0].id);
  assert.equal(top.nodes[0].kind, 'folder'); assert.ok(top.below.entries >= 1 && top.below.bytes > 0);
  const level = await openLevel(backend, cs.catalogs[0].id, ['pies']);
  assert.equal(level.nodes[0].kind, 'entry');
  assert.equal(f.log.filter(l => l.url.endsWith('/get')).length, 0, 'browsing fetches no recipes');
});

test('opening one recipe fetches it with what it depends on, held as viewed, and it can then be read and searched like anything local', async () => {
  const { backend } = recorded();
  const store = await fresh();
  const vid = answer('/v1/catalog-entries').body.entries[0].vid;
  const r = await openRemote(backend, store, vid);
  assert.deepEqual(r.denied, []); assert.equal(r.rejected.length, 0);
  assert.deepEqual(await store.reasonsFor(vid), ['viewed']);
  assert.equal((await store.counts()).lineagesByType.recipe, 1);
  assert.equal((await localSearch(store, 'apple pie')).total, 1);
  const lid = (await store.getVersion(vid)).lid;
  assert.equal((await itemView(store, 'recipe', lid)).name, 'Apple pie');
  const again = await openRemote(backend, store, vid);
  assert.equal(again.fetched, 0, 'already here: nothing fetched');
});

test('Load all fetches everything at or below a level, holds it as mirrored, does not fetch twice, and Unload takes back only that', async () => {
  const { backend, f } = recorded();
  const store = await fresh();
  const cid = answer('/v1/catalogs').body.catalogs[0].id;
  const progress = [];
  const r = await loadAll(backend, store, cid, [], { onProgress: p => progress.push(p) });
  assert.equal(r.total, 1); assert.equal(r.reason, `mirrored:${cid}`); assert.ok(r.fetched >= 3, 'the recipe, the flour and the pan');
  assert.deepEqual(progress.at(-1), { done: 1, total: 1, fetched: r.fetched });
  const vid = answer('/v1/catalog-entries').body.entries[0].vid;
  assert.deepEqual(await store.reasonsFor(vid), [`mirrored:${cid}`]);
  const gets = f.log.filter(l => l.url.endsWith('/get')).length;
  const r2 = await loadAll(backend, store, cid, []);
  assert.equal(r2.fetched, 0); assert.equal(f.log.filter(l => l.url.endsWith('/get')).length, gets, 'Load all again asks the backend for nothing it already sent');
  // I keep one version for myself: Unload must not take it
  const flour = (await store.db.scan('versions', { index: 'type', lower: 'ingredient', upper: 'ingredient' }))[0];
  await store.ingest([{ kind: 'version', id: flour.vid, body: JSON.parse(flour.text) }], { reason: 'adopted', enqueue: false });
  const removed = await unload(store, cid);
  assert.equal(removed, 2, 'the recipe and the pan go');
  assert.ok(await store.getVersion(flour.vid)); assert.equal(await store.getVersion(vid), null);
  assert.equal((await store.counts()).lineagesByType.recipe, undefined);
});

test('Load all can be stopped between batches', async () => {
  const { backend } = recorded();
  const store = await fresh();
  const r = await loadAll(backend, store, answer('/v1/catalogs').body.catalogs[0].id, [], { shouldStop: () => true });
  assert.equal(r.done, 0); assert.equal((await store.counts()).versions, 0);
});
