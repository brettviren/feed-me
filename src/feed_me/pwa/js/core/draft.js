// Editing a draft: the primitive operations the editor applies to a working copy.  A port of feed_me/draft.py, held to it by tests/vectors/draft.json (the same
// operations on the same bodies give the same bodies).
//
// A Draft wraps a draft body (docs/design/schema.md) and keeps it structurally consistent as parts are added, connected and removed: edges stay on steps, removed
// parts leave no dangling references, new keys never collide with keys the lineage has used, and a food used by several steps is split by an automatic partition
// step (schema.md 3.5) that callers never have to think about.  Nothing here touches storage.  DOM-free.

import { parseQty, TextError } from './text.js';

export class DraftError extends Error {}

export const CURRENT_GENERATION = 1;
const LISTS = ['foods', 'steps', 'members', 'tags', 'links', 'credits', 'media', 'course'];

/** "250 g" -> {v: "250", u: "g"}. */
export function qty(text) {
  try { return parseQty(text); } catch (e) { if (e instanceof TextError) throw new DraftError(e.message); throw e; }
}

const clone = v => structuredClone(v);

export class Draft {
  /**
   * @param {object} body  the draft body
   * @param {{keygen: () => string, usedKeys?: Iterable<string>, base?: string|null, normalize?: (body: object) => object}} o
   *   `keygen` makes part keys; `usedKeys` are keys the lineage's versions have used (never reused); `base` is the version this working copy grew from
   *   (the next version's `prev`); `normalize` sorts the unordered collections (the generation's canon rules).
   */
  constructor(body, { keygen, usedKeys = [], base = null, normalize = b => b }) {
    this.body = body; this.base = base; this.keygen = keygen; this.used = new Set(usedKeys); this.normalizer = normalize;
  }

  static create(type, name, author, lid, opts, fields = {}) {
    const d = new Draft({ type, schema: CURRENT_GENERATION, lid, author, name }, opts);
    d.set(fields);
    return d;
  }

  get lid() { return this.body.lid; }
  get type() { return this.body.type; }

  /** A normalized (sorted) copy of the body: the form that is stored.  An emptied list is no list (the schema wants at least one item). */
  snapshot() {
    const body = clone(this.body);
    for (const k of LISTS) if (Array.isArray(body[k]) && !body[k].length) delete body[k];
    return this.normalizer(body);
  }

  // ---- keys
  keysInUse() {
    const out = new Set(this.used);
    for (const f of this.body.foods || []) out.add(f.pkey);
    for (const s of this.body.steps || []) { out.add(s.pkey); for (const a of s.equipment || []) out.add(a.akey); }
    for (const m of this.body.members || []) out.add(m.mkey);
    return out;
  }
  newKey() {
    const used = this.keysInUse();
    for (;;) { const k = this.keygen(); if (!used.has(k)) { this.used.add(k); return k; } }
  }

  // ---- lookups
  list(name) { return (this.body[name] ||= []); }
  food(ref) {
    const found = (this.body.foods || []).filter(f => ref === f.pkey || ref === f.name);
    if (found.length !== 1) throw new DraftError(`${found.length} foods match '${ref}'`);
    return found[0];
  }
  step(ref) {
    const found = (this.body.steps || []).filter(s => ref === s.pkey || ref === s.name);
    if (found.length !== 1) throw new DraftError(`${found.length} steps match '${ref}'`);
    return found[0];
  }
  producer(pkey) { return (this.body.steps || []).find(s => (s.out || []).includes(pkey)) || null; }
  consumer(pkey) { return (this.body.steps || []).find(s => (s.in || []).includes(pkey)) || null; }

  // ---- descriptive fields
  /** Set top-level fields (name, description, tags, notes, course, ...).  `null` or `undefined` removes a field. */
  set(fields) {
    for (const [k, v] of Object.entries(fields)) {
      if (['type', 'lid', 'author', 'schema', 'prev'].includes(k)) throw new DraftError(`${k} cannot be edited`);
      if (v === null || v === undefined) delete this.body[k]; else this.body[k] = v;
    }
    return this;
  }

