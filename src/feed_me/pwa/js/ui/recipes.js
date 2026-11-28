// Recipe list, detail and editor.
import * as store from '../store.js';
import { h, clear, fmtDuration, uid, debounce, sum } from '../util.js';
import {
  AISLE_LABEL, COURSES, DIET_LABEL, ETHNICITIES, NUTRIENTS, SPECTRUM, allergensOf, dietOf, entityName, equipmentRefs, nutritionOf,
  provenance, ratingSummary, recipeTimes, scaleOf,
} from '../model.js';
import { fmtNum, fmtQty, normUnit, parseIngredientLine } from '../units.js';
import { search } from '../search.js';
import { SORTS, sortRecipes } from '../sorting.js';
import {
  badge, btn, chips, confirmDialog, dialog, dietBadge, empty, field, link, metaLine, navigate, pageHeader, pickEntities, promptDialog,
  section, select, starText, tagChips, toast,
} from './common.js';
import { clearCover, hasMyCover, icon, setCover } from './icon.js';
import { addSearchToMyFood, myFoodButton } from './myfood.js';
import { envLabel } from '../timeline.js';
import { suggestField } from './suggest.js';
import {
  constraintCtx, createShoppingList, logCooked, noteDialog, notesView, ratingDialog, ratingsView, timelineDialog,
} from './actions.js';

const metricsCache = new Map();
export function quickMetrics(r) {
  const key = `${r.id}@${r.rev}@${r.updated}`;
  if (!metricsCache.has(key)) {
    const n = nutritionOf(r, store.lookup);
    metricsCache.set(key, { time: recipeTimes(r).span, kcal: n.coverage > 0.5 ? n.per.kcal : null });
  }
  return metricsCache.get(key);
}

export function recipeCard(r, { extra } = {}) {
  const m = quickMetrics(r);
  const rs = ratingSummary(store.all('rating'), r.id);
  const diet = r.diet || dietOf(r, store.lookup);
  return h('a', { class: 'recipe-card', href: `#/recipe/${r.id}` },
    h('div', { class: 'head' }, icon(r, { size: 52 }), h('h3', r.name)),
    h('div', { class: 'row' }, dietBadge(diet), r.course && badge(r.course), ...(r.ethnicity || []).slice(0, 2).map((e) => badge(e))),
    h('p', { class: 'meta' }, `${fmtDuration(m.time)}`, m.kcal != null ? ` · ${Math.round(m.kcal)} kcal/portion` : '', ` · serves ${r.portions || 1}`),
    h('p', { class: 'meta' }, rs.dims.enjoyment != null ? `${starText(rs.dims.enjoyment)} ` : '', provenance(r, store.state.user) !== 'yours' ? provenance(r, store.state.user) : ''),
    extra);
}

