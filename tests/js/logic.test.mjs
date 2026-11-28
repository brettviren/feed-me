import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { execFileSync } from 'node:child_process';

import * as U from '../../src/feed_me/pwa/js/units.js';
import * as M from '../../src/feed_me/pwa/js/model.js';
import * as S from '../../src/feed_me/pwa/js/shopping.js';
import * as T from '../../src/feed_me/pwa/js/timeline.js';
import * as C from '../../src/feed_me/pwa/js/constraints.js';
import * as Q from '../../src/feed_me/pwa/js/search.js';
import * as O from '../../src/feed_me/pwa/js/sorting.js';
import { normServer, parseServerList, slug } from '../../src/feed_me/pwa/js/util.js';

// Load the real catalog through the Python loader so the tests use real data.
const cat = JSON.parse(execFileSync('uv', ['run', 'python', '-c',
  'import json;from feed_me import catalog;print(json.dumps(catalog.load()["entities"]))'], { maxBuffer: 1 << 26 }).toString());
const lookup = (id) => cat[id];
const recipe = (slug) => cat[`cat:recipe:${slug}`];

test('quantity formatting', () => {
  assert.equal(U.fmtNum(1.5), '1 ½');
  assert.equal(U.fmtNum(0.33), '⅓');
  assert.equal(U.fmtNum(2.02), '2');
  assert.equal(U.fmtQty(0.75, 'cup'), '¾ cup');
  assert.equal(U.fmtQty(3, 'clove'), '3 cloves');
  assert.equal(U.fmtQty(2, 'each'), '2');
  assert.equal(U.fmtQty(600, 'ml', 'us'), '2 ½ cups');
  assert.equal(U.fmtQty(1.4, 'kg', 'us'), '3 ⅛ lb');
  assert.equal(U.fmtQty(250, 'g', 'metric'), '250 g');
  assert.equal(U.fmtQty(1.5, 'l', 'metric'), '1.5 l');
});

test('ingredient line parsing', () => {
  assert.deepEqual(U.parseIngredientLine('1 1/2 cups all-purpose flour, sifted'), { name: 'all-purpose flour', qty: 1.5, unit: 'cup', note: 'sifted' });
  assert.deepEqual(U.parseIngredientLine('2 eggs'), { name: 'eggs', qty: 2, unit: 'each', note: '' });
  assert.equal(U.parseIngredientLine('¼ tsp salt').qty, 0.25);
  assert.equal(U.parseIngredientLine('salt to taste').qty, null);
  assert.equal(U.parseIngredientLine('1 cup milk (whole), warmed').note, 'whole, warmed');
});

test('conversion to grams uses ingredient-specific data', () => {
  assert.equal(Math.round(U.toGrams(lookup('cat:ingredient:flour'), 1, 'cup')), 125);
  assert.equal(Math.round(U.toGrams(lookup('cat:ingredient:onion'), 2, 'each')), 220);
  assert.equal(Math.round(U.toGrams(lookup('cat:ingredient:olive-oil'), 1, 'tbsp')), 14);
  assert.equal(U.toGrams(lookup('cat:ingredient:pork-loin'), 1, 'each'), null); // no per-piece weight known
  assert.ok(U.toGrams(lookup('cat:ingredient:salt'), 1, 'pinch') < 1);
});

test('diet is derived from ingredients', () => {
  assert.equal(M.dietOf(recipe('miso-soup'), lookup), 'vegan');
  assert.equal(M.dietOf(recipe('apple-crisp'), lookup), 'vegetarian');
  assert.equal(M.dietOf(recipe('salmon-teriyaki'), lookup), 'pescatarian');
  assert.equal(M.dietOf(recipe('beef-chili'), lookup), 'beef');
  assert.deepEqual(M.dietsApplicable(recipe('oyakodon'), lookup), ['chicken', 'pork', 'beef']);
  // every catalog recipe's stored diet agrees with the derivation
  for (const e of Object.values(cat)) if (e.type === 'recipe') assert.equal(M.dietOf(e, lookup), e.diet, e.id);
});

test('nutrition is plausible and scales with portions', () => {
  const r = recipe('beef-chili');
  const n = M.nutritionOf(r, lookup);
  assert.ok(n.coverage > 0.9, `coverage ${n.coverage}`);
  assert.ok(n.per.kcal > 250 && n.per.kcal < 700, `kcal ${n.per.kcal}`);
  const n2 = M.nutritionOf(r, lookup, r.portions * 2);
  assert.ok(Math.abs(n2.per.kcal - n.per.kcal) < 1e-6, 'per-portion is invariant');
  assert.ok(Math.abs(n2.total.kcal - 2 * n.total.kcal) < 1e-6);
  for (const e of Object.values(cat)) {
    if (e.type !== 'recipe') continue;
    const k = M.nutritionOf(e, lookup).per.kcal;
    assert.ok(k > 20 && k < 1500, `${e.id} kcal/portion ${Math.round(k)}`);
  }
});

test('every catalog ingredient line converts to grams', () => {
  const bad = [];
  for (const e of Object.values(cat)) {
    if (e.type !== 'recipe') continue;
    for (const l of e.ingredients) {
      if (!l.ref) continue; // free text, eg "ground flaxseed": nothing to convert
      const ing = lookup(l.ref);
      if (!ing.free && U.toGrams(ing, l.qty, l.unit) == null) bad.push(`${e.id}: ${l.qty} ${l.unit} ${l.ref}`);
    }
  }
  assert.deepEqual(bad, []);
});

