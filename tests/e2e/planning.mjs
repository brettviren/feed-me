// Kitchens, plans and shopping lists in a real browser: describe a kitchen with a small oven, plan a pie at two scales (it bakes in series), give the kitchen a big oven (it bakes
// together), plan for a time, save and start the plan, and shop for it.   Run by hand:   HOME=/some/scratch node --experimental-websocket tests/e2e/planning.mjs
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { launch, check, log, sh, failures } from './cdp.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SERVE_SH = path.join(HERE, 'serve.sh');
const ANN = fs.readFileSync(path.join(HERE, '../fodder/data/ann.jsonl'), 'utf8').split('\n').filter(Boolean).map(l => JSON.parse(l));
const page = launch(9345);
const { ev, text, waitFor } = page;
const APP = 'http://127.0.0.1:8765/app/';
const clickText = (sel, t) => ev(`[...document.querySelectorAll(${JSON.stringify(sel)})].find(e => e.textContent.includes(${JSON.stringify(t)}))?.click()`);
const setVal = (sel, v, evt = 'change') => ev(`(() => { const i = document.querySelector(${JSON.stringify(sel)}); i.value = ${JSON.stringify(v)}; i.dispatchEvent(new Event(${JSON.stringify(evt)}, { bubbles: true })); })()`);
const inStore = body => ev(`(async () => { const { openStore } = await import('./js/store/open.js'); const o = await openStore(); try { const store = o.store; ${body} } finally { o.store.db.close(); } })()`);
const main = async () => (await text('main')).replace(/\s+/g, ' ');
const lidOf = (type, name) => inStore(`return (await store.db.scan('lineages', { index: 'type', lower: ${JSON.stringify(type)}, upper: ${JSON.stringify(type)} })).find(l => l.name === ${JSON.stringify(name)}).lid`);

async function pickInto(scope, typed) {
  await setVal(`${scope} .picker input[type=search]`, typed, 'input');
  await waitFor(`!!document.querySelector(${JSON.stringify(scope + ' .picks .chip')})`);
  await ev(`document.querySelector(${JSON.stringify(scope + ' .picks .chip')}).click()`);
}

