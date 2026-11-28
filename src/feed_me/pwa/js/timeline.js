// Prep timeline generation: schedule the steps of several recipes against each
// other, working backwards from the moment the meal is ready.  Pure functions.
//
// Meal prep is a Resource-Constrained Project Scheduling Problem: every step is a task
// with a duration (hands-on `active` minutes done by one cook, then unattended `wait`),
// dependencies (`after`), and claims on equipment, which has a number of units, a
// capacity per unit and sometimes an environment (an oven's temperature) that every
// use overlapping on that unit must share.  The backend solves it exactly with CP-SAT
// (feed_me/solver.py); `scheduleBackward` here is the offline fallback.
import { aheadSet, scaleOf } from './model.js';

// Kitchen defaults, as in catalog/equipment.json: units, what each holds at once, environment keys.
// Equipment not listed here is not a constraint (knives, boards, whisks).
export const DEFAULT_RESOURCES = {
  oven: { count: 1, capacity: 2, env: ['temp_c'] }, 'toaster-oven': { count: 1, capacity: 1, env: ['temp_c'] },
  'air-fryer': { count: 1, capacity: 1, env: ['temp_c'] }, microwave: { count: 1, capacity: 1 },
  stovetop: { count: 4, capacity: 1 }, 'induction-cooktop': { count: 1, capacity: 1 },
  'stand-mixer': { count: 1, capacity: 1 }, blender: { count: 1, capacity: 1 }, 'food-processor': { count: 1, capacity: 1 },
  'rice-cooker': { count: 1, capacity: 1 }, 'dutch-oven': { count: 1, capacity: 1 }, saucepan: { count: 2, capacity: 1 },
  skillet: { count: 1, capacity: 1 }, 'sheet-pan': { count: 2, capacity: 1 }, 'baking-dish': { count: 2, capacity: 1 },
  'mixing-bowl': { count: 4, capacity: 1 }, 'cutting-board': { count: 2, capacity: 1 },
};
export const TEMP_TOLERANCE_C = 10;

const capKey = (ref) => String(ref).split(':').pop();

/** Resources from equipment entities (catalog or the user's own) and the kitchen's {slug: {count, capacity}} overrides. */
export function resourcesFrom(equipment = [], overrides = {}) {
  const out = {};
  for (const e of equipment) if (e?.count) out[capKey(e.id)] = { count: +e.count, capacity: +(e.capacity || 1), env: e.env || [] };
  for (const [k, o] of Object.entries(overrides || {})) {
    const base = out[k] || { count: 1, capacity: 1, env: [] };
    out[k] = { ...base, ...(o.count ? { count: Math.max(1, +o.count) } : {}), ...(o.capacity ? { capacity: Math.max(1, +o.capacity) } : {}) };
  }
  return out;
}

/** The first oven temperature in a step's text, in Celsius (Celsius preferred when both are given).  As steps.guess_temp_c. */
export function guessTempC(text) {
  const found = [...String(text).matchAll(/(\d{2,3})\s*°?\s*(C|F)\b/gi)].map((m) => [+m[1], m[2].toUpperCase()]);
  const c = found.find(([n, u]) => u === 'C' && n >= 30 && n <= 300);
  if (c) return c[0];
  const f = found.find(([n, u]) => u === 'F' && n >= 90 && n <= 575);
  return f ? Math.round((f[0] - 32) * 5 / 9 / 5) * 5 : null;
}

/** Can two uses of one unit, in environments a and b, overlap?  Unknown never shares.  As steps.env_compatible. */
export function envCompatible(a, b) {
  if (!a || !b) return false;
  const ka = Object.keys(a).sort(), kb = Object.keys(b).sort();
  if (ka.join() !== kb.join()) return false;
  return ka.every((k) => (typeof a[k] === 'number' && typeof b[k] === 'number' ? Math.abs(a[k] - b[k]) <= TEMP_TOLERANCE_C : a[k] === b[k]));
}

