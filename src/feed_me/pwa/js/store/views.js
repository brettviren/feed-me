// What the item pages show, as plain data: recipe, menu, dish and meal (the graph kinds) and ingredient and equipment (the kinds).
// Port of feed_me/pages.py `item`, held to it by tests/vectors/pages.json.  No DOM here: ui/ draws these.  Links are `{type, lid, vid?, name}`
// and become addresses in the UI.  Working copies of my own unfinished drafts are not shown yet (they arrive with editing).

import { fmtDur } from '../core/text.js';
import { GENERATION } from './layout.js';
import { Searcher } from './search.js';
import { loadReference } from './reference.js';
import { yoursFor } from './yours.js';

export const GRAPH_TYPES = ['recipe', 'menu', 'dish', 'meal'];
export const KIND_TYPES = ['ingredient', 'equipment'];
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const VID = /^sha256:[0-9a-f]{64}$/;
const KIND_FIELDS = ['aisle', 'animal', 'allergens', 'staple', 'density', 'grams_per', 'capacity', 'states', 'volume'];
const byKey = (a, b) => (a.seq || 0) - (b.seq || 0) || (a.pkey < b.pkey ? -1 : a.pkey > b.pkey ? 1 : 0);

/** "2 cup", a bare count as "2", `to_taste` as "to taste"; nothing as "". */
export function qtyText(q) {
  if (!q) return '';
  if (q.u === 'to_taste') return 'to taste';
  if (q.u === 'each') return String(q.v);
  return `${q.v} ${q.u}`;
}

export const timeText = seconds => (seconds ? fmtDur(seconds) : 'none stated');

/** A lineage ID from an address part: the UUID itself or a slug of mine; null if there is no such lineage of that type. */
export async function resolveRef(store, type, ref) {
  const R = await loadReference(store);
  const lid = UUID.test(ref) ? ref : R.slugs.get(`${type}:${ref}`);
  const l = lid && await store.getLineage(lid);
  return l && l.type === type ? lid : null;
}

async function handleOf(store, R, uid) {
  const u = await store.db.get('records', uid);
  return u && u.handle ? u.handle : String(uid).slice(0, 8);
}

/** The page of one item, or null when this device has no such thing.  `vid` selects an older version (default: the current one). */
export async function itemView(store, type, ref, vid = null) {
  const lid = await resolveRef(store, type, ref);
  if (!lid) return null;
  const R = await loadReference(store), s = new Searcher(store, R);
  const lineage = await store.getLineage(lid);
  const heads = lineage.heads;
  if (vid !== null && (!VID.test(vid) || await s.lineageOf(vid) !== lid)) return null;
  const shown = vid || heads[heads.length - 1];
  const row = shown ? await s.versionRow(shown) : null;
  if (!row) return null;
  if (row.generation > GENERATION) return { type, lid, name: row.name || '(newer than this software)', vid: shown, unreadable: true, generation: row.generation };
  const body = JSON.parse(row.text);
  const link = async v => {
    const l = await s.lineageOf(v);
    const li = l && await store.getLineage(l);
    return li ? { type: li.type, lid: l, name: li.name, vid: v } : { type: null, lid: null, name: null, vid: v };
  };
  const who = async l => { const li = await store.getLineage(l); return { type: li ? li.type : null, lid: l, name: li ? li.name : null }; };
  const versions = await s.db.scan('versions', { index: 'lid', lower: lid, upper: lid });
  const page = {
    type, lid, vid: shown, name: body.name ?? null, title: body.title ?? null, slug: R.lidSlugs.get(lid) ?? null, body, heads, isHead: heads.includes(shown),
    diverged: heads.length > 1, state: 'ready',
    author: { uid: body.author, handle: await handleOf(store, R, body.author) }, mine: body.author === R.uid, hasDraft: !!(await store.db.get('drafts', lid)),
    finalizedAt: row.env && row.env.finalized_at ? row.env.finalized_at : null,
    description: body.description ?? null, notes: body.notes ?? null, tags: body.tags || [], links: body.links || [], credits: body.credits || [],
    history: history(versions).map(h => ({ ...h, current: heads.includes(h.vid), shown: h.vid === shown })),
    derivedFrom: await Promise.all(versions.filter(v => !v.prev.length).flatMap(v => JSON.parse(v.text).from || []).map(link)),
    filed: filed(R, lid), yours: yoursFor(R, lid, shown),
  };
  if (GRAPH_TYPES.includes(type)) Object.assign(page, await graphPage(store, s, body, link, who));
  else Object.assign(page, await kindPage(store, s, R, lid, shown, body, link));
  return page;
}

