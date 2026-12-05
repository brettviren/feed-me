// The draft editor's side of the app (docs/design/pwa.md 10.3): which working copy is open, and every change made to it.  A change is made on a copy of the
// working copy, so a refused edit leaves it as it was; an accepted one is kept at once ("never lose work": there is no Save), the checker is recomputed, and the
// page redraws.  The rules of editing are core/draft.js and store/drafts.js; this file decides what to show and says in words why an edit was refused.
import { loadSchemas } from '../core/validate.js';
import { Draft, DraftError, qty as parseQtyText } from '../core/draft.js';
import { parseDur, toWord, cleanText } from '../core/text.js';
import * as D from '../store/drafts.js';
import * as E from '../store/edit.js';
import { href } from './router.js';

const fetchJson = async url => { const r = await fetch(url); if (!r.ok) throw new Error(`could not read ${url}`); return r.json(); };
let schemasPromise = null;
export const getSchemas = () => (schemasPromise ||= loadSchemas(fetchJson).catch(e => { schemasPromise = null; throw e; }));

/** "25m", "1h30m", "90s", or a plain number of minutes; null if it is none of these. */
export function parseDuration(text) {
  const t = String(text).trim().toLowerCase();
  if (/^[0-9]+$/.test(t)) return parseInt(t, 10) * 60;
  return parseDur(t);
}