export const fmtTemp = (c) => (c == null ? '' : `${c}°C / ${Math.round(((c * 9) / 5 + 32) / 5) * 5}°F`);
export const envLabel = (env) => (env?.temp_c != null ? fmtTemp(env.temp_c) : '');

/** Active time grows slowly with portions; waiting time doesn't grow at all. */
export function timeScale(scale) {
  return Math.max(0.8, Math.pow(scale, 0.4));
}

/** {dep task id: minutes} from a step's start_within ({step id: minutes}, or a number for every step it follows). */
function startWithinOf(s, rid) {
  const w = s.start_within;
  const pairs = Number.isFinite(w) ? (s.after || []).map((a) => [a, w]) : w && typeof w === 'object' ? Object.entries(w).filter(([, v]) => Number.isFinite(v)) : [];
  return pairs.length ? Object.fromEntries(pairs.map(([a, v]) => [`${rid}:${a}`, v])) : null;
}

function buildTasks(plan, adjust, resources) {
  const tasks = [];
  const seen = new Map();
  for (const { recipe, portions } of plan) {
    const n = (seen.get(recipe.id) || 0) + 1;
    seen.set(recipe.id, n);
    const rid = n > 1 ? `${recipe.id}#${n}` : recipe.id;
    const f = timeScale(scaleOf(recipe, portions));
    for (const s of recipe.steps || []) {
      let active = (s.active || 0) * f;
      let wait = s.wait || 0;
      const adj = adjust?.(recipe.id, s.id);
      if (adj != null && active + wait > 0) {
        const k = adj / (active + wait);
        active *= k;
        wait *= k;
      }
      const eq = [...new Set((s.equipment || []).map(capKey))];
      const env = {};
      for (const e of eq) {
        const given = s.env?.[e];
        if (given && Object.keys(given).length) env[e] = { ...given };
        else if (resources[e]?.env?.includes('temp_c')) { const t = guessTempC(s.text); if (t) env[e] = { temp_c: t }; }
      }
      tasks.push({
        id: `${rid}:${s.id}`, key: `${recipe.id}:${s.id}`, recipe: recipe.id, recipeName: recipe.name, step: s.id,
        text: s.text, active: Math.max(0, Math.round(active)), wait: Math.max(0, Math.round(wait)),
        deps: (s.after || []).map((a) => `${rid}:${a}`), eq, env, load: { ...(s.load || {}) },
        uses: s.uses || [], makes: s.makes || '', startWithin: startWithinOf(s, rid), ahead: s.ahead || 0, group: rid, _recipe: recipe, _rid: rid,
      });
    }
  }
  // a step that states no oven temperature is at the one of the steps it continues (the preheat before a bake)
  for (const c of claimsOf(tasks, resources)) {
    if (c.env) for (const id of c.tasks) { const t = tasks.find((x) => x.id === id); if (!t.env[c.eq]) t.env[c.eq] = { ...c.env }; }
  }
  return tasks;
}

/**
 * Group the equipment uses of tasks into claims: one unit held from its first use to its last.  Within one
 * recipe instance a step using E joins the claim of its nearest earlier steps using E (looking through steps
 * that do not use E) when E is in the same environment (or one of them states none, and so is taken to be in the
 * other's).  Only constrained equipment makes claims.
 * As steps.claims on the backend.  Returns [{eq, tasks: [ids], env, load}].
 */
