// The search query: one line of text, or fields that extend it; the same language as the backend's (docs/design/search-and-views.md 2).
// parseQuery and toText are inverse, so a results page can show "understood as ..." and a link can carry a whole query.  Mistakes
// become warnings, never exceptions.  Port of feed_me/search.py (Query, parse_query); tied to it by tests/vectors/search.json.  DOM-free.

import { parseDur, fmtDur } from './text.js';

export const TYPES = ['recipe', 'menu', 'ingredient', 'equipment'];
export const COURSES = ['breakfast', 'snack', 'appetizer', 'soup', 'salad', 'side', 'main', 'dessert', 'drink'];
export const DIETS = {
  vegan: ['none'],
  vegetarian: ['none', 'honey', 'dairy', 'egg'],
  pescatarian: ['none', 'honey', 'dairy', 'egg', 'fish', 'shellfish'],
};
const KEYS = { tag: 'tag', course: 'course', culture: 'culture', cuisine: 'culture', origin: 'culture', ingredient: 'ingredient', with: 'ingredient',
  equipment: 'equipment', using: 'equipment', time: 'time', diet: 'diet', allergen: 'allergen', free: 'allergen', type: 'type', in: 'where',
  catalog: 'where', folder: 'where' };
const NEGATABLE = new Set(['tag', 'ingredient', 'equipment']);
const TOKEN = /(?<neg>-?)(?:(?<key>[A-Za-z_]+)(?<op><=|>=|<|>|:)(?<val>"[^"]*"|\S+)|(?<phrase>"[^"]*")|(?<word>\S+))/g;

/** The fields of a query, in the order `parts` walks them. */
const LIST_FIELDS = ['tags', 'notTags', 'courses', 'cultures', 'ingredients', 'notIngredients', 'equipment', 'notEquipment', 'allergenFree'];

export const query = (o = {}) => Object.freeze({
  text: '', types: ['recipe'], tags: [], notTags: [], courses: [], cultures: [], ingredients: [], notIngredients: [], equipment: [], notEquipment: [],
  maxTime: null, minTime: null, diet: null, allergenFree: [], where: null, ...o,
});

const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

/** Does the query ask for anything beyond its keywords and types? */
export const constrained = q => !same({ ...q, text: '', types: [] }, { ...query(), types: [] });

const quote = v => (/\s/.test(v) || !v ? `"${v}"` : v);

/** The one-line form of a query: parseQuery(toText(q)) is q. */
export function toText(q) {
  const parts = q.text ? [q.text] : [];
  if (!same(q.types, ['recipe'])) parts.push(...q.types.map(t => `type:${t}`));
  for (const [key, vals, neg] of [['tag', q.tags, ''], ['tag', q.notTags, '-'], ['course', q.courses, ''], ['culture', q.cultures, ''],
    ['ingredient', q.ingredients, ''], ['ingredient', q.notIngredients, '-'], ['equipment', q.equipment, ''], ['equipment', q.notEquipment, '-'],
    ['allergen', q.allergenFree, '']]) parts.push(...vals.map(v => `${neg}${key}:${quote(v)}`));
  if (q.minTime !== null) parts.push(`time>=${fmtDur(q.minTime)}`);
  if (q.maxTime !== null) parts.push(`time<=${fmtDur(q.maxTime)}`);
  if (q.diet) parts.push(`diet:${q.diet}`);
  if (q.where) parts.push(`in:${quote(q.where)}`);
  return parts.join(' ');
}

/** Each separate demand of the query: `[its one-line form, the query without it]`. */
export function parts(q) {
  const out = [], base = query({ types: q.types });
  if (q.text) out.push([q.text, { ...q, text: '' }]);
  for (const f of [...LIST_FIELDS, 'maxTime', 'minTime', 'diet', 'where']) {
    const v = q[f];
    if (v === null || (Array.isArray(v) && !v.length)) continue;
    if (Array.isArray(v)) for (const x of v) out.push([toText({ ...base, [f]: [x] }), { ...q, [f]: v.filter(y => y !== x) }]);
    else out.push([toText({ ...base, [f]: v }), { ...q, [f]: null }]);
  }
  return out;
}

