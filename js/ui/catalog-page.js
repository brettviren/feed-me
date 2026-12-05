// My catalogs: the list, one catalog and its folders, and the small forms that change them (docs/design/pwa.md 10.4).  One row has one open edit at a time.
import { html } from '../vendor/lit-html.js';
import { href } from './router.js';

const plural = (n, one, many = one + 's') => `${n} ${n === 1 ? one : many}`;
const field = (e, name) => String(new FormData(e.target).get(name) || '');
const crumbs = (c, view) => html`<nav class="crumbs"><a data-nochip href=${href('catalog')}>Catalogs</a>${c.cat ? html`<span class="sep">›</span><a data-nochip href=${href('catalog', c.cat.slug)}>${c.cat.name}</a>` : ''}${c.trail.map((f, i) => html`<span class="sep">›</span><a data-nochip href=${href('catalog', c.cat.slug, ...c.trail.slice(0, i + 1).map(x => x.slug))}>${f.name}</a>`)}</nav>`;

function nameForm(label, value, submit, cancel, button = 'Save') {
  return html`<form class="stack inline" @submit=${e => { e.preventDefault(); submit(field(e, 'name')); }}>
    <label>${label}<input name="name" .value=${value} autocomplete="off" required></label>
    <div class="actions"><button class="btn pri" type="submit">${button}</button><button class="btn" type="button" @click=${cancel}>Cancel</button></div></form>`;
}

function rowEditor(c, row, a) {
  const where = row.parent || '';
  const options = c.paths.filter(p => p.eid !== row.eid);
  return html`<div class="card rowedit" data-edit=${row.eid}>
    <label>Move to
      <select @change=${e => a.move(row.eid, e.target.value)}>
        <option value="" ?selected=${where === ''}>(top of ${c.cat.name})</option>
        ${options.map(p => html`<option value=${p.eid} ?selected=${where === p.eid}>${p.path}</option>`)}
      </select></label>
    ${row.kind === 'entry' && row.target && row.target.vid ? html`<label class="check"><input type="checkbox" .checked=${!!row.follow} @change=${e => a.follow(row.eid, e.target.checked)}> Tell me when the author makes a new version</label>` : ''}
    <div class="actions"><button class="btn" @click=${() => { if (row.kind === 'entry' || confirm(`Remove the folder ${row.name} and what is in it from this catalog?  Nothing is deleted from your library.`)) a.remove(row.eid); }}>Remove${row.kind === 'folder' ? ' folder' : ' from catalog'}</button>
      <button class="btn" @click=${() => a.edit(row.eid)}>Done</button></div></div>`;
}

function rowView(c, row, a) {
  const t = row.kind === 'folder' ? html`<a class="main" data-nochip href=${href('catalog', c.cat.slug, ...c.trail.map(f => f.slug), row.slug)}><span class="name">📁 ${row.name}</span><span class="sub block muted">${plural(row.below, 'thing')}</span></a>`
    : row.held ? html`<a class="main" href=${href(row.type, row.target.lid)}><span class="name">${row.name}</span><span class="sub block muted">${row.type}${row.target.vid ? ' · pinned' : ''}${row.follow ? ' · following' : ''}</span></a>`
    : html`<span class="main"><span class="name muted">${row.name}</span><span class="sub block muted">not on this device</span></span>`;
  return html`<div class="row">${t}<button class="btn small" aria-label=${`Change ${row.name}`} @click=${() => a.edit(row.eid)}>⋯</button></div>${c.editing === row.eid ? rowEditor(c, row, a) : ''}`;
}

function list(c, a) {
  return html`<h2>Catalogs</h2>
    <p class="muted">A catalog is where you file things, in folders.  Filing never copies or deletes anything.</p>
    ${c.list.map(k => html`<a class="tile" href=${href('catalog', k.slug)}><b>${k.name}</b><span class="muted">${plural((k.items || []).filter(i => !i.deleted && i.kind === 'entry').length, 'thing')}</span></a>`)}
    ${!c.list.length ? html`<p class="muted">You have no catalogs yet.  Filing something, or keeping it, makes <b>Mine</b>.</p>` : ''}
    ${c.adding === 'catalog' ? nameForm('Name of the new catalog', '', a.newCatalog, () => a.adding('catalog'), 'Make it') : html`<div class="actions"><button class="btn" @click=${() => a.adding('catalog')}>New catalog…</button></div>`}`;
}

