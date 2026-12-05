// Pages are functions (route, ctx) -> template (pwa.md 4.3).  Text goes in through bindings only, never as markup.
import { html } from '../vendor/lit-html.js';
import { label, short, formatBuilt } from './label.js';
import { PHASE } from './update.js';
import { href } from './router.js';
import { syncLabel } from './net-controller.js';
import { sources } from './available-page.js';

/** Titles, toolbar highlight and the design section for every page; unbuilt ones render as a stub that says so. */
export const PAGES = {
  home:      { title: 'Home',      nav: 'home' },
  browse:    { title: 'Browse',    nav: 'browse' },
  data:      { title: 'Data',      nav: 'settings' },
  backend:   { title: 'Backend',   nav: 'settings' },
  available: { title: 'Available', nav: 'browse' },
  shared:    { title: 'Shared',    nav: 'browse' },
  search:    { title: 'Search',    nav: 'search' },
  catalog:   { title: 'Catalogs',  nav: 'browse' },
  plan:      { title: 'Plan',      nav: 'cook' },
  lists:     { title: 'Lists',     nav: 'kitchen' },
  list:      { title: 'List',      nav: 'kitchen' },
  recipe:    { title: 'Recipe',    nav: 'browse',  section: '10.1' },
  menu:      { title: 'Menu',      nav: 'browse',  section: '10.1' },
  dish:      { title: 'Dish',      nav: 'browse',  section: '10.1' },
  meal:      { title: 'Meal',      nav: 'browse',  section: '10.1' },
  ingredient: { title: 'Ingredient', nav: 'browse', section: '9.2' },
  equipment: { title: 'Equipment', nav: 'browse',  section: '9.2' },
  draft:     { title: 'New',       nav: 'new' },
  edit:      { title: 'Edit',      nav: 'new' },
  cook:      { title: 'Cook',      nav: 'cook' },
  kitchens:  { title: 'Kitchens',  nav: 'kitchen' },
  kitchen:   { title: 'Kitchen',   nav: 'kitchen' },
  inbox:     { title: 'Inbox',     nav: 'inbox',   section: '7.3' },
  recent:    { title: 'Recent',    nav: 'recent',  section: '7.3' },
  settings:  { title: 'Settings',  nav: 'settings' },
};

export const ITEM_TYPES = ['recipe', 'menu', 'dish', 'meal', 'ingredient', 'equipment'];

/** The title shown for a route: an item's own name once it is loaded. */
export function titleOf(route, ctx) {
  if (ITEM_TYPES.includes(route.name) && ctx.item && ctx.item.page && ctx.item.page.name) return ctx.item.page.name;
  return pageOf(route).title;
}

export const pageOf = route => PAGES[route.name] || { title: 'Not found', nav: '', missing: true };

