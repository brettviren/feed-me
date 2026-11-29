// The finalize plan agrees with Python's on the fodder, before and after small edits (tests/vectors/finalize.json): the same problems in the same words, and the
// same version ID for every version it would make.  Then a finalize that is run makes those versions, and a second finalize makes nothing.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { openMemory } from '../../src/feed_me/pwa/js/store/memory.js';
import { SCHEMA } from '../../src/feed_me/pwa/js/store/layout.js';
import { Store } from '../../src/feed_me/pwa/js/store/store.js';
import { testEnv } from '../../src/feed_me/pwa/js/core/env.js';
import { forkDraft, loadDraft, saveDraft, reviseDraft, planFinalize, finalize, listDrafts, createDraft, discardDraft, lineageInfo } from '../../src/feed_me/pwa/js/store/drafts.js';
import { schemas } from './schemas.mjs';

const TESTS = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');
const FILES = { ann: 'fodder/data/ann.jsonl', ben: 'fodder/data/ben.jsonl' };
const readLines = f => fs.readFileSync(path.join(TESTS, f), 'utf8').split('\n').filter(Boolean).map(l => JSON.parse(l));
const vectors = JSON.parse(fs.readFileSync(path.join(TESTS, 'vectors/finalize.json'), 'utf8'));
const V = 'sha256:' + 'a'.repeat(64);

async function open(lib) {
  const s = new Store(await openMemory(SCHEMA));
  s.testEnv = testEnv({ start: '2031-01-01T00:00:00Z' });
  const lines = readLines(FILES[lib]);
  await s.ingest(lines, { enqueue: false });
  await s.chooseUser((await s.users()).find(u => u.handle === lib).id);
  return s;
}

const simple = p => ({ ok: !p.problems.length, problems: p.problems, items: p.items.map(i => ({ lid: i.lid, type: i.type, name: i.name, action: i.action, vid: i.vid, reason: i.reason, own: i.own })) });

test('the finalize plan is Python’s on every case of the vectors', async () => {
  const groups = new Map();
  for (const c of vectors) { const k = `${c.lib}|${JSON.stringify(c.edits)}`; if (!groups.has(k)) groups.set(k, []); groups.get(k).push(c); }
  const wrong = [];
  for (const cases of groups.values()) {
    const { lib, edits } = cases[0];
    const s = await open(lib);
    const uid = await s.meta('uid');
    const lids = [...new Set([...(await s.db.scan('drafts')).map(d => d.lid), ...(await s.db.scan('lineages')).filter(l => l.author === uid).map(l => l.lid)])].sort();
    const { slugOf } = await import('../../src/feed_me/pwa/js/store/drafts.js');
    const expected = new Map(cases.map(c => [c.lid, c.plan]));
    const seen = [];
    for (const lid of lids) {
      const hasDraft = !!(await s.db.get('drafts', lid));
      if (!(await slugOf(s, lid)) && !hasDraft) continue;
      const info = await lineageInfo(s, lid);
      if (edits.length) {
        if (info.type === 'dish') continue;
        if (!(info.heads.length || hasDraft)) continue;
        const d = await reviseDraft(s, lid, schemas);
        let skip = false;
        for (const [kind, arg] of edits) {
          if (kind === 'set') d.set(arg);
          else {
            const food = (d.body.foods || []).find(f => 'ingredient' in f);
            if (!food) { skip = true; break; }
            d.retarget(food.pkey, arg === '$recipe' ? [...(await s.db.scan('lineages', { index: 'type', lower: 'recipe', upper: 'recipe' })).map(l => l.lid), ...(await s.db.scan('drafts')).filter(x => x.body.type === 'recipe').map(x => x.lid)].sort()[0] : arg);
          }
        }
        await saveDraft(s, d);
      }
      seen.push(lid);
      const got = simple(await planFinalize(s, lid, schemas));
      if (JSON.stringify(got) !== JSON.stringify(expected.get(lid))) wrong.push({ lib, edits: JSON.stringify(edits), lid, want: expected.get(lid), got });
    }
    assert.deepEqual(seen.sort(), [...expected.keys()].sort(), `${lib} ${JSON.stringify(edits)}: the same lineages are planned`);
  }
  assert.deepEqual(wrong.slice(0, 2), [], `${wrong.length} plans differ`);
});

test('finalizing makes the planned versions, moves the working copy’s base, and a second finalize makes nothing', async () => {
  const s = await open('ann');
  const lid = (await s.db.scan('lineages', { index: 'type', lower: 'recipe', upper: 'recipe' })).find(l => l.name === 'Apple pie').lid;
  const d = await reviseDraft(s, lid, schemas);
  assert.equal((await planFinalize(s, lid, schemas)).items.at(-1).action, 'unchanged', 'a fresh working copy has no changes');
  d.set({ description: 'Now with more apples.' });
  await saveDraft(s, d);
  const plan = await planFinalize(s, lid, schemas);
  assert.equal(plan.items.at(-1).action, 'revise');
  const done = await finalize(s, lid, schemas, { plan });
  assert.deepEqual(done.versions, [plan.items.at(-1).vid]);
  const head = await s.head(lid);
  assert.equal(head.id ?? head.vid, plan.items.at(-1).vid);
  assert.deepEqual(head.body.prev.length, 1);
  assert.equal((await loadDraft(s, lid, schemas)).base, head.vid, 'the working copy grew from the new version');
  assert.deepEqual((await finalize(s, lid, schemas)).versions, [], 'idempotent');
  assert.ok((await s.reasonsFor(head.vid)).includes('own'));
});

