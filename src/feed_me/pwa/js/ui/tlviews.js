// Ways to look at a prep timeline: the chronological list with recipe rails (cooking mode, drawn by preps.js
// with the helpers here), a gitk-style branch graph of how the parts come together, equipment Gantt lanes, and
// per-recipe clusters.  Two visual channels are kept apart: colour (rail, lane, tint) is the recipe; gold is
// equipment claims.  Hover or tap a step to see what it shares and why it waits; tap an equipment pill to trace it.
import * as store from '../store.js';
import { h, clear, fmtClock, fmtDuration } from '../util.js';
import { DEFAULT_RESOURCES, envLabel, explainTask } from '../timeline.js';

export const VIEWS = [['list', 'List'], ['graph', 'Branches'], ['gantt', 'Equipment'], ['clusters', 'Recipes']];
const PALETTE = ['#2563eb', '#059669', '#7c3aed', '#d97706', '#db2777', '#0891b2', '#65a30d', '#dc2626'];

// Interaction state survives the page's periodic redraws.
export const viewState = { view: loadView(), sel: null, hover: null, eq: null };
function loadView() {
  try { return localStorage.getItem('feedme.tlview') || 'list'; } catch { return 'list'; }
}
export function setView(v) {
  viewState.view = v;
  try { localStorage.setItem('feedme.tlview', v); } catch { /* private mode */ }
}

const ms = (iso) => new Date(iso).getTime();
const groupOf = (t) => t.group || t.recipe;
const resOf = (tl) => tl.resources || DEFAULT_RESOURCES;
export const eqName = (slug) => (store.get(`cat:equipment:${slug}`) || store.get(slug))?.name || slug.replace(/-/g, ' ');
const stepNo = (id) => String(id).split(':').pop().replace(/^s/, '');
const title = (text) => { const t = String(text).split(/(?<=[.;:!?])\s/)[0]; return t.length > 80 ? `${t.slice(0, 77)}…` : t; };

/** Colours per recipe instance, in the order they first appear. */
export function recipeColors(tl) {
  const out = new Map();
  for (const t of tl.tasks) if (!out.has(groupOf(t))) out.set(groupOf(t), { accent: PALETTE[out.size % PALETTE.length], name: t.recipeName, recipe: t.recipe });
  return out;
}

/** An equipment claim pill: name, unit (when there are several) and environment. */
export function eqPill(tl, task, slug) {
  const r = resOf(tl)[slug];
  const unit = r?.count > 1 && task.units?.[slug] != null ? ` ${task.units[slug] + 1}` : '';
  const env = envLabel(task.env?.[slug]);
  return h('button', { type: 'button', class: `eq-pill${r?.count ? ' limited' : ''}`, dataset: { eq: slug }, title: r?.count ? `${eqName(slug)}: ${r.count} unit${r.count > 1 ? 's' : ''}${r.capacity > 1 ? `, each holds ${r.capacity}` : ''}` : eqName(slug) },
    `${eqName(slug)}${unit}`, env ? h('b', ` @ ${env}`) : null);
}

export const eqPills = (tl, task) => (task.eq?.length ? h('span', { class: 'eq-pills' }, task.eq.map((e) => eqPill(tl, task, e))) : null);

/** "↳ after step 2, 3" (same recipe) and "← candied pecans" (what it uses from earlier steps). */
export function depBadges(tl, task) {
  const byId = new Map(tl.tasks.map((t) => [t.id, t]));
  const deps = task.deps.map((d) => byId.get(d)).filter(Boolean);
  const made = deps.map((d) => d.makes).filter(Boolean);
  return [
    deps.length ? h('span', { class: 'dep-badge' }, '↳ after ', deps.map((d) => `step ${stepNo(d.step)}`).join(', ')) : null,
    made.length ? h('span', { class: 'dep-badge uses' }, '← ', made.join(', ')) : null,
    task.makes ? h('span', { class: 'dep-badge makes' }, '→ ', task.makes) : null,
  ];
}

