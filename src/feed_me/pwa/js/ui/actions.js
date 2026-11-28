// Operations that span several views: generating lists and timelines, ratings, notes, cooking logs.
import * as store from '../store.js';
import * as sync from '../sync.js';
import { h, clear, fmtDateTime, timeAgo, toLocalInput } from '../util.js';
import { RATING_DIMS, entityName, ratingSummary } from '../model.js';
import { buildItems, expandPlan } from '../shopping.js';
import { buildTimeline, buildTimelineWith, learnDurations, resourcesFrom } from '../timeline.js';
import { btn, dialog, field, navigate, photoInput, promptDialog, select, stars, starText, toast } from './common.js';

export function constraintCtx() {
  return {
    lookup: store.lookup, haveRefs: store.haveRefs(), equipOwned: store.equipmentOwned(),
    ratings: store.all('rating'), instances: store.all('instance'), now: Date.now(), tagName: store.tagName, tagsOf: store.tagsOf, prices: store.inventory().prices || {},
  };
}

export const summarizeNames = (ids) => ids.map((i) => entityName(store.get(i))).join(', ');

// --- shopping ---------------------------------------------------------------------------------------
const slimItem = (it) => ({
  id: it.id, ref: it.ref, name: it.name, aisle: it.aisle, aisle0: it.aisle0, kind: it.kind, qty: it.qty, unit: it.unit,
  alt: it.alt, staple: it.staple, from: [...new Set((it.uses || []).map((u) => u.name))], updated: new Date().toISOString(),
});

export function generateItems(ids, mult) {
  const plan = expandPlan(ids, store.lookup, mult);
  return buildItems(plan, { lookup: store.lookup, equipmentOwned: [...store.equipmentOwned()] }).map(slimItem);
}

export async function createShoppingList(ids, mult = 1, name) {
  const items = generateItems(ids, mult);
  const list = await store.save(store.make('shopping_list', {
    name: name || `Shopping: ${summarizeNames(ids).slice(0, 60)}`,
    source: { ids, mult }, items, generated: new Date().toISOString(),
  }));
  toast(`Shopping list with ${items.length} items`, 'good');
  navigate(`/list/${list.id}`);
  return list;
}

export async function shopInstance(list, { create = false } = {}) {
  let inst = store.all('instance').filter((i) => i.kind === 'shop' && i.of === list.id && !i.finished)
    .sort((a, b) => b.started.localeCompare(a.started))[0];
  if (!inst && create) {
    const checks = {};
    const have = store.haveRefs();
    const t = new Date().toISOString();
    for (const it of list.items) if (it.ref && have.has(it.ref)) checks[it.id] = { t, v: 'have' };
    inst = await store.save(store.make('instance', { kind: 'shop', of: list.id, started: t, finished: null, checks }));
  }
  return inst || null;
}

// --- prep timelines -------------------------------------------------------------------------------------
/** The kitchen as scheduling resources: equipment counts, capacities and environments, with the user's overrides. */
export const kitchenResources = () => resourcesFrom(store.all('equipment'), store.inventory().equip_spec || {});

/** Build a timeline: with the backend's CP-SAT solver when this device is linked, else (or if that fails) locally. */
export async function buildFor(ids, mult, opts) {
  const plan = expandPlan(ids, store.lookup, mult);
  const settings = store.settings();
  const o = {
    plan, mode: opts.mode, at: new Date(opts.at), cooks: opts.cooks ?? settings.cooks, prepAhead: opts.prepAhead ?? settings.prepAhead,
    prepEvening: opts.prepEvening ?? settings.prepEvening, adjust: learnDurations(store.all('instance')), resources: kitchenResources(),
  };
  if (!sync.isLinked()) return buildTimeline(o);
  return buildTimelineWith(o, (tasks, cooks, resources) => sync.api('/api/solve', { method: 'POST', body: { tasks, cooks, resources } }));
}

