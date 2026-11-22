// Keyword + facet search over recipes and sets.  Pure functions.
//
// Query syntax: free words (all must match) plus key:value filters, eg
//   curry diet:vegan eth:indian time:<45 has:chickpea no:nuts course:main tag:holiday
import { SPECTRUM, normalizeIngredientName } from './model.js';
import { evalClause, metricsOf } from './constraints.js';

const KEYS = {
  diet: 'diet', eth: 'ethnicity', ethnicity: 'ethnicity', course: 'course', type: 'course', style: 'style',
  time: 'time_total', active: 'time_active', kcal: 'kcal', diff: 'difficulty', difficulty: 'difficulty', rating: 'rating',
  tag: 'tag', has: 'ingredient', no: 'ingredient', allergen: 'allergen', since: 'days_since', onhand: 'on_hand',
};

export function parseQuery(q) {
  const words = [];
  const clauses = [];
  for (const tok of String(q || '').trim().split(/\s+/).filter(Boolean)) {
    const m = tok.match(/^([a-z]+):(<=|>=|<|>|=)?(.+)$/i);
    if (m && KEYS[m[1].toLowerCase()]) {
      const key = m[1].toLowerCase();
      const field = KEYS[key];
      let [, , op, val] = m;
      if (field === 'diet') clauses.push({ field, op: op === '>' || op === '>=' ? 'gte' : 'lte', value: val.toLowerCase() });
      else if (field === 'ethnicity' || field === 'course') clauses.push({ field, op: 'in', value: val.split(',') });
      else if (field === 'style' || field === 'allergen') clauses.push({ field, op: 'has', value: val.split(',') });
      else if (field === 'ingredient') clauses.push({ field, op: key === 'no' ? 'hasnot' : 'has', value: val });
      else if (field === 'tag') clauses.push({ field, op: 'has', value: val });
      else clauses.push({ field, op: op === '>' || op === '>=' ? 'gte' : 'lte', value: parseFloat(val) });
    } else words.push(tok.toLowerCase());
  }
  return { words, clauses };
}

function haystacks(r, ctx) {
  const ing = (r.ingredients || []).map((l) => normalizeIngredientName((l.ref && ctx.lookup(l.ref)?.name) || l.name));
  const tags = (ctx.tagsOf ? ctx.tagsOf(r) : r.tags || []).map((t) => (ctx.tagName?.(t) || '').toLowerCase());
  return {
    name: String(r.name || '').toLowerCase(),
    ing,
    tags: [...tags, ...(r.style || []).map((s) => s.toLowerCase())],
    meta: [...(r.ethnicity || []), r.course, r.diet, r.occasion, r.meal_type, r.origin?.url, r.description].filter(Boolean).map((x) => String(x).toLowerCase()),
  };
}

/** Score one entity for the parsed query; returns 0 when a word doesn't match anything. */
function wordScore(w, hs) {
  let s = 0;
  if (hs.name.includes(w)) s += hs.name.startsWith(w) || hs.name.includes(' ' + w) ? 6 : 4;
  if (hs.ing.some((i) => i.includes(w))) s += 3;
  if (hs.tags.some((t) => t.includes(w))) s += 2;
  if (hs.meta.some((m) => m.includes(w))) s += 1;
  return s;
}

export function search(entities, query, ctx) {
  const { words, clauses } = parseQuery(query);
  const out = [];
  for (const e of entities) {
    if (e.deleted) continue;
    const hs = haystacks(e, ctx);
    let score = 0;
    let ok = true;
    for (const w of words) {
      const s = wordScore(w, hs);
      if (!s) { ok = false; break; }
      score += s;
    }
    if (!ok) continue;
    if (clauses.length) {
      if (e.type !== 'recipe') continue;
      const m = metricsOf(e, ctx);
      if (!clauses.every((c) => evalClause(c, m, ctx))) continue;
    }
    out.push({ e, score });
  }
  out.sort((a, b) => b.score - a.score || String(a.e.name).localeCompare(String(b.e.name)));
  return out.map((x) => x.e);
}

export { SPECTRUM };
