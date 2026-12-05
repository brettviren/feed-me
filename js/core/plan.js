// The timeline solver (docs/design/derived-plans.md 3): when each step of a recipe or menu starts, given the cooks and the equipment of a kitchen.  A port of
// feed_me/plan.py, held to it by tests/vectors/plan.json and prepare.json (every start, unit assignment and diagnostic must be equal).
//
// `solve` is a pure function of a *problem*, plain JSON built by store/planning.js: no store, no clock, no randomness.  Times are integer seconds, state values exact
// rationals, and every choice has a tie rule that ends in the input order.  A plan is always produced: what cannot be satisfied is relaxed and reported.  DOM-free.

import { Q } from './ratio.js';

export class PlanError extends Error {}

const INF = Infinity;
const cmpStr = (a, b) => (a < b ? -1 : a > b ? 1 : 0);

class Alloc {
  constructor(a, kinds) {
    this.id = a.id; this.kind = a.kind;
    this.state = Object.fromEntries(Object.entries(a.state || {}).map(([k, v]) => [k, Q.of(v)]));
    this.chain = [...a.chain];
    this.held = !!a.held;
    const units = (kinds[a.kind] || { units: [] }).units;
    this.caps = units.map(u => (u.capacity === null || u.capacity === undefined ? INF : u.capacity));
    this.tracked = units.some(u => u.capacity !== null && u.capacity !== undefined);
    this.n = this.caps.length ? Math.max(1, Math.min(a.count ?? 1, this.caps.length)) : 0;
    const dflt = a.load ?? 1, raw = a.loads || {};
    this.shares = Object.fromEntries(this.chain.map(t => [t, this.share(t in raw ? raw[t] : dflt)]));
    this.now = this.share(a.load_now ?? 0);
    const base = [...Object.values(this.shares), ...(this.held ? [this.now] : [])];
    this.peak = base.length ? Array.from({ length: this.n }, (_, i) => Math.max(...base.map(s => s[i]))) : Array(this.n).fill(0);
  }

  share(v) {
    const out = Number.isInteger(v) ? Array(this.n).fill(v) : [...v].slice(0, this.n);
    while (out.length < this.n) out.push(0);
    return out;
  }

  reversed() { const r = Object.create(Alloc.prototype); Object.assign(r, this); r.chain = [...this.chain].reverse(); return r; }
}

const compatible = (a, b, tol) => Object.entries(a).every(([k, v]) => !(k in b) || v.sub(b[k]).abs().le(tol[k] || Q.of(0)));

class Instance {
  constructor(tasks, allocs, kinds, cooks, reverse) {
    this.ids = tasks.map(t => t.id);
    this.idx = new Map(tasks.map((t, i) => [t.id, i]));
    this.dur = new Map(tasks.map(t => [t.id, t.duration]));
    this.cookLen = new Map(tasks.map(t => [t.id, Math.min(t.active || 0, t.duration)]));
    this.cookOff = new Map(this.ids.map(i => [i, reverse ? this.dur.get(i) - this.cookLen.get(i) : 0]));
    this.cooks = new Map(tasks.map(t => [t.id, Math.min(t.cooks ?? (this.cookLen.get(t.id) ? 1 : 0), cooks)]));
    const fwd = new Map(tasks.map(t => [t.id, [...(t.after || [])]]));
    const succ = new Map(this.ids.map(i => [i, []]));
    for (const [i, ps] of fwd) for (const q of ps) succ.get(q).push(i);
    this.preds = reverse ? new Map(this.ids.map(i => [i, [...succ.get(i)]])) : fwd;
    this.succs = new Map(this.ids.map(i => [i, []]));
    for (const [i, ps] of this.preds) for (const q of ps) this.succs.get(q).push(i);
    this.allocs = allocs.map(a => (reverse ? a.reversed() : a));
    this.pin = new Map(tasks.filter(t => 'pin' in t).map(t => [t.id, t.pin]));
    this.kinds = kinds; this.cookTotal = cooks; this.key = null;
  }

  bottomLevels() {
    const bl = new Map();
    const level = i => {
      if (!bl.has(i)) bl.set(i, this.dur.get(i) + Math.max(0, ...this.succs.get(i).map(level)));
      return bl.get(i);
    };
    for (const i of this.ids) level(i);
    return bl;
  }
}

