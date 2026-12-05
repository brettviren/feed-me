// What a form sends, applied to menus, dishes and meals (docs/design/menus-and-editing.md).  Every function takes the store and the *lineage* it changes, plus plain values as a
// form delivers them: text.  For a text value, `null` means "leave it" and the empty string means "remove it".  A change goes to the lineage's working copy (one is started from
// the current version when there is none).  A person's mistake raises an EditError with the reason in words.  A port of feed_me/edit.py, held to it by tests/vectors/menus.json.

import { DraftError } from '../core/draft.js';
import { parseDur, parseQty, TextError } from '../core/text.js';
import { UUID, VID } from '../core/refs.js';
import { loadReference } from './reference.js';
import { fileMany } from './catalogs.js';
import { LibraryError, lineageInfo, loadDraft, nameOf, reviseDraft, saveDraft } from './drafts.js';
import { composeMenu, finalFoods, newDish, versionOf } from './derive.js';

export class EditError extends LibraryError {}
export { scale as parseScale, qty as parseQuantity };
export const COURSES = ['breakfast', 'snack', 'appetizer', 'soup', 'salad', 'side', 'main', 'dessert', 'drink'];
const FIELDS = { menu: ['name', 'title', 'description', 'notes', 'course', 'tags'], meal: ['name', 'title', 'description', 'tags'], dish: ['name', 'title', 'description', 'tags'] };
const pyrepr = s => `'${String(s).replaceAll('\\', '\\\\').replaceAll("'", "\\'")}'`;

// ---- reading what a form sent
const clean = v => (v === null || v === undefined ? null : v.split(/\s+/).filter(Boolean).join(' '));
const words = text => [...new Set(text.split(/[,\s]+/).filter(w => w.trim()).map(w => w.toLowerCase().replace(/[^a-z0-9_-]+/g, '-').replace(/^-+|-+$/g, '')))].filter(Boolean).sort();
const asEditError = e => { if (e instanceof TextError || e instanceof DraftError || e instanceof LibraryError) return new EditError(e.message); return e; };
const attempt = fn => { try { const r = fn(); return r && typeof r.then === 'function' ? r.catch(e => { throw asEditError(e); }) : r; } catch (e) { throw asEditError(e); } };

/** A duration: `90` is minutes, `1h30m` or `45m` as written. */
export function dur(text) {
  const t = text.trim();
  if (/^[0-9]+$/.test(t)) return parseInt(t, 10) * 60;
  const n = parseDur(t);
  if (n === null) throw new EditError(`not a duration (like 1h30m, 45m, 90s): ${pyrepr(t)}`);
  return n;
}
const qty = text => attempt(() => parseQty(text.trim()));
function score(text, what) {
  if (!/^[0-9]+$/.test(text.trim()) || !(parseInt(text, 10) >= 1 && parseInt(text, 10) <= 5)) throw new EditError(`${what} is a score from 1 to 5, not ${pyrepr(text)}`);
  return parseInt(text, 10);
}
/** `2026-01-04 16:00` or `2026-01-04T16:00` (UTC) as the schema's time. */
function when(text) {
  const m = /^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})(?::(\d{2}))?Z?$/.exec(text.trim());
  if (!m) throw new EditError(`a time is like 2026-01-04 16:00 (UTC), not ${pyrepr(text)}`);
  return `${m[1]}T${m[2]}:${m[3] || '00'}Z`;
}
function scale(text) {
  try { return parseQty(`${text.trim()} x`).v; } catch (e) { if (e instanceof TextError) throw new EditError(`a multiplier is a number like 2 or 0.5, not ${pyrepr(text)}`); throw e; }
}

// ---- the working copy
async function working(store, lid, schemas, ...types) {
  const info = await lineageInfo(store, lid);
  if (!info) throw new EditError(`no such item ${lid}`);
  if (types.length && !types.includes(info.type)) throw new EditError(`${info.type} cannot be edited this way (only ${types.join(', ')})`);
  if (info.author !== (await loadReference(store)).uid) throw new EditError('this belongs to someone else; make your own copy (fork) to change it');
  try { return await reviseDraft(store, lid, schemas); } catch (e) { if (e instanceof LibraryError) throw new EditError(e.message); throw e; }
}

/** Change the descriptive fields of a menu, dish or meal: name, title, description, notes, course, tags. */
export async function setFields(store, lid, schemas, fields) {
  const d = await working(store, lid, schemas, 'menu', 'dish', 'meal');
  for (const [k, v] of Object.entries(fields)) {
    if (!FIELDS[d.type].includes(k)) throw new EditError(`${d.type} has no ${pyrepr(k)}`);
    if (v === null || v === undefined) continue;
    if (k === 'course' || k === 'tags') {
      const vals = words(v), bad = k === 'course' ? vals.filter(w => !COURSES.includes(w)) : [];
      if (bad.length) throw new EditError(`not a course: ${bad.join(', ')} (one of ${COURSES.join(', ')})`);
      d.set({ [k]: vals.length ? vals : null });
    } else if (k === 'notes' || k === 'description') d.set({ [k]: v.trim() || null });
    else {
      const t = clean(v);
      if (k === 'name' && !t) throw new EditError('a name is needed');
      d.set({ [k]: t || null });
    }
  }
  await saveDraft(store, d);
}

