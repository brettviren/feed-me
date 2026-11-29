// Search, Recipe and Ingredient pages in a real browser, over real IndexedDB: type a query, open a hit, follow an ingredient, use the Back chip.
// Run by hand:   HOME=/some/scratch node --experimental-websocket tests/e2e/pages.mjs
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { launch, check, log, sleep, sh, failures } from './cdp.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SERVE_SH = path.join(HERE, 'serve.sh');
const ANN = fs.readFileSync(path.join(HERE, '../fodder/data/ann.jsonl'), 'utf8').split('\n').filter(Boolean).map(l => JSON.parse(l));
const page = launch(9337);
const { ev, text, waitFor } = page;
const hash = () => ev('location.hash');
const click = sel => ev(`document.querySelector(${JSON.stringify(sel)})?.click()`);
const clickText = (sel, t) => ev(`[...document.querySelectorAll(${JSON.stringify(sel)})].find(e => e.textContent.includes(${JSON.stringify(t)}))?.click()`);

try {
  sh('bash', SERVE_SH, 'start');
  await page.connect();
  await page.nav('http://127.0.0.1:8765/app/');
  await ev(`(async () => {
    const { deleteIdb } = await import('./js/store/idb.js'); const { openStore } = await import('./js/store/open.js');
    await deleteIdb('feed-me'); await new Promise(r => setTimeout(r, 200));
    const o = await openStore(); await o.store.ingest(${JSON.stringify(ANN)}); o.store.db.close();
  })()`);
  await page.reload();                                   // the app opens its own store on the data just written
  await ev(`location.hash = '#/search?q=butter'`);

  log('--- search');
  check(await waitFor(`document.querySelectorAll('main a.hit').length > 0`), 'a search from the address finds recipes');
  const row = await text('main a.hit');
  check(/Apple pie/.test(row) && /uses ingredient Butter/.test(row), 'a hit says what it is and why', row.replace(/\s+/g, ' '));
  check(/Understood as\s*butter/.test(await text('main .understood')), 'shows how the query was understood');

  await ev(`(() => { const i = document.querySelector('input[name=q]'); i.focus(); i.value = 'apple tag:dessert'; i.dispatchEvent(new Event('input', { bubbles: true })); })()`);
  check(await waitFor(`location.hash.includes('q=apple%20tag%3Adessert')`), 'typing updates the address after a pause, without a history entry per letter');
  check(await waitFor(`document.querySelector('main .warnbox')?.textContent.includes('is a course, not a tag')`), 'a mistake is a warning with a way out');
  const relaxed = await text('main .card');
  check(/each part finds/.test(relaxed || ''), 'a search that finds nothing says what each part finds', (relaxed || '').replace(/\s+/g, ' ').slice(0, 120));

  await ev(`location.hash = '#/search?q=pie'`);
  check(await waitFor(`document.querySelectorAll('main a.hit').length === 1`), 'one pie');
  await clickText('main .filters a', 'Under 1 hour');
  check(await waitFor(`location.hash.includes('time')`), 'a filter chip adds to the query');

  log('--- recipe page, and the Back chip');
  await ev(`location.hash = '#/search?q=pie'`);
  await waitFor(`document.querySelectorAll('main a.hit').length === 1`);
  await click('main a.hit');
  check(await waitFor(`document.querySelector('main h2')?.textContent === 'Apple pie'`), 'a hit opens the recipe');
  const facts = await text('main .facts');
  check(/1h15m/.test(facts) && /25m hands-on/.test(facts) && /8 portions/.test(facts), 'facts: time, hands-on, portions', facts.replace(/\s+/g, ' '));
  check((await ev(`document.querySelectorAll('details')[0].querySelectorAll('.row').length`)) === 4, 'four ingredients');
  check(/Back to Search/.test((await text('.backchip')) || ''), 'the Back chip names where I came from');
  check((await ev(`document.querySelectorAll('.step').length`)) === 4, 'four visible steps (the automatic partition step is not shown)');

  log('--- ingredient page');
  await clickText('main details a', 'Butter');
  check(await waitFor(`document.querySelector('main h2')?.textContent === 'Butter'`), 'an ingredient link opens its page');
  check(/Back to Apple pie/.test((await text('.backchip')) || ''), 'the chip now names the recipe');
  check(/Used in 1 recipe/.test((await text('main h3:last-of-type')) || await text('main')), 'it says where it is used');
  const used = await text('main');
  check(/Apple pie/.test(used) && /125 g/.test(used), 'with the amount', '');
  await click('.backchip');
  check(await waitFor(`document.querySelector('main h2')?.textContent === 'Apple pie'`), 'the chip goes back to the recipe');
  await ev('history.back()');
  check(await waitFor(`location.hash.startsWith('#/search')`), 'the system Back button still works, one page at a time', await hash());

  log('--- not here, and offline');
  await ev(`location.hash = '#/recipe/no-such-thing'`);
  check(await waitFor(`document.querySelector('main h2')?.textContent === 'Not on this device'`), 'an unknown address says so');
  sh('bash', SERVE_SH, 'stop'); await sleep(500);
  await page.reload();
  await ev(`location.hash = '#/search?q=flour'`);
  check(await waitFor(`document.querySelectorAll('main a.hit').length > 0`), 'search works offline');
  await ev(`(async () => { const { deleteIdb } = await import('./js/store/idb.js'); await deleteIdb('feed-me'); })()`);
} finally {
  page.kill();
  try { sh('bash', SERVE_SH, 'stop'); } catch { /* already stopped */ }
}
log(failures() ? `\n${failures()} FAILED` : '\nall passed');
process.exit(failures() ? 1 : 0);