// ---------------------------------------------------------------------------------------------------------
export async function recipesList(ctx) {
  ctx.live();
  const saved = JSON.parse(sessionStorage.getItem('recipeFilters') || '{}');
  const f = { q: '', course: [], source: 'all', sort: '', reverse: false, ...saved };
  if (!SORTS[f.sort]) f.sort = '';
  const urlQ = new URLSearchParams(ctx.query || '').get('q');
  if (urlQ != null) { f.q = urlQ; f.course = []; f.source = 'all'; }
  const results = h('div');
  const qInput = h('input', { type: 'search', class: 'wide', placeholder: 'Search: miso, chickpea diet:vegan eth:indian time:<30 no:nuts', value: f.q, 'aria-label': 'Search recipes' });
  const draw = () => {
    sessionStorage.setItem('recipeFilters', JSON.stringify(f));
    clear(results);
    let pool = store.all('recipe');
    if (f.source === 'mine') pool = pool.filter((r) => !r.catalog && (r.owner === 'local' || r.owner === store.state.user));
    if (f.source === 'catalog') pool = pool.filter((r) => r.catalog);
    if (f.source === 'shared') pool = pool.filter((r) => !r.catalog && r.owner !== 'local' && r.owner !== store.state.user);
    if (f.course.length) pool = pool.filter((r) => f.course.includes(r.course));
    let rows = f.q.trim() ? search(pool, f.q, constraintCtx()) : pool.sort((a, b) => a.name.localeCompare(b.name));
    let notes = null;
    if (f.sort) {
      const sorted = sortRecipes(rows, f.sort, { reverse: f.reverse, ctx: constraintCtx() });
      rows = sorted.map((x) => x.r);
      notes = new Map(sorted.map((x) => [x.r.id, x.note]));
    } else if (f.reverse) rows = [...rows].reverse();
    if (!store.all('recipe').length) {
      results.append(empty('No recipes yet. Load the starter catalog, or write your own.',
        link('/settings', h('span', { class: 'btn primary' }, 'Load starter recipes')), link('/recipe/new', h('span', { class: 'btn' }, 'New recipe'))));
      return;
    }
    results.append(h('div', { class: 'row' }, h('p', { class: 'meta grow' }, `${rows.length} recipe${rows.length === 1 ? '' : 's'}`), f.q.trim() ? btn('☆ Save this search to My food', () => addSearchToMyFood(f.q.trim()), 'small') : null));
    if (!rows.length) results.append(empty('Nothing matches. Try fewer words or clear the filters.'));
    results.append(h('div', { class: 'grid' }, rows.slice(0, 120).map((r) => recipeCard(r, { extra: notes?.get(r.id) ? h('p', { class: 'meta' }, notes.get(r.id)) : null }))));
    if (rows.length > 120) results.append(h('p', { class: 'muted' }, 'Showing the first 120; narrow the search to see more.'));
  };
  // the natural direction of each ordering is the one you usually want first; this button flips it
  const dirBtn = h('button', { type: 'button', class: 'btn small', onclick: () => { f.reverse = !f.reverse; drawDir(); draw(); } });
  const drawDir = () => {
    const desc = f.sort ? (SORTS[f.sort].dir === 'desc') !== f.reverse : f.reverse;
    dirBtn.textContent = f.sort ? (desc ? '↓ Descending' : '↑ Ascending') : (f.reverse ? '⇅ Reversed' : '⇅ Reverse');
    dirBtn.setAttribute('aria-pressed', String(f.reverse));
    dirBtn.setAttribute('aria-label', 'Reverse the sort order');
  };
  drawDir();
  qInput.addEventListener('input', debounce(() => { f.q = qInput.value; draw(); }, 150));
  const page = h('div',
    pageHeader('Recipes', btn('Import', () => navigate('/import')), btn('+ New recipe', () => navigate('/recipe/new'), 'primary')),
    qInput,
    chips(COURSES, { selected: f.course, onToggle: (v) => { f.course = v; draw(); } }),
    h('div', { class: 'row' },
      select([['all', 'All recipes'], ['mine', 'My recipes'], ['catalog', 'Built-in catalog'], ['shared', 'Shared with me']], f.source, (v) => { f.source = v; draw(); }, { 'aria-label': 'Source' }),
      select([['', 'Sort: best match / name'], ...Object.entries(SORTS).map(([k, s]) => [k, s.label, s.group])], f.sort, (v) => { f.sort = v; f.reverse = false; drawDir(); draw(); }, { 'aria-label': 'Sort by' }),
      dirBtn),
    results);
  draw();
  return page;
}