export async function timelineDialog(ids, mult = 1, existing = null) {
  const s = store.settings();
  const o = existing?.opts || {};
  let mode = o.mode || 'finish';
  const defaultAt = new Date(o.at || Date.now() + 3 * 3600000);
  defaultAt.setMinutes(0, 0, 0);
  const at = h('input', { type: 'datetime-local', value: toLocalInput(mode === 'now' ? defaultAt : new Date(o.at || defaultAt)) });
  const cooks = h('input', { type: 'number', min: 1, max: 6, value: o.cooks ?? s.cooks });
  const ahead = h('input', { type: 'checkbox', checked: o.prepAhead ?? s.prepAhead });
  const modeSel = select([['now', 'Start now'], ['start', 'Start at…'], ['finish', 'Be ready by…']], mode, (v) => { mode = v; at.hidden = v === 'now'; atF.hidden = v === 'now'; });
  const atF = field('Time', at);
  at.hidden = atF.hidden = mode === 'now';
  const mealsInput = existing ? null : h('input', { type: 'number', min: 0.25, step: 0.25, value: mult });
  const res = await dialog({
    title: existing ? 'Re-time this timeline' : 'Prep timeline',
    body: [
      h('p', { class: 'muted' }, 'The timeline schedules every recipe step backwards from when the food should be ready, respecting how many cooks there are and what equipment is busy.'),
      field('Schedule', modeSel), atF,
      h('div', { class: 'inline-fields' }, field('People cooking', cooks)),
      h('label', { class: 'row' }, ahead, h('span', `Do make-ahead steps the evening before (by ${s.prepEvening})`)),
    ],
    actions: [{ label: 'Cancel', value: null }, { label: existing ? 'Rebuild' : 'Create timeline', cls: 'primary', onclick: () => ({ mode, at: at.value, cooks: +cooks.value || 1, prepAhead: ahead.checked }) }],
  });
  if (!res) return null;
  const when = res.mode === 'now' ? new Date() : new Date(res.at);
  const opts = { mode: res.mode === 'now' ? 'start' : res.mode, at: when.toISOString(), cooks: res.cooks, prepAhead: res.prepAhead, prepEvening: s.prepEvening, label: res.mode };
  const tl = await buildFor(ids, mult, opts);
  if (existing) {
    const next = await store.save({ ...existing, opts, tl, generated: new Date().toISOString() });
    toast('Timeline rebuilt', 'good');
    return next;
  }
  const ent = await store.save(store.make('prep_timeline', {
    name: `Prep: ${summarizeNames(ids).slice(0, 60)}`, source: { ids, mult }, opts, tl,
    recipes: [...new Set(expandPlan(ids, store.lookup, mult).map((p) => p.recipe.id))], generated: new Date().toISOString(),
  }));
  navigate(`/prep/${ent.id}`);
  return ent;
}

export async function prepInstance(tl, { create = false } = {}) {
  let inst = store.all('instance').filter((i) => i.kind === 'prep' && i.of === tl.id && !i.finished)
    .sort((a, b) => b.started.localeCompare(a.started))[0];
  if (!inst && create) {
    inst = await store.save(store.make('instance', { kind: 'prep', of: tl.id, recipes: tl.recipes || [], started: new Date().toISOString(), finished: null, checks: {} }));
  }
  return inst || null;
}

// --- ratings and notes --------------------------------------------------------------------------------------
export function myRating(targetId, instanceId = null) {
  return store.all('rating').find((r) => r.target === targetId && (r.instance || null) === instanceId && r.owner === (store.state.user || 'local')) || null;
}

export async function ratingDialog(target, { instanceId = null, dims = ['ease', 'enjoyment'], title } = {}) {
  const existing = myRating(target.id, instanceId);
  const scores = { ...(existing?.scores || {}) };
  const comment = h('textarea', { rows: 3, placeholder: 'what was easy or hard? how was it?', value: existing?.comment || '' });
  const labels = Object.fromEntries(RATING_DIMS);
  const res = await dialog({
    title: title || `Rate ${entityName(target)}`,
    body: [
      ...dims.map((d) => h('div', { class: 'field' }, h('span', labels[d]), stars(scores[d], (v) => { scores[d] = v; }, { label: labels[d] }))),
      field('Comment', comment),
    ],
    actions: [{ label: 'Skip', value: null }, { label: 'Save rating', cls: 'primary', onclick: () => true }],
  });
  if (!res) return null;
  const clean = Object.fromEntries(Object.entries(scores).filter(([, v]) => v != null));
  const base = existing || store.make('rating', { target: target.id, instance: instanceId });
  return store.save({ ...base, scores: clean, comment: comment.value.trim(), rated_at: new Date().toISOString() });
}

