// The draft editor: a working copy edited through forms, step by step (docs/design/pwa.md 10.3).  A change is kept the moment it is made; the checker line says what
// stands between this and a version; Finalize shows the plan first.  There are no modes: each group has its own fields and every field commits when it loses focus.
import { html } from '../vendor/lit-html.js';
import { href } from './router.js';
import { fmtDur } from '../core/text.js';
import { problemText } from '../core/validate.js';

const COURSES = ['breakfast', 'snack', 'appetizer', 'soup', 'salad', 'side', 'main', 'dessert', 'drink'];
const AISLES = ['produce', 'bakery', 'meat', 'seafood', 'dairy', 'refrigerated', 'frozen', 'grains', 'canned', 'baking', 'condiments', 'international', 'spices', 'snacks', 'beverages', 'other', 'staples'];
const ANIMALS = ['none', 'honey', 'dairy', 'egg', 'fish', 'shellfish', 'poultry', 'pork', 'beef', 'lamb'];
const ALLERGENS = ['milk', 'egg', 'fish', 'shellfish', 'tree_nut', 'peanut', 'wheat', 'gluten', 'soy', 'sesame'];
const TYPE_LABEL = { recipe: 'Recipe', ingredient: 'Ingredient', equipment: 'Equipment', menu: 'Menu', dish: 'Dish', meal: 'Meal' };
const VIDREF = /^sha256:[0-9a-f]{64}$/;
const plural = (n, one, many = one + 's') => `${n} ${n === 1 ? one : many}`;
const val = e => e.target.value;
const qtyText = q => (q ? `${q.v} ${q.u}` : '');
const durText = n => (n === undefined || n === null ? '' : fmtDur(n));

/** A text field that commits when it loses focus or the form is submitted. */
const field = (label, value, commit, { area = false, hint = '', placeholder = '' } = {}) => html`
  <label>${label}${hint ? html` <span class="muted">${hint}</span>` : ''}
    ${area ? html`<textarea rows="3" .value=${value || ''} placeholder=${placeholder} @change=${e => commit(val(e))}></textarea>`
      : html`<input .value=${value || ''} placeholder=${placeholder} autocomplete="off" @change=${e => commit(val(e))}>`}</label>`;

function checker(e, a) {
  const probs = e.draftProblems.length ? e.draftProblems.map(problemText) : (e.plan ? e.plan.problems : []);
  const creates = e.plan ? e.plan.items.filter(i => i.action !== 'unchanged') : [];
  return html`<div class=${probs.length ? 'checker bad' : 'checker ok'} role="status">
    ${probs.length ? html`<details><summary>${plural(probs.length, 'problem')} to fix before this can be finalized</summary><ul>${probs.map(p => html`<li>${p}</li>`)}</ul></details>`
      : creates.length ? html`<b>Ready to finalize.</b> <span class="muted">${creates.map(i => `${i.name || 'this'}: ${i.action === 'new' ? 'first version' : 'new version'}`).join(' · ')}</span>`
      : html`<b>No changes</b> <span class="muted">since the last version.</span>`}
    <div class="actions"><button class="btn pri" ?disabled=${probs.length || !creates.length || e.working} @click=${a.askFinalize}>Finalize…</button>
      <button class="btn" @click=${() => { if (confirm(e.plan && e.plan.items.at(-1) && e.plan.items.at(-1).action === 'new' ? 'Throw this away?  It has never been finalized, so nothing of it will remain.' : 'Throw away this working copy?  The finalized versions stay.')) a.discard(); }}>Discard</button></div></div>`;
}

function finalizeCard(e, a) {
  const creates = e.plan.items.filter(i => i.action !== 'unchanged');
  return html`<div class="card" role="group" aria-label="Finalize">
    <b>Finalize</b>
    <p>This makes ${plural(creates.length, 'version')}, which cannot be changed afterwards (you can make another):</p>
    <ul>${creates.map(i => html`<li><b>${i.name}</b> (${i.type}): ${i.action === 'new' ? 'a first version' : 'a new version'}${i.reason.includes('because something') ? ' — needed by what you are finalizing' : ''}</li>`)}</ul>
    <div class="actions"><button class="btn pri" @click=${a.finalize} ?disabled=${e.working}>${e.working ? 'Finalizing…' : 'Finalize'}</button><button class="btn" @click=${a.cancel}>Cancel</button></div></div>`;
}

