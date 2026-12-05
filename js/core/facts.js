// Facts derived from a recipe version, never stored in a body (docs/design/schema.md 11): total time, hands-on time, yield, diet and
// allergens.  Port of feed_me/facts.py, tied to it by tests/vectors/search.json.  Diet and allergens come only from what ingredients
// *declare*: an ingredient that declares nothing is unknown, not "none".  DOM-free and synchronous: the caller reads the ingredient
// and equipment versions a body pins first (`pinned`), then asks for the facts.

export const ANIMALS = ['none', 'honey', 'dairy', 'egg', 'fish', 'shellfish', 'poultry', 'pork', 'beef', 'lamb'];
import { DIETS } from './query.js';

const bySeq = (a, b) => (a.seq || 0) - (b.seq || 0) || (a.pkey < b.pkey ? -1 : a.pkey > b.pkey ? 1 : 0);

/** The ingredient and equipment versions a graph body pins, in the order the facts list them. */
export function pinned(body) {
  const out = new Set();
  for (const f of body.foods || []) if (typeof f.ingredient === 'string') out.add(f.ingredient);
  for (const s of body.steps || []) for (const a of s.equipment || []) if (typeof a.equipment === 'string') out.add(a.equipment);
  return [...out];
}

/** A kind as a graph sees it: what `kinds.get(vid)` must return for each pinned vid (or a placeholder when it is not held). */
export const unreadableKind = vid => ({ vid, lid: null, name: `(unreadable ${vid.slice(7, 15)})`, aisle: null, animal: null, allergens: [], staple: false });
export const kindOf = (vid, body, lid = null) => (body
  ? { vid, lid, name: body.name ?? '?', aisle: body.aisle ?? null, animal: body.animal ?? null, allergens: body.allergens || [], staple: !!body.staple }
  : unreadableKind(vid));

/** When each step of a graph is done: its duration after everything it consumes is ready.  `outer`: when a member's food is ready. */
function finishTimes(body, outer = {}) {
  const steps = body.steps || [];
  const producer = {};
  for (const s of steps) for (const o of s.out || []) producer[o] = s.pkey;
  const byKey = Object.fromEntries(steps.map(s => [s.pkey, s]));
  const finish = {};
  const done = key => {
    if (!(key in finish)) {
      const s = byKey[key];
      const waits = [];
      for (const i of s.in || []) {
        if (i in producer) waits.push(done(producer[i]));
        waits.push(outer[i] || 0);
      }
      finish[key] = s.duration + Math.max(0, ...waits);
    }
    return finish[key];
  };
  for (const k of Object.keys(byKey)) done(k);
  return finish;
}

const maxOf = obj => Math.max(0, ...Object.values(obj));

/** The longest chain of step durations.  A menu's members are cooked in parallel; a menu step waits for the member foods it consumes. */
export function totalTime(body, members = {}) {
  const outer = {};
  let longest = 0;
  for (const [mkey, mbody] of Object.entries(members)) {
    const done = finishTimes(mbody);
    longest = Math.max(longest, maxOf(done));
    for (const s of mbody.steps || []) for (const o of s.out || []) outer[`${mkey}.${o}`] = done[s.pkey];
  }
  return Math.max(longest, maxOf(finishTimes(body, outer)));
}

function graphFacts(body, kinds) {
  const kind = vid => kinds.get(vid) || unreadableKind(vid);
  const ingredients = [...(body.foods || [])].sort(bySeq).filter(f => typeof f.ingredient === 'string')
    .map(f => ({ food: f.pkey, kind: kind(f.ingredient), qty: f.qty || null, description: f.description ?? null }));
  const equipment = [...(body.steps || [])].sort(bySeq).flatMap(s => (s.equipment || []).filter(a => typeof a.equipment === 'string')
    .map(a => ({ step: s.pkey, akey: a.akey, kind: kind(a.equipment), count: a.count ?? null, load: a.load ?? null, state: { ...(a.state || {}) } })));
  const animals = new Set(ingredients.map(i => i.kind.animal).filter(Boolean));
  const portionFood = (body.foods || []).find(f => f.qty && f.qty.u === 'portion' && !('ingredient' in f));
  return {
    totalTime: totalTime(body), activeTime: (body.steps || []).reduce((n, s) => n + (s.active || 0), 0),
    portions: portionFood ? String(portionFood.qty.v) : null, steps: (body.steps || []).filter(s => !s.auto).length,
    ingredients, equipment, animals, allergens: new Set(ingredients.flatMap(i => i.kind.allergens)),
    declared: ingredients.filter(i => i.kind.animal).length, total: ingredients.length,
  };
}

/**
 * The facts of a graph body.  `kinds` is a Map of pinned vid -> kind; `members` is `{mkey: member body}` for a menu (the caller reads them).
 * A menu's facts include its members': ingredients, equipment, diet, allergens, and the time of the whole meal.
 */
export function factsOf(body, kinds, members = {}) {
  const own = graphFacts(body, kinds);
  const bodies = Object.values(members);
  if (!bodies.length) return withDiet(own);
  const subs = bodies.map(b => graphFacts(b, kinds));
  const sum = f => subs.reduce((n, s) => n + s[f], 0);
  return withDiet({
    totalTime: totalTime(body, members), activeTime: own.activeTime + sum('activeTime'), portions: own.portions, steps: own.steps + sum('steps'),
    ingredients: subs.flatMap(s => s.ingredients), equipment: [...own.equipment, ...subs.flatMap(s => s.equipment)],
    animals: new Set([...own.animals, ...subs.flatMap(s => [...s.animals])]), allergens: new Set([...own.allergens, ...subs.flatMap(s => [...s.allergens])]),
    declared: own.declared + sum('declared'), total: own.total + sum('total'),
  });
}

function withDiet(f) {
  // the strictest diet every *declared* ingredient allows; "unknown" when none declares an animal source at all
  let diet = 'omnivore';
  if (f.declared === 0) diet = 'unknown';
  else for (const [name, allowed] of Object.entries(DIETS)) if ([...f.animals].every(a => allowed.includes(a))) { diet = name; break; }
  return { ...f, diet, dietKnown: f.total > 0 && f.declared === f.total };
}

/** Does the facts' declared animal set fit the diet? */
export const fitsDiet = (f, diet) => [...f.animals].every(a => DIETS[diet].includes(a));
