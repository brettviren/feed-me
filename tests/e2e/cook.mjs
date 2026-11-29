// Cook mode in a real browser: start a session from a recipe, the Guided and List layouts, a timer started by Done, adjusting it, an alarm that
// comes due and brings the cook to the next step, and Finish.  Run by hand:   HOME=/some/scratch node --experimental-websocket tests/e2e/cook.mjs
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { launch, check, log, sleep, sh, failures } from './cdp.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SERVE_SH = path.join(HERE, 'serve.sh');
const ANN = fs.readFileSync(path.join(HERE, '../fodder/data/ann.jsonl'), 'utf8').split('\n').filter(Boolean).map(l => JSON.parse(l));
const page = launch(9340);
const { ev, text, waitFor } = page;
const clickText = (sel, t) => ev(`[...document.querySelectorAll(${JSON.stringify(sel)})].find(e => e.textContent.includes(${JSON.stringify(t)}))?.click()`);
const session = () => ev(`(async () => { const { openStore } = await import('./js/store/open.js'); const o = await openStore(); const id = location.hash.split('/')[2]; const s = await o.store.getRecord(id); o.store.db.close(); return s; })()`);

try {
  sh('bash', SERVE_SH, 'start');
  await page.connect();
  await page.nav('http://127.0.0.1:8765/app/');
  await ev(`(async () => { const { deleteIdb } = await import('./js/store/idb.js'); const { openStore } = await import('./js/store/open.js'); await deleteIdb('feed-me'); await new Promise(r => setTimeout(r, 200)); const o = await openStore(); await o.store.ingest(${JSON.stringify(ANN)}); o.store.db.close(); })()`);
  await page.reload();

  log('--- start cooking from the recipe');
  await ev(`location.hash = '#/recipe/apple-pie'`);
  check(await waitFor(`!!document.querySelector('main .actions .btn.pri')`), 'a recipe I own has a Cook button');
  await clickText('main .btn', 'Cook');
  check(await waitFor(`location.hash.startsWith('#/cook/')`), 'Cook opens a session');
  check(await waitFor(`document.querySelector('main h2')?.textContent === 'Apple pie'`), 'on the cook screen');
  check(/Guided/.test(await text('.seg [aria-pressed=true]')), 'Guided is the default layout');
  const cur = await text('.st.cur');
  check(/Preheat/.test(cur) && /Start 15:00 timer/.test(cur), 'the current step is Preheat, and its button says it starts a 15:00 timer', cur.replace(/\s+/g, ' '));
  check((await ev(`document.querySelectorAll('#steps .st').length`)) === 4, 'four steps (the automatic one is not shown)');

  log('--- a timer started by Done');
  await clickText('.st.cur .btn', 'Start 15:00');
  check(await waitFor(`!!document.querySelector('.tbanner')`), 'a one-line timer banner appears');
  check(/1[45]:\d\d/.test(await text('.tbanner .t')), 'counting from 15:00', await text('.tbanner .t'));
  check(/Crust/.test(await text('.st.cur')), 'the cook is moved on to the next step they can do while it heats', (await text('.st.cur') || '').replace(/\s+/g, ' ').slice(0, 60));
  check(/Done · start 10:00 timer/.test(await text('.st.cur')), 'and its Done starts a 10:00 timer');
  const s1 = await session();
  check(s1.events.length === 1 && s1.events[0].kind === 'wait' && s1.events[0].until > s1.events[0].at, 'one wait event with an absolute end was recorded', JSON.stringify(s1.events[0]));
  await clickText('.st.cur .btn', 'Done');
  check(await waitFor(`document.querySelector('.tbanner .more')?.textContent.includes('+1 more')`), 'a second timer makes the banner say +1 more, still one line');
  check((await ev(`document.querySelector('.tbanner').getBoundingClientRect().height`)) <= 48, 'and the banner is the same height');
  await ev(`document.querySelector('.tbanner').click()`);
  check(await waitFor(`document.querySelectorAll('.sheet .titem').length === 2`), 'tapping it lists both timers');
  await clickText('.sheet .titem .btn', '+5');
  await sleep(400);
  const times = await ev(`[...document.querySelectorAll('.sheet .titem .t')].map(e => e.textContent)`);
  check(times.length === 2 && times.every(t => /1[45]:\d\d/.test(t)), 'adjusting adds five minutes to the soonest (10:00 became 15:00), so both now read about 15 minutes', times.join(' | '));
  await clickText('.sheet .btn', 'Close');

  log('--- the layouts and tracking');
  await clickText('.seg button', 'List');
  check(await waitFor(`!!document.querySelector('#steps .st .check')`), 'List shows a checkbox on every step');
  await ev(`(() => { const b = document.querySelector('.cbar input'); b.click(); })()`);
  check(await waitFor(`!document.querySelector('#steps .st .check')`), 'turning checkboxes off is plain list: no checkboxes');
  check(/Plain list: nothing is recorded/.test(await text('.cbar + .sub')), 'and it says nothing is recorded');
  check(!!(await ev(`!![...document.querySelectorAll('#steps .btn')].find(b => b.textContent.includes('timer'))`)), 'timers are still offered, on this device');
  await ev(`document.querySelector('.cbar input').click()`);

  log('--- an alarm comes due');
  const ids = await ev(`[...document.querySelectorAll('#steps .st')].map(e => e.id.slice(5))`);
  // make Preheat's wait end in 5 seconds, as the cook adjusting a timer would, then open the screen afresh
  await ev(`(async () => { const { openStore } = await import('./js/store/open.js'); const { addEvent } = await import('./js/store/sessions.js'); const o = await openStore();
    const id = location.hash.split('/')[2]; const until = new Date(Date.now() + 5000).toISOString().replace(/\\.\\d{3}Z$/, 'Z');
    const s = await o.store.getRecord(id); const preheat = s.events.find(e => e.kind === 'wait').step;
    await addEvent(o.store, id, { step: preheat, kind: 'wait', until }); o.store.db.close(); })()`);
  await page.reload();
  check(await waitFor(`!!document.querySelector('.alarm.on')`, 14000), 'the alarm rings when the time comes, with the page freshly opened');
  const al = await text('.alarm');
  check(/Timer finished/.test(al) && /Preheat/.test(al), 'it names the step that finished', al.replace(/\s+/g, ' ').slice(0, 100));
  await clickText('.alarm .btn', 'Go to step');
  check(await waitFor(`!document.querySelector('.alarm.on')`), 'Go to step closes the alarm');
  const s2 = await session();
  const done = s2.events.find(e => e.kind === 'done');
  const lastWait = [...s2.events].reverse().find(e => e.kind === 'wait' && e.step === done.step);
  check(done && done.at === lastWait.until, 'the step is done at the moment its wait ended, not when the cook noticed', JSON.stringify([done && done.at, lastWait && lastWait.until]));

  log('--- finish');
  await clickText('.actions .btn', 'Finish');
  check(await waitFor(`document.body.textContent.includes('Finished.')`), 'Finish ends the session');
  check((await session()).state === 'finished', 'recorded as finished');
  await ev(`location.hash = '#/cook'`);
  check(await waitFor(`document.body.textContent.includes('Nothing is cooking')`), 'and it is no longer listed as active');
  await ev(`(async () => { const { deleteIdb } = await import('./js/store/idb.js'); await deleteIdb('feed-me'); })()`);
} finally {
  page.kill();
  try { sh('bash', SERVE_SH, 'stop'); } catch { /* already stopped */ }
}
log(failures() ? `\n${failures()} FAILED` : '\nall passed');
process.exit(failures() ? 1 : 0);