export function createEditController({ getStore, view, draw, changed }) {
  const fresh = () => ({ pick: null, status: 'idle', lid: null, d: null, type: null, names: new Map(), kinds: { ingredient: [], equipment: [], recipe: [] }, memberFoods: [], plan: null, draftProblems: [], asking: null, error: '', msg: '', done: null, working: false });
  view.edit = fresh();
  view.drafts = [];
  const s = () => view.edit;
  let queue = Promise.resolve();

  async function refresh() {
    const store = getStore(), schemas = await getSchemas(), e = s();
    e.names = await D.refNames(store, e.d.body);
    e.draftProblems = schemas.validateBody(e.d.snapshot(), 'draft');
    e.plan = await D.planFinalize(store, e.lid, schemas);
    e.memberFoods = e.type === 'menu' ? await E.memberFoods(store, e.lid) : [];
  }

  async function load(lid) {
    const store = getStore();
    if (!store) return;
    view.edit = { ...fresh(), status: 'loading', lid };
    draw();
    try {
      const schemas = await getSchemas();
      const d = await D.loadDraft(store, lid, schemas), info = await D.lineageInfo(store, lid);
      if (!d) { view.edit = { ...fresh(), status: 'none', lid, type: info && info.type, names: new Map(), msg: info ? info.name : '' }; return draw(); }
      Object.assign(view.edit, { status: 'ready', d, type: d.type, kinds: { ingredient: await D.kindsOf(store, 'ingredient'), equipment: await D.kindsOf(store, 'equipment'), recipe: await D.kindsOf(store, 'recipe') } });
      await refresh();
    } catch (e) { view.edit = { ...fresh(), status: 'error', lid, error: e.message }; }
    draw();
  }

  /** Make a change on a copy of the working copy; keep it if it is accepted.  `fn(draft)` may be async and may return a value. */
  function mutate(fn, { redraw = true } = {}) {
    const run = async () => {
      const e = s(), store = getStore();
      if (e.status !== 'ready') return null;
      e.error = ''; e.done = null;
      const trial = new Draft(structuredClone(e.d.body), { keygen: e.d.keygen, usedKeys: e.d.used, base: e.d.base, normalize: e.d.normalizer });
      try {
        const result = await fn(trial);
        await D.saveDraft(store, trial);
        e.d = trial;
        await refresh();
        await changed();
        if (redraw) draw();
        return result;
      } catch (err) {
        e.error = err instanceof DraftError || err instanceof D.LibraryError ? err.message : `That did not work: ${err.message}`;
        draw();
        return null;
      }
    };
    queue = queue.then(run, run);
    return queue;
  }

  const bad = msg => { throw new DraftError(msg); };
  const text = v => { const t = cleanText(v); return t || null; };

  const actions = {
    load,
    /** The picker of an ingredient or equipment under one heading: what is typed, and what is chosen. */
    setPick(key, patch) { const e = s(); e.pick = { ...(e.pick && e.pick.key === key ? e.pick : { key, text: '', chosen: null, amount: '' }), ...patch, key }; draw(); },
    clearPick() { s().pick = null; draw(); },
    get state() { return s(); },

    /** The working copies, for the New page. */
    async loadDrafts() { if (!getStore()) return; view.drafts = await D.listDrafts(getStore()); draw(); },

    /** Start a new thing and open it. */
    async create(type, name) {
      const store = getStore(), n = cleanText(name);
      if (!n) { s().error = 'A name is needed.'; return draw(); }
      try {
        const schemas = await getSchemas();
        const d = await D.createDraft(store, type, n, schemas, { fields: type === 'ingredient' ? { aisle: 'other' } : {} });
        await changed();
        location.hash = href('edit', d.lid);
      } catch (e) { s().error = e.message; draw(); }
    },

    /** From an item's page: start (or continue) a working copy of one of my things, and open it. */
    async revise(lid) {
      try {
        const schemas = await getSchemas();
        await D.reviseDraft(getStore(), lid, schemas);
        await changed();
        location.hash = href('edit', lid);
      } catch (e) { view.edit = { ...fresh(), status: 'error', error: e.message }; draw(); }
    },

    /** "I cooked this": a dish (of a recipe) or meal (of a menu), as a working copy to fill in and finalize.  `record` is what is known already. */
    async cook(of, record = {}) {
      try {
        const schemas = await getSchemas();
        const lid = await E.cook(getStore(), of, schemas, { record });
        await changed();
        location.hash = href('edit', lid);
      } catch (e) { view.edit = { ...fresh(), status: 'error', error: e.message }; draw(); }
    },

    /** From an item's page: a new working copy of mine that starts as a copy of this version, citing it. */
    async fork(vid, name) {
      try {
        const schemas = await getSchemas();
        const d = await D.forkDraft(getStore(), vid, schemas, { name: `${name} (copy)` });
        await changed();
        location.hash = href('edit', d.lid);
      } catch (e) { view.edit = { ...fresh(), status: 'error', error: e.message }; draw(); }
    },

    // ---- descriptive fields
    setText: (field, value) => mutate(d => {
      const t = text(value);
      if (field === 'name' && !t) bad('A name is needed.');
      d.set({ [field]: t });
    }),
    setCourse: courses => mutate(d => d.set({ course: courses.length ? courses : null })),
    setTags: value => mutate(d => { const tags = [...new Set(String(value).split(/[,\s]+/).map(toWord).filter(Boolean))]; d.set({ tags: tags.length ? tags : null }); }),
    setField: (field, value) => mutate(d => d.set({ [field]: value === '' || value === null ? null : value })),
    setNumber: (field, value) => mutate(d => {
      const t = String(value).trim();
      if (!t) return d.set({ [field]: null });
      if (!/^[1-9][0-9]*$/.test(t)) bad(`${field} is a whole number`);
      d.set({ [field]: parseInt(t, 10) });
    }),
    setAllergens: list => mutate(d => d.set({ allergens: list.length ? list : null })),

    // ---- ingredients (the foods the recipe starts with)
    addIngredient: (lid, amount) => mutate(d => { d.addIngredient(lid, amount); }),
    setAmount: (pkey, amount) => mutate(d => { d.food(pkey).qty = parseQtyText(amount); }),
    swapIngredient: (pkey, lid) => mutate(d => d.retarget(pkey, lid)),
    removeFood: pkey => mutate(d => d.remove(pkey)),

    /** A new ingredient or equipment made on the spot (a working copy of its own, finalized with whatever uses it), returning its lineage. */
    async newKind(type, name) {
      const store = getStore(), n = cleanText(name);
      if (!n) { s().error = 'A name is needed.'; draw(); return null; }
      try {
        const schemas = await getSchemas();
        const k = await D.createDraft(store, type, n, schemas, { fields: type === 'ingredient' ? { aisle: 'other' } : {} });
        s().kinds[type] = await D.kindsOf(store, type);
        return k.lid;
      } catch (e) { s().error = e.message; draw(); return null; }
    },

    // ---- a menu's members and its own steps
    addMember: (lid, scale) => mutate(async d => { d.addMember(await E.recipeRef(getStore(), lid), scale && scale.trim() ? E.parseScale(scale) : null); }),
    setMemberScale: (mkey, scale) => mutate(d => d.setMember(mkey, scale.trim() ? E.parseScale(scale) : null)),
    removeMember: mkey => mutate(d => { if ((d.body.members || []).length === 1) bad('A menu keeps at least one recipe.'); d.removeMember(mkey); }),
    useMemberFood: (step, ref, on) => mutate(d => (on ? d.consumeMemberFood(step, ...ref.split('.')) : d.unconsumeMemberFood(step, ...ref.split('.')))),
    /** One step, Serve, that takes every food the members offer and makes the meal. */
    addServe: () => mutate(async d => {
      const foods = await E.memberFoods(getStore(), d.lid);
      const serve = d.addStep({ name: 'Serve', duration: 300, active: 300, outs: [d.addFood({ name: d.body.name })] });
      for (const f of foods) if (!f.takenBy) d.consumeMemberFood(serve, f.mkey, f.ref.split('.')[1]);
    }),

    // ---- a dish or meal: the record of cooking
    setRecord(patch) {
      const run = async () => {
        const e = s();
        if (e.status !== 'ready') return;
        e.error = '';
        try {
          const schemas = await getSchemas();
          await E.setRecord(getStore(), e.lid, schemas, patch);
          e.d = await D.loadDraft(getStore(), e.lid, schemas);
          await refresh();
          await changed();
        } catch (err) { e.error = err.message; }
        draw();
      };
      queue = queue.then(run, run);          // edits made in quick succession (tabbing through the fields) are made one after the other
      return queue;
    },

    // ---- steps
    addStep: (name, duration) => mutate(d => {
      const secs = parseDuration(duration || '10m');
      if (secs === null) bad(`'${duration}' is not a duration: try 25m or 1h30m`);
      d.addStep({ name: text(name) || `Step ${(d.body.steps || []).filter(x => !x.auto).length + 1}`, duration: secs });
    }),
    setStep: (pkey, field, value) => mutate(d => {
      const st = d.step(pkey);
      if (field === 'duration' || field === 'active') {
        const t = String(value).trim();
        if (!t && field === 'active') { delete st.active; return; }
        const secs = parseDuration(t);
        if (secs === null) bad(`'${value}' is not a duration: try 25m or 1h30m`);
        st[field] = secs;
      } else { const t = text(value); if (t) st[field] = t; else delete st[field]; }
    }),
    toggleUse: (step, food, on) => mutate(d => (on ? d.consume(step, food) : d.unconsume(step, food))),
    addOutput: (step, name, amount) => mutate(d => {
      const n = text(name);
      if (!n) bad('The food needs a name.');
      const pk = d.addFood({ name: n, amount: String(amount).trim() || null });
      d.produce(step, pk);
    }),
    setFood: (pkey, field, value) => mutate(d => {
      const f = d.food(pkey);
      if (field === 'qty') { const t = String(value).trim(); if (t) f.qty = parseQtyText(t); else delete f.qty; }
      else { const t = text(value); if (t) f[field] = t; else delete f[field]; }
    }),
    addEquipment: (step, lid) => mutate(d => { d.addAlloc(step, lid); }),
    removeEquipment: (step, akey) => mutate(d => d.removeAlloc(step, akey)),
    moveStep: (pkey, dir) => mutate(d => {
      const all = [...d.body.steps].sort((a, b) => (a.seq ?? 1e9) - (b.seq ?? 1e9));
      const visible = all.filter(x => !x.auto), i = visible.findIndex(x => x.pkey === pkey), j = i + dir;
      if (j < 0 || j >= visible.length) return;
      d.moveStep(pkey, all.indexOf(visible[j]) + 1);
    }),
    removeStep: pkey => mutate(d => d.remove(pkey)),

    // ---- finalizing and discarding
    askFinalize() { s().asking = 'finalize'; s().done = null; draw(); },
    cancel() { s().asking = null; draw(); },
    async finalize() {
      const e = s();
      if (e.working || !e.plan || e.plan.problems.length) return;
      e.working = true; draw();
      try {
        const schemas = await getSchemas();
        const res = await D.finalize(getStore(), e.lid, schemas, { plan: e.plan });
        e.done = { versions: res.versions.length, items: D.planCreates(res.plan).map(i => ({ lid: i.lid, name: i.name, action: i.action })) };
        e.asking = null;
        e.d = await D.loadDraft(getStore(), e.lid, schemas);
        await refresh();
        await changed();
      } catch (err) { e.error = err.message; }
      e.working = false; draw();
    },
    async discard() {
      const e = s();
      try { await D.discardDraft(getStore(), e.lid); await changed(); location.hash = href('draft'); } catch (err) { e.error = err.message; draw(); }
    },
  };
  return actions;
}
