// The plan page's side of the app (docs/design/pwa.md 13.2, derived-plans.md 3): read what the address asks for (a recipe or menu, a scale, a kitchen, cooks, when), prepare the
// problem, solve it, and keep the answer for the page to show.  The address carries the choices, so Back, reload and a bookmark all return to the same plan.
import { prepare } from '../store/planning.js';
import { solve } from '../core/plan.js';
import { versionOf } from '../store/derive.js';
import { savePlan, startSession, listSessions, activateSession } from '../store/sessions.js';
import { listKitchens } from '../store/kitchens.js';
import { defaultKitchen } from './kitchen-controller.js';
import * as prefs from './prefs.js';

const clockSeconds = text => { const m = /^(\d{1,2}):(\d{2})$/.exec(String(text || '').trim()); return m && +m[1] < 24 && +m[2] < 60 ? +m[1] * 3600 + +m[2] * 60 : null; };

export function createPlanController({ getStore, view, draw }) {
  const fresh = () => ({ status: 'idle', lid: null, params: {}, kitchens: [], kitchen: null, problem: null, result: null, names: new Map(), type: null, name: '', tab: 'agenda', saved: null, error: '' });
  view.plan = fresh();
  const p = () => view.plan;

  /** Read the choices out of the address query (with this device's kitchen as the default). */
  const paramsOf = (query, dflt) => ({
    scale: /^[0-9]+(\.[0-9]+)?$/.test(query.scale || '') && Number(query.scale) > 0 ? query.scale : '1',
    kitchen: query.kitchen ?? (dflt ? dflt.id : 'none'), cooks: /^[1-9][0-9]*$/.test(query.cooks || '') ? query.cooks : '',
    mode: ['now', 'at', 'ready'].includes(query.mode) ? query.mode : 'now', time: clockSeconds(query.time) === null ? '' : query.time, asap: query.asap === '1',
  });

  async function load(lid, query = {}) {
    const store = getStore();
    if (!store) return;
    const keep = { tab: p().lid === lid ? p().tab : 'agenda' };
    view.plan = { ...fresh(), status: 'loading', lid, ...keep };
    draw();
    try {
      const kitchens = await listKitchens(store), params = paramsOf(query, await defaultKitchen(store));
      const kitchen = kitchens.find(k => k.id === params.kitchen) || null;
      const vid = await versionOf(store, lid), row = await store.getVersion(vid);
      if (!['recipe', 'menu'].includes(row.body.type)) throw new Error('only a recipe or a menu can be planned');
      const problem = await prepare(store, lid, { kitchen, scale: params.scale, cooks: params.cooks ? Number(params.cooks) : null, style: params.asap ? 'asap' : 'just-in-time' });
      const result = solve(problem);
      const names = new Map();
      for (const k of Object.keys(problem.kinds)) { const r = await store.db.get('versions', k); names.set(k, r ? r.name : '?'); }
      Object.assign(view.plan, { status: 'ready', params, kitchens, kitchen, problem, result, vid, type: row.body.type, name: row.body.name, names });
    } catch (e) { Object.assign(view.plan, { status: 'error', error: e.message }); }
    draw();
  }

  /** The absolute second of day each plan time is shown at, or null when offsets are shown. */
  const startOf = () => {
    const { mode, time } = p().params, t = clockSeconds(time);
    return t === null || mode === 'now' ? null : mode === 'at' ? t : t - p().result.makespan;
  };

  const actions = {
    load, startOf,
    /** Change one choice: it goes in the address, which re-solves. */
    set(patch) {
      const q = { ...p().params, ...patch };
      const query = new URLSearchParams();
      for (const [k, v] of Object.entries(q)) if (v !== '' && v !== false && !(k === 'scale' && v === '1') && !(k === 'mode' && v === 'now')) query.set(k, v === true ? '1' : v);
      location.replace(`#/plan/${encodeURIComponent(p().lid)}${query.toString() ? '?' + query : ''}`);
    },
    tab(name) { p().tab = name; draw(); },
    async save() {
      try {
        const s = await savePlan(getStore(), { lid: p().lid, vid: p().vid, scale: p().params.scale, kitchen: p().kitchen ? p().kitchen.id : null, plan: p().result.plan });
        p().saved = s.id; p().error = '';
      } catch (e) { p().error = e.message; }
      draw();
    },
    async cookNow() {
      try {
        const s = await startSession(getStore(), { lid: p().lid, vid: p().vid, scale: p().params.scale, kitchen: p().kitchen ? p().kitchen.id : null, plan: p().result.plan });
        location.hash = `#/cook/${s.id}`;
      } catch (e) { p().error = e.message; draw(); }
    },
  };
  return actions;
}

/** Planned sessions, for the Cook page. */
export async function plannedSessions(store) {
  const out = [];
  for (const s of await listSessions(store, 'planned')) {
    const l = await store.getLineage(s.of.lid);
    out.push({ ...s, name: l ? l.name : 'a recipe' });
  }
  return out;
}

export { activateSession };
export const useKitchenPref = id => prefs.set('kitchen', id);