/** One sentence on how another recipe's use of equipment or hands moved this step, or null. */
export function waitNote(tl, task) {
  const x = explainTask(tl, task);
  const what = (b) => (b.why === 'env'
    ? `the ${eqName(b.eq).toLowerCase()} is at ${envLabel(b.task.env?.[b.eq]).split(' / ')[0] || 'another temperature'} for ${b.task.recipeName}${task.env?.[b.eq] ? ` and this needs ${envLabel(task.env[b.eq]).split(' / ')[0]}` : ''}`
    : `the ${eqName(b.eq).toLowerCase()} is full with ${b.task.recipeName}`);
  if (x.blockers.length) return `Starts ${fmtDuration(x.gap)} after it could: ${what(x.blockers[0])}.`;
  if (x.earlyBlockers.length) return `Done ${fmtDuration(x.early)} before it is needed: ${what(x.earlyBlockers[0]).replace(' is at ', ' must be at ').replace(' is full with ', ' is needed for ')} then.`;
  if (x.cookBusy.length) return `Done ${fmtDuration(x.early)} before it is needed: ${tl.cooks > 1 ? `cook ${(task.cook ?? 0) + 1} is` : 'you are'} busy with ${x.cookBusy[0].recipeName} then.`;
  return null;
}

function phases(tl) {
  const out = [];
  for (const p of ['pre', 'day']) {
    const tasks = tl.tasks.filter((t) => t.phase === p);
    if (tasks.length) out.push({ phase: p, tasks, t0: Math.min(...tasks.map((t) => ms(t.start))), t1: Math.max(...tasks.map((t) => ms(t.end))) });
  }
  return out;
}
const rel = (ph, iso) => Math.round((ms(iso) - ph.t0) / 60000);
const stamp = (ph, t) => `${fmtClock(new Date(t.start))}–${fmtClock(new Date(t.end))} · +${rel(ph, t.start)}m`;
const phaseTitle = (ph) => (ph.phase === 'pre' ? 'The evening before' : 'Cooking day');

function node(tl, colors, t, cls, props = {}, ...kids) {
  return h('div', { ...props, class: `tnode ${cls}`, dataset: { id: t.id, group: groupOf(t) }, tabindex: 0,
    style: { '--rc': colors.get(groupOf(t))?.accent || 'var(--muted)', ...(props.style || {}) } }, ...kids);
}

// --- gitk-style branch graph ----------------------------------------------------------------------------------
/** Lanes as gitk draws them: a step continues its first parent's lane; forks open lanes, merges close them. */
export function graphLanes(tasks) {
  const ids = new Set(tasks.map((t) => t.id));
  const kids = new Map(tasks.map((t) => [t.id, []]));
  for (const t of tasks) for (const d of t.deps) if (ids.has(d)) kids.get(d).push(t.id);
  const left = new Map(tasks.map((t) => [t.id, kids.get(t.id).length]));
  const lanes = []; // lane -> {owner, open (owner still expects a continuation)}
  const laneOf = new Map();
  for (const t of tasks) {
    const parents = t.deps.filter((d) => ids.has(d));
    let lane = lanes.findIndex((l) => l && l.open && parents.includes(l.owner));
    if (lane < 0) {
      lane = lanes.findIndex((l) => !l || (!l.open && left.get(l.owner) === 0 && kids.get(l.owner).length > 0));
      if (lane < 0) lane = lanes.length;
    }
    for (const p of parents) left.set(p, left.get(p) - 1);
    for (const l of lanes) if (l && parents.includes(l.owner)) l.open = false;
    lanes[lane] = { owner: t.id, open: kids.get(t.id).length > 0 };
    laneOf.set(t.id, lane);
  }
  return { laneOf, width: Math.max(1, lanes.length) };
}

