// Sort orderings for recipe listings.  Pure functions.
//
// Every ordering has a natural direction (the one you usually want first) and can be reversed.  Recipes with no value for
// the chosen measure (never rated, too little nutrition data, no prices ...) always go last, whichever way it is reversed.
import { NUTRIENTS } from './model.js';
import { metricsOf } from './constraints.js';

const fmt1 = (v) => String(Math.round(v * 10) / 10);

function daysAgo(d) {
  if (d === Infinity) return 'never made';
  if (d < 1) return 'made today';
  const n = Math.round(d);
  return `made ${n} day${n === 1 ? '' : 's'} ago`;
}

/** When an item was added to feed-me (ISO text), or null when unknown.  Older items fall back to their last edit; built-in recipes, to when they were copied in. */
export const addedOf = (r) => r.created || (r.catalog ? null : r.updated) || null;

function addedAgo(t) {
  const d = (Date.now() - t) / 86400000;
  if (d < 1) return 'added today';
  const n = Math.round(d);
  return `added ${n} day${n === 1 ? '' : 's'} ago`;
}

/** key -> {label, dir: natural direction, get(metrics, recipe) -> value or null, show(value) -> text for the card}. */
export const SORTS = {
  name: { label: 'Name', dir: 'asc', get: (m, r) => String(r.name || '').toLowerCase(), show: () => '' },
  days_since: { label: 'Time since last made', dir: 'desc', get: (m) => m.days_since, show: daysAgo },
  added: { label: 'Time added', dir: 'desc', get: (m, r) => { const t = Date.parse(addedOf(r)); return isNaN(t) ? null : t; }, show: addedAgo },
  times_made: { label: 'Times made', dir: 'desc', get: (m) => m.times_made, show: (v) => (v ? `made ${v}×` : 'never made') },
  rating: { label: 'Rating', dir: 'desc', get: (m) => m.rating, show: (v) => `rated ${fmt1(v)} ★` },
  cost: { label: 'Cost per portion', dir: 'asc', get: (m) => m.cost, show: (v) => `≈ ${v.toFixed(2)} per portion` },
  kcal: { label: 'Calories', dir: 'asc', get: (m) => m.kcal, show: (v) => `${Math.round(v)} kcal`, group: 'Nutrition' },
  ...Object.fromEntries(NUTRIENTS.filter(([k]) => k !== 'kcal').map(([k, label, unit]) => [`n_${k}`,
    { label: `${label} per portion`, dir: 'asc', get: (m) => m[`n_${k}`], show: (v) => `${fmt1(v)} ${unit} ${label.toLowerCase()}`, group: 'Nutrition' }])),
};

const missing = (v) => v == null || (typeof v === 'number' && isNaN(v));

/**
 * Order ``recipes`` by ``key``; ``reverse`` flips the natural direction.  Returns [{r, note}] where ``note`` says what the
 * recipe scored (for showing on its card).  An unknown key keeps the given order.
 */
export function sortRecipes(recipes, key, { reverse = false, ctx } = {}) {
  const s = SORTS[key];
  if (!s) return recipes.map((r) => ({ r, note: '' }));
  const desc = (s.dir === 'desc') !== !!reverse;
  const rows = recipes.map((r) => {
    const v = s.get(metricsOf(r, ctx), r);
    return { r, v, note: missing(v) ? '' : s.show(v) };
  });
  const byName = (a, b) => String(a.r.name || '').localeCompare(String(b.r.name || ''));
  rows.sort((a, b) => {
    if (missing(a.v) || missing(b.v)) return (missing(a.v) ? 1 : 0) - (missing(b.v) ? 1 : 0) || byName(a, b);
    const c = typeof a.v === 'string' ? a.v.localeCompare(b.v) : a.v < b.v ? -1 : a.v > b.v ? 1 : 0;
    return (desc ? -c : c) || byName(a, b);
  });
  return rows.map(({ r, note }) => ({ r, note }));
}
