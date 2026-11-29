// Menus, dishes and meals: the form-level edits make the bodies Python's make, refuse what Python refuses, and say so in the same words (tests/vectors/menus.json).
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { openMemory } from '../../src/feed_me/pwa/js/store/memory.js';
import { SCHEMA } from '../../src/feed_me/pwa/js/store/layout.js';
import { Store } from '../../src/feed_me/pwa/js/store/store.js';
import { testEnv } from '../../src/feed_me/pwa/js/core/env.js';
import * as E from '../../src/feed_me/pwa/js/store/edit.js';
import { loadReference } from '../../src/feed_me/pwa/js/store/reference.js';
import { schemas } from './schemas.mjs';

const TESTS = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');
const FILES = { ann: 'fodder/data/ann.jsonl', ben: 'fodder/data/ben.jsonl' };
const vectors = JSON.parse(fs.readFileSync(path.join(TESTS, 'vectors/menus.json'), 'utf8'));

async function open(lib) {
  const s = new Store(await openMemory(SCHEMA));
  s.testEnv = testEnv({ start: '2031-01-01T00:00:00Z' });
  await s.ingest(fs.readFileSync(path.join(TESTS, FILES[lib]), 'utf8').split('\n').filter(Boolean).map(l => JSON.parse(l)), { enqueue: false });
  await s.chooseUser((await s.users()).find(u => u.handle === lib).id);
  return s;
}

async function pick(s, token) {
  const [kind, name] = [token.slice(1, token.indexOf(':')), token.slice(token.indexOf(':') + 1)];
  const drafts = (await s.db.scan('drafts')).filter(d => d.body.type === kind).map(d => ({ lid: d.lid, name: d.body.name }));
  const lins = (await s.db.scan('lineages', { index: 'type', lower: kind, upper: kind })).map(l => ({ lid: l.lid, name: l.name }));
  const all = new Map([...lins, ...drafts].map(x => [x.lid, x]));            // the name of a lineage with a working copy is the working copy's
  return [...all.values()].filter(x => x.name === name).map(x => x.lid).sort()[0];
}
const resolve = async (s, v, names) => (typeof v === 'string' && v.startsWith('@') ? pick(s, v) : typeof v === 'string' && v.startsWith('$') ? names[v.slice(1)] : Array.isArray(v) ? Promise.all(v.map(x => resolve(s, x, names))) : v);
const norm = (v, news) => (typeof v === 'string' ? (news.has(v) ? '<new>' : v) : Array.isArray(v) ? v.map(x => norm(x, news)) : v && typeof v === 'object' ? Object.fromEntries(Object.entries(v).map(([k, x]) => [k, norm(x, news)])) : v);
const snake = v => (Array.isArray(v) ? v.map(snake) : v && typeof v === 'object' ? Object.fromEntries(Object.entries(v).map(([k, x]) => [k.replace(/[A-Z]/g, c => '_' + c.toLowerCase()), snake(x)])) : v);
const camel = s => s.replace(/_([a-z])/g, (_, c) => c.toUpperCase());
const camelKeys = o => Object.fromEntries(Object.entries(o).map(([k, v]) => [camel(k), v]));

/** Call the JS function that has the Python function's name, giving the arguments the places the JS signature wants. */
async function call(s, fn, a, k) {
  switch (fn) {
    case 'create_menu': { const { serve_minutes, ...rest } = k; return E.createMenu(s, a[0], a[1], schemas, { ...camelKeys(rest), ...(serve_minutes !== undefined ? { serveMinutes: serve_minutes } : {}) }); }
    case 'set_fields': return E.setFields(s, a[0], schemas, k);
    case 'add_member': return E.addMember(s, a[0], a[1], schemas, a[2] ?? null);
    case 'set_member_scale': return E.setMemberScale(s, a[0], a[1], a[2], schemas);
    case 'remove_member': return E.removeMember(s, a[0], a[1], schemas);
    case 'member_foods': return E.memberFoods(s, a[0]);
    case 'add_step': return E.addStep(s, a[0], a[1], a[2], schemas, camelKeys(k));
    case 'update_step': return E.updateStep(s, a[0], a[1], schemas, camelKeys(k));
    case 'remove_step': return E.removeStep(s, a[0], a[1], schemas);
    case 'update_food': return E.updateFood(s, a[0], a[1], schemas, camelKeys(k));
    case 'cook': { const { name, ...record } = k; return E.cook(s, a[0], schemas, { name: name ?? null, record: camelKeys(record) }); }
    case 'set_record': return E.setRecord(s, a[0], schemas, camelKeys(k));
    default: throw new Error(`no ${fn}`);
  }
}

for (const v of vectors) {
  test(`menus and dishes: ${v.name}`, async () => {
    const s = await open(v.lib);
    const names = {}, news = new Set();
    for (const [i, st] of v.steps.entries()) {
      const a = await Promise.all(st.args.map(x => resolve(s, x, names)));
      const k = Object.fromEntries(await Promise.all(Object.entries(st.kwargs).map(async ([key, x]) => [key, await resolve(s, x, names)])));
      const before = new Set((await s.db.scan('drafts')).map(d => d.lid));
      let res = null, error = null;
      try { res = await call(s, st.fn, a, k); } catch (e) { if (!(e instanceof E.EditError)) throw e; error = e.message; }
      for (const d of await s.db.scan('drafts')) if (!before.has(d.lid)) news.add(d.lid);
      if (st.as) names[st.as] = res;
      if (res === undefined) res = null;
      const target = typeof res === 'string' && await s.db.get('drafts', res) ? res : a.find(x => typeof x === 'string' && (news.has(x) || before.has(x)));
      const line = target && await s.db.get('drafts', target);
      const want = v.out[i];
      const where = `step ${i} (${st.fn})`;
      assert.equal(error, want.error, `${where}: the refusal`);
      assert.deepEqual(norm(snake(res), news), want.result, `${where}: the result`);
      const camelBack = x => x;
      assert.deepEqual(line ? norm(camelBack(await normalized(s, line.body)), news) : null, want.draft, `${where}: the body`);
    }
  });
}

async function normalized(s, body) { return schemas.normalize(body); }

test('a person is needed, and the working copy is not left half made when a menu is refused', async () => {
  const s = new Store(await openMemory(SCHEMA)); s.testEnv = testEnv();
  await assert.rejects(E.createMenu(s, 'X', [['y', null]], schemas), /who you are|no such/);
  const t = await open('ann');
  const before = (await t.db.scan('drafts')).length;
  await assert.rejects(E.createMenu(t, 'Wrong', [[await pick(t, '@menu:Dinner'), null]], schemas), /only recipes/);
  assert.equal((await t.db.scan('drafts')).length, before, 'nothing was left behind');
  assert.ok((await loadReference(t)).uid);
});