function graphView(tl, colors, ph) {
  const tasks = [...ph.tasks].sort((a, b) => ms(a.start) - ms(b.start) || ms(a.end) - ms(b.end));
  const { laneOf, width } = graphLanes(tasks);
  const ROW = 78, TOP = 30, LANE = 20, PAD = 14;
  const gw = PAD * 2 + (width - 1) * LANE;
  const y = (i) => TOP + i * ROW;
  const x = (id) => PAD + laneOf.get(id) * LANE;
  const idx = new Map(tasks.map((t, i) => [t.id, i]));
  const serveY = y(tasks.length);
  const serveX = PAD;
  const height = serveY + 30;
  const ids = new Set(tasks.map((t) => t.id));
  const sinks = tasks.filter((t) => !tasks.some((o) => o.deps.includes(t.id)));
  let svg = '';
  for (const t of tasks) {
    const c = colors.get(groupOf(t)).accent;
    for (const d of t.deps.filter((d) => ids.has(d))) {
      const x1 = x(d), y1 = y(idx.get(d)), x2 = x(t.id), y2 = y(idx.get(t.id));
      const path = x1 === x2 ? `M${x1} ${y1} L${x2} ${y2}` : `M${x1} ${y1} C${x1} ${y2 - ROW * 0.6}, ${x2} ${y2 - ROW * 0.6}, ${x2} ${y2}`;
      svg += `<path d="${path}" fill="none" stroke="${c}" stroke-width="3" stroke-linecap="round"/>`;
    }
  }
  for (const t of sinks) {
    const c = colors.get(groupOf(t)).accent;
    const x1 = x(t.id), y1 = y(idx.get(t.id));
    svg += `<path d="M${x1} ${y1} C${x1} ${serveY - 20}, ${serveX} ${serveY - 30}, ${serveX} ${serveY}" fill="none" stroke="${c}" stroke-width="2.5" stroke-opacity=".8" stroke-dasharray="${ph.phase === 'pre' ? '4 4' : ''}"/>`;
  }
  for (const t of tasks) {
    const c = colors.get(groupOf(t)).accent;
    svg += `<g class="gnode" data-id="${t.id}"><circle cx="${x(t.id)}" cy="${y(idx.get(t.id))}" r="8" fill="var(--surface)" stroke="${c}" stroke-width="3.5"/><circle cx="${x(t.id)}" cy="${y(idx.get(t.id))}" r="3" fill="${c}"/></g>`;
  }
  svg += `<circle cx="${serveX}" cy="${serveY}" r="9" fill="var(--ink)" stroke="var(--accent)" stroke-width="3"/>`;
  const g = h('div', { class: 'graph-svg', style: { width: `${gw}px`, height: `${height}px` } });
  g.innerHTML = `<svg width="${gw}" height="${height}" viewBox="0 0 ${gw} ${height}" aria-hidden="true">${svg}</svg>`;
  const cards = h('div', { class: 'graph-cards', style: { height: `${height}px` } },
    tasks.map((t, i) => {
      const prev = tasks[i - 1];
      const gap = prev ? rel(ph, t.start) - rel(ph, prev.start) : 0;
      return node(tl, colors, t, 'gcard', { style: { top: `${y(i) - 30}px` } },
        h('div', { class: 'gline' }, h('span', { class: 'stamp' }, stamp(ph, t)), gap > 20 ? h('span', { class: 'later' }, `⋯ ${fmtDuration(gap)} later`) : null,
          h('span', { class: 'rtag' }, t.recipeName)),
        h('div', { class: 'gtitle' }, title(t.text)),
        h('div', { class: 'gline' }, eqPills(tl, t), depBadges(tl, t).filter((b, k) => k > 0)));
    }),
    h('div', { class: 'serve', style: { top: `${serveY - 18}px` } }, h('b', fmtClock(new Date(ph.t1))),
      ph.phase === 'pre' ? ' Made ahead: ready for tomorrow' : ` Everything comes together: serve · ${colors.size} recipe${colors.size > 1 ? 's' : ''}`));
  return h('div', { class: 'graph' }, g, cards);
}

