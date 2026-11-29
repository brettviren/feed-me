// The protocol client in two real browsers against the real hub: link a device with an admin code, search and browse what another account made
// available, open and Load all, tag something, and see it on a second device of the same account.
// Run by hand:   HOME=/some/scratch TMPDIR=/some/scratch node --experimental-websocket tests/e2e/net.mjs
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { launch, check, log, sleep, sh, failures } from './cdp.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const HUB_SH = path.join(HERE, 'hub.sh');
const APP = 'http://127.0.0.1:8767/app/';
const A = launch(9350), B = launch(9351);
const clickText = (p, sel, t) => p.ev(`[...document.querySelectorAll(${JSON.stringify(sel)})].find(e => e.textContent.includes(${JSON.stringify(t)}))?.click()`);
const setInput = (p, sel, v) => p.ev(`(() => { const i = document.querySelector(${JSON.stringify(sel)}); i.value = ${JSON.stringify(v)}; i.dispatchEvent(new Event('input', { bubbles: true })); })()`);
const submit = (p, sel) => p.ev(`document.querySelector(${JSON.stringify(sel)}).requestSubmit()`);
const wipe = p => p.ev(`(async () => { const { deleteIdb } = await import('./js/store/idb.js'); await deleteIdb('feed-me'); await deleteIdb('feed-me-auth'); })()`);

async function link(p, code, handle) {
  await p.ev(`location.hash = '#/backend'`);
  await p.waitFor(`!!document.querySelector('input[name=base]')`);
  await submit(p, 'form.stack');
  await p.waitFor(`!!document.querySelector('input[name=code]')`);
  await setInput(p, 'input[name=code]', code);
  await setInput(p, 'input[name=handle]', handle);
  await submit(p, 'form.stack');
}

