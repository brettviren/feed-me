// The outbox: what changed on this device and has not yet reached the backend (docs/design/protocol.md 6.3, pwa.md 15.2).
// One row per thing (`sub`, `kind`, `key`): a second change to the same thing replaces the first, so the outbox never holds history, only
// "this needs sending".  A row is removed when the backend has answered for it, taken or refused (a refusal is kept apart, never resent).

const PHASE = { blob: 0, version: 1, draft: 2, record: 3 };
const b64 = bytes => { let s = ''; const a = new Uint8Array(bytes); for (let i = 0; i < a.length; i += 0x8000) s += String.fromCharCode(...a.subarray(i, i + 0x8000)); return btoa(s); };

/** Add a row inside an open transaction (`t` has `outbox`). */
export async function enqueueTx(t, meta, sub, kind, key) {
  const seq = ((await t.get('meta', 'outboxSeq')) || { value: 0 }).value + 1;
  await t.put('meta', { key: 'outboxSeq', value: seq });
  await t.put('outbox', { sub, kind, key, seq, at: meta.now });
}

export async function enqueue(store, sub, kind, key) {
  await store.db.tx(['outbox', 'meta'], 'readwrite', t => enqueueTx(t, { now: store.now().toISOString() }, sub, kind, key));
  store.changed();
}

/** What is waiting, in the order to send it: blobs, versions, drafts, records, each oldest first. */
export async function pending(store, sub = null) {
  const rows = await store.db.scan('outbox');
  return rows.filter(r => !sub || r.sub === sub).sort((a, b) => (PHASE[a.kind] - PHASE[b.kind]) || (a.seq - b.seq));
}

export async function count(store) { return store.db.count('outbox'); }

export async function done(store, entries) {
  await store.db.tx(['outbox'], 'readwrite', async t => { for (const e of entries) await t.delete('outbox', [e.sub, e.kind, e.key]); });
}

/** The line to send for an entry, or null when the thing is gone (it was removed since it was queued). */
export async function lineFor(store, e) {
  if (e.kind === 'version') {
    const r = await store.db.get('versions', e.key);
    return r ? { kind: 'version', id: r.vid, body: JSON.parse(r.text), ...(r.env ? { env: r.env } : {}) } : null;
  }
  if (e.kind === 'blob') {
    const r = await store.db.get('blobs', e.key);
    return r && r.data ? { kind: 'blob', bid: r.bid, mime: r.mime, data: b64(r.data) } : null;
  }
  if (e.kind === 'draft') return store.db.get('drafts', e.key) || null;
  if (e.kind === 'record') {
    const r = await store.db.get('records', e.key);
    if (!r) return null;
    const { rk, ...line } = r;
    return line;
  }
  return null;
}

/** At link time, queue everything that is mine so the first sync sends it (the device may hold a library made stand-alone). */
export async function seedAll(store, uids) {
  const mine = new Set(uids);
  await store.db.tx(['versions', 'drafts', 'records', 'blobs', 'held', 'outbox', 'meta'], 'readwrite', async t => {
    const meta = { now: store.now().toISOString() };
    for (const h of await t.scan('held', { index: 'reason', lower: 'own', upper: 'own' })) await enqueueTx(t, meta, 'own', 'version', h.vid);
    for (const d of await t.scan('drafts')) await enqueueTx(t, meta, 'own', 'draft', d.lid);
    for (const r of await t.scan('records')) if (mine.has(r.owner) || mine.has(r.scope) || mine.has(r.namespace)) await enqueueTx(t, meta, 'own', 'record', r.rk);
    for (const b of await t.scan('blobs')) if (b.data) await enqueueTx(t, meta, 'own', 'blob', b.bid);
  });
}
