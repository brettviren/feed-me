// Constraint-based "find me a meal".
import * as store from '../store.js';
import { h, clear, fmtDuration, sum } from '../util.js';
import { COURSES, DIET_LABEL, ETHNICITIES, SPECTRUM, entityName, nutritionOf, recipeTimes } from '../model.js';
import { FIELDS, OP_LABEL, solve } from '../constraints.js';
import { badge, btn, confirmDialog, dietBadge, empty, field, link, navigate, pageHeader, promptDialog, section, select, toast } from './common.js';
import { constraintCtx, createShoppingList } from './actions.js';
import { icon } from './icon.js';
import { addConstraintToMyFood } from './myfood.js';

const TEMPLATES = [
  {
    name: 'Thanksgiving for two (mostly vegetarian, mixed cuisines)',
    note: 'Meat-free dishes from Japanese, American, Mediterranean and Indian kitchens that fit your equipment. Extra dishes make leftovers.',
    clauses: [
      { field: 'diet', op: 'lte', value: 'vegetarian' },
      { field: 'ethnicity', op: 'in', value: ['american', 'japanese', 'mediterranean', 'indian', 'fusion'] },
      { field: 'equipment', op: 'owned' },
      { field: 'ingredient', op: 'hasnot', value: 'tofurkey' },
    ],
    slots: [{ course: 'snack', count: 2 }, { course: 'main', count: 1 }, { course: 'side', count: 3 }, { course: 'dessert', count: 2 }],
  },
  {
    name: 'Quick weeknight dinner',
    note: 'One easy main under 45 minutes plus a side.',
    clauses: [{ field: 'time_total', op: 'lte', value: 45 }, { field: 'difficulty', op: 'lte', value: 2 }, { field: 'equipment', op: 'owned' }],
    slots: [{ course: 'main', count: 1 }, { course: 'side', count: 1 }],
  },
  {
    name: 'Use what I have (on hand)',
    note: 'Prefers recipes whose ingredients you already marked as on hand.',
    clauses: [{ field: 'on_hand', op: 'gte', value: 0.3 }],
    slots: [{ course: 'main', count: 2 }],
  },
  {
    name: 'Work-week lunches (vegan)',
    note: 'Dishes that keep well, for batch cooking.',
    clauses: [{ field: 'diet', op: 'lte', value: 'vegan' }, { field: 'style', op: 'has', value: ['make-ahead'] }],
    slots: [{ course: 'main', count: 3 }, { course: 'side', count: 1 }],
  },
];

export async function constraintsList(ctx) {
  ctx.live();
  const mine = store.all('constraint');
  const card = (c, saved) => h('div', { class: 'card' }, h('h3', { style: { marginTop: 0 } }, c.name), c.note && h('p', { class: 'meta' }, c.note),
    h('p', { class: 'meta' }, c.slots.map((s) => `${s.count}× ${s.course}`).join(', ')),
    h('div', { class: 'row' }, btn('Open', () => { sessionStorage.setItem('finderDraft', JSON.stringify({ ...c, id: saved ? c.id : null })); navigate('/find/run'); }, 'primary'),
      saved ? btn('☆ My food', () => addConstraintToMyFood(c), 'small') : null,
      saved ? btn('Delete', async () => { if (await confirmDialog(`Delete “${c.name}”?`, { ok: 'Delete', danger: true })) { await store.remove(c.id); } }, 'small danger') : null));
  return h('div',
    pageHeader('Find me a meal', btn('+ Blank constraint', () => { sessionStorage.setItem('finderDraft', JSON.stringify({ name: 'My constraints', clauses: [], slots: [{ course: 'main', count: 1 }] })); navigate('/find/run'); }, 'primary')),
    h('p', { class: 'muted' }, 'Describe what you want (diet, cuisine, time, equipment, what you have on hand…) and how many of each kind of dish. feed-me suggests combinations that work together.'),
    mine.length ? section('Your saved constraints', h('div', { class: 'grid' }, mine.map((c) => card(c, true)))) : null,
    section('Starting points', h('div', { class: 'grid' }, TEMPLATES.map((t) => card(t, false)))));
}

