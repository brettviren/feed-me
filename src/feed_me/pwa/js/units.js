// Units, conversion and quantity formatting.  Pure functions.

export const MASS = { g: 1, kg: 1000, oz: 28.3495, lb: 453.592 };
export const VOL = { ml: 1, l: 1000, tsp: 4.92892, tbsp: 14.7868, cup: 236.588, floz: 29.5735 };

const ALIAS = {
  gram: 'g', grams: 'g', kilogram: 'kg', kilograms: 'kg', ounce: 'oz', ounces: 'oz', pound: 'lb', pounds: 'lb', lbs: 'lb',
  milliliter: 'ml', milliliters: 'ml', liter: 'l', liters: 'l', litre: 'l',
  teaspoon: 'tsp', teaspoons: 'tsp', tablespoon: 'tbsp', tablespoons: 'tbsp', tbs: 'tbsp',
  cups: 'cup', c: 'cup', 'fl oz': 'floz',
  cloves: 'clove', slices: 'slice', cans: 'can', blocks: 'block', bags: 'bag', sticks: 'stick', loaves: 'loaf',
  pieces: 'each', piece: 'each', pinches: 'pinch', dash: 'pinch', '': 'each', ea: 'each', whole: 'each',
};

export function normUnit(u) {
  u = String(u ?? '').trim().toLowerCase().replace(/\.$/, '');
  return ALIAS[u] ?? u;
}

export function dimOf(unit) {
  unit = normUnit(unit);
  if (unit in MASS) return 'mass';
  if (unit in VOL) return 'vol';
  return 'count';
}

/** Grams for ``qty`` of ``unit`` of ingredient ``ing`` (or null if it can't be known). */
export function toGrams(ing, qty, unit) {
  unit = normUnit(unit);
  if (qty == null || isNaN(qty)) return null;
  if (unit in MASS) return qty * MASS[unit];
  const named = ing?.units?.[unit];
  if (named != null) return qty * named;
  if (unit in VOL) return qty * VOL[unit] * (ing?.density ?? 1);
  if (unit === 'each') return ing?.each != null ? qty * ing.each : null;
  if (unit === 'pinch') return qty * 0.35;
  return null;
}

/** Millilitres for a quantity, if the ingredient allows it. */
export function toMl(ing, qty, unit) {
  unit = normUnit(unit);
  if (unit in VOL) return qty * VOL[unit];
  const g = toGrams(ing, qty, unit);
  return g == null ? null : g / (ing?.density ?? 1);
}

// --- formatting ---------------------------------------------------------------
const FRACS = [
  [1 / 8, '⅛'], [1 / 4, '¼'], [1 / 3, '⅓'], [3 / 8, '⅜'], [1 / 2, '½'],
  [5 / 8, '⅝'], [2 / 3, '⅔'], [3 / 4, '¾'], [7 / 8, '⅞'],
];

/** 1.5 -> "1 ½", 0.33 -> "⅓", 12.34 -> "12.3". */
export function fmtNum(x, { fractions = true } = {}) {
  if (x == null || isNaN(x)) return '';
  if (x === 0) return '0';
  if (x >= 20 || !fractions) {
    const r = x >= 100 ? Math.round(x) : Math.round(x * 10) / 10;
    return String(r);
  }
  let whole = Math.floor(x);
  const frac = x - whole;
  if (frac < 0.04) return String(whole || 0);
  if (frac > 0.96) return String(whole + 1);
  for (const [v, s] of FRACS) {
    if (Math.abs(frac - v) < 0.04) return whole ? `${whole} ${s}` : s;
  }
  return String(Math.round(x * 10) / 10);
}

const PLURAL = { cup: 'cups', clove: 'cloves', slice: 'slices', can: 'cans', block: 'blocks', bag: 'bags', stick: 'sticks', loaf: 'loaves', pinch: 'pinches', go: 'go', inch: 'inches' };
const LABEL = { floz: 'fl oz', each: '' };

export function unitLabel(unit, qty = 1) {
  unit = normUnit(unit);
  if (unit in LABEL) return LABEL[unit];
  if (qty > 1 && PLURAL[unit]) return PLURAL[unit];
  return unit;
}

