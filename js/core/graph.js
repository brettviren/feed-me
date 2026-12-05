// Structural rules of a food/step graph (docs/design/schema.md 3.1 to 3.4): the level 2 checks JSON Schema cannot express.  A port of feed_me/graph.py,
// held to it by tests/vectors/validate.json (every message must read the same, so the checker the PWA shows is the one `plan_finalize` gives).
//
// Two profiles: `draft` (a working copy may be incomplete: only what makes it unusable) and `final` (everything, including completeness and the allocation chain).

import { pointer } from './canon.js';

const problem = (path, message) => ({ level: 2, path: pointer(path), message });

const group = (map, key, i) => { if (!map.has(key)) map.set(key, []); map.get(key).push(i); };

/** Level 2 problems in the graph part of a recipe or menu body: [{level, path, message}]. */
export function checkGraph(body, final) {
  const out = [];
  const foods = body.foods || [], steps = body.steps || [], members = body.members || [];
  const isMenu = body.type === 'menu';

  // ---- keys
  const seen = new Map();
  const claim = (key, path, what) => {
    if (seen.has(key)) out.push(problem(path, `${what} key ${key} already used at ${pointer(seen.get(key))}`));
    else seen.set(key, path);
  };
  foods.forEach((f, i) => claim(f.pkey, ['foods', i, 'pkey'], 'food'));
  steps.forEach((s, i) => {
    claim(s.pkey, ['steps', i, 'pkey'], 'step');
    (s.equipment || []).forEach((a, j) => claim(a.akey, ['steps', i, 'equipment', j, 'akey'], 'allocation'));
  });
  members.forEach((m, i) => claim(m.mkey, ['members', i, 'mkey'], 'member'));

  const foodAt = new Map(foods.map((f, i) => [f.pkey, i]));
  const stepAt = new Map(steps.map((s, i) => [s.pkey, i]));
  const memberKeys = new Set(members.map(m => m.mkey));

  // ---- edges
  const producers = new Map(), consumers = new Map();
  const resolve = (ref, path, direction) => {
    if (ref.includes('.')) {
      const mkey = ref.split('.')[0];
      if (!isMenu) out.push(problem(path, `member reference ${ref} outside a menu`));
      else if (!memberKeys.has(mkey)) out.push(problem(path, `unknown member ${mkey}`));
      else if (direction === 'out') out.push(problem(path, `a step may not produce a member's food ${ref}`));
      else return ref;
      return null;
    }
    if (foodAt.has(ref)) return ref;
    out.push(problem(path, `${ref} refers to ${stepAt.has(ref) ? 'a step, not a food' : 'nothing'}`));
    return null;
  };
  steps.forEach((s, i) => {
    (s.in || []).forEach((ref, j) => { const r = resolve(ref, ['steps', i, 'in', j], 'in'); if (r) group(consumers, r, i); });
    (s.out || []).forEach((ref, j) => { const r = resolve(ref, ['steps', i, 'out', j], 'out'); if (r) group(producers, r, i); });
  });
  for (const [ref, who] of producers) if (who.length > 1) out.push(problem(['foods', foodAt.get(ref)], `food ${ref} has ${who.length} producers (at most one allowed)`));
  for (const [ref, who] of consumers) {
    if (who.length > 1) out.push(problem(foodAt.has(ref) ? ['foods', foodAt.get(ref)] : ['steps', who[1], 'in'], `food ${ref} has ${who.length} consumers (use a partition step)`));
  }

  // ---- cycles
  const succ = new Map();
  for (const [ref, ps] of producers) for (const p of ps) for (const c of consumers.get(ref) || []) { if (!succ.has(p)) succ.set(p, new Set()); succ.get(p).add(c); }
  const indeg = new Map(steps.map((_, i) => [i, 0]));
  for (const cs of succ.values()) for (const c of cs) indeg.set(c, indeg.get(c) + 1);
  const queue = [...indeg].filter(([, d]) => d === 0).map(([i]) => i);
  let done = 0;
  while (queue.length) {
    const n = queue.shift();
    done++;
    for (const c of succ.get(n) || []) { indeg.set(c, indeg.get(c) - 1); if (indeg.get(c) === 0) queue.push(c); }
  }
  if (done < steps.length) {
    const stuck = [...indeg].filter(([, d]) => d > 0).map(([i]) => steps[i].pkey).sort();
    out.push(problem(['steps'], `the graph has a cycle through steps ${stuck.join(', ')}`));
  }

  // ---- typing of food nodes
  foods.forEach((f, i) => {
    const path = ['foods', i], produced = producers.has(f.pkey);
    if (f.virtual) for (const bad of ['ingredient', 'qty', 'nutrition']) if (bad in f) out.push(problem([...path, bad], `a virtual food has no ${bad}`));
    if (produced && 'ingredient' in f) out.push(problem([...path, 'ingredient'], 'a produced food is not bound to an ingredient'));
    if ('nutrition' in f && !('ingredient' in f)) out.push(problem([...path, 'nutrition'], 'nutrition overrides apply to ingredient-bound foods only'));
    if ('ingredient' in f && (f.qty || {}).u === 'portion') out.push(problem([...path, 'qty', 'u'], 'portion is for produced food, not an ingredient'));
    if (final && !produced && !f.virtual) {
      if (!('ingredient' in f)) out.push(problem(path, 'an initial food must be bound to an ingredient or be virtual'));
      else if (!('qty' in f)) out.push(problem(path, 'an ingredient-bound food needs a quantity'));
    }
  });

  // ---- steps
  steps.forEach((s, i) => { if ((s.active ?? 0) > s.duration) out.push(problem(['steps', i, 'active'], 'active time exceeds the duration')); });

  if (final) {
    out.push(...checkAllocations(foods, steps, producers));
    out.push(...checkComplete(foods, steps, members, consumers, isMenu));
  }
  return out;
}