function details(e, a) {
  const b = e.d.body, type = e.type;
  return html`<section class="layer"><h3>${TYPE_LABEL[type] || type}</h3>
    ${field('Name', b.name, v => a.setText('name', v))}
    ${type === 'recipe' || type === 'menu' ? html`${field('Title', b.title, v => a.setText('title', v), { hint: '(optional, if different from the name)' })}
      ${field('Description', b.description, v => a.setText('description', v), { area: true })}
      ${field('Notes', b.notes, v => a.setText('notes', v), { area: true, hint: '(from the author)' })}
      <div class="chips" role="group" aria-label="Course"><span class="muted">Course</span>${COURSES.map(c => html`<label class="chip check"><input type="checkbox" .checked=${(b.course || []).includes(c)} @change=${ev => a.setCourse(ev.target.checked ? [...(b.course || []), c] : (b.course || []).filter(x => x !== c))}> ${c}</label>`)}</div>
      ${field('Tags', (b.tags || []).join(' '), v => a.setTags(v), { hint: '(words, separated by spaces)' })}` : ''}
    ${type === 'ingredient' ? html`
      ${field('Description', b.description, v => a.setText('description', v), { area: true })}
      <label>Aisle <select @change=${ev => a.setField('aisle', val(ev))}>${AISLES.map(x => html`<option ?selected=${b.aisle === x}>${x}</option>`)}</select></label>
      <label>Comes from <span class="muted">(declare it, so diet labels know)</span> <select @change=${ev => a.setField('animal', val(ev))}><option value="" ?selected=${!b.animal}>(not said)</option>${ANIMALS.map(x => html`<option ?selected=${b.animal === x}>${x}</option>`)}</select></label>
      <div class="chips" role="group" aria-label="Allergens"><span class="muted">Contains</span>${ALLERGENS.map(c => html`<label class="chip check"><input type="checkbox" .checked=${(b.allergens || []).includes(c)} @change=${ev => a.setAllergens(ev.target.checked ? [...(b.allergens || []), c] : (b.allergens || []).filter(x => x !== c))}> ${c.replace('_', ' ')}</label>`)}</div>
      ${field('Tags', (b.tags || []).join(' '), v => a.setTags(v), { hint: '(words, separated by spaces)' })}` : ''}
    ${type === 'dish' || type === 'meal' ? html`
      ${field('Title', b.title, v => a.setText('title', v))}
      ${field('Description', b.description, v => a.setText('description', v), { area: true })}
      ${field('Tags', (b.tags || []).join(' '), v => a.setTags(v), { hint: '(words, separated by spaces)' })}` : ''}
    ${type === 'equipment' ? html`
      ${field('Description', b.description, v => a.setText('description', v), { area: true })}
      ${field('Capacity', b.capacity === undefined ? '' : String(b.capacity), v => a.setNumber('capacity', v), { hint: '(how many things it can hold at once; optional)' })}
      ${field('Tags', (b.tags || []).join(' '), v => a.setTags(v), { hint: '(words, separated by spaces)' })}` : ''}</section>`;
}

