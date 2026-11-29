// Where new IDs, times and change stamps come from, so that what is built on them is deterministic in tests.  Port of feed_me/env.py.
// A stamp is `time-counter-device`: later changes sort later, and two devices never produce the same one.

/** @param {{device: string, now?: () => Date, uuid?: () => string}} o */
const KEYS = 'abcdefghijklmnopqrstuvwxyz234567';
const KEYS_SORTED = [...KEYS].sort().join('');
const randomKey = () => Array.from(crypto.getRandomValues(new Uint8Array(8)), b => KEYS[b % 32]).join('');

export function makeEnv({ device, now = () => new Date(), uuid = () => crypto.randomUUID(), key = randomKey }) {
  let counter = 0;
  const time = () => now().toISOString().replace(/\.\d{3}Z$/, 'Z');
  return {
    device,
    uuid,
    /** A new part key: eight base32 characters (feed_me.env `key`). */
    key,
    now: time,
    /** The time `seconds` from now, in the schema's form. */
    offset: seconds => new Date(now().getTime() + seconds * 1000).toISOString().replace(/\.\d{3}Z$/, 'Z'),
    stamp: () => `${time()}-${String(++counter).padStart(4, '0')}-${device.slice(0, 8)}`,
  };
}

/** A deterministic environment for tests: a clock that moves a minute per reading, and UUIDs that count. */
export function testEnv({ start = '2026-01-01T00:00:00Z', device = 'dev00000-0000-4000-8000-000000000000' } = {}) {
  let t = Date.parse(start), n = 0, k = 0;
  return makeEnv({
    device,
    now: () => new Date((t += 60000)),
    uuid: () => `00000000-0000-4000-8000-${String(++n).padStart(12, '0')}`,
    key: () => { let x = ++k, out = ''; for (let i = 0; i < 8; i++) { out = KEYS_SORTED[x % 32] + out; x = Math.floor(x / 32); } return out; },
  });
}
