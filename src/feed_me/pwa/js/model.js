// Entity vocabulary and derived data (diet, nutrition, timing).  Pure functions.
import { toGrams, normUnit } from './units.js';
import { uniq } from './util.js';

export const TYPES = [
  'equipment', 'ingredient', 'recipe', 'meal', 'batch', 'shopping_list', 'prep_timeline',
  'constraint', 'tag', 'tagging', 'note', 'rating', 'instance', 'inventory', 'settings', 'folder',
];

// The Plant-to-Animal Dietary Spectrum, most plant-based first.
export const SPECTRUM = ['vegan', 'vegetarian', 'pescatarian', 'chicken', 'pork', 'beef'];
export const ANIMAL_LEVEL = { none: 0, honey: 1, dairy: 1, egg: 1, fish: 2, shellfish: 2, poultry: 3, pork: 4, beef: 5, lamb: 5, red: 5 };
export const DIET_LABEL = {
  vegan: 'Vegan', vegetarian: 'Vegetarian', pescatarian: 'Pescatarian (fish)', chicken: 'Chicken / poultry',
  pork: 'Pork', beef: 'Beef / red meat',
};

export const COURSES = ['breakfast', 'snack', 'appetizer', 'soup', 'salad', 'side', 'main', 'dessert', 'drink'];
export const ETHNICITIES = ['japanese', 'american', 'mediterranean', 'greek', 'indian', 'mexican', 'fusion', 'italian', 'chinese', 'thai', 'french', 'korean', 'middle-eastern'];
export const OCCASIONS = ['everyday', 'dinner', 'thanksgiving', 'birthday', 'new-year', 'party', 'picnic', 'lunch-prep'];
export const MEAL_TYPES = ['snack', 'appetizer', 'breakfast', 'lunch', 'dinner', 'dessert', 'feast'];

// Store layout order, front to back.
export const AISLES = [
  ['produce', 'Produce'], ['bakery', 'Bakery'], ['meat', 'Meat'], ['seafood', 'Seafood'], ['dairy', 'Dairy & eggs'],
  ['refrigerated', 'Refrigerated'], ['frozen', 'Frozen'], ['grains', 'Rice, grains & dried beans'],
  ['canned', 'Canned & jarred'], ['baking', 'Baking & sweeteners'], ['condiments', 'Oils & condiments'],
  ['international', 'International'], ['spices', 'Spices & seasonings'], ['snacks', 'Nuts & snacks'],
  ['beverages', 'Beverages'], ['other', 'Other'], ['equipment', 'Equipment'], ['staples', 'Pantry staples (check you have them)'],
];
export const AISLE_LABEL = Object.fromEntries(AISLES);

export const NUTRIENTS = [
  ['kcal', 'Calories', 'kcal', 2000], ['protein', 'Protein', 'g', 50], ['carb', 'Carbohydrate', 'g', 275],
  ['fat', 'Fat', 'g', 78], ['satfat', 'Saturated fat', 'g', 20], ['fiber', 'Fiber', 'g', 28], ['sugar', 'Sugars', 'g', 50],
  ['sodium', 'Sodium', 'mg', 2300], ['chol', 'Cholesterol', 'mg', 300], ['calcium', 'Calcium', 'mg', 1300],
  ['iron', 'Iron', 'mg', 18], ['potassium', 'Potassium', 'mg', 4700], ['vitc', 'Vitamin C', 'mg', 90], ['vita', 'Vitamin A', 'µg', 900],
];

export const RATING_DIMS = [
  ['ease', 'Ease of prep'], ['enjoyment', 'Enjoyment'], ['taste', 'Flavor'], ['repeat', 'Would make again'],
];

export const TAGS_TYPES = new Set(['recipe', 'meal', 'batch', 'ingredient', 'equipment', 'shopping_list', 'prep_timeline', 'tag', 'constraint']);

export const TYPE_LABEL = {
  recipe: 'Recipe', meal: 'Meal', batch: 'Batch plan', shopping_list: 'Shopping list', prep_timeline: 'Prep timeline',
  ingredient: 'Ingredient', equipment: 'Equipment', tag: 'Tag', tagging: 'Tags', constraint: 'Constraint', note: 'Note', rating: 'Rating',
  instance: 'Run', inventory: 'Kitchen', settings: 'Settings', folder: 'Folder',
};

export function isSet(e) {
  return e?.type === 'meal' || e?.type === 'batch';
}

// --- diet / allergens ---------------------------------------------------------
export function ingredientOf(line, lookup) {
  return (line.ref && lookup(line.ref)) || null;
}

export function dietLevel(recipe, lookup) {
  let level = 0;
  for (const line of recipe.ingredients || []) {
    const ing = ingredientOf(line, lookup);
    level = Math.max(level, ANIMAL_LEVEL[ing?.animal ?? 'none'] ?? 0);
  }
  return level;
}

/** Tightest diet this recipe satisfies; it also satisfies every less plant-based one. */
export function dietOf(recipe, lookup) {
  return SPECTRUM[dietLevel(recipe, lookup)];
}

export function dietsApplicable(recipe, lookup) {
  return SPECTRUM.slice(dietLevel(recipe, lookup));
}

export function allergensOf(recipe, lookup) {
  const out = [];
  for (const line of recipe.ingredients || []) {
    const ing = ingredientOf(line, lookup);
    if (ing?.allergens) out.push(...ing.allergens);
  }
  return uniq(out).sort();
}

// --- scaling --------------------------------------------------------------------
export const portionsOf = (e) => e?.portions || 1;
export const scaleOf = (recipe, portions) => (portions || portionsOf(recipe)) / portionsOf(recipe);

