// The item pages (pwa.md 10.1, 9.2): recipe, menu, dish and meal, and ingredient and equipment.  Read-only for now: the action row,
// scaling, the Yours layer and the timeline views arrive with the features they need.
import { keepCard } from './keep-card.js';
import { fileSection } from './catalog-page.js';
import { html } from '../vendor/lit-html.js';
import { href } from './router.js';
import { dietLabel } from './search-page.js';
import { formatBuilt } from './label.js';
import { RATING_DIMS } from '../store/yours.js';

const KIND_LABEL = { recipe: 'Recipes', menu: 'Menus', dish: 'Dishes', meal: 'Meals', ingredient: 'Ingredients', equipment: 'Equipment' };
/** A state of a piece of equipment: temp_c 200 reads "temp 200 °C". */
const stateText = (k, v) => (k.endsWith('_c') ? `${k.slice(0, -2).replace(/_/g, ' ')} ${v} °C` : `${k.replace(/_/g, ' ')} ${v}`);
const itemHref = l => (l.lid && l.type ? href(l.type, l.lid) : '#/');
const link = l => (l.lid ? html`<a href=${itemHref(l)}>${l.name}</a>` : html`<span class="muted">${l.name || '(not on this device)'}</span>`);

const crumbs = type => html`<nav class="crumbs" aria-label="Where this lives"><a data-nochip href=${href('browse')}>Browse</a><span class="sep">›</span><a data-nochip href=${href('browse') + '?type=' + type}>${KIND_LABEL[type] || type}</a></nav>`;

function banners(p) {
  return html`
    ${p.isHead === false ? html`<div class="warnbox">An older version.  <a data-nochip href=${href(p.type, p.lid)}>Show the current one</a>.</div>` : ''}
    ${p.diverged && p.isHead ? html`<div class="warnbox">This has ${p.heads.length} current versions (it was changed in two places).  The latest by ID is shown.</div>` : ''}`;
}

function layerOfVersion(p, ctx) {
  return html`
    <section class="layer"><h3>Part of this version <span title="Locked once finalized">🔒</span></h3>
      <div>${p.author.handle}${p.mine ? ' (you)' : ''} · <code title=${p.vid}>${p.vid.slice(7, 15)}</code>${p.finalizedAt ? html` · ${formatBuilt(p.finalizedAt)}` : ''}</div>
      ${p.credits.length ? html`<div class="muted">Credits: ${p.credits.map(c => (typeof c === 'string' ? c : c.name || JSON.stringify(c))).join(', ')}</div>` : ''}
      ${p.links.length ? html`<div class="muted">${p.links.map(l => html`<a href=${safeUrl(l.url)} rel="noopener noreferrer" target="_blank">${l.title || l.url}</a> `)}</div>` : ''}
      ${p.notes ? html`<p class="notes">${p.notes}</p>` : ''}
    </section>
    ${yours(p, ctx)}`;
}

const stars = (score, onPick) => [1, 2, 3, 4, 5].map(n => html`<button type="button" class=${n <= score ? 'star on' : 'star'} aria-label=${`${n} of 5`} aria-pressed=${n === score ? 'true' : 'false'} @click=${() => onPick(n)}>★</button>`);

/** The second layer of every page: what I say about it, always editable, private (12.1). */
function yours(p, ctx) {
  const y = p.yours, h = ctx.yours;
  if (!ctx.store.me) return html`<section class="layer yours"><h3>Yours</h3><div class="muted">Choose who you are on <a data-nochip href=${href('home')}>Home</a> to add your own tags, ratings and notes.</div></section>`;
  return html`
    <section class="layer yours"><h3>Yours <span class="muted note">Only you see this</span></h3>
      <div class="tags">${y.tags.map(t => html`<span class="chip yours">${t.word}<button type="button" class="x" aria-label=${`Remove ${t.word}`} @click=${() => h.remove(t.id)}>×</button></span>`)}</div>
      <form class="addtag" @submit=${h.addTag}><input name="tag" placeholder="add a tag" autocomplete="off" autocapitalize="off" aria-label="Add a tag"><button class="btn" type="submit">＋ Tag</button></form>
      ${p.facts ? html`<div class="ratings">${RATING_DIMS.map(d => html`<div class="rating"><span class="dim">${d}</span><span class="stars">${stars(y.ratings[d] ? y.ratings[d].score : 0, n => h.rate(d, n))}</span></div>`)}</div>` : ''}
      ${y.notes.map(n => html`<div class="note-row"><p class="notes">${n.text}</p><span class="muted">${formatBuilt(n.at)}</span> <button type="button" class="btn small" @click=${() => h.remove(n.id)}>Remove</button></div>`)}
      <form class="addnote" @submit=${h.addNote}><textarea name="note" rows="2" placeholder="add a note" aria-label="Add a note"></textarea><button class="btn" type="submit">Save note</button></form>
    </section>`;
}