function checkAcyclic(tasks) {
  const ids = new Set(tasks.map(t => t.id));
  if (ids.size !== tasks.length) throw new PlanError('task ids must be unique');
  for (const t of tasks) for (const q of t.after || []) if (!ids.has(q)) throw new PlanError(`${t.id} comes after unknown task ${q}`);
  const by = new Map(tasks.map(t => [t.id, t.after || []])), state = new Map();
  const visit = i => {
    if (state.get(i) === 1) throw new PlanError(`the tasks form a cycle through ${i}`);
    if (state.get(i) === 2) return;
    state.set(i, 1);
    for (const q of by.get(i)) visit(q);
    state.set(i, 2);
  };
  for (const i of by.keys()) visit(i);
}

/** Place every task: `{start, assigned, left}` in this instance's own time (`left` are the tasks that could never start: a deadlock). */
function schedule(inst, now = 0) {
  const { kinds } = inst, K = inst.cookTotal;
  const start = new Map(), end = new Map(), windows = [], holds = new Map(), onUnit = new Map(), assigned = new Map();
  const byId = new Map(inst.allocs.map(a => [a.id, a]));
  const inChain = new Map();
  for (const a of inst.allocs) a.chain.forEach((tid, pos) => { if (!inChain.has(tid)) inChain.set(tid, []); inChain.get(tid).push([a, pos]); });
  const tolerance = Object.fromEntries(Object.entries(kinds).map(([k, kv]) => [k, Object.fromEntries(Object.entries(kv.tolerance || {}).map(([s, v]) => [s, Q.of(v)]))]));
  const ukey = (kind, u) => `${kind}\u0000${u}`;
  const holders = (kind, u) => onUnit.get(ukey(kind, u)) || [];
  const used = (kind, unit, exclude = null) => holders(kind, unit).filter(h => h !== exclude).reduce((s, h) => s + holds.get(h).share[holds.get(h).units.indexOf(unit)], 0);

  const cooksOk = (tid, t) => {
    const n = inst.cooks.get(tid), length = inst.cookLen.get(tid);
    if (!n || !length) return true;
    const lo = t + inst.cookOff.get(tid), hi = lo + length;
    const points = new Set([lo, ...windows.filter(w => lo < w[0] && w[0] < hi).map(w => w[0])]);
    return [...points].every(p => windows.filter(w => w[0] <= p && p < w[1]).reduce((s, w) => s + w[2], 0) + n <= K);
  };

  const pickUnits = (a, share) => {
    const chosen = new Map(), taken = new Set();
    const order = Array.from({ length: a.n }, (_, i) => i).sort((x, y) => (a.peak[y] - a.peak[x]) || (x - y));
    for (const i of order) {
      let found = false;
      for (let u = 0; u < a.caps.length; u++) {
        const cap = a.caps[u];
        if (taken.has(u) || cap < a.peak[i] || used(a.kind, u) + share[i] > cap) continue;
        if (holders(a.kind, u).some(h => !compatible(a.state, byId.get(h).state, tolerance[a.kind]))) continue;
        chosen.set(i, u); taken.add(u); found = true;
        break;
      }
      if (!found) return null;
    }
    return Array.from({ length: a.n }, (_, i) => chosen.get(i));
  };

  const take = (a, units, share) => {
    holds.set(a.id, { units, share: [...share] });
    for (const u of units) { const k = ukey(a.kind, u); if (!onUnit.has(k)) onUnit.set(k, []); onUnit.get(k).push(a.id); }
    assigned.set(a.id, units);
  };
  const record = (tid, t) => {
    start.set(tid, t); end.set(tid, t + inst.dur.get(tid));
    if (inst.cooks.get(tid) && inst.cookLen.get(tid)) { const lo = t + inst.cookOff.get(tid); windows.push([lo, lo + inst.cookLen.get(tid), inst.cooks.get(tid)]); }
  };
  const drop = (a) => {
    for (const u of holds.get(a.id).units) { const l = onUnit.get(ukey(a.kind, u)); l.splice(l.indexOf(a.id), 1); }
    holds.delete(a.id);
  };

  const tryStart = (tid, t) => {
    if (!cooksOk(tid, t)) return false;
    const undo = [];
    let ok = true;
    for (const [a, pos] of inChain.get(tid) || []) {
      if (!a.tracked) continue;
      const share = a.shares[tid];
      if (pos === 0 && !holds.has(a.id)) {
        const units = pickUnits(a, share);
        if (units === null) { ok = false; break; }
        take(a, units, share);
        undo.push(['new', a]);
      } else if (holds.has(a.id)) {
        const h = holds.get(a.id);
        if (h.units.some((u, i) => share[i] > h.share[i] && used(a.kind, u, a.id) + share[i] > a.caps[u])) { ok = false; break; }
        undo.push(['load', a, [...h.share]]);
        h.share = [...share];
      }
    }
    if (!ok) {
      for (const [kind, a, old] of undo.reverse()) {
        if (kind === 'new') { drop(a); assigned.delete(a.id); } else holds.get(a.id).share = old;
      }
      return false;
    }
    record(tid, t);
    return true;
  };

  const release = t => {
    for (const aid of [...holds.keys()]) {
      const a = byId.get(aid), last = a.chain[a.chain.length - 1];
      if (end.has(last) && end.get(last) <= t) drop(a);
    }
  };

  const todo = new Set(inst.ids);
  let t = now;
  for (const a of inst.allocs) if (a.held && a.tracked) take(a, Array.from({ length: a.n }, (_, i) => i), a.now);
  for (const x of [...inst.ids].filter(i => inst.pin.has(i)).sort((p, q) => inst.idx.get(p) - inst.idx.get(q))) {
    record(x, inst.pin.get(x));
    for (const [a] of inChain.get(x) || []) {
      if (!a.tracked) continue;
      if (!holds.has(a.id)) take(a, Array.from({ length: a.n }, (_, i) => i), a.shares[x]); else holds.get(a.id).share = [...a.shares[x]];
    }
    todo.delete(x);
  }
  while (todo.size) {
    let progress = true;
    while (progress) {
      progress = false;
      release(t);
      const ready = [...todo].filter(x => inst.preds.get(x).every(q => end.has(q) && end.get(q) <= t)).sort(inst.key);
      for (const x of ready) if (tryStart(x, t)) { todo.delete(x); progress = true; break; }
    }
    if (!todo.size) break;
    const later = [...[...end.values()].filter(e => e > t), ...windows.filter(w => w[1] > t).map(w => w[1])];
    if (!later.length) break;
    t = Math.min(...later);
  }
  return { start, assigned, left: [...todo].sort((p, q) => inst.idx.get(p) - inst.idx.get(q)) };
}