/** The versions of a lineage, parents before children: [{vid, prev, schema, name}]. */
function history(versions) {
  const by = new Map(versions.map(v => [v.vid, v]));
  const order = [], seen = new Set();
  const visit = v => {
    if (seen.has(v)) return;
    seen.add(v);
    for (const p of by.get(v).prev) if (by.has(p)) visit(p);
    order.push(v);
  };
  for (const v of [...by.keys()].sort()) visit(v);
  return order.map(v => ({ vid: v, prev: by.get(v).prev, schema: by.get(v).generation, name: by.get(v).name }));
}

/** Where a lineage is filed in my catalogs: [{catalog, path: "Dessert/Cooked", pinned, follow}]. */
function filed(R, lid) {
  const out = [];
  for (const cat of R.catalogs) {
    const items = (cat.items || []).filter(i => !i.deleted);
    const byEid = new Map(items.map(i => [i.eid, i]));
    for (const i of items) {
      if (i.kind !== 'entry' || !i.target || i.target.lid !== lid) continue;
      const path = [];
      for (let p = i.parent ? byEid.get(i.parent) : null; p; p = p.parent ? byEid.get(p.parent) : null) path.unshift(p.name);
      out.push({ catalog: cat.name, eid: i.eid, path: path.join('/'), pinned: i.target.vid ?? null, follow: !!i.follow });
    }
  }
  return out;
}