test('shopping list aggregates across recipes and scales', () => {
  const plan = S.expandPlan(['cat:recipe:chana-masala', 'cat:recipe:aloo-gobi'], lookup, 1);
  const items = S.buildItems(plan, { lookup, equipmentOwned: [] });
  const onion = items.find((i) => i.ref === 'cat:ingredient:onion');
  assert.equal(onion.unit, 'each');
  assert.equal(onion.qty, 3); // 2 + 1
  assert.equal(onion.uses.length, 2);
  const doubled = S.buildItems(S.expandPlan(['cat:recipe:chana-masala'], lookup, 2), { lookup, equipmentOwned: [] });
  assert.equal(doubled.find((i) => i.ref === 'cat:ingredient:onion').qty, 4);
  assert.equal(doubled.find((i) => i.ref === 'cat:ingredient:chickpeas').qty, 4); // 2 cans x 2
  assert.equal(doubled.find((i) => i.ref === 'cat:ingredient:chickpeas').unit, 'can');
  assert.ok(!items.some((i) => i.ref === 'cat:ingredient:water'), 'free ingredients are skipped');
  const salt = items.find((i) => i.ref === 'cat:ingredient:salt');
  assert.equal(salt.aisle, 'staples');
});

test('shopping list groups in store order and lists missing equipment only', () => {
  const plan = S.expandPlan(['cat:meal:fusion-thanksgiving'], lookup, 1);
  assert.ok(plan.length >= 8);
  const items = S.buildItems(plan, { lookup, equipmentOwned: ['cat:equipment:oven', 'cat:equipment:sheet-pan'] });
  const groups = S.groupByAisle(items);
  const order = groups.map((g) => g[0]);
  assert.ok(order.indexOf('produce') < order.indexOf('dairy'));
  assert.ok(order.indexOf('dairy') < order.indexOf('spices'));
  assert.equal(order.at(-1), 'staples');
  const eq = items.filter((i) => i.kind === 'equipment').map((i) => i.ref);
  assert.ok(!eq.includes('cat:equipment:oven') && eq.includes('cat:equipment:saucepan'));
});

test('sets can contain sets and multiplier applies', () => {
  const wk = S.expandPlan(['cat:batch:workweek-indian-lunches'], lookup, 2);
  assert.equal(wk.length, 4);
  assert.equal(wk[0].portions, recipe('chana-masala').portions * 2);
});

const D = (s) => new Date(s);

test('timeline: finish-by puts every recipe end at or before mealtime, respecting dependencies', () => {
  const plan = ['miso-soup', 'salmon-teriyaki', 'sweet-potato-gohan'].map((s) => ({ recipe: recipe(s), portions: 2 }));
  const mealAt = D('2026-11-26T17:00:00');
  const tl = T.buildTimeline({ plan, mode: 'finish', at: mealAt, cooks: 2, prepAhead: false, now: D('2026-11-20T00:00:00') });
  const byKey = new Map(tl.tasks.map((t) => [t.id, t]));
  assert.ok(tl.tasks.length > 8);
  for (const t of tl.tasks) {
    assert.ok(D(t.end) <= mealAt, `${t.id} ends after the meal`);
    for (const d of t.deps) assert.ok(D(byKey.get(d).end) <= D(t.start), `${t.id} starts before dep ${d} ends`);
  }
  // all recipes finish at the same moment (as late as possible)
  assert.ok(tl.tasks.some((t) => +D(t.end) === +mealAt));
});

test('timeline: cook capacity is respected', () => {
  const plan = ['miso-soup', 'spinach-ohitashi', 'kabocha-nimono', 'edamame'].map((s) => ({ recipe: recipe(s), portions: 2 }));
  for (const cooks of [1, 2]) {
    const tl = T.buildTimeline({ plan, mode: 'finish', at: D('2026-11-26T17:00:00'), cooks, prepAhead: false, now: D('2026-11-20') });
    const ivs = tl.tasks.filter((t) => t.active > 0).map((t) => [+D(t.start), +D(t.start) + t.active * 60000]);
    for (const [s] of ivs) {
      const load = ivs.filter(([a, b]) => a <= s && s < b).length;
      assert.ok(load <= cooks, `${load} concurrent with ${cooks} cooks`);
    }
  }
  const one = T.buildTimeline({ plan, mode: 'finish', at: D('2026-11-26T17:00:00'), cooks: 1, prepAhead: false, now: D('2026-11-20') });
  const two = T.buildTimeline({ plan, mode: 'finish', at: D('2026-11-26T17:00:00'), cooks: 2, prepAhead: false, now: D('2026-11-20') });
  assert.ok(one.dayMinutes >= two.dayMinutes, 'two cooks are never slower');
});

test('timeline: the oven holds two things only at one temperature', () => {
  const plan = ['stuffed-acorn-squash', 'maple-roasted-brussels', 'miso-roasted-sweet-potatoes', 'apple-crisp'].map((s) => ({ recipe: recipe(s), portions: 2 }));
  const tl = T.buildTimeline({ plan, mode: 'finish', at: D('2026-11-26T17:00:00'), cooks: 2, prepAhead: false, now: D('2026-11-20') });
  const oven = tl.tasks.filter((t) => t.eq.includes('oven'));
  assert.ok(oven.length >= 6);
  for (const a of oven) {
    const s = +D(a.start);
    const now = oven.filter((b) => +D(b.start) <= s && s < +D(b.end));
    assert.ok(now.filter((b) => (b.load?.oven ?? 1) > 0).length <= 2, `more than two things in the oven at ${a.start}`);
    for (const b of now) if (b.group !== a.group) assert.ok(T.envCompatible(a.env.oven, b.env.oven), `${a.id} and ${b.id} at different temperatures`);
  }
  // with a one-pan oven nothing overlaps across recipes
  const small = T.buildTimeline({ plan, mode: 'finish', at: D('2026-11-26T17:00:00'), cooks: 2, prepAhead: false, now: D('2026-11-20'),
    resources: { ...T.DEFAULT_RESOURCES, oven: { count: 1, capacity: 1, env: ['temp_c'] } } });
  assert.ok(small.dayMinutes >= tl.dayMinutes);
});

