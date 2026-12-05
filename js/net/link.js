// Linking this device to a backend (protocol 6.1): look, ask the person, enroll, wait for approval if the account asks for it.
// The credential is made HERE (256 random bits) and only its hash is sent: the backend never has the secret, so a lost response is repaired by sending
// the same enrollment again.

import { Backend, ApiError } from './client.js';

const hex = buf => Array.from(new Uint8Array(buf), b => b.toString(16).padStart(2, '0')).join('');
const b64url = bytes => btoa(String.fromCharCode(...bytes)).replaceAll('+', '-').replaceAll('/', '_').replace(/=+$/, '');

/** A new device identity: its ID, its secret token, and the hash of the token that the backend is given. */
export async function makeDevice() {
  const token = 'fm_' + b64url(crypto.getRandomValues(new Uint8Array(32)));
  return { deviceId: crypto.randomUUID(), token, credHash: hex(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(token))) };
}

/** Is a credential safe to send to this URL?  Only https, or loopback (protocol 2.2). */
export function safeToSend(base) {
  try {
    const u = new URL(base);
    return u.protocol === 'https:' || (u.protocol === 'http:' && ['localhost', '127.0.0.1', '[::1]'].includes(u.hostname));
  } catch { return false; }
}

/**
 * Step one of linking: what the person is asked to consent to.  `ping` needs no credential, so looking leaks nothing.
 * @returns {{name, host, backendId, software, registration, secure, info}}
 */
export async function probe(base, { fetchFn } = {}) {
  const b = new Backend({ base, fetchFn });
  const info = await b.ping();
  return { name: info.name, host: new URL(b.base).host, backendId: info.backend_id, software: info.software, registration: info.registration, secure: safeToSend(b.base), info };
}

/**
 * Step two: enroll with a code.  `uid` is the uid this device already uses (its library's owner); `handle` is the account's handle for a typed code.
 * Returns the link to keep: `state` is `active`, or `pending` when the account's owner must approve this device (show `check`).
 */
export async function enroll({ base, code, uid, handle = null, label = 'this device', device = null, fetchFn }) {
  if (!safeToSend(base)) throw new Error('a credential is sent only over https or to this machine');
  const dev = device || await makeDevice();
  const b = new Backend({ base, fetchFn });
  const info = await b.ping();
  b.backendId = info.backend_id;
  b.verified = true;                         // the ping just now is where the ID was learned
  const body = { code, uid, device_id: dev.deviceId, label, cred_hash: dev.credHash, ...(handle ? { handle } : {}) };
  const r = await b.call('enroll', body, { request: true, auth: false });   // a changing message: it carries an idempotency key (protocol 4.2)
  return linkFrom(b, info, dev, r, { uid, label });
}

function linkFrom(b, info, dev, r, extra = {}) {
  return {
    base: b.base, urls: (b.info && b.info.urls) || [], backendId: r.backend_id || info.backend_id, name: info.name, deviceId: dev.deviceId, token: dev.token,
    state: r.state, scope: r.scope, kitchen: r.kitchen ?? null, account: { uid: r.account, handle: r.handle, uids: r.uids || [r.account] },
    approval: r.approval || null, check: r.check || null, linkedAt: new Date().toISOString(), ...extra,
  };
}

/** A device that was told `pending`: has it been approved yet?  Returns the updated link (state `active`), or the same one still pending. */
export async function checkPending(link, { fetchFn, backend = null } = {}) {
  const b = backend || new Backend({ base: link.base, backendId: link.backendId, token: link.token, fetchFn });
  const r = await b.call('enroll-status', { device_id: link.deviceId });
  return { ...link, state: r.state, scope: r.scope, kitchen: r.kitchen ?? null, account: { uid: r.account, handle: r.handle, uids: r.uids || [r.account] } };
}

/** What a refusal from enrollment means to the person (the backend does not say whether the account or the code was wrong: neither do we). */
export function explain(e) {
  if (e instanceof ApiError) {
    if (e.reason === 'bad-code') return 'That code did not work: it may have been used, have expired, or be for a different account.';
    if (e.status === 429) return `Too many tries.  Wait ${e.retryAfter ? `${Math.ceil(e.retryAfter / 60)} minutes` : 'a while'} and try again.`;
    if (e.status === 409) return 'That uid or device is already linked to another account.';
    return e.message;
  }
  return e && e.message ? e.message : String(e);
}
