// The inbox and Keep in a real browser against the real hub: an offer arrives, is accepted, shows as Shared in the giver's structure, is kept into my
// catalog, and stays after the giver takes the share back; a device waiting for approval is approved from here.
// Run by hand:   HOME=/some/scratch node --experimental-websocket tests/e2e/inbox.mjs
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { launch, check, log, sleep, sh, failures } from './cdp.mjs';

const HUB_SH = path.join(path.dirname(fileURLToPath(import.meta.url)), 'hub.sh');
const APP = 'http://127.0.0.1:8767/app/';
const A = launch(9352);
const clickText = (p, sel, t) => p.ev(`[...document.querySelectorAll(${JSON.stringify(sel)})].find(e => e.textContent.includes(${JSON.stringify(t)}))?.click()`);
const setInput = (p, sel, v) => p.ev(`(() => { const i = document.querySelector(${JSON.stringify(sel)}); i.value = ${JSON.stringify(v)}; i.dispatchEvent(new Event('input', { bubbles: true })); })()`);
const submit = (p, sel) => p.ev(`document.querySelector(${JSON.stringify(sel)}).requestSubmit()`);
const wipe = p => p.ev(`(async () => { const { deleteIdb } = await import('./js/store/idb.js'); await deleteIdb('feed-me'); await deleteIdb('feed-me-auth'); })()`);
const inStore = (p, body) => p.ev(`(async () => { const { openStore } = await import('./js/store/open.js'); const o = await openStore(); try { const store = o.store; ${body} } finally { o.store.db.close(); } })()`);
const syncNow = async p => { await p.ev(`location.hash = '#/backend'`); await p.waitFor(`!!document.querySelector('.card .btn.pri')`); await clickText(p, '.card .btn', 'Sync now'); await sleep(400); await p.waitFor(`/synced/.test(document.body.textContent)`, 15000); };