test('timeline: temperatures, claims and units', () => {
  assert.equal(T.guessTempC('Heat the oven to 200 C / 400 F.'), 200);
  assert.equal(T.guessTempC('Bake at 350°F until golden'), 175);
  assert.equal(T.guessTempC('Simmer 10 minutes'), null);
  assert.ok(T.envCompatible({ temp_c: 200 }, { temp_c: 190 }) && !T.envCompatible({ temp_c: 200 }, { temp_c: 160 }) && !T.envCompatible(null, { temp_c: 200 }));
  const step = (id, active, wait, after, equipment, extra = {}) => ({ id, text: id, active, wait, after, equipment: equipment.map((e) => `cat:equipment:${e}`), ...extra });
  const hot = { id: 'r:hot', name: 'Hot', portions: 2, steps: [
    step('s1', 1, 12, [], ['oven'], { env: { oven: { temp_c: 220 } }, load: { oven: 0 } }),
    step('s2', 5, 0, [], ['sheet-pan']),
    step('s3', 1, 20, ['s1', 's2'], ['oven', 'sheet-pan']),
  ] };
  const cool = { id: 'r:cool', name: 'Cool', portions: 2, steps: [step('s1', 1, 12, [], ['oven'], { env: { oven: { temp_c: 160 } }, load: { oven: 0 } }), step('s2', 2, 25, ['s1'], ['oven'])] };
  const tl = T.buildTimeline({ plan: [{ recipe: hot, portions: 2 }, { recipe: cool, portions: 2 }], at: D('2026-11-26T17:00:00'), cooks: 1, prepAhead: false, now: D('2026-11-20') });
  const by = Object.fromEntries(tl.tasks.map((t) => [t.id, t]));
  assert.deepEqual(by['r:cool:s2'].env.oven, { temp_c: 160 }, 'the bake takes its preheat temperature');
  // the 160 C and 220 C oven sessions (preheat through bake) never overlap
  const span = (a, b) => [+D(by[a].start), +D(by[b].end)];
  const [h0, h1] = span('r:hot:s1', 'r:hot:s3'), [c0, c1] = span('r:cool:s1', 'r:cool:s2');
  assert.ok(h1 <= c0 || c1 <= h0, 'different temperatures overlap in the oven');
  // the sheet pan is one unit, held from lining to baking
  assert.equal(by['r:hot:s2'].units['sheet-pan'], by['r:hot:s3'].units['sheet-pan']);
  const claims = T.claimsOf(tl.tasks, T.DEFAULT_RESOURCES);
  assert.ok(claims.some((c) => c.eq === 'oven' && c.tasks.length === 2 && c.env.temp_c === 220));
  // explanations: the one done first finishes early or the later one is held back because of the oven
  const notes = tl.tasks.map((t) => T.explainTask(tl, t)).filter((x) => x.blockers.length || x.earlyBlockers.length);
  assert.ok(notes.length && notes.every((x) => [...x.blockers, ...x.earlyBlockers].every((b) => b.eq === 'oven' && b.why === 'env')));
});

test('timeline: a result that must be used at once is not left waiting', () => {
  const st = (id, active, wait, after, eq, extra = {}) => ({ id, text: id, active, wait, after, equipment: eq.map((e) => `cat:equipment:${e}`), ...extra });
  const a = { id: 'r:a', name: 'A', portions: 2, steps: [st('s1', 5, 0, [], ['skillet']), st('s2', 2, 0, ['s1'], [], { start_within: { s1: 0 } }), st('s3', 20, 0, [], []), st('s4', 2, 0, ['s2', 's3'], [])] };
  const b = { id: 'r:b', name: 'B', portions: 2, steps: [st('s1', 10, 0, [], ['skillet']), st('s2', 5, 0, ['s1'], [])] };
  const tl = T.buildTimeline({ plan: [{ recipe: a, portions: 2 }, { recipe: b, portions: 2 }], at: D('2026-11-26T17:00:00'), cooks: 1, prepAhead: false, now: D('2026-11-20') });
  const by = Object.fromEntries(tl.tasks.map((t) => [t.id, t]));
  assert.equal(by['r:a:s2'].start, by['r:a:s1'].end);
  assert.deepEqual(T.solverTask(by['r:a:s2']).start_within, { 'r:a:s1': 0 });
});

test('timeline: a solver result is used as given', async () => {
  const plan = [{ recipe: recipe('miso-soup'), portions: 2 }];
  let sent;
  const tl = await T.buildTimelineWith({ plan, mode: 'finish', at: D('2026-11-26T17:00:00'), prepAhead: false, now: D('2026-11-20') }, async (tasks, cooks) => {
    sent = tasks;
    let t = 0;
    return { makespan: tasks.reduce((a, x) => a + x.active + x.wait, 0), tasks: Object.fromEntries(tasks.map((x) => { const s = t; t += x.active + x.wait; return [x.id, { start: s, end: t, cook: 0, units: {} }]; })) };
  });
  assert.equal(tl.solver, 'cp-sat');
  assert.ok(sent.every((x) => 'env' in x && 'load' in x && 'group' in x));
  assert.equal(+D(tl.tasks.at(-1).end), +D('2026-11-26T17:00:00'));
  const failed = await T.buildTimelineWith({ plan, mode: 'finish', at: D('2026-11-26T17:00:00'), prepAhead: false, now: D('2026-11-20') }, async () => { throw new Error('offline'); });
  assert.equal(failed.solver, 'local');
});

test('timeline: default resources match the catalog equipment', () => {
  const fromCat = T.resourcesFrom(Object.values(cat).filter((e) => e.type === 'equipment'));
  for (const [k, r] of Object.entries(fromCat)) assert.deepEqual({ env: [], ...T.DEFAULT_RESOURCES[k] }, r, k);
  assert.equal(Object.keys(fromCat).length, Object.keys(T.DEFAULT_RESOURCES).length);
  assert.deepEqual(T.resourcesFrom(Object.values(cat).filter((e) => e.type === 'equipment'), { oven: { capacity: 4 } }).oven, { count: 1, capacity: 4, env: ['temp_c'] });
});