/** Search my things of one type by name; choose one, or make a new one with the name typed. */
function picker(e, a, key, type, { amount = false, onPick }) {
  const p = e.pick && e.pick.key === key ? e.pick : { text: '', chosen: null, amount: '' };
  const q = p.text.trim().toLowerCase();
  const found = q ? e.kinds[type].filter(k => k.name.toLowerCase().includes(q)).slice(0, 8) : [];
  const exact = e.kinds[type].some(k => k.name.toLowerCase() === q);
  const pick = k => (amount ? a.setPick(key, { chosen: k, text: k.name }) : onPick(k.lid));
  return html`<div class="picker">
    <input type="search" .value=${p.text} placeholder=${type === 'recipe' ? 'Find a recipe…' : `Find or add ${type === 'equipment' ? 'equipment' : 'an ingredient'}…`} aria-label=${`Find ${type}`} autocomplete="off"
      @input=${ev => a.setPick(key, { text: val(ev), chosen: null })}>
    ${q && !p.chosen ? html`<div class="picks">${found.map(k => html`<button class="chip" type="button" @click=${() => pick(k)}>${k.name}${k.mine ? '' : html` <span class="muted">(theirs)</span>`}</button>`)}
      ${!exact && type !== 'recipe' ? html`<button class="chip" type="button" @click=${async () => { const lid = await a.newKind(type, p.text); if (lid) pick({ lid, name: p.text.trim() }); }}>＋ New ${type === 'equipment' ? 'equipment' : 'ingredient'} “${p.text.trim()}”</button>` : ''}</div>` : ''}
    ${amount && p.chosen ? html`<form class="row-form" @submit=${ev => { ev.preventDefault(); onPick(p.chosen.lid, p.amount); a.clearPick(); }}>
      <b>${p.chosen.name}</b><input .value=${p.amount} placeholder="250 g" aria-label="Amount" autocomplete="off" @input=${ev => a.setPick(key, { amount: val(ev) })} required><button class="btn pri" type="submit">Add</button></form>` : ''}</div>`;
}

function ingredients(e, a) {
  const foods = (e.d.body.foods || []).filter(f => 'ingredient' in f).sort((x, y) => (x.seq ?? 1e9) - (y.seq ?? 1e9));
  const name = f => e.names.get(typeof f.ingredient === 'object' ? JSON.stringify(f.ingredient) : f.ingredient) || '(unknown)';
  return html`<section class="layer"><h3>Ingredients <span class="muted">${foods.length}</span></h3>
    ${foods.map(f => html`<div class="row edit"><span class="main"><b>${name(f)}</b></span>
      <input class="amount" .value=${qtyText(f.qty)} aria-label=${`Amount of ${name(f)}`} placeholder="250 g" autocomplete="off" @change=${ev => a.setAmount(f.pkey, val(ev))}>
      <button class="btn small" aria-label=${`Remove ${name(f)}`} @click=${() => a.removeFood(f.pkey)}>×</button></div>`)}
    ${picker(e, a, 'ingredient', 'ingredient', { amount: true, onPick: (lid, amt) => a.addIngredient(lid, amt) })}
    <p class="muted">Amounts are a number and a unit: <code>250 g</code>, <code>2 tbsp</code>, <code>3 each</code>.</p></section>`;
}

