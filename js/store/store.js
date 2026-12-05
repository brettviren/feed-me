// The local store: what the app knows, on this device, in IndexedDB (docs/design/pwa.md 6).  DOM-free; talks to an adapter
// (idb.js in the app, memory.js in tests) and never to `indexedDB` directly.
//
// Principles that shape it:
//  * content-addressed: a version is stored once whatever the reason it is here, and its ID is checked against its bytes on the way in;
//  * the three sources (mine, shared, available) are labels in `held`, not copies;
//  * nothing here reads the library into memory: lists are windows over an index (P8).
//
// All hashing is done before a transaction opens: a transaction commits the moment nothing is pending, so it cannot wait on WebCrypto.

import { canonicalString, vidOf, bidOf } from '../core/canon.js';
import { GENERATION, DATA_STORES, LAYOUT } from './layout.js';
import { indexVersion, unindexVersion, PostingWriter } from './indexing.js';
import { makeEnv } from '../core/env.js';
import { recordKey } from './records.js';
import { whoAmI } from './reference.js';
export { recordKey };

export const REASONS = ['own', 'adopted', 'viewed'];     // plus shared:<uid> and pinned-by:<vid>
const LINEAGE_TYPES = ['recipe', 'menu', 'dish', 'meal', 'ingredient', 'equipment'];
const VID = /^sha256:[0-9a-f]{64}$/;

const sortName = name => String(name).normalize('NFC').toLowerCase();

function unbase64(text) {
  const bin = atob(text);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return bytes;
}

export class Store {
  /** @param {object} db the adapter  @param {{now?: () => Date}} [o] */
  constructor(db, { now = () => new Date() } = {}) {
    this.db = db; this.clock = now; this.revision = 0;
    this.skewMs = 0;                                      // the backend's clock minus this device's, measured from FM-Time (protocol 4.7)
    this.now = () => new Date(this.clock().getTime() + this.skewMs);
    this.onChange = null;                                 // called after a local change that should reach the backend
  }

  /** Something changed here that the backend should hear about: let the sync trigger know (it waits a moment and coalesces). */
  changed() { if (this.onChange) this.onChange(); }

  /** Write what the boot gate checks next time: the layout and generation this store was last opened by. */
  async stamp() {
    await this.db.put('meta', { key: 'layout', value: LAYOUT });
    await this.db.put('meta', { key: 'generation', value: GENERATION });
  }

  async meta(key, fallback = null) { const r = await this.db.get('meta', key); return r ? r.value : fallback; }

  // ---- my own records ---------------------------------------------------------------------------------------------------

  /** The source of IDs, times and stamps for what this device writes.  The device ID is made once and kept. */
  async environment() {
    if (!this._env) {
      let device = await this.meta('device');
      if (!device) { device = crypto.randomUUID(); await this.db.put('meta', { key: 'device', value: device }); }
      this._env = this.testEnv || makeEnv({ device, now: this.now });
    }
    return this._env;
  }

  /** Write a class P record (a user, an attribute, a kitchen, a session...).  A local edit is always the newest: the caller gives it a fresh stamp. */
  async putRecord(rec) {
    const rk = recordKey(rec);
    if (!rk || rec.kind !== 'record' || typeof rec.type !== 'string') throw new Error('a record needs kind "record", a type and an id');
    await this.db.tx(['records', 'outbox', 'meta'], 'readwrite', async t => {
      await t.put('records', { ...rec, rk });
      const mine = rec.owner === (await t.get('meta', 'uid') || {}).value;
      const seq = ((await t.get('meta', 'outboxSeq')) || { value: 0 }).value + 1;
      await t.put('meta', { key: 'outboxSeq', value: seq });
      // my own records go in the account's stream; a kitchen's records another member owns go in that kitchen's
      await t.put('outbox', { sub: mine || !rec.kitchen ? 'own' : `kitchen:${rec.kitchen}`, kind: 'record', key: rk, seq, at: this.now().toISOString() });
    });
    this.revision++;
    this.changed();
    return rec;
  }

  getRecord(rk) { return this.db.get('records', rk); }

  /** The `user` records here, newest information first. */
  async users() { return (await this.db.scan('records', { index: 'type', lower: 'user', upper: 'user' })).filter(u => !u.deleted); }

  /** Start here: make the person this device's owner, with a handle (the name others would see) and nothing else. */
  async createUser(handle, displayName = null) {
    const env = await this.environment();
    const id = env.uuid();
    const rec = { kind: 'record', type: 'user', id, owner: id, created: env.now(), stamp: env.stamp(), handle };
    if (displayName) rec.display_name = displayName;
    await this.putRecord(rec);
    await this.db.put('meta', { key: 'uid', value: id });
    this.revision++;
    return rec;
  }