// ---------------------------------------------------------------------------------------------------------
export async function recipeView(ctx, id) {
  const r = store.get(id);
  if (!r || r.type !== 'recipe') return empty('Recipe not found.', link('/recipes', 'Back to recipes'));
  ctx.live();
  const sys = store.settings().units;
  let portions = r.portions || 1;
  const body = h('div');
  const owned = store.equipmentOwned();
  const me = store.state.user || 'local';
  const canEdit = !r.catalog && (r.owner === me || r._access === 'write');

  const draw = () => {
    clear(body);
    const scale = scaleOf(r, portions);
    const times = recipeTimes(r);
    const n = nutritionOf(r, store.lookup, portions);
    const rs = ratingSummary(store.all('rating'), r.id);
    const allergens = allergensOf(r, store.lookup);
    const diet = dietOf(r, store.lookup);

    const pc = h('span', { class: 'portion-ctl' },
      btn('−', () => { portions = Math.max(1, portions - 1); draw(); }, 'small', { 'aria-label': 'fewer portions' }),
      h('input', { type: 'number', min: 1, step: 1, value: portions, 'aria-label': 'portions', onchange: (e) => { portions = Math.max(0.5, +e.target.value || 1); draw(); } }),
      btn('+', () => { portions += 1; draw(); }, 'small', { 'aria-label': 'more portions' }));

    body.append(
      h('div', { class: 'hero' },
        h('div', { class: 'hero-art' }, icon(r, { size: 112 }), pictureControls(r, draw)),
        h('div', { class: 'grow' },
          h('div', { class: 'row' }, dietBadge(diet), r.course && badge(r.course), ...(r.ethnicity || []).map((e) => badge(e)), ...(r.style || []).map((e) => badge(e))),
          h('p', { class: 'meta' }, `Source: ${provenance(r, store.state.user)}`, r.origin?.url ? [' · ', h('a', { href: r.origin.url, target: '_blank', rel: 'noopener noreferrer' }, 'original')] : '',
            r.derived_from ? [' · ', link(`/recipe/${r.derived_from}`, 'forked from')] : ''),
          tagChips(r, canEdit ? { editable: true, onChange: async (tags) => { await store.save({ ...store.get(r.id), tags }); } } : { overlay: true }),
          r.description && h('p', r.description)),
        h('div', { class: 'row' },
          myFoodButton(r),
          btn(canEdit ? 'Edit' : 'Edit a copy', () => navigate(`/recipe/${r.id}/edit`)),
          btn('Copy', async () => { const c = await store.fork(r.id); toast('Copied to your recipes', 'good'); navigate(`/recipe/${c.id}`); }),
          btn('Share…', () => navigate(`/share?entity=${r.id}`)),
          btn('More…', () => moreMenu(r, portions, canEdit)))),
      h('div', { class: 'stat-row' },
        stat(fmtDuration(times.span), 'total time'), stat(fmtDuration(times.active), 'hands-on'),
        stat(n.coverage > 0.5 ? `${Math.round(n.per.kcal)} kcal` : '?', 'per portion'),
        stat(r.difficulty ? `${r.difficulty}/5` : '–', 'difficulty'),
        stat(rs.dims.enjoyment != null ? rs.dims.enjoyment.toFixed(1) + ' ★' : '–', rs.n ? `${rs.n} rating${rs.n > 1 ? 's' : ''}` : 'unrated'),
        stat(pc, 'portions')),
      h('div', { class: 'row' },
        btn('🛒 Shopping list', () => createShoppingList([r.id], portions / (r.portions || 1)), 'primary'),
        btn('⏱ Prep timeline', () => timelineDialog([r.id], portions / (r.portions || 1))),
        btn('✓ I made this', async () => { await logCooked(r, portions); draw(); })),
      h('div', { class: 'two', style: { marginTop: '1rem' } },
        section('Ingredients', h('ul', { class: 'plain ing-list' }, (r.ingredients || []).map((l) => {
          const ing = l.ref ? store.get(l.ref) : null;
          return h('li', { class: 'with-icon' }, icon(ing || { type: 'ingredient', name: l.name, aisle: 'other' }, { size: 30 }),
            h('span', { class: 'q' }, l.qty == null ? '' : fmtQty(l.qty * scale, l.unit, sys)),
            h('span', {}, ing ? link(`/ingredient/${ing.id}`, ing.name) : l.name, l.note ? h('small', `, ${l.note}`) : '', l.optional ? h('small', ' (optional)') : '',
              ing ? '' : h('small', ' ·free text')));
        }))),
        section('Equipment', equipmentRefs(r).length ? h('ul', { class: 'plain' }, equipmentRefs(r).map((ref) => {
          const e = store.get(ref);
          return h('li', { class: 'with-icon', style: { padding: '.15rem 0' } }, icon(e || { type: 'equipment', name: ref }, { size: 28 }), owned.has(ref) ? '✅ ' : '▫️ ', e?.name || ref, owned.has(ref) ? '' : h('small', ' (not in your kitchen)'));
        })) : h('p', { class: 'muted' }, 'No special equipment.'))),
      section('Method', h('ol', { class: 'steps' }, (r.steps || []).map((s) =>
        h('li', h('div', {}, s.text, h('div', { class: 'step-time' },
          [s.active ? `${fmtDuration(s.active)} hands-on` : '', s.wait ? `${fmtDuration(s.wait)} waiting` : '',
            s.ahead ? `can be made up to ${fmtDuration(s.ahead * 60)} ahead` : '',
            s.equipment?.length ? s.equipment.map((e) => { const env = envLabel(s.env?.[String(e).split(':').pop()]); return `${store.get(e)?.name || e}${env ? ` at ${env}` : ''}`; }).join(', ') : '',
            s.makes ? `makes ${s.makes}` : ''].filter(Boolean).join(' · '))))))),
      section(`Nutrition per portion (estimate)`, nutritionTable(n, allergens)),
      section('Ratings', h('div', {}, ratingsView(r), btn('Rate this recipe', async () => { await ratingDialog(r, { dims: ['ease', 'enjoyment', 'taste', 'repeat'] }); draw(); }, 'small'))),
      section('Notes', h('div', {}, notesView(r, draw), btn('+ Add note or photo', async () => { await noteDialog(r); draw(); }, 'small'))),
    );
  };
  draw();
  return h('div', h('p', link('/recipes', '← Recipes')), h('h1', r.name), body);
}