  // ---- foods
  #nextSeq(items) { return Math.max(0, ...items.map(i => i.seq ?? 0)) + 1; }

  /** An initial food: `ref` is the ingredient's lineage ID, a version ID or an unresolved reference. */
  addIngredient(ref, amount, extra = {}) {
    const foods = this.list('foods');
    const initial = foods.filter(f => this.producer(f.pkey) === null);
    const f = { pkey: this.newKey(), ingredient: ref, qty: typeof amount === 'string' ? qty(amount) : amount, seq: this.#nextSeq(initial), ...extra };
    foods.push(f);
    return f.pkey;
  }

  /** A produced (or virtual) food.  Connect it as a step's output. */
  addFood({ name = null, virtual = false, amount = null, holds = [], maxHold = null, ...extra } = {}) {
    const f = { pkey: this.newKey(), ...extra };
    if (name) f.name = name;
    if (virtual) f.virtual = true;
    if (amount !== null) f.qty = typeof amount === 'string' ? qty(amount) : amount;
    if (holds.length) f.holds = [...holds];
    if (maxHold !== null) f.max_hold = maxHold;
    this.list('foods').push(f);
    return f.pkey;
  }

  // ---- steps
  /** A step.  `ins` and `outs` are food keys or names; a food that is already consumed elsewhere is partitioned. */
  addStep({ name = null, duration, active = null, ins = [], outs = [], text = null, ...extra }) {
    const steps = this.list('steps');
    const s = { pkey: this.newKey(), duration, seq: this.#nextSeq(steps), ...extra };
    if (name) s.name = name;
    if (active !== null) s.active = active;
    if (text) s.text = text;
    steps.push(s);
    for (const f of outs) this.produce(s.pkey, f);
    for (const f of ins) this.consume(s.pkey, f);
    return s.pkey;
  }

  /** Allocate equipment in a step.  Returns the allocation's key. */
  addAlloc(step, equipment, { count = null, load = null, state = null } = {}) {
    const a = { akey: this.newKey(), equipment };
    if (count !== null) a.count = count;
    if (load !== null) a.load = load;
    if (state && Object.keys(state).length) a.state = { ...state };
    (this.step(step).equipment ||= []).push(a);
    return a.akey;
  }

  /** Let a food carry an allocation forward (retention, schema.md 3.4). */
  hold(food, akey) {
    const f = this.food(food);
    if (!(f.holds ||= []).includes(akey)) f.holds.push(akey);
  }
  load(step, akey, n) { (this.step(step).loads ||= {})[akey] = n; }

  produce(step, food) {
    const s = this.step(step), f = this.food(food), p = this.producer(f.pkey);
    if (p !== null && p !== s) throw new DraftError(`'${food}' is already produced by another step`);
    if (!(s.out ||= []).includes(f.pkey)) s.out.push(f.pkey);
  }

  /** Make `step` consume `food`.  If another step already does, a partition step is inserted (or extended) so that every food keeps at most one consumer. */
  consume(step, food) {
    const s = this.step(step), f = this.food(food), pk = f.pkey;
    if (this.#directInput(s, pk) !== null) return;
    const current = this.consumer(pk);
    if (current === null) { (s.in ||= []).push(pk); return; }
    if (current.auto) {                                   // already partitioned: another output
      const g = this.addFood();
      current.out.push(g);
      (s.in ||= []).push(g);
      return;
    }
    const p = { pkey: this.newKey(), duration: 0, auto: true, in: [pk], out: [], seq: Math.min(current.seq ?? 1, s.seq ?? 1) };   // just before whichever consumer comes first
    for (const st of this.body.steps) if ((st.seq ?? 0) >= p.seq) st.seq += 1;
    this.body.steps.push(p);
    for (const consumer of [current, s]) {
      const g = this.addFood();
      p.out.push(g);
      if (consumer === current) consumer.in = consumer.in.map(x => (x === pk ? g : x));
      else (consumer.in ||= []).push(g);
    }
  }

  /** Stop `step` consuming `food` (the food itself stays).  A partition left with one output disappears. */
  unconsume(step, food) {
    const s = this.step(step), f = this.food(food), pk = this.#directInput(s, f.pkey);
    if (pk === null) throw new DraftError(`'${step}' does not consume '${food}'`);
    s.in.splice(s.in.indexOf(pk), 1);
    if (!s.in.length) delete s.in;
    const p = this.producer(pk);
    if (p !== null && p.auto && !this.#hasExtras(pk)) {
      this.#removeFood(pk);
      p.out.splice(p.out.indexOf(pk), 1);
      if (p.out.length === 1) this.#collapsePartition(p);
    }
  }

  /** Does `step` read `food`, directly or through a partition of it? */
  reads(step, food) { return this.#directInput(this.step(step), this.food(food).pkey) !== null; }

  /** The food `s` actually reads for `pk`: `pk` itself, or the output of a partition of `pk` that `s` reads. */
  #directInput(s, pk) {
    if ((s.in || []).includes(pk)) return pk;
    for (const g of s.in || []) {
      const p = !g.includes('.') ? this.producer(g) : null;
      if (p !== null && p.auto && p.in.length === 1 && p.in[0] === pk) return g;
    }
    return null;
  }
  #hasExtras(pk) { return Object.keys(this.food(pk)).some(k => k !== 'pkey'); }
  #collapsePartition(p) {
    const [g] = p.out, [src] = p.in, consumer = this.consumer(g);
    if (consumer !== null) consumer.in = consumer.in.map(x => (x === g ? src : x));
    this.#removeFood(g);
    this.body.steps.splice(this.body.steps.indexOf(p), 1);
  }
  #removeFood(pk) { this.body.foods = this.body.foods.filter(f => f.pkey !== pk); }

  // ---- removal
  /** Remove a food or a step, together with every edge, hold and load that mentions it. */
  remove(ref) {
    const steps = this.body.steps || [], foods = this.body.foods || [];
    const step = steps.find(s => ref === s.pkey || ref === s.name) || null;
    const food = foods.find(f => ref === f.pkey || ref === f.name) || null;
    if ((step === null) === (food === null)) throw new DraftError(`'${ref}' names ${step ? 'both a step and a food' : 'nothing'}`);
    if (food !== null) {
      const consumer = this.consumer(food.pkey);
      if (consumer !== null && consumer.auto) this.remove(consumer.pkey);        // a partition of a food that is going away goes with it
      else if (consumer !== null) this.unconsume(consumer.pkey, food.pkey);
      for (const s of steps) if ((s.out || []).includes(food.pkey)) { s.out.splice(s.out.indexOf(food.pkey), 1); if (!s.out.length) delete s.out; }
      this.#removeFood(food.pkey);
      return;
    }
    const dead = new Set((step.equipment || []).map(a => a.akey));
    for (const pk of [...(step.in || [])]) if (!pk.includes('.') && !step.auto) this.unconsume(step.pkey, pk);
    steps.splice(steps.indexOf(step), 1);
    for (const pk of step.out || []) {                   // anonymous outputs go with their producer; named ones stay as loose foods
      const f = this.body.foods.find(x => x.pkey === pk);
      if (f && Object.keys(f).every(k => k === 'pkey')) {
        const consumer = this.consumer(pk);
        if (consumer !== null) { consumer.in.splice(consumer.in.indexOf(pk), 1); if (!consumer.in.length) delete consumer.in; }
        this.#removeFood(pk);
      }
    }
    for (const f of this.body.foods) if ('holds' in f) { f.holds = f.holds.filter(k => !dead.has(k)); if (!f.holds.length) delete f.holds; }
    for (const s of steps) if ('loads' in s) { s.loads = Object.fromEntries(Object.entries(s.loads).filter(([k]) => !dead.has(k))); if (!Object.keys(s.loads).length) delete s.loads; }
  }

  removeAlloc(step, akey) {
    const s = this.step(step);
    s.equipment = (s.equipment || []).filter(a => a.akey !== akey);
    if (!s.equipment.length) delete s.equipment;
    for (const f of this.body.foods || []) if ((f.holds || []).includes(akey)) { f.holds.splice(f.holds.indexOf(akey), 1); if (!f.holds.length) delete f.holds; }
    for (const st of this.body.steps || []) {
      if (st.loads) { delete st.loads[akey]; if (!Object.keys(st.loads).length) delete st.loads; }
    }
  }

  /** Point an ingredient-bound food at a different ingredient reference. */
  retarget(pkey, ref) {
    const f = this.food(pkey);
    if (!('ingredient' in f)) throw new DraftError(`'${pkey}' is not bound to an ingredient`);
    f.ingredient = ref;
  }

  // ---- order
  /** Make `seq` contiguous (1..n) in the present order, for steps and for initial foods. */
  renumber() {
    const by = (a, b) => ((a.seq ?? 1e9) - (b.seq ?? 1e9)) || (a.pkey < b.pkey ? -1 : a.pkey > b.pkey ? 1 : 0);
    [...(this.body.steps || [])].sort(by).forEach((s, i) => { s.seq = i + 1; });
    [...(this.body.foods || [])].filter(f => this.producer(f.pkey) === null).sort(by).forEach((f, i) => { f.seq = i + 1; });
  }

  /** Move a step to position `to` (1-based) in the display order. */
  moveStep(step, to) {
    const by = (a, b) => ((a.seq ?? 1e9) - (b.seq ?? 1e9)) || (a.pkey < b.pkey ? -1 : a.pkey > b.pkey ? 1 : 0);
    const steps = [...this.body.steps].sort(by), s = this.step(step);
    steps.splice(steps.indexOf(s), 1);
    steps.splice(Math.max(0, Math.min(to - 1, steps.length)), 0, s);
    steps.forEach((st, i) => { st.seq = i + 1; });
  }

  // ---- menus
  addMember(recipe, scale = null) {
    const m = { mkey: this.newKey(), recipe };
    if (scale !== null) m.scale = scale;
    this.list('members').push(m);
    return m.mkey;
  }
  removeMember(mkey) {
    this.body.members = (this.body.members || []).filter(m => m.mkey !== mkey);
    if (!this.body.members.length) delete this.body.members;
    for (const s of this.body.steps || []) if ('in' in s) { s.in = s.in.filter(x => !x.startsWith(mkey + '.')); if (!s.in.length) delete s.in; }
  }
  /** Make a menu step consume a final food of a member recipe (`mkey.pkey`). */
  consumeMemberFood(step, mkey, pkey) {
    const s = this.step(step), ref = `${mkey}.${pkey}`;
    if ((this.body.steps || []).some(st => (st.in || []).includes(ref))) throw new DraftError(`${ref} is already consumed`);
    (s.in ||= []).push(ref);
  }
  /** Change a member's portions multiplier (`null` removes it: the default of 1). */
  setMember(mkey, scale) {
    const m = (this.body.members || []).find(x => x.mkey === mkey);
    if (!m) throw new DraftError(`no member '${mkey}'`);
    if (scale === null) delete m.scale; else m.scale = scale;
  }
  unconsumeMemberFood(step, mkey, pkey) {
    const s = this.step(step), ref = `${mkey}.${pkey}`;
    if (!(s.in || []).includes(ref)) throw new DraftError(`'${step}' does not consume ${ref}`);
    s.in.splice(s.in.indexOf(ref), 1);
    if (!s.in.length) delete s.in;
  }
}
