// The sync engine (docs/design/protocol.md 6.2, 6.3, 6.6, 6.8, 6.9): one pass sends what changed here and brings in what changed there, for each
// subscription, and is safe to interrupt, repeat or abandon at any point.
//
//   me  ->  for own, each kitchen, shared:  push the outbox in chunks, pull pages until `more` is false, keep the cursor after each page.
//
// Every pulled line goes through the store's `ingest`, which verifies version and blob IDs against their bytes, so a backend cannot put a wrongly named
// thing on this device.  A refused pushed line is kept apart and never resent unchanged.  Nothing here polls: callers decide when to run a pass.

import { ApiError, NetError, WrongBackend, Incompatible } from './client.js';
import { pending, lineFor, done } from '../store/outbox.js';

class Resync extends Error {}
class Ended extends Error {}

const sizeOf = o => JSON.stringify(o).length;

/** Group items into chunks of at most `lines` lines and about `bytes` bytes. */
export function chunk(items, lines = 500, bytes = 1_000_000) {
  const out = [];
  let cur = [], size = 0;
  for (const it of items) {
    const n = sizeOf(it.push);
    if (cur.length && (cur.length >= lines || size + n > bytes)) { out.push(cur); cur = []; size = 0; }
    cur.push(it); size += n;
  }
  if (cur.length) out.push(cur);
  return out;
}

export class SyncEngine {
  /** @param {{store: object, backend: object, link: object, onState?: (s: object) => void, onLost?: () => void}} o */
  constructor({ store, backend, link, onState = () => {}, onLost = () => {} }) {
    Object.assign(this, { store, backend, link, onState, onLost });
    this.running = null;
    this.state = { phase: 'idle', lastOk: null, error: null, refused: [], problems: [], pending: 0, unread: 0, subscriptions: [], pulled: 0, pushed: 0 };
  }

  #set(patch) { Object.assign(this.state, patch); this.onState({ ...this.state }); }

  /** One pass.  A second call while one is running joins it. */
  run({ limit = 200 } = {}) {
    if (this.running) return this.running;
    this.running = this.#pass(limit).finally(() => { this.running = null; });
    return this.running;
  }