// --- equipment Gantt -----------------------------------------------------------------------------------------
function ganttView(tl, colors, ph) {
  const span = Math.max(1, Math.round((ph.t1 - ph.t0) / 60000));
  const ppm = Math.max(4, Math.min(12, 720 / span));
  const W = Math.ceil(span * ppm);
  const step = [5, 10, 15, 30, 60, 120, 240].find((s) => s * ppm >= 48) || 240;
  const res = resOf(tl);
  const lanes = [];
  for (let k = 0; k < Math.max(1, tl.cooks || 1); k++) {
    const tasks = ph.tasks.filter((t) => t.active > 0 && (t.cook ?? 0) === k);
    lanes.push({ key: `cook${k}`, label: tl.cooks > 1 ? `Cook ${k + 1}` : 'You', sub: 'hands-on', tasks, hands: true });
  }
  const used = [...new Set(ph.tasks.flatMap((t) => t.eq))].sort((a, b) => (res[b]?.count ? 1 : 0) - (res[a]?.count ? 1 : 0) || eqName(a).localeCompare(eqName(b)));
  for (const e of used) {
    const r = res[e];
    const units = r?.count ? [...new Set(ph.tasks.filter((t) => t.eq.includes(e)).map((t) => t.units?.[e] ?? 0))].sort() : [null];
    for (const u of units) {
      const tasks = ph.tasks.filter((t) => t.eq.includes(e) && (u == null || (t.units?.[e] ?? 0) === u));
      lanes.push({ key: `${e}#${u}`, eq: e, label: `${eqName(e)}${r?.count > 1 ? ` ${u + 1}` : ''}`,
        sub: r?.count ? [r.capacity > 1 ? `holds ${r.capacity}` : 'one at a time', r.env?.length ? 'one temperature' : ''].filter(Boolean).join(' · ') : 'not limiting', tasks });
    }
  }
  const x = (iso) => Math.round(((ms(iso) - ph.t0) / 60000) * ppm);
  const ticks = [];
  for (let m = 0; m <= span; m += step) ticks.push(m);
  const ruler = h('div', { class: 'g-track ruler', style: { width: `${W}px` } }, ticks.map((m) => h('span', { class: 'tick', style: { left: `${m * ppm}px` } }, `${fmtClock(new Date(ph.t0 + m * 60000))}`)));
  const rows = lanes.map((ln) => {
    const sorted = [...ln.tasks].sort((a, b) => ms(a.start) - ms(b.start));
    const endOf = (t) => (ln.hands ? ms(t.start) + t.active * 60000 : ms(t.end));
    // things sharing the unit at once (an oven holding two pans) stack in sub-rows
    const trackEnds = [];
    const track = new Map();
    for (const t of sorted) {
      let k = trackEnds.findIndex((e) => e <= ms(t.start));
      if (k < 0) k = trackEnds.length;
      trackEnds[k] = endOf(t);
      track.set(t.id, k);
    }
    const TR = 34;
    const bars = sorted.map((t) => {
      const end = new Date(endOf(t)).toISOString();
      const env = ln.eq ? envLabel(t.env?.[ln.eq]) : '';
      return node(tl, colors, t, `gbar${ln.hands ? ' hands' : ''}`, { style: { left: `${x(t.start)}px`, width: `${Math.max(3, x(end) - x(t.start))}px`, top: `${6 + track.get(t.id) * TR}px`, height: `${TR - 6}px` }, title: `${t.recipeName}: ${t.text}` },
        h('span', { class: 'btitle' }, title(t.text)), env ? h('span', { class: 'temp' }, env.split(' / ')[0]) : null);
    });
    const marks = [];
    if (ln.eq && res[ln.eq]?.env?.length) {
      for (let i = 1; i < sorted.length; i++) {
        const a = sorted[i - 1].env?.[ln.eq]?.temp_c, b = sorted[i].env?.[ln.eq]?.temp_c;
        if (a && b && a !== b && ms(sorted[i].start) >= ms(sorted[i - 1].end)) marks.push(h('span', { class: 'temp-mark', style: { left: `${x(sorted[i].start)}px` } }, `${a}→${b}°C`));
      }
    }
    // a vessel held between two steps of the same recipe (food waiting in it)
    const held = [];
    if (ln.eq && res[ln.eq]?.count) {
      for (let i = 1; i < sorted.length; i++) {
        const a = sorted[i - 1], b = sorted[i];
        if (groupOf(a) === groupOf(b) && ms(b.start) > ms(a.end)) held.push(h('span', { class: 'held', style: { left: `${x(a.end)}px`, width: `${x(b.start) - x(a.end)}px`, '--rc': colors.get(groupOf(a)).accent } }));
      }
    }
    return h('div', { class: 'g-row' }, h('div', { class: 'g-label' }, h('b', ln.label), h('small', ln.sub)),
      h('div', { class: 'g-track', style: { width: `${W}px`, height: `${Math.max(1, trackEnds.length) * TR + 8}px` } }, ticks.map((m) => h('i', { class: 'grid', style: { left: `${m * ppm}px` } })), held, bars, marks));
  });
  return h('div', { class: 'gantt' }, h('div', { class: 'g-row head' }, h('div', { class: 'g-label' }, h('small', 'Resource')), ruler), rows);
}