/** What the query asks, one plain sentence each. */
export function describe(q) {
  const out = [];
  if (q.text) out.push(`keywords: ${q.text}`);
  out.push('returning ' + q.types.join(' and '));
  for (const [label, vals] of [['tagged', q.tags], ['not tagged', q.notTags], ['course', q.courses], ['culture', q.cultures], ['uses', q.ingredients],
    ['does not use', q.notIngredients], ['needs equipment', q.equipment], ['without equipment', q.notEquipment], ['free of allergen', q.allergenFree]]) {
    if (vals.length) out.push(`${label}: ` + vals.join(['course', 'culture'].includes(label) ? ' or ' : ', '));
  }
  if (q.minTime !== null) out.push(`at least ${fmtDur(q.minTime)}`);
  if (q.maxTime !== null) out.push(`at most ${fmtDur(q.maxTime)}`);
  if (q.diet) out.push(`diet: ${q.diet} (by declared ingredients)`);
  if (q.where) out.push(`filed in: ${q.where}`);
  return out;
}

/** `{query, warnings}` for one line of search text.  Anything that is not `key:value` is a keyword. */
export function parseQuery(text) {
  const acc = { types: [] }, warnings = [], words = [];
  for (const f of LIST_FIELDS) acc[f] = [];
  for (const m of String(text || '').matchAll(TOKEN)) {
    const g = m.groups, neg = !!g.neg;
    if (g.key) {
      const key = KEYS[g.key.toLowerCase()];
      const val = g.val.replace(/^"+|"+$/g, '');
      if (key === undefined || (g.op !== ':' && key !== 'time')) { words.push(m[0]); continue; }   // not one of ours: an ordinary word
      if (neg && !NEGATABLE.has(key)) { warnings.push(`'-' does not apply to ${g.key}: ignored`); continue; }
      apply(acc, key, val, neg, g.op, warnings);
    } else if (g.phrase) words.push((neg ? '-' : '') + g.phrase);
    else words.push((neg ? '-' : '') + g.word);
  }
  const { types, ...lists } = acc;
  const extra = {};
  for (const k of ['minTime', 'maxTime', 'diet', 'where']) if (acc[k] !== undefined) extra[k] = acc[k];
  return { query: query({ text: words.join(' '), ...(types.length ? { types } : {}), ...pick(lists, LIST_FIELDS), ...extra }), warnings };
}

const pick = (o, keys) => Object.fromEntries(keys.map(k => [k, o[k]]));

function apply(q, key, val, neg, op, warnings) {
  val = val.trim();
  if (!val) { warnings.push(`${key}: needs a value`); return; }
  switch (key) {
    case 'tag': q[neg ? 'notTags' : 'tags'].push(val.toLowerCase()); break;
    case 'course':
      if (!COURSES.includes(val.toLowerCase())) warnings.push(`course '${val}' is not one of ${COURSES.join(', ')}`);
      q.courses.push(val.toLowerCase()); break;
    case 'culture': q.cultures.push(val.toLowerCase()); break;
    case 'ingredient': q[neg ? 'notIngredients' : 'ingredients'].push(val); break;
    case 'equipment': q[neg ? 'notEquipment' : 'equipment'].push(val); break;
    case 'allergen': q.allergenFree.push(val.toLowerCase()); break;
    case 'diet':
      if (!(val.toLowerCase() in DIETS)) warnings.push(`diet '${val}' is not one of ${Object.keys(DIETS).join(', ')}`);
      else q.diet = val.toLowerCase();
      break;
    case 'where': q.where = val; break;
    case 'type':
      if (!TYPES.includes(val.toLowerCase())) warnings.push(`type '${val}' is not one of ${TYPES.join(', ')}`);
      else if (!q.types.includes(val.toLowerCase())) q.types.push(val.toLowerCase());
      break;
    case 'time': {
      const seconds = parseDur(/[a-z]/.test(val) ? val : val + 'm');   // a bare number is minutes
      if (seconds === null) { warnings.push(`time '${val}' is not a duration like 45m or 1h30m`); return; }
      if (op === '>' || op === '>=') q.minTime = seconds + (op === '>' ? 1 : 0);
      else q.maxTime = seconds - (op === '<' ? 1 : 0);
      break;
    }
  }
}

/** A copy of `q` with list fields extended and scalar fields replaced (how form fields join a typed query). */
export function withFields(q, fields) {
  const changes = {};
  for (const [k, v] of Object.entries(fields)) {
    if (v === null || v === undefined || v === '' || (Array.isArray(v) && !v.length)) continue;
    changes[k] = Array.isArray(q[k]) ? [...new Set([...q[k], ...v])] : v;
  }
  return { ...q, ...changes };
}