// ---- menus
/** What a menu member holds for a recipe: my own lineage floats; anything else is pinned to the version I would see. */
export async function recipeRef(store, ref) {
  const info = UUID.test(ref) ? await lineageInfo(store, ref) : null;
  if (!info && !VID.test(ref)) throw new EditError(`no such recipe ${pyrepr(ref)}`);
  if (info && info.type !== 'recipe') throw new EditError(`${pyrepr(await nameOf(store, ref))} is a ${info.type}: only recipes can be members of a menu`);
  if (info && info.author === (await loadReference(store)).uid) return ref;
  return attempt(() => versionOf(store, ref));
}

/**
 * A new menu (a working copy) of recipes, each with an optional portions multiplier.  With `serveMinutes` the menu gets one stitching step, *Serve*, that consumes every
 * final food of every member and makes the meal.  The menu is filed in `catalog`/`path` (default: the catalog Mine).
 * @param {Array<[string, string|null]>} recipes
 */
export async function createMenu(store, name, recipes, schemas, { serveMinutes = 5, description = null, catalog = 'Mine', path = [] } = {}) {
  const n = clean(name);
  if (!n) throw new EditError('a menu needs a name');
  if (!recipes.length) throw new EditError('a menu needs at least one recipe');
  const members = [];
  for (const [r, s] of recipes) members.push([await recipeRef(store, r), s === null || s === undefined || !s.trim() ? null : scale(s)]);
  const d = await attempt(() => composeMenu(store, n, members, schemas));
  if (description && description.trim()) d.set({ description: description.trim() });
  if (serveMinutes !== null) {
    const serve = d.addStep({ name: 'Serve', duration: serveMinutes * 60, active: serveMinutes * 60, outs: [d.addFood({ name: n })] });
    for (const m of d.body.members) {
      const head = VID.test(m.recipe) ? m.recipe : ((await lineageInfo(store, m.recipe)).heads.slice(-1)[0]);
      if (!head) throw new EditError('a recipe of mine that has no version yet cannot be served; finalize it first');
      for (const f of await finalFoods(store, head)) d.consumeMemberFood(serve, m.mkey, f.pkey);
    }
  }
  await saveDraft(store, d);
  await fileMany(store, [d.lid], path, catalog);
  return d.lid;
}

/** Add a recipe to a menu.  Its final foods are not consumed by anything until a step takes them. */
export async function addMember(store, lid, recipe, schemas, scaleText = null) {
  const d = await working(store, lid, schemas, 'menu');
  const mkey = d.addMember(await recipeRef(store, recipe), scaleText && scaleText.trim() ? scale(scaleText) : null);
  await saveDraft(store, d);
  return mkey;
}

export async function setMemberScale(store, lid, mkey, scaleText, schemas) {
  const d = await working(store, lid, schemas, 'menu');
  attempt(() => d.setMember(mkey, scaleText.trim() ? scale(scaleText) : null));
  await saveDraft(store, d);
}

export async function removeMember(store, lid, mkey, schemas) {
  const d = await working(store, lid, schemas, 'menu');
  if (!(d.body.members || []).some(m => m.mkey === mkey)) throw new EditError(`no member ${pyrepr(mkey)}`);
  if (d.body.members.length === 1) throw new EditError('a menu keeps at least one recipe; delete the menu instead');
  d.removeMember(mkey);
  await saveDraft(store, d);
}

/** What a menu's steps can consume: each member's final foods: [{ref: "mkey.pkey", mkey, member, name, qty, takenBy}]. */
export async function memberFoods(store, lid) {
  const d = await store.db.get('drafts', lid);
  const body = d ? d.body : (await store.head(lid)).body;
  const taken = new Map((body.steps || []).flatMap(s => (s.in || []).filter(x => x.includes('.')).map(x => [x, s])));
  const out = [];
  for (const m of body.members || []) {
    const rv = VID.test(m.recipe) ? m.recipe : ((await lineageInfo(store, m.recipe))?.heads || []).slice(-1)[0];
    if (!rv) continue;
    const rname = (await store.getVersion(rv)).body.name;
    for (const f of await finalFoods(store, rv)) {
      const ref = `${m.mkey}.${f.pkey}`;
      out.push({ ref, mkey: m.mkey, member: rname, name: f.name || '(unnamed)', qty: f.qty, takenBy: taken.has(ref) ? taken.get(ref).pkey : null });
    }
  }
  return out;
}

function put(container, key, value) { if (value) container[key] = value; else delete container[key]; }