try {
  const first = JSON.parse(sh('bash', HUB_SH, 'start').trim().split('\n').pop()).code;
  await A.connect(); await B.connect();
  for (const p of [A, B]) { await p.nav(APP); await wipe(p); await p.reload(); }

  log('--- a stand-alone device offers to link, and says what linking means');
  await A.ev(`location.hash = '#/backend'`);
  check(await A.waitFor(`!!document.querySelector('input[name=base]')`), 'the Backend page offers a form');
  check(/127\.0\.0\.1:8767\/$/.test(await A.ev(`document.querySelector('input[name=base]').value`)), 'prefilled with the backend this page came from');
  await submit(A, 'form.stack');
  check(await A.waitFor(`document.body.textContent.includes('uploads your recipes')`), 'it shows who it is and asks before sending anything');
  check(/feed-me/.test(await A.text('.card b')) && /127\.0\.0\.1:8767/.test(await A.text('.card')), 'the backend’s name and host are shown');

  log('--- linking with an admin code');
  await setInput(A, 'input[name=code]', first);
  await setInput(A, 'input[name=handle]', 'ann');
  await submit(A, 'form.stack');
  check(await A.waitFor(`document.body.textContent.includes('Sync now')`, 15000), 'the device links');
  check(await A.waitFor(`/synced/.test(document.body.textContent)`, 15000), 'and a first sync completes', await A.text('main .card'));
  const me = await A.ev(`(async () => { const { openStore } = await import('./js/store/open.js'); const o = await openStore(); const u = await o.store.users(); o.store.db.close(); return u.map(x => x.handle); })()`);
  check(me.includes('ann'), 'a local person was made for the account', me.join());

  log('--- searching available content');
  await A.ev(`location.hash = '#/search?q=pie'`);
  check(await A.waitFor(`[...document.querySelectorAll('.scope .chip')].some(c => c.textContent === 'Available' && !c.disabled)`), 'Available is a live chip once linked');
  check((await A.ev(`document.querySelectorAll('main a.hit').length`)) === 0, 'nothing local matches, and nothing is fetched by itself');
  await clickText(A, '.scope .chip', 'Available');
  check(await A.waitFor(`document.querySelectorAll('main a.hit').length === 3`, 10000), 'turning Available on shows what matches: both pies, and the soup that uses a pie pan', String(await A.ev(`document.querySelectorAll('main a.hit').length`)));
  check(/Available · 3/.test(await A.text('main')), 'with the count');
  const row = await A.text('main a.hit');
  check(/available/.test(row) && /by bea/.test(row), 'each hit says where it is from and whose it is', row.replace(/\s+/g, ' ').slice(0, 100));
  check((await A.ev(`sessionStorage.getItem('feed-me.available')`)) === '1', 'the choice is remembered for this session only');

  log('--- opening one recipe fetches just that');
  const before = await A.ev(`(async () => { const { openStore } = await import('./js/store/open.js'); const o = await openStore(); const c = await o.store.counts(); o.store.db.close(); return c.lineagesByType.recipe || 0; })()`);
  await A.ev(`[...document.querySelectorAll('main a.hit')].find(a => a.textContent.includes('Apple pie')).click()`);
  check(await A.waitFor(`document.querySelector('main h2')?.textContent === 'Apple pie'`, 10000), 'it opens as an ordinary recipe');
  const after = await A.ev(`(async () => { const { openStore } = await import('./js/store/open.js'); const o = await openStore(); const c = await o.store.counts(); o.store.db.close(); return c.lineagesByType.recipe || 0; })()`);
  check(before === 0 && after === 1, 'one recipe came, not the catalog', `${before} -> ${after}`);
  check((await A.ev(`document.querySelectorAll('main details')[0].querySelectorAll('.row').length`)) === 1, 'with its ingredient (Flour)');

  log('--- a tag of mine on it reaches the hub and a second device');
  await setInput(A, '.addtag input', 'favorite');
  await submit(A, '.addtag');
  check(await A.waitFor(`[...document.querySelectorAll('.chip.yours')].some(c => c.textContent.includes('favorite'))`), 'the tag is added here');
  await A.ev(`location.hash = '#/backend'`);
  await A.waitFor(`!!document.querySelector('.card .btn.pri')`);
  await clickText(A, '.card .btn', 'Sync now');
  check(await A.waitFor(`!/waiting/.test(document.querySelector('main .card .muted:nth-of-type(2)')?.textContent || '') && /synced/.test(document.body.textContent)`, 15000), 'a sync leaves nothing waiting');

  const second = sh('bash', HUB_SH, 'invite', 'ann').trim();
  await B.nav(APP); await B.ev(`location.hash = '#/backend'`);
  await link(B, second, 'ann');
  check(await B.waitFor(`/synced/.test(document.body.textContent)`, 20000), 'a second device links to the same account and syncs');
  const onB = await B.ev(`(async () => { const { openStore } = await import('./js/store/open.js'); const o = await openStore(); const rec = await o.store.db.scan('records', { index: 'type', lower: 'attribute', upper: 'attribute' }); const users = await o.store.users(); o.store.db.close(); return { tags: rec.filter(r => r.attr === 'tag').map(r => r.value), users: users.map(u => u.handle) }; })()`);
  check(onB.tags.includes('favorite'), 'the tag made on the first device is on the second', JSON.stringify(onB));

  log('--- browsing available one level at a time, then Load all');
  await A.ev(`location.hash = '#/available'`);
  check(await A.waitFor(`document.querySelectorAll('.tile').length === 1`, 10000), 'one catalog is listed');
  check(/3 recipes/.test(await A.text('.tile')) && /bea/.test(await A.text('.tile')), 'with its size and owner');
  const recipesBefore = await A.ev(`(async () => { const { openStore } = await import('./js/store/open.js'); const o = await openStore(); const c = await o.store.counts(); o.store.db.close(); return c.lineagesByType.recipe || 0; })()`);
  await A.ev(`document.querySelector('.tile').click()`);
  check(await A.waitFor(`document.querySelectorAll('main a.row').length === 2`, 10000), 'opening it lists its two folders');
  check(/412|2 recipes|1 recipe/.test(await A.text('main')), 'each says how many are inside', (await A.text('main')).replace(/\s+/g, ' ').slice(0, 160));
  check((await A.text('main .card')).includes('3 recipes'), 'and the level says what Load all would load', (await A.text('main .card')).replace(/\s+/g, ' '));
  const stillOne = await A.ev(`(async () => { const { openStore } = await import('./js/store/open.js'); const o = await openStore(); const c = await o.store.counts(); o.store.db.close(); return c.lineagesByType.recipe || 0; })()`);
  check(stillOne === recipesBefore, 'browsing fetched no recipes', `${recipesBefore} -> ${stillOne}`);
  await A.ev(`window.confirm = () => true`);
  await clickText(A, 'main a.row', 'Pies');
  check(await A.waitFor(`document.querySelectorAll('main a.row').length === 2 && /2 recipes/.test(document.querySelector('.card').textContent)`, 10000), 'descending into Pies shows its two');
  await clickText(A, '.card .btn', 'Load all');
  check(await A.waitFor(`/Loaded 2 of 2/.test(document.body.textContent)`, 15000), 'Load all at that level loads its two recipes');
  const loaded = await A.ev(`(async () => { const { openStore } = await import('./js/store/open.js'); const o = await openStore(); const c = await o.store.counts(); const held = await o.store.db.scan('held', { index: 'reason', lower: 'mirrored:', upper: 'mirrored:\\uffff' }); o.store.db.close(); return { recipes: c.lineagesByType.recipe, held: held.length }; })()`);
  check(loaded.recipes === 2 && loaded.held >= 3, 'both are here and held as mirrored (with Flour and the pan)', JSON.stringify(loaded));
  await clickText(A, '.card .btn', 'Unload');
  check(await A.waitFor(`!document.querySelector('.card .btn:nth-child(2)') || ![...document.querySelectorAll('.card .btn')].some(b => b.textContent.includes('Unload'))`, 10000), 'Unload removes what was loaded');
  const kept = await A.ev(`(async () => { const { openStore } = await import('./js/store/open.js'); const o = await openStore(); const c = await o.store.counts(); o.store.db.close(); return c.lineagesByType.recipe || 0; })()`);
  check(kept === 1, 'the recipe opened earlier stays: it is held as viewed, not as part of the catalog', String(kept));

  log('--- going offline is a state, and unlinking keeps the library');
  await A.ev(`location.hash = '#/backend'`);
  await A.waitFor(`!!document.querySelector('.card .btn')`);
  sh('bash', HUB_SH, 'stop'); await sleep(500);
  await clickText(A, '.card .btn', 'Sync now');
  check(await A.waitFor(`/offline/.test(document.body.textContent)`, 10000), 'with the backend gone the device says offline', (await A.text('main .card')).replace(/\s+/g, ' '));
  await A.ev(`window.confirm = () => true`);
  await clickText(A, '.card .btn', 'Unlink');
  check(await A.waitFor(`!!document.querySelector('input[name=base]')`, 10000), 'Unlink returns to stand-alone');
  const kept2 = await A.ev(`(async () => { const { openStore } = await import('./js/store/open.js'); const o = await openStore(); const c = await o.store.counts(); const u = await o.store.users(); o.store.db.close(); return { recipes: c.lineagesByType.recipe || 0, users: u.length }; })()`);
  check(kept2.recipes === 1 && kept2.users >= 1, 'what was on the device is still there', JSON.stringify(kept2));
  for (const p of [A, B]) await wipe(p);
} finally {
  A.kill(); B.kill();
  try { sh('bash', HUB_SH, 'stop'); } catch { /* already stopped */ }
}
log(failures() ? `\n${failures()} FAILED` : '\nall passed');
process.exit(failures() ? 1 : 0);
