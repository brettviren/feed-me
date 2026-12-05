// The shopping-list derivation (docs/design/derived-plans.md 4): what to buy for a set of demands, given what the kitchen has and the order of a store's aisles.  A port
// of feed_me/shopping.py, held to it by tests/vectors/list.json.  Exact rational arithmetic, so the items are the same as Python's, character for character.  DOM-free.

import { Q } from './ratio.js';

/** The aisle vocabulary in its own order (schema.md 4.1): the order of aisles a store does not list. */
export const VOCABULARY = ['produce', 'bakery', 'meat', 'seafood', 'dairy', 'refrigerated', 'frozen', 'grains', 'canned', 'baking', 'condiments', 'international', 'spices',
  'snacks', 'beverages', 'other', 'equipment', 'staples'];

const fold = name => String(name).normalize('NFKD').replace(/[^\x00-\x7f]/g, '').toLowerCase();
const cmp = (a, b) => (a < b ? -1 : a > b ? 1 : 0);

/** @param {{mass: Record<string,string>, volume: Record<string,string>}} units  the generation's units.json */
export function makeShopping(units) {
  const MASS = Object.fromEntries(Object.entries(units.mass).map(([k, v]) => [k, Q.of(v)]));
  const VOLUME = Object.fromEntries(Object.entries(units.volume).map(([k, v]) => [k, Q.of(v)]));
  const has = (o, k) => Object.prototype.hasOwnProperty.call(o, k);
  const dimension = u => (has(MASS, u) ? 'mass' : has(VOLUME, u) ? 'volume' : 'count');

  function toGrams(v, unit, ing) {
    if (has(MASS, unit)) return v.mul(MASS[unit]);
    const gp = ing.grams_per || {};
    if (has(gp, unit)) return v.mul(Q.of(gp[unit]));
    if (has(VOLUME, unit) && ing.density) return v.mul(VOLUME[unit]).mul(Q.of(ing.density));
    return null;
  }
  function fromGrams(g, unit, ing) {
    if (has(MASS, unit)) return g.div(MASS[unit]);
    const gp = ing.grams_per || {};
    if (has(gp, unit)) return g.div(Q.of(gp[unit]));
    if (has(VOLUME, unit) && ing.density) return g.div(VOLUME[unit].mul(Q.of(ing.density)));
    return null;
  }
  /** `v` of `unit` expressed in `to` for this ingredient, exactly; null when the two cannot be compared. */
  function convert(v, unit, to, ing) {
    if (unit === to) return v;
    if (dimension(unit) === dimension(to) && dimension(unit) !== 'count') { const t = dimension(unit) === 'mass' ? MASS : VOLUME; return v.mul(t[unit]).div(t[to]); }
    const g = toGrams(v, unit, ing);
    return g === null ? null : fromGrams(g, to, ing);
  }

  const identity = item => `${item.lid}|${item.qty.u}`;
  const sameQty = (a, b) => a.v === b.v && a.u === b.u;

  /** The items to buy: {items, covered, notes}.  See feed_me.shopping.derive. */
  function derive(demands, supply, aisles = []) {
    const groups = new Map();
    for (const d of demands) { if (!groups.has(d.ingredient)) groups.set(d.ingredient, []); groups.get(d.ingredient).push(d); }
    const items = [], covered = [], notes = [];
    for (const [key, ds] of groups) {
      const ing = ds[0], target = ds[0].qty.u;
      let total = Q.of(0);
      const leftover = new Map(), sources = new Map();
      const addSource = (u, s) => { if (!sources.has(u)) sources.set(u, new Set()); sources.get(u).add(s); };
      for (const d of ds) {
        const v = Q.of(d.qty.v), u = d.qty.u, c = convert(v, u, target, ing);
        if (c === null) { leftover.set(u, (leftover.get(u) || Q.of(0)).add(v)); addSource(u, d.source); } else { total = total.add(c); addSource(target, d.source); }
      }
      const have = supply.filter(s => s.ingredient === key);
      for (const s of have) {
        const v = Q.of(s.qty.v), u = s.qty.u, c = convert(v, u, target, ing);
        if (c !== null) total = total.sub(c);
        else if (leftover.has(u)) leftover.set(u, leftover.get(u).sub(v));
        else notes.push({ code: 'supply-unit', ingredient: key, name: ing.name, have: s.qty, need_unit: target });
      }
      if (ing.staple && have.length) { covered.push({ ingredient: key, name: ing.name }); continue; }
      const lines = [...(sources.has(target) ? [[target, total]] : []), ...[...leftover].sort((a, b) => cmp(a[0], b[0]))];
      let made = false;
      for (const [unit, amount] of lines) {
        if (amount.positive) {
          items.push({ key: `${ing.lid}|${unit}`, ingredient: key, lid: ing.lid, name: ing.name, aisle: ing.aisle, qty: { v: amount.decimal(3, true), u: unit }, from: [...sources.get(unit)].sort(cmp), staple: !!ing.staple });
          made = true;
        }
      }
      if (!made) covered.push({ ingredient: key, name: ing.name });
    }
    const order = new Map(aisles.map((a, i) => [a, i])), vocab = new Map(VOCABULARY.map((a, i) => [a, i]));
    const rank = a => (order.has(a) ? order.get(a) : order.size + (vocab.has(a) ? vocab.get(a) : vocab.size));
    items.sort((a, b) => (rank(a.aisle) - rank(b.aisle)) || cmp(fold(a.name), fold(b.name)) || cmp(a.qty.u, b.qty.u));
    return { items, covered, notes };
  }

  /** Compare a stored list's derived items with a fresh derivation, by identity: {add, change, gone, same}. */
  function refresh(stored, derived) {
    const mine = new Map(stored.filter(i => !i.manual).map(i => [identity(i), i]));
    const edited = new Set(stored.filter(i => i.manual && i.from).map(identity));
    const add = [], change = [], same = [], seen = new Set();
    for (const d of derived) {
      const k = identity(d);
      seen.add(k);
      const old = mine.get(k);
      if (edited.has(k)) continue;
      if (old === undefined) add.push(d);
      else if (old.deleted) continue;
      else if (!sameQty(old.qty, d.qty) || JSON.stringify([...(old.from || [])].sort(cmp)) !== JSON.stringify([...(d.from || [])].sort(cmp))) change.push({ old, new: d });
      else same.push(old);
    }
    const gone = [...mine].filter(([k, i]) => !seen.has(k) && !i.deleted).map(([, i]) => i);
    return { add, change, gone, same };
  }

  /** What shopping adds to the supply: [{eid, ingredient, qty}] (eid null: a new supply item).  See feed_me.shopping.apply_to_supply. */
  function applyToSupply(supply, checked) {
    const have = new Map(supply.map(s => [s.eid, { eid: s.eid, ingredient: s.ingredient, unit: s.qty.u, v: Q.of(s.qty.v) }]));
    const changed = new Map(), made = [];
    for (const c of checked) {
      const v = Q.of(c.qty.v), u = c.qty.u;
      let placed = false;
      for (const s of have.values()) {
        if (s.ingredient !== c.ingredient) continue;
        const x = convert(v, u, s.unit, c);
        if (x !== null) { s.v = s.v.add(x); changed.set(s.eid, s); placed = true; break; }
      }
      if (placed) continue;
      const n = made.find(m => m.ingredient === c.ingredient && m.unit === u);
      if (n) n.v = n.v.add(v); else made.push({ eid: null, ingredient: c.ingredient, unit: u, v });
    }
    return [...changed.values(), ...made].map(s => ({ eid: s.eid, ingredient: s.ingredient, qty: { v: s.v.decimal(6, false), u: s.unit } }));
  }

  return { derive, refresh, applyToSupply, convert, dimension, identity };
}