  async #pass(limit) {
    this.#set({ phase: 'syncing', error: null, pulled: 0, pushed: 0 });
    try {
      await this.backend.verify();
      const me = await this.backend.call('me');
      const subs = me.subscriptions.map(s => s.id);
      await this.#endedKitchens(subs);
      for (const sub of ['own', ...subs.filter(s => s.startsWith('kitchen:')), 'shared']) if (subs.includes(sub)) await this.#subscription(sub, limit);
      await this.#notices(me);
      this.#set({ phase: 'idle', lastOk: this.store.now().toISOString(), pending: await this.#pendingCount(), subscriptions: subs, unread: me.unread });
    } catch (e) {
      this.#fail(e);
    }
  }

  async #pendingCount() { return (await pending(this.store)).length; }

  #fail(e) {
    const pendingNow = () => this.#pendingCount().then(n => this.#set({ pending: n }), () => {});
    if (e instanceof NetError) this.#set({ phase: 'offline', error: e.message });
    else if (e instanceof WrongBackend) this.#set({ phase: 'error', error: 'a different backend answered: nothing more was sent' });
    else if (e instanceof Incompatible) this.#set({ phase: 'incompatible', error: e.message });
    else if (e instanceof ApiError && e.status === 401) { this.#set({ phase: 'lost', error: 'this device is no longer linked' }); this.onLost(); }
    else if (e instanceof ApiError && e.reason === 'pending-approval') this.#set({ phase: 'pending', error: 'waiting for approval' });
    else if (e instanceof ApiError && e.status === 429) this.#set({ phase: 'throttled', error: e.message });
    else this.#set({ phase: 'error', error: e && e.message ? e.message : String(e) });
    pendingNow();
  }

  // ---- one subscription ---------------------------------------------------------------------------------------------------------

  async #subscription(sub, limit) {
    for (let attempt = 0; ; attempt++) {
      try { return await this.#subscriptionOnce(sub, limit); } catch (e) {
        if (e instanceof Resync && attempt === 0) { await this.store.setSync(sub, { cursor: null }); continue; }   // a cursor the backend cannot honor: start over, merely slower
        if (e instanceof Ended) return this.#ended(sub);
        throw e;
      }
    }
  }

  async #exchange(sub, cursor, push, limit) {
    try {
      return await this.backend.call('sync', { subscription: sub, cursor, limit, ...(push.length ? { push: push.map(p => p.push) } : {}) });
    } catch (e) {
      if (e instanceof ApiError && e.reason === 'cursor-expired') throw new Resync();
      if (e instanceof ApiError && e.reason === 'subscription-ended') throw new Ended();
      throw e;
    }
  }

  async #subscriptionOnce(sub, limit) {
    const { store } = this;
    let cursor = (await store.getSync(sub)).cursor;
    const items = sub === 'shared' ? [] : await this.#prepare(sub);
    const lim = this.backend.info && this.backend.info.limits || {};
    const chunks = chunk(items, lim.push_lines || 500, Math.min(1_000_000, (lim.max_body || 4_000_000) / 4));
    let more = false;
    const wanted = new Set();
    for (const [i, ch] of chunks.entries()) {
      const last = i === chunks.length - 1;
      const r = await this.#exchange(sub, cursor, ch, last ? limit : 0);
      await this.#pushed(sub, ch, r);
      (r.wanted && r.wanted.blobs || []).forEach(b => wanted.add(b));
      if (last) { await this.#apply(sub, r.pull); cursor = r.cursor; more = r.more; await store.setSync(sub, { cursor, at: store.now().toISOString(), status: 'ok' }); }
    }
    if (!chunks.length) {
      const r = await this.#exchange(sub, cursor, [], limit);
      await this.#apply(sub, r.pull); cursor = r.cursor; more = r.more;
      await store.setSync(sub, { cursor, at: store.now().toISOString(), status: 'ok' });
    }
    while (more) {
      const r = await this.#exchange(sub, cursor, [], limit);
      await this.#apply(sub, r.pull); cursor = r.cursor; more = r.more;
      await store.setSync(sub, { cursor, at: store.now().toISOString(), status: 'ok' });
    }
    await this.#uploadBlobs(wanted);
  }

  /** The outbox of a subscription as lines to send.  What has gone, or is not mine to send, is removed from the outbox here. */
  async #prepare(sub) {
    const { store, link } = this;
    const mine = new Set(link.account.uids);
    const bases = await store.draftBases();
    const out = [], skip = [];
    for (const e of await pending(store, sub)) {
      const line = await lineFor(store, e);
      if (!line) { skip.push(e); continue; }
      if (e.kind === 'version' && !mine.has(line.body.author)) { skip.push(e); continue; }       // someone else's version: the author's backend copy is what counts (protocol 16)
      out.push({ entry: e, push: e.kind === 'draft' ? { line, base: bases[e.key] ?? null } : { line } });
    }
    if (skip.length) await done(store, skip);
    return out;
  }

  /** The backend has answered for a chunk: take it off the outbox, remember what was refused (never resent unchanged) and the drafts' new base. */
  async #pushed(sub, ch, r) {
    const { store } = this;
    await done(store, ch.map(c => c.entry));
    const conflicted = new Set((r.report && r.report.conflicts || []).map(c => c.lid));
    const bases = await store.draftBases();
    const refusedKeys = new Set((r.refused || []).map(x => x.id));
    for (const c of ch) if (c.entry.kind === 'draft' && !conflicted.has(c.entry.key) && !refusedKeys.has(c.entry.key)) bases[c.entry.key] = c.push.line.stamp;
    await store.setDraftBases(bases);
    const refused = [...this.state.refused, ...(r.refused || []).map(x => ({ ...x, sub, at: store.now().toISOString() }))].slice(-100);
    this.#set({ refused, pushed: this.state.pushed + ch.length });
  }

  async #uploadBlobs(wanted) {
    for (const bid of wanted) {
      const row = await this.store.db.get('blobs', bid);
      if (row && row.data) await this.backend.blobPut(bid, row.data, row.mime);
    }
  }

  // ---- what came back --------------------------------------------------------------------------------------------------------------

  async #apply(sub, items) {
    const { store } = this;
    const by = { version: [], blob: [], draft: [], record: [] };
    const drops = [];
    for (const it of items || []) {
      if (it.line) (by[it.line.kind] || (by[it.line.kind] = [])).push(it.line);
      else if (it.share) await store.putShare(it.share);
      else if (it.blob) await store.putBlobStub(it.blob);
      else if (it.drop) drops.push(it.drop);
      // an item of a kind this app does not know is ignored, and the cursor still advances (protocol 9)
    }
    const problems = [];
    const take = async (lines, reason) => {
      if (!lines.length) return;
      const sum = await store.ingest(lines, { reason, enqueue: false });
      for (const r of sum.rejected) problems.push({ sub, why: r.why });
      this.state.pulled += sum.versions + sum.records + sum.drafts + sum.blobs;
    };
    await take(by.blob, 'own');
    if (sub === 'shared') {
      const authors = {};
      for (const v of by.version) (authors[v.body && v.body.author] ||= []).push(v);
      for (const [a, lines] of Object.entries(authors)) await take(lines, `shared:${a}`);
    } else await take(by.version, sub === 'own' ? 'own' : sub);
    await take(by.draft, 'own');
    await take(by.record, 'own');
    if (by.draft.length) { const bases = await store.draftBases(); for (const d of by.draft) bases[d.lid] = d.stamp; await store.setDraftBases(bases); }
    for (const d of drops) {
      if (d.kind === 'version' && sub !== 'own') await store.release(d.id, sub === 'shared' ? 'shared:*' : sub);
      else if (d.kind === 'share') await store.dropShare(d.id);
    }
    if (problems.length) this.#set({ problems: [...this.state.problems, ...problems].slice(-50) });
    this.#set({});
  }

  async #ended(sub) {
    await this.store.endKitchen(sub.split(':')[1], this.link.account.uids);
  }

  async #endedKitchens(subs) {
    for (const s of await this.store.syncStates()) if (s.sub.startsWith('kitchen:') && !subs.includes(s.sub)) await this.#ended(s.sub);
  }

  // ---- notices -----------------------------------------------------------------------------------------------------------------------

  async #notices(me) {
    const { store } = this;
    let since = await store.meta('noticeCursor', 0);
    if (me.notices <= since) return;
    const kept = await store.meta('notices', []);
    for (;;) {
      const r = await this.backend.call('notices', { since, limit: 200 });
      if (!r.notices.length) break;
      kept.push(...r.notices);
      since = r.notices[r.notices.length - 1].n;
      if (r.notices.length < 200) break;
    }
    await store.db.put('meta', { key: 'notices', value: kept.slice(-200) });
    await store.db.put('meta', { key: 'noticeCursor', value: since });
  }
}