function run(p, kinds, relaxed) {
  const { tasks } = p, K = p.cooks;
  const shown = Object.fromEntries(Object.entries(kinds).map(([k, v]) => [k, relaxed.has(k) ? { units: v.units.map(() => ({ capacity: null })), tolerance: v.tolerance || {} } : v]));
  const allocs = (p.allocs || []).map(a => new Alloc(a, shown));
  const fwd = new Instance(tasks, allocs, shown, K, false);
  const level = fwd.bottomLevels();
  fwd.key = (a, b) => (level.get(b) - level.get(a)) || (fwd.idx.get(a) - fwd.idx.get(b));
  const now = p.now || 0;
  const f = schedule(fwd, now);
  if (f.left.length) return { left: f.left };
  const dur = fwd.dur;
  const span = Math.max(now, ...[...f.start.keys()].map(i => f.start.get(i) + dur.get(i)));
  let result = { start: f.start, units: f.assigned, makespan: span - now };
  if ((p.style || 'just-in-time') === 'just-in-time' && !fwd.pin.size && !allocs.some(a => a.held)) {
    const rev = new Instance(tasks, allocs, shown, K, true);
    const fs = f.start;
    rev.key = (a, b) => ((fs.get(b) + dur.get(b)) - (fs.get(a) + dur.get(a))) || (fs.get(b) - fs.get(a)) || (rev.idx.get(a) - rev.idx.get(b));
    const r = schedule(rev, 0);
    if (!r.left.length) {
      const m2 = Math.max(0, ...[...r.start.keys()].map(i => r.start.get(i) + dur.get(i)));
      if (m2 <= span - now) result = { start: new Map([...r.start].map(([i, s]) => [i, m2 - s - dur.get(i)])), units: r.assigned, makespan: m2 };
    }
  }
  return { ...result, left: [] };
}