function stepCard(e, a, s, n, count) {
  const d = e.d, b = d.body;
  const foodLabel = f => ('ingredient' in f ? (e.names.get(typeof f.ingredient === 'object' ? JSON.stringify(f.ingredient) : f.ingredient) || '(unknown)') : f.name || '(unnamed food)');
  const producedByAuto = new Set((b.steps || []).filter(x => x.auto).flatMap(x => x.out || []));
  const mine = new Set(s.out || []);
  const menu = e.type === 'menu';
  const candidates = (b.foods || []).filter(f => !mine.has(f.pkey) && !producedByAuto.has(f.pkey) && !f.virtual);
  const outs = (s.out || []).map(k => (b.foods || []).find(f => f.pkey === k)).filter(Boolean);
  return html`<div class="card step" data-step=${s.pkey}>
    <div class="stephead"><b>${n}.</b>
      <input class="grow" .value=${s.name || ''} placeholder="Step name" aria-label="Step name" autocomplete="off" @change=${ev => a.setStep(s.pkey, 'name', val(ev))}>
      <button class="btn small" aria-label="Move up" ?disabled=${n === 1} @click=${() => a.moveStep(s.pkey, -1)}>↑</button>
      <button class="btn small" aria-label="Move down" ?disabled=${n === count} @click=${() => a.moveStep(s.pkey, 1)}>↓</button>
      <button class="btn small" aria-label="Remove step" @click=${() => { if (confirm(`Remove the step ${s.name || n}?`)) a.removeStep(s.pkey); }}>×</button></div>
    <div class="two">
      <label>Takes <input .value=${durText(s.duration)} aria-label="Duration" placeholder="25m" autocomplete="off" @change=${ev => a.setStep(s.pkey, 'duration', val(ev))}></label>
      <label>Hands-on <input .value=${durText(s.active)} aria-label="Hands-on time" placeholder="10m" autocomplete="off" @change=${ev => a.setStep(s.pkey, 'active', val(ev))}></label></div>
    <label>Instructions <textarea rows="3" .value=${s.text || ''} @change=${ev => a.setStep(s.pkey, 'text', val(ev))}></textarea></label>
    <fieldset><legend>Uses</legend>
      ${menu ? (e.memberFoods.length ? e.memberFoods.map(f => html`<label class="check"><input type="checkbox" .checked=${(s.in || []).includes(f.ref)} ?disabled=${f.takenBy && f.takenBy !== s.pkey} @change=${ev => a.useMemberFood(s.pkey, f.ref, ev.target.checked)}> ${f.member}: ${f.name}${f.qty ? html` <span class="muted">${qtyText(f.qty)}</span>` : ''}${f.takenBy && f.takenBy !== s.pkey ? html` <span class="muted">(used by another step)</span>` : ''}</label>`) : html`<span class="muted">Add recipes above: what each makes can be used here.</span>`)
      : candidates.length ? candidates.map(f => html`<label class="check"><input type="checkbox" .checked=${d.reads(s.pkey, f.pkey)} @change=${ev => a.toggleUse(s.pkey, f.pkey, ev.target.checked)}> ${foodLabel(f)}${f.qty ? html` <span class="muted">${qtyText(f.qty)}</span>` : ''}</label>`) : html`<span class="muted">Nothing to use yet: add ingredients, or make something in an earlier step.</span>`}</fieldset>
    <fieldset><legend>Makes</legend>
      ${outs.map(f => html`<div class="row edit"><input class="grow" .value=${f.name || ''} placeholder="What it is" aria-label="Name of the food" autocomplete="off" @change=${ev => a.setFood(f.pkey, 'name', val(ev))}>
        <input class="amount" .value=${qtyText(f.qty)} placeholder="8 portion" aria-label="Amount made" autocomplete="off" @change=${ev => a.setFood(f.pkey, 'qty', val(ev))}>
        <button class="btn small" aria-label="Remove" @click=${() => a.removeFood(f.pkey)}>×</button></div>`)}
      <form class="row-form" @submit=${ev => { ev.preventDefault(); const fd = new FormData(ev.target); a.addOutput(s.pkey, fd.get('name'), fd.get('amount')); ev.target.reset(); }}>
        <input name="name" class="grow" placeholder="Add what this makes (dough, Apple pie)" aria-label="New food" autocomplete="off"><input name="amount" class="amount" placeholder="8 portion" aria-label="Amount" autocomplete="off"><button class="btn" type="submit">Add</button></form>
      <p class="muted">The dish itself is what the last step makes, in <code>portion</code>s.</p></fieldset>
    ${menu ? '' : html`<fieldset><legend>Equipment</legend>
      ${(s.equipment || []).map(al => html`<span class="chip">${e.names.get(al.equipment) || '(unknown)'}<button class="x" aria-label="Remove" @click=${() => a.removeEquipment(s.pkey, al.akey)}>×</button></span>`)}
      ${picker(e, a, 'eq:' + s.pkey, 'equipment', { onPick: lid => { a.addEquipment(s.pkey, lid); a.clearPick(); } })}</fieldset>`}</div>`;
}

function members(e, a) {
  const ms = e.d.body.members || [];
  return html`<section class="layer"><h3>Recipes <span class="muted">${ms.length}</span></h3>
    ${ms.map(m => html`<div class="row edit"><span class="main"><b>${e.names.get(m.recipe) || '(unknown)'}</b>${VIDREF.test(m.recipe) ? html` <span class="muted">(a fixed version)</span>` : ''}</span>
      <input class="amount" .value=${m.scale || ''} placeholder="× 1" aria-label=${`Portions multiplier of ${e.names.get(m.recipe)}`} autocomplete="off" @change=${ev => a.setMemberScale(m.mkey, val(ev))}>
      <button class="btn small" aria-label="Remove" @click=${() => a.removeMember(m.mkey)}>×</button></div>`)}
    ${picker(e, a, 'recipe', 'recipe', { amount: false, onPick: lid => { a.addMember(lid, ''); a.clearPick(); } })}
    <p class="muted">A recipe of yours follows its latest version until you finalize the menu, which fixes the versions.  Someone else's is fixed from the start.  The multiplier says how many times the recipe is made (<code>2</code>, <code>0.5</code>).</p></section>`;
}