export function claimsOf(tasks, resources) {
  const byId = new Map(tasks.map((t) => [t.id, t]));
  const parent = new Map();
  const key = (id, e) => `${id}\u0000${e}`;
  const find = (x) => { while (parent.get(x) !== x) { parent.set(x, parent.get(parent.get(x))); x = parent.get(x); } return x; };
  for (const t of tasks) for (const e of t.eq) if (resources[e]?.count) parent.set(key(t.id, e), key(t.id, e));
  for (const t of tasks) {
    for (const e of t.eq) {
      if (!parent.has(key(t.id, e))) continue;
      const seen = new Set();
      const stack = [...t.deps];
      while (stack.length) {
        const d = stack.pop();
        if (seen.has(d) || !byId.has(d)) continue;
        seen.add(d);
        const p = byId.get(d);
        if (p.group !== t.group) continue;
        if (p.eq.includes(e)) {
          const a = p.env?.[e], b = t.env?.[e];
          if (!resources[e].env?.length || !a || !b || envCompatible(a, b)) parent.set(find(key(t.id, e)), find(key(p.id, e)));
        } else stack.push(...p.deps);
      }
    }
  }
  const groups = new Map();
  for (const k of parent.keys()) {
    const r = find(k);
    if (!groups.has(r)) groups.set(r, []);
    groups.get(r).push(k);
  }
  return [...groups.values()].map((keys) => {
    const e = keys[0].split('\u0000')[1];
    const ids = keys.map((k) => k.split('\u0000')[0]);
    const env = ids.map((i) => byId.get(i).env?.[e]).find(Boolean) || null;
    const load = Math.max(...ids.map((i) => byId.get(i).load?.[e] ?? 1));
    return { eq: e, tasks: ids, env, load };
  });
}

/**
 * Backward list scheduling.  Every task ends no later than the start of what depends on it, each cook does one
 * hands-on thing at a time, and every equipment claim sits on one unit whose capacity and environment it respects.
 * Returns Map(id -> {start, end, cook, units}) in minutes relative to the deadline (<= 0).
 */