  /** Several people's data are here: say whose library this device shows. */
  async chooseUser(uid) { await this.db.put('meta', { key: 'uid', value: uid }); this.revision++; }

  // ---- writing ------------------------------------------------------------------------------------------------------------

  /**
   * Put feed-me JSONL objects (already parsed) into the store.  A version whose ID is not the hash of its body is refused, as is a
   * blob whose ID is not the hash of its bytes; what is refused is reported, never half-written.  Adding what is already here
   * changes nothing, so an import can be repeated.
   * @param {object[]} lines
   * @param {{reason?: string, batch?: number, onProgress?: (done: number, total: number) => void}} [o]
   */
  async ingest(lines, { reason = 'own', batch = 250, onProgress, enqueue = reason === 'own' } = {}) {
    const sum = { versions: 0, duplicates: 0, drafts: 0, records: 0, recordsKept: 0, blobs: 0, skipped: 0, newer: 0, rejected: [] };
    for (let i = 0; i < lines.length; i += batch) {
      const prepared = await Promise.all(lines.slice(i, i + batch).map((l, j) => this.#prepare(l, i + j + 1, reason, sum)));
      const ready = prepared.filter(Boolean);
      if (ready.length) {
        await this.db.tx([...DATA_STORES, 'meta'], 'readwrite', async t => {
          const ctx = { next: ((await t.get('meta', 'nextOrd')) || { value: 1 }).value, writer: new PostingWriter(t), enqueue, oseq: enqueue ? ((await t.get('meta', 'outboxSeq')) || { value: 0 }).value : 0, at: this.now().toISOString() };
          for (const p of ready) await p(t, sum, ctx);
          await ctx.writer.flush();
          await t.put('meta', { key: 'nextOrd', value: ctx.next });
          if (enqueue) await t.put('meta', { key: 'outboxSeq', value: ctx.oseq });
        });
        this.revision++;
        if (enqueue) this.changed();
      }
      if (onProgress) onProgress(Math.min(i + batch, lines.length), lines.length);
    }
    sum.rejected.sort((a, b) => a.line - b.line);   // checked concurrently, reported in line order
    return sum;
  }

  /** Check one line (async work allowed) and return the function that writes it inside a transaction, or null. */
  async #prepare(line, n, reason, sum) {
    const refuse = why => { sum.rejected.push({ line: n, why }); return null; };
    if (!line || typeof line !== 'object') return refuse('not an object');
    switch (line.kind) {
      case 'version': {
        if (!VID.test(String(line.id))) return refuse('a version needs an id of the form sha256:<64 hex>');
        if (!line.body || typeof line.body !== 'object') return refuse('a version needs a body');
        let text, vid;
        try { text = canonicalString(line.body); vid = await vidOf(line.body); } catch (e) { return refuse(`body has no canonical form: ${e.message}`); }
        if (vid !== line.id) return refuse(`id ${line.id} is not the hash of the body (${vid})`);
        const b = line.body;
        if (typeof b.lid !== 'string' || typeof b.type !== 'string') return refuse('a body needs a lid and a type');
        const row = { vid, lid: b.lid, type: b.type, generation: Number.isInteger(b.schema) ? b.schema : 1, name: typeof b.name === 'string' ? b.name : '',
          author: b.author, prev: Array.isArray(b.prev) ? b.prev : [], text, env: line.env };
        return (t, s, ctx) => this.#putVersion(t, row, line.body, reason, s, ctx);
      }
      case 'draft':
        if (typeof line.lid !== 'string' || !line.body) return refuse('a draft needs a lid and a body');
        return async (t, s, ctx) => {
          const old = await t.get('drafts', line.lid);
          if (old && String(old.stamp) >= String(line.stamp)) return;
          await t.put('drafts', line); s.drafts++;
          await this.#queue(t, ctx, 'draft', line.lid);
        };
      case 'record': {
        const rk = recordKey(line);
        if (!rk || typeof line.type !== 'string') return refuse('a record needs a type and an id (or, for publication, equiv and slug, their key fields)');
        return async (t, s, ctx) => {
          const old = await t.get('records', rk);
          if (old && String(old.stamp) >= String(line.stamp)) { s.recordsKept++; return; }
          await t.put('records', { ...line, rk }); s.records++;
          await this.#queue(t, ctx, 'record', rk);
        };
      }
      case 'blob': {
        let bytes;
        try { bytes = unbase64(line.data); } catch { return refuse('blob data is not base64'); }
        if (await bidOf(bytes) !== line.bid) return refuse('blob id is not the hash of its bytes');
        const row = { bid: line.bid, mime: line.mime, size: bytes.length, data: bytes.buffer };
        return async (t, s, ctx) => { await t.put('blobs', row); s.blobs++; await this.#queue(t, ctx, 'blob', row.bid); };
      }
      default:
        sum.skipped++;   // an unknown kind from a newer app: not ours to interpret, not an error
        return null;
    }
  }

  /** Note, in the writing transaction, that a thing now needs sending (only for what I made or hold: not for what the backend just gave me). */
  async #queue(t, ctx, kind, key) {
    if (!ctx.enqueue) return;
    await t.put('outbox', { sub: 'own', kind, key, seq: ++ctx.oseq, at: ctx.at });
  }

  async #putVersion(t, row, body, reason, sum, ctx) {
    if (row.generation > GENERATION) sum.newer++;
    const held = { vid: row.vid, reason, at: this.now().toISOString() };
    if (await t.get('versions', row.vid)) { sum.duplicates++; await t.put('held', held); return; }
    row.ord = ctx.next++;
    await t.put('versions', row);
    await t.put('held', held);
    sum.versions++;
    await this.#queue(t, ctx, 'version', row.vid);
    // heads: a version is a head unless some stored version names it in `prev`
    const old = await t.get('lineages', row.lid);
    const before = old ? old.heads : [];
    const heads = before.filter(h => !row.prev.includes(h));
    const superseded = await t.count('versions', { index: 'prev', lower: row.vid, upper: row.vid });
    if (!superseded && !heads.includes(row.vid)) heads.push(row.vid);
    heads.sort();
    // the derived index follows the heads: successors replace their predecessors' rows, a head newly arrived gets rows
    for (const gone of before.filter(h => !heads.includes(h))) {
      const g = await t.get('versions', gone);
      if (g && g.ord !== undefined) await unindexVersion(t, g, ctx.writer);
    }
    if (heads.includes(row.vid)) await indexVersion(t, row, body, ctx.writer);
    // the name to list it by is the first head's
    const shown = heads[0] === row.vid ? row : await t.get('versions', heads[0]);
    await t.put('lineages', {
      lid: row.lid, type: row.type, author: row.author, heads,
      name: shown.name || `${row.type} ${row.lid.slice(0, 8)}`, sortName: sortName(shown.name || `${row.type} ${row.lid.slice(0, 8)}`),
    });
  }