/** Retention rules of schema.md 3.4: a `holds` is legal only if the producing step acquired it or its input held it. */
function checkAllocations(foods, steps, producers) {
  const out = [];
  const acquired = new Map();
  steps.forEach((s, i) => (s.equipment || []).forEach(a => acquired.set(a.akey, i)));
  const holdsOf = new Map(foods.map(f => [f.pkey, new Set(f.holds || [])]));
  const heldIn = new Map();
  steps.forEach((s, i) => {
    const held = new Set((s.equipment || []).map(a => a.akey));
    for (const ref of s.in || []) for (const k of holdsOf.get(ref) || []) held.add(k);
    heldIn.set(i, held);
  });
  foods.forEach((f, i) => (f.holds || []).forEach((akey, j) => {
    const path = ['foods', i, 'holds', j];
    if (!acquired.has(akey)) { out.push(problem(path, `allocation ${akey} is never acquired`)); return; }
    const ps = producers.get(f.pkey);
    if (!ps) out.push(problem(path, 'an initial food cannot hold an allocation'));
    else if (!heldIn.get(ps[0]).has(akey)) out.push(problem(path, `allocation ${akey} is not held by the step that produces this food`));
  }));
  steps.forEach((s, i) => {
    const passed = new Map();
    for (const ref of s.out || []) for (const akey of holdsOf.get(ref) || []) {
      if (passed.has(akey)) out.push(problem(['steps', i, 'out'], `allocation ${akey} is passed on by both ${passed.get(akey)} and ${ref}`));
      passed.set(akey, ref);
    }
    for (const akey of Object.keys(s.loads || {})) if (!heldIn.get(i).has(akey)) out.push(problem(['steps', i, 'loads', akey], `step does not hold allocation ${akey}`));
  });
  return out;
}

/** Completeness of a finalized graph: content present, a final product, one connected graph. */
function checkComplete(foods, steps, members, consumers, isMenu) {
  const out = [];
  if (isMenu && !members.length) out.push(problem(['members'], 'a menu needs at least one member'));
  if (!steps.length) { out.push(problem(['steps'], 'a graph needs at least one step')); return out; }
  if (!foods.some(f => !consumers.has(f.pkey) && !f.virtual) && !isMenu) out.push(problem(['foods'], 'a recipe needs at least one final (unconsumed, non-virtual) food'));

  const parent = new Map();
  const find = x => {
    if (!parent.has(x)) parent.set(x, x);
    while (parent.get(x) !== x) { parent.set(x, parent.get(parent.get(x))); x = parent.get(x); }
    return x;
  };
  const union = (a, b) => parent.set(find(a), find(b));
  const vertex = ref => (ref.includes('.') ? ref.split('.')[0] : ref);
  for (const f of foods) find(f.pkey);
  for (const m of members) find(m.mkey);
  for (const s of steps) { find(s.pkey); for (const ref of [...(s.in || []), ...(s.out || [])]) union(s.pkey, vertex(ref)); }
  const roots = new Set([...parent.keys()].map(find));
  if (roots.size > 1) out.push(problem([], `the graph is not connected (${roots.size} separate parts)`));
  return out;
}
