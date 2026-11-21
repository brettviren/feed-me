// Prep timeline generation: schedule the steps of several recipes against each
// other, working backwards from the moment the meal is ready.  Pure functions.
import { aheadSet, scaleOf } from './model.js';

// How many things can use each kind of equipment at once.
export const EQUIP_CAP = {
  oven: 1, 'toaster-oven': 1, 'air-fryer': 1, microwave: 1, 'induction-cooktop': 1, stovetop: 4,
  blender: 1, 'food-processor': 1, 'stand-mixer': 1, 'rice-cooker': 1,
};

const capKey = (ref) => String(ref).split(':').pop();

/** Active time grows slowly with portions; waiting time doesn't grow at all. */
export function timeScale(scale) {
  return Math.max(0.8, Math.pow(scale, 0.4));
}

function buildTasks(plan, adjust) {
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
      tasks.push({
        id: `${rid}:${s.id}`, key: `${recipe.id}:${s.id}`, recipe: recipe.id, recipeName: recipe.name, step: s.id,
        text: s.text, active: Math.max(0, Math.round(active)), wait: Math.max(0, Math.round(wait)),
        deps: (s.after || []).map((a) => `${rid}:${a}`), eq: (s.equipment || []).map(capKey),
        ahead: s.ahead || 0, _recipe: recipe, _rid: rid,
      });
    }
  }
  return tasks;
}

/**
 * Backward list scheduling.  Every task ends no later than the start of what
 * depends on it, at most `cooks` hands-on intervals overlap, and each piece of
 * equipment respects EQUIP_CAP.  Returns Map(id -> {start, end}) in minutes
 * relative to the deadline (<= 0).
 */
export function scheduleBackward(tasks, { cooks = 1, caps = EQUIP_CAP } = {}) {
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

  const pending = new Map(tasks.map((t) => [t.id, succ.get(t.id).length]));
  const placed = new Map();
  const cookBusy = []; // [start, end)
  const equipBusy = {}; // key -> [[start,end)]
  const overlap = (list, s, e) => list.filter(([a, b]) => a < e && s < b).length;
  const cookLoad = (s, e) => {
    // peak concurrent cook usage across [s,e): check at each interval boundary
    const pts = new Set([s]);
    for (const [a, b] of cookBusy) {
      if (a > s && a < e) pts.add(a);
      if (b > s && b < e) pts.add(b);
    }
    let peak = 0;
    for (const p of pts) peak = Math.max(peak, cookBusy.filter(([a, b]) => a <= p && p < b).length);
    return peak;
  };
  const ready = tasks.filter((t) => pending.get(t.id) === 0);
  const done = new Set();
  while (ready.length) {
    ready.sort((a, b) => head.get(b.id) - head.get(a.id));
    const t = ready.shift();
    let latest = 0;
    for (const sId of succ.get(t.id)) latest = Math.min(latest, placed.get(sId).start);
    const d = dur(t);
    let end = latest;
    for (let guard = 0; guard < 20000; guard++, end--) {
      const start = end - d;
      if (t.active > 0 && cookLoad(start, start + t.active) >= cooks) continue;
      if (t.eq.some((k) => (caps[k] ?? 99) <= overlap(equipBusy[k] || [], start, end))) continue;
      break;
    }
    const start = end - d;
    placed.set(t.id, { start, end });
    if (t.active > 0) cookBusy.push([start, start + t.active]);
    for (const k of t.eq) (equipBusy[k] ||= []).push([start, end]);
    done.add(t.id);
    for (const dId of t.deps) {
      if (!byId.has(dId)) continue;
      pending.set(dId, pending.get(dId) - 1);
      if (pending.get(dId) === 0 && !done.has(dId)) ready.push(byId.get(dId));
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
 * Build a timeline.
 * @param opts.plan       [{recipe, portions}]
 * @param opts.mode       'finish' (meal ready at ``at``) or 'start' (begin at ``at``)
 * @param opts.at         Date
 * @param opts.cooks      people cooking at once
 * @param opts.prepAhead  allow steps flagged "ahead" to move to the evening before
 * @param opts.prepEvening 'HH:MM' by which pre-prep ends the day before
 * @param opts.adjust     (recipeId, stepId) -> learned minutes
 * @param opts.now        Date (default now) - pre-prep in the past is folded into the main phase
 */
export function buildTimeline({ plan, mode = 'finish', at = new Date(), cooks = 1, prepAhead = true, prepEvening = '19:00', adjust, now = new Date() }) {
  const tasks = buildTasks(plan, adjust);
  const byId = new Map(tasks.map((t) => [t.id, t]));
  let mealAt = mode === 'finish' ? new Date(at) : null;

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
            active: 5, wait: 0, deps: [], eq: [], ahead: 0, reheat: true, _recipe: recipe, _rid: t._rid,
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
  for (const t of tasks) t.deps = t.deps.filter((d) => byId.get(d) && byId.get(d).phase === t.phase);

  const dayTasks = tasks.filter((t) => t.phase === 'day');
  const preTasks = tasks.filter((t) => t.phase === 'pre');
  const daySched = scheduleBackward(dayTasks, { cooks });
  const spanDay = Math.max(0, ...[...daySched.values()].map((p) => -p.start));
  if (mode === 'start') mealAt = addMin(at, spanDay);
  const preSched = preTasks.length ? scheduleBackward(preTasks, { cooks }) : new Map();

  const out = [];
  for (const t of dayTasks) {
    const p = daySched.get(t.id);
    out.push(finalize(t, addMin(mealAt, p.start), addMin(mealAt, p.end)));
  }
  for (const t of preTasks) {
    const p = preSched.get(t.id);
    out.push(finalize(t, addMin(preDeadline, p.start), addMin(preDeadline, p.end)));
  }
  out.sort((a, b) => new Date(a.start) - new Date(b.start) || a.recipeName.localeCompare(b.recipeName));
  const first = out.length ? new Date(out[0].start) : mealAt;
  const dayFirst = out.filter((t) => t.phase === 'day').map((t) => new Date(t.start))[0] ?? mealAt;
  return {
    tasks: out,
    mode, cooks, prepAhead: preTasks.length > 0, prepEvening,
    start: first.toISOString(), mealAt: mealAt.toISOString(), dayStart: dayFirst.toISOString(),
    dayMinutes: spanDay, preCount: preTasks.length,
  };
}

function finalize(t, start, end) {
  const { _recipe, _rid, deps, ...rest } = t;
  return { ...rest, deps, start: start.toISOString(), end: end.toISOString() };
}

/** Re-anchor an existing timeline so the meal is ready at ``mealAt`` (keeps relative offsets). */
export function shiftTimeline(tl, deltaMin) {
  const mv = (iso) => addMin(new Date(iso), deltaMin).toISOString();
  return { ...tl, start: mv(tl.start), mealAt: mv(tl.mealAt), dayStart: mv(tl.dayStart), tasks: tl.tasks.map((t) => ({ ...t, start: mv(t.start), end: mv(t.end) })) };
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
