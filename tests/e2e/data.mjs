// The Data and Browse pages with real IndexedDB: choose a JSONL file, see it counted and listed, keep it across offline reloads,
// and delete it.  Run by hand:   HOME=/some/scratch node --experimental-websocket tests/e2e/data.mjs
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { launch, check, log, sleep, sh, failures } from './cdp.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SERVE_SH = path.join(HERE, 'serve.sh');
const FODDER = path.join(HERE, '../fodder/import/feed-me.jsonl');
const page = launch(9336);
const { ev, text, waitFor } = page;
const click = label => ev(`[...document.querySelectorAll('button, a.btn')].find(b => b.textContent.includes(${JSON.stringify(label)}))?.click()`);

try {
  sh('bash', SERVE_SH, 'start');
  await page.connect();
  await page.nav('http://127.0.0.1:8765/app/#/data');
  await ev(`(async () => { const { deleteIdb } = await import('./js/store/idb.js'); })()`);
  check(await waitFor(`document.querySelector('main .card')?.textContent.includes('0 versions')`), 'an empty store says so');

  log('--- load a file through the page');
  const { root } = (await page.send('DOM.getDocument')).result;
  const { nodeId } = (await page.send('DOM.querySelector', { nodeId: root.nodeId, selector: 'input[type=file]' })).result;
  await page.send('DOM.setFileInputFiles', { files: [FODDER], nodeId });
  check(await waitFor(`document.body.textContent.includes('Loaded feed-me.jsonl')`, 15000), 'the file loads');
  const body = await text('main');
  check(/174 new versions \(0 already here\)/.test(body) && /333 records/.test(body), 'counts: 174 versions, 333 records', body.replace(/\s+/g, ' ').slice(0, 260));
  check(!/refused/.test(body), 'nothing refused');
  check(/22 recipes · 139 ingredients|22 recipes/.test(await text('main')), 'the kinds are counted');

  log('--- load it again: nothing changes');
  await page.send('DOM.setFileInputFiles', { files: [FODDER], nodeId: (await page.send('DOM.querySelector', { nodeId: root.nodeId, selector: 'input[type=file]' })).result.nodeId });
  check(await waitFor(`document.body.textContent.includes('0 new versions (174 already here)')`, 15000), 'a repeated load adds nothing');

  log('--- browse it');
  await ev(`location.hash = '#/browse'`);
  check(await waitFor(`document.querySelectorAll('main a.row').length === 22`), 'twenty-two recipes listed');
  const first = await ev(`[...document.querySelectorAll('main a.row .name')].slice(0, 3).map(n => n.textContent)`);
  check(first.length === 3 && [...first].map(s => s.toLowerCase()).join() === [...first].map(s => s.toLowerCase()).sort().join(), 'listed by name', first.join(' | '));
  await ev(`location.hash = '#/browse?type=ingredient'`);
  check(await waitFor(`document.querySelectorAll('main a.row').length === 50`), 'ingredients come as a window of 50');
  const nextHref = await ev(`[...document.querySelectorAll('main .actions a')].find(a => a.textContent.includes('Next'))?.getAttribute('href')`);
  check(!!nextHref && nextHref.includes('after='), 'with a Next link that carries its cursor in the address', nextHref);
  await ev(`location.hash = ${JSON.stringify(nextHref)}`);
  check(await waitFor(`document.querySelectorAll('main a.row').length === 50`), 'the next window');
  const names = await ev(`[...document.querySelectorAll('main a.row .name')].map(n => n.textContent.toLowerCase())`);
  check([...names].join() === [...names].sort().join(), 'still in order');
  await ev(`location.hash = '#/browse?type=ingredient&after=' + ${JSON.stringify(nextHref.split('after=')[1])}`);   // the address alone reproduces the window

  log('--- it survives the server going away');
  sh('bash', SERVE_SH, 'stop'); await sleep(500);
  await page.reload();
  await ev(`location.hash = '#/data'`);
  check(await waitFor(`document.querySelector('main .card')?.textContent.includes('174 versions')`), 'offline reload: the data is still there');

  log('--- delete it');
  await ev(`window.confirm = () => true`);
  await click('Delete the data');
  check(await waitFor(`document.querySelector('main .card')?.textContent.includes('0 versions')`), 'deleted');
  await ev(`(async () => { const { deleteIdb } = await import('./js/store/idb.js'); await deleteIdb('feed-me'); })()`);
} finally {
  page.kill();
  try { sh('bash', SERVE_SH, 'stop'); } catch { /* already stopped */ }
}
log(failures() ? `\n${failures()} FAILED` : '\nall passed');
process.exit(failures() ? 1 : 0);