export function scheduleBackward(tasks, { cooks = 1, resources = DEFAULT_RESOURCES } = {}) {
  const byId = new Map(tasks.map((t) => [t.id, t]));
  const succ = new Map(tasks.map((t) => [t.id, []]));
  for (const t of tasks) for (const d of t.deps) if (byId.has(d)) succ.get(d).push(t.id);
  const dur = (t) => t.active + t.wait;
  const head = new Map();
  const headOf = (t, stack = new Set()) => {
    if (head.has(t.id)) return head.get(t.id);
    if (stack.has(t.id)) return dur(t);
    stack.add(t.id);
    const v = dur(t) + Math.max(0, ...t.deps.filter((d) => byId.has(d)).map((d) => headOf(byId.get(d), stack)));
    stack.delete(t.id);
    head.set(t.id, v);
    return v;
  };
  tasks.forEach((t) => headOf(t));

  // interchangeable pieces that each hold one thing (sheet pans, saucepans) form a pool, numbered afterwards
  const pooled = (r) => (r.count || 1) > 1 && (r.capacity || 1) === 1 && !r.env?.length;
  resources = Object.fromEntries(Object.entries(resources).map(([k, r]) => [k, pooled(r) ? { ...r, count: 1, capacity: r.count, pooled: r.count } : r]));
  const claims = claimsOf(tasks, resources);
  const claimsOfTask = new Map(tasks.map((t) => [t.id, []]));
  for (const c of claims) {
    c.demand = Math.min(c.load, resources[c.eq].capacity || 1);
    c.unit = null; c.s = null; c.e = null;
    for (const id of c.tasks) claimsOfTask.get(id).push(c);
  }
  const onUnit = new Map(); // `${eq}#${unit}` -> [claim]
  const unitFree = (c, u, s, e) => {
    const res = resources[c.eq];
    const others = (onUnit.get(`${c.eq}#${u}`) || []).filter((o) => o !== c && o.s < e && s < o.e);
    if (others.some((o) => res.env?.length && !envCompatible(o.env, c.env))) return false;
    if (!c.demand) return true;
    const pts = new Set([s]);
    for (const o of others) { if (o.s > s) pts.add(o.s); }
    for (const p of pts) {
      const used = others.filter((o) => o.s <= p && p < o.e).reduce((a, o) => a + o.demand, 0);
      if (used + c.demand > (res.capacity || 1)) return false;
    }
    return true;
  };
  const span = (c, s, e) => (c.s == null ? [s, e] : [Math.min(c.s, s), Math.max(c.e, e)]);
  const pickUnits = (t, s, e, relaxed) => {
    const out = [];
    for (const c of claimsOfTask.get(t.id)) {
      const [cs, ce] = relaxed && c.s != null ? [Math.min(c.s, s), c.e] : span(c, s, e);
      const units = c.unit != null ? [c.unit] : [...Array(Math.max(1, resources[c.eq].count || 1)).keys()];
      const u = units.find((k) => unitFree(c, k, cs, ce));
      if (u == null) return null;
      out.push([c, u, cs, ce]);
    }
    return out;
  };
  const cookBusy = Array.from({ length: Math.max(1, cooks) }, () => []); // per cook: [start, end)
  const cookFree = (s, e) => cookBusy.findIndex((list) => !list.some(([a, b]) => a < e && s < b));

  const pending = new Map(tasks.map((t) => [t.id, succ.get(t.id).length]));
  const placed = new Map();
  const ready = tasks.filter((t) => pending.get(t.id) === 0);
  const done = new Set();
  const limit = tasks.reduce((a, t) => a + dur(t), 0) + 60;
  // a step whose equipment session (oven at a temperature, a pan holding food) is already partly placed goes first,
  // so nothing else slips into the middle of the session
  const open = (t) => claimsOfTask.get(t.id).some((c) => c.s != null);
  while (ready.length) {
    ready.sort((a, b) => open(b) - open(a) || head.get(b.id) - head.get(a.id));
    const t = ready.shift();
    let latest = 0;
    for (const sId of succ.get(t.id)) latest = Math.min(latest, placed.get(sId).start);
    const d = dur(t);
    let end = latest;
    let cook = null;
    let units = [];
    // a step that must follow at once (start_within) is placed before the steps it follows, so check ahead that
    // one of them will still fit just before it
    const tight = Object.keys(t.startWithin || {}).map((x) => byId.get(x)).filter(Boolean);
    const fitsBefore = (start) => tight.every((p) => {
      for (let e = start; e >= start - t.startWithin[p.id]; e--) {
        const s0 = e - dur(p);
        if (p.active > 0 && cookFree(s0, s0 + p.active) < 0) continue;
        if (pickUnits(p, s0, e, true)) return true;
      }
      return false;
    });
    for (const pass of ['strict', 'unheld', 'any']) { // then give up holding units through sessions, then the look-ahead
      for (end = latest; end > latest - limit; end--) {
        const start = end - d;
        cook = t.active > 0 ? cookFree(start, start + t.active) : null;
        if (t.active > 0 && cook < 0) continue;
        units = pickUnits(t, start, end, pass !== 'strict');
        if (units && (pass === 'any' || fitsBefore(start))) break;
        units = null;
      }
      if (units) break;
    }
    const start = end - d;
    if (t.active > 0 && cook >= 0) cookBusy[cook].push([start, start + t.active]);
    const unitOf = {};
    for (const [c, u, cs, ce] of units || []) {
      if (c.unit == null) { c.unit = u; (onUnit.get(`${c.eq}#${u}`) || onUnit.set(`${c.eq}#${u}`, []).get(`${c.eq}#${u}`)).push(c); }
      c.s = cs; c.e = ce;
      unitOf[c.eq] = u;
    }
    placed.set(t.id, { start, end, cook: cook != null && cook >= 0 ? cook : null, units: unitOf });
    done.add(t.id);
    for (const dId of t.deps) {
      if (!byId.has(dId)) continue;
      pending.set(dId, pending.get(dId) - 1);
      if (pending.get(dId) === 0 && !done.has(dId)) ready.push(byId.get(dId));
    }
  }
  for (const [e, r] of Object.entries(resources)) {
    if (!r.pooled) continue;
    const freeAt = Array(r.pooled).fill(-Infinity);
    for (const c of claims.filter((x) => x.eq === e && x.s != null).sort((a, b) => a.s - b.s || a.e - b.e)) {
      let got = freeAt.map((f, u) => [f, u]).filter(([f]) => f <= c.s).map(([, u]) => u).slice(0, Math.max(1, c.demand));
      if (!got.length) got = [0];
      for (const u of got) freeAt[u] = c.e;
      for (const id of c.tasks) placed.get(id).units[e] = got[0];
    }
  }
  return placed;
}

const addMin = (d, m) => new Date(d.getTime() + m * 60000);

