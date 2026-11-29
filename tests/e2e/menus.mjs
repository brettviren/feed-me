// Menus, dishes and meals in a real browser: make a menu of recipes (one of them someone else's), serve it, finalize it, record cooking it as a meal, record a
// dish from a recipe's page, and record a dish from a finished cooking session.   Run by hand:   HOME=/some/scratch node --experimental-websocket tests/e2e/menus.mjs
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { launch, check, log, sh, failures } from './cdp.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SERVE_SH = path.join(HERE, 'serve.sh');
const BEN = fs.readFileSync(path.join(HERE, '../fodder/data/ben.jsonl'), 'utf8').split('\n').filter(Boolean).map(l => JSON.parse(l));
const page = launch(9344);
const { ev, text, waitFor } = page;
const APP = 'http://127.0.0.1:8765/app/';
const clickText = (sel, t) => ev(`[...document.querySelectorAll(${JSON.stringify(sel)})].find(e => e.textContent.includes(${JSON.stringify(t)}))?.click()`);
const setVal = (sel, v, evt = 'change') => ev(`(() => { const i = document.querySelector(${JSON.stringify(sel)}); i.value = ${JSON.stringify(v)}; i.dispatchEvent(new Event(${JSON.stringify(evt)}, { bubbles: true })); })()`);
const submit = sel => ev(`document.querySelector(${JSON.stringify(sel)}).requestSubmit()`);
const inStore = body => ev(`(async () => { const { openStore } = await import('./js/store/open.js'); const o = await openStore(); try { const store = o.store; ${body} } finally { o.store.db.close(); } })()`);
const main = async () => (await text('main')).replace(/\s+/g, ' ');
const lidOf = name => inStore(`return (await store.db.scan('lineages')).find(l => l.name === ${JSON.stringify(name)})?.lid`);

async function pickRecipe(typed) {
  await setVal('.picker input[type=search]', typed, 'input');
  await waitFor(`!!document.querySelector('.picks .chip')`);
  await ev(`document.querySelector('.picks .chip').click()`);
}

