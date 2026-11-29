// A small in-memory backend that speaks enough of the protocol to test the sync engine: `ping`, `me`, `sync` (own, kitchens, shared), `notices`
// and blob upload.  It is NOT the real backend (that is Python); the golden transcripts tie the two.  It exists so engine tests can make the backend
// misbehave on purpose: expire a cursor, go away, refuse a line, take a grant back.
import { vidOf } from '../../src/feed_me/pwa/js/core/canon.js';

const PHASE = { blob: 0, version: 1, draft: 2, record: 3 };
const keyOf = l => (l.kind === 'version' ? `version:${l.id}` : l.kind === 'blob' ? `blob:${l.bid}` : l.kind === 'draft' ? `draft:${l.lid}` : `record:${l.id || `${l.type}/${l.scope || l.namespace}/${l.member || l.name}`}`);

export class FakeHub {
  constructor({ backendId = 'hub-1', account = { uid: 'u-ann', handle: 'ann', uids: ['u-ann'] }, limits = {} } = {}) {
    this.backendId = backendId; this.account = account;
    this.limits = { page_lines: 200, push_lines: 500, max_body: 4_000_000, ...limits };
    this.lines = new Map();          // own and kitchen lines: key -> {line, seq, sub}
    this.shared = { versions: [], shares: [], drops: [] };
    this.seq = 0; this.requests = []; this.blobs = new Map();
    this.notices = []; this.subscriptions = [{ id: 'own' }, { id: 'shared' }];
    this.expired = false; this.failNext = null; this.offline = false; this.revoked = false;
    this.refuse = () => null;          // (line) -> {reason, detail} to refuse a pushed line
    this.wantBlobs = [];
    this.fetch = this.fetch.bind(this);
  }

  put(line, sub = 'own') { const k = keyOf(line); this.lines.set(k, { line, seq: ++this.seq, sub }); return k; }
  has(kind, id) { return [...this.lines.values()].some(e => keyOf(e.line) === `${kind}:${id}`); }

  async fetch(url, init = {}) {
    if (this.offline) throw new TypeError('Failed to fetch');
    const path = new URL(url).pathname;
    const body = init.body && typeof init.body === 'string' ? JSON.parse(init.body) : init.body;
    this.requests.push({ method: init.method, path, body, headers: init.headers });
    const reply = (status, b, headers = {}) => new Response(b === null ? '' : JSON.stringify(b), { status, headers: { 'Content-Type': 'application/json', 'FM-Backend': this.backendId, 'FM-Time': new Date().toISOString(), ...headers } });
    const err = (status, code, reason, message = '') => reply(status, { error: { code, reason, message, retry_after: null, problems: null } });
    if (this.failNext) { const f = this.failNext; this.failNext = null; return f(reply, err); }
    if (path === '/ping') return reply(200, { protocol: { versions: [1], preferred: 1 }, backend_id: this.backendId, name: 'fake-hub', software: 'fake', generation: 1, registration: 'invite', limits: this.limits, capabilities: {} });
    if (this.revoked) return err(401, 'unauthorized', null, 'revoked');
    const name = path.replace(/^\/v1\//, '');
    if (init.method === 'PUT' && name.startsWith('blob/')) { this.blobs.set(decodeURIComponent(name.slice(5)), init.body); return reply(201, {}); }
    if (name === 'me') return reply(200, { account: this.account, subscriptions: this.subscriptions, unread: this.notices.length, notices: this.notices.length ? this.notices[this.notices.length - 1].n : 0 });
    if (name === 'notices') return reply(200, { notices: this.notices.filter(n => n.n > (body.since || 0)) });
    if (name === 'sync') return this.sync(body, reply, err);
    return err(400, 'bad-request', 'unknown-message');
  }

  sync(b, reply, err) {
    const sub = b.subscription;
    if (!this.subscriptions.some(s => s.id === sub)) return err(410, 'gone', 'subscription-ended');
    const refused = [], report = { versions: 0, blobs: 0, drafts: 0, records: 0, conflicts: [], published: 0 }, wanted = [];
    for (const entry of b.push || []) {
      const line = entry.line;
      const why = this.refuse(line) || (line.kind === 'version' && !this.account.uids.includes(line.body.author) ? { reason: 'not-author', detail: 'x' } : null);
      if (why) { refused.push({ kind: line.kind, id: line.id || line.lid || line.bid, ...why }); continue; }
      const k = keyOf(line);
      const have = this.lines.get(k);
      if (line.kind === 'record' && have && have.line.stamp >= line.stamp) continue;
      if (line.kind === 'version' && have) continue;
      this.put(line, sub);
      report[line.kind === 'record' ? 'records' : line.kind + 's'] += 1;
      if (line.kind === 'version') for (const bid of this.wantBlobs) wanted.push(bid);
    }
    let q = 0, offset = 0, snapshot = true;
    if (b.cursor) {
      if (this.expired) return err(410, 'gone', 'cursor-expired');
      try { ({ q, o: offset, s: snapshot } = JSON.parse(Buffer.from(b.cursor.slice(4), 'base64url').toString())); } catch { return err(410, 'gone', 'cursor-expired'); }
    }
    let items;
    if (sub === 'shared') {
      items = [...this.shared.shares.map(s => ({ share: s })), ...this.shared.versions.map(l => ({ line: l })), ...this.shared.drops.map(d => ({ drop: d }))];
      if (!snapshot) items = items.slice(q);
    } else {
      const all = [...this.lines.values()].filter(e => e.sub === sub && (b.cursor === null || snapshot || e.seq > q));
      all.sort((x, y) => (PHASE[x.line.kind] - PHASE[y.line.kind]) || (x.seq - y.seq));
      items = all.map(e => ({ line: e.line }));
    }
    const limit = b.limit === undefined ? this.limits.page_lines : b.limit;
    if (limit === 0) return reply(200, { cursor: b.cursor, more: false, pull: [], refused, report, wanted: { blobs: wanted }, notices: 0 });
    const start = b.cursor && snapshot ? offset : 0;
    const page = items.slice(start, start + limit);
    const more = start + limit < items.length;
    const head = sub === 'shared' ? this.shared.versions.length + this.shared.shares.length + this.shared.drops.length : this.seq;
    const cursor = 'fm1.' + Buffer.from(JSON.stringify(more ? { q: b.cursor && snapshot ? q : head, o: start + limit, s: true } : { q: head, o: 0, s: false })).toString('base64url');
    return reply(200, { cursor, more, pull: page, refused, report, wanted: { blobs: wanted }, notices: this.notices.length });
  }
}

export const U = n => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`;
export async function version(lid, name, extra = {}, author = 'u-ann') {
  const body = { type: 'recipe', schema: 1, lid: U(lid), author, name, prev: [], ...extra };
  return { kind: 'version', id: await vidOf(body), body };
}