function menuSteps(e, a) {
  const list = [...(e.d.body.steps || [])].filter(s => !s.auto).sort((x, y) => (x.seq ?? 1e9) - (y.seq ?? 1e9));
  return html`<section class="layer"><h3>Steps of the menu <span class="muted">${list.length}</span></h3>
    <p class="muted">What the menu itself does with what its recipes make: serve them together, plate them.  A menu needs at least one step.</p>
    ${list.map((s, i) => stepCard(e, a, s, i + 1, list.length))}
    <div class="actions">${list.length ? '' : html`<button class="btn pri" ?disabled=${!(e.d.body.members || []).length} @click=${a.addServe}>Add a Serve step that uses everything</button>`}</div>
    <form class="row-form" @submit=${ev => { ev.preventDefault(); const fd = new FormData(ev.target); a.addStep(fd.get('name'), fd.get('duration')); ev.target.reset(); }}>
      <input name="name" class="grow" placeholder="Add a step (Plate, Carry)" aria-label="New step" autocomplete="off"><input name="duration" class="amount" placeholder="10m" aria-label="Duration" autocomplete="off"><button class="btn" type="submit">Add step</button></form></section>`;
}

const shownTime = iso => (iso ? String(iso).replace('T', ' ').replace(/:\d\dZ$/, '') : '');

function record(ctx, e, a) {
  const b = e.d.body, pre = b.prepare || {}, prod = b.product || {};
  const handle = id => (ctx.store.users || []).find(u => u.id === id)?.handle || id;
  const f = (label, value, key, opts = {}) => field(label, value, v => a.setRecord({ [key]: v }), opts);
  return html`<section class="layer"><h3>${b.type === 'meal' ? 'The meal' : 'The cooking'}</h3>
    <div class="muted">Made from ${e.names.get(b.of) ? html`<a href=${href(b.type === 'meal' ? 'menu' : 'recipe', b.of_lid)}>${e.names.get(b.of)}</a>` : '(unknown)'}${VIDREF.test(b.of || '') ? ' (this exact version)' : ' (the version current when you finalize)'}</div>
    <div class="two">${f('Started', shownTime(pre.began), 'began', { placeholder: '2026-01-04 16:00', hint: '(UTC)' })}${f('Took', pre.duration ? fmtDur(pre.duration) : '', 'duration', { placeholder: '1h45m' })}</div>
    ${f('Cooks', (pre.cooks || []).map(handle).join(', '), 'cooks', { hint: '(names, or handles of people here, separated by commas)' })}
    <div class="two">${f('Portions multiplier', pre.scale || '', 'scale', { placeholder: '1' })}${f('Recipe matched', pre.accuracy ? String(pre.accuracy) : '', 'accuracy', { hint: '(1 to 5)' })}</div>
    ${f('How hard it was', pre.difficulty ? String(pre.difficulty) : '', 'difficulty', { hint: '(1 to 5)' })}
    ${f('Notes on the cooking', pre.notes, 'notes', { area: true })}
    <h4>What it made</h4>
    <div class="two">${f('Name', prod.name, 'productName')}${f('Amount', prod.qty ? qtyText(prod.qty) : '', 'productQty', { placeholder: '8 portion' })}</div>
    ${f('Enjoyment', prod.enjoyment ? String(prod.enjoyment) : '', 'enjoyment', { hint: '(1 to 5)' })}
    ${f('Notes on it', prod.notes, 'productNotes', { area: true })}</section>`;
}