export function home(ctx) {
  return html`
    <h2>Welcome</h2>
    <form role="search" class="searchbar" @submit=${ctx.homeSearch}><input type="search" name="q" placeholder="Search recipes, ingredients…" autocomplete="off" aria-label="Search"><button class="btn" type="submit">Search</button></form>
    <p class="muted">The shell is running and works offline.  Pages are built in the order of <code>docs/design/pwa.md</code>.</p>
    ${storeNote(ctx.store)}
    ${ctx.store.status === 'ready' && !ctx.store.me ? welcome(ctx) : ''}
    ${(ctx.sessions || []).map(s => html`<a class="continue" href=${href('cook', s.id)}><div class="k">Cooking now</div><b>${s.name}</b><div class="sub muted">${s.events.length} things recorded</div></a>`)}
    ${(ctx.drafts || []).slice(0, 3).map(d => html`<a class="continue" href=${href('edit', d.lid)}><div class="k">Editing</div><b>${d.name}</b><div class="sub muted">${d.type}${d.base ? '' : ' · never finalized'}</div></a>`)}
    <a class="tile" href=${href('browse')}><b>Browse</b><span class="muted">${ctx.store.counts ? countsLine(ctx.store.counts) : 'what is on this device'}</span></a>
    <a class="tile" href=${href('settings')}><b>Settings</b><span class="muted">version, updates, this device</span></a>
    <div class="status">${ctx.net ? html`<a class="synclink" href=${href('backend')}>${syncLabel(ctx.net)}</a> · ` : ''}${ctx.running ? html`<a class="verlink" href=${href('settings')}>${label(ctx.running)}</a>` : ''}</div>`;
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
    <h3>This device</h3>
    <a class="tile" href=${href('backend')}><b>Backend</b><span class="muted">${ctx.net ? syncLabel(ctx.net) : 'stand-alone'}</span></a>
    <a class="tile" href=${href('data')}><b>Data and versions</b><span class="muted">what is stored here, load a file, remove it</span></a>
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

// ---- the local store (pwa.md 6) -----------------------------------------------------------------------------------------------

const TYPE_ORDER = ['recipe', 'menu', 'dish', 'meal', 'ingredient', 'equipment'];
const TYPE_LABEL = { recipe: 'Recipes', menu: 'Menus', dish: 'Dishes', meal: 'Meals', ingredient: 'Ingredients', equipment: 'Equipment' };

export const countsLine = c => {
  const parts = TYPE_ORDER.filter(t => c.lineagesByType[t]).map(t => `${c.lineagesByType[t]} ${TYPE_LABEL[t].toLowerCase()}`);
  return parts.length ? parts.join(' · ') : 'nothing yet: load some in Settings > Data';
};

/** What the store's state means to the person, for the states that are not "ready". */
export function storeNote(st) {
  switch (st.status) {
    case 'ready': return '';
    case 'opening': return html`<p class="muted">Opening local data…</p>`;
    case 'migrating': return html`<p class="muted">Updating storage… it is safe to leave; it resumes.</p>`;
    case 'unavailable': return html`<div class="warnbox">This browser cannot keep data here (a private window?).  You can look around, but nothing is kept.</div>`;
    case 'newer-layout': return html`<div class="warnbox">The data on this device was saved by a newer version of feed-me.  Nothing has been changed.  <a href=${href('settings')}>Update the app</a>.</div>`;
    case 'blocked': return html`<div class="warnbox">Close other feed-me tabs to continue.</div>`;
    case 'closed': return html`<div class="warnbox">Another tab updated the storage.  Reload this page to finish updating.</div>`;
    default: return html`<div class="warnbox">Local storage failed: ${st.error ? String(st.error.message || st.error) : 'unknown error'}.</div>`;
  }
}

export function browse(ctx, route) {
  const st = ctx.store, b = ctx.browse;
  const type = route.query.type || 'recipe';
  const tabs = TYPE_ORDER.filter(t => (st.counts && st.counts.lineagesByType[t]) || t === type);
  return html`
    <h2>Browse</h2>
    ${sources('mine')}
    ${storeNote(st)}
    <div class="actions"><a class="btn" href=${href('catalog')}>Catalogs…</a></div>
    <div class="tabs" role="tablist">
      ${tabs.map(t => html`<a role="tab" aria-selected=${t === type ? 'true' : 'false'} href=${href('browse') + '?type=' + t}>${TYPE_LABEL[t]}${st.counts && st.counts.lineagesByType[t] ? html` <span class="muted">${st.counts.lineagesByType[t]}</span>` : ''}</a>`)}
    </div>
    ${b.error ? html`<div class="warnbox">${b.error}</div>` : ''}
    ${b.rows.map(r => html`
      <a class="row" href=${href(r.type, r.lid)}><span class="main"><span class="name">${r.name}</span></span><span class="muted">›</span></a>`)}
    ${!b.loading && st.status === 'ready' && !b.rows.length ? html`<p class="muted">Nothing of this kind on this device.  <a href=${href('data')}>Load some</a>.</p>` : ''}
    <div class="actions">
      ${route.query.after ? html`<a class="btn" href=${href('browse') + '?type=' + type}>« First</a>` : ''}
      ${b.next ? html`<a class="btn" href=${href('browse') + '?type=' + type + '&after=' + encodeURIComponent(JSON.stringify(b.next))}>Next ${b.rows.length} ›</a>` : ''}
    </div>`;
}

const mb = n => (n == null ? '?' : `${(n / 1048576).toFixed(1)} MB`);

export function data(ctx) {
  const st = ctx.store, c = st.counts, imp = ctx.importing;
  return html`
    <h2>Data and versions</h2>
    ${storeNote(st)}
    <div class="card">
      <div><b>Storage layout ${st.layout ?? '?'}</b> · schema generation ${st.generation ?? '?'}</div>
      <div class="muted">${c ? html`${c.versions} versions in ${c.lineages} lineages · ${c.drafts} drafts · ${c.records} records · ${c.blobs} images` : '…'}</div>
      <div class="muted">${c ? countsLine(c) : ''}</div>
      <div class="muted">Used on this device: ${mb(st.usage)}${st.quota ? ` of ${mb(st.quota)} available` : ''}</div>
    </div>
    <h3>Load data</h3>
    <p class="muted">A feed-me JSONL file: versions are checked against their IDs, and what is already here is left as it is.</p>
    <label class="btn">Choose a .jsonl file
      <input type="file" accept=".jsonl,.json,application/json,text/plain" @change=${ctx.importFile} ?disabled=${st.status !== 'ready' || (imp && imp.running)} class="filein"></label>
    ${imp ? html`<div class="card" aria-live="polite">
      ${imp.running ? html`Loading ${imp.name}: ${imp.done} of ${imp.total} lines…` : imp.error ? html`<b>Could not load ${imp.name}.</b> ${imp.error}` : html`
        <b>Loaded ${imp.name}</b><div class="muted">${imp.sum.versions} new versions (${imp.sum.duplicates} already here) · ${imp.sum.drafts} drafts · ${imp.sum.records} records · ${imp.sum.blobs} images${imp.sum.newer ? ` · ${imp.sum.newer} need a newer app` : ''}${imp.sum.skipped ? ` · ${imp.sum.skipped} lines of an unknown kind skipped` : ''}</div>
        <div class="muted">${imp.ms.toFixed(0)} ms</div>
        ${imp.sum.rejected.length ? html`<div class="warnbox"><b>${imp.sum.rejected.length} refused:</b> ${imp.sum.rejected.slice(0, 5).map(r => html`<div>line ${r.line}: ${r.why}</div>`)}${imp.sum.rejected.length > 5 ? html`<div>…</div>` : ''}</div>` : ''}`}
    </div>` : ''}
    <h3>Remove</h3>
    <button class="btn" @click=${ctx.clearData} ?disabled=${st.status !== 'ready'}>Delete the data on this device…</button>
    <p class="muted">Removes everything held here.  Settings and the app itself stay.</p>`;
}

/** The first thing a person with an empty device sees: start here, or say which of the people in the data they are. */
function welcome(ctx) {
  const users = ctx.store.users || [];
  if (!users.length) {
    return html`<div class="card"><b>Start here</b>
      <p class="muted">Pick a short name for yourself.  Your tags, ratings and notes, and later your kitchens and lists, are kept on this device under it.  Nothing is sent anywhere.</p>
      <form class="searchbar" @submit=${ctx.startHere}><input name="handle" placeholder="a handle, like ann" autocomplete="off" autocapitalize="off" aria-label="Your handle" required><button class="btn pri" type="submit">Start</button></form></div>`;
  }
  return html`<div class="card"><b>Whose library is this?</b>
    <p class="muted">The data on this device belongs to ${users.length} people.  Choose the one you are.</p>
    <div class="actions">${users.map(u => html`<button class="btn" @click=${() => ctx.iAm(u.id)}>${u.handle || u.id.slice(0, 8)}</button>`)}</div></div>`;
}
