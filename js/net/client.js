// The protocol client (docs/design/protocol.md): one backend, spoken to over `fetch`.  No DOM, no storage: the fetch function and the clock are
// parameters, so the same code runs in the page, in a worker and under Node against recorded conversations.
//
// What it does for every message: the headers (4.1), an idempotency key for a change (4.2), the `backend_id` rule (10.2: the credential goes only to
// the backend it was issued by, and a response from another backend is discarded), the measured clock skew (4.7), and the error model (4.3).

export const CLIENT_VERSIONS = [1];
export const GENERATION = 1;

/** No answer at all: offline, a wrong address, TLS, or a policy that forbids the request.  The outbox is untouched; try again later. */
export class NetError extends Error {}

/** The backend answered with an error (protocol 4.3).  `code` is the class, `reason` the machine-readable cause. */
export class ApiError extends Error {
  constructor(status, error = {}, retryAfter = null) {
    super(error.message || error.reason || `HTTP ${status}`);
    Object.assign(this, { status, code: error.code || null, reason: error.reason || null, problems: error.problems || null, retryAfter: error.retry_after ?? retryAfter });
  }
}

/** The response came from a different backend than the one this device enrolled with: nothing more is sent (protocol 10.2). */
export class WrongBackend extends Error {}

/** No protocol version in common (protocol 3.2): the person is told, and local use continues. */
export class Incompatible extends Error {
  constructor(theirs) { super(`this server speaks protocol ${theirs.join(', ')}; this app speaks ${CLIENT_VERSIONS.join(', ')}`); this.theirs = theirs; }
}

export const newRequestId = () => crypto.randomUUID();

/** The greatest version both sides speak, or throws Incompatible. */
export function chooseVersion(theirs, ours = CLIENT_VERSIONS) {
  const common = ours.filter(v => theirs.includes(v));
  if (!common.length) throw new Incompatible(theirs);
  return Math.max(...common);
}

const trimBase = b => String(b).replace(/\/+$/, '');

export class Backend {
  /**
   * @param {{base: string, backendId?: string|null, token?: string|null, fetchFn?: Function, client?: string, generation?: number,
   *          onTime?: (skewMs: number) => void, now?: () => number, version?: number|null, verified?: boolean}} o
   */
  constructor({ base, backendId = null, token = null, fetchFn = (...a) => fetch(...a), client = 'feed-me-pwa/0', generation = GENERATION, onTime = () => {}, now = Date.now, version = null, verified = false }) {
    Object.assign(this, { base: trimBase(base), backendId, token, fetchFn, client, generation, onTime, now });
    this.version = version;            // restored from an earlier `ping` of this session, or chosen by the next one
    this.info = null;                  // the last `ping`
    this.verified = verified;          // has this session seen the right backend_id before sending the credential?
  }

  url(path) { return `${this.base}${path}`; }

  // ---- the wire --------------------------------------------------------------------------------------------------------------

  async #fetch(method, path, { body, headers = {}, raw = null, auth = false, request = null } = {}) {
    const h = { 'FM-Client': this.client, 'FM-Generation': String(this.generation), ...headers };
    if (auth && this.token) h.Authorization = `Bearer ${this.token}`;
    if (request) h['FM-Request'] = request;
    let data = raw;
    if (raw === null && body !== undefined) { data = JSON.stringify(body); h['Content-Type'] = 'application/json'; }
    let res;
    try {
      res = await this.fetchFn(this.url(path), { method, headers: h, body: data ?? undefined });
    } catch (e) {
      throw new NetError(e && e.message ? e.message : String(e));
    }
    const seen = res.headers.get('FM-Backend');
    if (this.backendId && seen && seen !== this.backendId) throw new WrongBackend(`${seen} is not ${this.backendId}`);
    const time = res.headers.get('FM-Time');
    if (time && Date.parse(time)) this.onTime(Date.parse(time) - this.now());
    return res;
  }

  async #json(res) {
    const text = await res.text();
    let body = null;
    try { body = text ? JSON.parse(text) : null; } catch { body = null; }
    if (res.status < 200 || res.status >= 300) {
      const ra = res.headers.get('Retry-After');
      throw new ApiError(res.status, (body && body.error) || {}, ra ? Number(ra) : null);
    }
    return body;
  }

  /** `GET <base>/ping`: the immutable hello.  Needs no credential and leaks none.  Returns the body and remembers the chosen version. */
  async ping() {
    const info = await this.#json(await this.#fetch('GET', '/ping'));
    this.info = info;
    this.version = chooseVersion((info.protocol && info.protocol.versions) || []);
    if (this.backendId && info.backend_id === this.backendId) this.verified = true;      // this very answer proved it
    return info;
  }

  /** Before the first credentialed message of a session: is this the backend I enrolled with? */
  async verify() {
    if (this.verified) return;
    const info = await this.ping();
    if (this.backendId && info.backend_id !== this.backendId) throw new WrongBackend(`${info.backend_id} is not ${this.backendId}`);
    this.verified = true;
  }

  /**
   * One message.  `request` is the idempotency key of a state-changing message: pass the SAME key on every retry of one logical change, or `true`
   * for a fresh key.  Throws ApiError, NetError, WrongBackend or Incompatible; returns the parsed body.
   */
  async call(name, body = {}, { request = null, auth = true } = {}) {
    if (this.version === null) await this.ping();
    if (auth) await this.verify();
    const key = request === true ? newRequestId() : request;
    return this.#json(await this.#fetch('POST', `/v${this.version}/${name}`, { body, auth, request: key }));
  }

  /** The bytes of an image (protocol 4.9); needs the credential, so it cannot be an `<img src>`. */
  async blobGet(bid, size = null) {
    if (this.version === null) await this.ping();
    await this.verify();
    const res = await this.#fetch('GET', `/v${this.version}/blob/${encodeURIComponent(bid)}${size ? `?size=${size}` : ''}`, { auth: true });
    if (!res.ok) await this.#json(res);
    return { bytes: await res.arrayBuffer(), mime: res.headers.get('Content-Type') };
  }

  async blobPut(bid, bytes, mime) {
    if (this.version === null) await this.ping();
    await this.verify();
    return this.#json(await this.#fetch('PUT', `/v${this.version}/blob/${encodeURIComponent(bid)}`, { auth: true, raw: bytes, headers: { 'Content-Type': mime } }));
  }
}