function valueEditor(c, onchange) {
  const kind = FIELDS[c.field].kind;
  if (kind === 'diet') return select(SPECTRUM.map((d) => [d, DIET_LABEL[d]]), c.value || 'vegetarian', (v) => { c.value = v; onchange(); });
  if (kind === 'equipment') return c.op === 'owned' ? h('span', { class: 'muted' }, 'everything you own') : select(store.all('equipment').map((e) => [e.id, e.name]), c.value || store.all('equipment')[0]?.id, (v) => { c.value = v; onchange(); });
  if (kind === 'num') return h('input', { type: 'number', step: 'any', value: c.value ?? '', style: { width: '6rem' }, onchange: (e) => { c.value = parseFloat(e.target.value); onchange(); } });
  const val = Array.isArray(c.value) ? c.value.join(', ') : c.value ?? '';
  return h('input', { type: 'text', value: val, list: c.field === 'ethnicity' ? 'eth-list' : c.field === 'course' ? 'course-list' : null, placeholder: kind === 'list' ? 'comma separated' : '',
    onchange: (e) => { c.value = kind === 'list' ? e.target.value.split(',').map((x) => x.trim().toLowerCase()).filter(Boolean) : e.target.value.trim(); onchange(); } });
}

export async function finder(ctx) {
  let draft;
  try { draft = JSON.parse(sessionStorage.getItem('finderDraft')); } catch { draft = null; }
  if (!draft) { navigate('/find'); return h('div'); }
  draft.clauses ||= [];
  draft.slots ||= [{ course: 'main', count: 1 }];
  let seed = 1;
  const clauseBox = h('div');
  const slotBox = h('div');
  const results = h('div');
  const persist = () => sessionStorage.setItem('finderDraft', JSON.stringify(draft));

  const drawClauses = () => {
    persist();
    clear(clauseBox);
    draft.clauses.forEach((c, i) => {
      const fieldSel = select(Object.entries(FIELDS).map(([k, v]) => [k, v.label, v.group]), c.field, (v) => { c.field = v; c.op = FIELDS[v].ops[0]; c.value = FIELDS[v].kind === 'num' ? 0 : FIELDS[v].kind === 'list' ? [] : ''; drawClauses(); });
      const opSel = select(FIELDS[c.field].ops.map((o) => [o, OP_LABEL[o]]), c.op, (v) => { c.op = v; drawClauses(); });
      clauseBox.append(h('div', { class: 'row', style: { marginBottom: '.4rem' } }, fieldSel, opSel, valueEditor(c, persist), btn('✕', () => { draft.clauses.splice(i, 1); drawClauses(); }, 'small ghost', { 'aria-label': 'remove clause' })));
    });
    if (!draft.clauses.length) clauseBox.append(h('p', { class: 'muted' }, 'No restrictions: anything goes.'));
  };
  const drawSlots = () => {
    persist();
    clear(slotBox);
    draft.slots.forEach((s, i) => slotBox.append(h('div', { class: 'row', style: { marginBottom: '.4rem' } },
      h('input', { type: 'number', min: 1, max: 8, value: s.count, style: { width: '4.5rem' }, 'aria-label': 'count', onchange: (e) => { s.count = Math.max(1, +e.target.value || 1); persist(); } }), '×',
      select([['any', 'any course'], ...COURSES], s.course || 'any', (v) => { s.course = v; persist(); }),
      btn('✕', () => { draft.slots.splice(i, 1); drawSlots(); }, 'small ghost', { 'aria-label': 'remove slot' }))));
  };

  const run = () => {
    persist();
    const recipes = store.all('recipe');
    clear(results);
    if (!recipes.length) { results.append(empty('There are no recipes to choose from yet.', link('/settings', 'Load the starter catalog'))); return; }
    const res = solve({ clauses: draft.clauses, slots: draft.slots }, recipes, constraintCtx(), { n: 5, seed });
    results.append(h('p', { class: 'meta' }, `${res.pool} of ${recipes.length} recipes satisfy the restrictions.`));
    if (!res.suggestions.length) {
      results.append(empty(res.missing.length ? `Not enough recipes for: ${res.missing.map((m) => `${m.count}× ${m.course}`).join(', ')}. Loosen a restriction, or add more recipes.` : 'No combination found.'));
      return;
    }
    res.suggestions.forEach((sg, n) => {
      const rs = sg.ids.map((id) => store.get(id));
      const kcal = sum(rs, (r) => nutritionOf(r, store.lookup, r.portions).per.kcal);
      const active = sum(rs, (r) => recipeTimes(r).active);
      results.append(h('div', { class: 'card' },
        h('h3', { style: { marginTop: 0 } }, `Idea ${n + 1}`),
        h('ul', { class: 'plain' }, sg.picks.map((p) => { const r = store.get(p.id); return h('li', { class: 'row', style: { padding: '.2rem 0' } },
          icon(r, { size: 30 }), badge(draft.slots[p.slot]?.course || r.course), link(`/recipe/${r.id}`, r.name), dietBadge(r.diet), h('small', r.ethnicity?.join(', '))); })),
        h('p', { class: 'meta' }, `${fmtDuration(active)} hands-on · ${Math.round(kcal)} kcal for one portion of each`),
        h('div', { class: 'row' }, btn('Make this a meal', async () => {
          const set = await store.save(store.make('meal', { name: `${draft.name} — idea ${n + 1}`, members: sg.ids, servings: {}, meal_type: 'dinner', description: 'Suggested by Find me a meal.' }));
          navigate(`/set/${set.id}`);
        }, 'primary'), btn('🛒 Shopping list', () => createShoppingList(sg.ids, 1, `Shopping: ${draft.name} idea ${n + 1}`)))));
    });
    results.append(btn('🎲 More ideas', () => { seed += 1; run(); }));
  };

  const name = h('input', { type: 'text', class: 'wide', value: draft.name, onchange: (e) => { draft.name = e.target.value; persist(); } });
  drawClauses(); drawSlots();
  return h('div',
    h('p', link('/find', '← Constraints')),
    pageHeader('Find me a meal', draft.id && store.get(draft.id) ? btn('☆ My food', () => addConstraintToMyFood(store.get(draft.id)), 'small') : null, btn('Save these constraints', async () => {
      const base = draft.id ? store.get(draft.id) : null;
      const ent = base ? await store.save({ ...base, name: draft.name, clauses: draft.clauses, slots: draft.slots }) : await store.save(store.make('constraint', { name: draft.name, clauses: draft.clauses, slots: draft.slots }));
      draft.id = ent.id; persist(); toast('Saved', 'good');
    })),
    draft.note && h('p', { class: 'muted' }, draft.note),
    h('datalist', { id: 'eth-list' }, ETHNICITIES.map((e) => h('option', { value: e }))), h('datalist', { id: 'course-list' }, COURSES.map((e) => h('option', { value: e }))),
    h('div', { class: 'card' }, field('Name', name),
      h('h3', 'Restrictions'), clauseBox, btn('+ Restriction', () => { draft.clauses.push({ field: 'diet', op: 'lte', value: 'vegetarian' }); drawClauses(); }, 'small'),
      h('h3', 'Dishes wanted'), slotBox, btn('+ Dish', () => { draft.slots.push({ course: 'side', count: 1 }); drawSlots(); }, 'small'),
      h('div', { class: 'row', style: { marginTop: '1rem' } }, btn('Find ideas', () => { seed = Math.floor(Math.random() * 1e6); run(); }, 'primary'))),
    results);
}