test('a new thing: made as a working copy with a name, finalized into a first version, and thrown away if it never had one', async () => {
  const s = await open('ann');
  const sugar = await createDraft(s, 'ingredient', 'Muscovado', schemas, { fields: { aisle: 'baking' } });
  assert.equal((await lineageInfo(s, sugar.lid)).heads.length, 0);
  assert.ok((await listDrafts(s)).some(d => d.name === 'Muscovado' && d.slug === 'ingredient:muscovado'));
  const plan = await planFinalize(s, sugar.lid, schemas);
  assert.deepEqual([plan.problems, plan.items.map(i => i.action)], [[], ['new']]);
  await finalize(s, sugar.lid, schemas);
  assert.equal((await s.getLineage(sugar.lid)).name, 'Muscovado');
  const gone = await createDraft(s, 'recipe', 'Nothing', schemas);
  await discardDraft(s, gone.lid);
  assert.equal(await s.db.get('drafts', gone.lid), undefined);
  assert.ok(!(await listDrafts(s)).some(d => d.name === 'Nothing'));
  const again = await createDraft(s, 'recipe', 'Nothing', schemas);
  assert.equal((await listDrafts(s)).find(d => d.lid === again.lid).slug, 'recipe:nothing', 'its name is free again');
});

test('a recipe that uses a thing with unfinished changes finalizes it too, unless told to pin its last version', async () => {
  const s = await open('ann');
  const uid = await s.meta('uid');
  const flour = (await s.db.scan('lineages', { index: 'type', lower: 'ingredient', upper: 'ingredient' })).find(l => l.name === 'Flour' && l.author === uid);
  const pie = (await s.db.scan('lineages', { index: 'type', lower: 'recipe', upper: 'recipe' })).find(l => l.name === 'Apple pie');
  const fd = await reviseDraft(s, flour.lid, schemas); fd.set({ description: 'Plain.' }); await saveDraft(s, fd);
  const pd = await reviseDraft(s, pie.lid, schemas); pd.set({ description: 'Pie.' }); await saveDraft(s, pd);
  const plan = await planFinalize(s, pie.lid, schemas);
  const changed = p => p.items.filter(i => ['Flour', 'Apple pie'].includes(i.name)).map(i => [i.name, i.action]);
  assert.deepEqual(changed(plan), [['Flour', 'revise'], ['Apple pie', 'revise']]);
  assert.match(plan.items.find(i => i.name === 'Flour').reason, /finalized because something that depends on it/);
  const pinned = await planFinalize(s, pie.lid, schemas, { choices: { [flour.lid]: 'head' } });
  assert.deepEqual(changed(pinned), [['Flour', 'unchanged'], ['Apple pie', 'revise']]);
});

test('only the author keeps a working copy, and nothing is made without a person', async () => {
  const s = await open('ann');
  const uid = await s.meta('uid');
  const other = (await s.db.scan('lineages')).find(l => l.author !== uid);
  if (other) await assert.rejects(reviseDraft(s, other.lid, schemas), /belongs to someone else/);
  const blank = new Store(await openMemory(SCHEMA)); blank.testEnv = testEnv();
  await assert.rejects(createDraft(blank, 'recipe', 'X', schemas), /who you are/);
  await assert.rejects(createDraft(s, 'pie', 'X', schemas), /unknown entity type/);
});

test('a fork is a new lineage of mine that cites what it copies, keeps its pins, and leaves the original alone', async () => {
  const s = await open('ben');
  const uid = await s.meta('uid');
  const theirs = (await s.db.scan('lineages', { index: 'type', lower: 'recipe', upper: 'recipe' })).find(l => l.author !== uid);
  const vid = theirs.heads[0], original = await s.getVersion(vid);
  const d = await forkDraft(s, vid, schemas, { name: 'Mine, adapted' });
  assert.notEqual(d.lid, theirs.lid);
  assert.deepEqual([d.body.author, d.body.from, d.body.name, 'prev' in d.body], [uid, [vid], 'Mine, adapted', false]);
  assert.deepEqual(d.body.foods.filter(f => f.ingredient).map(f => f.ingredient).sort(), original.body.foods.filter(f => f.ingredient).map(f => f.ingredient).sort(), 'the copy keeps the exact versions the original used');
  const plan = await planFinalize(s, d.lid, schemas);
  assert.deepEqual([plan.problems, plan.items.at(-1).action], [[], 'new']);
  await finalize(s, d.lid, schemas);
  assert.equal((await s.getVersion(vid)).vid, vid, 'the original is untouched');
  await assert.rejects(forkDraft(s, 'sha256:' + 'c'.repeat(64), schemas), /not on this device/);
});
