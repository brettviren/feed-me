// Constraint-based selection of recipes and meals.  Pure functions.
//
// A constraint is {clauses: [{field, op, value}], slots: [{course, count}]}.
// Clauses are hard filters over recipe metrics; solve() then picks, for each
// slot, recipes that score well together (ratings, ease, what's on hand,
// novelty, ethnic variety, shared ingredients).
import { NUTRIENTS, SPECTRUM, costOf, dietLevel, equipmentRefs, nutritionOf, ratingSummary, recipeTimes, allergensOf } from './model.js';
import { rng } from './util.js';

export const FIELDS = {
  diet: { label: 'Diet (at most as animal-based as)', kind: 'diet', ops: ['lte', 'eq', 'gte'] },
  ethnicity: { label: 'Ethnicity', kind: 'list', ops: ['in', 'nin'] },
  course: { label: 'Course', kind: 'list', ops: ['in', 'nin'] },
  style: { label: 'Style', kind: 'list', ops: ['has', 'hasnot'] },
  time_total: { label: 'Total time (min)', kind: 'num', ops: ['lte', 'gte'] },
  time_active: { label: 'Hands-on time (min)', kind: 'num', ops: ['lte', 'gte'] },
  kcal: { label: 'Calories per portion', kind: 'num', ops: ['lte', 'gte'] },
  difficulty: { label: 'Difficulty (1 easy - 5 hard)', kind: 'num', ops: ['lte', 'gte'] },
  rating: { label: 'Average enjoyment (1-5)', kind: 'num', ops: ['gte', 'lte'] },
  days_since: { label: 'Days since last prepared', kind: 'num', ops: ['gte', 'lte'] },
  on_hand: { label: 'Share of ingredients on hand (0-1)', kind: 'num', ops: ['gte'] },
  equipment: { label: 'Equipment', kind: 'equipment', ops: ['owned', 'needs', 'avoids'] },
  allergen: { label: 'Allergens', kind: 'list', ops: ['hasnot', 'has'] },
  ingredient: { label: 'Ingredient', kind: 'text', ops: ['has', 'hasnot'] },
  tag: { label: 'Tag', kind: 'text', ops: ['has', 'hasnot'] },
  times_made: { label: 'Times prepared', kind: 'num', ops: ['gte', 'lte'] },
  cost: { label: 'Estimated cost per portion (from your ingredient prices)', kind: 'num', ops: ['lte', 'gte'] },
};

// Nutrition per portion, both as absolute amounts (n_chol: mg of cholesterol) and as a percent of the daily value (dv_chol).
// Calories already have the plain `kcal` field, so only their percent form is added.
for (const [k, label, unit] of NUTRIENTS) {
  if (k !== 'kcal') FIELDS[`n_${k}`] = { label: `${label} per portion (${unit})`, kind: 'num', ops: ['lte', 'gte'], group: 'Nutrition' };
}
for (const [k, label] of NUTRIENTS) FIELDS[`dv_${k}`] = { label: `${label} per portion (% daily value)`, kind: 'num', ops: ['lte', 'gte'], group: 'Nutrition' };

export const OP_LABEL = {
  lte: '≤', gte: '≥', eq: '=', in: 'is one of', nin: 'is none of', has: 'includes', hasnot: 'excludes',
  owned: 'all owned', needs: 'needs', avoids: 'avoids',
};

/** Everything a clause may ask about one recipe. ctx: {lookup, haveRefs:Set, equipOwned:Set, ratings, instances, now, tagName} */
export function metricsOf(recipe, ctx) {
  const lookup = ctx.lookup;
  const times = recipeTimes(recipe);
  const nutr = nutritionOf(recipe, lookup, recipe.portions);
  const lines = (recipe.ingredients || []).filter((l) => !(l.ref && lookup(l.ref)?.free) && !(l.ref && lookup(l.ref)?.staple));
  const have = lines.filter((l) => l.ref && ctx.haveRefs?.has(l.ref)).length;
  const prepared = (ctx.instances || [])
    .filter((i) => !i.deleted && i.kind === 'prep' && i.finished && (i.recipes || []).includes(recipe.id))
    .map((i) => new Date(i.finished).getTime());
  const last = prepared.length ? Math.max(...prepared) : null;
  const rs = ratingSummary(ctx.ratings || [], recipe.id);
  const nutrients = {};
  for (const [k, , , daily] of NUTRIENTS) {
    const v = nutr.coverage > 0.5 ? nutr.per[k] : null; // unknown when too few ingredients have data
    if (k !== 'kcal') nutrients[`n_${k}`] = v;
    nutrients[`dv_${k}`] = v == null ? null : (v / daily) * 100;
  }
  const cost = ctx.prices ? costOf(recipe, lookup, ctx.prices) : null;
  return {
    ...nutrients,
    times_made: prepared.length,
    cost: cost && cost.coverage > 0.5 ? cost.per : null,
    diet: dietLevel(recipe, lookup),
    ethnicity: (recipe.ethnicity || []).map((x) => x.toLowerCase()),
    course: recipe.course || '',
    style: (recipe.style || []).map((x) => x.toLowerCase()),
    time_total: times.span,
    time_active: times.active,
    kcal: nutr.coverage > 0.5 ? nutr.per.kcal : null,
    difficulty: recipe.difficulty ?? null,
    rating: rs.dims.enjoyment,
    days_since: last == null ? Infinity : (ctx.now - last) / 86400000,
    on_hand: lines.length ? have / lines.length : 0,
    equipment: equipmentRefs(recipe),
    allergen: allergensOf(recipe, lookup),
    ingredient: (recipe.ingredients || []).map((l) => `${l.ref || ''} ${(l.ref && lookup(l.ref)?.name) || l.name || ''}`.toLowerCase()),
    tag: (ctx.tagsOf ? ctx.tagsOf(recipe) : recipe.tags || []).map((t) => `${t} ${(ctx.tagName?.(t) || '').toLowerCase()}`),
    rated: rs.n > 0,
  };
}

