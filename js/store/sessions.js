// Cooking sessions and kitchens as I keep them on this device (docs/design/kitchens.md, pwa.md 13.3).  A session is a class P record: the
// recipe version cooked (`of`), the kitchen, a scale, a state and an append-only list of events.  A device holds one kitchen of mine to
// begin with ("Home"), made the first time it is needed; sharing kitchens arrives with the backend.

import { whoAmI } from './reference.js';

const mineOf = async (store, type) => {
  const uid = await whoAmI(store);
  return (await store.db.scan('records', { index: 'type', lower: type, upper: type })).filter(r => !r.deleted && r.owner === uid);
};

async function me(store) {
  const uid = await whoAmI(store);
  if (!uid) throw new Error('say who you are first (Start here)');
  return uid;
}

/** My first kitchen, made as "Home" if I have none. */
export async function ensureKitchen(store) {
  const have = (await mineOf(store, 'kitchen')).sort((a, b) => (a.created < b.created ? -1 : 1));
  if (have.length) return have[0];
  const uid = await me(store), env = await store.environment();
  const rec = {
    kind: 'record', type: 'kitchen', id: env.uuid(), owner: uid, created: env.now(), stamp: env.stamp(), name: 'Home',
    members: [{ eid: env.uuid(), stamp: env.stamp(), uid, role: 'owner' }],
  };
  await store.putRecord(rec);
  return rec;
}

/** Start cooking a recipe version at a scale.  Returns the session record (state `active`, no events yet). */
export async function startSession(store, { lid, vid, scale = '1', kitchen = null, plan = null, state = 'active' }) {
  const uid = await me(store), env = await store.environment();
  const k = kitchen ? { id: kitchen } : await ensureKitchen(store);
  const rec = { kind: 'record', type: 'session', id: env.uuid(), owner: uid, created: env.now(), stamp: env.stamp(), of: { lid, vid }, kitchen: k.id, scale: String(scale), state, events: [], ...(plan ? { plan } : {}) };
  await store.putRecord(rec);
  return rec;
}

/** Save a plan for later: a session in state `planned`, with the solved timeline as its snapshot (kitchens.md 5). */
export const savePlan = (store, { lid, vid, scale, kitchen, plan }) => startSession(store, { lid, vid, scale, kitchen, plan, state: 'planned' });

/** Start cooking a planned session: it becomes `active`, keeping its plan. */
export async function activateSession(store, id) {
  const s = await getSession(store, id);
  if (!s || s.state !== 'planned') return false;
  await store.putRecord({ ...s, state: 'active', created: (await store.environment()).now(), stamp: (await store.environment()).stamp() });
  return true;
}

export const getSession = (store, id) => store.getRecord(id).then(r => (r && r.type === 'session' ? r : null));

/** My sessions, newest first, optionally of one state. */
export async function listSessions(store, state = null) {
  return (await mineOf(store, 'session')).filter(s => !state || s.state === state).sort((a, b) => (a.created < b.created ? 1 : -1));
}

/**
 * Record what happened: `{step, kind: start|wait|done|skip, until?, note?, at?}`.  The event gets an ID, a stamp and my ID, and is added to the
 * session, which gets a newer stamp.  Events only ever accumulate (they merge as a union), so a mistake is corrected by a later event.
 */
export async function addEvent(store, id, ev) {
  const s = await getSession(store, id);
  if (!s) throw new Error('no such session');
  if (s.state !== 'active') throw new Error('this session is over');
  const env = await store.environment(), uid = await me(store);
  const e = { eid: env.uuid(), stamp: env.stamp(), at: env.now(), by: uid, ...ev };
  await store.putRecord({ ...s, events: [...(s.events || []), e], stamp: env.stamp() });
  return e;
}

/** Finish or abandon a session; its events stay. */
export async function endSession(store, id, state = 'finished') {
  if (!['finished', 'abandoned'].includes(state)) throw new Error('a session ends finished or abandoned');
  const s = await getSession(store, id);
  if (!s || s.state !== 'active') return false;
  await store.putRecord({ ...s, state, stamp: (await store.environment()).stamp() });
  return true;
}

// ---- timers that are not recorded in the session (this device only) -----------------------------------------------------------

export const setLocalTimer = (store, session, step, until, label) => store.db.put('timers', { session, step, until, label });
export const clearLocalTimer = (store, session, step) => store.db.delete('timers', [session, step]);
export const localTimers = (store, session) => store.db.scan('timers', { lower: [session], upper: [session, []] });