export function pictureControls(ent, redraw) {
  const mine = hasMyCover(ent);
  const inp = h('input', { type: 'file', accept: 'image/*', hidden: true, onchange: async (e) => { const f = e.target.files[0]; if (f) { await setCover(ent, f); toast('Photo set', 'good'); redraw?.(); } } });
  return h('div', { class: 'row', style: { flexDirection: 'column', alignItems: 'flex-start', gap: '.3rem' } }, inp,
    btn(mine ? 'Change my photo' : '📷 Use my photo', () => inp.click(), 'small'),
    mine ? btn('Use the drawing', async () => { await clearCover(ent); redraw?.(); }, 'small ghost') : null);
}

const stat = (v, label) => h('div', { class: 'stat' }, h('b', v), h('span', label));

function nutritionTable(n, allergens) {
  return h('div',
    n.coverage < 0.999 ? h('p', { class: 'meta pill-warn' }, `Computed from ${Math.round(n.coverage * 100)}% of ingredient lines; the rest have no nutrition data.`) : null,
    h('table', { class: 'nutr' }, h('thead', h('tr', h('th', ''), h('th', { class: 'n' }, 'Per portion'), h('th', { class: 'n' }, '% daily'), h('th', ''))),
      h('tbody', NUTRIENTS.map(([k, label, unit, dv]) => {
        const v = n.per[k];
        const pct = (v / dv) * 100;
        return h('tr', h('td', label), h('td', { class: 'n' }, `${v >= 100 ? Math.round(v) : v.toFixed(1)} ${unit}`), h('td', { class: 'n' }, k === 'kcal' ? `${Math.round(pct)}%` : `${Math.round(pct)}%`),
          h('td', h('div', { class: 'bar' }, h('i', { style: { width: Math.min(100, pct) + '%' } }))));
      }))),
    allergens.length ? h('p', { class: 'meta' }, 'Contains: ', allergens.join(', ')) : null,
    h('p', { class: 'meta' }, 'Estimates only. Based on typical ingredient values; % daily uses a 2000 kcal reference diet.'));
}

async function moreMenu(r, portions, canEdit) {
  const actions = [
    { label: 'Add to a meal or batch…', value: 'addset' },
    { label: 'Share…', value: 'share' },
    canEdit ? { label: 'Delete', value: 'delete', cls: 'danger' } : null,
    { label: 'Close', value: null },
  ].filter(Boolean);
  const v = await dialog({ title: r.name, body: h('p', { class: 'muted' }, 'More actions'), actions });
  if (v === 'addset') await addToSet(r);
  else if (v === 'share') navigate(`/share?entity=${r.id}`);
  else if (v === 'delete') {
    if (await confirmDialog(`Delete “${r.name}”? Sets that include it will lose it.`, { ok: 'Delete', danger: true })) {
      await store.remove(r.id);
      toast('Deleted');
      navigate('/recipes');
    }
  }
}

export async function addToSet(r) {
  const sets = [...store.all('meal'), ...store.all('batch')].filter((s) => !s.catalog);
  const sel = h('select', {}, h('option', { value: '' }, '— choose —'), sets.map((s) => h('option', { value: s.id }, `${s.name} (${s.type})`)), h('option', { value: '__new' }, '+ New meal…'));
  const v = await dialog({ title: 'Add to…', body: field('Meal or batch', sel), actions: [{ label: 'Cancel', value: null }, { label: 'Add', cls: 'primary', onclick: () => sel.value }] });
  if (!v) return;
  let set;
  if (v === '__new') {
    const name = await promptDialog('Name of the new meal', `Meal with ${r.name}`);
    if (!name) return;
    set = await store.save(store.make('meal', { name, members: [], servings: {}, meal_type: 'dinner' }));
  } else set = store.get(v);
  if (!set.members.includes(r.id)) await store.save({ ...set, members: [...set.members, r.id] });
  toast(`Added to ${set.name}`, 'good');
}

