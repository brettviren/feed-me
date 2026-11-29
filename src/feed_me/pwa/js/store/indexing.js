// Keeping the derived stores (postings, uses, tags, facts) equal to "the current versions", inside the transaction that changes them.
// A version is indexed when it becomes a head and un-indexed when a successor replaces it; the migration does the same for everything
// from `versions` alone (also "Rebuild search index").  What is indexed is core/indexrows.js.
//
// The word index is posting lists per word and segment of 128 ords.  Writes are gathered in a `PostingWriter` and flushed once per
// transaction: each affected row is read once, merged and written once, however many documents touched it.

import { indexRows } from '../core/indexrows.js';
import { DERIVED_STORES, SEGMENT } from './layout.js';

const FIELD_INDEX = { name: 0, title: 1, description: 2, text: 3 };
const seg = ord => Math.floor(ord / SEGMENT);

export class PostingWriter {
  constructor(t) { this.t = t; this.ops = new Map(); }

  #op(term, ord) {
    const key = `${term}\0${seg(ord)}`;
    if (!this.ops.has(key)) this.ops.set(key, { term, seg: seg(ord), add: new Map(), del: new Set() });
    return this.ops.get(key);
  }

  add(term, ord, type, f) { const o = this.#op(term, ord); o.del.delete(ord); o.add.set(ord, [ord, type, f]); }
  remove(term, ord) { const o = this.#op(term, ord); o.add.delete(ord); o.del.add(ord); }

  /** Read each affected row once, apply the changes, write each once. */
  async flush() {
    const ops = [...this.ops.values()];
    this.ops.clear();
    if (!ops.length) return;
    const rows = await this.t.getMany('postings', ops.map(o => [o.term, o.seg]));
    const writes = [];
    ops.forEach((o, i) => {
      const docs = new Map((rows[i] ? rows[i].docs : []).map(d => [d[0], d]));
      for (const ord of o.del) docs.delete(ord);
      for (const [ord, d] of o.add) docs.set(ord, d);
      if (docs.size) writes.push(this.t.put('postings', { term: o.term, seg: o.seg, docs: [...docs.values()].sort((a, b) => a[0] - b[0]) }));
      else if (rows[i]) writes.push(this.t.delete('postings', [o.term, o.seg]));
    });
    await Promise.all(writes);
  }
}

/** The documents of posting rows, flattened: `{term, ord, type, f}`. */
export function* entries(rows) {
  for (const r of rows) for (const [ord, type, f] of r.docs) yield { term: r.term, ord, type, f };
}

/** The distinct words of a body, with their counts by field. */
function wordCounts(body) {
  const byTerm = new Map();
  for (const { term, field, n } of indexRows(body).terms) {
    if (!byTerm.has(term)) byTerm.set(term, [0, 0, 0, 0]);
    byTerm.get(term)[FIELD_INDEX[field]] = n;
  }
  return byTerm;
}

/** Rows for one current version.  `row` is its `versions` row (vid, lid, type, name, ord), `body` the parsed body.  Pass the transaction's
 *  PostingWriter to batch with other versions (the caller flushes it); without one the words are written at once. */
export async function indexVersion(t, row, body, writer = null) {
  const own = writer || new PostingWriter(t);
  for (const [term, f] of wordCounts(body)) own.add(term, row.ord, row.type, f);
  const r = indexRows(body);
  const puts = [];
  for (const u of r.uses) puts.push(t.put('uses', { ...u, ord: row.ord, vid: row.vid, type: row.type }));
  for (const tag of r.tags) puts.push(t.put('tags', { tag, ord: row.ord, vid: row.vid, type: row.type }));
  if (r.facts) {
    puts.push(t.put('facts', {
      ord: row.ord, vid: row.vid, lid: row.lid, type: row.type, name: row.name, sortName: row.name.normalize('NFC').toLowerCase(),
      time: r.facts.time, courses: body.course || [], cultures: (body.origin && body.origin.cultures) || [],
    }));
  }
  await Promise.all(puts);
  if (!writer) await own.flush();
}

/** Remove every derived row of a version, given its `versions` row (the words are found again from its body). */
export async function unindexVersion(t, row, writer) {
  const body = JSON.parse(row.text);
  for (const term of wordCounts(body).keys()) writer.remove(term, row.ord);
  const gone = [];
  for (const store of ['uses', 'tags']) {
    for (const r of await t.scan(store, { index: 'ord', lower: row.ord, upper: row.ord })) {
      gone.push(t.delete(store, store === 'uses' ? [r.kind, r.ref, r.ord, r.pkey] : [r.tag, r.ord]));
    }
  }
  gone.push(t.delete('facts', row.ord));
  await Promise.all(gone);
}

export const clearDerived = async t => { for (const s of DERIVED_STORES) await t.clear(s); };
