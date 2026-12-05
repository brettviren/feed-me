// Preparing a timeline problem (docs/design/derived-plans.md 3.3): read a recipe or menu, a scale and a kitchen from the store and make the plain JSON problem that
// core/plan.js solves.  A port of feed_me/planning.py, held to it by tests/vectors/prepare.json: the same problem, task for task.
//
// What it decides is what the solver should not have to know: which steps exist and what they wait for, how long each takes at this scale, which equipment each holds through
// which steps, which units the kitchen really has (each with its own capacity), and, from those capacities, how many units an allocation holds and how many times a step
// must be done in series.

import { Q } from '../core/ratio.js';
import { VID, UUID } from '../core/refs.js';
import { resolveThrough } from './reconcile.js';
import { versionOf } from './derive.js';
import { loadReference } from './reference.js';

export class PrepareError extends Error {}

const INF = Infinity;
const DEFAULT_ACTIVE = '0.4', DEFAULT_PASSIVE = '0', DEFAULT_LOAD = '1';
const num = x => Number(Q.of(x).toNumber());

const scaledSeconds = (base, scale, exponent) => (base === 0 || scale.eq(1) || num(exponent) === 0 ? base : Math.floor(base * Math.pow(scale.toNumber(), num(exponent)) + 0.5));
const scaledLoad = (load, scale, exponent) => (load === 0 || scale.eq(1) || num(exponent) === 0 ? load : Math.ceil(load * Math.pow(scale.toNumber(), num(exponent)) - 1e-9));

class Inst {
  constructor(prefix, body, scale, members = {}) {
    this.prefix = prefix; this.body = body; this.scale = scale;
    this.steps = [...(body.steps || [])].sort((a, b) => ((a.seq ?? 0) - (b.seq ?? 0)) || (a.pkey < b.pkey ? -1 : a.pkey > b.pkey ? 1 : 0));
    this.byKey = new Map(this.steps.map(s => [s.pkey, s]));
    this.producer = new Map(this.steps.flatMap(s => (s.out || []).map(o => [o, s.pkey])));
    this.consumer = new Map(this.steps.flatMap(s => (s.in || []).map(i => [i, s.pkey])));
    this.foods = new Map((body.foods || []).map(f => [f.pkey, f]));
    this.members = members;
  }

  tid(pkey) { return this.prefix + pkey; }

  /** The task that makes a food this graph's step consumes (`"mkey.pkey"` refers to a member's food). */
  producerOf(ref) {
    if (ref.includes('.')) {
      const [mkey, pk] = [ref.slice(0, ref.indexOf('.')), ref.slice(ref.indexOf('.') + 1)];
      const m = this.members[mkey];
      return m && m.producer.has(pk) ? m.tid(m.producer.get(pk)) : null;
    }
    return this.producer.has(ref) ? this.tid(this.producer.get(ref)) : null;
  }
}

/** The steps an allocation is held through: the step that acquires it, then each step that consumes a food that holds it and keeps it, to the last. */
function chainOf(inst, step, alloc) {
  const chain = [step.pkey];
  let cur = step;
  for (;;) {
    const held = (cur.out || []).map(o => inst.foods.get(o)).filter(f => (f.holds || []).includes(alloc.akey));
    const next = held.length ? inst.consumer.get(held[0].pkey) : undefined;
    if (next === undefined || chain.includes(next)) return chain;
    chain.push(next);
    cur = inst.byKey.get(next);
  }
}

/** Spread `slots` loads over units one at a time, each to the unit with the most room left (ties: the first). */
function waterFill(caps, slots) {
  const got = caps.map(() => 0);
  for (let s = 0; s < slots; s++) {
    let best = 0, bestRoom = -INF;
    caps.forEach((c, i) => { const room = c - got[i]; if (room > bestRoom) { best = i; bestRoom = room; } });
    got[best]++;
  }
  return got;
}

async function kitchenKinds(store, kitchen, scopes) {
  const kinds = {};
  if (!kitchen) return kinds;
  for (const item of kitchen.equipment || []) {
    if (item.deleted) continue;
    const pin = item.equipment;
    let vid = pin.vid;
    if (!vid) { const l = await store.getLineage(pin.lid); vid = l && l.heads.length ? l.heads[l.heads.length - 1] : null; }
    if (!vid || !(await store.db.get('versions', vid))) continue;
    const canon = await resolveThrough(store, vid, scopes);
    const body = (await store.getVersion((await store.db.get('versions', canon)) ? canon : vid)).body;
    const cap = 'capacity' in item ? item.capacity : body.capacity;
    if (!kinds[canon]) kinds[canon] = { units: [], tolerance: Object.fromEntries((body.states || []).filter(s => 'tolerance' in s).map(s => [s.key, s.tolerance])) };
    for (let n = 0; n < Math.max(1, item.count ?? 1); n++) kinds[canon].units.push({ capacity: cap ?? null });
  }
  for (const k of Object.values(kinds)) {          // largest capacity first, unconstrained last, ties in the kitchen's order
    k.units = k.units.map((u, i) => [u, i]).sort(([a, i], [b, j]) => ((a.capacity === null) - (b.capacity === null)) || ((b.capacity || 0) - (a.capacity || 0)) || (i - j)).map(([u]) => u);
  }
  return kinds;
}