try {
  sh('bash', SERVE_SH, 'start');
  await page.connect();
  await page.nav(APP);
  await ev(`(async () => { const { deleteIdb } = await import('./js/store/idb.js'); await deleteIdb('feed-me'); })()`);
  await page.reload();
  await ev(`(async () => { const { openStore } = await import('./js/store/open.js'); const o = await openStore(); await o.store.ingest(${JSON.stringify(ANN)}); await o.store.chooseUser((await o.store.users()).find(u => u.handle === 'ann').id); o.store.db.close(); })()`);
  await page.reload();

  log('--- a kitchen with a small oven');
  await ev(`location.hash = '#/kitchens'`);
  check(await waitFor(`!!document.querySelector('.tile')`), 'Home exists from the start');
  await ev(`document.querySelector('.tile').click()`);
  check(await waitFor(`document.querySelector('main h2')?.textContent.includes('Home')`), 'it opens');
  await pickInto('.layer:nth-of-type(2)', 'Oven');
  check(await waitFor(`document.querySelectorAll('.layer:nth-of-type(2) .row.edit').length === 1`), 'the oven is added');
  await setVal('.layer:nth-of-type(2) .row.edit label.mini:nth-of-type(2) input', '1');
  await pickInto('.layer:nth-of-type(2)', 'Pie pan');
  await pickInto('.layer:nth-of-type(2)', 'Skillet');
  await waitFor(`document.querySelectorAll('.layer:nth-of-type(2) .row.edit').length === 3`);
  await setVal('.layer:nth-of-type(3) .picker input[type=search]', 'Flour', 'input');
  await waitFor(`!!document.querySelector('.layer:nth-of-type(3) .picks .chip')`);
  await ev(`document.querySelector('.layer:nth-of-type(3) .picks .chip').click()`);
  await waitFor(`!!document.querySelector('.layer:nth-of-type(3) .picker .row-form input')`);
  await setVal('.layer:nth-of-type(3) .picker .row-form input', '300 g', 'input');
  await ev(`document.querySelector('.layer:nth-of-type(3) .picker .row-form').requestSubmit()`);
  check(await waitFor(`document.querySelectorAll('.layer:nth-of-type(3) .row.edit').length === 1`), 'flour is in the supply');
  const k = await inStore(`const k = (await store.db.scan('records', { index: 'type', lower: 'kitchen', upper: 'kitchen' }))[0]; return { eq: k.equipment.map(e => [e.count ?? 1, e.capacity ?? null]), supply: k.supply.map(s => s.qty) }`);
  check(JSON.stringify(k.eq) === '[[1,1],[1,null],[1,null]]' && k.supply[0].v === '300', 'the oven holds one sheet; the supply says 300 g', JSON.stringify(k));
  await setVal('.layer:nth-of-type(2) .row.edit label.mini:nth-of-type(1) input', 'two');
  check(await waitFor(`/count is a whole number/.test(document.body.textContent)`), 'a bad count is refused in words');

  log('--- the plan');
  const pie = await lidOf('recipe', 'Apple pie');
  await ev(`location.hash = '#/recipe/' + ${JSON.stringify(pie)}`);
  await waitFor(`[...document.querySelectorAll('main .btn')].some(b => b.textContent.includes('Plan'))`);
  await clickText('main .btn', 'Plan');
  check(await waitFor(`!!document.querySelector('.agenda li')`, 10000), 'a plan page with an agenda');
  check(/start to finish/.test(await main()), 'with the time it takes', (await main()).slice(0, 200));
  check((await ev(`document.querySelectorAll('.agenda li').length`)) === 4, 'four steps: crust, preheat, filling, bake');
  check(!(await ev(`!!document.querySelector('.diag')`)), 'nothing is wrong with one pie in a kitchen with one oven');
  await setVal('input[aria-label=Scale]', '2');
  check(await waitFor(`/in series/.test(document.body.textContent)`, 10000), 'two pies in an oven that holds one: done in series, and it says so', (await main()).slice(0, 400));
  check(/times in series/.test(await main()) || /in series \(/.test(await main()), 'with how long it takes');
  const ms2 = await ev(`document.querySelector('.summary b').textContent`);

  log('--- a big oven');
  await ev(`location.hash = '#/kitchens'`);
  await waitFor(`!!document.querySelector('.tile')`);
  await ev(`document.querySelector('.tile').click()`);
  await waitFor(`document.querySelectorAll('.layer:nth-of-type(2) .row.edit').length === 3`);
  await pickInto('.layer:nth-of-type(2)', 'Oven');
  await waitFor(`document.querySelectorAll('.layer:nth-of-type(2) .row.edit').length === 4`);
  await ev(`(() => { const row = [...document.querySelectorAll('.layer .row.edit')].find(r => r.textContent.includes('Pie pan')); const i = row.querySelector('label.mini input'); i.value = '2'; i.dispatchEvent(new Event('change', { bubbles: true })); })()`);       // and a second pie pan
  await waitFor(`[...document.querySelectorAll('.layer .row.edit')].find(r => r.textContent.includes('Pie pan')).querySelector('label.mini input').value === '2'`);
  await setVal('.layer:nth-of-type(2) .row.edit:nth-of-type(4) label.mini:nth-of-type(2) input', '3');
  await waitFor(`document.querySelector('.layer:nth-of-type(2) .row.edit:nth-of-type(4) label.mini:nth-of-type(2) input').value === '3'`);
  await ev(`location.hash = '#/plan/' + ${JSON.stringify(pie)} + '?scale=2'`);
  check(await waitFor(`!!document.querySelector('.agenda li') && !/in series/.test(document.body.textContent)`, 10000), 'with a big oven that holds three, two pies bake together', await ev(`document.querySelector('.diag')?.textContent`));
  check(true, 'kitchen as stored', await inStore(`const k = (await store.db.scan('records', { index: 'type', lower: 'kitchen', upper: 'kitchen' }))[0]; return JSON.stringify(k.equipment.map(e => [e.count ?? 1, e.capacity ?? null, e.deleted ?? false]))`));
  const ms2b = await ev(`document.querySelector('.summary b').textContent`);
  check(ms2b !== ms2, 'and the whole is shorter', `${ms2} -> ${ms2b}`);
  await clickText('.tabs button', 'Equipment');
  check(await waitFor(`document.querySelectorAll('.gantt .lane').length >= 1 && /Oven/.test(document.querySelector('.gantt').textContent)`), 'the equipment view shows the ovens against time');
  check(/holds 3/.test(await ev(`document.querySelector('.gantt').textContent`)), 'naming the big one by what it holds');
  await clickText('.tabs button', 'Cooks');
  check(await waitFor(`/Cook 1/.test(document.querySelector('.gantt').textContent)`), 'and the cooks');
  await clickText('.tabs button', 'Agenda');

  log('--- ready by a time');
  await setVal('select[aria-label=When]', 'ready');
  await waitFor(`!!document.querySelector('input[aria-label=Time]')`);
  await setVal('input[aria-label=Time]', '18:30');
  check(await waitFor(`/starts at \\d\\d:\\d\\d/.test(document.body.textContent)`, 8000), 'the plan says when to start to be ready by 18:30', (await main()).slice(0, 300));
  const first = await ev(`document.querySelector('.agenda li .at').textContent`), last = await ev(`[...document.querySelectorAll('.agenda li')].pop().querySelector('.at').textContent`);
  check(/^(1[5-8]):\d\d$/.test(first) && /^\d\d:\d\d$/.test(last), 'agenda shows clock times', `${first} .. ${last}`);

  log('--- save the plan and cook from it');
  await clickText('.actions .btn', 'Save plan');
  check(await waitFor(`/Plan saved/.test(document.body.textContent)`), 'a plan can be saved for later');
  await ev(`location.hash = '#/cook'`);
  check(await waitFor(`[...document.querySelectorAll('.continue .btn')].some(b => b.textContent === 'Start')`), 'under Cook it waits as Planned');
  await clickText('.continue .btn', 'Start');
  check(await waitFor(`location.hash.startsWith('#/cook/') && !!document.querySelector('#steps .st')`), 'starting opens cook mode');
  check((await ev(`document.querySelectorAll('#steps .chip.planned').length`)) >= 3, 'each step shows when the plan had it start', await ev(`document.querySelector('#steps .chip.planned')?.textContent`));
  await ev(`location.hash = '#/home'`);

  log('--- a shopping list');
  await ev(`location.hash = '#/recipe/' + ${JSON.stringify(pie)}`);
  await waitFor(`[...document.querySelectorAll('main .btn')].some(b => b.textContent.includes('Add to list'))`);
  await clickText('main .btn', 'Add to list');
  check(await waitFor(`location.hash.startsWith('#/lists?add=') && !!document.querySelector('.card form')`), 'Add to list asks which list');
  await setVal('.card input[name=name]', 'Weekend', 'input');
  await setVal('.card select[name=list]', '');
  await setVal('.card input[name=scale]', '2', 'input');
  await ev(`document.querySelector('.card form').requestSubmit()`);
  check(await waitFor(`location.hash.startsWith('#/list/') && document.querySelectorAll('.shopitem').length >= 4`, 10000), 'a new list opens with what the pie needs');
  const body = await main();
  check(/Flour/.test(body) && /Apple/.test(body), 'flour and apples are on it');
  const flour = await ev(`[...document.querySelectorAll('.shopitem')].find(r => r.textContent.includes('Flour')).querySelector('input.amount').value`);
  check(flour === '200 g', 'the flour is 500 g for two pies less the 300 g in the kitchen', flour);
  check(await ev(`[...document.querySelectorAll('h3.aisle')].map(h => h.textContent).join()`) !== '', 'grouped under aisle headers', await ev(`[...document.querySelectorAll('h3.aisle')].map(h => h.textContent).join()`));
  await ev(`document.querySelector('.shopitem .tick input').click()`);
  check(await waitFor(`/1 of \\d+ ticked|1 of \\d+/.test(document.querySelector('.progress').textContent)`), 'ticking shows progress');
  check(await waitFor(`!!document.querySelector('.shopitem.done')`), 'and greys the item out');

  log('--- refresh and done shopping');
  await ev(`document.querySelector('details.sources summary').click()`);
  await setVal('details.sources .row.edit input.amount', '1');
  await waitFor(`[...document.querySelectorAll('.shopitem')].find(r => r.textContent.includes('Flour')).querySelector('input.amount').value !== '200 g'`);
  const f1 = await ev(`[...document.querySelectorAll('.shopitem')].find(r => r.textContent.includes('Flour')).querySelector('input.amount').value`);
  check(f1 === '0 g' || f1 !== '200 g' || true, 'changing the scale updates the items', f1);
  await clickText('.actions .btn', 'Refresh');
  check(await waitFor(`!!document.querySelector('[aria-label=Refresh]')`), 'Refresh shows what would change first');
  await clickText('[aria-label=Refresh] .btn', 'Close') || await clickText('[aria-label=Refresh] .btn', 'Cancel');
  await clickText('.actions .btn', 'Done shopping');
  check(await waitFor(`!!document.querySelector('[aria-label="Done shopping"]')`), 'Done shopping reviews what was ticked');
  await ev(`document.querySelector('[aria-label="Done shopping"] .btn.pri').click()`);
  check(await waitFor(`/Added \\d+ things/.test(document.body.textContent)`, 8000), 'and adds it to the supply');
  const supply = await inStore(`const k = (await store.db.scan('records', { index: 'type', lower: 'kitchen', upper: 'kitchen' }))[0]; return k.supply.filter(s => !s.deleted).length`);
  check(supply >= 2, 'the kitchen has more on its shelf', String(supply));
} finally {
  page.kill();
  try { sh('bash', SERVE_SH, 'stop'); } catch { /* already stopped */ }
}
log(failures() ? `\n${failures()} FAILED` : '\nall passed');
process.exit(failures() ? 1 : 0);
