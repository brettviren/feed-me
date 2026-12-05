// The shopping lists' side of the app (docs/design/pwa.md 13.1): my lists, one list in shop mode, adding recipes to it, refreshing it against what the sources and the kitchen say,
// and Done shopping.  The derivation and the record edits are core/shopping.js and store/shoplist.js; this decides what to show and says why when something cannot be done.
import { makeShopping } from '../core/shopping.js';
import * as SL from '../store/shoplist.js';
import { listKitchens, getKitchen } from '../store/kitchens.js';
import { kindsOf } from '../store/drafts.js';
import { getSchemas } from './edit-controller.js';
import { defaultKitchen } from './kitchen-controller.js';
import { whoAmI } from '../store/reference.js';

const AISLES = ['produce', 'bakery', 'meat', 'seafood', 'dairy', 'refrigerated', 'frozen', 'grains', 'canned', 'baking', 'condiments', 'international', 'spices', 'snacks', 'beverages', 'other', 'equipment', 'staples'];

export function createListsController({ getStore, view, draw, changed }) {
  const fresh = () => ({ status: 'loading', lists: [], rec: null, kitchen: null, kitchens: [], rows: [], names: new Map(), kinds: { ingredient: [], recipe: [], menu: [] }, pick: null, diff: null, review: null, error: '', msg: '', adding: false });
  view.lists = fresh();
  const s = () => view.lists;
  let shopP = null;
  const shop = () => (shopP ||= getSchemas().then(sc => makeShopping(sc.units)));

  /** The rows a list shows: its live items with names, grouped by the aisle of each ingredient, front of the store first. */
  async function rowsOf(store, rec, kitchen) {
    const out = [];
    for (const it of (rec.items || []).filter(i => !i.deleted)) {
      const l = await store.getLineage(it.ingredient.lid), v = l && l.heads.length ? await store.getVersion(it.ingredient.vid || l.heads[l.heads.length - 1]) : null;
      out.push({ ...it, name: l ? l.name : '(not on this device)', aisle: v ? v.body.aisle || 'other' : 'other' });
    }
    const order = new Map(AISLES.map((a, i) => [a, i]));
    return out.sort((a, b) => ((order.get(a.aisle) ?? 99) - (order.get(b.aisle) ?? 99)) || (a.name.toLowerCase() < b.name.toLowerCase() ? -1 : 1));
  }

  async function load(id = null, add = null) {
    const store = getStore();
    if (!store) return;
    view.lists = { ...fresh(), msg: s().msg };
    try {
      if (!(await whoAmI(store))) { view.lists.status = 'noone'; return draw(); }
      const kitchens = await listKitchens(store);
      view.lists.kitchens = kitchens; view.lists.lists = await SL.listLists(store);
      if (add) { const l = await store.getLineage(add); view.lists.addName = l ? l.name : null; }
      if (id) {
        const rec = await store.getRecord(id);
        if (!rec || rec.type !== 'shopping_list' || rec.deleted) { view.lists.status = 'missing'; return draw(); }
        const kitchen = rec.kitchen ? await getKitchen(store, rec.kitchen) : null;
        const names = new Map();
        for (const src of (rec.sources || []).filter(x => !x.deleted)) { const l = await store.getLineage(src.target.lid); names.set(src.target.lid, l ? l.name : '(not on this device)'); }
        Object.assign(view.lists, { rec, kitchen, names, rows: await rowsOf(store, rec, kitchen), kinds: { ingredient: await kindsOf(store, 'ingredient'), recipe: await kindsOf(store, 'recipe'), menu: await kindsOf(store, 'menu') } });
        view.lists.diff = null;
      }
      view.lists.status = 'ready';
    } catch (e) { view.lists.status = 'error'; view.lists.error = e.message; }
    draw();
  }

  async function edit(fn, { keepMsg = false } = {}) {
    s().error = ''; if (!keepMsg) s().msg = '';
    try { await fn(getStore(), await shop()); } catch (e) { s().error = e.message; draw(); return false; }
    s().pick = null; s().adding = false;
    await changed();
    return true;
  }
  const opts = () => ({ kitchen: s().kitchen });
  const rec = () => s().rec;

  return {
    load,
    setPick(key, patch) { const l = s(); l.pick = { ...(l.pick && l.pick.key === key ? l.pick : { key, text: '', chosen: null, amount: '' }), ...patch, key }; draw(); },
    adding(v) { s().adding = v; draw(); },

    async create(name, kitchenId) {
      const n = String(name).trim();
      if (!n) { s().error = 'A list needs a name.'; return draw(); }
      let made = null;
      if (await edit(async (store, sh) => { made = await SL.newList(store, sh, n, { kitchen: kitchenId ? await getKitchen(store, kitchenId) : null }); })) location.hash = `#/list/${made.id}`;
    },
    /** From a recipe's page: put it on a list (an existing one, or a new one for the kitchen this device uses), then show the list. */
    async addTo(lid, listId, scale, name) {
      let rec2 = null;
      const store = getStore();
      if (!listId && !String(name || '').trim()) { s().error = 'Name the new list.'; return draw(); }
      if (await edit(async (st, sh) => { rec2 = await addToList(st, sh, { listId: listId || null, name: String(name).trim(), scale: String(scale || '1').trim() || '1', lid, kitchenId: (await defaultKitchen(store))?.id || null }); })) location.hash = `#/list/${rec2.id}`;
    },
    toggle: (eid, on, uid) => edit((store) => SL.editItem(store, rec(), eid, { checkedBy: on ? uid : '' })),
    setQty: (eid, text) => edit(async (store) => { const { parseQty } = await import('../core/text.js'); let q; try { q = parseQty(text); } catch (e) { throw new Error(e.message); } await SL.editItem(store, rec(), eid, { qty: q }); }),
    remove: eid => edit(store => SL.editItem(store, rec(), eid, { remove: true })),
    addManual: (lid, qty) => edit(store => SL.addManual(store, rec(), lid, qty)),
    addSource: (lid, scale) => edit((store, sh) => SL.addSource(store, sh, rec(), lid, scale || '1', opts())),
    setScale: (eid, scale) => edit((store, sh) => { if (!/^[0-9]+(\.[0-9]+)?$/.test(scale.trim()) || Number(scale) <= 0) throw new Error('A scale is a number like 2 or 0.5.'); return SL.changeSource(store, sh, rec(), eid, scale.trim(), opts()); }),
    removeSource: eid => edit((store, sh) => SL.changeSource(store, sh, rec(), eid, null, opts())),
    rename: name => edit(async store => { const n = String(name).trim(); if (!n) throw new Error('A list needs a name.'); const e = await store.environment(); await store.putRecord({ ...rec(), name: n, stamp: e.stamp() }); }),
    setKitchen: kid => edit(async store => { const e = await store.environment(); const r = { ...rec(), stamp: e.stamp() }; if (kid) r.kitchen = kid; else delete r.kitchen; await store.putRecord(r); }),
    delete: async () => { if (await edit(async store => { const e = await store.environment(); await store.putRecord({ ...rec(), deleted: true, stamp: e.stamp() }); })) location.hash = '#/lists'; },

    /** Show what a refresh would change; nothing is changed until it is applied. */
    async showRefresh() { s().error = ''; try { s().diff = await SL.refreshList(getStore(), await shop(), rec(), opts()); } catch (e) { s().error = e.message; } draw(); },
    hideRefresh() { s().diff = null; draw(); },
    applyRefresh: () => edit((store, sh) => SL.refreshList(store, sh, rec(), { ...opts(), apply: true })),

    /** Done shopping: review what was ticked, then add it to the kitchen's supply. */
    startReview() {
      const l = s();
      if (!l.kitchen) { l.error = 'This list is not for a kitchen, so there is no supply to add to.  Choose a kitchen first.'; return draw(); }
      l.review = l.rows.filter(r => r.checked).map(r => ({ eid: r.eid, name: r.name, text: `${r.qty.v} ${r.qty.u}` }));
      draw();
    },
    setReview(eid, text) { const r = s().review.find(x => x.eid === eid); if (r) r.text = text; },
    cancelReview() { s().review = null; draw(); },
    async finishReview() {
      const l = s();
      const amounts = {};
      try { const { parseQty } = await import('../core/text.js'); for (const r of l.review) amounts[r.eid] = parseQty(r.text); } catch (e) { l.error = e.message; return draw(); }
      if (await edit((store, sh) => SL.applyList(store, sh, rec(), l.kitchen, amounts))) { s().review = null; s().msg = `Added ${Object.keys(amounts).length} things to ${l.kitchen.name}'s supply.`; await load(rec().id); }
    },
  };
}

/** For a recipe's or menu's page: which list to add it to, and at what scale. */
export async function listChoices(store) {
  const [lists, kitchens, dk] = [await SL.listLists(store), await listKitchens(store), null];
  return { lists, kitchens, dk };
}

export async function addToList(store, sh, { listId, name, scale, lid, kitchenId }) {
  let rec = listId ? await store.getRecord(listId) : await SL.newList(store, sh, name, { kitchen: kitchenId ? await getKitchen(store, kitchenId) : null });
  const kitchen = rec.kitchen ? await getKitchen(store, rec.kitchen) : null;
  rec = await SL.addSource(store, sh, rec, lid, scale || '1', { kitchen });
  return rec;
}

export { defaultKitchen };