// --- step graph and timing --------------------------------------------------------
/** Steps in dependency order, each with `earliest` (min since start) from the critical path. */
export function stepSchedule(recipe, dur = (s) => (s.active || 0) + (s.wait || 0)) {
  const steps = recipe.steps || [];
  const byId = new Map(steps.map((s) => [s.id, s]));
  const memo = new Map();
  const finish = (s, stack = new Set()) => {
    if (memo.has(s.id)) return memo.get(s.id);
    if (stack.has(s.id)) return 0;
    stack.add(s.id);
    const start = Math.max(0, ...(s.after || []).map((a) => (byId.get(a) ? finish(byId.get(a), stack) : 0)));
    stack.delete(s.id);
    const end = start + dur(s);
    memo.set(s.id, end);
    return end;
  };
  return steps.map((s) => ({ step: s, end: finish(s), start: finish(s) - dur(s) }));
}

export function recipeTimes(recipe, dur) {
  const steps = recipe.steps || [];
  const active = steps.reduce((t, s) => t + (s.active || 0), 0);
  const wait = steps.reduce((t, s) => t + (s.wait || 0), 0);
  const span = Math.max(0, ...stepSchedule(recipe, dur).map((x) => x.end));
  return { active, wait, span };
}

/** Step ids that can be done ahead of time: the ancestors of any step flagged `ahead` (plus itself). */
export function aheadSet(recipe) {
  const byId = new Map((recipe.steps || []).map((s) => [s.id, s]));
  const out = new Set();
  const visit = (id) => {
    if (out.has(id) || !byId.has(id)) return;
    out.add(id);
    (byId.get(id).after || []).forEach(visit);
  };
  (recipe.steps || []).filter((s) => s.ahead).forEach((s) => visit(s.id));
  return out;
}

export function equipmentRefs(recipe) {
  const refs = [];
  for (const e of recipe.equipment || []) refs.push(e.ref || e.name);
  for (const s of recipe.steps || []) for (const e of s.equipment || []) refs.push(e);
  return uniq(refs.filter(Boolean));
}

// --- nutrition ----------------------------------------------------------------------
/** Nutrition for a recipe at ``portions``: totals, per portion, and how much of it we could compute. */
export function nutritionOf(recipe, lookup, portions) {
  const scale = scaleOf(recipe, portions);
  const total = Object.fromEntries(NUTRIENTS.map(([k]) => [k, 0]));
  let counted = 0;
  let lines = 0;
  for (const line of recipe.ingredients || []) {
    const ing = ingredientOf(line, lookup);
    if (ing?.free) continue;
    lines++;
    const g = ing ? toGrams(ing, (line.qty ?? 0) * scale, line.unit) : null;
    if (g == null || !ing.nutrition) continue;
    counted++;
    for (const [k] of NUTRIENTS) total[k] += ((ing.nutrition[k] || 0) * g) / 100;
  }
  const n = portions || portionsOf(recipe);
  const per = Object.fromEntries(Object.entries(total).map(([k, v]) => [k, v / n]));
  return { total, per, coverage: lines ? counted / lines : 1, portions: n };
}

// --- cost -----------------------------------------------------------------------------------------
/**
 * Estimated cost per portion from ``prices`` (ingredient id -> price per kg, entered by the user).  Pantry staples and free
 * ingredients are ignored; ``coverage`` is the share of the remaining lines we could price.
 */
export function costOf(recipe, lookup, prices, portions) {
  const scale = scaleOf(recipe, portions);
  let total = 0;
  let priced = 0;
  let lines = 0;
  for (const line of recipe.ingredients || []) {
    const ing = ingredientOf(line, lookup);
    if (ing?.free || ing?.staple) continue;
    lines++;
    const perKg = line.ref ? prices?.[line.ref] : null;
    const g = ing && perKg > 0 ? toGrams(ing, (line.qty ?? 0) * scale, line.unit) : null;
    if (g == null) continue;
    priced++;
    total += (g / 1000) * perKg;
  }
  const n = portions || portionsOf(recipe);
  return { total, per: total / n, coverage: lines ? priced / lines : 0, portions: n };
}

// --- ratings -----------------------------------------------------------------------------
/** Average each rating dimension for ``targetId`` across rating entities (any author). */
export function ratingSummary(ratings, targetId) {
  const mine = ratings.filter((r) => r.target === targetId && !r.deleted);
  const out = { n: mine.length, dims: {}, raters: uniq(mine.map((r) => r.owner)) };
  for (const [k] of RATING_DIMS) {
    const vals = mine.map((r) => r.scores?.[k]).filter((v) => typeof v === 'number');
    out.dims[k] = vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : null;
  }
  return out;
}

// --- entities ------------------------------------------------------------------------------
export function entityName(e) {
  if (!e) return '(missing)';
  return e.name || e.title || (e.type === 'note' ? (e.text || 'note').slice(0, 40) : `(${e.type})`);
}

export const isCatalog = (e) => !!e?.catalog;

/** Where did this entity come from, for display. */
export function provenance(e, me) {
  if (e.catalog) return 'feed-me catalog';
  if (e.owner && e.owner !== me) return `shared by ${e.owner}`;
  if (e.origin?.url) return e.origin.url;
  if (e.origin?.via) return `imported (${e.origin.via})`;
  if (e.derived_from) return 'forked';
  return 'yours';
}

export function normalizeIngredientName(s) {
  return String(s || '').toLowerCase().replace(/[^a-z\s]/g, ' ').replace(/\s+/g, ' ').trim();
}

export { normUnit };