test('timeline: start mode anchors the first task at the start time', () => {
  const plan = [{ recipe: recipe('miso-soup'), portions: 2 }];
  const at = D('2026-11-26T09:00:00');
  const tl = T.buildTimeline({ plan, mode: 'start', at, prepAhead: false, now: D('2026-11-20') });
  assert.equal(+D(tl.tasks[0].start), +at);
  assert.equal(+D(tl.mealAt), +at + tl.dayMinutes * 60000);
});

test('timeline: ahead-flagged work moves to the evening before and a reheat task appears', () => {
  const plan = ['mushroom-sage-stuffing', 'cranberry-sauce', 'spinach-ohitashi'].map((s) => ({ recipe: recipe(s), portions: 2 }));
  const mealAt = D('2026-11-26T17:00:00');
  const tl = T.buildTimeline({ plan, mode: 'finish', at: mealAt, cooks: 2, prepAhead: true, prepEvening: '19:00', now: D('2026-11-20') });
  const pre = tl.tasks.filter((t) => t.phase === 'pre');
  assert.ok(pre.length >= 3);
  for (const t of pre) assert.ok(D(t.end) <= D('2026-11-25T19:00:00'), `${t.id} should be done by the prep evening`);
  // cranberry sauce is entirely make-ahead, so day-of has just a reheat/serve task for it
  const cran = tl.tasks.filter((t) => t.recipe === 'cat:recipe:cranberry-sauce');
  assert.ok(cran.filter((t) => t.phase === 'day').every((t) => t.reheat));
  // the stuffing's bake stays day-of
  assert.ok(tl.tasks.some((t) => t.id === 'cat:recipe:mushroom-sage-stuffing:s5' && t.phase === 'day'));
  // with prepAhead off everything is day-of
  const flat = T.buildTimeline({ plan, mode: 'finish', at: mealAt, cooks: 2, prepAhead: false, now: D('2026-11-20') });
  assert.ok(flat.tasks.every((t) => t.phase === 'day'));
  assert.ok(flat.dayMinutes > tl.dayMinutes);
});

test('timeline: pre-prep is skipped when the evening-before is already past', () => {
  const plan = [{ recipe: recipe('cranberry-sauce'), portions: 2 }];
  const tl = T.buildTimeline({ plan, mode: 'finish', at: D('2026-11-26T17:00:00'), prepAhead: true, now: D('2026-11-26T08:00:00') });
  assert.ok(tl.tasks.every((t) => t.phase === 'day'));
});

test('timeline: learned durations replace estimates', () => {
  const r = recipe('edamame');
  const inst = [{ kind: 'prep', checks: { 'cat:recipe:edamame:s1': { started: '2026-11-26T10:00:00Z', done: '2026-11-26T10:20:00Z' } } }];
  const learn = T.learnDurations(inst);
  assert.equal(learn(r.id, 's1'), 20);
  const base = T.buildTimeline({ plan: [{ recipe: r, portions: 4 }], at: D('2026-11-26T17:00:00'), prepAhead: false, now: D('2026-11-20') });
  const adj = T.buildTimeline({ plan: [{ recipe: r, portions: 4 }], at: D('2026-11-26T17:00:00'), prepAhead: false, adjust: learn, now: D('2026-11-20') });
  assert.ok(adj.dayMinutes > base.dayMinutes);
  assert.equal(adj.tasks.find((t) => t.step === 's1').active + adj.tasks.find((t) => t.step === 's1').wait, 20);
});

const ctxFor = (extra = {}) => ({ lookup, haveRefs: new Set(), equipOwned: new Set(), ratings: [], instances: [], now: Date.now(), ...extra });
const recipes = Object.values(cat).filter((e) => e.type === 'recipe');

test('clauses filter recipes', () => {
  const ctx = ctxFor();
  const vegan = C.filterRecipes([{ field: 'diet', op: 'lte', value: 'vegan' }], recipes, ctx);
  assert.ok(vegan.length > 10 && vegan.every((r) => r.diet === 'vegan'));
  const quick = C.filterRecipes([{ field: 'time_total', op: 'lte', value: 20 }], recipes, ctx);
  assert.ok(quick.length && quick.every((r) => M.recipeTimes(r).span <= 20));
  const noNuts = C.filterRecipes([{ field: 'allergen', op: 'hasnot', value: 'nuts' }], recipes, ctx);
  assert.ok(!noNuts.some((r) => r.id === 'cat:recipe:spiced-roasted-nuts'));
  const owned = new Set(['saucepan', 'stovetop', 'chef-knife', 'cutting-board', 'whisk', 'mixing-bowl', 'colander'].map((e) => `cat:equipment:${e}`));
  const can = C.filterRecipes([{ field: 'equipment', op: 'owned' }], recipes, ctxFor({ equipOwned: owned }));
  assert.ok(can.some((r) => r.id === 'cat:recipe:miso-soup') && !can.some((r) => r.id === 'cat:recipe:apple-crisp'));
  const onHand = C.metricsOf(recipe('miso-soup'), ctxFor({ haveRefs: new Set(['cat:ingredient:miso', 'cat:ingredient:tofu-firm']) }));
  assert.ok(onHand.on_hand > 0.3);
});

test('recently prepared recipes are filtered by days_since', () => {
  const inst = [{ kind: 'prep', finished: new Date(Date.now() - 2 * 86400000).toISOString(), recipes: ['cat:recipe:miso-soup'] }];
  const got = C.filterRecipes([{ field: 'days_since', op: 'gte', value: 14 }], recipes, ctxFor({ instances: inst }));
  assert.ok(!got.some((r) => r.id === 'cat:recipe:miso-soup') && got.length === recipes.length - 1);
});