  // ---- the backend's side of the device: sync state, shares, releasing what is no longer held -----------------------------------

  async getSync(sub) { return (await this.db.get('sync', sub)) || { sub, cursor: null, at: null, status: 'new' }; }
  async setSync(sub, patch) { await this.db.put('sync', { ...(await this.getSync(sub)), ...patch, sub }); }
  async syncStates() { return this.db.scan('sync'); }
  /** Throw a working copy away, here: it is no longer pushed, and its record of what the backend last held goes (a later working copy starts afresh). */
  async deleteDraft(lid) {
    await this.db.tx(['drafts', 'outbox'], 'readwrite', async t => {
      await t.delete('drafts', lid);
      await t.delete('outbox', ['own', 'draft', lid]);
    });
    const bases = await this.draftBases();
    if (lid in bases) { delete bases[lid]; await this.setDraftBases(bases); }
    this.revision++;
  }

  /** For each draft, the stamp of the backend's copy this device last saw: what a push says it was based on (protocol 6.3 rule 3). */
  async draftBases() { return this.meta('draftBases', {}); }
  async setDraftBases(map) { await this.db.put('meta', { key: 'draftBases', value: map }); }

  /** An image the backend says exists but that is not here yet: fetched when something shows it. */
  async putBlobStub({ bid, mime, size }) { if (!(await this.db.get('blobs', bid))) await this.db.put('blobs', { bid, mime, size, data: null }); }

  /** Release every version held for one reason (a kitchen left, a catalog unloaded). */
  async releaseReason(reason) {
    const vids = (await this.db.scan('held', { index: 'reason', lower: reason, upper: reason })).map(h => h.vid);
    let n = 0;
    for (const v of vids) if (await this.release(v, reason)) n++;
    return n;
  }

  /** Membership of a kitchen ended: drop what was held only for it and the records other people own there; what is mine stays (kitchens.md 7.4). */
  async endKitchen(kid, myUids) {
    await this.releaseReason(`kitchen:${kid}`);
    const mine = new Set(myUids);
    for (const r of await this.db.scan('records')) if ((r.kitchen === kid || r.id === kid) && !mine.has(r.owner)) await this.db.delete('records', r.rk);
    await this.db.delete('sync', `kitchen:${kid}`);
    this.revision++;
  }

  /** Give versions another reason to be held (a *Load all* of something already here): they are not fetched again, and the new reason can later end. */
  async hold(vids, reason) {
    const at = this.now().toISOString();
    await this.db.tx(['held', 'versions'], 'readwrite', async t => {
      for (const vid of vids) if (await t.get('versions', vid)) await t.put('held', { vid, reason, at });
    });
  }

