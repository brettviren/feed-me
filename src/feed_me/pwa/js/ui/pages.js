// Pages are functions (route, ctx) -> template (pwa.md 4.3).  Text goes in through bindings only, never as markup.
import { html } from '../vendor/lit-html.js';
import { label, short, formatBuilt } from './label.js';
import { PHASE } from './update.js';
import { href } from './router.js';

/** Titles, toolbar highlight and the design section for every page; unbuilt ones render as a stub that says so. */
export const PAGES = {
  home:      { title: 'Home',      nav: 'home' },
  browse:    { title: 'Browse',    nav: 'browse',  section: '10.4 and 11' },
  search:    { title: 'Search',    nav: 'search',  section: '11' },
  recipe:    { title: 'Recipe',    nav: 'browse',  section: '10.1' },
  draft:     { title: 'New',       nav: 'new',     section: '10.3' },
  cook:      { title: 'Cook',      nav: 'cook',    section: '13' },
  kitchens:  { title: 'Kitchens',  nav: 'kitchen', section: '14.3' },
  kitchen:   { title: 'Kitchen',   nav: 'kitchen', section: '14.3' },
  inbox:     { title: 'Inbox',     nav: 'inbox',   section: '7.3' },
  recent:    { title: 'Recent',    nav: 'recent',  section: '7.3' },
  settings:  { title: 'Settings',  nav: 'settings' },
};

export const pageOf = route => PAGES[route.name] || { title: 'Not found', nav: '', missing: true };

export function home(ctx) {
  return html`
    <h2>Welcome</h2>
    <p class="muted">The shell is running and works offline.  Pages are built in the order of <code>docs/design/pwa.md</code>.</p>
    <a class="tile" href=${href('settings')}><b>Settings</b><span class="muted">version, updates, this device</span></a>
    <div class="status">${ctx.running ? html`<a href=${href('settings')}>${label(ctx.running)}</a>` : ''}</div>`;
}

export function stub(route) {
  const p = pageOf(route);
  return html`
    <h2>${p.title}</h2>
    <p class="muted">${p.missing ? 'There is no such page.' : html`Not built yet.  Designed in <code>pwa.md</code> section ${p.section}.`}</p>
    <p><a class="btn" href=${href('home')}>Home</a></p>`;
}

/** The phrase under "About this app" for each phase of the update check. */
export function updateStatus(u, checkedAtText) {
  switch (u.phase) {
    case PHASE.UNSUPPORTED: return 'This browser cannot keep the app offline, so there is nothing to update.';
    case PHASE.STARTING:    return 'Starting…';
    case PHASE.CHECKING:    return 'Checking…';
    case PHASE.APPLYING:    return `Updating to ${u.waiting ? u.waiting.version : 'the new build'}… the page will reload.`;
    case PHASE.AVAILABLE:   return `Update ready: ${u.waiting ? `${u.waiting.version} (build ${u.waiting.build}, ${formatBuilt(u.waiting.built)})` : 'a newer build'}.  Your data is not touched.`;
    case PHASE.OFFLINE:     return 'Could not check: offline.  This copy still works; updating needs the network.';
    default:                return `Up to date${checkedAtText ? `, checked ${checkedAtText}` : ''}.  This copy works offline; updating needs the network.`;
  }
}

export function settings(ctx) {
  const u = ctx.update;
  return html`
    <h2>Settings</h2>
    <h3>About this app</h3>
    <div class="card">
      <b>${label(ctx.running)}</b>
      <div class="muted">running from this device's cache</div>
      <div class="muted" aria-live="polite">${updateStatus(u, ctx.checkedAtText)}</div>
      <div class="actions">
        <button class="btn" ?disabled=${u.phase === PHASE.CHECKING || u.phase === PHASE.APPLYING || u.phase === PHASE.UNSUPPORTED} @click=${ctx.check}>Check for updates</button>
        ${u.phase === PHASE.AVAILABLE ? html`<button class="btn pri" @click=${ctx.apply}>Update now${u.waiting ? ` to ${u.waiting.version}` : ''}</button>` : ''}
      </div>
      <label class="check"><input type="checkbox" .checked=${ctx.autoApply} @change=${ctx.setAutoApply}>
        Apply updates when idle <span class="muted">(for development: never while cooking or editing)</span></label>
    </div>`;
}

export function banner(ctx) {
  const w = ctx.update.waiting;
  return html`
    <div class="updbar" role="status">
      <span class="msg">Update available: ${w ? short(w) : 'a newer build'}</span>
      <button class="btn" @click=${ctx.apply}>Update now</button>
      <button class="btn" @click=${ctx.later}>Later</button>
    </div>`;
}
