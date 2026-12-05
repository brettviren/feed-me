// Linking to a backend and the state of the link (pwa.md 15.1, 15.2, protocol.md 6.1).  Stand-alone is the normal state; linking is an offer, never a need.
import { html } from '../vendor/lit-html.js';
import { href } from './router.js';
import { syncLabel } from './net-controller.js';
import { formatBuilt } from './label.js';

const clock = iso => (iso ? formatBuilt(iso) : 'never');

function linkForm(ctx) {
  const f = ctx.net.form, a = ctx.netActions;
  return html`
    <p class="muted">Without a backend this app is complete: your recipes stay on this device.  Linking one lets your devices share your library, lets you share with other people, and lets you
      find what others made available.  Nothing is sent until you link.</p>
    ${f.step === 'form' ? html`
      <form class="stack" @submit=${a.lookAt}>
        <label>Backend address<input name="base" .value=${f.base} @input=${e => a.setForm({ base: e.target.value })} placeholder="https://feed.example/" autocomplete="off" required></label>
        <button class="btn pri" type="submit" ?disabled=${f.working}>${f.working ? 'Looking…' : 'Look'}</button>
      </form>` : ''}
    ${f.step === 'probe' && f.probe ? html`
      <div class="card"><b>${f.probe.name}</b> at <b>${f.probe.host}</b><div class="muted">${f.probe.software} · ${f.probe.registration === 'open' ? 'open to anyone' : 'by invitation'}</div>
        ${!f.probe.secure ? html`<div class="warnbox">This address is not https.  A credential is sent only over https or to this machine, so linking is not possible here.</div>` : ''}
        <p>Linking uploads <b>your recipes, ratings, notes and kitchens</b> to this server, and keeps them in step across your devices.  You can unlink at any time; what is on this device stays.</p></div>
      <form class="stack" @submit=${a.link}>
        <label>Code from the person who runs it<input name="code" .value=${f.code} @input=${e => a.setForm({ code: e.target.value })} placeholder="ABCDE-FGHJK or fmi_…" autocomplete="off" autocapitalize="characters" required></label>
        <label>Account name <span class="muted">(for a typed code: the account the code belongs to)</span><input name="handle" .value=${f.handle} @input=${e => a.setForm({ handle: e.target.value })} autocomplete="off" autocapitalize="off"></label>
        <div class="actions"><button class="btn pri" type="submit" ?disabled=${f.working || !f.probe.secure}>${f.working ? 'Linking…' : 'Link this device'}</button><button type="button" class="btn" @click=${() => a.setForm({ step: 'form', probe: null, code: '' })}>Back</button></div>
      </form>` : ''}
    ${f.step === 'pending' ? pendingCard(ctx) : ''}
    ${f.error ? html`<div class="warnbox" role="alert">${f.error}</div>` : ''}`;
}

function pendingCard(ctx) {
  const link = ctx.net.link, a = ctx.netActions;
  return html`<div class="card"><b>Waiting for approval</b>
    <p>Open feed-me on one of your other devices and approve this one.  Both screens show the same four digits:</p>
    <div class="check4">${link.check}</div>
    <div class="actions"><button class="btn pri" @click=${a.checkApproval} ?disabled=${ctx.net.form.working}>Check now</button><button class="btn" @click=${a.unlink}>Cancel</button></div></div>`;
}

function linked(ctx) {
  const { link, sync } = ctx.net, a = ctx.netActions;
  return html`
    <div class="card">
      <div><b>${link.name || 'feed-me'}</b> at ${new URL(link.base).host}</div>
      <div class="muted">${link.account.handle} · this device is <b>${link.scope}</b>${link.kitchen ? ' (a kitchen tablet)' : ''}</div>
      <div class="muted" aria-live="polite">${syncLabel(ctx.net)}${sync.error && sync.phase !== 'idle' ? html` · ${sync.error}` : ''}</div>
      <div class="muted">Last synced: ${clock(sync.lastOk)}</div>
      <div class="actions"><button class="btn pri" @click=${a.syncNow} ?disabled=${sync.phase === 'syncing'}>Sync now</button><button class="btn" @click=${() => { if (confirm('Unlink this device?  Your library stays here; it stops syncing.')) a.unlink(); }}>Unlink…</button></div>
    </div>
    ${link.state === 'lost' ? html`<div class="warnbox">This device is no longer linked (its credential was revoked or expired).  Your data is all still here.  Link again with a new code.<div class="actions"><button class="btn" @click=${a.unlink}>Forget this link and link again</button></div></div>` : ''}
    ${sync.refused.length ? html`<h3>Not accepted by the backend</h3><p class="muted">These stay on this device and are not sent again unchanged.</p>
      ${sync.refused.slice(-8).map(r => html`<div class="row"><span class="main"><b>${r.kind}</b> <span class="muted">${r.reason}</span><span class="sub block muted">${r.detail || ''}</span></span></div>`)}` : ''}
    ${sync.problems.length ? html`<h3>Refused from the backend</h3><p class="muted">Lines the backend sent that failed their checks, and were not stored.</p>${sync.problems.slice(-5).map(p => html`<div class="warnbox">${p.sub}: ${p.why}</div>`)}` : ''}`;
}

export function backendPage(ctx) {
  const { net } = ctx;
  return html`
    <h2>Backend</h2>
    ${!net.ready ? html`<p class="muted">Opening…</p>` : net.link && (net.link.state === 'active' || net.link.state === 'lost') ? linked(ctx) : net.link && net.link.state === 'pending' ? pendingCard(ctx) : linkForm(ctx)}
    ${net.link ? '' : html`<p class="muted">Your library is safe: <a href=${href('data')}>Data and versions</a> can export it any time.</p>`}`;
}