function applyStep(d, pkey, { name = null, duration = null, active = null, text = null, consumes = null }) {
  const s = d.step(pkey);
  if (name !== null) put(s, 'name', clean(name));
  if (duration !== null) {
    if (!duration.trim()) throw new EditError('a step needs a duration');
    s.duration = dur(duration);
  }
  if (active !== null) { if (active.trim()) s.active = dur(active); else delete s.active; }
  if (text !== null) put(s, 'text', text.trim());
  if (consumes !== null) {
    const have = (s.in || []).filter(x => x.includes('.'));
    for (const ref of have) if (!consumes.includes(ref)) d.unconsumeMemberFood(pkey, ...ref.split('.'));
    for (const ref of consumes) if (!have.includes(ref)) attempt(() => d.consumeMemberFood(pkey, ...ref.split('.')));
  }
}

/** A step of the menu's own (it stitches member foods together).  `consumes` are `mkey.pkey` refs; `makes` names the food it produces (with an optional quantity). */
export async function addStep(store, lid, name, duration, schemas, { active = null, text = null, consumes = [], makes = null, makesQty = null } = {}) {
  const d = await working(store, lid, schemas, 'menu');
  if (!clean(name)) throw new EditError('a step needs a name');
  const pkey = d.addStep({ name: clean(name), duration: dur(duration || '') });
  applyStep(d, pkey, { active, text, consumes: [...consumes] });
  if (makes && makes.trim()) d.produce(pkey, d.addFood({ name: clean(makes), amount: makesQty && makesQty.trim() ? qty(makesQty) : null }));
  await saveDraft(store, d);
  return pkey;
}

export async function updateStep(store, lid, pkey, schemas, opts) {
  const d = await working(store, lid, schemas, 'menu');
  attempt(() => applyStep(d, pkey, opts));
  await saveDraft(store, d);
}

export async function removeStep(store, lid, pkey, schemas) {
  const d = await working(store, lid, schemas, 'menu');
  attempt(() => d.remove(pkey));
  await saveDraft(store, d);
}

/** Name a food a menu step makes, or give its quantity. */
export async function updateFood(store, lid, pkey, schemas, { name = null, qty: q = null } = {}) {
  const d = await working(store, lid, schemas, 'menu');
  const f = attempt(() => d.food(pkey));
  if (name !== null) put(f, 'name', clean(name));
  if (q !== null) { if (q.trim()) f.qty = qty(q); else delete f.qty; }
  await saveDraft(store, d);
}

// ---- dishes and meals
/** Record that a recipe (a dish) or a menu (a meal) was cooked: a new working copy, filed.  `record` takes the fields of `setRecord`. */
export async function cook(store, of, schemas, { name = null, catalog = 'Mine', path = [], record = {} } = {}) {
  const d = await attempt(() => newDish(store, of, schemas, { name: clean(name) || null }));
  await fileMany(store, [d.lid], path, catalog);
  if (Object.keys(record).length) await setRecord(store, d.lid, schemas, record);
  return d.lid;
}

/**
 * What the cook recorded.  `began` is a UTC time (`2026-01-04 16:00`); `duration` `1h45m` (or minutes); `cooks` a comma list of handles of people here, or names; `accuracy`,
 * `difficulty` and `enjoyment` 1 to 5.  `null` leaves a value, the empty string removes it.
 */
export async function setRecord(store, lid, schemas, { began = null, duration = null, cooks = null, scale: sc = null, notes = null, accuracy = null, difficulty = null, productName = null, productQty = null, productNotes = null, enjoyment = null }) {
  const d = await working(store, lid, schemas, 'dish', 'meal');
  const prepare = { ...(d.body.prepare || {}) }, product = { ...(d.body.product || {}) };
  const set = (target, key, value, parse = v => v.trim()) => {
    if (value === null) return;
    if (!value.trim()) delete target[key]; else target[key] = parse(value);
  };
  const users = (await store.db.scan('records', { index: 'type', lower: 'user', upper: 'user' })).filter(u => !u.deleted);
  const who = w => { w = w.trim(); const u = users.find(x => w === x.id || w === x.handle); return u ? u.id : w; };
  set(prepare, 'began', began, when);
  set(prepare, 'duration', duration, dur);
  set(prepare, 'cooks', cooks, v => v.split(',').filter(c => c.trim()).map(who));
  set(prepare, 'scale', sc, scale);
  set(prepare, 'notes', notes);
  set(prepare, 'accuracy', accuracy, v => score(v, 'accuracy'));
  set(prepare, 'difficulty', difficulty, v => score(v, 'difficulty'));
  set(product, 'name', productName, clean);
  set(product, 'qty', productQty, qty);
  set(product, 'notes', productNotes);
  set(product, 'enjoyment', enjoyment, v => score(v, 'enjoyment'));
  d.set({ prepare: Object.keys(prepare).length ? prepare : null, product: Object.keys(product).length ? product : null });
  await saveDraft(store, d);
}