  /** Which of these versions are on this device? */
  async have(vids) {
    const rows = await this.db.getMany('versions', vids);
    return new Set(vids.filter((v, i) => rows[i]));
  }

  async putShare(share) { await this.db.put('shares', share); this.revision++; }
  async dropShare(id) { await this.db.delete('shares', id); this.revision++; }
  listShares() { return this.db.scan('shares'); }

  /**
   * A reason a version is on this device has ended (a grant revoked, a kitchen left, a catalog unloaded).  `reason` ends with `*` to mean
   * every reason that starts that way (`shared:*`).  A version left with no reason at all is removed, with its index rows; one still held for
   * another reason (mine, adopted, mirrored) stays.  Returns whether it was removed.
   */
  async release(vid, reason) {
    return this.db.tx([...DATA_STORES, 'meta'], 'readwrite', async t => {
      const held = await t.scan('held', { index: 'vid', lower: vid, upper: vid });
      const prefix = reason.endsWith('*') ? reason.slice(0, -1) : null;
      for (const h of held) if (prefix === null ? h.reason === reason : h.reason.startsWith(prefix)) await t.delete('held', [h.vid, h.reason]);
      const left = (await t.scan('held', { index: 'vid', lower: vid, upper: vid })).length;
      if (left) return false;
      const row = await t.get('versions', vid);
      if (!row) return false;
      const ctx = { writer: new PostingWriter(t) };
      await this.#removeVersion(t, row, ctx);
      await ctx.writer.flush();
      this.revision++;
      return true;
    });
  }

  async #removeVersion(t, row, ctx) {
    const lin = await t.get('lineages', row.lid);
    await t.delete('versions', row.vid);
    if (lin && lin.heads.includes(row.vid)) await unindexVersion(t, row, ctx.writer);
    const rest = await t.scan('versions', { index: 'lid', lower: row.lid, upper: row.lid });
    if (!rest.length) { await t.delete('lineages', row.lid); return; }
    const named = new Set(rest.flatMap(r => r.prev));
    const heads = rest.filter(r => !named.has(r.vid)).map(r => r.vid).sort();
    for (const h of heads) {                                        // a version the removed one had hidden is current again
      if (lin && lin.heads.includes(h)) continue;
      const r = rest.find(x => x.vid === h);
      await indexVersion(t, r, JSON.parse(r.text), ctx.writer);
    }
    const shown = rest.find(r => r.vid === heads[0]);
    const name = shown.name || `${shown.type} ${shown.lid.slice(0, 8)}`;
    await t.put('lineages', { lid: row.lid, type: row.type, author: row.author, heads, name, sortName: sortName(name) });
  }

  // ---- reading ------------------------------------------------------------------------------------------------------------

  /** A version with its body parsed, and its state: `ready`, or `held` when a newer app wrote it. */
  async getVersion(vid) {
    const r = await this.db.get('versions', vid);
    return r ? { ...r, body: JSON.parse(r.text), state: r.generation > GENERATION ? 'held' : 'ready' } : null;
  }

  getLineage(lid) { return this.db.get('lineages', lid); }

  async head(lid) {
    const l = await this.getLineage(lid);
    return l && l.heads.length ? this.getVersion(l.heads[0]) : null;
  }

  /**
   * A window of lineages of one type, by name.  Pass the `next` of the previous window as `after` to continue.
   * @returns {Promise<{rows: object[], next: any[]|null}>}
   */
  async listLineages({ type, after = null, limit = 50 }) {
    const rows = await this.db.scan('lineages', {
      index: 'browse', lower: after || [type], lowerOpen: !!after, upper: [type, []], limit: limit + 1,
    });
    const more = rows.length > limit;
    const page = more ? rows.slice(0, limit) : rows;
    const last = page[page.length - 1];
    return { rows: page, next: more ? [last.type, last.sortName, last.lid] : null };
  }

  async reasonsFor(vid) { return (await this.db.scan('held', { index: 'vid', lower: vid, upper: vid })).map(h => h.reason); }

  /** How much is held, for Settings > Data and versions. */
  async counts() {
    const c = { versions: await this.db.count('versions'), lineages: await this.db.count('lineages'), drafts: await this.db.count('drafts'),
      records: await this.db.count('records'), blobs: await this.db.count('blobs'), lineagesByType: {}, held: await this.db.count('held') };
    for (const type of LINEAGE_TYPES) {
      const n = await this.db.count('lineages', { index: 'type', lower: type, upper: type });
      if (n) c.lineagesByType[type] = n;
    }
    return c;
  }

  /** Delete everything held on this device (the user asked; nothing else deletes user data). */
  async clear() {
    await this.db.tx(DATA_STORES, 'readwrite', async t => { for (const s of DATA_STORES) await t.clear(s); });
    this.revision++;
  }
}
