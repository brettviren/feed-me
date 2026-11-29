// The exported static site, served from a sub-folder by a plain file server with no backend, as GitHub Pages serves a project
// (https://user.github.io/repo/): it installs, shows its version, and starts and routes offline.  Run by hand:
//
//   HOME=/some/scratch node --experimental-websocket tests/e2e/static.mjs
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { launch, check, log, sleep, sh, failures } from './cdp.mjs';

const PORT = 8766, CHROME_PORT = 9334;
const root = fs.mkdtempSync(path.join(os.tmpdir(), 'feed-me-site-'));
sh('uv', 'run', 'feed-me', 'pwa', 'export', path.join(root, 'feed-me', 'app'));   // a project site: /feed-me/app/
const server = spawn('python3', ['-m', 'http.server', String(PORT), '--bind', '127.0.0.1', '-d', root], { stdio: 'ignore' });
const page = launch(CHROME_PORT);
const { ev, text, nav, waitFor } = page;
const URL_ = `http://127.0.0.1:${PORT}/feed-me/app/`;
try {
  await sleep(800);
  await page.connect();
  await nav(URL_);
  const label = await text('.status a.verlink');
  check(/^feed-me \d+\.\d+\.\d+ · build [0-9a-f]{12} · built /.test(label || ''), 'the static copy runs and shows its version', label);
  check(await waitFor(`navigator.serviceWorker.ready.then(r => r.scope === ${JSON.stringify(URL_)})`), 'worker scope is the sub-folder');
  check(await ev(`!!document.querySelector('link[rel=manifest]') && fetch('manifest.webmanifest').then(r => r.ok)`), 'manifest is found relative to the page');
  await ev(`location.hash = '#/settings'`); await sleep(300);
  check((await text('main h2')) === 'Settings', 'routes work with no server help');
  server.kill(); await sleep(500);
  await page.reload();
  await ev(`location.hash = '#/'`); await sleep(300);
  check((await text('.status a.verlink')) === label, 'starts offline from the cache with the same version', await text('.status a.verlink'));
} finally {
  page.kill(); server.kill();
  fs.rmSync(root, { recursive: true, force: true });
}
log(failures() ? `\n${failures()} FAILED` : '\nall passed');
process.exit(failures() ? 1 : 0);