export function ratingsView(target) {
  const rs = store.ratingsFor(target.id).filter((r) => !r.instance || true);
  const sum = ratingSummary(rs, target.id);
  const wrap = h('div');
  if (!rs.length) return h('p', { class: 'muted' }, 'No ratings yet.');
  const labels = Object.fromEntries(RATING_DIMS);
  wrap.append(h('div', { class: 'stat-row' }, RATING_DIMS.filter(([k]) => sum.dims[k] != null).map(([k, l]) =>
    h('div', { class: 'stat' }, h('b', sum.dims[k].toFixed(1) + ' ★'), h('span', l)))));
  for (const r of rs.sort((a, b) => (b.rated_at || '').localeCompare(a.rated_at || ''))) {
    wrap.append(h('p', { class: 'meta' }, h('b', r.owner === (store.state.user || 'local') ? 'you' : r.owner), ' · ',
      Object.entries(r.scores || {}).map(([k, v]) => `${labels[k] || k} ${starText(v)}`).join(' · '),
      r.comment ? ` — “${r.comment}”` : '', r.rated_at ? ` (${timeAgo(r.rated_at)})` : ''));
  }
  return wrap;
}

export async function noteDialog(target, existing = null) {
  const text = h('textarea', { rows: 4, value: existing?.text || '', placeholder: 'add a note…' });
  let photo = existing?.photo || null;
  const status = h('small', photo ? 'photo attached' : '');
  const res = await dialog({
    title: `Note on ${entityName(target)}`,
    body: [text, h('div', { class: 'row' }, photoInput(async (f) => { photo = await sync.putBlob(f); status.textContent = 'photo attached'; }, 'Take / add photo'), status)],
    actions: [{ label: 'Cancel', value: null }, { label: 'Save note', cls: 'primary', onclick: () => true }],
  });
  if (!res) return null;
  if (!text.value.trim() && !photo) return null;
  const base = existing || store.make('note', { target: target.id });
  return store.save({ ...base, text: text.value.trim(), photo });
}

export function notesView(target, rerender) {
  const notes = store.notesFor(target.id).filter((n) => !n.cover);
  const box = h('div');
  for (const n of notes.sort((a, b) => (b.updated || '').localeCompare(a.updated || ''))) {
    const mine = n.owner === (store.state.user || 'local');
    const img = h('img', { alt: 'note photo', hidden: true });
    if (n.photo) sync.blobUrl(n.photo).then((u) => u && ((img.src = u), (img.hidden = false)));
    box.append(h('div', { class: 'note' },
      h('div', { class: 'meta' }, mine ? 'you' : n.owner, ' · ', timeAgo(n.updated)),
      n.text && h('div', n.text), img,
      mine && h('div', { class: 'row' },
        btn('Edit', async () => { await noteDialog(target, n); rerender?.(); }, 'small ghost'),
        btn('Delete', async () => { await store.remove(n.id); rerender?.(); }, 'small ghost'))));
  }
  return box;
}

/** "I made this": records a preparation (for novelty and history) and asks for a rating. */
export async function logCooked(recipe, portions) {
  const t = new Date().toISOString();
  const inst = await store.save(store.make('instance', { kind: 'prep', of: null, recipes: [recipe.id], direct: true, portions, started: t, finished: t, checks: {} }));
  toast('Logged', 'good');
  await ratingDialog(recipe, { instanceId: inst.id, title: `How was ${entityName(recipe)}?` });
  return inst;
}

export const when = (iso) => (iso ? fmtDateTime(new Date(iso)) : '');
export { promptDialog, clear };
