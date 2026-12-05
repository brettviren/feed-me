// The kitchen editor's side of the app (docs/design/pwa.md 14.3): which kitchen is open, and every change to it.  The edits are store/kitchens.js.
import * as K from '../store/kitchens.js';
import { kindsOf } from '../store/drafts.js';
import * as prefs from './prefs.js';

export function createKitchenController({ getStore, view, draw, changed }) {
  const fresh = () => ({ status: 'loading', list: [], rec: null, kinds: { equipment: [], ingredient: [] }, names: new Map(), pick: null, error: '', adding: false });
  view.kitchen = fresh();
  const s = () => view.kitchen;

  async function load(id = null) {
    const store = getStore();
    if (!store) return;
    const keep = { pick: null };
    view.kitchen = { ...fresh(), ...keep };
    try {
      if (!(await store.meta('uid')) && !(await store.users()).length) { view.kitchen.status = 'noone'; return draw(); }
      view.kitchen.list = await K.listKitchens(store);
      if (id) {
        const rec = await K.getKitchen(store, id);
        if (!rec) { view.kitchen.status = 'missing'; return draw(); }
        const kinds = { equipment: await kindsOf(store, 'equipment'), ingredient: await kindsOf(store, 'ingredient') };
        const names = new Map();
        for (const it of [...(rec.equipment || []), ...(rec.supply || [])]) {
          const pin = it.equipment || it.ingredient, l = await store.getLineage(pin.lid);
          names.set(pin.lid, l ? l.name : '(not on this device)');
        }
        Object.assign(view.kitchen, { rec, kinds, names });
      }
      view.kitchen.status = 'ready';
    } catch (e) { view.kitchen.status = 'error'; view.kitchen.error = e.message; }
    draw();
  }

  async function edit(fn) {
    s().error = '';
    try { await fn(getStore()); } catch (e) { s().error = e instanceof K.KitchenError ? e.message : `That did not work: ${e.message}`; draw(); return false; }
    s().pick = null; s().adding = false;
    await changed();
    return true;
  }
  const id = () => s().rec.id;

  return {
    load,
    setPick(key, patch) { const k = s(); k.pick = { ...(k.pick && k.pick.key === key ? k.pick : { key, text: '', chosen: null, amount: '' }), ...patch, key }; draw(); },
    adding(v) { s().adding = v; draw(); },
    async create(name) {
      let made = null;
      if (await edit(async store => { made = await K.newKitchen(store, name); })) location.hash = `#/kitchen/${made.id}`;
    },
    rename: name => edit(store => K.rename(store, id(), name)),
    setCooks: text => edit(store => K.setCooks(store, id(), text)),
    addEquipment: (lid, count, capacity) => edit(store => K.addEquipment(store, id(), lid, count, capacity)),
    setEquipment: (eid, patch) => edit(store => K.setEquipment(store, id(), eid, patch)),
    removeEquipment: eid => edit(store => K.removeEquipment(store, id(), eid)),
    addSupply: (lid, qty) => edit(store => K.addSupply(store, id(), lid, qty)),
    setSupply: (eid, qty) => edit(store => K.setSupply(store, id(), eid, qty)),
    removeSupply: eid => edit(store => K.removeSupply(store, id(), eid)),
    /** The kitchen the planner and the lists start with on this device. */
    useHere(kid) { prefs.set('kitchen', kid); draw(); },
  };
}

/** The kitchen this device uses by default: the one chosen, else my first. */
export async function defaultKitchen(store) {
  const list = await K.listKitchens(store), chosen = prefs.get('kitchen');
  return list.find(k => k.id === chosen) || list[0] || null;
}