/** The plan for a problem (derived-plans.md 3.5): `plan` (session.plan), `starts`, `makespan`, `critical_path`, `units`, the cook measures and `diagnostics`. */
export function solve(problem) {
  const p = problem, { tasks } = p, K = p.cooks;
  checkAcyclic(tasks);
  const kinds = Object.fromEntries(Object.entries(p.kinds || {}).map(([k, v]) => [k, { units: [...v.units], tolerance: v.tolerance || {} }]));
  const diagnostics = [];
  for (const t of tasks) {
    const need = t.cooks ?? (Math.min(t.active || 0, t.duration) ? 1 : 0);
    if (need > K) diagnostics.push({ code: 'too-many-cooks', task: t.id, needs: need, have: K });
  }
  let relaxed = new Set();
  let r = run(p, kinds, relaxed);
  if (r.left.length) {
    const stuck = (p.allocs || []).filter(a => a.kind in kinds && a.chain.some(c => r.left.includes(c))).map(a => a.kind);
    relaxed = new Set(stuck.length ? stuck : Object.keys(kinds));
    diagnostics.push({ code: 'deadlock', tasks: r.left, kinds: [...relaxed].sort() });
    r = run(p, kinds, relaxed);
    if (r.left.length) throw new PlanError(`cannot schedule ${r.left}`);
  }
  const { start, units, makespan } = r;
  const idx = new Map(tasks.map((t, i) => [t.id, i])), dur = new Map(tasks.map(t => [t.id, t.duration]));
  const stepOf = new Map(tasks.map(t => [t.id, t.step ?? t.id]));
  const auto = new Set(tasks.filter(t => t.auto).map(t => stepOf.get(t.id)));
  const groups = new Map();
  for (const t of tasks) { const s = stepOf.get(t.id); if (!groups.has(s)) groups.set(s, []); groups.get(s).push(t.id); }
  const plan = [];
  for (const [step, members] of groups) {
    if (auto.has(step)) continue;
    const s = Math.min(...members.map(m => start.get(m))), e = Math.max(...members.map(m => start.get(m) + dur.get(m)));
    plan.push({ step, start: s, duration: e - s, i: idx.get(members[0]) });
  }
  plan.sort((a, b) => (a.start - b.start) || (a.i - b.i));
  const planOut = plan.map(({ step, start: s, duration }) => ({ step, start: s, duration }));
  const critical = Math.max(0, ...new Instance(tasks, [], kinds, K, false).bottomLevels().values());
  const windows = tasks.filter(t => Math.min(t.active || 0, t.duration) > 0).map(t => [start.get(t.id), start.get(t.id) + Math.min(t.active || 0, t.duration), Math.min(t.cooks ?? 1, K)]);
  const cookSeconds = windows.reduce((s, [lo, hi, n]) => s + (hi - lo) * n, 0);
  const span = windows.length ? Math.max(...windows.map(w => w[1])) - Math.min(...windows.map(w => w[0])) : 0;
  const efficiency = span ? Math.floor((cookSeconds * 1000 * 2 + K * span) / (2 * K * span)) : 0;
  for (const h of p.holds || []) {
    const waited = start.get(h.consumer) - (start.get(h.producer) + dur.get(h.producer));
    if (waited > h.max) diagnostics.push({ code: 'hold-exceeded', food: h.food, producer: h.producer, consumer: h.consumer, max: h.max, waited });
  }
  for (const d of p.diagnostics || []) diagnostics.push(d);
  const label = d => String(d.task ?? d.step ?? d.food ?? d.alloc ?? '');
  diagnostics.sort((a, b) => cmpStr(a.code, b.code) || cmpStr(label(a), label(b)));
  const startsOut = {};
  for (const t of [...tasks]) startsOut[t.id] = start.get(t.id);
  const unitsOut = {};
  for (const k of [...units.keys()].sort(cmpStr)) unitsOut[k] = units.get(k);
  return { plan: planOut, starts: startsOut, makespan, critical_path: critical, units: unitsOut, cook_seconds: cookSeconds, span, efficiency, diagnostics };
}