// --- recipe clusters ------------------------------------------------------------------------------------------
function clustersView(tl, colors, ph) {
  return h('div', { class: 'clusters' }, [...colors.entries()].map(([g, c]) => {
    const tasks = ph.tasks.filter((t) => groupOf(t) === g).sort((a, b) => ms(a.start) - ms(b.start));
    if (!tasks.length) return null;
    const first = tasks[0], last = tasks.reduce((a, b) => (ms(b.end) > ms(a.end) ? b : a));
    return h('section', { class: 'cluster', style: { '--rc': c.accent } },
      h('div', { class: 'chead' }, h('span', { class: 'dot' }), h('b', c.name), h('span', { class: 'stamp' }, `${fmtClock(new Date(first.start))} → ${fmtClock(new Date(last.end))}`)),
      h('div', { class: 'pipeline' }, tasks.map((t, i) => {
        const note = waitNote(tl, t);
        return [i ? h('span', { class: 'arrow', 'aria-hidden': 'true' }) : null,
          node(tl, colors, t, 'ccard', {},
            h('div', { class: 'gline' }, h('span', { class: 'stamp' }, `Step ${stepNo(t.step)} · ${fmtClock(new Date(t.start))}–${fmtClock(new Date(t.end))}`), h('small', fmtDuration(t.active + t.wait))),
            note ? h('div', { class: 'wait-note' }, '⏳ ', note) : null,
            h('div', { class: 'gtitle' }, title(t.text)),
            h('div', { class: 'gline' }, eqPills(tl, t), depBadges(tl, t)))];
      })));
  }));
}

