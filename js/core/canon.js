// Canonical form of hashed bodies and the identifiers computed from it (docs/design/identity.md 5.3).
// The same rules as feed_me/canon.py, tied to it by tests/vectors/canon.json and the frozen corpus: RFC 8785 (JCS) restricted to the
// value types feed-me allows: no floats, no null, only NFC text, integers within +-(2^53-1).  DOM-free: runs in a page, a worker and Node.
//
// One difference by construction: JSON text "1.0" parses to the number 1 here, so a body that spelled a float as 1.0 is accepted
// and hashes as 1.  Python's parser keeps 1.0 a float and refuses it.  A real float (1.5) is refused by both.  The backend
// checks every body it receives, so this cannot put a wrong ID in the world.
//

export class CanonError extends Error {}

const SAFE_INT = Number.MAX_SAFE_INTEGER;
const LONE_SURROGATE = /[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/;

/** Why a string is not canonical text, or null. */
export function checkText(s) {
  if (s.normalize('NFC') !== s) return 'not Unicode NFC';
  if (LONE_SURROGATE.test(s)) return 'contains an unpaired surrogate';
  if (s.includes('\r')) return 'contains a carriage return';
  if (s.endsWith('\n')) return 'ends with a newline';
  if (s.split('\n').some(line => line !== line.replace(/[ \t]+$/, ''))) return 'has trailing whitespace on a line';
  return null;
}

export const pointer = path => path.map(p => '/' + String(p).replaceAll('~', '~0').replaceAll('/', '~1')).join('');

/** Level 2 problems that stop `body` having a canonical form: `[{path, message}]`. */
export function checkCanonical(body) {
  const out = [];
  const walk = (v, path) => {
    if (v === null || v === undefined) out.push({ path: pointer(path), message: 'null is not allowed in a hashed body (omit the field)' });
    else if (typeof v === 'boolean') { /* fine */ }
    else if (typeof v === 'number') {
      if (!Number.isInteger(v)) out.push({ path: pointer(path), message: 'binary floating point is not allowed (use a decimal string or integer)' });
      else if (Math.abs(v) > SAFE_INT) out.push({ path: pointer(path), message: 'integer outside the safe range' });
    } else if (typeof v === 'string') {
      const why = checkText(v);
      if (why) out.push({ path: pointer(path), message: `text ${why}` });
    } else if (Array.isArray(v)) v.forEach((x, i) => walk(x, [...path, i]));
    else if (typeof v === 'object' && Object.getPrototypeOf(v) === Object.prototype) {
      for (const [k, x] of Object.entries(v)) {
        const why = checkText(k);
        if (why) out.push({ path: pointer([...path, k]), message: `key ${why}` });
        walk(x, [...path, k]);
      }
    } else out.push({ path: pointer(path), message: `unsupported value type ${typeof v}` });
  };
  walk(body, []);
  return out;
}

function encode(v, out) {
  if (v === true) out.push('true');
  else if (v === false) out.push('false');
  else if (typeof v === 'number') out.push(String(v));
  else if (typeof v === 'string') out.push(JSON.stringify(v));
  else if (Array.isArray(v)) {
    out.push('[');
    v.forEach((x, i) => { if (i) out.push(','); encode(x, out); });
    out.push(']');
  } else {
    out.push('{');
    Object.keys(v).sort().forEach((k, i) => {            // default string order is by UTF-16 code unit, as RFC 8785 requires
      if (i) out.push(',');
      out.push(JSON.stringify(k), ':');
      encode(v[k], out);
    });
    out.push('}');
  }
}

/** The canonical text of `body`.  Throws CanonError if it has no canonical form. */
export function canonicalString(body) {
  const problems = checkCanonical(body);
  if (problems.length) throw new CanonError(problems.map(p => `${p.path || '/'}: ${p.message}`).join('; '));
  const out = [];
  encode(body, out);
  return out.join('');
}

export const canonicalBytes = body => new TextEncoder().encode(canonicalString(body));

const hex = buf => Array.from(new Uint8Array(buf), b => b.toString(16).padStart(2, '0')).join('');
const sha256 = async bytes => 'sha256:' + hex(await crypto.subtle.digest('SHA-256', bytes));

/** The version ID of a body: `sha256:` and the hash of its canonical bytes. */
export const vidOf = body => sha256(canonicalBytes(body));

/** The blob ID of media bytes. */
export const bidOf = bytes => sha256(bytes);

/**
 * A copy of `body` with every unordered collection sorted, as a finalized body must be.  `rules` are the generation's `canon.json`: which lists of strings
 * (`sorted_string_sets`) and which lists of objects (`sorted_object_sets`, keyed by the field they sort on) are unordered.  Order that carries meaning (`seq`,
 * media, links, credits, `cooks`) is left alone.  Sorting is by UTF-16 code unit, as the canonical form requires.
 */
export function normalize(body, rules) {
  const strings = new Set(rules.sorted_string_sets), objects = rules.sorted_object_sets;
  const cmp = (a, b) => (a < b ? -1 : a > b ? 1 : 0);
  const walk = v => {
    if (Array.isArray(v)) return v.map(walk);
    if (v && typeof v === 'object') {
      const out = {};
      for (const [k, x0] of Object.entries(v)) {
        let x = walk(x0);
        if (Array.isArray(x)) {
          if (strings.has(k) && x.every(e => typeof e === 'string')) x = [...x].sort(cmp);
          else if (k in objects && x.every(e => e && typeof e === 'object' && !Array.isArray(e))) x = [...x].sort((a, b) => cmp(String(a[objects[k]] ?? ''), String(b[objects[k]] ?? '')));
        }
        out[k] = x;
      }
      return out;
    }
    return v;
  };
  return walk(body);
}