test('nutrition constraints work per portion, absolute or as a percent of the daily value', () => {
  const ctx = ctxFor();
  const chol = (r) => M.nutritionOf(r, lookup, r.portions).per.chol;
  // "zero cholesterol": nothing animal-derived survives, and what does is truly free of it
  const none = C.filterRecipes([{ field: 'n_chol', op: 'lte', value: 0 }], recipes, ctx);
  assert.ok(none.length > 5 && none.length < recipes.length);
  for (const r of none) assert.ok(chol(r) <= 0, r.id);
  assert.ok(none.every((r) => r.diet !== 'beef' && r.diet !== 'pork'));
  // %DV is the absolute amount over the daily value (300 mg for cholesterol)
  const m = C.metricsOf(recipe('beef-chili'), ctx);
  assert.ok(m.n_chol > 0);
  assert.ok(Math.abs(m.dv_chol - (m.n_chol / 300) * 100) < 1e-9);
  const lowDv = C.filterRecipes([{ field: 'dv_chol', op: 'lte', value: 10 }], recipes, ctx);
  assert.ok(lowDv.length >= none.length && lowDv.every((r) => chol(r) / 300 * 100 <= 10 + 1e-9));
  assert.ok(!lowDv.some((r) => r.id === 'cat:recipe:beef-chili') || m.dv_chol <= 10);
  // the other direction, and calories as a percent of the daily value
  const rich = C.filterRecipes([{ field: 'n_protein', op: 'gte', value: 25 }], recipes, ctx);
  assert.ok(rich.length && rich.every((r) => M.nutritionOf(r, lookup, r.portions).per.protein >= 25 || M.nutritionOf(r, lookup, r.portions).coverage <= 0.5));
  assert.ok(Math.abs(C.metricsOf(recipe('beef-chili'), ctx).dv_kcal - (C.metricsOf(recipe('beef-chili'), ctx).kcal / 2000) * 100) < 1e-9);
  // every nutrient is offered, in both forms, and only calories skip the absolute form (they have `kcal`)
  for (const [k] of M.NUTRIENTS) assert.ok(C.FIELDS[`dv_${k}`], k);
  for (const [k] of M.NUTRIENTS.filter(([k]) => k !== 'kcal')) assert.ok(C.FIELDS[`n_${k}`], k);
});

test('recipe cost is estimated from the ingredient prices you give', () => {
  const r = recipe('miso-soup');
  assert.equal(C.metricsOf(r, ctxFor()).cost, null); // no prices: unknown, so it never fails a constraint
  assert.equal(C.evalClause({ field: 'cost', op: 'lte', value: 1 }, C.metricsOf(r, ctxFor())), true);
  const prices = Object.fromEntries(Object.keys(cat).filter((k) => k.startsWith('cat:ingredient:')).map((k) => [k, 10])); // 10 per kg
  const c = M.costOf(r, lookup, prices);
  assert.ok(c.coverage > 0.5 && c.per > 0);
  const doubled = M.costOf(r, lookup, Object.fromEntries(Object.entries(prices).map(([k, v]) => [k, v * 2])));
  assert.ok(Math.abs(doubled.per - 2 * c.per) < 1e-9);
  const m = C.metricsOf(r, ctxFor({ prices }));
  assert.ok(Math.abs(m.cost - c.per) < 1e-9);
  assert.equal(C.evalClause({ field: 'cost', op: 'lte', value: c.per / 2 }, m), false);
});

test('recipe listings sort by any measure and every sort reverses', () => {
  const day = 86400000;
  const finished = (id, ago) => ({ kind: 'prep', finished: new Date(Date.now() - ago * day).toISOString(), recipes: [id] });
  const [a, b, c, d] = ['miso-soup', 'edamame', 'apple-crisp', 'beef-chili'].map(recipe);
  const instances = [finished(a.id, 3), finished(a.id, 9), finished(a.id, 20), finished(b.id, 1), finished(c.id, 40)];
  const ratings = [{ target: a.id, owner: 'x', scores: { enjoyment: 2 } }, { target: b.id, owner: 'x', scores: { enjoyment: 5 } }, { target: c.id, owner: 'x', scores: { enjoyment: 4 } }];
  const ctx = ctxFor({ instances, ratings });
  const order = (key, opts = {}) => O.sortRecipes([a, b, c, d], key, { ctx, ...opts }).map((x) => x.r.id);
  const ids = (...rs) => rs.map((r) => r.id);

  // time since last made: longest ago (and never) first by default; never-made has no date
  assert.deepEqual(order('days_since'), ids(d, c, a, b));
  assert.deepEqual(order('days_since', { reverse: true }), ids(b, a, c, d));
  // times made: most first
  assert.equal(order('times_made')[0], a.id);
  assert.equal(order('times_made', { reverse: true })[0], d.id);
  // rating: best first, and unrated recipes stay last even when reversed
  assert.deepEqual(order('rating').slice(0, 3), ids(b, c, a));
  assert.deepEqual(order('rating', { reverse: true }).slice(0, 3), ids(a, c, b));
  assert.equal(order('rating')[3], d.id);
  assert.equal(order('rating', { reverse: true })[3], d.id);
  // calories and a nutrient: low to high, then reversed
  const kcal = (r) => C.metricsOf(r, ctx).kcal;
  const asc = order('kcal');
  assert.deepEqual(asc.map((i) => kcal(cat[i])), [...asc.map((i) => kcal(cat[i]))].sort((x, y) => x - y));
  assert.deepEqual(order('kcal', { reverse: true }), [...asc].reverse());
  const chol = order('n_chol');
  assert.equal(chol[chol.length - 1], d.id); // chili has by far the most cholesterol
  assert.equal(order('n_chol', { reverse: true })[0], d.id);
  // cost: needs prices, and recipes without a known cost go last
  const prices = { 'cat:ingredient:miso': 20 };
  const priced = O.sortRecipes([a, b, c, d], 'cost', { ctx: ctxFor({ prices: Object.fromEntries(Object.keys(cat).filter((k) => k.startsWith('cat:ingredient:')).map((k) => [k, k === 'cat:ingredient:miso' ? 20 : 5])) }) });
  assert.ok(priced[0].note.includes('per portion'));
  assert.equal(O.sortRecipes([a, b], 'cost', { ctx: ctxFor({ prices }) })[0].note, '');
  // name, notes for the card, and unknown keys leave the order alone
  assert.deepEqual(order('name'), ids(c, b, d, a).sort((x, y) => cat[x].name.localeCompare(cat[y].name)));
  assert.match(O.sortRecipes([a], 'days_since', { ctx })[0].note, /made 3 days ago/);
  assert.equal(O.sortRecipes([d], 'days_since', { ctx })[0].note, 'never made');
  assert.deepEqual(order('nonsense'), ids(a, b, c, d));
  // every offered key sorts without error
  for (const key of Object.keys(O.SORTS)) assert.equal(order(key).length, 4, key);
});