const num = (v) => (typeof v === 'number' ? v : parseFloat(v));

/** Does a recipe's metrics satisfy one clause?  Unknown values pass (they can't be shown to fail). */
export function evalClause(c, m, ctx = {}) {
  const v = m[c.field];
  const val = c.value;
  switch (c.field) {
    case 'diet': {
      const lim = typeof val === 'number' ? val : SPECTRUM.indexOf(val);
      return c.op === 'lte' ? v <= lim : c.op === 'gte' ? v >= lim : v === lim;
    }
    case 'ethnicity': case 'course': {
      const want = (Array.isArray(val) ? val : [val]).map((x) => String(x).toLowerCase());
      const mine = Array.isArray(v) ? v : [v];
      const hit = mine.some((x) => want.includes(x));
      return c.op === 'nin' ? !hit : hit;
    }
    case 'style': case 'allergen': {
      const want = (Array.isArray(val) ? val : [val]).map((x) => String(x).toLowerCase());
      const hit = want.some((w) => v.some((x) => String(x).toLowerCase() === w));
      return c.op === 'hasnot' ? !hit : hit;
    }
    case 'ingredient': case 'tag': {
      const w = String(val).toLowerCase();
      const hit = v.some((x) => x.includes(w));
      return c.op === 'hasnot' ? !hit : hit;
    }
    case 'equipment': {
      if (c.op === 'owned') return !ctx.equipOwned || ctx.equipOwned.size === 0 || v.every((r) => ctx.equipOwned.has(r));
      const hit = v.includes(val);
      return c.op === 'avoids' ? !hit : hit;
    }
    default: {
      if (v == null || (typeof v === 'number' && isNaN(v))) return true;
      const x = num(val);
      if (isNaN(x)) return true;
      return c.op === 'lte' ? v <= x : c.op === 'gte' ? v >= x : v === x;
    }
  }
}

export function passes(clauses, recipe, ctx) {
  const m = metricsOf(recipe, ctx);
  return (clauses || []).every((c) => evalClause(c, m, ctx));
}

export function filterRecipes(clauses, recipes, ctx) {
  return recipes.filter((r) => passes(clauses, r, ctx));
}

function recipeScore(m, jitter) {
  const rating = m.rating ?? 3;
  const ease = m.difficulty != null ? 5 - m.difficulty : 2;
  const novelty = m.days_since === Infinity ? 0.5 : Math.min(m.days_since, 30) / 30 * 0.8;
  return rating * 0.6 + ease * 0.2 + m.on_hand * 1.5 + novelty + jitter;
}

/**
 * Pick sets of recipes that fill the constraint's slots.  Returns up to ``n``
 * distinct suggestions: [{ids, score, picks:[{slot, id}]}], best first.
 */
export function solve(constraint, recipes, ctx, { n = 5, seed = 1, iterations = 300 } = {}) {
  const slots = (constraint.slots?.length ? constraint.slots : [{ course: 'main', count: 1 }]);
  const pool = filterRecipes(constraint.clauses, recipes, ctx);
  const metrics = new Map(pool.map((r) => [r.id, metricsOf(r, ctx)]));
  const refs = new Map(pool.map((r) => [r.id, new Set((r.ingredients || []).map((l) => l.ref).filter(Boolean))]));
  const cand = slots.map((s) => pool.filter((r) => !s.course || s.course === 'any' || r.course === s.course || (s.course === 'main' && r.course === 'main')));
  if (cand.some((c, i) => c.length < (slots[i].count || 1))) {
    return { suggestions: [], missing: slots.filter((s, i) => cand[i].length < (s.count || 1)), pool: pool.length };
  }
  const rand = rng(seed);
  const found = new Map();
  for (let it = 0; it < iterations; it++) {
    const chosen = [];
    const used = new Set();
    for (let si = 0; si < slots.length; si++) {
      const want = slots[si].count || 1;
      const scored = cand[si]
        .filter((r) => !used.has(r.id))
        .map((r) => ({ r, s: recipeScore(metrics.get(r.id), rand() * 1.2) }))
        .sort((a, b) => b.s - a.s);
      for (let k = 0; k < want; k++) {
        // mostly take the best, sometimes explore
        const idx = Math.min(scored.length - 1, Math.floor(Math.pow(rand(), 2) * Math.min(scored.length, 6)));
        const pick = scored.splice(idx, 1)[0];
        if (!pick) break;
        used.add(pick.r.id);
        chosen.push({ slot: si, id: pick.r.id, s: pick.s });
      }
    }
    if (chosen.length < slots.reduce((t, s) => t + (s.count || 1), 0)) continue;
    let score = chosen.reduce((t, c) => t + c.s, 0);
    const eth = new Set(chosen.flatMap((c) => metrics.get(c.id).ethnicity));
    score += Math.min(eth.size, 3) * 0.7;
    let shared = 0;
    for (let i = 0; i < chosen.length; i++) for (let j = i + 1; j < chosen.length; j++) {
      for (const x of refs.get(chosen[i].id)) if (refs.get(chosen[j].id).has(x)) shared++;
    }
    score += Math.min(shared, 8) * 0.15;
    const key = chosen.map((c) => c.id).sort().join('|');
    if (!found.has(key) || found.get(key).score < score) found.set(key, { ids: chosen.map((c) => c.id), picks: chosen.map(({ slot, id }) => ({ slot, id })), score });
  }
  return { suggestions: [...found.values()].sort((a, b) => b.score - a.score).slice(0, n), pool: pool.length, missing: [] };
}