/** Pick friendly volume units for ``ml``. */
export function tidyVolume(ml, system = 'us') {
  if (system === 'metric') return ml >= 1000 ? { qty: ml / 1000, unit: 'l' } : { qty: ml, unit: 'ml' };
  if (ml < VOL.tbsp * 0.75) return { qty: ml / VOL.tsp, unit: 'tsp' };
  if (ml < VOL.cup / 4 - 1) return { qty: ml / VOL.tbsp, unit: 'tbsp' };
  return { qty: ml / VOL.cup, unit: 'cup' };
}

/** Pick friendly mass units for ``g``. */
export function tidyMass(g, system = 'us') {
  if (system === 'metric') return g >= 1000 ? { qty: g / 1000, unit: 'kg' } : { qty: g >= 50 ? Math.round(g / 5) * 5 : Math.round(g), unit: 'g' };
  return g >= MASS.lb * 0.9 ? { qty: g / MASS.lb, unit: 'lb' } : { qty: g / MASS.oz, unit: 'oz' };
}

/** Convert a quantity to another measurement system for display, leaving count units alone. */
export function localize(qty, unit, system = 'us') {
  unit = normUnit(unit);
  const dim = dimOf(unit);
  if (dim === 'mass') {
    const g = qty * MASS[unit];
    return tidyMass(g, system);
  }
  if (dim === 'vol') {
    const ml = qty * VOL[unit];
    if (system === 'metric') return tidyVolume(ml, 'metric');
    // keep authored US unit when sensible, but promote tbsp->cup etc. when large
    if (unit === 'ml' || unit === 'l') return tidyVolume(ml, 'us');
    return tidyVolume(ml, 'us');
  }
  return { qty, unit };
}

/** Human text for a quantity + unit, eg "1 ½ cups". */
export function fmtQty(qty, unit, system = 'us') {
  if (qty == null || qty === '') return '';
  const loc = localize(qty, unit, system);
  const n = fmtNum(loc.qty, { fractions: system !== 'metric' || dimOf(loc.unit) === 'count' });
  const u = unitLabel(loc.unit, loc.qty);
  return u ? `${n} ${u}` : n;
}

export function parseQty(s) {
  if (s == null) return null;
  s = String(s).trim();
  if (!s) return null;
  const vul = { '½': '1/2', '¼': '1/4', '¾': '3/4', '⅓': '1/3', '⅔': '2/3', '⅛': '1/8' };
  for (const [k, v] of Object.entries(vul)) s = s.replace(k, ' ' + v);
  let total = 0;
  for (const part of s.split(/\s+/).filter(Boolean)) {
    const m = part.match(/^(\d+)\/(\d+)$/);
    if (m) total += +m[1] / +m[2];
    else if (!isNaN(+part)) total += +part;
    else return null;
  }
  return total;
}

const LINE = /^\s*(?<qty>\d+\s+\d+\/\d+|\d+\/\d+|\d+(?:\.\d+)?)?\s*(?<unit>[A-Za-z]+\.?)?\s*(?<rest>.*)$/;
const KNOWN = new Set([...Object.keys(MASS), ...Object.keys(VOL), 'clove', 'pinch', 'can', 'slice', 'block', 'bag', 'stick', 'loaf', 'each']);

/** "1 1/2 cups flour, sifted" -> {qty, unit, name, note} (for typing/pasting recipes). */
export function parseIngredientLine(line) {
  line = String(line).replace(/[½¼¾⅓⅔⅛]/g, (c) => ' ' + { '½': '1/2', '¼': '1/4', '¾': '3/4', '⅓': '1/3', '⅔': '2/3', '⅛': '1/8' }[c]).replace(/\s+/g, ' ').trim();
  const m = LINE.exec(line);
  let qty = parseQty(m.groups.qty);
  let unit = normUnit(m.groups.unit ?? '');
  let rest = m.groups.rest;
  if (qty != null && KNOWN.has(unit) && m.groups.unit) {
    // a real unit
  } else {
    if (m.groups.unit) rest = `${m.groups.unit} ${rest}`.trim();
    unit = qty != null ? 'each' : '';
  }
  rest = rest.replace(/^of\s+/, '');
  let [name, ...noteParts] = rest.split(',');
  const paren = [...name.matchAll(/\(([^)]*)\)/g)].map((x) => x[1]);
  name = name.replace(/\([^)]*\)/g, '').trim();
  const note = [...paren, noteParts.join(',').trim()].filter(Boolean).join(', ');
  return { name: name || line, qty, unit, note };
}