export function catalogPage(ctx, route) {
  const c = ctx.catalog, a = ctx.catalogActions;
  if (!ctx.store.me && ctx.store.status === 'ready') return html`<h2>Catalogs</h2><p class="muted">Say who you are first (Start here on Home); catalogs belong to a person.</p>`;
  if (c.status === 'loading' || (route.args[0] || null) !== c.ref) return html`<h2>Catalogs</h2><p class="muted">Looking…</p>`;
  if (c.status === 'error') return html`<h2>Catalogs</h2><div class="warnbox">${c.error}</div>`;
  if (c.status === 'missing') return html`<h2>Not found</h2>${crumbs(c)}<p class="muted">There is no such catalog or folder here.  <a href=${href('catalog')}>All catalogs</a></p>`;
  if (!route.args[0]) return html`${list(c, a)}${c.error ? html`<div class="warnbox" role="alert">${c.error}</div>` : ''}`;
  const title = c.trail.length ? c.trail[c.trail.length - 1].name : c.cat.name;
  return html`<h2>${title}</h2>${crumbs(c)}
    ${c.error ? html`<div class="warnbox" role="alert">${c.error}</div>` : ''}
    ${c.rows.map(r => rowView(c, r, a))}
    ${!c.rows.length ? html`<p class="muted">Nothing here yet.  File things from their own pages (<b>File in…</b>), or keep what others shared.</p>` : ''}
    ${c.adding === 'folder' ? nameForm('Name of the new folder', '', a.newFolder, () => a.adding('folder'), 'Make it')
      : c.adding === 'rename' ? nameForm('New name', title, a.renameHere, () => a.adding('rename'))
      : html`<div class="actions"><button class="btn" @click=${() => a.adding('folder')}>New folder…</button><button class="btn" @click=${() => a.adding('rename')}>Rename…</button>
        ${c.folder.eid ? html`<button class="btn" @click=${() => { if (confirm(`Remove the folder ${title} and what is in it from this catalog?  Nothing is deleted from your library.`)) a.removeHere(); }}>Remove folder…</button>` : ''}</div>`}`;
}

/** On an item's page: where it is filed, with the means to file it somewhere else or take it out of one. */
export function fileSection(ctx, p) {
  const a = ctx.catalogActions, cats = (ctx.catalog && ctx.catalog.list) || [];
  const entries = p.filed || [];
  const open = ctx.catalog && ctx.catalog.adding === 'file:' + p.lid;
  return html`<div class="filed">
    ${entries.length ? html`<div class="muted">Filed in ${entries.map(f => html`<span class="chip">${f.catalog}${f.path ? ` / ${f.path}` : ''}<button class="x" aria-label=${`Take out of ${f.catalog}`} title="Take out of this catalog" @click=${() => a.unfile(f.eid, f.catalog)}>×</button></span>`)}</div>` : ''}
    ${p.mine ? (open ? html`<form class="stack inline" @submit=${e => { e.preventDefault(); a.file(p.lid, field(e, 'catalog'), field(e, 'path')); }}>
        <label>Catalog <input name="catalog" list="catalog-names" value="Mine" autocomplete="off"></label><datalist id="catalog-names">${cats.map(k => html`<option value=${k.name}>`)}</datalist>
        <label>Folder <span class="muted">(optional; Dessert/Pies; made if new)</span><input name="path" autocomplete="off"></label>
        <div class="actions"><button class="btn pri" type="submit">File it</button><button class="btn" type="button" @click=${() => a.adding('file:' + p.lid)}>Cancel</button></div></form>`
      : html`<div class="actions"><button class="btn small" @click=${() => a.adding('file:' + p.lid)}>File in…</button></div>`) : ''}
    ${ctx.catalog && ctx.catalog.error && open ? html`<div class="warnbox" role="alert">${ctx.catalog.error}</div>` : ''}</div>`;
}