test('recipes sort by when they were added, newest first, and older or built-in ones are placed sensibly', () => {
  const day = 86400000;
  const ago = (n) => new Date(Date.now() - n * day).toISOString();
  const mk = (id, extra) => ({ id, type: 'recipe', name: id, ingredients: [], steps: [], tags: [], ...extra });
  const fresh = mk('fresh', { created: ago(1), updated: ago(0) });
  const old = mk('old', { created: ago(30), updated: ago(0) }); // edited recently, but added long ago
  const legacy = mk('legacy', { updated: ago(10) }); // no created: falls back to the last edit
  const builtIn = mk('builtin', { catalog: true, updated: '2026-01-01T00:00:00.000Z' }); // copied in before we recorded it
  const copied = mk('copied', { catalog: true, created: ago(5), updated: '2026-01-01T00:00:00.000Z' });
  const ctx = ctxFor();
  const order = (opts) => O.sortRecipes([old, builtIn, fresh, legacy, copied], 'added', { ctx, ...opts });
  assert.deepEqual(order().map((x) => x.r.id), ['fresh', 'copied', 'legacy', 'old', 'builtin']);
  assert.deepEqual(order({ reverse: true }).map((x) => x.r.id), ['old', 'legacy', 'copied', 'fresh', 'builtin']); // unknown stays last
  assert.equal(order()[0].note, 'added 1 day ago');
  assert.equal(O.sortRecipes([mk('x', { created: ago(0) })], 'added', { ctx })[0].note, 'added today');
  assert.equal(order()[4].note, '');
  assert.equal(O.addedOf(builtIn), null);
  assert.equal(O.SORTS.added.label, 'Time added');
});

test('slugs are washed like the server does', () => {
  assert.equal(slug('Miso-glazed Eggplant (easy!)'), 'miso-glazed-eggplant-easy');
  assert.equal(slug('Crème brûlée'), 'creme-brulee');
  assert.equal(slug('  --  '), '');
  assert.equal(slug('x'.repeat(100)).length, 60);
  assert.equal(slug(`${'x'.repeat(59)} y`), 'x'.repeat(59)); // no trailing hyphen after cutting
});

test('solver fills slots with distinct recipes that satisfy the constraints', () => {
  const constraint = {
    clauses: [{ field: 'diet', op: 'lte', value: 'vegetarian' }, { field: 'ethnicity', op: 'in', value: ['japanese', 'american', 'indian', 'mediterranean'] },
      { field: 'ingredient', op: 'hasnot', value: 'tofurkey' }],
    slots: [{ course: 'snack', count: 2 }, { course: 'main', count: 1 }, { course: 'dessert', count: 2 }],
  };
  const res = C.solve(constraint, recipes, ctxFor(), { n: 4, seed: 7 });
  assert.ok(res.suggestions.length >= 3);
  const byId = new Map(recipes.map((r) => [r.id, r]));
  for (const s of res.suggestions) {
    assert.equal(s.ids.length, 5);
    assert.equal(new Set(s.ids).size, 5);
    const courses = s.ids.map((i) => byId.get(i).course).sort();
    assert.deepEqual(courses, ['dessert', 'dessert', 'main', 'snack', 'snack']);
    assert.ok(s.ids.every((i) => SPEC(byId.get(i).diet) <= 1));
  }
  // deterministic for a seed
  assert.deepEqual(C.solve(constraint, recipes, ctxFor(), { n: 4, seed: 7 }).suggestions.map((s) => s.ids), res.suggestions.map((s) => s.ids));
  // impossible constraints are reported rather than returning nonsense
  const none = C.solve({ clauses: [{ field: 'time_total', op: 'lte', value: 1 }], slots: [{ course: 'main', count: 1 }] }, recipes, ctxFor());
  assert.equal(none.suggestions.length, 0);
  assert.equal(none.missing.length, 1);
});
const SPEC = (d) => M.SPECTRUM.indexOf(d);

test('ratings prefer highly rated recipes', () => {
  const ratings = [{ target: 'cat:recipe:edamame', owner: 'a', scores: { enjoyment: 5 } }, { target: 'cat:recipe:edamame', owner: 'b', scores: { enjoyment: 3 } }];
  const s = M.ratingSummary(ratings, 'cat:recipe:edamame');
  assert.equal(s.dims.enjoyment, 4);
  assert.equal(s.n, 2);
});