function atTimeOfDay(day, hhmm) {
  const [h, m] = String(hhmm || '19:00').split(':').map(Number);
  const d = new Date(day);
  d.setHours(h, m || 0, 0, 0);
  return d;
}

/**
 * The tasks of a timeline split into phases (make-ahead work the evening before, and the cooking day), ready to
 * be scheduled.  Options as for buildTimeline.
 */
export function planTimeline({ plan, mode = 'finish', at = new Date(), cooks = 1, prepAhead = true, prepEvening = '19:00', adjust, now = new Date(), resources = DEFAULT_RESOURCES }) {
  const tasks = buildTasks(plan, adjust, resources);
  const byId = new Map(tasks.map((t) => [t.id, t]));
  const mealAt = mode === 'finish' ? new Date(at) : null;

  // --- decide which tasks move to a pre-prep phase
  let preDeadline = null;
  const pre = new Set();
  const extra = [];
  if (prepAhead && mode === 'finish') {
    const day = new Date(mealAt);
    day.setDate(day.getDate() - 1);
    preDeadline = atTimeOfDay(day, prepEvening);
    if (preDeadline > mealAt) preDeadline = addMin(mealAt, -60);
    const H = (mealAt - preDeadline) / 3600000;
    if (preDeadline > now) {
      const seenRid = new Set();
      for (const t of tasks) {
        if (seenRid.has(t._rid)) continue;
        seenRid.add(t._rid);
        const recipe = t._recipe;
        const aheadIds = new Set();
        const flagged = (recipe.steps || []).filter((s) => s.ahead && s.ahead >= H);
        const byStep = new Map((recipe.steps || []).map((s) => [s.id, s]));
        const visit = (id) => {
          if (aheadIds.has(id) || !byStep.has(id)) return;
          aheadIds.add(id);
          (byStep.get(id).after || []).forEach(visit);
        };
        flagged.forEach((s) => visit(s.id));
        aheadIds.forEach((sid) => pre.add(`${t._rid}:${sid}`));
        // if every final step of the recipe moved ahead, the day-of job is reheating
        const sinks = (recipe.steps || []).filter((s) => !(recipe.steps || []).some((o) => (o.after || []).includes(s.id)));
        if (aheadIds.size && sinks.every((s) => aheadIds.has(s.id))) {
          extra.push({
            id: `${t._rid}:serve`, key: `${recipe.id}:serve`, recipe: recipe.id, recipeName: recipe.name, step: 'serve',
            text: `Bring ${recipe.name} to serving temperature (reheat or let it come to room temperature) and plate it.`,
            active: 5, wait: 0, deps: [], eq: [], env: {}, load: {}, uses: [], makes: recipe.name, ahead: 0, reheat: true, group: t._rid, _recipe: recipe, _rid: t._rid,
          });
        }
      }
    }
  }
  for (const t of tasks) t.phase = pre.has(t.id) ? 'pre' : 'day';
  for (const t of extra) {
    t.phase = 'day';
    tasks.push(t);
    byId.set(t.id, t);
  }
  for (const t of tasks) {
    t.deps = t.deps.filter((d) => byId.get(d) && byId.get(d).phase === t.phase);
    if (t.startWithin) t.startWithin = Object.fromEntries(Object.entries(t.startWithin).filter(([d]) => t.deps.includes(d)));
    if (t.startWithin && !Object.keys(t.startWithin).length) t.startWithin = null;
  }
  return {
    mode, at, cooks, prepEvening, mealAt, preDeadline, resources,
    day: tasks.filter((t) => t.phase === 'day'), pre: tasks.filter((t) => t.phase === 'pre'),
  };
}

/** What the backend solver needs to know about each task. */
export const solverTask = (t) => ({ id: t.id, group: t.group, active: t.active, wait: t.wait, deps: t.deps, eq: t.eq, env: t.env, load: t.load, ...(t.startWithin != null ? { start_within: t.startWithin } : {}) });

