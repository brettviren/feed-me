// Meals and batches: sets of recipes that are shopped for and prepared together.
import * as store from '../store.js';
import { h, clear, fmtDuration, sum } from '../util.js';
import { MEAL_TYPES, OCCASIONS, SPECTRUM, TYPE_LABEL, dietLevel, entityName, nutritionOf, provenance, ratingSummary, recipeTimes } from '../model.js';
import { expandPlan } from '../shopping.js';
import { badge, btn, chips, confirmDialog, dialog, dietBadge, empty, field, link, navigate, pageHeader, pickEntities, promptDialog, section, select, starText, tagChips, toast } from './common.js';
import { icon } from './icon.js';
import { myFoodButton } from './myfood.js';
import { pictureControls } from './recipes.js';
import { suggestField } from './suggest.js';
import { createShoppingList, notesView, noteDialog, ratingDialog, ratingsView, timelineDialog } from './actions.js';

const label = (t) => (t === 'batch' ? 'Batch plan' : 'Meal');

export function setCard(s) {
  const recipes = expandPlan([s.id], store.lookup, 1);
  const level = Math.max(0, ...recipes.map((p) => dietLevel(p.recipe, store.lookup)));
  return h('a', { class: 'recipe-card', href: `#/set/${s.id}` },
    h('div', { class: 'head' }, icon(s, { size: 56 }), h('h3', s.name)),
    h('div', { class: 'row' }, badge(label(s.type)), recipes.length ? dietBadge(SPECTRUM[level]) : null, s.occasion && badge(s.occasion)),
    h('p', { class: 'meta' }, `${(s.members || []).length} item${(s.members || []).length === 1 ? '' : 's'}`, s.description ? ` · ${s.description.slice(0, 70)}${s.description.length > 70 ? '…' : ''}` : ''),
    provenance(s, store.state.user) !== 'yours' ? h('p', { class: 'meta' }, provenance(s, store.state.user)) : null);
}

export async function setsList(ctx) {
  ctx.live();
  const meals = store.all('meal');
  const batches = store.all('batch');
  const draw = (items) => items.length ? h('div', { class: 'grid' }, items.sort((a, b) => a.name.localeCompare(b.name)).map(setCard)) : h('p', { class: 'muted' }, 'None yet.');
  return h('div',
    pageHeader('Plan', btn('🔎 Find me a meal', () => navigate('/find')), btn('+ Meal', () => newSet('meal'), 'primary'), btn('+ Batch', () => newSet('batch'))),
    h('p', { class: 'muted' }, 'A meal is a set of recipes eaten together. A batch plan is food prepared ahead for a stretch of days, such as work-week lunches.'),
    section('Meals', draw(meals)), section('Batch plans', draw(batches)));
}

async function newSet(type) {
  const name = await promptDialog(`Name of the new ${label(type).toLowerCase()}`, '');
  if (!name) return;
  const s = await store.save(store.make(type, { name, description: '', members: [], servings: {}, occasion: '', meal_type: type === 'meal' ? 'dinner' : undefined, period_days: type === 'batch' ? 5 : undefined }));
  navigate(`/set/${s.id}`);
}

