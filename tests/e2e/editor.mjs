// The editor in a real browser: start a recipe, give it ingredients and steps through forms, watch the checker, finalize it, revise it, and discard a working copy.
// Run by hand:   HOME=/some/scratch node --experimental-websocket tests/e2e/editor.mjs
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { launch, check, log, sleep, sh, failures } from './cdp.mjs';

const SERVE_SH = path.join(path.dirname(fileURLToPath(import.meta.url)), 'serve.sh');
const page = launch(9343);
const { ev, text, waitFor } = page;
const APP = 'http://127.0.0.1:8765/app/';
const clickText = (sel, t) => ev(`[...document.querySelectorAll(${JSON.stringify(sel)})].find(e => e.textContent.includes(${JSON.stringify(t)}))?.click()`);
const setVal = (sel, v, evt = 'change') => ev(`(() => { const i = document.querySelector(${JSON.stringify(sel)}); i.value = ${JSON.stringify(v)}; i.dispatchEvent(new Event(${JSON.stringify(evt)}, { bubbles: true })); })()`);
const submit = sel => ev(`document.querySelector(${JSON.stringify(sel)}).requestSubmit()`);
const inStore = body => ev(`(async () => { const { openStore } = await import('./js/store/open.js'); const o = await openStore(); try { const store = o.store; ${body} } finally { o.store.db.close(); } })()`);
const main = async () => (await text('main')).replace(/\s+/g, ' ');

/** Add something through a picker under a heading: type, choose the match or make it new, give an amount if asked. */
async function pick(scope, typed, { amount = null, make = false } = {}) {
  await setVal(`${scope} .picker input[type=search]`, typed, 'input');
  await waitFor(`!!document.querySelector(${JSON.stringify(scope + ' .picks .chip')})`);
  await ev(`(() => { const chips = [...document.querySelectorAll(${JSON.stringify(scope + ' .picks .chip')})]; (chips.find(c => ${make ? "c.textContent.includes('New')" : "!c.textContent.includes('New')"}) || chips[0]).click(); })()`);
  if (amount !== null) {
    await waitFor(`!!document.querySelector(${JSON.stringify(scope + ' .picker .row-form input')})`);
    await setVal(`${scope} .picker .row-form input`, amount, 'input');
    await submit(`${scope} .picker .row-form`);
  }
}