test('search: words, facets and ranking', () => {
  const ctx = ctxFor({ tagName: () => '' });
  const names = (q) => Q.search(recipes, q, ctx).map((r) => r.id.replace('cat:recipe:', ''));
  assert.ok(names('miso').slice(0, 3).includes('miso-soup'));
  assert.ok(names('miso').includes('miso-roasted-sweet-potatoes'));
  assert.ok(names('chickpea').includes('chana-masala') && names('chickpea').includes('hummus'));
  assert.ok(names('chickpea diet:vegan eth:indian').every((n) => ['chana-masala'].includes(n)));
  assert.ok(names('course:dessert').length >= 5);
  assert.ok(names('time:<=15 course:snack').includes('guacamole'));
  assert.ok(!names('has:chicken diet:chicken').includes('hummus'));
  assert.deepEqual(names('zzzznotfound'), []);
  assert.ok(!names('curry no:potato').includes('aloo-gobi'));
});

test('catalog data sanity', () => {
  const files = readdirSync('src/feed_me/catalog/recipes');
  assert.ok(files.length >= 40);
  for (const r of recipes) {
    assert.ok(r.steps.length >= 1 && r.ingredients.length >= 1, r.id);
    for (const s of r.steps) {
      for (const a of s.after) assert.ok(r.steps.some((x) => x.id === a), `${r.id} ${s.id} after ${a}`);
    }
  }
});

import * as A from '../../src/feed_me/pwa/js/art.js';

const expandSet = (s) => s.members.map(lookup).filter((r) => r?.type === 'recipe');
const balanced = (svg) => {
  const stack = [];
  for (const m of svg.matchAll(/<(\/?)([a-zA-Z]+)([^>]*?)(\/?)>/g)) {
    const [, close, name, , self] = m;
    if (self) continue;
    if (close) { if (stack.pop() !== name) return false; } else stack.push(name);
  }
  return stack.length === 0;
};

test('every catalog ingredient, equipment, recipe and set has a clean, distinct SVG drawing', () => {
  const seen = new Map();
  for (const e of Object.values(cat)) {
    if (!['ingredient', 'equipment', 'recipe', 'meal', 'batch'].includes(e.type)) continue;
    const svg = A.drawing(e, lookup, { expand: expandSet });
    assert.ok(svg.startsWith('<svg') && svg.endsWith('</svg>'), e.id);
    assert.ok(balanced(svg), `${e.id} has unbalanced markup`);
    assert.ok(!/undefined|NaN|null/.test(svg), `${e.id}: ${svg.match(/.{20}(undefined|NaN|null).{20}/)?.[0]}`);
    assert.ok(svg.length > 250, `${e.id} drawing is suspiciously small`);
    if (e.type === 'ingredient' || e.type === 'recipe') {
      const key = svg.replace(/aria-label="[^"]*"/, '');
      assert.ok(!seen.has(key), `${e.id} looks identical to ${seen.get(key)}`);
      seen.set(key, e.id);
    }
  }
});

test('drawings are built from specs, with a sensible guess when there is none', () => {
  const r = { type: 'recipe', name: 'Mystery stew', course: 'main', ingredients: [{ ref: 'cat:ingredient:potato', qty: 500, unit: 'g' }, { ref: 'cat:ingredient:carrot', qty: 2, unit: 'each' }, { ref: 'cat:ingredient:salt', qty: 1, unit: 'tsp' }], steps: [] };
  const art = A.recipeArt(r, lookup);
  assert.equal(art.vessel, 'bowl'); // "stew"
  assert.deepEqual(art.items.slice(0, 2), ['cat:ingredient:potato', 'cat:ingredient:carrot']);
  assert.ok(!art.items.includes('cat:ingredient:salt'), 'staples are not pictured');
  assert.equal(A.recipeArt({ name: 'X', course: 'soup', ingredients: [] }, lookup).vessel, 'soup');
  assert.equal(A.recipeArt({ name: 'Garlic dip', course: 'snack', ingredients: [] }, lookup).vessel, 'dip');
  assert.ok(balanced(A.drawing(r, lookup)));
  // a free-text ingredient with no catalog entry still draws something
  assert.ok(balanced(A.drawing({ type: 'ingredient', name: 'dragonfruit', aisle: 'produce' }, lookup)));
});

test('a set is drawn from its recipes and caps at nine', () => {
  const all = Object.values(cat).filter((e) => e.type === 'recipe');
  const one = A.setInner(all.slice(0, 1), lookup);
  const nine = A.setInner(all.slice(0, 9), lookup);
  const twelve = A.setInner(all.slice(0, 12), lookup);
  assert.ok(nine.length > one.length * 3);
  const placed = (svg) => (svg.match(/<g transform="translate\([\d.]+ [\d.]+\) scale\(0\.3\) translate\(-32 -32\)">/g) || []).length;
  assert.equal(placed(nine), 9);
  assert.equal(placed(twelve), 9);
  assert.ok(balanced(A.svgWrap(nine)));
  assert.notEqual(A.setInner(all.slice(0, 3), lookup), A.setInner(all.slice(3, 6), lookup));
  assert.ok(balanced(A.svgWrap(A.setInner([], lookup))));
});

