// An ingredient's page: picture, facts, and the recipes that use it.
import * as store from '../store.js';
import { h } from '../util.js';
import { AISLE_LABEL, DIET_LABEL, NUTRIENTS, SPECTRUM, ANIMAL_LEVEL } from '../model.js';
import { fmtNum } from '../units.js';
import { badge, dietBadge, empty, field, link, section, tagChips } from './common.js';
import { icon } from './icon.js';
import { pictureControls, recipeCard } from './recipes.js';

export async function ingredientView(ctx, id) {
  const ing = store.get(id);
  if (!ing || ing.type !== 'ingredient') return empty('Ingredient not found.', link('/recipes', 'Recipes'));
  ctx.live();
  const users = store.all('recipe').filter((r) => (r.ingredients || []).some((l) => l.ref === id));
  const n = ing.nutrition;
  const wiki = ing.wiki ? `https://en.wikipedia.org/wiki/${encodeURIComponent(ing.wiki).replace(/%25/g, '%')}` : null;
  const level = SPECTRUM[ANIMAL_LEVEL[ing.animal || 'none'] ?? 0];
  // prices live in the kitchen inventory (so catalog ingredients can have one too); stored per kg, shown per lb or kg
  const lb = store.settings().units === 'us';
  const perUnit = lb ? 0.45359237 : 1;
  const perKg = store.inventory().prices?.[id];
  const price = h('input', { type: 'number', min: 0, step: '0.01', value: perKg > 0 ? Math.round(perKg * perUnit * 100) / 100 : '', placeholder: 'unknown', style: { width: '8rem' }, 'aria-label': `price per ${lb ? 'lb' : 'kg'}`,
    onchange: (e) => store.updateInventory((x) => {
      const v = parseFloat(e.target.value);
      x.prices = { ...(x.prices || {}) };
      if (v > 0) x.prices[id] = v / perUnit; else delete x.prices[id];
    }) });
  return h('div',
    h('p', link('/recipes', '← Recipes')),
    h('div', { class: 'hero' },
      h('div', { class: 'hero-art' }, icon(ing, { size: 112 }), pictureControls(ing, () => ctx.rerender())),
      h('div', { class: 'grow' }, h('h1', ing.name),
        h('div', { class: 'row' }, badge(AISLE_LABEL[ing.aisle] || ing.aisle), dietBadge(level), ...(ing.allergens || []).map((a) => badge(a, 'warn')), ing.staple ? badge('pantry staple') : null),
        tagChips(ing, store.isOwn(ing) ? { editable: true, onChange: async (tags) => { await store.save({ ...store.get(id), tags }); } } : { overlay: true }),
        ing.desc && h('p', ing.desc), ing.uses && h('p', h('b', 'Used for: '), ing.uses),
        wiki ? h('p', h('a', { href: wiki, target: '_blank', rel: 'noopener noreferrer' }, 'Wikipedia article')) : null)),
    n ? section('Nutrition per 100 g (typical)', h('table', { class: 'nutr' }, h('tbody', NUTRIENTS.map(([k, label, unit]) => h('tr', h('td', label), h('td', { class: 'n' }, `${fmtNum(n[k] ?? 0, { fractions: false })} ${unit}`)))))) : null,
    section('Your price', h('div', { class: 'row' }, field(`Price per ${lb ? 'lb' : 'kg'}`, price), h('small', { class: 'muted' }, 'Optional. Used to estimate the cost of recipes for sorting and constraints.'))),
    ing.each || ing.units ? section('Measures', h('p', { class: 'meta' }, [ing.each ? `1 each ≈ ${ing.each} g` : '', ...Object.entries(ing.units || {}).map(([u, g]) => `1 ${u} ≈ ${g} g`), ing.density ? `density ${ing.density} g/ml` : ''].filter(Boolean).join(' · '))) : null,
    section(`Recipes using it (${users.length})`, users.length ? h('div', { class: 'grid' }, users.map((r) => recipeCard(r))) : h('p', { class: 'muted' }, 'None of your recipes use it yet.')));
}