// --- the frame: switcher, legend, equipment filter, insight banner, highlighting ------------------------------
function bannerText(tl, colors) {
  const { sel, hover, eq } = viewState;
  const byId = new Map(tl.tasks.map((t) => [t.id, t]));
  const focus = byId.get(hover || sel);
  const res = resOf(tl);
  if (eq) {
    const users = tl.tasks.filter((t) => t.eq.includes(eq)).sort((a, b) => ms(a.start) - ms(b.start));
    const r = res[eq];
    return [h('b', `${eqName(eq)}: `), r?.count ? `${r.count} unit${r.count > 1 ? 's' : ''}${r.capacity > 1 ? `, each holds ${r.capacity}` : ''}${r.env?.length ? ', one temperature at a time' : ''}. ` : 'does not limit the schedule. ',
      `${users.length} step${users.length === 1 ? '' : 's'} claim it, in gold: `,
      users.slice(0, 8).map((t) => `${t.recipeName.split(' ').slice(0, 3).join(' ')} ${fmtClock(new Date(t.start))}–${fmtClock(new Date(t.end))}${envLabel(t.env?.[eq]) ? ` at ${envLabel(t.env[eq]).split(' / ')[0]}` : ''}`).join(' → '), users.length > 8 ? ' …' : ''];
  }
  if (focus) {
    const x = explainTask(tl, focus);
    const parts = [h('b', `${focus.recipeName} · step ${stepNo(focus.step)} (${fmtClock(new Date(focus.start))}–${fmtClock(new Date(focus.end))}): `), focus.text, ' '];
    const facts = [];
    if (focus.active) facts.push(`${fmtDuration(focus.active)} hands-on${tl.cooks > 1 && focus.cook != null ? ` by cook ${focus.cook + 1}` : ''}`);
    if (focus.wait) facts.push(`${fmtDuration(focus.wait)} unattended`);
    const note = waitNote(tl, focus);
    if (note) facts.push(note);
    else if (x.jit && !x.early) facts.push('Timed to finish just when the next step needs it.');
    const shared = [...new Map(x.shares.map((s) => [`${s.eq}:${s.task.id}`, s])).values()];
    if (shared.length) facts.push(`Shares ${shared.map((s) => `the ${eqName(s.eq).toLowerCase()}${envLabel(focus.env?.[s.eq]) ? ` at ${envLabel(focus.env[s.eq]).split(' / ')[0]}` : ''} with ${s.task.recipeName}`).join('; ')}.`);
    return [...parts, h('span', { class: 'muted' }, facts.join(' · '))];
  }
  const waits = tl.tasks.map((t) => [t, waitNote(tl, t)]).filter(([, n]) => n);
  const solver = tl.solver === 'cp-sat' ? 'Scheduled by the server’s constraint solver (CP-SAT).' : 'Scheduled on this device (link a server for the constraint solver).';
  return [h('b', `${colors.size} recipe${colors.size > 1 ? 's' : ''}, ${tl.tasks.length} steps. `), solver, ' ',
    waits.length ? [`${waits.length} step${waits.length > 1 ? 's are' : ' is'} moved by another recipe’s use of equipment or hands, eg ${waits[0][0].recipeName}: ${waits[0][1]} `] : 'No step is moved by another recipe. ',
    h('span', { class: 'muted' }, 'Tap a step to see what it shares and why it is where it is; tap equipment to trace its use.')];
}

/** Mark the nodes in ``root``: the focused step, steps claiming the same equipment (gold), the same recipe (ring), the rest dimmed. */
export function applyHighlight(root, tl) {
  const { sel, hover, eq } = viewState;
  const byId = new Map(tl.tasks.map((t) => [t.id, t]));
  const focus = byId.get(hover || sel);
  const unitKey = (t, e) => `${e}#${t.units?.[e] ?? 0}`;
  const focusKeys = focus ? new Set(focus.eq.map((e) => unitKey(focus, e))) : null;
  for (const el of root.querySelectorAll('.tnode, .gnode')) {
    const t = byId.get(el.dataset.id);
    if (!t) continue;
    let cls = '';
    if (eq) cls = t.eq.includes(eq) ? 'hl-eq' : 'hl-dim';
    else if (focus) {
      if (t.id === focus.id) cls = 'hl-self';
      else if (t.eq.some((e) => focusKeys.has(unitKey(t, e)))) cls = 'hl-eq';
      else if (groupOf(t) === groupOf(focus)) cls = 'hl-recipe';
      else cls = 'hl-dim';
    }
    el.classList.remove('hl-self', 'hl-eq', 'hl-recipe', 'hl-dim');
    if (cls) el.classList.add(cls);
    for (const p of el.querySelectorAll('.eq-pill')) p.classList.toggle('hl', !!(eq ? p.dataset.eq === eq : focus && focus.eq.includes(p.dataset.eq) && t.eq.some((e) => e === p.dataset.eq && focusKeys.has(unitKey(t, e)))));
  }
  for (const b of root.querySelectorAll('.eq-filter')) b.classList.toggle('on', b.dataset.eq === eq);
  const reset = root.querySelector('.tl-reset');
  if (reset) reset.hidden = !sel && !eq;
  const banner = root.querySelector('.tl-banner');
  if (banner) { clear(banner); banner.append(...[bannerText(tl, recipeColors(tl))].flat(Infinity).filter((x) => x != null)); }
}

