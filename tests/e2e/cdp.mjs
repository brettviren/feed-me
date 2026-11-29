// Minimal Chrome DevTools Protocol driver for the browser checks: needs `chromium` and Node 20+ (run with --experimental-websocket).
import { spawn, execFileSync } from 'node:child_process';
import fs from 'node:fs';

export const sleep = ms => new Promise(r => setTimeout(r, ms));
export const log = (...a) => console.log(...a);
let failed = 0;
export const check = (ok, what, extra = '') => { log(`${ok ? 'PASS' : 'FAIL'}  ${what}${extra ? '  [' + extra + ']' : ''}`); if (!ok) failed++; };
export const failures = () => failed;

export function launch(chromePort) {
  fs.mkdirSync(`${process.env.HOME}/chrome-e2e-${chromePort}`, { recursive: true });
  const chrome = spawn('chromium', ['--headless=new', '--no-sandbox', '--disable-gpu', `--remote-debugging-port=${chromePort}`,
    `--user-data-dir=${process.env.HOME}/chrome-e2e-${chromePort}`, 'about:blank'], { stdio: 'ignore' });
  let ws, id = 0; const pending = new Map();
  const page = {
    kill: () => chrome.kill(),
    async connect() {
      for (let i = 0; i < 150; i++) {
        try {
          const targets = await (await fetch(`http://127.0.0.1:${chromePort}/json`)).json();
          const t = targets.find(x => x.type === 'page');
          if (t) { ws = new WebSocket(t.webSocketDebuggerUrl); await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; }); break; }
        } catch { /* not up yet */ }
        await sleep(200);
      }
      ws.onmessage = m => { const d = JSON.parse(m.data); if (d.id && pending.has(d.id)) { pending.get(d.id)(d); pending.delete(d.id); } };
      await page.send('Page.enable'); await page.send('Runtime.enable');
    },
    send: (method, params = {}) => new Promise(res => { const i = ++id; pending.set(i, res); ws.send(JSON.stringify({ id: i, method, params })); }),
    async ev(expr) { const r = await page.send('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true }); return r.result?.result?.value; },
    async nav(url) { await page.send('Page.navigate', { url }); await sleep(1500); },
    text: sel => page.ev(`document.querySelector(${JSON.stringify(sel)})?.textContent ?? null`),
    async waitFor(expr, ms = 8000) { const t = Date.now(); while (Date.now() - t < ms) { if (await page.ev(expr)) return true; await sleep(150); } return false; },
    reload: async () => { await page.send('Page.reload'); await sleep(1500); },
  };
  return page;
}
export const sh = (f, ...args) => execFileSync(f, args, { encoding: 'utf8' });
