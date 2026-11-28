// Prep timelines: a time-ordered checklist of steps across recipes, with actual times recorded.
import * as store from '../store.js';
import { h, clear, fmtClock, fmtDay, fmtDateTime, fmtDuration, timeAgo } from '../util.js';
import { entityName, RATING_DIMS } from '../model.js';
import { shiftTimeline } from '../timeline.js';
import { badge, btn, confirmDialog, dialog, empty, link, navigate, pageHeader, pickEntities, promptDialog, stars, toast } from './common.js';
import { icon } from './icon.js';
import { createShoppingList, myRating, prepInstance, timelineDialog } from './actions.js';
import { depBadges, eqPills, recipeColors, taskNode, timelineFrame, waitNote } from './tlviews.js';

export async function prepsList(ctx) {
  ctx.live();
  const tls = store.all('prep_timeline').sort((a, b) => (b.tl?.mealAt || '').localeCompare(a.tl?.mealAt || ''));
  return h('div',
    pageHeader('Prep timelines', btn('+ New timeline…', async () => {
      const ids = await pickEntities({ title: 'Prepare…', types: ['recipe', 'meal', 'batch'] });
      if (ids?.length) await timelineDialog(ids, 1);
    }, 'primary')),
    tls.length ? h('div', { class: 'grid' }, tls.map((t) => {
      const inst = store.all('instance').filter((i) => i.kind === 'prep' && i.of === t.id).sort((a, b) => b.started.localeCompare(a.started))[0];
      const total = t.tl?.tasks?.length || 0;
      const done = inst ? Object.values(inst.checks || {}).filter((c) => c.done).length : 0;
      return h('a', { class: 'recipe-card', href: `#/prep/${t.id}` }, h('h3', t.name),
        h('p', { class: 'meta' }, t.tl ? `Ready ${fmtDateTime(new Date(t.tl.mealAt))}` : '', ` · ${total} tasks`),
        inst ? h('div', { class: 'progress' }, h('i', { style: { width: `${total ? (done / total) * 100 : 0}%` } })) : null,
        inst?.finished ? h('p', { class: 'meta' }, `Cooked ${timeAgo(inst.finished)}`) : null);
    })) : empty('No timelines yet. Make one from a recipe, a meal or a batch plan.', btn('Choose recipes…', async () => {
      const ids = await pickEntities({ title: 'Prepare…', types: ['recipe', 'meal', 'batch'] });
      if (ids?.length) await timelineDialog(ids, 1);
    }, 'primary')));
}

