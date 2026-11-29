// End-to-end check of the PWA shell in a real (headless) Chromium over CDP: install, offline start and routing, an update found,
// offered, hidden while cooking, and applied.  Needs `chromium` and Node 20+; it is run by hand, not by pytest:
//
//   HOME=/some/scratch node --experimental-websocket tests/e2e/shell.mjs
//
// It starts and stops its own server (serve.sh) and edits then restores css/app.css to make a new build.
import { spawn, execFileSync } from 'node:child_process';
import fs from 'node:fs';

import path from 'node:path';
import { fileURLToPath } from 'node:url';
const HERE = path.dirname(fileURLToPath(import.meta.url));
const SERVER_PORT = 8765, CHROME_PORT = 9333;
const SHELL_CSS = path.join(HERE, '../../src/feed_me/pwa/css/app.css'), SERVE_SH = path.join(HERE, 'serve.sh');
fs.mkdirSync(`${process.env.HOME}/chrome-e2e`, { recursive: true });
const URL = `http://127.0.0.1:${SERVER_PORT}/app/`;
const sleep = ms => new Promise(r => setTimeout(r, ms));
const log = (...a) => console.log(...a);
let failed = 0;
const check = (ok, what, extra = '') => { log(`${ok ? 'PASS' : 'FAIL'}  ${what}${extra ? '  [' + extra + ']' : ''}`); if (!ok) failed++; };

const chrome = spawn('chromium', ['--headless=new', '--no-sandbox', '--disable-gpu', `--remote-debugging-port=${CHROME_PORT}`,
  `--user-data-dir=${process.env.HOME}/chrome-e2e`, 'about:blank'], { stdio: 'ignore' });
let ws, id = 0; const pending = new Map();
async function connect() {
  for (let i = 0; i < 50; i++) {
    try {
      const targets = await (await fetch(`http://127.0.0.1:${CHROME_PORT}/json`)).json();
      const page = targets.find(t => t.type === 'page');
      if (page) { ws = new WebSocket(page.webSocketDebuggerUrl); await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; }); break; }
    } catch { /* not up yet */ }
    await sleep(200);
  }
  ws.onmessage = m => { const d = JSON.parse(m.data); if (d.id && pending.has(d.id)) { pending.get(d.id)(d); pending.delete(d.id); } };
}
const send = (method, params = {}) => new Promise(res => { const i = ++id; pending.set(i, res); ws.send(JSON.stringify({ id: i, method, params })); });
const ev = async expr => { const r = await send('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true }); return r.result && r.result.result ? r.result.result.value : undefined; };
const nav = async url => { await send('Page.navigate', { url }); await sleep(1500); };
const text = sel => ev(`document.querySelector(${JSON.stringify(sel)})?.textContent ?? null`);
const waitFor = async (expr, ms = 8000) => { const t = Date.now(); while (Date.now() - t < ms) { if (await ev(expr)) return true; await sleep(150); } return false; };

const sh = (f, ...args) => execFileSync(f, args, { encoding: 'utf8' });

try {
  sh('bash', SERVE_SH, 'start');
  await connect();
  await send('Page.enable'); await send('Runtime.enable'); await send('Network.enable');

  log('--- first load');
  await nav(URL);
  const label1 = await text('.status a');
  check(/^feed-me \d+\.\d+\.\d+ · build [0-9a-f]{12} · built \d{4}-\d\d-\d\d \d\d:\d\d UTC$/.test(label1 || ''), 'Home shows version, build and date', label1);
  check(await waitFor(`navigator.serviceWorker.ready.then(r => !!r.active)`), 'service worker installed and active');
  const build1 = /build ([0-9a-f]{12})/.exec(label1)[1];

  log('--- offline reload');
  sh('bash', SERVE_SH, 'stop');
  await sleep(500);
  await send('Page.reload'); await sleep(1500);
  const label2 = await text('.status a');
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
  chrome.kill();
  try { sh('bash', SERVE_SH, 'stop'); } catch { /* already stopped */ }
}
log(failed ? `\n${failed} FAILED` : '\nall passed');
process.exit(failed ? 1 : 0);
