// A person builds a recipe with the editor's core (new ingredient, equipment, steps, a partitioned food) and finalizes it; every object that makes is printed as JSONL,
// for tests/test_js_records.py to hold to the Python validator and library.
import { openMemory } from '../../src/feed_me/pwa/js/store/memory.js';
import { SCHEMA } from '../../src/feed_me/pwa/js/store/layout.js';
import { Store } from '../../src/feed_me/pwa/js/store/store.js';
import * as D from '../../src/feed_me/pwa/js/store/drafts.js';
import { testEnv } from '../../src/feed_me/pwa/js/core/env.js';
import * as E from '../../src/feed_me/pwa/js/store/edit.js';
import * as K from '../../src/feed_me/pwa/js/store/kitchens.js';
import * as SL from '../../src/feed_me/pwa/js/store/shoplist.js';
import { savePlan, getSession } from '../../src/feed_me/pwa/js/store/sessions.js';
import { prepare } from '../../src/feed_me/pwa/js/store/planning.js';
import { solve } from '../../src/feed_me/pwa/js/core/plan.js';
import { makeShopping } from '../../src/feed_me/pwa/js/core/shopping.js';
import { schemas } from './schemas.mjs';

const s = new Store(await openMemory(SCHEMA));
s.testEnv = testEnv({ start: '2031-01-01T00:00:00Z' });
await s.createUser('cy');
const flour = await D.createDraft(s, 'ingredient', 'Flour', schemas, { fields: { aisle: 'baking', animal: 'none' } });
const butter = await D.createDraft(s, 'ingredient', 'Butter', schemas, { fields: { aisle: 'dairy', animal: 'dairy', allergens: ['milk'] } });
const oven = await D.createDraft(s, 'equipment', 'Oven', schemas, { fields: { capacity: 2 } });
const r = await D.createDraft(s, 'recipe', 'Shortbread', schemas, { fields: { course: ['dessert'], tags: ['b', 'a'], description: 'Crumbly.' } });
r.addIngredient(flour.lid, '250 g'); r.addIngredient(butter.lid, '125 g');
const dough = r.addFood({ name: 'dough' }), done = r.addFood({ name: 'Shortbread', amount: '12 portion' });
const mix = r.addStep({ name: 'Mix', duration: 600, active: 600, ins: [r.body.foods[0].pkey, r.body.foods[1].pkey], outs: [dough] });
const bake = r.addStep({ name: 'Bake', duration: 1500, ins: [dough], outs: [done] });
const rest = r.addStep({ name: 'Rest', duration: 60, ins: [dough] });     // a second user of the dough: a partition is made
r.addAlloc(bake, oven.lid, { count: 1 });
await D.saveDraft(s, r);
const plan = await D.planFinalize(s, r.lid, schemas);
if (plan.problems.length) { console.error(plan.problems.join('\n')); process.exit(1); }
await D.finalize(s, r.lid, schemas);
const copy = await D.forkDraft(s, (await D.planFinalize(s, r.lid, schemas)).items.at(-1).vid, schemas, { name: 'Shortbread (copy)' });
copy.set({ description: 'Mine now.' });
await D.saveDraft(s, copy);
if ((await D.planFinalize(s, copy.lid, schemas)).problems.length) { console.error('fork does not plan'); process.exit(1); }
await D.finalize(s, copy.lid, schemas);
const menu = await E.createMenu(s, 'Tea', [[r.lid, '2'], [copy.lid, null]], schemas, { description: 'With tea.' });
await D.finalize(s, menu, schemas);
const meal = await E.cook(s, menu, schemas, { record: { began: '2031-02-01 16:00', duration: '1h30m', cooks: 'cy, a friend', accuracy: '4', productName: 'Tea', productQty: '6 portion', enjoyment: '5', notes: 'Fine.' } });
await D.finalize(s, meal, schemas);
// a kitchen with a big and a small oven and some flour, a plan for the recipe at scale 3, a saved plan, a shopping list that is ticked and applied
const home = (await K.listKitchens(s))[0];
await K.addEquipment(s, home.id, oven.lid, 1, 3);
await K.addEquipment(s, home.id, oven.lid, 1, 1);
await K.addSupply(s, home.id, flour.lid, '100 g');
const kitchen = await K.getKitchen(s, home.id);
const problem = await prepare(s, r.lid, { kitchen, scale: '3' });
const solved = solve(problem);
await savePlan(s, { lid: r.lid, vid: (await s.getLineage(r.lid)).heads[0], scale: '3', kitchen: home.id, plan: solved.plan });
const shop = makeShopping(schemas.units);
let list = await SL.makeList(s, shop, 'Week', [[r.lid, '3']], { kitchen });
for (const i of list.items) list = await SL.editItem(s, await s.getRecord(list.id), i.eid, { checkedBy: (await s.users())[0].id });
await SL.applyList(s, shop, await s.getRecord(list.id), await K.getKitchen(s, home.id));
const lines = [];
for (const v of (await s.db.scan('versions')).sort((a, b) => a.ord - b.ord)) lines.push({ kind: 'version', id: v.vid, body: JSON.parse(v.text), ...(v.env ? { env: v.env } : {}) });
for (const d of await s.db.scan('drafts')) lines.push(d);
for (const x of await s.db.scan('records')) { const { rk, ...line } = x; lines.push(line); }
for (const l of lines) console.log(JSON.stringify(l));
