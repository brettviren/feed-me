// Shopping lists: mine, and one in shop mode (docs/design/pwa.md 13.1): aisle headers, big targets to tick, a count, what each line is for, and the steps around it (refresh with
// its difference first, Done shopping with its review).
import { html } from '../vendor/lit-html.js';
import { href } from './router.js';
import { picker } from './picker.js';
import { progress } from '../store/shoplist.js';

const plural = (n, one, many = one + 's') => `${n} ${n === 1 ? one : many}`;
const qty = q => `${q.v} ${q.u}`;
const aisleLabel = a => a.replace(/^./, c => c.toUpperCase());

function index(ctx, route) {
  const L = ctx.lists, a = ctx.listsActions, adding = route.query.add;
  const target = adding ? L.addName : null;
  return html`<h2>Shopping lists</h2>
    ${adding ? html`<div class="card"><b>Add <i>${target || 'this'}</i> to which list?</b>
      <form class="row-form" @submit=${e => { e.preventDefault(); const f = new FormData(e.target); a.addTo(adding, f.get('list'), f.get('scale'), f.get('name')); }}>
        <select name="list">${L.lists.map(l => html`<option value=${l.id}>${l.name}</option>`)}<option value="">a new list…</option></select>
        <input name="name" placeholder="Name of a new list" autocomplete="off"><input name="scale" class="amount" placeholder="× 1" aria-label="Scale" autocomplete="off">
        <button class="btn pri" type="submit">Add</button></form></div>` : ''}
    ${L.msg ? html`<div class="okbox" role="status">${L.msg}</div>` : ''}
    ${L.lists.map(l => { const p = progress(l); return html`<a class="tile" href=${href('list', l.id)}><b>🛒 ${l.name}</b><span class="muted">${p.total ? `${p.done} of ${p.total} ticked` : 'empty'}${l.kitchen ? ` · ${(L.kitchens.find(k => k.id === l.kitchen) || {}).name || 'a kitchen'}` : ''}${l.applied_at ? ' · done' : ''}</span></a>`; })}
    ${!L.lists.length ? html`<p class="muted">No lists yet.  A list is what to buy for some recipes and menus, less what the kitchen has.  Make one here, or press <b>Add to list…</b> on a recipe.</p>` : ''}
    ${L.adding ? html`<form class="stack inline" @submit=${e => { e.preventDefault(); const f = new FormData(e.target); a.create(f.get('name'), f.get('kitchen')); }}>
        <label>Name <input name="name" autocomplete="off" required></label>
        <label>For kitchen <select name="kitchen"><option value="">(none: nothing is subtracted)</option>${L.kitchens.map(k => html`<option value=${k.id}>${k.name}</option>`)}</select></label>
        <div class="actions"><button class="btn pri" type="submit">Make it</button><button class="btn" type="button" @click=${() => a.adding(false)}>Cancel</button></div></form>`
      : html`<div class="actions"><button class="btn" @click=${() => a.adding(true)}>New list…</button></div>`}
    ${L.error ? html`<div class="warnbox" role="alert">${L.error}</div>` : ''}`;
}

function diffCard(L, a) {
  const d = L.diff, none = !d.add.length && !d.change.length && !d.gone.length;
  const name = i => (i.name || (L.rows.find(r => r.eid === i.eid) || {}).name || i.lid);
  return html`<div class="card" role="group" aria-label="Refresh"><b>Refresh</b>
    ${none ? html`<p>Nothing would change: the list says what the recipes and the kitchen say.</p>` : html`<ul class="diff">
      ${d.add.map(i => html`<li class="add">＋ ${i.name}: ${qty(i.qty)}</li>`)}
      ${d.change.map(c => html`<li class="chg">≈ ${c.new.name}: ${qty(c.old.qty)} → ${qty(c.new.qty)}</li>`)}
      ${d.gone.map(i => html`<li class="del">− ${name(i)}: ${qty(i.qty)} (no longer needed)</li>`)}</ul>
      <p class="muted">What you ticked stays ticked, and what you added or changed by hand is left alone.</p>`}
    <div class="actions">${none ? '' : html`<button class="btn pri" @click=${a.applyRefresh}>Apply</button>`}<button class="btn" @click=${a.hideRefresh}>${none ? 'Close' : 'Cancel'}</button></div></div>`;
}

function reviewCard(L, a) {
  return html`<div class="card" role="group" aria-label="Done shopping"><b>Done shopping</b>
    <p>These go to <b>${L.kitchen.name}</b>'s supply.  Change an amount if you bought a different one.</p>
    ${L.review.length ? L.review.map(r => html`<div class="row edit"><span class="main">${r.name}</span><input class="amount" .value=${r.text} aria-label=${`Amount of ${r.name}`} @input=${e => a.setReview(r.eid, e.target.value)}></div>`) : html`<p class="muted">Nothing is ticked.</p>`}
    <div class="actions"><button class="btn pri" @click=${a.finishReview} ?disabled=${!L.review.length}>Add to supply</button><button class="btn" @click=${a.cancelReview}>Cancel</button></div></div>`;
}

