// Search over the local store: keywords through the word index, constraints through the other derived stores and the facts of the
// survivors.  Port of feed_me/search.py: the same query language, the same meaning of every constraint, the same warnings, tied to it by
// tests/vectors/search.json.  One difference by design: results are ranked by this file's own weights (name 10, title 5, description 2,
// text 1, damped by repeat), not FTS5's bm25, so keyword results are the same SET but may differ in order (docs/design/pwa.md 11).
//
// Nothing here loads the library into memory: every step is an index range read, and bodies are read only for candidates that survive
// the cheaper checks.  The small reference tables (equivalences, slugs, catalogs, my tags) are loaded once (reference.js).

import { parseQuery, parts, constrained, query as makeQuery, COURSES, DIETS } from '../core/query.js';
import { tokens, normalizeName, slugify } from '../core/text.js';
import { factsOf, kindOf, unreadableKind, pinned, fitsDiet } from '../core/facts.js';
import { searchText } from '../core/indexrows.js';
import { snippet } from '../core/snippet.js';
import { GENERATION } from './layout.js';
import { loadReference, scopeLids } from './reference.js';
import { entries } from './indexing.js';

const WEIGHTS = [10, 5, 2, 1];
const FIELDS = ['name', 'title', 'description', 'text'];
const GRAPH_TARGETS = ['recipe', 'menu'];
const fieldScore = f => f.reduce((s, n, i) => s + (n ? WEIGHTS[i] * (1 + Math.log(n)) : 0), 0);
const casefold = s => s.toLowerCase();
const union = (a, b) => { for (const x of b) a.add(x); return a; };
const intersect = (a, b) => new Set([...a].filter(x => b.has(x)));

/** The operands of the keyword text: `{want, avoid}`, each `{tokens, prefix, phrase}`.  A quoted phrase must match as written; a word
 *  matches as a prefix, and a word that is several (olive-oil) needs each of them. */