export async function setView(ctx, id) {
  let s = store.get(id);
  if (!s || !['meal', 'batch'].includes(s.type)) return empty('Not found.', link('/sets', 'Back to plans'));
  ctx.live();
  const me = store.state.user || 'local';
  const editable = !s.catalog && (s.owner === me || s._access === 'write');
  let mult = 1;
  const members = (s.members || []).map((m) => store.get(m)).filter(Boolean);
  const plan = expandPlan([s.id], store.lookup, 1);
  const level = Math.max(0, ...plan.map((p) => dietLevel(p.recipe, store.lookup)));
  const kcal = sum(plan, (p) => nutritionOf(p.recipe, store.lookup, p.recipe.portions).per.kcal);
  const active = sum(plan, (p) => recipeTimes(p.recipe).active);

  const save = async (patch) => { s = await store.save({ ...store.get(s.id), ...patch }); };
  const rows = members.map((m) => {
    const isRecipe = m.type === 'recipe';
    return h('li', { class: 'row', style: { padding: '.4rem 0', borderBottom: '1px solid var(--line)' } },
      icon(m, { size: 34 }),
      h('span', { class: 'grow' }, link(isRecipe ? `/recipe/${m.id}` : `/set/${m.id}`, entityName(m)), m.course ? h('small', ` · ${m.course}`) : h('small', ` · ${TYPE_LABEL[m.type]}`)),
      isRecipe && m.diet ? dietBadge(m.diet) : null,
      isRecipe ? h('label', { class: 'row' }, h('small', 'serves'), h('input', { type: 'number', min: 1, style: { width: '4rem' }, value: s.servings?.[m.id] ?? m.portions ?? 1, disabled: !editable,
        onchange: (e) => save({ servings: { ...(s.servings || {}), [m.id]: Math.max(1, +e.target.value || 1) } }) })) : null,
      editable && btn('✕', () => save({ members: s.members.filter((x) => x !== m.id) }), 'small ghost', { 'aria-label': `remove ${m.name}` }));
  });

  const multIn = h('input', { type: 'number', min: 0.25, step: 0.25, value: mult, style: { width: '5rem' }, 'aria-label': 'portion multiplier', onchange: (e) => { mult = Math.max(0.25, +e.target.value || 1); } });
  const rs = ratingSummary(store.all('rating'), s.id);

  return h('div',
    h('p', link('/sets', '← Plan')),
    h('div', { class: 'hero' },
      h('div', { class: 'hero-art' }, icon(s, { size: 112 }), pictureControls(s, () => ctx.rerender())),
      h('div', { class: 'grow' }, h('h1', s.name),
        h('div', { class: 'row' }, badge(label(s.type)), plan.length ? dietBadge(SPECTRUM[level]) : null, s.occasion && badge(s.occasion), s.meal_type && badge(s.meal_type), s.period_days && badge(`${s.period_days} days`)),
        s.description && h('p', s.description), tagChips(s, editable ? { editable, onChange: (tags) => save({ tags }) } : { overlay: true })),
      h('div', { class: 'row' }, myFoodButton(s), editable ? btn('Details', () => editDetails(s, save)) : null,
        btn(editable ? 'Copy' : 'Make my copy', async () => { const c = await store.fork(s.id); toast('Copied', 'good'); navigate(`/set/${c.id}`); }),
        btn('Share…', () => navigate(`/share?entity=${s.id}`)))),
    h('div', { class: 'stat-row' }, stat(String(plan.length), 'recipes'), stat(fmtDuration(active), 'hands-on, total'), stat(`${Math.round(kcal)} kcal`, 'one portion of each'),
      stat(rs.dims.enjoyment != null ? rs.dims.enjoyment.toFixed(1) + ' ★' : '–', 'enjoyment')),
    h('div', { class: 'card' }, h('div', { class: 'row' },
      h('label', { class: 'row' }, h('span', 'Portion multiplier'), multIn),
      btn('🛒 Shopping list', () => createShoppingList([s.id], mult, `Shopping: ${s.name}`), 'primary'),
      btn('⏱ Prep timeline', () => timelineDialog([s.id], mult)),
      btn('🔎 Find ideas', () => navigate('/find')),
      s.type === 'meal' ? btn('After the meal…', () => mealFeedback(s)) : null)),
    section('What’s in it', h('div', {},
      rows.length ? h('ul', { class: 'plain' }, rows) : h('p', { class: 'muted' }, 'Empty. Add some recipes.'),
      editable ? h('div', { class: 'row' },
        btn('+ Add recipes', async () => { const ids = await pickEntities({ title: 'Add recipes', types: ['recipe'], exclude: s.members }); if (ids?.length) await save({ members: [...s.members, ...ids] }); }),
        btn('+ Add a meal/batch', async () => { const ids = await pickEntities({ title: 'Add a set', types: ['meal', 'batch'], exclude: [...s.members, s.id] }); if (ids?.length) await save({ members: [...s.members, ...ids] }); }),
        h('label', { class: 'row' }, h('small', 'set all servings to'), h('input', { type: 'number', min: 1, style: { width: '4rem' }, onchange: (e) => { const n = Math.max(1, +e.target.value || 1); save({ servings: Object.fromEntries(members.filter((m) => m.type === 'recipe').map((m) => [m.id, n])) }); } }))) : null)),
    section('Ratings', h('div', {}, ratingsView(s), btn('Rate this set', () => ratingDialog(s, { dims: ['ease', 'enjoyment'] }).then(() => ctx.rerender()), 'small'))),
    section('Notes', h('div', {}, notesView(s, () => ctx.rerender()), btn('+ Add note or photo', () => noteDialog(s).then(() => ctx.rerender()), 'small'))),
    editable ? h('p', btn('Delete this ' + label(s.type).toLowerCase(), async () => { if (await confirmDialog(`Delete “${s.name}”? The recipes stay.`, { ok: 'Delete', danger: true })) { await store.remove(s.id); navigate('/sets'); } }, 'danger small')) : null);
}

const stat = (v, l) => h('div', { class: 'stat' }, h('b', v), h('span', l));

async function editDetails(s, save) {
  const draft = { suggest: s.suggest ? { ...s.suggest } : undefined };
  const sug = suggestField(draft, { type: s.type, getName: () => name.value });
  const name = h('input', { type: 'text', class: 'wide', value: s.name, oninput: () => sug?.nameChanged() });
  const desc = h('textarea', { rows: 3, value: s.description || '' });
  const occ = h('input', { type: 'text', value: s.occasion || '', list: 'occ' });
  let mt = s.meal_type || '';
  const days = h('input', { type: 'number', min: 1, value: s.period_days || 5 });
  const res = await dialog({
    title: 'Details',
    body: [field('Name', name), field('Description', desc), field('Occasion', occ), h('datalist', { id: 'occ' }, OCCASIONS.map((o) => h('option', { value: o }))),
      s.type === 'meal' ? field('Meal type', select(['', ...MEAL_TYPES], mt, (v) => { mt = v; })) : field('Days covered', days), sug?.node],
    actions: [{ label: 'Cancel', value: null }, { label: 'Save', cls: 'primary', onclick: () => { if (sug?.problem()) { toast(sug.problem(), 'error'); return false; } return true; } }],
  });
  if (res) await save({ name: name.value.trim() || s.name, description: desc.value, occasion: occ.value.trim(), meal_type: s.type === 'meal' ? mt : undefined, period_days: s.type === 'batch' ? +days.value || 5 : undefined, suggest: draft.suggest });
}

async function mealFeedback(s) {
  const t = new Date().toISOString();
  const inst = await store.save(store.make('instance', { kind: 'meal', of: s.id, recipes: expandPlan([s.id], store.lookup, 1).map((p) => p.recipe.id), consumed: t, started: t, finished: t, checks: {} }));
  await ratingDialog(s, { instanceId: inst.id, dims: ['enjoyment', 'ease'], title: `How was ${s.name}?` });
}