try {
  sh('bash', SERVE_SH, 'start');
  await page.connect();
  await page.nav(APP);
  await ev(`(async () => { const { deleteIdb } = await import('./js/store/idb.js'); await deleteIdb('feed-me'); })()`);
  await page.reload();
  await waitFor(`document.body.textContent.includes('Start here')`);
  await setVal('input[name=handle]', 'sam', 'input'); await submit('.card form');
  await waitFor(`!document.body.textContent.includes('Start here')`);

  log('--- start a recipe');
  await ev(`location.hash = '#/draft'`);
  check(await waitFor(`!!document.querySelector('form.stack select[name=type]')`), 'New offers recipe, ingredient and equipment');
  await setVal('input[name=name]', 'Shortbread', 'input');
  await submit('form.stack');
  check(await waitFor(`location.hash.startsWith('#/edit/') && document.querySelector('main h2')?.textContent === 'Shortbread'`), 'it opens in the editor');
  const lid = await ev(`location.hash.split('/')[2]`);
  check(/ready|No changes|problem/i.test(await main()), 'the checker speaks at once', (await main()).slice(0, 160));
  check(/1 problem|2 problems|problem/.test(await main()), 'an empty recipe has problems (no steps)', (await main()).slice(0, 200));

  log('--- ingredients through a picker');
  await pick('.layer:nth-of-type(2)', 'Butter', { amount: '125 g', make: true });
  check(await waitFor(`document.querySelectorAll('.row.edit .amount').length === 1`), 'a new ingredient is added with its amount');
  await pick('.layer:nth-of-type(2)', 'Flour', { amount: '250 g', make: true });
  await pick('.layer:nth-of-type(2)', 'Sugar', { amount: '100 g', make: true });
  check(await waitFor(`document.querySelectorAll('.row.edit .amount').length === 3`), 'three ingredients');
  await setVal('.row.edit .amount', 'lots');
  check(await waitFor(`/quantity is/.test(document.body.textContent)`), 'a bad amount is refused in words', (await main()).slice(0, 200));
  const stored = await inStore(`return (await store.db.scan('drafts')).find(d => d.lid === '${lid}').body.foods.map(f => f.qty && f.qty.v + f.qty.u)`);
  check(JSON.stringify([...stored].sort()) === '["100g","125g","250g"]', 'the refused edit changed nothing', JSON.stringify(stored));

  log('--- steps: uses, makes, equipment');
  await setVal('form[aria-label], section:nth-of-type(3) .row-form input[name=name]', 'Mix', 'input');
  await ev(`(() => { const f = [...document.querySelectorAll('form.row-form')].find(f => f.querySelector('input[aria-label="New step"]')); f.querySelector('input[name=name]').value = 'Mix'; f.querySelector('input[name=duration]').value = '10m'; f.requestSubmit(); })()`);
  check(await waitFor(`document.querySelectorAll('.step').length === 1`), 'a step is added');
  await ev(`(() => { const f = [...document.querySelectorAll('.step form.row-form')][0]; f.querySelector('input[name=name]').value = 'dough'; f.requestSubmit(); })()`);
  check(await waitFor(`!!document.querySelector('.step .row.edit input.grow')`), 'it makes dough');
  for (const n of ['Butter', 'Flour', 'Sugar']) await ev(`[...document.querySelectorAll('.step fieldset:nth-of-type(1) label.check')].find(l => l.textContent.includes(${JSON.stringify(n)})).querySelector('input').click()`);
  check(await waitFor(`document.querySelectorAll('.step fieldset:nth-of-type(1) input:checked').length === 3`), 'it uses all three', (await ev(`document.querySelector('.step fieldset').innerText`)) + ' | ' + (await ev(`document.querySelector('.step fieldset').querySelectorAll('input:checked').length`)));
  await ev(`(() => { const f = [...document.querySelectorAll('form.row-form')].find(f => f.querySelector('input[aria-label="New step"]')); f.querySelector('input[name=name]').value = 'Bake'; f.querySelector('input[name=duration]').value = '1h5m'; f.requestSubmit(); })()`);
  await waitFor(`document.querySelectorAll('.step').length === 2`);
  await ev(`(() => { const f = document.querySelectorAll('.step')[1].querySelector('form.row-form'); f.querySelector('input[name=name]').value = 'Shortbread'; f.querySelector('input[name=amount]').value = '12 portion'; f.requestSubmit(); })()`);
  await waitFor(`document.querySelectorAll('.step')[1].querySelectorAll('.row.edit').length === 1`);
  await ev(`[...document.querySelectorAll('.step')[1].querySelectorAll('fieldset:nth-of-type(1) label.check')].find(l => l.textContent.includes('dough')).querySelector('input').click()`);
  await pick('.step:nth-of-type(2) fieldset:nth-of-type(3)', 'Oven', { make: true });
  check(await waitFor(`document.querySelectorAll('.step')[1].querySelectorAll('.chip .x').length === 1`), 'Bake has an oven');
  check(await waitFor(`/Ready to finalize/.test(document.body.textContent)`, 8000), 'with that, the checker says it is ready', (await main()).slice(0, 300));

  log('--- finalize shows the plan, then makes the versions');
  await clickText('.checker .btn', 'Finalize');
  check(await waitFor(`!!document.querySelector('[aria-label=Finalize]')`), 'the plan is shown first');
  const plan = await text('[aria-label=Finalize]');
  check(/5 versions/.test(plan) && /Shortbread/.test(plan) && /Butter/.test(plan) && /Oven/.test(plan), 'a recipe, three ingredients and a piece of equipment', plan.replace(/\s+/g, ' ').slice(0, 250));
  check((await inStore(`return (await store.db.count('versions'))`)) === 0, 'and nothing is made yet');
  await ev(`document.querySelector('[aria-label=Finalize] .btn.pri').click()`);
  check(await waitFor(`/Finalized\\./.test(document.body.textContent)`, 10000), 'finalizing reports what it made');
  const vs = await inStore(`return (await store.db.scan('versions')).map(v => v.name + ':' + v.type).sort()`);
  check(vs.length === 5 && vs.includes('Shortbread:recipe'), 'five versions are in the store', JSON.stringify(vs));
  check(await waitFor(`/No changes/.test(document.body.textContent)`), 'the checker now says there is nothing to finalize');

  log('--- the recipe as a page, and found by search');
  await ev(`location.hash = '#/recipe/' + ${JSON.stringify(lid)}`);
  check(await waitFor(`document.querySelector('main h2')?.textContent === 'Shortbread'`), 'it opens as a recipe');
  check(/Butter/.test(await main()) && /Mix/.test(await main()) && /1h15m|1h 15m/.test(await main()), 'with its ingredients and steps and a total time of 1h15m', (await main()).slice(0, 300));
  await ev(`location.hash = '#/search?q=shortbread'`);
  check(await waitFor(`document.querySelectorAll('main a.hit').length === 1`), 'search finds it');

  log('--- revise, change, finalize again');
  await ev(`location.hash = '#/recipe/' + ${JSON.stringify(lid)}`);
  await waitFor(`[...document.querySelectorAll('main .btn')].some(b => b.textContent.includes('Continue editing'))`);
  await clickText('main .btn', 'Continue editing');
  check(await waitFor(`location.hash === '#/edit/' + ${JSON.stringify(lid)} && !!document.querySelector('textarea')`), 'the recipe page offers the working copy that is left after finalizing');
  check(/No changes/.test(await main()), 'which starts with no changes');
  await setVal('textarea', 'Crumbly and not too sweet.');
  check(await waitFor(`/Ready to finalize/.test(document.body.textContent)`), 'a change makes it ready');
  await clickText('.checker .btn', 'Finalize');
  await waitFor(`!!document.querySelector('[aria-label=Finalize]')`);
  check(/1 version\b/.test(await text('[aria-label=Finalize]')), 'only the recipe has a new version', (await text('[aria-label=Finalize]')).replace(/\s+/g, ' '));
  await ev(`document.querySelector('[aria-label=Finalize] .btn.pri').click()`);
  await waitFor(`/Finalized\\./.test(document.body.textContent)`);
  const heads = await inStore(`const l = await store.getLineage('${lid}'); const v = await store.getVersion(l.heads[0]); return { n: await store.db.count('versions'), prev: v.body.prev.length, d: v.body.description }`);
  check(heads.n === 6 && heads.prev === 1 && heads.d === 'Crumbly and not too sweet.', 'a sixth version, whose predecessor is the first', JSON.stringify(heads));

  log('--- it all survives a reload; a refusal of a bad time; discard');
  await page.reload();
  check(await waitFor(`document.querySelector('main h2')?.textContent === 'Shortbread'`), 'the editor comes back to the same working copy');
  log('--- fork');
  await ev(`location.hash = '#/recipe/' + ${JSON.stringify(lid)}`);
  await waitFor(`[...document.querySelectorAll('main .btn')].some(b => b.textContent.includes('Fork'))`);
  await clickText('main .btn', 'Fork');
  check(await waitFor(`document.querySelector('main h2')?.textContent === 'Shortbread (copy)' && !!document.querySelector('textarea')`), 'Fork opens a copy to change, named as a copy');
  check(await waitFor(`/Ready to finalize/.test(document.body.textContent)`), 'which is a new thing, ready to finalize as it stands', (await main()).slice(0, 200));
  await ev(`window.confirm = () => true`);
  await clickText('.checker .btn', 'Discard');
  await waitFor(`location.hash === '#/draft'`);

  await ev(`location.hash = '#/draft'`);
  await setVal('select[name=type]', 'ingredient', 'change'); await setVal('input[name=name]', 'Cardamom', 'input'); await submit('form.stack');
  check(await waitFor(`document.querySelector('main h2')?.textContent === 'Cardamom' && !!document.querySelector('select')`), 'an ingredient has its own fields (aisle, where it comes from)');
  await setVal('select', 'spices');
  check(await waitFor(`/Ready to finalize/.test(document.body.textContent)`), 'an ingredient is ready with a name and an aisle');
  await ev(`window.confirm = () => true`);
  await clickText('.checker .btn', 'Discard');
  check(await waitFor(`location.hash === '#/draft'`), 'discarding goes back to New');
  check(await waitFor(`!document.body.textContent.includes('Cardamom')`), 'a thing that never had a version is gone, and so is its working copy');
} finally {
  page.kill();
  try { sh('bash', SERVE_SH, 'stop'); } catch { /* already stopped */ }
}
log(failures() ? `\n${failures()} FAILED` : '\nall passed');
process.exit(failures() ? 1 : 0);
