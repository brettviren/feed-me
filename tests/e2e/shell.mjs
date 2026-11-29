// End-to-end check of the PWA shell in a real (headless) Chromium over CDP: install, offline start and routing, an update found,
// offered, hidden while cooking, and applied.  Needs `chromium` and Node 20+; it is run by hand, not by pytest:
//
//   HOME=/some/scratch node --experimental-websocket tests/e2e/shell.mjs
//
// It starts and stops its own server (serve.sh) and edits then restores css/app.css to make a new build.
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { launch, check, log, sleep, sh, failures } from './cdp.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SERVER_PORT = 8765, CHROME_PORT = 9333;
const URL = `http://127.0.0.1:${SERVER_PORT}/app/`;
const SHELL_CSS = path.join(HERE, '../../src/feed_me/pwa/css/app.css'), SERVE_SH = path.join(HERE, 'serve.sh');
const page = launch(CHROME_PORT);
const { ev, text, nav, waitFor } = page;
try {
  sh('bash', SERVE_SH, 'start');
  await page.connect();

  log('--- first load');
  await nav(URL);
  const label1 = await text('.status a.verlink');
  check(/^feed-me \d+\.\d+\.\d+ · build [0-9a-f]{12} · built \d{4}-\d\d-\d\d \d\d:\d\d UTC$/.test(label1 || ''), 'Home shows version, build and date', label1);
  check(await waitFor(`navigator.serviceWorker.ready.then(r => !!r.active)`), 'service worker installed and active');
  const build1 = /build ([0-9a-f]{12})/.exec(label1)[1];

  log('--- offline reload');
  sh('bash', SERVE_SH, 'stop');
  await sleep(500);
  await page.reload();
  const label2 = await text('.status a.verlink');
  check(label2 === label1, 'page loads with the server stopped, same label', label2);
  await ev(`location.hash = '#/settings'`); await sleep(400);
  check((await text('main h2')) === 'Settings', 'router works offline');
  await ev(`[...document.querySelectorAll('button')].find(b => b.textContent.includes('Check for updates')).click()`); await sleep(1500);
  const offlineMsg = await text('main .card [aria-live]');
  check(/Could not check: offline/.test(offlineMsg || ''), 'check while offline says so and nothing breaks', offlineMsg);

  log('--- an update');
  const css = fs.readFileSync(SHELL_CSS, 'utf8');
  fs.writeFileSync(SHELL_CSS, css + '\n/* e2e edit */\n');
  sh('bash', SERVE_SH, 'start'); await sleep(1500);
  await ev(`[...document.querySelectorAll('button')].find(b => b.textContent.includes('Check for updates')).click()`);
  check(await waitFor(`!!document.querySelector('.updbar')`), 'banner appears after Check for updates');
  const bannerText = await text('.updbar .msg');
  check(/^Update available: .*built \d{4}-\d\d-\d\d \d\d:\d\d UTC$/.test(bannerText || ''), 'banner names the waiting build', bannerText);
  const stillOld = await text('main .card b');
  check(stillOld === label1, 'the running label is still the old build until the user presses', stillOld);
  const status = await text('main .card [aria-live]');
  check(/Update ready: .*build [0-9a-f]{12}/.test(status || ''), 'Settings row says what is waiting', status);

  log('--- cook mode never shows the banner');
  await ev(`location.hash = '#/cook'`); await sleep(400);
  check((await ev(`!!document.querySelector('.updbar')`)) === false, 'banner hidden on the cook page');
  await ev(`location.hash = '#/settings'`); await sleep(400);
  check((await ev(`!!document.querySelector('.updbar')`)) === true, 'banner back after leaving it');

  log('--- apply');
  await ev(`document.querySelector('.updbar .btn').click()`);
  await sleep(2500);
  const label3 = await text('main .card b');
  const build3 = /build ([0-9a-f]{12})/.exec(label3 || '')?.[1];
  check(!!build3 && build3 !== build1, 'after Update now the page runs the new build', `${build1} -> ${build3}`);
  check((await ev(`!!document.querySelector('.updbar')`)) === false, 'banner gone');
  check(await ev(`caches.keys().then(k => k.length === 1)`), 'old shell cache removed', JSON.stringify(await ev(`caches.keys()`)));
  fs.writeFileSync(SHELL_CSS, css);
} finally {
  fs.writeFileSync(SHELL_CSS, fs.readFileSync(SHELL_CSS, 'utf8').replace('\n/* e2e edit */\n', ''));
  page.kill();
  try { sh('bash', SERVE_SH, 'stop'); } catch { /* already stopped */ }
}
log(failures() ? `\n${failures()} FAILED` : '\nall passed');
process.exit(failures() ? 1 : 0);