/**
 * The timeline frame: view tabs, recipe legend, equipment filter, insight banner and the chosen view.
 * ``listView()`` draws the cooking-mode list (owned by the prep page).
 */
export function timelineFrame(tl, listView, rerender) {
  const colors = recipeColors(tl);
  const res = resOf(tl);
  const root = h('div', { class: 'tl-frame' });
  const used = [...new Set(tl.tasks.flatMap((t) => t.eq))].sort((a, b) => (res[b]?.count ? 1 : 0) - (res[a]?.count ? 1 : 0) || eqName(a).localeCompare(eqName(b)));
  const tabs = h('div', { class: 'tl-tabs', role: 'tablist', 'aria-label': 'timeline views' }, VIEWS.map(([k, label]) =>
    h('button', { type: 'button', role: 'tab', class: viewState.view === k ? 'on' : '', 'aria-selected': viewState.view === k ? 'true' : 'false', onclick: () => { setView(k); viewState.hover = null; rerender(); } }, label)));
  const legend = h('div', { class: 'tl-legend' },
    h('div', { class: 'chips' }, [...colors.values()].map((c) => h('span', { class: 'rchip', style: { '--rc': c.accent } }, h('i'), c.name))),
    used.length ? h('div', { class: 'chips' }, h('small', 'Equipment:'), used.map((e) => h('button', { type: 'button', class: `eq-filter${res[e]?.count ? ' limited' : ''}`, dataset: { eq: e } },
      eqName(e), res[e]?.count ? h('small', ` ×${res[e].count}`) : null)),
    h('button', { type: 'button', class: 'tl-reset link', hidden: true }, 'Reset')) : null);
  const banner = h('div', { class: 'tl-banner', role: 'status' });
  const body = h('div', { class: 'tl-body' });
  if (viewState.view === 'list') body.append(listView());
  else {
    for (const ph of phases(tl)) {
      const draw = { graph: graphView, gantt: ganttView, clusters: clustersView }[viewState.view] || graphView;
      body.append(h('div', { class: 'tl-phase' }, h('h3', phaseTitle(ph)), draw(tl, colors, ph)));
    }
  }
  root.append(tabs, legend, banner, body);

  const hl = () => applyHighlight(root, tl);
  const target = (e) => e.target.closest?.('.tnode, .gnode');
  // the cooking list highlights on tap only, so steps never shift under the mouse
  root.addEventListener('pointerover', (e) => { if (e.pointerType !== 'mouse' || viewState.view === 'list') return; const n = target(e); const id = n?.dataset.id || null; if (id !== viewState.hover) { viewState.hover = id; hl(); } });
  root.addEventListener('pointerleave', () => { if (viewState.hover) { viewState.hover = null; hl(); } });
  root.addEventListener('click', (e) => {
    if (e.target.closest('input, a, .btn, .task-actions')) return;
    const f = e.target.closest('.eq-filter, .eq-pill');
    if (f) { viewState.eq = viewState.eq === f.dataset.eq ? null : f.dataset.eq; viewState.sel = null; hl(); e.stopPropagation(); return; }
    if (e.target.closest('.tl-reset')) { viewState.sel = viewState.eq = null; hl(); return; }
    const n = target(e);
    if (n) { viewState.eq = null; viewState.sel = viewState.sel === n.dataset.id ? null : n.dataset.id; hl(); return; }
    if (e.target.closest('.tl-body') && (viewState.sel || viewState.eq)) { viewState.sel = viewState.eq = null; hl(); }
  });
  root.addEventListener('keydown', (e) => {
    const n = target(e);
    if (n && (e.key === 'Enter' || e.key === ' ') && !e.target.closest('input, button')) { e.preventDefault(); viewState.sel = viewState.sel === n.dataset.id ? null : n.dataset.id; viewState.eq = null; hl(); }
  });
  hl();
  return root;
}

export { node as taskNode, groupOf };
