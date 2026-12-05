// Validation of bodies: level 1 (the JSON Schema documents, run by the vendored @cfworker/json-schema) and level 2 (canonical form, sort order, graph structure,
// units).  The same checks as feed_me/validate.py `validate_body` for a body of the current generation, held to it by tests/vectors/validate.json: the verdict and
// every level 2 message agree; level 1 messages are the validator's own words.  A problem is `{level, path, message}`.  DOM-free.

import { Validator } from '../vendor/json-schema.js';
import { checkCanonical, normalize, pointer } from './canon.js';
import { checkGraph } from './graph.js';

export const CURRENT = 1;
const WRAPPERS = new Set(['$ref', '$dynamicRef', 'allOf', 'anyOf', 'oneOf', 'items', 'properties', 'prefixItems', 'if', 'then', 'else']);

/** The text of a problem as the checker line shows it. */
export const problemText = p => `${p.path || '/'}: ${p.message}`;

/**
 * @param {{docs: Record<string, object>, canon: object, units: object}} src  the schema documents of the current generation by file name
 *   (`body.json`, `defs.json`, `draft.json`, `final.json`, `graph.json`, ...), `canon.json` and `units.json`
 */
export function makeSchemas({ docs, canon, units }) {
  // The documents use `$dynamicRef: "#ref"` so that a draft accepts lineage IDs where a final body wants version IDs.  The vendored validator does not
  // follow dynamic references, so each mode gets its own copy of the documents with the reference written out (the same answers as Python's).
  const validators = {};
  const written = (node, to) => {
    if (Array.isArray(node)) return node.map(n => written(n, to));
    if (node && typeof node === 'object') {
      if (node.$dynamicRef === '#ref') return { $ref: `${docs['defs.json'].$id}#/$defs/${to}` };
      return Object.fromEntries(Object.entries(node).map(([k, v]) => [k, written(v, to)]));
    }
    return node;
  };
  const validator = mode => {
    if (!validators[mode]) {
      const to = mode === 'final' ? 'ref_final' : 'ref_draft', top = mode === 'final' ? 'final.json' : 'draft.json';
      const copy = Object.fromEntries(Object.entries(docs).map(([n, d]) => [n, written(d, to)]));
      const v = new Validator(copy[top], '2020-12', false);
      for (const [n, d] of Object.entries(copy)) if (n !== top) v.addSchema(d, d.$id);
      validators[mode] = v;
    }
    return validators[mode];
  };
  const massUnit = u => Object.prototype.hasOwnProperty.call(units.mass, u);

  /** Level 1 problems of a body for a mode (`draft` or `final`). */
  function level1(body, mode) {
    const r = validator(mode).validate(body);
    if (r.valid) return [];
    const seen = new Set(), out = [];
    for (const e of r.errors) {
      if (WRAPPERS.has(e.keyword)) continue;
      const path = e.instanceLocation.replace(/^#/, '');
      const key = path + '\0' + e.error;
      if (!seen.has(key)) { seen.add(key); out.push({ level: 1, path, message: e.error, keyword: e.keyword }); }
    }
    // a failing branch leaves its properties "unevaluated", which only repeats the real problem
    const real = out.filter(p => p.keyword !== 'unevaluatedProperties' && p.keyword !== 'false');
    return (real.length ? real : out).map(({ keyword, ...p }) => p);
  }

  function firstDifference(a, b, path = []) {
    if (typeof a !== typeof b || Array.isArray(a) !== Array.isArray(b) || (a === null) !== (b === null)) return path;
    if (Array.isArray(a)) {
      if (a.length !== b.length) return path;
      for (let i = 0; i < a.length; i++) { const d = firstDifference(a[i], b[i], [...path, i]); if (d) return d; }
      return null;
    }
    if (a && typeof a === 'object') {
      for (const k of [...new Set([...Object.keys(a), ...Object.keys(b)])].sort()) {
        if (!(k in a) || !(k in b)) return [...path, k];
        const d = firstDifference(a[k], b[k], [...path, k]);
        if (d) return d;
      }
      return null;
    }
    return a === b ? null : path;
  }

  /** Level 2 problems of a body that passed level 1. */
  function level2(body, mode) {
    const out = checkCanonical(body).map(p => ({ level: 2, ...p }));
    if (mode === 'final' && !out.length) {
      const where = firstDifference(body, normalize(body, canon));
      if (where) out.push({ level: 2, path: pointer(where), message: 'unordered collection is not sorted (normalize the body before hashing)' });
    }
    if (body.type === 'recipe' || body.type === 'menu') out.push(...checkGraph(body, mode === 'final'));
    if (body.type === 'ingredient') for (const unit of Object.keys(body.grams_per || {})) if (massUnit(unit)) out.push({ level: 2, path: pointer(['grams_per', unit]), message: `${unit} is a mass unit and needs no conversion` });
    if (body.type === 'equipment') {
      const keys = (body.states || []).map(s => s.key);
      keys.forEach((k, i) => { if (keys.indexOf(k) !== i) out.push({ level: 2, path: pointer(['states', i, 'key']), message: `state ${k} declared twice` }); });
    }
    return out;
  }

  /** Levels 1 and 2 for a body of the current generation: `draft` (a working copy) or `final` (what is hashed).  Level 2 runs only when level 1 passes. */
  function validateBody(body, mode = 'final') {
    if (!body || typeof body !== 'object' || Array.isArray(body)) return [{ level: 1, path: '', message: 'a body must be an object' }];
    if (!('schema' in body)) return [{ level: 1, path: '', message: "'schema' is a required property" }];
    if (!Number.isInteger(body.schema) || body.schema < 1) return [{ level: 1, path: '/schema', message: 'schema must be a positive integer' }];
    if (body.schema > CURRENT) return [{ level: 1, path: '/schema', message: `generation ${body.schema} is newer than this software understands (up to ${CURRENT})` }];
    const l1 = level1(body, mode);
    return l1.length ? l1 : level2(body, mode);
  }

  return { validateBody, level1, level2, canon, units, current: CURRENT, normalize: body => normalize(body, canon) };
}

/** Fetch the documents a page needs from `base` (the shell's `schema/` folder) and make the validators.  `fetchJson(url)` is injected so Node can read files. */
export async function loadSchemas(fetchJson, base = './schema/') {
  const names = ['body.json', 'defs.json', 'draft.json', 'final.json', 'graph.json'];
  const [docs, canon, units] = await Promise.all([
    Promise.all(names.map(n => fetchJson(`${base}g1/json/${n}`))),
    fetchJson(`${base}g1/canon.json`),
    fetchJson(`${base}g1/units.json`),
  ]);
  return makeSchemas({ docs: Object.fromEntries(names.map((n, i) => [n, docs[i]])), canon, units });
}
