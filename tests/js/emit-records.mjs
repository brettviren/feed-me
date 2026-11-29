// Writes records the way the PWA does and prints them as JSONL, for tests/test_js_records.py to hold to the Python schema and library.
// Usage: node tests/js/emit-records.mjs <fodder jsonl>   (prints only what was written on top of it)
import fs from 'node:fs';
import { openMemory } from '../../src/feed_me/pwa/js/store/memory.js';
import { SCHEMA } from '../../src/feed_me/pwa/js/store/layout.js';
import { Store } from '../../src/feed_me/pwa/js/store/store.js';
import { addTag, setRating, saveNote, removeAnnotation } from '../../src/feed_me/pwa/js/store/yours.js';
import { startSession, addEvent, endSession } from '../../src/feed_me/pwa/js/store/sessions.js';
import { itemView } from '../../src/feed_me/pwa/js/store/views.js';
import { cookSteps, doneEvent, isoPlus } from '../../src/feed_me/pwa/js/core/cook.js';
import { testEnv } from '../../src/feed_me/pwa/js/core/env.js';

const [file] = process.argv.slice(2);
const store = new Store(await openMemory(SCHEMA));
store.testEnv = testEnv({ start: '2030-01-01T00:00:00Z' });
await store.ingest(fs.readFileSync(file, 'utf8').split('\n').filter(Boolean).map(l => JSON.parse(l)));
const before = new Set((await store.db.scan('records')).map(r => r.rk));
const pie = (await store.db.scan('lineages', { index: 'type', lower: 'recipe', upper: 'recipe' })).find(l => l.name === 'Apple pie').lid;
await addTag(store, pie, 'Weeknight Dinner');
const gone = await addTag(store, pie, 'temporary');
await removeAnnotation(store, gone);
await setRating(store, pie, 'taste', 4);
await setRating(store, pie, 'taste', 5);
await setRating(store, pie, 'ease', 3);
const note = await saveNote(store, pie, 'Less sugar  \nnext time');
await saveNote(store, pie, 'Less sugar, more cinnamon\nnext time', note);
// a cooking session: start, a wait for the step that has one, its done, a skip, a reopen, and the end
const page = await itemView(store, 'recipe', pie);
const steps = cookSteps(page.body, '2');
const sess = await startSession(store, { lid: pie, vid: page.vid, scale: '2' });
const waiting = steps.find(x => x.wait > 0), other = steps.find(x => x !== waiting);
const at = store.testEnv.now();
await addEvent(store, sess.id, { step: other.pkey, kind: 'start' });
await addEvent(store, sess.id, doneEvent({ ...waiting, state: 'open' }, at, isoPlus));
await addEvent(store, sess.id, { step: waiting.pkey, kind: 'done' });
await addEvent(store, sess.id, { step: other.pkey, kind: 'skip', note: 'no time' });
await addEvent(store, sess.id, { step: other.pkey, kind: 'start' });
await endSession(store, sess.id);
const out = (await store.db.scan('records')).filter(r => !before.has(r.rk) || r.stamp.startsWith('2030')).map(({ rk, ...r }) => r);
for (const r of out.sort((a, b) => (a.stamp < b.stamp ? -1 : 1))) console.log(JSON.stringify(r));
