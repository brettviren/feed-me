// A person with nothing keeps Ann's Apple pie (shared to them), and the records that makes are printed as JSONL, for tests/test_js_records.py to hold to
// the Python schema and library.   node tests/js/emit-keep.mjs <ann's fodder jsonl>
import fs from 'node:fs';
import { openMemory } from '../../src/feed_me/pwa/js/store/memory.js';
import { SCHEMA } from '../../src/feed_me/pwa/js/store/layout.js';
import { Store } from '../../src/feed_me/pwa/js/store/store.js';
import { planKeep, keep } from '../../src/feed_me/pwa/js/store/adopt.js';
import { testEnv } from '../../src/feed_me/pwa/js/core/env.js';

const ann = fs.readFileSync(process.argv[2], 'utf8').split('\n').filter(Boolean).map(l => JSON.parse(l));
const s = new Store(await openMemory(SCHEMA));
s.testEnv = testEnv({ start: '2031-01-01T00:00:00Z' });
await s.createUser('cy');
await s.ingest(ann.filter(l => l.kind === 'version'), { reason: 'shared:ann', enqueue: false });
const pie = ann.filter(l => l.kind === 'version' && l.body.name === 'Apple pie');
const plan = await planKeep(s, [{ lid: pie[0].body.lid, vids: pie.map(v => v.id), path: ['Pies'] }]);
await keep(s, plan, { folder: ['From Ann'] });
for (const r of (await s.db.scan('records')).sort((a, b) => (a.stamp < b.stamp ? -1 : 1))) { const { rk, ...line } = r; console.log(JSON.stringify(line)); }
