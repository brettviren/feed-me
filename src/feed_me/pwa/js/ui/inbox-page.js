// The Inbox: what other people and my other devices ask of me, and what happened (pwa.md 7.3).  Approvals never interrupt: they wait here.
// Deciding needs the backend; the page shows what was last fetched when it is out of reach, and says so.
import { html } from '../vendor/lit-html.js';
import { href } from './router.js';
import { describeNotice } from '../net/inbox.js';
import { formatBuilt } from './label.js';

const when = iso => (iso ? formatBuilt(iso) : '');
const plural = (n, one, many = one + 's') => `${n} ${n === 1 ? one : many}`;

function approvalRow(ap, box, a) {
  const d = ap.data || {};
  const what = ap.subject === 'device' ? html`A new device${d.label ? html` <b>${d.label}</b>` : ''} wants to join your account.`
    : ap.subject === 'step_up' ? html`One of your devices asks to <b>${(d.action || 'do something').replace(/-/g, ' ')}</b>.`
    : ap.subject === 'kitchen' ? html`<b>${d.handle || 'Someone'}</b> asks to join a kitchen.`
    : html`<b>${d.handle || 'Someone'}</b> asks to become a contact.`;
  return html`<div class="card" data-approval=${ap.id}>
    <div>${what}</div>
    ${ap.check ? html`<div class="muted">Approve only if the other screen shows these digits:</div><div class="check4">${ap.check}</div>` : ''}
    <div class="muted">${when(ap.created)}</div>
    <div class="actions"><button class="btn pri" @click=${() => a.decideApproval(ap.id, true)} ?disabled=${box.working === ap.id}>Approve</button>
      <button class="btn" @click=${() => a.decideApproval(ap.id, false)} ?disabled=${box.working === ap.id}>Deny</button></div></div>`;
}

function offerRow(g, box, a) {
  const kind = g.covers.kind === 'catalog' ? 'a catalog' : g.covers.kind === 'folder' ? 'a folder' : g.covers.kind === 'kinds' ? 'ingredients and equipment' : `a ${g.covers.kind}`;
  return html`<div class="card" data-offer=${g.id}>
    <div><b>${g.owner_handle || 'Someone'}</b> offers you ${kind}${g.covers.name ? html`: <b>${g.covers.name}</b>` : ''}.</div>
    <div class="muted">Accepting shows it under Browse > Shared, organised as they organised it.  You can then keep what you like; you can leave the rest.${g.follow_new ? '  New things added to it will appear too.' : ''}</div>
    <div class="actions"><button class="btn pri" @click=${() => a.acceptOffer(g.id)} ?disabled=${box.working === g.id}>Accept</button>
      <button class="btn" @click=${() => a.declineOffer(g.id)} ?disabled=${box.working === g.id}>Decline</button></div></div>`;
}

export function inboxPage(ctx) {
  const { net } = ctx, a = ctx.netActions;
  if (!net.link) return html`<h2>Inbox</h2><p class="muted">The inbox is where a backend tells you that a device is waiting for approval, that someone offered you something to look at, or what changed on your account.  This device is stand-alone, so there is nothing here.  <a href=${href('backend')}>Link to a backend</a>.</p>`;
  const box = net.inbox, unread = net.sync.unread || 0;
  return html`<h2>Inbox</h2>
    ${net.link.state === 'lost' ? html`<div class="warnbox">This device is no longer linked, so nothing new can arrive.  <a href=${href('backend')}>Backend</a></div>` : ''}
    ${box.offline ? html`<div class="muted" role="status">Offline: showing what was last fetched.  Deciding needs the backend.</div>` : ''}
    ${box.error ? html`<div class="warnbox" role="alert">${box.error}</div>` : ''}
    ${!box.loaded ? html`<p class="muted">Opening…</p>` : html`
      ${box.approvals.length ? html`<h3>Waiting for you</h3>${box.approvals.map(ap => approvalRow(ap, box, a))}` : ''}
      ${box.offers.length ? html`<h3>Offered to you</h3>${box.offers.map(g => offerRow(g, box, a))}` : ''}
      ${!box.approvals.length && !box.offers.length ? html`<p class="muted">Nothing is waiting for you.</p>` : ''}
      ${box.notices.length ? html`<h3>What happened</h3>
        ${unread ? html`<div class="actions"><button class="btn" @click=${a.markAllRead}>Mark ${plural(unread, 'item')} read</button></div>` : ''}
        ${box.notices.slice(0, 50).map(n => { const d = describeNotice(n); return html`<div class=${n.read ? 'row' : 'row unread'}><span class="main">${d.text}<span class="sub block muted">${when(n.at)}</span></span></div>`; })}` : html`<p class="muted">No notices yet.</p>`}`}`;
}