try {
  sh('bash', SERVE_SH, 'start');
  await page.connect();
  await page.nav(APP);
  await ev(`(async () => { const { deleteIdb } = await import('./js/store/idb.js'); await deleteIdb('feed-me'); })()`);
  await page.reload();
  await ev(`(async () => { const { openStore } = await import('./js/store/open.js'); const o = await openStore(); await o.store.ingest(${JSON.stringify(BEN)}); await o.store.chooseUser((await o.store.users()).find(u => u.handle === 'ben').id); o.store.db.close(); })()`);
  await page.reload();

  log('--- a menu');
  await ev(`location.hash = '#/draft'`);
  await waitFor(`!!document.querySelector('select[name=type]')`);
  await setVal('select[name=type]', 'menu'); await setVal('input[name=name]', 'Supper', 'input'); await submit('form.stack');
  check(await waitFor(`document.querySelector('main h2')?.textContent === 'Supper'`), 'a menu opens in the editor');
  check(/problem/.test(await main()), 'with nothing in it there are problems');
  await pickRecipe('Dutch');
  check(await waitFor(`document.querySelectorAll('.row.edit').length === 1`), 'a recipe of mine is added');
  await pickRecipe('Apple pie');
  await waitFor(`document.querySelectorAll('.row.edit').length === 2`);
  check(/a fixed version/.test(await main()), 'someone else’s recipe is fixed to the version I hold', (await main()).slice(0, 400));
  await setVal('.row.edit .amount', '2');
  await waitFor(`document.querySelector('.row.edit .amount').value === '2'`);
  await setVal('.row.edit .amount', 'twice');
  check(await waitFor(`/a multiplier is a number/.test(document.body.textContent)`), 'a bad multiplier is refused in words');
  await clickText('.layer .btn.pri', 'Serve');
  check(await waitFor(`document.querySelectorAll('.step').length === 1 && document.querySelectorAll('.step input[type=checkbox]:checked').length >= 1`), 'one Serve step takes what the recipes make');
  check(await waitFor(`/Ready to finalize|No changes/.test(document.body.textContent) || /problem/.test(document.body.textContent)`), 'the checker has a verdict', (await main()).slice(0, 300));

  const verdict = await main();
  if (/Ready to finalize/.test(verdict)) {
    await clickText('.checker .btn', 'Finalize');
    await waitFor(`!!document.querySelector('[aria-label=Finalize]')`);
    await ev(`document.querySelector('[aria-label=Finalize] .btn.pri').click()`);
    check(await waitFor(`/Finalized\\./.test(document.body.textContent)`, 10000), 'the menu is finalized (with the recipe of mine it uses, if that had changes)');
  } else check(false, 'the menu is ready to finalize', verdict.slice(0, 400));

  log('--- cooking the menu: a meal');
  const menuLid = await lidOf('Supper');
  await ev(`location.hash = '#/menu/' + ${JSON.stringify(menuLid)}`);
  await waitFor(`[...document.querySelectorAll('main .btn')].some(b => b.textContent.includes('I cooked this'))`);
  await clickText('main .btn', 'I cooked this');
  check(await waitFor(`location.hash.startsWith('#/edit/') && /The meal/.test(document.body.textContent)`), 'the meal opens as a working copy');
  const fields = await ev(`[...document.querySelectorAll('.layer label')].map(l => l.textContent.trim().slice(0, 14))`);
  check(['Started', 'Took', 'Cooks', 'Enjoyment'].every(n => fields.some(f => f.startsWith(n))), 'with fields for when, how long, who, notes and how it was', JSON.stringify(fields));
  const fill = (label, v) => ev(`(() => { const l = [...document.querySelectorAll('.layer label')].find(l => l.textContent.trim().startsWith(${JSON.stringify(label)})); const i = l.querySelector('input, textarea'); i.value = ${JSON.stringify(v)}; i.dispatchEvent(new Event('change', { bubbles: true })); })()`);
  await fill('Started', '2026-02-01 18:30'); await fill('Took', 'soon');
  check(await waitFor(`/not a duration/.test(document.body.textContent)`), 'a bad duration is refused in words');
  await fill('Took', '1h45m'); await fill('Enjoyment', '5'); await fill('Cooks', 'ben, a friend');   // quick succession: they are kept in turn
  await waitFor(`!/not a duration/.test(document.body.textContent)`);
  await waitFor(`(async () => 1)()`);
  await new Promise(r => setTimeout(r, 800));
  const rec = await inStore(`const d = (await store.db.scan('drafts')).find(x => x.body.type === 'meal'); return d && d.body`);
  check(rec && rec.prepare && rec.prepare.began === '2026-02-01T18:30:00Z' && rec.prepare.duration === 6300 && rec.product.enjoyment === 5 && rec.prepare.cooks.length === 2, 'the record is kept as written', JSON.stringify(rec && [rec.prepare, rec.product]));
  check(await waitFor(`/Ready to finalize/.test(document.body.textContent)`, 8000), 'a meal is ready to finalize', (await main()).slice(0, 300));
  await clickText('.checker .btn', 'Finalize');
  await waitFor(`!!document.querySelector('[aria-label=Finalize]')`);
  await ev(`document.querySelector('[aria-label=Finalize] .btn.pri').click()`);
  check(await waitFor(`/Finalized\\./.test(document.body.textContent)`, 10000), 'finalized');
  const meal = await inStore(`const l = (await store.db.scan('lineages')).find(x => x.type === 'meal'); return l && (await store.getVersion(l.heads[0])).body`);
  check(meal && /^sha256:/.test(meal.of) && meal.of_lid === menuLid, 'the meal pins the exact menu cooked', JSON.stringify(meal && [meal.of, meal.of_lid]));

  log('--- a dish from a recipe’s page');
  const pieLid = await lidOf('Dutch apple pie');
  await ev(`location.hash = '#/recipe/' + ${JSON.stringify(pieLid)}`);
  await waitFor(`[...document.querySelectorAll('main .btn')].some(b => b.textContent.includes('I cooked this'))`);
  await clickText('main .btn', 'I cooked this');
  check(await waitFor(`/The cooking/.test(document.body.textContent)`), 'a dish opens');
  check(/Dutch apple pie \(cooked\)/.test(await main()), 'named after the recipe', (await main()).slice(0, 120));

  log('--- a dish from a finished cooking session');
  await ev(`location.hash = '#/recipe/' + ${JSON.stringify(pieLid)}`);
  await waitFor(`[...document.querySelectorAll('main .btn')].some(b => b.textContent.includes('Cook'))`);
  await clickText('main .btn', 'Cook');
  check(await waitFor(`location.hash.startsWith('#/cook/')`), 'cooking starts');
  await waitFor(`[...document.querySelectorAll('.actions .btn')].some(b => b.textContent === 'Finish')`);
  await clickText('.actions .btn', 'Finish');
  check(await waitFor(`[...document.querySelectorAll('.okbox .btn')].some(b => b.textContent.includes('Record this as a dish'))`), 'a finished session offers to record the dish');
  await clickText('.okbox .btn', 'Record this');
  check(await waitFor(`location.hash.startsWith('#/edit/') && /The cooking/.test(document.body.textContent)`), 'it opens with what the session knew');
  const began = await ev(`[...document.querySelectorAll('.layer label')].find(l => l.textContent.trim().startsWith('Started'))?.querySelector('input').value`);
  check(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}/.test(began || ''), 'the start time is filled in', began);
  const cooks = await ev(`[...document.querySelectorAll('.layer label')].find(l => l.textContent.trim().startsWith('Cooks'))?.querySelector('input').value`);
  check(cooks === 'ben', 'and so is who cooked', cooks);
} finally {
  page.kill();
  try { sh('bash', SERVE_SH, 'stop'); } catch { /* already stopped */ }
}
log(failures() ? `\n${failures()} FAILED` : '\nall passed');
process.exit(failures() ? 1 : 0);
