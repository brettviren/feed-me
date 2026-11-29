// Start here, and the Yours layer, in a real browser: make a person on an empty device, load a recipe's data, tag, rate and note it, and keep it across a reload.
// Run by hand:   HOME=/some/scratch node --experimental-websocket tests/e2e/yours.mjs
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { launch, check, log, sleep, sh, failures } from './cdp.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SERVE_SH = path.join(HERE, 'serve.sh');
const BEN = fs.readFileSync(path.join(HERE, '../fodder/data/ben.jsonl'), 'utf8').split('\n').filter(Boolean).map(l => JSON.parse(l));
const page = launch(9339);
const { ev, text, waitFor } = page;
const APP = 'http://127.0.0.1:8765/app/';
const setInput = (sel, v) => ev(`(() => { const i = document.querySelector(${JSON.stringify(sel)}); i.value = ${JSON.stringify(v)}; })()`);
const submit = sel => ev(`document.querySelector(${JSON.stringify(sel)}).requestSubmit()`);

try {
  sh('bash', SERVE_SH, 'start');
  await page.connect();
  await page.nav(APP);
  await ev(`(async () => { const { deleteIdb } = await import('./js/store/idb.js'); await deleteIdb('feed-me'); })()`);
  await page.reload();

  log('--- start here');
  check(await waitFor(`document.body.textContent.includes('Start here')`), 'an empty device offers Start here');
  await setInput('input[name=handle]', 'Sam The Cook');
  await submit('.card form');
  check(await waitFor(`!document.body.textContent.includes('Start here')`), 'a handle makes the person, and the offer goes away');
  const me = await ev(`(async () => { const { openStore } = await import('./js/store/open.js'); const o = await openStore(); const u = await o.store.users(); const uid = await o.store.meta('uid'); o.store.db.close(); return { handle: u[0] && u[0].handle, same: u[0] && u[0].id === uid, n: u.length }; })()`);
  check(me.handle === 'sam-the-cook' && me.same && me.n === 1, 'the handle is a word the schema accepts, and the device remembers who owns it', JSON.stringify(me));

  log('--- load a library that has its own person: this device must ask whose it is');
  await ev(`(async () => { const { openStore } = await import('./js/store/open.js'); const o = await openStore(); await o.store.ingest(${JSON.stringify(BEN)}); o.store.db.close(); })()`);
  await ev(`(async () => { const { openStore } = await import('./js/store/open.js'); const o = await openStore(); await o.store.chooseUser((await o.store.users()).find(u => u.handle === 'ben').id); o.store.db.close(); })()`);
  await page.reload();

  log('--- the Yours layer');
  await ev(`location.hash = '#/search?q=apple'`);
  check(await waitFor(`document.querySelectorAll('main a.hit').length > 0`), 'there is something to open');
  await ev(`document.querySelector('main a.hit').click()`);
  check(await waitFor(`document.querySelector('.layer.yours')`), 'the page has a Yours layer');
  await setInput('.addtag input', 'Quick Lunch');
  await submit('.addtag');
  check(await waitFor(`[...document.querySelectorAll('.chip.yours')].some(c => c.textContent.includes('quick-lunch'))`), 'a tag appears as a chip, as the schema writes it');
  await ev(`document.querySelectorAll('.rating')[1].querySelectorAll('.star')[3].click()`);
  check(await waitFor(`document.querySelectorAll('.rating')[1].querySelectorAll('.star.on').length === 4`), 'four stars on taste');
  await setInput('.addnote textarea', 'Needs more cinnamon');
  await submit('.addnote');
  check(await waitFor(`[...document.querySelectorAll('.note-row')].some(n => n.textContent.includes('Needs more cinnamon'))`), 'a note appears');

  log('--- it is kept, found by search, and removable');
  await page.reload();
  check(await waitFor(`[...document.querySelectorAll('.chip.yours')].some(c => c.textContent.includes('quick-lunch'))`), 'after a reload the tag is still there');
  check((await ev(`document.querySelectorAll('.rating')[1].querySelectorAll('.star.on').length`)) === 4, 'and the rating', '');
  await ev(`location.hash = '#/search?q=tag%3Aquick-lunch'`);
  check(await waitFor(`document.querySelectorAll('main a.hit').length === 1`), 'search finds it by the tag I gave it');
  await ev(`history.back()`);
  await waitFor(`document.querySelector('.layer.yours')`);
  await ev(`document.querySelector('.chip.yours .x').click()`);
  check(await waitFor(`![...document.querySelectorAll('.chip.yours')].some(c => c.textContent.includes('quick-lunch'))`), 'removing the tag removes the chip');
  await ev(`(async () => { const { deleteIdb } = await import('./js/store/idb.js'); await deleteIdb('feed-me'); })()`);
} finally {
  page.kill();
  try { sh('bash', SERVE_SH, 'stop'); } catch { /* already stopped */ }
}
log(failures() ? `\n${failures()} FAILED` : '\nall passed');
process.exit(failures() ? 1 : 0);
