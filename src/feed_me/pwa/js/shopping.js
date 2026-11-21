// Shopping list generation.  Pure functions.
import { AISLES, equipmentRefs, isSet, normalizeIngredientName, scaleOf } from './model.js';
import { dimOf, normUnit, toGrams } from './units.js';

const AISLE_ORDER = Object.fromEntries(AISLES.map(([k], i) => [k, i]));

/**
 * Flatten recipes, meals and batches into [{recipe, portions}].
 * ``mult`` scales every recipe; a set's ``servings`` map overrides a member's base portions.
 */
export function expandPlan(ids, lookup, mult = 1, seen = new Set()) {
  const out = [];
  for (const id of ids) {
    const e = lookup(id);
    if (!e || e.deleted) continue;
    if (e.type === 'recipe') out.push({ recipe: e, portions: (e.portions || 1) * mult });
    else if (isSet(e)) {
      if (seen.has(id)) continue;
      const next = new Set(seen).add(id);
      for (const m of e.members || []) {
        const mid = typeof m === 'string' ? m : m.ref;
        const sub = lookup(mid);
        if (!sub) continue;
        if (sub.type === 'recipe') {
          const base = e.servings?.[mid] ?? sub.portions ?? 1;
          out.push({ recipe: sub, portions: base * mult });
        } else out.push(...expandPlan([mid], lookup, mult, next));
      }
    }
  }
  return out;
}

const keyOf = (line) => (line.ref ? `r:${line.ref}` : `n:${normalizeIngredientName(line.name)}`);

function ceilCount(x, each) {
  if (each >= 500) return Math.ceil(x * 2 - 0.05) / 2;
  return Math.max(1, Math.ceil(x - 0.05));
}

/** Aggregate the ingredient lines of a plan into shopping items. */
export function buildItems(plan, { lookup, equipmentOwned = [], includeEquipment = true } = {}) {
  const groups = new Map();
  for (const { recipe, portions } of plan) {
    const scale = scaleOf(recipe, portions);
    for (const line of recipe.ingredients || []) {
      const ing = line.ref ? lookup(line.ref) : null;
      if (ing?.free) continue;
      const key = keyOf(line);
      let g = groups.get(key);
      if (!g) {
        g = { key, ref: line.ref || null, ing, name: ing?.name || line.name, massG: 0, volG: 0, countG: 0, countUnits: {}, loose: {}, uses: [] };
        groups.set(key, g);
      }
      const qty = line.qty == null ? null : line.qty * scale;
      const unit = normUnit(line.unit);
      g.uses.push({ recipe: recipe.id, name: recipe.name, qty, unit, optional: !!line.optional });
      if (qty == null) {
        g.loose.any = true;
        continue;
      }
      const dim = dimOf(unit);
      const grams = toGrams(ing, qty, unit);
      if (grams == null) {
        // no way to convert: tally per (dimension, unit)
        g.loose[unit] = (g.loose[unit] || 0) + qty;
        continue;
      }
      if (dim === 'mass') g.massG += grams;
      else if (dim === 'vol') g.volG += grams;
      else {
        g.countG += grams;
        g.countUnits[unit] = (g.countUnits[unit] || 0) + grams;
      }
    }
  }

  const items = [];
  for (const g of groups.values()) {
    const ing = g.ing;
    const aisle0 = ing?.aisle || 'other';
    const base = { ref: g.ref, name: g.name, aisle: ing?.staple ? 'staples' : aisle0, aisle0, kind: 'ingredient', uses: g.uses, staple: !!ing?.staple };
    const total = g.massG + g.volG + g.countG;
    if (total > 0) {
      const dominantCount = Object.entries(g.countUnits).sort((a, b) => b[1] - a[1])[0]?.[0];
      let item;
      if (dominantCount && g.countG >= total * 0.5) {
        const per = dominantCount === 'each' ? ing.each : ing.units?.[dominantCount];
        item = { qty: ceilCount(total / per, per), unit: dominantCount, alt: `≈ ${Math.round(total)} g` };
      } else if (g.volG >= g.massG) {
        const density = ing?.density ?? 1;
        item = { qty: total / density, unit: 'ml', alt: ing?.density ? `≈ ${Math.round(total)} g` : '' };
      } else {
        item = { qty: total, unit: 'g', alt: '' };
      }
      items.push({ ...base, ...item, id: `i:${g.key}` });
    }
    for (const [unit, qty] of Object.entries(g.loose)) {
      if (unit === 'any') {
        if (!total && !Object.keys(g.loose).some((u) => u !== 'any')) items.push({ ...base, qty: null, unit: '', alt: '', id: `i:${g.key}` });
        continue;
      }
      items.push({ ...base, qty, unit, alt: '', id: `i:${g.key}:${unit}` });
    }
  }

  if (includeEquipment) {
    const owned = new Set(equipmentOwned);
    const seen = new Map();
    for (const { recipe } of plan) {
      for (const ref of equipmentRefs(recipe)) {
        if (owned.has(ref)) continue;
        const eq = lookup(ref);
        if (!seen.has(ref)) seen.set(ref, { id: `e:${ref}`, ref, name: eq?.name || ref, aisle: 'equipment', aisle0: 'equipment', kind: 'equipment', qty: null, unit: '', alt: '', uses: [] });
        seen.get(ref).uses.push({ recipe: recipe.id, name: recipe.name });
      }
    }
    items.push(...seen.values());
  }
  return sortItems(items);
}

export function sortItems(items) {
  return [...items].sort((a, b) => (AISLE_ORDER[a.aisle] ?? 99) - (AISLE_ORDER[b.aisle] ?? 99) || a.name.localeCompare(b.name));
}

/** Group items by aisle in store order: [[aisleKey, label, items]]. */
export function groupByAisle(items) {
  const groups = new Map();
  for (const it of sortItems(items.filter((i) => !i.deleted))) {
    if (!groups.has(it.aisle)) groups.set(it.aisle, []);
    groups.get(it.aisle).push(it);
  }
  const label = Object.fromEntries(AISLES);
  return [...groups].map(([k, v]) => [k, label[k] || k, v]);
}

/** Merge freshly generated items into an existing list, preserving user edits where ids match. */
export function mergeGenerated(existing, generated) {
  const have = new Map(existing.map((i) => [i.id, i]));
  const out = existing.slice();
  for (const g of generated) if (!have.has(g.id)) out.push(g);
  return out;
}