function sources(ctx) {
  const L = ctx.lists, a = ctx.listsActions, rec = L.rec;
  const p = L.pick && L.pick.key === 'source' ? L.pick : { text: '', chosen: null, amount: '' };
  const kinds = [...L.kinds.recipe, ...L.kinds.menu];
  return html`<details class="sources"><summary>What this list is for <span class="muted">${plural((rec.sources || []).filter(s => !s.deleted).length, 'recipe')}</span></summary>
    ${(rec.sources || []).filter(s => !s.deleted).map(s => html`<div class="row edit"><span class="main"><a href=${href('recipe', s.target.lid)}>${L.names.get(s.target.lid)}</a></span>
      <label class="mini">× <input class="amount" .value=${s.scale || '1'} aria-label=${`Scale of ${L.names.get(s.target.lid)}`} @change=${e => a.setScale(s.eid, e.target.value)}></label>
      <button class="btn small" aria-label="Remove" @click=${() => a.removeSource(s.eid)}>×</button></div>`)}
    ${picker(p, { kinds, label: 'Find a recipe or menu', placeholder: 'Add a recipe or menu…', set: patch => a.setPick('source', patch), pick: kind => a.addSource(kind.lid, '1') })}</details>`;
}

function detail(ctx, route) {
  const L = ctx.lists, a = ctx.listsActions, rec = L.rec, uid = ctx.store.me && ctx.store.me.uid, pr = progress(rec);
  const groups = [];
  for (const r of [...L.rows].sort((x, y) => (!!x.checked - !!y.checked) || 0)) {
    let g = groups.find(x => x.aisle === r.aisle);
    if (!g) { g = { aisle: r.aisle, rows: [] }; groups.push(g); }
    g.rows.push(r);
  }
  const order = [...new Set(L.rows.map(r => r.aisle))];
  groups.sort((x, y) => order.indexOf(x.aisle) - order.indexOf(y.aisle));
  const p = L.pick && L.pick.key === 'manual' ? L.pick : { text: '', chosen: null, amount: '' };
  return html`<h2>🛒 ${rec.name}</h2><nav class="crumbs"><a data-nochip href=${href('lists')}>Lists</a></nav>
    ${L.msg ? html`<div class="okbox" role="status">${L.msg}</div>` : ''}
    ${L.error ? html`<div class="warnbox" role="alert">${L.error}</div>` : ''}
    <div class="muted">${L.kitchen ? html`for <a href=${href('kitchen', L.kitchen.id)}>🏠 ${L.kitchen.name}</a>: what it has is not on the list` : 'not for a kitchen: nothing is subtracted'} ·
      <select aria-label="Kitchen" @change=${e => a.setKitchen(e.target.value)}><option value="" ?selected=${!L.kitchen}>(none)</option>${L.kitchens.map(k => html`<option value=${k.id} ?selected=${L.kitchen && L.kitchen.id === k.id}>${k.name}</option>`)}</select></div>
    <div class="progress" role="status"><b>${pr.done} of ${pr.total}</b> ticked<span class="bar"><span style=${`width:${pr.total ? (100 * pr.done / pr.total).toFixed(1) : 0}%`}></span></span></div>
    ${L.diff ? diffCard(L, a) : ''}${L.review ? reviewCard(L, a) : ''}
    ${groups.map(g => html`<h3 class="aisle">${aisleLabel(g.aisle)}</h3>${g.rows.map(r => html`<div class=${r.checked ? 'shopitem done' : 'shopitem'}>
      <label class="tick"><input type="checkbox" .checked=${!!r.checked} @change=${e => a.toggle(r.eid, e.target.checked, uid)} aria-label=${`${r.name}, ${qty(r.qty)}`}>
        <span class="what"><b>${r.name}</b>${r.staple ? html` <span class="chip">check you have it</span>` : ''}${r.note ? html` <span class="muted">${r.note}</span>` : ''}${r.manual && !r.from ? html` <span class="chip">added by hand</span>` : ''}</span></label>
      <input class="amount" .value=${qty(r.qty)} aria-label=${`Amount of ${r.name}`} @change=${e => a.setQty(r.eid, e.target.value)}>
      <button class="btn small" aria-label=${`Remove ${r.name}`} @click=${() => a.remove(r.eid)}>×</button>
      ${r.checked ? html`<span class="muted who">ticked by ${r.checked.by === uid ? 'you' : 'someone'}</span>` : ''}</div>`)}`)}
    ${!L.rows.length ? html`<p class="muted">Nothing on this list.  Add a recipe under <b>What this list is for</b>, or add something by hand.</p>` : ''}
    ${picker(p, { kinds: L.kinds.ingredient, label: 'Find an ingredient', placeholder: 'Add something by hand…', amountPlaceholder: '1 kg', set: patch => a.setPick('manual', patch), pick: (kind, amount) => a.addManual(kind.lid, amount) })}
    ${sources(ctx)}
    <div class="actions"><button class="btn" @click=${a.showRefresh}>Refresh…</button><button class="btn pri" @click=${a.startReview}>Done shopping…</button>
      <button class="btn" @click=${() => { if (confirm(`Delete the list ${rec.name}?`)) a.delete(); }}>Delete</button></div>`;
}

export function listsPage(ctx, route) {
  const L = ctx.lists, id = route.args[0] || null;
  if (L.status === 'noone') return html`<h2>Shopping lists</h2><p class="muted">Say who you are first (Start here on Home): lists belong to a person.</p>`;
  if (L.status === 'loading') return html`<h2>Shopping lists</h2><p class="muted">Looking…</p>`;
  if (L.status === 'error') return html`<h2>Shopping lists</h2><div class="warnbox">${L.error}</div>`;
  if (!id) return index(ctx, route);
  if (L.status === 'missing' || !L.rec || L.rec.id !== id) return html`<h2>Not found</h2><p class="muted">There is no such list.  <a href=${href('lists')}>All lists</a></p>`;
  return detail(ctx, route);
}