// ---------------------------------------------------------------------------------------------------------
const UNITS = ['g', 'kg', 'oz', 'lb', 'ml', 'l', 'tsp', 'tbsp', 'cup', 'floz', 'each', 'clove', 'slice', 'pinch', 'can', 'block', 'bag', 'stick', 'inch'];

export function findIngredient(name) {
  const n = String(name || '').trim().toLowerCase();
  if (!n) return null;
  return store.all('ingredient').find((i) => i.name.toLowerCase() === n || (i.aka || []).some((a) => a.toLowerCase() === n)) || null;
}

export async function recipeEdit(ctx, id) {
  let src = id ? store.get(id) : null;
  if (id && !src) return empty('Recipe not found.', link('/recipes', 'Back'));
  if (src && (src.catalog || (src.owner !== (store.state.user || 'local') && src._access !== 'write'))) {
    const ok = await confirmDialog(src.catalog ? 'Built-in recipes are read-only. Make your own editable copy?' : 'This recipe belongs to someone else. Make your own editable copy?', { ok: 'Make a copy' });
    if (!ok) { navigate(`/recipe/${id}`); return h('div'); }
    src = await store.fork(src.id);
    location.replace(`#/recipe/${src.id}/edit`);
    return h('div');
  }
  const draft = structuredClone(src ? store.stripLocal(src) : store.make('recipe', {
    name: '', description: '', portions: 4, course: 'main', ethnicity: [], style: [], difficulty: 2,
    ingredients: [{ name: '', qty: null, unit: 'g' }], equipment: [], steps: [{ id: 's1', text: '', active: 5, wait: 0, after: [] }],
  }));
  const isNew = !src;
  const ingBox = h('div');
  const stepBox = h('div');

  const drawIngredients = () => {
    clear(ingBox);
    draft.ingredients.forEach((l, i) => {
      const nameIn = h('input', { type: 'text', list: 'ing-names', value: l.name || store.get(l.ref)?.name || '', placeholder: 'ingredient', 'aria-label': 'ingredient name',
        onchange: (e) => { l.name = e.target.value.trim(); const m = findIngredient(l.name); if (m) { l.ref = m.id; l.name = m.name; e.target.value = m.name; } else delete l.ref; } });
      ingBox.append(h('div', { class: 'editor-row' },
        h('input', { type: 'text', inputmode: 'decimal', value: l.qty == null ? '' : fmtNum(l.qty), placeholder: 'qty', 'aria-label': 'quantity', onchange: (e) => { const v = parseQtyLoose(e.target.value); l.qty = v; } }),
        select(UNITS, normUnit(l.unit) || 'g', (v) => { l.unit = v; }, { 'aria-label': 'unit' }),
        nameIn,
        btn('✕', () => { draft.ingredients.splice(i, 1); drawIngredients(); }, 'small ghost', { 'aria-label': 'remove ingredient' })));
      ingBox.append(h('div', { class: 'editor-row', style: { gridTemplateColumns: '1fr auto auto' } },
        h('input', { type: 'text', value: l.note || '', placeholder: 'note (chopped, divided…)', onchange: (e) => { l.note = e.target.value; } }),
        h('label', { class: 'row' }, h('input', { type: 'checkbox', checked: !!l.optional, onchange: (e) => { l.optional = e.target.checked; } }), 'optional'),
        h('span')));
    });
  };

  const stepNo = (sid) => draft.steps.findIndex((s) => s.id === sid) + 1;
  const drawSteps = () => {
    clear(stepBox);
    draft.steps.forEach((s, i) => {
      const earlier = draft.steps.slice(0, i);
      stepBox.append(h('div', { class: 'step-edit' },
        h('div', { class: 'row' }, h('b', `Step ${i + 1}`), h('span', { class: 'grow' }),
          btn('↑', () => { if (i) { [draft.steps[i - 1], draft.steps[i]] = [draft.steps[i], draft.steps[i - 1]]; drawSteps(); } }, 'small ghost', { 'aria-label': 'move up' }),
          btn('↓', () => { if (i < draft.steps.length - 1) { [draft.steps[i + 1], draft.steps[i]] = [draft.steps[i], draft.steps[i + 1]]; drawSteps(); } }, 'small ghost', { 'aria-label': 'move down' }),
          btn('✕', () => removeStep(i), 'small ghost', { 'aria-label': 'remove step' })),
        h('textarea', { rows: 3, value: s.text, placeholder: 'what to do', 'aria-label': 'step text', oninput: (e) => { s.text = e.target.value; } }),
        h('div', { class: 'cols-3' },
          field('Hands-on (min)', h('input', { type: 'number', min: 0, value: s.active ?? 0, onchange: (e) => { s.active = Math.max(0, +e.target.value || 0); } })),
          field('Waiting (min)', h('input', { type: 'number', min: 0, value: s.wait ?? 0, onchange: (e) => { s.wait = Math.max(0, +e.target.value || 0); } })),
          field('Make-ahead (hours)', h('input', { type: 'number', min: 0, value: s.ahead ?? '', placeholder: '–', onchange: (e) => { s.ahead = +e.target.value || undefined; } }))),
        earlier.length ? h('div', {}, h('small', 'Starts after: (none selected = can start right away)'),
          chips(earlier.map((e, k) => [e.id, `step ${k + 1}`]), { selected: (s.after || []).filter((a) => earlier.some((e) => e.id === a)), onToggle: (v) => { s.after = v; } })) : null));
    });
  };
  const removeStep = (i) => {
    const [gone] = draft.steps.splice(i, 1);
    for (const s of draft.steps) if ((s.after || []).includes(gone.id)) s.after = [...new Set(s.after.filter((a) => a !== gone.id).concat(gone.after || []))];
    drawSteps();
  };

  const eqBox = h('div');
  const drawEq = () => {
    clear(eqBox);
    const refs = (draft.equipment || []).map((e) => e.ref).filter(Boolean);
    eqBox.append(chips(store.all('equipment').sort((a, b) => a.name.localeCompare(b.name)).map((e) => [e.id, e.name]), { selected: refs, onToggle: (v) => { draft.equipment = v.map((ref) => ({ ref })); } }));
  };

  const pasteIng = h('textarea', { rows: 4, placeholder: 'Paste ingredient lines here, one per line:\n1 1/2 cups flour\n2 eggs\n…' });
  const pasteSteps = h('textarea', { rows: 4, placeholder: 'Paste method steps here, one per line.' });

  const saveIt = async () => {
    draft.name = draft.name.trim();
    if (!draft.name) { toast('Give the recipe a name', 'error'); return; }
    draft.ingredients = draft.ingredients.filter((l) => (l.name || l.ref) && String(l.name || l.ref).trim());
    for (const l of draft.ingredients) { if (!l.ref) { const m = findIngredient(l.name); if (m) l.ref = m.id; } if (l.qty === '' || Number.isNaN(l.qty)) l.qty = null; }
    draft.steps = draft.steps.filter((s) => s.text.trim());
    const ids = new Set(draft.steps.map((s) => s.id));
    for (const s of draft.steps) { s.after = (s.after || []).filter((a) => ids.has(a)); if (!s.ahead) delete s.ahead; }
    draft.diet = dietOf(draft, store.lookup);
    draft.ethnicity = [...new Set(draft.ethnicity.map((e) => e.toLowerCase()))];
    if (sug?.problem()) { toast(sug.problem(), 'error'); return; }
    const merged = isNew ? draft : { ...store.get(draft.id), ...draft };
    if (!draft.suggest) delete merged.suggest; // unchecked: withdraw the suggestion
    const saved = await store.save(merged);
    toast('Saved', 'good');
    navigate(`/recipe/${saved.id}`);
  };

  const ethInput = h('input', { type: 'text', placeholder: 'add another…', onchange: (e) => { const v = e.target.value.trim().toLowerCase(); if (v && !draft.ethnicity.includes(v)) { draft.ethnicity.push(v); drawEth(); } e.target.value = ''; } });
  const ethBox = h('div');
  const drawEth = () => { clear(ethBox); ethBox.append(chips([...new Set([...ETHNICITIES, ...draft.ethnicity])], { selected: draft.ethnicity, onToggle: (v) => { draft.ethnicity = v; } }), ethInput); };

  drawIngredients(); drawSteps(); drawEq(); drawEth();
  const tagWidget = tagChips(draft, { editable: true });
  const sug = suggestField(draft, { type: 'recipe', getName: () => draft.name });
  return h('form', { onsubmit: (e) => { e.preventDefault(); saveIt(); } },
    pageHeader(isNew ? 'New recipe' : 'Edit recipe', btn('Cancel', () => navigate(isNew ? '/recipes' : `/recipe/${draft.id}`)), btn('Save', saveIt, 'primary')),
    h('div', { class: 'card' },
      field('Name', h('input', { type: 'text', class: 'wide', value: draft.name, required: true, oninput: (e) => { draft.name = e.target.value; sug?.nameChanged(); } })),
      field('Description', h('textarea', { rows: 2, value: draft.description || '', oninput: (e) => { draft.description = e.target.value; } })),
      h('div', { class: 'inline-fields' },
        field('Portions', h('input', { type: 'number', min: 1, value: draft.portions, onchange: (e) => { draft.portions = Math.max(1, +e.target.value || 1); } })),
        field('Course', select(COURSES, draft.course, (v) => { draft.course = v; })),
        field('Difficulty (1 easy – 5 hard)', select([1, 2, 3, 4, 5].map(String), String(draft.difficulty || 2), (v) => { draft.difficulty = +v; }))),
      field('Ethnicity / cuisine', ethBox),
      field('Style (comma separated)', h('input', { type: 'text', class: 'wide', value: (draft.style || []).join(', '), onchange: (e) => { draft.style = e.target.value.split(',').map((x) => x.trim()).filter(Boolean); } })),
      field('Source URL', h('input', { type: 'url', class: 'wide', value: draft.origin?.url || '', placeholder: 'https://…', onchange: (e) => { draft.origin = { ...(draft.origin || {}), url: e.target.value.trim() || undefined }; } })),
      field('Tags', tagWidget)),
    sug?.node,
    h('div', { class: 'card' }, h('h2', 'Ingredients'),
      h('datalist', { id: 'ing-names' }, store.all('ingredient').map((i) => h('option', { value: i.name }))),
      ingBox, h('div', { class: 'row' }, btn('+ Ingredient', () => { draft.ingredients.push({ name: '', qty: null, unit: 'g' }); drawIngredients(); }),
        btn('Add pasted lines', () => {
          for (const line of pasteIng.value.split('\n').map((x) => x.trim()).filter(Boolean)) {
            const p = parseIngredientLine(line);
            const m = findIngredient(p.name);
            draft.ingredients = draft.ingredients.filter((l) => l.name || l.ref);
            draft.ingredients.push({ name: m?.name || p.name, ref: m?.id, qty: p.qty, unit: p.unit || 'each', note: p.note });
          }
          pasteIng.value = ''; drawIngredients();
        })), pasteIng),
    h('div', { class: 'card' }, h('h2', 'Equipment'), eqBox),
    h('div', { class: 'card' }, h('h2', 'Method'), stepBox,
      h('div', { class: 'row' }, btn('+ Step', () => { const n = Math.max(0, ...draft.steps.map((s) => +s.id.slice(1) || 0)) + 1; draft.steps.push({ id: `s${n}`, text: '', active: 5, wait: 0, after: draft.steps.length ? [draft.steps.at(-1).id] : [] }); drawSteps(); }),
        btn('Add pasted steps', () => {
          for (const t of pasteSteps.value.split('\n').map((x) => x.replace(/^\s*\d+[.)]\s*/, '').trim()).filter(Boolean)) {
            const n = Math.max(0, ...draft.steps.map((s) => +s.id.slice(1) || 0)) + 1;
            draft.steps = draft.steps.filter((s) => s.text.trim());
            draft.steps.push({ id: `s${n}`, text: t, active: 5, wait: 0, after: draft.steps.length ? [draft.steps.at(-1).id] : [] });
          }
          pasteSteps.value = ''; drawSteps();
        })), pasteSteps),
    h('div', { class: 'row' }, btn('Save recipe', saveIt, 'primary'), btn('Cancel', () => navigate(isNew ? '/recipes' : `/recipe/${draft.id}`))));
}

function parseQtyLoose(s) {
  s = String(s).trim();
  if (!s) return null;
  let total = 0;
  for (const p of s.split(/\s+/)) {
    const m = p.match(/^(\d+)\/(\d+)$/);
    if (m) total += +m[1] / +m[2];
    else if (!isNaN(+p)) total += +p;
    else return null;
  }
  return total;
}