test('art specs from other people cannot inject markup', () => {
  const evil = { type: 'ingredient', name: 'x" onload="alert(1)', art: { k: 'ball', c: '"/><script>alert(1)</script>', c2: 'red" onclick="x', rx: 'bad', stem: 1 } };
  const svg = A.drawing(evil, lookup).replace(/aria-label="[^"]*"/, '');
  assert.ok(!/NaN/.test(svg));
  assert.ok(!/script|onload|onclick|alert/.test(svg), svg.slice(0, 300));
  const evilRecipe = { type: 'recipe', name: 'y', art: { vessel: 'bowl', fill: 'javascript:alert(1)', items: ['"><script>'] } };
  assert.ok(!/script|javascript/.test(A.drawing(evilRecipe, lookup).replace(/aria-label="[^"]*"/, '')));
  assert.deepEqual(A.sanitizeSpec({ k: 'ball', c: '#abc', t: 'Bad Value!', n: 3, o: { x: 1 } }), { k: 'ball', c: '#abc', n: 3 });
});

test('an item can be drawn by an SVG of its own, which is checked before it is used', () => {
  const svg = '<g transform="translate(1 2) scale(2)"><path d="M10 10 L50 10 L30 50Z" fill="#c9d65a" stroke="#2a1a0c" stroke-opacity=".38" stroke-width="1.1"/><circle cx="32" cy="30" r="4" fill="#fff" fill-opacity=".3"/></g>';
  const ing = { type: 'ingredient', name: 'Pear', aisle: 'produce', art: { svg } };
  const out = A.drawing(ing, lookup);
  assert.ok(out.includes('<path d="M10 10 L50 10 L30 50Z" fill="#c9d65a"') && balanced(out));
  assert.ok(A.drawing({ type: 'equipment', name: 'Zester', art: { svg } }, lookup).includes('fill="#c9d65a"'));
  assert.equal(A.ingredientArt(ing).k, 'svg');
  // two ingredients drawn differently are not mistaken for each other when a recipe picks what to show
  const other = { ...ing, id: 'o', art: { svg: svg.replace('#c9d65a', '#e6c27a') } };
  assert.notEqual(A.ingredientInner(ing), A.ingredientInner(other));
  // anything outside plain flat shapes means the drawing is not used at all (the item falls back to its aisle's picture)
  const evil = [
    '<script>alert(1)</script>', '<path d="M0 0" onclick="x"/>', '<path d="M0 0" fill="url(#g)"/>', '<path d="M0 0" style="fill:red"/>',
    '<path d="M0 0" fill="red" /><image href="x"/>', '<g><path d="M0 0"/>', '<path d="M0 0"/></g>', '<path d="M0 0" fill="javascript:alert(1)"/>',
    '<path d="M0 0 <script>"/>', '<text>hi</text>', '', '<path d="M0 0" fill=\'red\'/>', '<foreignObject/>', '<path d="M0 0" transform="url(#a)"/>',
  ];
  const aisle = A.drawing({ type: 'ingredient', name: 'x', aisle: 'produce' }, lookup).replace(/aria-label="[^"]*"/, '');
  for (const bad of evil) {
    assert.equal(A.safeSvg(bad), null, bad);
    const drawn = A.drawing({ type: 'ingredient', name: 'x', aisle: 'produce', art: { svg: bad } }, lookup).replace(/aria-label="[^"]*"/, '');
    assert.equal(drawn, aisle, `falls back for ${bad}`);
    assert.ok(!/script|onclick|javascript|image|foreignObject/.test(A.drawing({ type: 'equipment', name: 'x', art: { svg: bad } }, lookup).replace(/aria-label="[^"]*"/, '')), bad);
  }
  // art that is not even an object cannot break drawing
  for (const art of ['<script>', 5, ['svg'], null]) assert.ok(balanced(A.drawing({ type: 'ingredient', name: 'x', aisle: 'produce', art }, lookup)));
});

import * as TR from '../../src/feed_me/pwa/js/tree.js';

test('my-food tree: nesting, ordering, cycles and orphans', () => {
  const F = (id, name, parent = null, order = 0, entries = []) => ({ id, name, parent, order, entries, type: 'folder' });
  const folders = [F('b', 'Dinners', null, 2), F('a', 'Quick', 'b', 1), F('c', 'Soups', 'b', 0), F('d', 'Desserts', null, 1), F('o', 'Orphan', 'gone'), F('x', 'X', 'y'), F('y', 'Y', 'x'), { ...F('z', 'Dead'), deleted: true }];
  const tree = TR.buildTree(folders);
  const names = (t) => t.map((n) => n.folder.name);
  assert.ok(names(tree).includes('Desserts') && names(tree).includes('Dinners') && names(tree).includes('Orphan'));
  const dinners = tree.find((n) => n.folder.id === 'b');
  assert.deepEqual(names(dinners.children), ['Soups', 'Quick']);
  assert.ok(!JSON.stringify(tree).includes('"Dead"'));
  // the X<->Y cycle still yields both folders somewhere
  const all = TR.flatten(tree).map(([f]) => f.id);
  assert.ok(all.includes('x') && all.includes('y'));
  const byId = new Map(folders.map((f) => [f.id, f]));
  assert.equal(TR.wouldCycle('b', 'a', byId), true);
  assert.equal(TR.wouldCycle('a', 'd', byId), false);
  assert.deepEqual(TR.pathOf(byId.get('a'), byId), ['Dinners', 'Quick']);
  assert.deepEqual([...TR.subtreeIds('b', folders)].sort(), ['a', 'b', 'c']);
});

test('my-food entries: members, locating and counts', () => {
  const entries = [{ id: '1', kind: 'entity', ref: 'r1' }, { id: '2', kind: 'search', name: 'q', query: 'vegan' }, { id: '3', kind: 'constraint', ref: 'c1' }, { id: '4', kind: 'entity', ref: 'r2', deleted: true }];
  assert.deepEqual(TR.membersOf(entries), ['r1', 'c1']);
  const f = { id: 'f', type: 'folder', name: 'F', entries };
  assert.deepEqual(TR.locate('r1', [f]).map((x) => x.entry.id), ['1']);
  assert.deepEqual(TR.locate('r2', [f]), []);
  const tree = TR.buildTree([f, { id: 'g', type: 'folder', name: 'G', parent: 'f', entries: [{ id: '9', kind: 'entity', ref: 'r3' }] }]);
  assert.equal(TR.countItems(tree[0]), 4);
});

test('backend URL lists', () => {
  assert.equal(normServer(' https://a.example/feed-me/ '), 'https://a.example/feed-me');
  assert.deepEqual(parseServerList('http://192.168.1.2:8765/\nhttps://x.ts.net, http://192.168.1.2:8765\n\n'),
    ['http://192.168.1.2:8765', 'https://x.ts.net']);
  assert.deepEqual(parseServerList(''), []);
  assert.throws(() => parseServerList('feed-me.local'), /not an http/);
});