export async function prepView(ctx, id) {
  const t = store.get(id);
  if (!t || t.type !== 'prep_timeline') return empty('Timeline not found.', link('/preps', 'Back'));
  ctx.live();
  const timer = setInterval(() => { if (document.visibilityState === 'visible' && !document.querySelector('dialog[open]') && !document.activeElement?.matches?.('textarea, input[type=text], input[type=number], input[type=search]')) ctx.rerender(); }, 30000);
  ctx.onDestroy(() => clearInterval(timer));

  const inst = await prepInstance(t);
  const checks = inst?.checks || {};
  const tasks = t.tl?.tasks || [];
  const now = Date.now();
  const doneCount = tasks.filter((k) => checks[k.id]?.done).length;
  const canEdit = t.owner === (store.state.user || 'local') || t._access === 'write';

  const mark = async (task, patch) => {
    const cur = await prepInstance(store.get(t.id), { create: true });
    const prev = cur.checks?.[task.id] || {};
    const next = { ...(cur.checks || {}), [task.id]: { ...prev, ...patch, t: new Date().toISOString() } };
    for (const k of Object.keys(next[task.id])) if (next[task.id][k] === undefined) delete next[task.id][k];
    const saved = await store.save({ ...cur, checks: next });
    const all = (store.get(t.id).tl?.tasks || []).every((x) => saved.checks[x.id]?.done);
    if (all && !saved.finished) await finishCooking(store.get(t.id), saved);
  };

  const nextTask = tasks.find((k) => !checks[k.id]?.done);
  const nextCard = nextTask ? (() => {
    const start = new Date(nextTask.start);
    const mins = Math.round((start - now) / 60000);
    const c = checks[nextTask.id];
    return h('div', { class: 'card', style: { borderColor: 'var(--accent)' } },
      h('div', { class: 'meta' }, 'Next up'),
      h('div', { class: 'rn' }, nextTask.recipeName), h('p', { style: { fontWeight: 600, margin: '.2rem 0' } }, nextTask.text),
      h('p', { class: 'meta' }, c?.started ? `started ${timeAgo(c.started)}` : mins > 0 ? `starts at ${fmtClock(start)}, in ${fmtDuration(mins)}` : `was due at ${fmtClock(start)}, ${fmtDuration(-mins)} ago`),
      h('div', { class: 'row' }, !c?.started ? btn('Start', () => mark(nextTask, { started: new Date().toISOString() }), 'primary') : null,
        btn('Done', () => mark(nextTask, { started: c?.started, done: new Date().toISOString() }), c?.started ? 'primary' : '')));
  })() : null;

  const colors = recipeColors(t.tl);
  const listView = () => {
    let lastDay = null;
    const rows = [];
    for (const task of tasks) {
      const start = new Date(task.start);
      const key = `${task.phase}:${start.toDateString()}`;
      if (key !== lastDay) {
        lastDay = key;
        rows.push(h('div', { class: 'timeline-day' }, `${fmtDay(start)}`, task.phase === 'pre' ? ' · prepare ahead' : ' · cooking day'));
      }
      const c = checks[task.id] || {};
      const overdue = !c.done && new Date(task.end) < now;
      const running = c.started && !c.done;
      const actual = c.started && c.done ? (new Date(c.done) - new Date(c.started)) / 60000 : null;
      const note = waitNote(t.tl, task);
      rows.push(taskNode(t.tl, colors, task, `task rail ${c.done ? 'done' : ''} ${running ? 'running' : ''} ${overdue ? 'overdue' : ''}`, {},
        h('input', { type: 'checkbox', checked: !!c.done, 'aria-label': `done: ${task.text.slice(0, 40)}`, onchange: (e) => mark(task, e.target.checked ? { done: new Date().toISOString() } : { done: undefined }) }),
        h('div', { class: 'when' }, fmtClock(start), h('small', `${fmtDuration(task.active + task.wait)}`)),
        icon(store.get(task.recipe), { size: 30 }),
        h('div', { class: 'body' }, h('div', { class: 'rn' }, task.recipeName), h('div', task.text),
          h('div', { class: 'gline' }, eqPills(t.tl, task), depBadges(t.tl, task)),
          note ? h('div', { class: 'wait-note' }, '⏳ ', note) : null,
          h('small', { class: 'muted' }, [task.active ? `${fmtDuration(task.active)} hands-on${t.tl.cooks > 1 && task.cook != null ? ` (cook ${task.cook + 1})` : ''}` : '', task.wait ? `${fmtDuration(task.wait)} waiting` : '',
            actual != null ? `actually took ${fmtDuration(actual)}` : running ? `running ${timeAgo(c.started)}` : ''].filter(Boolean).join(' · '))),
        !c.done && !c.started ? h('span', { class: 'task-actions' }, btn('Start', () => mark(task, { started: new Date().toISOString() }), 'small')) : null));
    }
    return h('div', nextCard, rows);
  };

  return h('div',
    h('p', link('/preps', '← Prep timelines')),
    h('div', { class: 'hero' }, h('div', { class: 'grow' }, h('h1', t.name),
      h('p', { class: 'meta' }, `Food ready ${fmtDateTime(new Date(t.tl.mealAt))} · first task ${fmtDateTime(new Date(t.tl.start))}`),
      h('p', { class: 'meta' }, `${t.opts?.cooks || 1} cook${(t.opts?.cooks || 1) > 1 ? 's' : ''} · ${fmtDuration(t.tl.dayMinutes)} on the day`, t.tl.preCount ? ` · ${t.tl.preCount} make-ahead tasks` : ''),
      inst?.finished ? h('p', { class: 'meta' }, `Cooked ${fmtDateTime(new Date(inst.finished))}`) : null),
      h('div', { class: 'row' }, canEdit ? btn('Re-time…', async () => { await timelineDialog(t.source.ids, t.source.mult, t); }) : null,
        canEdit && t.opts?.mode === 'start' && !inst ? btn('Start now', async () => {
          const delta = (Date.now() - new Date(t.tl.start)) / 60000;
          await store.save({ ...t, tl: shiftTimeline(t.tl, delta), opts: { ...t.opts, at: new Date().toISOString() } });
          await prepInstance(store.get(t.id), { create: true });
        }, 'primary') : null,
        btn('Rename', async () => { const n = await promptDialog('Timeline name', t.name); if (n) await store.save({ ...store.get(t.id), name: n }); }),
        btn('🛒 Shopping list', () => createShoppingList(t.source.ids, t.source.mult || 1)),
        btn('Share…', () => navigate(`/share?entity=${t.id}`)))),
    h('div', { class: 'card' }, h('div', { class: 'progress' }, h('i', { style: { width: `${tasks.length ? (doneCount / tasks.length) * 100 : 0}%` } })),
      h('p', { class: 'meta' }, `${doneCount} of ${tasks.length} tasks done`),
      h('div', { class: 'row' },
        inst && !inst.finished ? btn('Finish cooking…', () => finishCooking(t, inst), 'small') : null,
        inst?.finished ? btn('How was the meal?', () => mealRating(t, inst), 'small') : null,
        inst?.finished ? btn('Cook again (reset checks)', async () => { await prepInstance(t, { create: true }); }, 'small') : null)),
    timelineFrame(t.tl, listView, () => ctx.rerender()),
    h('p', { class: 'muted' }, 'Timings are estimates that improve: when you Start and finish tasks here, the actual durations are used the next time you build a timeline with the same recipes.'),
    canEdit ? h('p', btn('Delete timeline', async () => { if (await confirmDialog(`Delete “${t.name}”?`, { ok: 'Delete', danger: true })) { await store.remove(t.id); navigate('/preps'); } }, 'danger small')) : null);
}

