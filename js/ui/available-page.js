// Browsing what others made available, one level at a time, and what was shared with me as the grantor structured it (pwa.md 11.3, protocol.md 6.5).
import { html } from '../vendor/lit-html.js';
import { href } from './router.js';
import { keepCard } from './keep-card.js';

const mb = n => (n < 1048576 ? `${Math.max(1, Math.round(n / 1024))} KB` : `${(n / 1048576).toFixed(1)} MB`);
const sources = active => html`<div class="scope" role="group" aria-label="Source">
  <a class=${active === 'mine' ? 'chip on' : 'chip'} data-nochip href=${href('browse')}>Mine</a>
  <a class=${active === 'shared' ? 'chip on' : 'chip'} data-nochip href=${href('shared')}>Shared</a>
  <a class=${active === 'available' ? 'chip on' : 'chip'} data-nochip href=${href('available')}>Available</a></div>`;
export { sources };

const notLinked = html`<p class="muted">Available content comes from a backend, and this device is stand-alone.  <a href=${href('backend')}>Link to a backend</a> to browse it.</p>`;

function loadAllBox(ctx, id, path, level) {
  const la = ctx.net.remote.loadAll, a = ctx.netActions, below = level.below;
  const mine = ctx.net.remote.mirrored.find(m => m.id === id);
  if (la && la.running && la.id === id) return html`<div class="card" aria-live="polite">Loading ${la.done} of ${la.total}… <span class="muted">${la.fetched} fetched</span><div class="actions"><button class="btn" @click=${a.stopLoadAll}>Stop</button></div></div>`;
  return html`<div class="card">
    <div>${below.entries} ${below.entries === 1 ? 'recipe' : 'recipes'}${below.folders ? ` in ${below.folders} ${below.folders === 1 ? 'folder' : 'folders'}` : ''} at or below here · about ${mb(below.bytes)}</div>
    ${la && la.id === id && !la.running ? html`<div class="okbox">${la.error ? la.error : `Loaded ${la.done} of ${la.total} (${la.fetched} new).`}</div>` : ''}
    <div class="actions"><button class="btn pri" @click=${() => { if (confirm(`Load ${below.entries} recipes (about ${mb(below.bytes)}) onto this device?`)) a.loadAll(id, path); }} ?disabled=${!below.entries}>Load all</button>
      ${mine ? html`<button class="btn" @click=${() => { if (confirm('Remove what was loaded from this catalog?  Anything you kept stays.')) a.unload(id); }}>Unload</button>` : ''}</div>
    ${mine ? html`<div class="muted">${mine.count} versions of this catalog are held on this device.</div>` : ''}</div>`;
}

export function availablePage(ctx, route) {
  const r = ctx.net.remote, a = ctx.netActions;
  const [id, ...path] = route.args.map(decodeURIComponent);
  if (!ctx.net.link || ctx.net.link.state !== 'active') return html`<h2>Browse</h2>${sources('available')}${notLinked}`;
  if (!id) {
    return html`<h2>Browse</h2>${sources('available')}
      ${r.error ? html`<div class="warnbox">Available is not reachable: ${r.error}.</div>` : ''}
      ${!r.catalogs ? html`<p class="muted">Asking the backend…</p>` : !r.catalogs.catalogs.length ? html`<p class="muted">Nothing is available yet.</p>` : r.catalogs.catalogs.map(c => html`
        <a class="tile" href=${href('available', c.id)}><b>${c.name}</b><span class="muted">${c.count} recipes · by ${c.owner.handle}</span></a>`)}
      <p class="muted">Nothing is loaded until you open it.  Opening a folder asks for that folder only.</p>`;
  }
  const lv = r.level;
  const crumbs = html`<nav class="crumbs"><a data-nochip href=${href('available')}>Available</a>${path.map((p, i) => html`<span class="sep">›</span><a data-nochip href=${href('available', id, ...path.slice(0, i + 1))}>${p}</a>`)}</nav>`;
  return html`<h2>${lv ? lv.catalog.name : 'Browse'}</h2>${crumbs}
    ${r.error ? html`<div class="warnbox">Not reachable: ${r.error}.</div>` : ''}
    ${!lv ? html`<p class="muted">Asking the backend…</p>` : html`
      ${loadAllBox(ctx, id, path, lv)}
      ${lv.nodes.map(n => (n.kind === 'folder'
        ? html`<a class="row" data-nochip href=${href('available', id, ...path, n.slug)}><span class="main"><span class="name">📁 ${n.name}</span><span class="sub block muted">${n.below.entries} recipes</span></span><span class="muted">›</span></a>`
        : html`<a class="row" href=${href(n.type, n.lid)} @click=${e => { e.preventDefault(); a.openHit(n); }}><span class="main"><span class="name">${n.name}</span>${r.opening === n.vid ? html`<span class="sub block muted">Fetching…</span>` : ''}</span><span class="muted">›</span></a>`))}
      ${lv.total > lv.offset + lv.nodes.length ? html`<div class="actions"><button class="btn" @click=${() => a.loadLevel(id, path, lv.offset + lv.nodes.length)}>More</button></div>` : ''}`}`;
}

function treeNodes(nodes, ctx, trail = []) {
  const keepBtn = (label, list) => (ctx.store.me ? html`<button class="btn small" @click=${e => { e.preventDefault(); ctx.keepActions.keepShared(label, list, trail); }}>Keep…</button>` : '');
  return nodes.map(n => (n.kind === 'folder'
    ? html`<details open class="sharefolder"><summary>📁 ${n.name} ${keepBtn(n.name, [n])}</summary><div class="body">${treeNodes(n.children, ctx, [...trail, n.name])}</div></details>`
    : html`<div class="row"><a class="main" href=${href(n.type, n.lid)}><span class="name">${n.name}</span></a>${keepBtn(n.name, [n])}</div>`));
}

/** What other people shared with me, as they structured it.  Keep copies some or all of it into my own catalogs. */
export function sharedPage(ctx) {
  const shares = ctx.net.remote.shares;
  return html`<h2>Browse</h2>${sources('shared')}
    ${ctx.keep ? keepCard(ctx) : ''}
    ${!ctx.net.link ? notLinked : !shares.length ? html`<p class="muted">Nothing has been shared with you.  When someone shares something and you accept it (see the <a href=${href('inbox')}>Inbox</a>), it appears here, organised as they organised it.</p>` : shares.map(s => html`
      <h3>${s.handle || s.owner} ${ctx.store.me ? html`<button class="btn small" @click=${() => ctx.keepActions.keepShared(`everything from ${s.handle || 'them'}`, s.tree)}>Keep all…</button>` : ''}</h3>${treeNodes(s.tree, ctx)}`)}`;
}
