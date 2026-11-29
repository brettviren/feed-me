// A fetch that answers from a recorded conversation (tests/vectors/protocol/*.json): each request the client sends must be the next one recorded, and
// gets the recorded answer.  The transcripts are the contract between the Python backend and this client (docs/design/protocol.md 14).
import assert from 'node:assert/strict';

export function replayFetch(entries, { backendId } = {}) {
  const queue = entries.filter(e => e.request && /^\/(ping$|v1\/)/.test(e.request.path));
  const sent = [];
  const fetchFn = async (url, init = {}) => {
    const next = queue.shift();
    assert.ok(next, `no more recorded requests, but the client sent ${init.method} ${url}`);
    const path = new URL(url).pathname.replace(/^\/[^/]*(?=\/v\d|\/ping)/, '');
    sent.push({ method: init.method, path, headers: init.headers, body: init.body });
    assert.equal(init.method, next.request.method, `method of ${next.request.path}`);
    assert.equal(path, next.request.path, 'path');
    if (next.request.body !== null && next.request.body !== undefined) assert.deepEqual(JSON.parse(init.body), next.request.body, `body of ${next.request.path}`);
    const body = next.response.body;
    const id = (body && body.backend_id) || backendId;
    return new Response(body === null ? '' : JSON.stringify(body), { status: next.response.status, headers: { 'Content-Type': 'application/json', ...(id ? { 'FM-Backend': id } : {}) } });
  };
  fetchFn.remaining = () => queue.length;
  fetchFn.sent = sent;
  return fetchFn;
}

/** A fetch that answers with the given function(url, init) -> {status, body, headers}, and records what it was asked. */
export function scriptedFetch(handler) {
  const log = [];
  const fetchFn = async (url, init = {}) => {
    const r = await handler(url, init, log.length);
    log.push({ url, init });
    if (r instanceof Error) throw r;
    return new Response(r.body === undefined || r.body === null ? '' : (typeof r.body === 'string' ? r.body : JSON.stringify(r.body)), { status: r.status ?? 200, headers: r.headers || {} });
  };
  fetchFn.log = log;
  return fetchFn;
}