/** Per-recipe rating of one dimension in a single dialog. */
async function multiRating(recipeIds, dim, instanceId, title, intro) {
  const recipes = recipeIds.map((i) => store.get(i)).filter(Boolean);
  const scores = new Map();
  const comments = new Map();
  const label = Object.fromEntries(RATING_DIMS)[dim];
  const res = await dialog({
    title, wide: true,
    body: [h('p', { class: 'muted' }, intro), ...recipes.map((r) => {
      const prev = myRating(r.id, instanceId);
      scores.set(r.id, prev?.scores?.[dim] ?? null);
      return h('div', { class: 'card' }, h('b', r.name), h('div', { class: 'row' }, h('span', label), stars(scores.get(r.id), (v) => scores.set(r.id, v), { label })),
        h('input', { type: 'text', class: 'wide', placeholder: 'comment (optional)', value: prev?.comment || '', oninput: (e) => comments.set(r.id, e.target.value) }));
    })],
    actions: [{ label: 'Skip', value: null }, { label: 'Save', cls: 'primary', value: true }],
  });
  if (!res) return;
  for (const r of recipes) {
    const v = scores.get(r.id);
    if (v == null && !comments.get(r.id)) continue;
    const prev = myRating(r.id, instanceId);
    const base = prev || store.make('rating', { target: r.id, instance: instanceId, scores: {} });
    await store.save({ ...base, scores: { ...(base.scores || {}), ...(v != null ? { [dim]: v } : {}) }, comment: comments.get(r.id) || base.comment || '', rated_at: new Date().toISOString() });
  }
  toast('Thanks, saved', 'good');
}

async function finishCooking(t, inst) {
  const done = await store.save({ ...inst, finished: new Date().toISOString(), recipes: t.recipes || inst.recipes });
  toast('Cooking logged', 'good');
  await multiRating(done.recipes, 'ease', done.id, 'How was the prep?', 'Rate how easy each recipe was to make. Anything that was fiddly or surprisingly simple is worth a comment.');
}

async function mealRating(t, inst) {
  await multiRating(inst.recipes || t.recipes || [], 'enjoyment', inst.id, 'How was the meal?', 'How much did you enjoy each dish?');
}
