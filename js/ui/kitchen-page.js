// Kitchens: which I have, and what one has: its cooks, its equipment unit by unit with the capacity of each, and its supply (docs/design/pwa.md 14.3).  What it says is what
// the planner and the shopping list read, so the page says so.
import { html } from '../vendor/lit-html.js';
import { href } from './router.js';
import { picker } from './picker.js';
import * as prefs from './prefs.js';

const plural = (n, one, many = one + 's') => `${n} ${n === 1 ? one : many}`;
const live = items => (items || []).filter(i => !i.deleted);
const field = e => String(new FormData(e.target).get('name') || '');

function list(ctx) {
  const k = ctx.kitchen, a = ctx.kitchenActions, here = prefs.get('kitchen');
  return html`<h2>Kitchens</h2>
    <p class="muted">A kitchen is what you cook in: how many people, what equipment (and how much each piece holds), and what is on the shelf.  Plans and shopping lists are made for one.</p>
    ${k.list.map((x, i) => html`<a class="tile" href=${href('kitchen', x.id)}><b>🏠 ${x.name}</b><span class="muted">${plural(live(x.equipment).length, 'piece')} of equipment · ${plural(live(x.supply).length, 'thing')} in supply${(here ? here === x.id : i === 0) ? ' · used here' : ''}</span></a>`)}
    ${k.adding ? html`<form class="stack inline" @submit=${e => { e.preventDefault(); a.create(field(e)); }}><label>Name of the new kitchen<input name="name" autocomplete="off" required></label>
        <div class="actions"><button class="btn pri" type="submit">Make it</button><button class="btn" type="button" @click=${() => a.adding(false)}>Cancel</button></div></form>`
      : html`<div class="actions"><button class="btn" @click=${() => a.adding(true)}>New kitchen…</button></div>`}
    ${k.error ? html`<div class="warnbox" role="alert">${k.error}</div>` : ''}`;
}

function equipment(ctx) {
  const k = ctx.kitchen, a = ctx.kitchenActions, rec = k.rec, items = live(rec.equipment);
  const p = k.pick && k.pick.key === 'equipment' ? k.pick : { text: '', chosen: null, amount: '' };
  return html`<section class="layer"><h3>Equipment <span class="muted">${items.length}</span></h3>
    <p class="muted">Each line is a kind of equipment you have, how many, and how much one holds at once (a big oven holds three sheets; a small one, one).  Leave <b>holds</b> empty to use what the equipment itself says.</p>
    ${items.map(it => html`<div class="row edit"><span class="main"><b>${k.names.get(it.equipment.lid)}</b></span>
      <label class="mini">count <input class="amount" .value=${it.count ? String(it.count) : '1'} aria-label=${`How many ${k.names.get(it.equipment.lid)}`} @change=${e => a.setEquipment(it.eid, { count: e.target.value })}></label>
      <label class="mini">holds <input class="amount" .value=${it.capacity ? String(it.capacity) : ''} placeholder="its own" aria-label=${`How much one ${k.names.get(it.equipment.lid)} holds`} @change=${e => a.setEquipment(it.eid, { capacity: e.target.value })}></label>
      <button class="btn small" aria-label="Remove" @click=${() => a.removeEquipment(it.eid)}>×</button></div>`)}
    ${picker(p, { kinds: k.kinds.equipment, label: 'Find equipment', placeholder: 'Add equipment…', set: patch => a.setPick('equipment', patch), pick: kind => a.addEquipment(kind.lid, '1', ''), })}
    <p class="muted">Not listed?  Make it first under <a href=${href('draft')}>New</a> (equipment).</p></section>`;
}

function supply(ctx) {
  const k = ctx.kitchen, a = ctx.kitchenActions, items = live(k.rec.supply);
  const p = k.pick && k.pick.key === 'supply' ? k.pick : { text: '', chosen: null, amount: '' };
  return html`<section class="layer"><h3>Supply <span class="muted">${items.length}</span></h3>
    <p class="muted">What is on the shelf.  A shopping list does not ask for what is here, and <b>Done shopping</b> adds to it.</p>
    ${items.map(it => html`<div class="row edit"><span class="main"><b>${k.names.get(it.ingredient.lid)}</b></span>
      <input class="amount" .value=${`${it.qty.v} ${it.qty.u}`} aria-label=${`Amount of ${k.names.get(it.ingredient.lid)}`} @change=${e => a.setSupply(it.eid, e.target.value)}>
      <button class="btn small" aria-label="Remove" @click=${() => a.removeSupply(it.eid)}>×</button></div>`)}
    ${picker(p, { kinds: k.kinds.ingredient, label: 'Find an ingredient', placeholder: 'Add to the supply…', amountPlaceholder: '500 g', set: patch => a.setPick('supply', patch), pick: (kind, amount) => a.addSupply(kind.lid, amount) })}</section>`;
}

export function kitchenPage(ctx, route) {
  const k = ctx.kitchen, a = ctx.kitchenActions, id = route.args[0] || null;
  if (k.status === 'noone') return html`<h2>Kitchens</h2><p class="muted">Say who you are first (Start here on Home): kitchens belong to a person.</p>`;
  if (k.status === 'loading') return html`<h2>Kitchens</h2><p class="muted">Looking…</p>`;
  if (k.status === 'error') return html`<h2>Kitchens</h2><div class="warnbox">${k.error}</div>`;
  if (!id) return list(ctx);
  if (k.status === 'missing' || !k.rec || k.rec.id !== id) return html`<h2>Not found</h2><p class="muted">There is no such kitchen here.  <a href=${href('kitchens')}>All kitchens</a></p>`;
  const rec = k.rec;
  return html`<h2>🏠 ${rec.name}</h2><nav class="crumbs"><a data-nochip href=${href('kitchens')}>Kitchens</a></nav>
    ${k.error ? html`<div class="warnbox" role="alert">${k.error}</div>` : ''}
    <section class="layer"><h3>This kitchen</h3>
      <label>Name <input .value=${rec.name} autocomplete="off" @change=${e => a.rename(e.target.value)}></label>
      <label>How many cook at once <span class="muted">(empty: the owners and cooks, ${(rec.members || []).filter(m => !m.deleted && ['owner', 'cook'].includes(m.role)).length || 1})</span>
        <input class="amount" .value=${rec.cooks ? String(rec.cooks) : ''} aria-label="Cooks" @change=${e => a.setCooks(e.target.value)}></label>
      <div class="actions"><button class="btn" @click=${() => a.useHere(rec.id)} ?disabled=${prefs.get('kitchen') === rec.id}>${prefs.get('kitchen') === rec.id ? 'Used here' : 'Use it on this device'}</button>
        <a class="btn" href=${href('lists')}>Shopping lists</a></div></section>
    ${equipment(ctx)}${supply(ctx)}`;
}