try {
  const first = JSON.parse(sh('bash', HUB_SH, 'start').trim().split('\n').pop()).code;
  await A.connect();
  await A.nav(APP); await wipe(A); await A.reload();

  log('--- a stand-alone device has an inbox that says why it is empty');
  await A.ev(`location.hash = '#/inbox'`);
  check(await A.waitFor(`document.body.textContent.includes('stand-alone')`), 'it says there is nothing to receive until linked');

  log('--- linked: nothing is waiting');
  await A.ev(`location.hash = '#/backend'`);
  await A.waitFor(`!!document.querySelector('input[name=base]')`);
  await submit(A, 'form.stack'); await A.waitFor(`!!document.querySelector('input[name=code]')`);
  await setInput(A, 'input[name=code]', first); await setInput(A, 'input[name=handle]', 'ann'); await submit(A, 'form.stack');
  await A.waitFor(`/synced/.test(document.body.textContent)`, 20000);
  await A.ev(`location.hash = '#/inbox'`);
  check(await A.waitFor(`document.body.textContent.includes('Nothing is waiting for you')`, 10000), 'a new account has nothing waiting');

  log('--- someone offers me a catalog');
  sh('bash', HUB_SH, 'offer', 'ann');
  await syncNow(A);
  check(await A.waitFor(`!!document.querySelector('.badge')`, 10000), 'the bell shows a badge once the next sync has run');
  await A.ev(`location.hash = '#/inbox'`);
  check(await A.waitFor(`!!document.querySelector('[data-offer]')`, 10000), 'the offer is in the Inbox');
  const offer = await A.text('[data-offer]');
  check(/bea/.test(offer) && /Gifts/.test(offer) && /catalog/.test(offer), 'it says who it is from and what it is', offer.replace(/\s+/g, ' ').slice(0, 120));
  check(/offered you something/.test(await A.text('main')), 'and the notice is in the log');
  check((await inStore(A, `return (await store.listShares()).length`)) === 0, 'nothing has arrived before I accept');

  log('--- accepting it');
  await clickText(A, '[data-offer] .btn', 'Accept');
  check(await A.waitFor(`!document.querySelector('[data-offer]')`, 15000), 'the offer is gone from the Inbox');
  check(await A.waitFor(`true`) && (await inStore(A, `return (await store.listShares()).length`)) === 1, 'the share arrived with the sync that follows accepting');
  await A.ev(`location.hash = '#/shared'`);
  check(await A.waitFor(`document.querySelectorAll('.sharefolder').length === 1`, 10000), 'Shared shows it in the giver’s structure');
  check(/Sweet/.test(await A.text('.sharefolder summary')) && /Lemon tart/.test(await A.text('.sharefolder .body')), 'the folder Sweet holds Lemon tart');

  log('--- Keep asks first, then copies');
  await clickText(A, '.sharefolder .body .btn', 'Keep');
  check(await A.waitFor(`!!document.querySelector('.keepcard .btn.pri')`, 10000), 'a question comes before anything is copied');
  const q = await A.text('.keepcard');
  check(/1 item/.test(q) && /(\d) thing/.test(q) && /Mine/.test(q) && /Treated as the same as yours/.test(q) === false, 'it says what comes along', q.replace(/\s+/g, ' ').slice(0, 200));
  check((await inStore(A, `return (await store.db.scan('records', { index: 'type', lower: 'catalog', upper: 'catalog' })).length`)) === 0, 'and nothing is filed yet');
  await setInput(A, '.keepcard input[type=text], .keepcard input:not([type])', 'From bea');
  await A.ev(`document.querySelector('.keepcard .btn.pri').click()`);
  check(await A.waitFor(`!!document.querySelector('.keepcard, .okbox') && /Kept/.test(document.body.textContent)`, 10000), 'Keep reports what it did');
  const mine = await inStore(A, `const c = (await store.db.scan('records', { index: 'type', lower: 'catalog', upper: 'catalog' }))[0]; const lid = (await store.db.scan('lineages')).find(l => l.name === 'Lemon tart').lid; return { folders: c.items.filter(i => i.kind === 'folder').map(f => f.name), entries: c.items.filter(i => i.kind === 'entry').length, reasons: await store.reasonsFor((await store.head(lid)).vid) };`);
  check(JSON.stringify(mine.folders) === '["From bea","Sweet"]' && mine.entries === 1, 'it is filed in Mine under From bea / Sweet', JSON.stringify(mine));
  check(mine.reasons.includes('adopted'), 'and held as adopted', mine.reasons.join());

  log('--- what is kept stays when the share is taken back');
  sh('bash', HUB_SH, 'revoke', 'ann');
  await syncNow(A);
  await A.ev(`location.hash = '#/shared'`);
  check(await A.waitFor(`document.querySelectorAll('.sharefolder').length === 0`, 10000), 'Shared no longer shows it');
  await A.ev(`location.hash = '#/recipe/lemon-tart'`);
  check(await A.waitFor(`document.querySelector('main h2')?.textContent === 'Lemon tart'`, 10000), 'but the recipe opens');
  check(/Filed in/.test(await A.text('main')) && /From bea/.test(await A.text('main')), 'and says where it is filed', (await A.text('main')).replace(/\s+/g, ' ').slice(0, 160));

  log('--- a device waiting for approval is decided here');
  const made = await A.ev(`(async () => { try {
    const { openCredentials } = await import('./js/net/credentials.js'); const { Backend } = await import('./js/net/client.js'); const { enroll, makeDevice } = await import('./js/net/link.js');
    const link = await (await openCredentials()).get();
    const b = new Backend({ base: link.base, backendId: link.backendId, token: link.token, client: 'e2e', fetchFn: (...a) => fetch(...a) });
    const inv = await b.call('invite-create', { purpose: 'device', confirmation: true }, { request: true });
    window.__second = await enroll({ base: link.base, code: inv.code, uid: null, handle: 'ann', label: 'Kitchen tablet', fetchFn: (...a) => fetch(...a) });
    return window.__second.state; } catch (e) { return 'error: ' + e.message + ' ' + (e.reason || ''); } })()`);
  check(made === 'pending', 'a second device enrolled with my code is pending', String(made));
  const digits = await A.ev(`window.__second.check`);
  await syncNow(A);
  await A.ev(`location.hash = '#/inbox'`);
  check(await A.waitFor(`!!document.querySelector('[data-approval]')`, 10000), 'the Inbox asks me', (await A.text('main')).replace(/\s+/g, ' ').slice(0, 300));
  check((await A.text('[data-approval]')).includes('Kitchen tablet') && (await A.text('[data-approval] .check4')) === digits, 'it names the device and shows the same four digits', digits);
  await clickText(A, '[data-approval] .btn', 'Approve');
  check(await A.waitFor(`!document.querySelector('[data-approval]')`, 10000), 'approving removes the question', (await A.text('main')).replace(/\s+/g, ' ').slice(0, 300));
  await syncNow(A);
  await A.ev(`location.hash = '#/inbox'`);
  check(await A.waitFor(`/Kitchen tablet.*approved|approved/.test(document.body.textContent)`, 10000), 'and the log says the device was approved');
  await clickText(A, 'main .btn', 'Mark');
  check(await A.waitFor(`!document.querySelector('.badge')`, 10000), 'marking read clears the badge');
  await wipe(A);
} finally {
  A.kill();
  try { sh('bash', HUB_SH, 'stop'); } catch { /* already stopped */ }
}
log(failures() ? `\n${failures()} FAILED` : '\nall passed');
process.exit(failures() ? 1 : 0);