function cooksOf(kitchen, now, override) {
  if (override) return override;
  if (!kitchen) return 1;
  if (kitchen.cooks) return kitchen.cooks;
  const live = (kitchen.members || []).filter(m => !m.deleted && (m.until === undefined || m.until > now));
  return Math.max(1, live.filter(m => ['owner', 'cook'].includes(m.role)).length);
}

const byStr = (a, b) => (String(a) < String(b) ? -1 : String(a) > String(b) ? 1 : 0);

/**
 * The problem for planning `of` (a recipe or menu: a version ID, or a lineage) at `scale` in `kitchen` (a kitchen record, or null: no equipment limits).  `substitutes` maps an
 * equipment version to another to use instead; `done` and `running` (step id -> seconds already done) replan from now.
 */
export async function prepare(store, of, { kitchen = null, scale = '1', cooks = null, style = 'just-in-time', substitutes = {}, done = [], running = {} } = {}) {
  const vid = await versionOf(store, of);
  const view = await store.getVersion(vid);
  if (view.state !== 'ready' || !['recipe', 'menu'].includes(view.body.type)) throw new PrepareError('only a recipe or a menu can be planned');
  const top = view.body, s0 = Q.of(scale);
  const R = await loadReference(store);
  const members = {};
  for (const m of [...(top.members || [])].sort((a, b) => byStr(a.mkey, b.mkey))) {
    let mvid = m.recipe;
    if (!VID.test(mvid)) { const l = await store.getLineage(mvid); mvid = l && l.heads.length ? l.heads[l.heads.length - 1] : null; }
    const mview = mvid && await store.getVersion(mvid);
    if (!mview || mview.state !== 'ready') continue;
    members[m.mkey] = new Inst(m.mkey + '.', mview.body, Q.of(m.scale ?? '1').mul(s0));
  }
  const insts = [...Object.values(members), new Inst('', top, s0, members)];
  const scopes = [...(kitchen ? [kitchen.id] : []), R.uid];
  const now = (await store.environment()).now();
  const kinds = await kitchenKinds(store, kitchen, scopes);
  const diagnostics = [];

  // ---- tasks, in input order
  const tasks = [];
  for (const inst of insts) {
    for (const s of inst.steps) {
      const sc = s.scaling || {}, act = Math.min(s.active || 0, s.duration);
      const active = scaledSeconds(act, inst.scale, sc.active ?? DEFAULT_ACTIVE), passive = scaledSeconds(s.duration - act, inst.scale, sc.passive ?? DEFAULT_PASSIVE);
      const after = [...new Set((s.in || []).map(i => inst.producerOf(i)).filter(Boolean))].sort(byStr);
      const t = { id: inst.tid(s.pkey), duration: active + passive, after };
      if (active) { t.active = active; if ((s.cooks ?? 1) !== 1) t.cooks = s.cooks; }
      if (s.auto) t.auto = true;
      if (s.name) t.name = s.name;
      tasks.push(t);
    }
  }

  // ---- allocations: chains, capacity planning, rounds
  const rounds = new Map(tasks.map(t => [t.id, 1]));
  const plans = [];
  for (const inst of insts) {
    for (const s of inst.steps) {
      for (const a of s.equipment || []) {
        let eq = substitutes[a.equipment] ?? a.equipment;
        if (!VID.test(eq) && UUID.test(eq)) { const l = await store.getLineage(eq); eq = l && l.heads.length ? l.heads[l.heads.length - 1] : eq; }
        const canon = VID.test(eq) ? await resolveThrough(store, eq, scopes) : eq;
        const chain = chainOf(inst, s, a), aid = inst.prefix + a.akey;
        if (!(canon in kinds)) {
          if (kitchen) {
            const row = VID.test(eq) ? await store.db.get('versions', eq) : null;
            diagnostics.push({ code: 'missing-equipment', alloc: aid, equipment: eq, name: row ? row.name || '?' : '?' });
          }
          continue;
        }
        const caps = kinds[canon].units.map(u => (u.capacity === null ? INF : u.capacity));
        const count = a.count ?? 1, base = a.load ?? 1, raw = {};
        for (const tid of chain) {
          const st = inst.byKey.get(tid), w = (st.loads || {})[a.akey] ?? base, el = (st.scaling || {}).load ?? DEFAULT_LOAD;
          raw[tid] = count * scaledLoad(w, inst.scale, el);
        }
        const peak = Math.max(...Object.values(raw));
        const ids = chain.map(t => inst.tid(t));
        if (caps.every(c => c === INF)) {
          plans.push({ alloc: aid, kind: canon, count: Math.min(count, caps.length), state: a.state || {}, chain: ids, rounds: Object.fromEntries(ids.map(i => [i, 1])), slots: {} });
          continue;
        }
        let k = caps.length;
        for (let i = 1; i <= caps.length; i++) if (caps.slice(0, i).reduce((x, y) => x + y, 0) >= peak) { k = i; break; }
        const n = Math.min(Math.max(count, k), caps.length), capN = caps.slice(0, n).reduce((x, y) => x + y, 0);
        const r = Object.fromEntries(chain.map(t => [t, raw[t] && capN !== INF ? Math.max(1, Math.ceil(raw[t] / capN)) : 1]));
        plans.push({ alloc: aid, kind: canon, count: n, state: a.state || {}, chain: ids, slots: Object.fromEntries(chain.map(t => [inst.tid(t), raw[t]])),
          rounds: Object.fromEntries(chain.map(t => [inst.tid(t), r[t]])), caps: caps.slice(0, n), capN });
        for (const t of chain) {
          rounds.set(inst.tid(t), Math.max(rounds.get(inst.tid(t)), r[t]));
          if (r[t] > 1) diagnostics.push({ code: 'in-series', step: inst.tid(t), rounds: r[t], kind: canon, load: raw[t], capacity: capN });
        }
      }
    }
  }

  // ---- split steps done in series, and rewrite everything that names them
  const idsOf = new Map([...rounds].map(([tid, n]) => [tid, [tid, ...Array.from({ length: n - 1 }, (_, j) => `${tid}~${j + 2}`)]]));
  const outTasks = [];
  for (const t of tasks) {
    const parts = idsOf.get(t.id);
    parts.forEach((pid, j) => {
      const u = { ...t, id: pid };
      u.after = j === 0 ? t.after.map(q => idsOf.get(q).slice(-1)[0]).sort(byStr) : [parts[j - 1]];
      if (parts.length > 1) u.step = t.id;
      outTasks.push(u);
    });
  }
  const allocs = plans.map(pl => {
    const chain = pl.chain.flatMap(t => idsOf.get(t)), loads = {};
    for (const t of pl.chain) {
      let remaining = pl.slots[t] ?? 0;
      for (const part of idsOf.get(t)) {
        if (pl.caps) { const take = Math.min(remaining, pl.capN); remaining -= take; loads[part] = waterFill(pl.caps, take); } else loads[part] = 1;
      }
    }
    return { id: pl.alloc, kind: pl.kind, count: pl.count, ...(Object.keys(pl.state).length ? { state: pl.state } : {}), chain, loads };
  });
  const holds = [];
  for (const inst of insts) {
    for (const f of inst.foods.values()) {
      if ('max_hold' in f && inst.producer.has(f.pkey) && inst.consumer.has(f.pkey)) {
        holds.push({ food: inst.prefix + f.pkey, producer: idsOf.get(inst.tid(inst.producer.get(f.pkey))).slice(-1)[0], consumer: idsOf.get(inst.tid(inst.consumer.get(f.pkey)))[0], max: f.max_hold });
      }
    }
  }
  const used = new Set(allocs.map(a => a.kind));
  let problem = {
    cooks: cooksOf(kitchen, now, cooks), kinds: Object.fromEntries(Object.entries(kinds).filter(([k]) => used.has(k))), tasks: outTasks, allocs, holds, style,
    diagnostics: diagnostics.sort((a, b) => byStr(a.code, b.code) || byStr(a.step ?? a.alloc, b.step ?? b.alloc)),
  };
  if (done.length || Object.keys(running).length) problem = replan(problem, new Set(done), running);
  return problem;
}