/** Only web links are links; anything else (javascript:, data:) is shown as text by the browser being given nothing to follow. */
const safeUrl = u => (/^https?:\/\//i.test(String(u)) ? u : '#/');

function history(p) {
  if (p.history.length < 2) return '';
  return html`<details><summary>History · ${p.history.length} versions</summary><div class="body">
    ${[...p.history].reverse().map(h => html`<div class="row"><span class="main">${h.shown ? html`<b>${h.name}</b>` : html`<a data-nochip href=${href(p.type, p.lid) + '?v=' + encodeURIComponent(h.vid)}>${h.name}</a>`}
      <span class="muted"> ${h.current ? 'current · ' : ''}${h.vid.slice(7, 15)}</span></span></div>`)}</div></details>`;
}


function graph(p) {
  const f = p.facts;
  const visible = p.steps.filter(s => !s.auto);
  return html`
    <div class="facts">
      ⏱ ${f.totalTimeText}${f.activeTimeText ? html` · ${f.activeTimeText} hands-on` : ''}${f.portions ? html` · ${f.portions} portions` : ''} · ${f.steps} steps
    </div>
    ${dietLabel(f) ? html`<div class="facts">${dietLabel(f)} <span class="muted">(${f.declared} of ${f.ingredientCount} ingredients declare an animal source)</span>${f.allergens.length ? html` · contains ${f.allergens.join(', ')}` : ''}</div>` : ''}
    <div>${p.course.map(c => html`<a class="chip" data-nochip href=${href('search') + '?q=' + encodeURIComponent('course:' + c)}>${c}</a>`)}
      ${p.tags.map(t => html`<a class="chip" data-nochip href=${href('search') + '?q=' + encodeURIComponent('tag:' + t)}>${t}</a>`)}
      ${p.origin && p.origin.cultures ? p.origin.cultures.map(c => html`<span class="chip">${c}</span>`) : ''}</div>
    ${p.of ? html`<div class="muted">Made from ${link(p.of)}</div>` : ''}
    ${p.members.length ? html`<details open><summary>Members · ${p.members.length}</summary><div class="body">
      ${p.members.map(m => html`<div class="row"><span class="main">${link(m)}</span>${m.scale ? html`<span class="muted">× ${m.scale}</span>` : ''}</div>`)}</div></details>` : ''}
    ${p.ingredients.length ? html`<details open><summary>Ingredients · ${p.ingredients.length}</summary><div class="body">
      ${p.ingredients.map(i => html`<div class="row"><span class="main">${link(i)}${i.description ? html` <span class="muted">${i.description}</span>` : ''}</span><span class="muted">${i.qty}</span></div>`)}</div></details>` : ''}
    ${p.equipment.length ? html`<details open><summary>Equipment · ${p.equipment.length}</summary><div class="body">
      ${p.equipment.map(e => html`<div class="row"><span class="main">${link(e)}</span><span class="muted">${e.states.map(s => Object.entries(s).map(([k, v]) => stateText(k, v)).join(', ')).join('; ')}</span></div>`)}</div></details>` : ''}
    <details open><summary>Steps · ${visible.length}</summary><div class="body">
      ${visible.map((s, i) => html`
        <div class="step"><span class="no">${i + 1}</span><div class="tx">
          ${s.name ? html`<b>${s.name}</b>` : ''}
          ${s.text ? html`<p class="steptext">${s.text}</p>` : ''}
          <div class="muted">${s.durationText}${s.activeText ? html` · ${s.activeText} hands-on` : ''}${s.equipment.length ? html` · ${s.equipment.map(e => link(e)).reduce((a, b) => html`${a}, ${b}`)}` : ''}</div>
          ${s.inputs.length || s.outputs.length ? html`<div class="muted">${s.inputs.length ? html`uses ${s.inputs.join(', ')}` : ''}${s.inputs.length && s.outputs.length ? ' → ' : ''}${s.outputs.length ? html`makes ${s.outputs.join(', ')}` : ''}</div>` : ''}
        </div></div>`)}</div></details>
    ${p.products.length ? html`<details><summary>Foods made · ${p.products.length}</summary><div class="body">${p.products.map(x => html`<div class="row"><span class="main">${x.name}${x.virtual ? html` <span class="muted">(a state, not a food)</span>` : ''}</span><span class="muted">${x.qty}</span></div>`)}</div></details>` : ''}`;
}

function kind(p) {
  const fields = Object.entries(p.fields).filter(([k]) => k !== 'states');
  return html`
    ${fields.length ? html`<dl class="fields">${fields.map(([k, v]) => html`<dt>${k.replace(/_/g, ' ')}</dt><dd>${Array.isArray(v) ? v.join(', ') : typeof v === 'object' ? Object.entries(v).map(([a, b]) => `${a} ${b}`).join(', ') : String(v)}</dd>`)}</dl>` : ''}
    ${p.nutrition ? html`<details><summary>Nutrition (per 100 g)</summary><dl class="fields">${Object.entries(p.nutrition).map(([k, v]) => html`<dt>${k}</dt><dd>${v}</dd>`)}</dl></details>` : ''}
    ${p.equivalents.length ? html`<div class="okbox">Treated as the same as: ${p.equivalents.map(e => html`${link(e)}${e.canonical ? ' (the one used)' : ''} `)}<span class="muted">· via your table</span></div>` : ''}
    <h3>Used in ${p.usedBy.length} ${p.usedBy.length === 1 ? 'recipe' : 'recipes'}</h3>
    ${p.usedBy.map(u => html`<div class="row"><span class="main">${link(u)}${u.type !== 'recipe' ? html` <span class="chip">${u.type}</span>` : ''}</span><span class="muted">${u.qty}</span></div>`)}
    ${!p.usedBy.length ? html`<p class="muted">Nothing on this device uses it yet.</p>` : ''}`;
}

export function itemPage(ctx, route) {
  const it = ctx.item, type = route.name;
  if (it.status === 'loading') return html`${crumbs(type)}<p class="muted">Looking…</p>`;
  if (it.status === 'nostore') return html`${crumbs(type)}<div class="warnbox">Local data is not available.</div>`;
  const p = it.page;
  if (!p) return html`${crumbs(type)}<h2>Not on this device</h2><p class="muted">There is no ${type} here with that address.  It may be in the backend's catalog, which a stand-alone copy cannot reach, or it has not been loaded.  <a href=${href('data')}>Load data</a>.</p>`;
  if (p.unreadable) return html`${crumbs(type)}<h2>${p.name}</h2><div class="warnbox">This was saved by a newer version of feed-me (schema generation ${p.generation}).  Update the app to open it (Settings > About).  It is kept safe and unchanged.</div>`;
  return html`
    ${crumbs(p.type)}
    <h2>${p.name}</h2>
    ${p.title && p.title !== p.name ? html`<div class="muted">${p.title}</div>` : ''}
    <div class="muted">${p.type !== 'recipe' ? html`<span class="chip">${p.type}</span>` : ''}${p.mine ? html`<span class="chip mine">mine</span>` : html`<span class="chip">by ${p.author.handle}</span>`}</div>
    ${banners(p)}
    ${ctx.keep && ctx.keep.picks.length === 1 && ctx.keep.picks[0].lid === p.lid ? keepCard(ctx) : ''}
    ${ctx.store.me && ['recipe', 'menu'].includes(p.type) && p.isHead && !p.unreadable ? html`<div class="actions"><a class="btn" href=${href('plan', p.lid)}>Plan…</a><a class="btn" href=${href('lists') + '?add=' + encodeURIComponent(p.lid)}>Add to list…</a><button class="btn" @click=${() => ctx.editActions.cook(p.vid)}>I cooked this…</button></div>` : ''}
    ${p.mine && p.isHead && ['recipe', 'menu', 'ingredient', 'equipment', 'dish', 'meal'].includes(p.type) && ctx.store.me ? html`<div class="actions">${p.hasDraft ? html`<a class="btn" href=${href('edit', p.lid)}>Continue editing</a>` : html`<button class="btn" @click=${() => ctx.editActions.revise(p.lid)}>Revise…</button>`}</div>` : ''}
    ${ctx.store.me && ['recipe', 'menu', 'ingredient', 'equipment'].includes(p.type) && !p.unreadable ? html`<div class="actions"><button class="btn" title="Make a copy of this that you can change; it cites the original" @click=${() => ctx.editActions.fork(p.vid, p.name)}>Fork…</button></div>` : ''}
    ${!p.mine && !p.filed.length && p.isHead && ctx.store.me && !ctx.keep ? html`<div class="actions"><button class="btn" @click=${() => ctx.keepActions.keepItem(p)}>Keep…</button></div>` : ''}
    ${p.isHead && (p.type === 'recipe' || p.type === 'menu') && ctx.store.me ? html`<div class="actions"><button class="btn pri" @click=${() => ctx.startCook(p)}>🍳 Cook</button></div>` : ''}
    ${p.description ? html`<p class="desc">${p.description}</p>` : ''}
    ${p.facts ? graph(p) : kind(p)}
    ${fileSection(ctx, p)}
    ${layerOfVersion(p, ctx)}
    ${history(p)}`;
}
