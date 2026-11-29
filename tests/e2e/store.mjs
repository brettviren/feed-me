// The local store in a real (headless) Chromium: the adapter contract against IndexedDB itself, persistence across a reload, the
// newer-layout and version-change cases, and the spike's measurements (docs/design/pwa.md 4.3) with the fodder and a synthetic 5,000.
// Run by hand:   HOME=/some/scratch node --experimental-websocket tests/e2e/store.mjs
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { launch, check, log, sleep, sh, failures } from './cdp.mjs';
import { fodderLines, syntheticRecipes } from '../js/synth.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SERVE_SH = path.join(HERE, 'serve.sh');
const SYNTH = Number(process.env.SYNTH || 5000);
const page = launch(9335);
const { ev } = page;
const APP = 'http://127.0.0.1:8765/app/';
const median = a => [...a].sort((x, y) => x - y)[Math.floor(a.length / 2)];

try {
  sh('bash', SERVE_SH, 'start');
  await page.connect();
  await page.nav(APP);

  log('--- the adapter contract, against IndexedDB');
  const src = fs.readFileSync(path.join(HERE, '../js/contract.mjs'), 'utf8').replace('export function contract', 'function contract');
  const results = await ev(`(async () => {
    ${src}
    const { openIdb, deleteIdb } = await import('./js/store/idb.js');
    const assert = {
      equal: (a, b, m) => { if (a !== b) throw new Error(m || 'expected ' + JSON.stringify(b) + ' got ' + JSON.stringify(a)); },
      deepEqual: (a, b, m) => { if (JSON.stringify(a) !== JSON.stringify(b)) throw new Error(m || 'expected ' + JSON.stringify(b) + ' got ' + JSON.stringify(a)); },
      rejects: async (p, re) => { try { await p; } catch (e) { if (re && !re.test(String(e && e.message))) throw new Error('wrong error: ' + e.message); return; } throw new Error('did not reject'); },
    };
    let n = 0, dbs = [];
    const open = async schema => { const name = 'contract-' + (++n); await deleteIdb(name); const d = await openIdb(name, schema); dbs.push([name, d]); return d; };
    const out = [];
    for (const c of contract(open, assert)) { try { await c.run(); out.push({ name: c.name, ok: true }); } catch (e) { out.push({ name: c.name, ok: false, error: String(e && e.message) }); } }
    for (const [name, d] of dbs) { d.close(); await deleteIdb(name); }
    return out;
  })()`);
  for (const r of results) check(r.ok, r.name, r.error);

  log('--- the store in IndexedDB: open, load the fodder, read it back');
  const fodder = fodderLines();
  const r1 = await ev(`(async () => {
    const { openStore } = await import('./js/store/open.js');
    const { deleteIdb } = await import('./js/store/idb.js');
    await deleteIdb('feed-me'); await new Promise(r => setTimeout(r, 200));
    const t0 = performance.now();
    const opened = await openStore();
    const t1 = performance.now();
    const sum = await opened.store.ingest(${JSON.stringify(fodder)});
    const t2 = performance.now();
    const counts = await opened.store.counts();
    const first = await opened.store.listLineages({ type: 'recipe', limit: 5 });
    window.__store = opened.store;
    return { status: opened.status, open: t1 - t0, ingest: t2 - t1, sum: { ...sum, rejected: sum.rejected.length }, counts, names: first.rows.map(r => r.name), next: first.next };
  })()`);
  check(r1.status === 'ready', 'a fresh database opens ready', r1.status);
  check(r1.sum.versions === 174 && r1.sum.records === 333 && r1.sum.rejected === 0, 'the import fodder loads: 174 versions, 333 records, none refused', JSON.stringify(r1.sum));
  check(r1.counts.lineagesByType.recipe === 22 && r1.names.length === 5 && !!r1.next, 'a window of recipes by name, with a cursor', r1.names.join(' | '));
  log(`      open ${r1.open.toFixed(0)} ms, load ${fodder.length} lines ${r1.ingest.toFixed(0)} ms`);

  log('--- it is still there after a reload');
  await page.reload();
  const r2 = await ev(`(async () => {
    const { openStore } = await import('./js/store/open.js');
    const t0 = performance.now();
    const o = await openStore();
    const counts = await o.store.counts();
    const w = await o.store.listLineages({ type: 'recipe', limit: 50 });
    return { status: o.status, ms: performance.now() - t0, versions: counts.versions, rows: w.rows.length, layout: await o.store.meta('layout') };
  })()`);
  check(r2.status === 'ready' && r2.versions === 174 && r2.rows === 22 && r2.layout === 1, 'data persists, the layout is remembered', JSON.stringify(r2));
  log(`      cold open + counts + first window: ${r2.ms.toFixed(0)} ms`);

  log('--- layouts and tabs');
  const r3 = await ev(`(async () => {
    const { openStore } = await import('./js/store/open.js');
    const { deleteIdb } = await import('./js/store/idb.js');
    // a database written by a newer app: layout 99
    await deleteIdb('feed-me-newer');
    await new Promise((res, rej) => { const q = indexedDB.open('feed-me-newer', 99); q.onsuccess = () => { q.result.close(); res(); }; q.onerror = () => rej(q.error); });
    const newer = await openStore({ name: 'feed-me-newer' });
    // another tab upgrades while this one has it open: this connection must close and say so
    let told = false;
    await deleteIdb('feed-me-tab');
    const mine = await openStore({ name: 'feed-me-tab', onVersionChange: () => { told = true; } });
    await new Promise((res, rej) => { const q = indexedDB.open('feed-me-tab', 2); q.onupgradeneeded = () => {}; q.onsuccess = () => { q.result.close(); res(); }; q.onerror = () => rej(q.error); });
    let closed = false; try { await mine.store.counts(); } catch { closed = true; }
    await deleteIdb('feed-me-newer'); await deleteIdb('feed-me-tab');
    return { newer: newer.status, have: newer.error && newer.error.have, told, closed };
  })()`);
  check(r3.newer === 'newer-layout' && r3.have === 99, 'data from a newer layout is reported, not touched', JSON.stringify(r3));
  check(r3.told && r3.closed, 'another tab upgrading closes this connection and tells the page', JSON.stringify(r3));

  log(`--- measurements: fodder + ${SYNTH} synthetic recipes (headless Chromium on this machine, not a phone)`);
  const synth = await syntheticRecipes(SYNTH);
  await page.reload();
  const m = await ev(`(async () => {
    const { openStore } = await import('./js/store/open.js');
    const o = await openStore(); const s = o.store;
    const heap = () => performance.memory ? performance.memory.usedJSHeapSize / 1048576 : null;
    const lines = ${JSON.stringify(synth)};
    const h0 = heap();
    let last = 0; const t0 = performance.now();
    const sum = await s.ingest(lines);
    const load = performance.now() - t0;
    const h1 = heap();
    const time = async f => { const a = []; for (let i = 0; i < 15; i++) { const t = performance.now(); await f(); a.push(performance.now() - t); } return a; };
    const first = await time(() => s.listLineages({ type: 'recipe', limit: 50 }));
    const mid = (await s.listLineages({ type: 'recipe', limit: 2500 })).next;
    const deep = await time(() => s.listLineages({ type: 'recipe', after: mid, limit: 50 }));
    const counts = await time(() => s.counts());
    const c = await s.counts();
    const est = navigator.storage && navigator.storage.estimate ? (await navigator.storage.estimate()).usage / 1048576 : null;
    return { sum: { versions: sum.versions, rejected: sum.rejected.length }, load, h0, h1, first, deep, counts, recipes: c.lineagesByType.recipe, est };
  })()`);
  check(m.sum.versions === SYNTH && m.sum.rejected === 0 && m.recipes === 22 + SYNTH, `${SYNTH} synthetic recipes load with correct IDs`, JSON.stringify(m.sum));
  log(`      load ${SYNTH} versions: ${m.load.toFixed(0)} ms (${(m.load / SYNTH * 1000).toFixed(0)} ms per 1000), including hashing each body`);
  log(`      first window of 50 (median of 15): ${median(m.first).toFixed(1)} ms;  window at row 2500: ${median(m.deep).toFixed(1)} ms;  counts: ${median(m.counts).toFixed(1)} ms`);
  log(`      JS heap before ${m.h0 && m.h0.toFixed(1)} MB, after the load ${m.h1 && m.h1.toFixed(1)} MB (the line array is still referenced by this page);  IndexedDB usage ${m.est && m.est.toFixed(1)} MB`);

  log('--- heap while only browsing (a fresh page, nothing loaded in it)');
  await page.reload();
  await page.send('HeapProfiler.collectGarbage');
  const b = await ev(`(async () => {
    const { openStore } = await import('./js/store/open.js');
    const o = await openStore(); const s = o.store;
    const t0 = performance.now();
    const c = await s.counts(); const w = await s.listLineages({ type: 'recipe', limit: 50 });
    const t = performance.now() - t0;
    return { t, rows: w.rows.length, recipes: c.lineagesByType.recipe, heap: performance.memory ? performance.memory.usedJSHeapSize / 1048576 : null };
  })()`);
  check(b.rows === 50 && b.recipes === 22 + SYNTH, 'a reload finds all of it', JSON.stringify(b));
  log(`      cold open + counts + first window with ${b.recipes} recipes held: ${b.t.toFixed(0)} ms;  heap ${b.heap && b.heap.toFixed(1)} MB  (budget: under 60 MB with 2,000)`);

  await ev(`(async () => { const { deleteIdb } = await import('./js/store/idb.js'); await deleteIdb('feed-me'); })()`);
} finally {
  page.kill();
  try { sh('bash', SERVE_SH, 'stop'); } catch { /* already stopped */ }
}
log(failures() ? `\n${failures()} FAILED` : '\nall passed');
process.exit(failures() ? 1 : 0);