/** The problem for what is left: done steps are dropped, running ones are pinned at 0 with what remains, allocations already held are taken at 0. */
function replan(p, done, running) {
  const gone = new Set(p.tasks.filter(t => done.has(t.step ?? t.id)).map(t => t.id));
  const tasks = [];
  for (const t of p.tasks) {
    if (gone.has(t.id)) continue;
    const u = { ...t, after: (t.after || []).filter(q => !gone.has(q)) };
    const step = t.step ?? t.id;
    if (step in running && t.id === step) {
      const elapsed = running[step], remainingActive = Math.max(0, (t.active || 0) - elapsed);
      u.duration = Math.max(0, t.duration - elapsed);
      if (remainingActive) u.active = remainingActive; else { delete u.active; delete u.cooks; }
      u.pin = 0;
    }
    tasks.push(u);
  }
  const alive = new Set(tasks.map(t => t.id)), allocs = [];
  for (const a of p.allocs) {
    const chain = a.chain.filter(c => alive.has(c));
    if (!chain.length) continue;
    const b = { ...a, chain, loads: Object.fromEntries(Object.entries(a.loads).filter(([k]) => alive.has(k))) };
    if (gone.has(a.chain[0])) { const lastDone = a.chain.filter(c => gone.has(c)).slice(-1)[0]; b.held = true; b.load_now = a.loads[lastDone]; }
    allocs.push(b);
  }
  return { ...p, tasks, allocs, holds: p.holds.filter(h => alive.has(h.producer) && alive.has(h.consumer)), style: 'asap' };
}