/** Turn a solver result ({makespan, tasks: {id: {start, end, cook, units}}}, minutes from 0) into deadline-relative placements. */
export function fromSolver(res) {
  const out = new Map();
  for (const [id, p] of Object.entries(res.tasks)) out.set(id, { start: p.start - res.makespan, end: p.end - res.makespan, cook: p.cook ?? null, units: p.units || {} });
  return out;
}

/** Assemble the timeline from a plan and the placements of its two phases. */
export function assembleTimeline(p, daySched, preSched = new Map(), solver = 'local') {
  const spanDay = Math.max(0, ...[...daySched.values()].map((x) => -x.start));
  const mealAt = p.mode === 'start' ? addMin(new Date(p.at), spanDay) : p.mealAt;
  const out = [];
  for (const t of p.day) {
    const x = daySched.get(t.id);
    out.push(finalize(t, x, addMin(mealAt, x.start), addMin(mealAt, x.end)));
  }
  for (const t of p.pre) {
    const x = preSched.get(t.id);
    out.push(finalize(t, x, addMin(p.preDeadline, x.start), addMin(p.preDeadline, x.end)));
  }
  out.sort((a, b) => new Date(a.start) - new Date(b.start) || a.recipeName.localeCompare(b.recipeName));
  const first = out.length ? new Date(out[0].start) : mealAt;
  const dayFirst = out.filter((t) => t.phase === 'day').map((t) => new Date(t.start))[0] ?? mealAt;
  const used = new Set(out.flatMap((t) => t.eq));
  return {
    tasks: out,
    mode: p.mode, cooks: p.cooks, prepAhead: p.pre.length > 0, prepEvening: p.prepEvening,
    start: first.toISOString(), mealAt: mealAt.toISOString(), dayStart: dayFirst.toISOString(),
    dayMinutes: spanDay, preCount: p.pre.length, solver,
    resources: Object.fromEntries(Object.entries(p.resources).filter(([k]) => used.has(k))),
  };
}

/**
 * Build a timeline with the local scheduler.
 * @param opts.plan       [{recipe, portions}]
 * @param opts.mode       'finish' (meal ready at ``at``) or 'start' (begin at ``at``)
 * @param opts.at         Date
 * @param opts.cooks      people cooking at once
 * @param opts.prepAhead  allow steps flagged "ahead" to move to the evening before
 * @param opts.prepEvening 'HH:MM' by which pre-prep ends the day before
 * @param opts.adjust     (recipeId, stepId) -> learned minutes
 * @param opts.now        Date (default now) - pre-prep in the past is folded into the main phase
 * @param opts.resources  {slug: {count, capacity, env}} (default DEFAULT_RESOURCES)
 */
export function buildTimeline(opts) {
  const p = planTimeline(opts);
  const o = { cooks: p.cooks, resources: p.resources };
  return assembleTimeline(p, scheduleBackward(p.day, o), p.pre.length ? scheduleBackward(p.pre, o) : new Map());
}

/**
 * Build a timeline with ``solve(tasks, cooks, resources)`` (the backend's CP-SAT solver, resolving to
 * {makespan, tasks}); falls back to the local scheduler for a phase whose solve fails.
 */
export async function buildTimelineWith(opts, solve) {
  const p = planTimeline(opts);
  const o = { cooks: p.cooks, resources: p.resources };
  let used = 'cp-sat';
  const run = async (tasks) => {
    if (!tasks.length) return new Map();
    try {
      return fromSolver(await solve(tasks.map(solverTask), p.cooks, p.resources));
    } catch {
      used = 'local';
      return scheduleBackward(tasks, o);
    }
  };
  const day = await run(p.day);
  const pre = await run(p.pre);
  return assembleTimeline(p, day, pre, used);
}

function finalize(t, x, start, end) {
  const { _recipe, _rid, deps, ...rest } = t;
  return { ...rest, deps, cook: x.cook ?? null, units: x.units || {}, start: start.toISOString(), end: end.toISOString() };
}