function steps(e, a) {
  const list = [...(e.d.body.steps || [])].filter(s => !s.auto).sort((x, y) => (x.seq ?? 1e9) - (y.seq ?? 1e9));
  return html`<section class="layer"><h3>Steps <span class="muted">${list.length}</span></h3>
    ${list.map((s, i) => stepCard(e, a, s, i + 1, list.length))}
    <form class="row-form" @submit=${ev => { ev.preventDefault(); const fd = new FormData(ev.target); a.addStep(fd.get('name'), fd.get('duration')); ev.target.reset(); }}>
      <input name="name" class="grow" placeholder="Add a step (Mix, Bake)" aria-label="New step" autocomplete="off"><input name="duration" class="amount" placeholder="10m" aria-label="Duration" autocomplete="off"><button class="btn" type="submit">Add step</button></form></section>`;
}

export function editPage(ctx, route) {
  const e = ctx.edit, a = ctx.editActions, lid = route.args[0];
  if (!ctx.store.me && ctx.store.status === 'ready') return html`<h2>Edit</h2><p class="muted">Say who you are first (Start here on Home): what you make is yours.</p>`;
  if (e.status === 'loading' || e.lid !== lid) return html`<h2>Edit</h2><p class="muted">Opening…</p>`;
  if (e.status === 'error') return html`<h2>Edit</h2><div class="warnbox" role="alert">${e.error}</div>`;
  if (e.status === 'none') return html`<h2>${e.msg || 'Edit'}</h2><p class="muted">There is no working copy of this.  Start one to change it: the finalized versions stay as they are.</p>
    ${e.type ? html`<div class="actions"><button class="btn pri" @click=${() => a.revise(lid)}>Revise</button><a class="btn" href=${href(e.type, lid)}>Back to it</a></div>` : html`<p class="muted"><a href=${href('draft')}>Working copies</a></p>`}`;
  const b = e.d.body;
  return html`<h2>${b.name}</h2>
    <div class="muted">Working copy${e.d.base ? ' of a finalized ' + e.type : ' (never finalized)'} · every change is kept as you make it${e.plan && e.plan.items.length > 1 ? ' · it uses things with changes of their own' : ''}</div>
    ${e.done ? html`<div class="okbox" role="status"><b>Finalized.</b> ${plural(e.done.versions, 'version')} made: ${e.done.items.map(i => i.name).join(', ')}.  <a href=${href(e.type, e.lid)}>Open it</a></div>` : ''}
    ${e.error ? html`<div class="warnbox" role="alert">${e.error}</div>` : ''}
    ${checker(e, a)}
    ${e.asking === 'finalize' && e.plan ? finalizeCard(e, a) : ''}
    ${details(e, a)}
    ${e.type === 'recipe' ? html`${ingredients(e, a)}${steps(e, a)}` : ''}
    ${e.type === 'menu' ? html`${members(e, a)}${menuSteps(e, a)}` : ''}
    ${e.type === 'dish' || e.type === 'meal' ? record(ctx, e, a) : ''}`;
}

/** The New page: start something, or go back to a working copy. */
export function newPage(ctx) {
  const e = ctx.edit, a = ctx.editActions, drafts = ctx.drafts || [];
  return html`<h2>New</h2>
    <form class="stack" @submit=${ev => { ev.preventDefault(); const fd = new FormData(ev.target); a.create(fd.get('type'), fd.get('name')); }}>
      <label>What <select name="type"><option value="recipe">Recipe</option><option value="menu">Menu</option><option value="ingredient">Ingredient</option><option value="equipment">Equipment</option></select></label>
      <label>Name <input name="name" autocomplete="off" required placeholder="Apple pie"></label>
      <div class="actions"><button class="btn pri" type="submit">Start</button></div></form>
    ${e.error ? html`<div class="warnbox" role="alert">${e.error}</div>` : ''}
    <p class="muted">A dish or meal is made from the recipe's or menu's own page (<b>I cooked this</b>), or when you finish cooking.</p>
    <h3>Working copies</h3>
    ${drafts.length ? drafts.map(d => html`<a class="row" href=${href('edit', d.lid)}><span class="main"><span class="name">${d.name}</span><span class="sub block muted">${d.type}${d.base ? '' : ' · never finalized'}</span></span><span class="muted">›</span></a>`) : html`<p class="muted">None.  A working copy appears here while you are changing something, and until you discard it.</p>`}`;
}
