// The logic of cooking a recipe step by step (docs/design/pwa.md 13.3), apart from any screen: what state each step is in, what it waits for,
// what the cook should do now, and the session events that record it.  Pure: times come in as arguments, nothing here reads a clock.
//
// A step has hands-on time (`active`) and a wait (`duration - active`, scaled): the pie in the oven.  "Done" on a step with a wait starts
// the wait as a `wait` event with an absolute end time; when it ends the cook acts on the alarm, which records `done` at the end time.

const byOrder = (a, b) => (a.seq || 0) - (b.seq || 0) || (a.pkey < b.pkey ? -1 : a.pkey > b.pkey ? 1 : 0);

/** Seconds a step waits at a scale: its passive time, which by default does not scale (schema 3.6). */
export function waitSeconds(step, scale = 1) {
  const passive = step.duration - (step.active || 0);
  if (passive <= 0) return 0;
  const e = step.scaling && step.scaling.passive !== undefined ? Number(step.scaling.passive) : 0;
  return Math.round(passive * Math.pow(Number(scale) || 1, e));
}

/**
 * The steps a cook sees, in order, with what each one needs.  Automatic (partition) steps are plumbing: they are not shown and never block.
 * @returns {{pkey, n, name, text, duration, active, wait, producers: string[]}[]}
 */
export function cookSteps(body, scale = 1) {
  const steps = [...(body.steps || [])].sort(byOrder);
  const made = new Map();                                          // food -> the step that makes it
  for (const s of steps) for (const o of s.out || []) made.set(o, s);
  const byKey = new Map(steps.map(s => [s.pkey, s]));
  // the real (not automatic) steps a step has to wait for, looking through automatic ones
  const producers = (s, seen = new Set()) => {
    const out = new Set();
    for (const f of s.in || []) {
      const p = made.get(f);
      if (!p || seen.has(p.pkey)) continue;
      seen.add(p.pkey);
      if (p.auto) for (const q of producers(p, seen)) out.add(q); else out.add(p.pkey);
    }
    return [...out];
  };
  const visible = steps.filter(s => !s.auto);
  return visible.map((s, i) => ({
    pkey: s.pkey, n: i + 1, name: s.name || '', text: s.text || '', duration: s.duration, active: s.active || 0, wait: waitSeconds(s, scale),
    producers: producers(s).filter(k => byKey.has(k)),
  }));
}

/** Events in the order they happened (union-merged from several devices, so ordered by time, then stamp). */
export const ordered = events => [...(events || [])].sort((a, b) => (a.at < b.at ? -1 : a.at > b.at ? 1 : (a.stamp || '') < (b.stamp || '') ? -1 : 1));

/**
 * Where each step stands: `open`, `wait` (with `until`), `done` or `skip`.  The latest event for a step wins; `start` after `done` reopens it.
 * @returns {Map<string, {state: string, until?: string, doneAt?: string}>}
 */
export function statuses(steps, events) {
  const st = new Map(steps.map(s => [s.pkey, { state: 'open' }]));
  for (const e of ordered(events)) {
    if (!st.has(e.step)) continue;
    if (e.kind === 'start') st.set(e.step, { state: 'open', startedAt: e.at });
    else if (e.kind === 'wait') st.set(e.step, { state: 'wait', until: e.until, at: e.at });
    else if (e.kind === 'done') st.set(e.step, { state: 'done', doneAt: e.at });
    else if (e.kind === 'skip') st.set(e.step, { state: 'skip' });
  }
  return st;
}

/** Steps with their state and what, if anything, they are waiting for: [{...step, state, until, blockedBy: [step]}]. */
export function view(steps, events) {
  const st = statuses(steps, events);
  const by = new Map(steps.map(s => [s.pkey, s]));
  return steps.map(s => {
    const blockedBy = s.producers.filter(k => !['done', 'skip'].includes(st.get(k).state)).map(k => by.get(k));
    return { ...s, ...st.get(s.pkey), blockedBy };
  });
}

/** The step to put in front of the cook: the first open one that nothing blocks. */
export const currentStep = v => v.find(s => s.state === 'open' && !s.blockedBy.length) || null;

/** Steps whose wait has ended by `now` (ISO times compare as text). */
export const due = (v, now) => v.filter(s => s.state === 'wait' && s.until <= now);

/** When the next wait ends, or null: the one moment the page needs to wake for. */
export const nextEnd = v => v.filter(s => s.state === 'wait').map(s => s.until).sort()[0] || null;

/** What the "Done" button on a step says and does. */
export function doneAction(step) {
  if (step.state === 'open' && step.wait > 0) return { kind: 'wait', label: step.active > 0 ? `✓ Done · start ${fmtClock(step.wait)} timer` : `Start ${fmtClock(step.wait)} timer` };
  return { kind: 'done', label: '✓ Done' };
}

/** The session event for pressing Done on a step at `now` (ISO). */
export function doneEvent(step, now, addSeconds) {
  const a = doneAction(step);
  return a.kind === 'wait' ? { step: step.pkey, kind: 'wait', at: now, until: addSeconds(now, step.wait) } : { step: step.pkey, kind: 'done', at: now };
}

/** 1800 -> "30:00", 3725 -> "1:02:05". */
export function fmtClock(seconds) {
  const s = Math.max(0, Math.round(seconds));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
  const two = n => String(n).padStart(2, '0');
  return h ? `${h}:${two(m)}:${two(r)}` : `${m}:${two(r)}`;
}

/** Seconds from `now` to an ISO time, never negative. */
export const remaining = (until, now) => Math.max(0, Math.round((Date.parse(until) - Date.parse(now)) / 1000));

export const isoPlus = (iso, seconds) => new Date(Date.parse(iso) + seconds * 1000).toISOString().replace(/\.\d{3}Z$/, 'Z');