async function graphPage(store, s, body, link, who) {
  const f = await s.facts(body);
  const foods = Object.fromEntries((body.foods || []).map(x => [x.pkey, x]));
  const uses = Object.fromEntries(f.ingredients.map(u => [u.food, u]));
  const members = await s.members(body);
  const memberNames = {};
  for (const [mkey, mb] of Object.entries(members)) for (const x of mb.foods || []) memberNames[`${mkey}.${x.pkey}`] = `${mb.name}: ${x.name || '(unnamed)'}`;

  const foodName = ref => {
    if (ref.includes('.')) return memberNames[ref] ?? ref;
    const x = foods[ref] || {};
    if (ref in uses) return uses[ref].kind.name;
    if (x.name) return x.name;
    const maker = (body.steps || []).find(st => (st.out || []).includes(ref));
    if (maker && maker.auto && (maker.in || []).length) return `part of ${foodName(maker.in[0])}`;
    return maker && maker.name ? `(${maker.name} output)` : ref;
  };
  const steps = [...(body.steps || [])].sort(byKey).map(st => ({
    pkey: st.pkey, seq: st.seq ?? null, name: st.name ?? null, text: st.text ?? null, auto: !!st.auto, duration: st.duration, durationText: fmtDur(st.duration),
    activeText: st.active ? fmtDur(st.active) : null, inputs: (st.in || []).map(foodName), outputs: (st.out || []).map(foodName),
    equipment: f.equipment.filter(e => e.step === st.pkey).map(e => ({ type: 'equipment', lid: e.kind.lid, vid: e.kind.vid, name: e.kind.name, count: e.count, load: e.load, state: e.state })),
    loads: st.loads || {}, scaling: st.scaling ?? null,
  }));
  const isPartitionOutput = pkey => (body.steps || []).some(st => st.auto && (st.out || []).includes(pkey));
  const equipment = new Map();
  for (const e of f.equipment) {
    if (!equipment.has(e.kind.lid)) {
      equipment.set(e.kind.lid, { type: 'equipment', lid: e.kind.lid, vid: e.kind.vid, name: e.kind.name, states: f.equipment.filter(e2 => e2.kind.lid === e.kind.lid && Object.keys(e2.state).length).map(e2 => e2.state) });
    }
  }
  const memberLink = async m => (VID.test(m.recipe) ? link(m.recipe) : who(m.recipe));
  const of = typeof body.of === 'string' ? await memberLink({ recipe: body.of }) : null;
  return {
    course: body.course || [], origin: body.origin ?? null, difficulty: body.difficulty ?? null,
    facts: {
      totalTime: f.totalTime, totalTimeText: timeText(f.totalTime), activeTimeText: f.activeTime ? fmtDur(f.activeTime) : null, portions: f.portions, steps: f.steps,
      diet: f.diet, dietKnown: f.dietKnown, declared: f.declared, ingredientCount: f.total, allergens: [...f.allergens].sort(), animals: [...f.animals].sort(),
    },
    ingredients: f.ingredients.map(u => ({ type: 'ingredient', lid: u.kind.lid, vid: u.kind.vid, name: u.kind.name, qty: qtyText(u.qty), description: u.description, aisle: u.kind.aisle, animal: u.kind.animal, allergens: u.kind.allergens, food: u.food })),
    products: (body.foods || []).filter(x => !('ingredient' in x) && !isPartitionOutput(x.pkey)).map(x => ({ name: x.name || '(unnamed)', qty: qtyText(x.qty), virtual: !!x.virtual, holds: x.holds || [], maxHold: x.max_hold ?? null })),
    steps, equipment: [...equipment.values()],
    members: await Promise.all((body.members || []).filter(m => typeof m.recipe === 'string').map(async m => ({ mkey: m.mkey, scale: m.scale ?? null, ...(await memberLink(m)) }))),
    of,
  };
}

async function kindPage(store, s, R, lid, vid, body, link) {
  const members = new Set((await s.versionsOf(lid)));
  const canon = s.canonical(vid);
  const classes = [...R.canon].filter(([, c]) => c === canon).map(([m]) => m).sort();
  const same = [];
  for (const m of classes) if (await s.lineageOf(m) !== lid) same.push(m);
  const targets = new Set([...members, ...same]);
  const role = body.type;
  const users = new Map();                                   // graph vid -> rows of `uses`, for the amounts
  for (const ref of targets) {
    for (const r of await store.db.scan('uses', { lower: [role, ref], upper: [role, ref, []] })) {
      if (!users.has(r.vid)) users.set(r.vid, []);
      users.get(r.vid).push(r);
    }
  }
  const usedBy = [];
  for (const [uvid, rows] of users) {
    const qty = rows.filter(r => r.v !== null).sort((a, b) => (a.pkey < b.pkey ? -1 : a.pkey > b.pkey ? 1 : 0)).map(r => qtyText({ v: r.v, u: r.u })).join(', ');
    usedBy.push({ ...(await link(uvid)), qty });
  }
  usedBy.sort((a, b) => (a.vid < b.vid ? -1 : 1));
  usedBy.sort((a, b) => ((a.name || '').toLowerCase() < (b.name || '').toLowerCase() ? -1 : (a.name || '').toLowerCase() > (b.name || '').toLowerCase() ? 1 : 0));
  return {
    fields: Object.fromEntries(KIND_FIELDS.filter(k => k in body).map(k => [k, body[k]])), nutrition: body.nutrition ?? null,
    equivalents: await Promise.all(same.map(async m => ({ ...(await link(m)), canonical: m === canon }))),
    canonical: canon !== vid ? canon : null, usedBy,
  };
}