export function operands(text) {
  const want = [], avoid = [];
  for (const m of String(text).matchAll(/(-?)("[^"]*"|\S+)/g)) {
    const raw = m[2], phrase = raw.startsWith('"'), toks = tokens(raw);
    if (!toks.length) continue;
    (m[1] ? avoid : want).push({ tokens: toks, phrase, prefix: !phrase });
  }
  return { want, avoid };
}

export class Searcher {
  constructor(store, ref) {
    this.store = store; this.db = store.db; this.ref = ref;
    this.warnings = [];
    this.docCache = new Map(); this.docByVid = new Map(); this.bodyCache = new Map(); this.kindCache = new Map(); this.membersCache = new Map(); this.versionsCache = new Map();
  }

  canonical(vid) { return this.ref.canon.get(vid) || vid; }

  // ---- reading the store ------------------------------------------------------------------------------------------------

  /** What a current version is, by ord: `{ord, vid, lid, type, name, time?}`.  Recipes and menus come from the facts store, in one batch. */
  async docs(ords) {
    const missing = ords.filter(o => !this.docCache.has(o));
    const found = await this.db.getMany('facts', missing);
    await Promise.all(missing.map(async (ord, i) => {
      const f = found[i];
      if (f) { this.prime(f); return; }
      const [v] = await this.db.scan('versions', { index: 'ord', lower: ord, upper: ord, limit: 1 });   // an ingredient or equipment
      this.docCache.set(ord, v ? { ord, vid: v.vid, lid: v.lid, type: v.type, name: v.name } : null);
    }));
    return ords.map(o => this.docCache.get(o)).filter(Boolean);
  }

  /** Remember a facts row as the document it describes. */
  prime(f) {
    const doc = { ord: f.ord, vid: f.vid, lid: f.lid, type: f.type, name: f.name, time: f.time };
    this.docCache.set(f.ord, doc); this.docByVid.set(f.vid, doc);
    return doc;
  }

  /** Documents by version ID: from what is already known, then the versions and the facts of the rest, in two batches. */
  async docsOf(vids) {
    const need = vids.filter(v => !this.docByVid.has(v));
    if (need.length) {
      const rows = await this.versionRows(need);
      const graphs = rows.filter(r => r && GRAPH_TARGETS.includes(r.type));
      const facts = await this.db.getMany('facts', graphs.map(r => r.ord));
      graphs.forEach((r, i) => { if (facts[i]) this.prime(facts[i]); });
      for (const r of rows) if (r && !this.docByVid.has(r.vid)) this.docByVid.set(r.vid, { ord: r.ord, vid: r.vid, lid: r.lid, type: r.type, name: r.name });
    }
    return vids.map(v => this.docByVid.get(v));
  }

  async versionRows(vids) {
    const need = [...new Set(vids.filter(v => !this.versionsCache.has(v)))];
    if (need.length) (await this.db.getMany('versions', need)).forEach((r, i) => this.versionsCache.set(need[i], r));
    return vids.map(v => this.versionsCache.get(v));
  }

  async versionRow(vid) { return (await this.versionRows([vid]))[0]; }

  async body(vid) {
    if (!this.bodyCache.has(vid)) {
      const r = await this.versionRow(vid);
      this.bodyCache.set(vid, r && r.generation <= GENERATION ? JSON.parse(r.text) : null);
    }
    return this.bodyCache.get(vid);
  }

  async lineageOf(vid) { const r = await this.versionRow(vid); return r ? r.lid : null; }
  async versionsOf(lid) { return (await this.db.scan('versions', { index: 'lid', lower: lid, upper: lid })).map(v => v.vid); }

  /** The current version of every lineage of a type (several for a diverged lineage). */
  async headVids(type) {
    if (GRAPH_TARGETS.includes(type)) return (await this.db.scan('facts', { index: 'type', lower: [type], upper: [type, []] })).map(f => this.prime(f).vid);
    return (await this.db.scan('lineages', { index: 'type', lower: type, upper: type })).flatMap(l => l.heads);
  }

  /** A pinned kind as a graph sees it (what the facts of a recipe need): read once, whatever version it is. */
  async kind(vid) {
    if (!this.kindCache.has(vid)) {
      const b = await this.body(vid);
      this.kindCache.set(vid, b ? kindOf(vid, b, await this.lineageOf(vid)) : unreadableKind(vid));
    }
    return this.kindCache.get(vid);
  }

  /** The facts of a graph body, reading the kinds it pins (and a menu's members). */
  async facts(body) {
    const members = await this.members(body);
    const vids = new Set(pinned(body));
    for (const b of Object.values(members)) for (const v of pinned(b)) vids.add(v);
    const kinds = new Map();
    await Promise.all([...vids].map(async v => kinds.set(v, await this.kind(v))));
    return factsOf(body, kinds, members);
  }

  async members(body) {
    const out = {};
    for (const m of body.members || []) {
      let vid = typeof m.recipe === 'string' && m.recipe.startsWith('sha256:') ? m.recipe : null;
      if (!vid) { const l = await this.db.get('lineages', m.recipe); vid = l && l.heads.length ? l.heads[l.heads.length - 1] : null; }
      const b = vid && await this.body(vid);
      if (b) out[m.mkey] = b;
    }
    return out;
  }

  // ---- words ------------------------------------------------------------------------------------------------------------

  /** Documents (current versions, by ord) whose words match one operand, with a score; `types` limits what is returned. */
  async match(op, types) {
    let result = null;
    for (let i = 0; i < op.tokens.length; i++) {
      const tok = op.tokens[i], prefix = op.prefix && i === op.tokens.length - 1;
      const rows = await this.db.scan('postings', prefix ? { lower: [tok], upper: [tok + '\uffff', []] } : { lower: [tok], upper: [tok, []] });
      const here = new Map();
      for (const r of entries(rows)) {
        if (!prefix && r.term !== tok) continue;
        if (types && !types.includes(r.type)) continue;
        const cur = here.get(r.ord) || { score: 0, f: [0, 0, 0, 0] };
        cur.score += fieldScore(r.f); r.f.forEach((n, k) => { cur.f[k] += n; });
        here.set(r.ord, cur);
      }
      if (result === null) result = here;
      else { for (const ord of [...result.keys()]) { const h = here.get(ord); if (h) result.get(ord).score += h.score; else result.delete(ord); } }
    }
    const out = result || new Map();
    if (op.phrase && op.tokens.length > 1) {                           // a phrase: the words side by side in one field
      for (const doc of await this.docs([...out.keys()])) {
        const b = await this.body(doc.vid);
        const fields = b ? searchText(b) : {};
        const ok = FIELDS.some(f => { const w = tokens(fields[f] || ''); return w.some((_, k) => op.tokens.every((t, j) => w[k + j] === t)); });
        if (!ok) out.delete(doc.ord);
      }
    }
    return out;
  }

  // ---- naming a kind in a query -----------------------------------------------------------------------------------------

  /** Every version of every ingredient (or equipment) that `name` means, with all its equivalents. */
  async kindMembers(role, name) {
    const key = `${role}\0${name}`;
    if (!this._kinds) this._kinds = new Map();
    if (!this._kinds.has(key)) this._kinds.set(key, await this._kindMembers(role, name));
    return this._kinds.get(key);
  }

  async _kindMembers(role, name) {
    let lids = new Set();
    const slug = name ? this.ref.slugs.get(`${role}:${slugify(name)}`) : null;
    if (slug) lids.add(slug);
    else {
      const want = normalizeName(name), toks = tokens(name);
      if (toks.length) {
        let ords = null;
        for (const t of toks) {                                      // the name field has every word, as a prefix
          const rows = await this.db.scan('postings', { lower: [t], upper: [t + '\uffff', []] });
          const here = new Set([...entries(rows)].filter(r => r.type === role && r.f[0] > 0).map(r => r.ord));
          ords = ords === null ? here : intersect(ords, here);
        }
        const docs = await this.docs([...ords]);
        const names = new Map(docs.map(d => [d.lid, normalizeName(d.name)]));
        const exact = new Set([...names].filter(([, n]) => n === want).map(([l]) => l));
        const words = new Set(want.split(' '));
        lids = exact.size ? exact : new Set([...names].filter(([, n]) => [...words].every(w => n.split(' ').includes(w))).map(([l]) => l));
        if (lids.size && !exact.size) this.warnings.push(`no ${role} named '${name}': using the ${role}s whose names contain those words`);
      }
    }
    if (!lids.size) { this.warnings.push(`no ${role} named '${name}'`); return new Set(); }
    const members = new Set();
    for (const lid of lids) union(members, await this.versionsOf(lid));
    return this.withEquivalents(members);
  }

  withEquivalents(members) {
    const canon = new Set([...members].map(v => this.canonical(v)));
    for (const [m, c] of this.ref.canon) if (canon.has(c)) members.add(m);
    return members;
  }

  /** Current graph versions that use any of the given ingredient (or equipment) versions. */
  async vidsUsing(role, targets) {
    const out = new Set();
    for (const ref of targets) for (const r of await this.db.scan('uses', { lower: [role, ref], upper: [role, ref, []] })) out.add(r.vid);
    return out;
  }

  // ---- keywords ---------------------------------------------------------------------------------------------------------

  /** `Map vid -> {score, why, ord}` of the current versions every wanted word reaches; null when the query has no keywords. */
  async keywordCandidates(q) {
    const { want, avoid } = operands(q.text);
    if (!want.length && !avoid.length) return null;
    const target = new Set(q.types.filter(t => GRAPH_TARGETS.includes(t)));
    if (!target.size) target.add('recipe');
    const perTerm = [];
    for (const op of want) perTerm.push(await this.reach(op, target));
    let out;
    if (perTerm.length) {
      out = new Map();
      for (const [vid, c] of perTerm[0]) if (perTerm.slice(1).every(p => p.has(vid))) out.set(vid, c);
      for (const [vid, c] of out) for (const p of perTerm.slice(1)) {
        const other = p.get(vid);
        c.score += other.score;
        for (const w of other.why) if (!c.why.includes(w)) c.why.push(w);
      }
    } else out = new Map((await this.headVids('recipe')).map(v => [v, { score: 0, why: [] }]));
    for (const op of avoid) for (const vid of (await this.reach(op, target)).keys()) out.delete(vid);
    if (avoid.length && !want.length) this.warnings.push('only excluded words given: showing everything else');
    return out;
  }

  /** The versions one operand reaches: by their own words, or by an ingredient or equipment it names. */
  async reach(op, target) {
    const out = new Map();
    const hits = await this.match(op, [...target, 'ingredient', 'equipment']);
    const docs = await this.docs([...hits.keys()]);
    const seen = new Set();                                          // equivalent kinds ("Pie pan", "Pie Pan") count once
    for (const d of docs.sort((a, b) => hits.get(b.ord).score - hits.get(a.ord).score || (a.vid < b.vid ? -1 : 1))) {
      const score = hits.get(d.ord).score;
      if (target.has(d.type)) {
        const c = out.get(d.vid) || { score: 0, why: [], ord: d.ord };
        out.set(d.vid, c);
        c.score += score;
        const name = tokens(d.name);
        c.why.unshift(op.tokens.every((w, i) => name.some(n => (op.prefix && i === op.tokens.length - 1 ? n.startsWith(w) : n === w))) ? 'name has it' : 'text has it');
      } else if (d.type === 'ingredient' || d.type === 'equipment') {
        if (seen.has(this.canonical(d.vid))) continue;
        seen.add(this.canonical(d.vid));
        const label = (await this.kind(d.vid)).name;
        const members = this.withEquivalents(new Set(await this.versionsOf(d.lid)));
        const users = [...await this.vidsUsing(d.type, members)];
        for (const row of await this.versionRows(users)) {
          const vid = row.vid;
          const c = out.get(vid) || { score: 0, why: [], ord: row.ord };
          out.set(vid, c);
          c.score += score * 0.5;
          c.why.push(`uses ${d.type} ${label}`);
        }
      }
    }
    return out;
  }

  // ---- constraints ------------------------------------------------------------------------------------------------------

  /** Current versions with the tag: written in them, added by me, or carrying a tag that is a kind of it. */
  async tagged(tag) {
    const words = this.ref.closure(tag), out = new Set();
    for (const r of this.ref.annotations.filter(a => a.attr === 'tag' && words.has(a.value))) {
      for (const t of r.targets) {
        if ('pkey' in t) continue;
        if ('vid' in t) out.add(t.vid);
        else if ('lid' in t) { const l = await this.db.get('lineages', t.lid); if (l) l.heads.forEach(h => out.add(h)); }
      }
    }
    for (const w of words) for (const r of await this.db.scan('tags', { lower: [w], upper: [w, []] })) out.add(r.vid);
    return out;
  }

  externalTags(vid, lid) {
    return new Set(this.ref.annotations.filter(a => a.attr === 'tag' && a.targets.some(t => !('pkey' in t) && (t.lid === lid || t.vid === vid))).map(a => a.value));
  }

  hasTag(vid, lid, body, tags) {
    const have = new Set([...(body.tags || []), ...this.externalTags(vid, lid)]);
    return tags.some(t => [...this.ref.closure(t)].some(w => have.has(w)));
  }

  async prefilter(q, cands) {
    const types = q.types.filter(t => GRAPH_TARGETS.includes(t));
    let pool;
    if (cands !== null) pool = new Set(cands.keys());
    else { pool = new Set(); for (const t of types) for (const v of await this.headVids(t)) pool.add(v); }
    for (const tag of q.tags) pool = intersect(pool, await this.tagged(tag));
    for (const [role, names] of [['ingredient', q.ingredients], ['equipment', q.equipment]]) {
      for (const name of names) pool = intersect(pool, await this.vidsUsing(role, await this.kindMembers(role, name)));
    }
    if (q.where) {
      const lids = scopeLids(this.ref, q.where);
      if (!lids.size) this.warnings.push(`nothing is filed in a catalog or folder named '${q.where}'`);
      const keep = new Set();
      for (const v of pool) if (lids.has(await this.lineageOf(v))) keep.add(v);
      pool = keep;
    }
    return new Map([...pool].map(v => [v, (cands && cands.get(v)) || { score: 0, why: [] }]));
  }

  /** The facts of `vid` if it satisfies every remaining constraint, else null. */
  async check(q, vid) {
    const body = await this.body(vid);
    if (!body) return null;
    const lid = await this.lineageOf(vid);
    if (q.courses.length && !q.courses.some(c => (body.course || []).includes(c))) return null;
    if (q.cultures.length && !q.cultures.some(c => ((body.origin && body.origin.cultures) || []).includes(c))) return null;
    if (q.notTags.length && this.hasTag(vid, lid, body, q.notTags)) return null;
    const f = await this.facts(body);
    const used = new Set(f.ingredients.map(i => this.canonical(i.kind.vid)));
    for (const name of q.notIngredients) if ([...await this.kindMembers('ingredient', name)].some(v => used.has(this.canonical(v)))) return null;
    const gear = new Set(f.equipment.map(e => this.canonical(e.kind.vid)));
    for (const name of q.notEquipment) if ([...await this.kindMembers('equipment', name)].some(v => gear.has(this.canonical(v)))) return null;
    if ((q.maxTime !== null || q.minTime !== null) && f.totalTime === 0) return null;   // no time was stated: it cannot be called quick or slow
    if (q.maxTime !== null && f.totalTime > q.maxTime) return null;
    if (q.minTime !== null && f.totalTime < q.minTime) return null;
    if (q.diet && !fitsDiet(f, q.diet)) return null;
    if (q.allergenFree.length && q.allergenFree.some(a => f.allergens.has(a))) return null;
    return f;
  }

  // ---- ingredient and equipment results ---------------------------------------------------------------------------------

  async kindHits(q) {
    const { want, avoid } = operands(q.text);
    const kinds = q.types.filter(t => t === 'ingredient' || t === 'equipment');
    let pool = new Map();
    if (want.length) {
      let ords = null;
      for (const op of want) { const m = await this.match(op, kinds); ords = ords === null ? m : new Map([...ords].filter(([o]) => m.has(o)).map(([o, c]) => [o, { score: c.score + m.get(o).score }])); }
      for (const op of avoid) for (const o of (await this.match(op, kinds)).keys()) ords.delete(o);
      for (const d of await this.docs([...ords.keys()])) pool.set(d.vid, { score: ords.get(d.ord).score, why: ['name or text has it'], ord: d.ord });
    } else for (const t of kinds) for (const v of await this.headVids(t)) pool.set(v, { score: 0, why: [] });
    for (const tag of q.tags) { const ok = await this.tagged(tag); pool = new Map([...pool].filter(([v]) => ok.has(v))); }
    const out = [];
    for (const [vid, c] of pool) {
      const body = await this.body(vid), lid = await this.lineageOf(vid);
      if (q.notTags.length && body && this.hasTag(vid, lid, body, q.notTags)) continue;
      const row = await this.versionRow(vid);
      out.push({ lid, vid, type: row.type, name: (await this.kind(vid)).name, score: c.score, why: c.why, facts: null });
    }
    return out;
  }
}

const needsBody = q => !!(q.courses.length || q.cultures.length || q.notTags.length || q.notIngredients.length || q.notEquipment.length || q.diet || q.allergenFree.length);

/** The hits of a query, best first (no keywords: by name), in full; `search` windows them. */
async function run(s, q) {
  let hits;
  if (q.types.some(t => t === 'ingredient' || t === 'equipment')) hits = await s.kindHits(q);
  else {
    const cands = await s.keywordCandidates(q);
    const pool = await s.prefilter(q, cands);
    const timed = q.maxTime !== null || q.minTime !== null;
    const bodyNeeded = needsBody(q);
    hits = [];
    const pairs = [...pool];
    const docs = await s.docsOf(pairs.map(([v]) => v));
    for (let i = 0; i < pairs.length; i += 64) {
      const chunk = pairs.slice(i, i + 64);
      if (bodyNeeded || timed) await s.versionRows(chunk.map(([v]) => v));     // one batch for the bodies this chunk may read
      await Promise.all(chunk.map(async ([vid, c], k) => {
        const d = docs[i + k];
        let f = null;
        // a recipe's time is in its facts row: no body is read unless something else needs it
        if (timed && !bodyNeeded && d.type === 'recipe' && d.time !== undefined) {
          if (d.time === 0 || (q.maxTime !== null && d.time > q.maxTime) || (q.minTime !== null && d.time < q.minTime)) return;
        } else if (bodyNeeded || timed) {
          f = await s.check(q, vid);
          if (f === null) return;
        }
        hits.push({ lid: d.lid, vid, type: d.type, name: d.name, score: c.score, why: c.why, facts: f });
      }));
    }
  }
  hits.sort((a, b) => b.score - a.score || (casefold(a.name) < casefold(b.name) ? -1 : casefold(a.name) > casefold(b.name) ? 1 : 0) || (a.vid < b.vid ? -1 : 1));
  return hits;
}

/**
 * Run a query (text or a query object) against the store.  `hits` is the window [offset, offset+limit); `total` counts every match.
 * Each hit in the window has its facts and, for keyword queries, a snippet: `[{text, mark}]`.
 * @returns {Promise<{query: object, hits: object[], total: number, warnings: string[], relaxed: [string, number, number][]}>}
 */
export async function search(store, input, { limit = 50, offset = 0 } = {}) {
  let q = input, warnings = [];
  if (typeof input === 'string') ({ query: q, warnings } = parseQuery(input));
  const ref = await loadReference(store);
  const s = new Searcher(store, ref);
  const all = await run(s, q);
  const window = limit === 0 ? [] : all.slice(offset, offset + limit);
  const { want } = operands(q.text);
  for (const h of window) {
    if (h.facts === null && GRAPH_TARGETS.includes(h.type)) { const b = await s.body(h.vid); if (b) h.facts = await s.facts(b); }
    if (want.length) { const b = await s.body(h.vid); h.snippet = b ? snippet(searchText(b), want) : []; }
  }
  const result = { query: q, hits: window, total: all.length, warnings: [...warnings, ...s.warnings], relaxed: [] };
  if (!all.length) {
    for (const t of q.tags) if (COURSES.includes(t)) result.warnings.push(`'${t}' is a course, not a tag: try course:${t}`);
    if (parts(q).length > 1) result.relaxed = await relaxed(store, q);
  }
  return result;
}

/** For a query that found nothing: for each part, [part, matches with only that part, matches with every other part]. */
async function relaxed(store, q) {
  const out = [];
  for (const [text, rest] of parts(q)) {
    const alone = { ...makeQuery({ types: q.types }), ...Object.fromEntries(Object.keys(q).filter(k => k !== 'types' && JSON.stringify(q[k]) !== JSON.stringify(rest[k])).map(k => [k, q[k]])) };
    out.push([text, (await search(store, alone, { limit: 0 })).total, rest.text || constrained(rest) ? (await search(store, rest, { limit: 0 })).total : 0]);
  }
  return out;
}
