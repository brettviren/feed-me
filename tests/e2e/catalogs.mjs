// The catalog editor in a real browser: look at a catalog and its folders, make a folder, file a recipe from its own page, move it, rename, remove,
// and see the changes survive a reload.   Run by hand:   HOME=/some/scratch node --experimental-websocket tests/e2e/catalogs.mjs
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { launch, check, log, sh, failures } from './cdp.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SERVE_SH = path.join(HERE, 'serve.sh');
const BEN = fs.readFileSync(path.join(HERE, '../fodder/data/ben.jsonl'), 'utf8').split('\n').filter(Boolean).map(l => JSON.parse(l));
const page = launch(9341);
const { ev, text, waitFor } = page;
const APP = 'http://127.0.0.1:8765/app/';
const clickText = (sel, t) => ev(`[...document.querySelectorAll(${JSON.stringify(sel)})].find(e => e.textContent.includes(${JSON.stringify(t)}))?.click()`);
const setInput = (sel, v) => ev(`(() => { const i = document.querySelector(${JSON.stringify(sel)}); i.value = ${JSON.stringify(v)}; i.dispatchEvent(new Event('input', { bubbles: true })); })()`);
const submit = sel => ev(`document.querySelector(${JSON.stringify(sel)}).requestSubmit()`);
const catalog = () => ev(`(async () => { const { openStore } = await import('./js/store/open.js'); const o = await openStore(); const c = (await o.store.db.scan('records', { index: 'type', lower: 'catalog', upper: 'catalog' })).filter(x => !x.deleted); o.store.db.close(); return c.map(x => ({ name: x.name, items: (x.items || []).filter(i => !i.deleted).map(i => ({ kind: i.kind, name: i.name, slug: i.slug })) })); })()`);

try {
  sh('bash', SERVE_SH, 'start');
  await page.connect();
  await page.nav(APP);
  await ev(`(async () => { const { deleteIdb } = await import('./js/store/idb.js'); await deleteIdb('feed-me'); })()`);
  await page.reload();
  await ev(`(async () => { const { openStore } = await import('./js/store/open.js'); const o = await openStore(); await o.store.ingest(${JSON.stringify(BEN)}); await o.store.chooseUser((await o.store.users()).find(u => u.handle === 'ben').id); o.store.db.close(); })()`);
  await page.reload();

  log('--- the catalogs and a folder');
  await ev(`location.hash = '#/catalog'`);
  check(await waitFor(`!!document.querySelector('.tile')`), 'my catalogs are listed');
  check(/Mine/.test(await text('.tile')) && /3 things/.test(await text('.tile')), 'with how much is in each', await text('.tile'));
  await ev(`document.querySelector('.tile').click()`);
  check(await waitFor(`document.querySelectorAll('main .row').length >= 1`), 'Mine shows what is at its top');
  check(/Dinner/.test(await text('main')), 'Dinner is a folder, with 3 things below it', (await text('main')).replace(/\s+/g, ' '));

  log('--- a new folder, and a recipe filed into it from its own page');
  await clickText('main .btn', 'New folder');
  check(await waitFor(`!!document.querySelector('form.inline input[name=name]')`), 'a form asks for the name');
  await setInput('input[name=name]', 'Weekend');
  await submit('form.inline');
  check(await waitFor(`/Weekend/.test(document.querySelector('main').textContent)`), 'the folder appears');
  await ev(`location.hash = '#/search?q=dutch'`);
  await waitFor(`document.querySelectorAll('main a.hit').length > 0`);
  await ev(`document.querySelector('main a.hit').click()`);
  check(await waitFor(`!!document.querySelector('.filed')`), 'a recipe page has a place to file it');
  await clickText('.filed .btn', 'File in');
  await setInput('.filed input[name=path]', 'Weekend/Pies');
  await submit('.filed form');
  check(await waitFor(`[...document.querySelectorAll('.filed .chip')].some(c => c.textContent.includes('Weekend/Pies'))`), 'it says where it is filed now (the folder Pies was made under Weekend)');
  const c1 = await catalog();
  check(c1[0].items.some(i => i.name === 'Pies' && i.slug === 'pies'), 'the folders are in the record with slugs', JSON.stringify(c1[0].items.filter(i => i.kind === 'folder')));

  log('--- moving, renaming, removing');
  await ev(`location.hash = '#/catalog/mine/weekend/pies'`);
  check(await waitFor(`document.querySelectorAll('main .row').length === 1`), 'the address reaches the folder');
  await clickText('main .row .btn', '⋯');
  await ev(`(() => { const s = document.querySelector('.rowedit select'); s.value = ''; s.dispatchEvent(new Event('change', { bubbles: true })); })()`);
  check(await waitFor(`document.querySelectorAll('main .row').length === 0`), 'moving it to the top takes it out of the folder');
  await ev(`location.hash = '#/catalog/mine'`);
  await waitFor(`document.querySelectorAll('main .row').length >= 2`);
  check((await text('main')).includes('Dutch'), 'and it is at the top of Mine', (await text('main')).replace(/\s+/g, ' '));
  await ev(`location.hash = '#/catalog/mine/weekend'`);
  await waitFor(`!!document.querySelector('main h2')`);
  await clickText('main .btn', 'Rename');
  await setInput('input[name=name]', 'Weekends');
  await submit('form.inline');
  check(await waitFor(`document.querySelector('main h2').textContent === 'Weekends'`), 'renaming a folder');
  check((await ev(`location.hash`)) === '#/catalog/mine/weekend', 'its address does not move');
  await ev(`window.confirm = () => true`);
  await clickText('main .btn', 'Remove folder');
  check(await waitFor(`location.hash === '#/catalog/mine'`), 'removing a folder goes up one level');
  const c2 = await catalog();
  check(!c2[0].items.some(i => i.name === 'Weekends') && c2[0].items.some(i => i.name === 'Dinner'), 'the folder is gone, the others stay', JSON.stringify(c2[0].items.filter(i => i.kind === 'folder')));
  check(/Dutch|dutch/i.test(await text('main')), 'the recipe moved out of it earlier stays filed');

  log('--- a refusal says why, and the work survives a reload');
  await ev(`location.hash = '#/catalog'`);
  await waitFor(`!!document.querySelector('.tile')`);
  await clickText('main .btn', 'New catalog');
  await setInput('input[name=name]', 'Mine');
  await submit('form.inline');
  check(await waitFor(`/already a catalog named Mine/.test(document.body.textContent)`), 'a second catalog with the same name is refused in words');
  await setInput('input[name=name]', 'Weeknight');
  await submit('form.inline');
  check(await waitFor(`document.querySelectorAll('.tile').length === 2`), 'a different name makes one');
  await page.reload();
  await waitFor(`document.querySelectorAll('.tile').length === 2`);
  check((await catalog()).length === 2, 'both are still there after a reload');
} finally {
  page.kill();
  try { sh('bash', SERVE_SH, 'stop'); } catch { /* already stopped */ }
}
log(failures() ? `\n${failures()} FAILED` : '\nall passed');
process.exit(failures() ? 1 : 0);