/** Re-anchor an existing timeline so the meal is ready at ``mealAt`` (keeps relative offsets). */
export function shiftTimeline(tl, deltaMin) {
  const mv = (iso) => addMin(new Date(iso), deltaMin).toISOString();
  return { ...tl, start: mv(tl.start), mealAt: mv(tl.mealAt), dayStart: mv(tl.dayStart), tasks: tl.tasks.map((t) => ({ ...t, start: mv(t.start), end: mv(t.end) })) };
}

/**
 * Why a task sits where it does.  Pure, for the timeline views.  Two kinds of resource effect:
 *  - held back: it starts ``gap`` minutes after the steps it needs are done because equipment it needs is busy,
 *    or in another environment (``blockers``);
 *  - done early: it ends ``early`` minutes before the next step needs its result, because the equipment or the
 *    cook is needed for something else then (``earlyBlockers``; ``cookBusy`` for the cook).
 * ``shares`` lists steps using the same unit at the same time.  ``jit`` is true when neither applies.
 */
export function explainTask(tl, task) {
  const byId = new Map(tl.tasks.map((t) => [t.id, t]));
  const ms = (iso) => new Date(iso).getTime();
  const phase = tl.tasks.filter((t) => t.phase === task.phase);
  const deps = task.deps.map((d) => byId.get(d)).filter(Boolean);
  const succs = phase.filter((t) => t.deps.includes(task.id));
  const phaseEnd = Math.max(...phase.map((t) => ms(t.end)));
  const s = ms(task.start), e = ms(task.end);
  const ready = deps.length ? Math.max(...deps.map((d) => ms(d.end))) : s;
  const needed = succs.length ? Math.min(...succs.map((t) => ms(t.start))) : phaseEnd;
  const gap = Math.max(0, Math.round((s - ready) / 60000));
  const early = Math.max(0, Math.round((needed - e) / 60000));
  const res = tl.resources || DEFAULT_RESOURCES;
  const sameUnit = (o, k) => o.eq.includes(k) && (o.units?.[k] ?? 0) === (task.units?.[k] ?? 0);
  const why = (o, k) => (res[k].env?.length && !envCompatible(o.env?.[k], task.env?.[k]) ? 'env' : 'busy');
  const blockers = [], earlyBlockers = [], shares = [];
  for (const o of phase) {
    if (o.id === task.id) continue;
    const os = ms(o.start), oe = ms(o.end);
    for (const k of task.eq) {
      if (!res[k]?.count || !sameUnit(o, k)) continue;
      if (os < e && s < oe) shares.push({ task: o, eq: k });
      else if (gap > 2 && os < s && oe > ready) blockers.push({ task: o, eq: k, why: why(o, k) });
      else if (early > 2 && os < needed && oe > e && o.group !== task.group) earlyBlockers.push({ task: o, eq: k, why: why(o, k) });
    }
  }
  const cookBusy = early > 2 && !earlyBlockers.length && task.active
    ? phase.filter((o) => o.id !== task.id && o.active && o.cook === task.cook && ms(o.start) >= e && ms(o.start) < needed && o.group !== task.group) : [];
  return { ready: new Date(ready).toISOString(), gap, early, blockers, earlyBlockers, shares, cookBusy, jit: !blockers.length && !earlyBlockers.length && !cookBusy.length };
}

/** Learn actual durations from finished prep instances: returns (recipeId, stepId) -> minutes. */
export function learnDurations(instances) {
  const acc = new Map();
  for (const inst of instances) {
    if (inst.kind !== 'prep' || inst.deleted) continue;
    for (const [taskKey, c] of Object.entries(inst.checks || {})) {
      if (!c.started || !c.done) continue;
      const mins = (new Date(c.done) - new Date(c.started)) / 60000;
      if (!(mins > 0 && mins < 24 * 60)) continue;
      const k = taskKey.replace(/#\d+/, '');
      const a = acc.get(k) || { n: 0, sum: 0 };
      a.n++;
      a.sum += mins;
      acc.set(k, a);
    }
  }
  return (recipeId, stepId) => {
    const a = acc.get(`${recipeId}:${stepId}`);
    return a ? Math.max(1, a.sum / a.n) : undefined;
  };
}

export { aheadSet };
