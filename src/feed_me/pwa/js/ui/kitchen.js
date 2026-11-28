// "My kitchen": equipment owned, ingredients on hand, and remembered barcodes.
import * as store from '../store.js';
import { h, clear, timeAgo } from '../util.js';
import { btn, dialog, empty, field, pageHeader, promptDialog, section, toast } from './common.js';
import { scan } from './barcode.js';
import { icon } from './icon.js';

const slugOf = (e) => String(e.id).split(':').pop();

/** "how many" and "holds" for equipment that limits prep timelines; kept in the inventory as equip_spec overrides. */
function specInputs(e, inv) {
  const spec = (inv.equip_spec || {})[slugOf(e)] || {};
  const save = (k, v) => store.updateInventory((x) => {
    const all = { ...(x.equip_spec || {}) };
    const cur = { ...(all[slugOf(e)] || {}) };
    if (v && v !== +e[k]) cur[k] = v; else delete cur[k];
    if (Object.keys(cur).length) all[slugOf(e)] = cur; else delete all[slugOf(e)];
    x.equip_spec = all;
  });
  const num = (k, label) => h('label', { class: 'spec' }, h('small', label), h('input', { type: 'number', min: 1, max: 12, value: spec[k] ?? e[k] ?? 1, 'aria-label': `${e.name}: ${label}`,
    onchange: (ev) => save(k, Math.max(1, Math.min(12, Math.round(+ev.target.value || 1)))) }));
  return h('span', { class: 'specs' }, num('count', 'how many'), e.capacity > 1 || e.env?.length ? num('capacity', e.env?.length ? 'pans at once' : 'holds') : null);
}

export async function kitchenView(ctx) {
  ctx.live();
  const inv = store.inventory();
  const owned = new Set(inv.equipment || []);
  const equipment = store.all('equipment').sort((a, b) => a.name.localeCompare(b.name));
  const items = (inv.items || []).filter((i) => !i.deleted);

  const toggleEq = (e, on) => store.updateInventory((x) => { const s = new Set(x.equipment || []); on ? s.add(e.id) : s.delete(e.id); x.equipment = [...s]; });

  const ingInput = h('input', { type: 'text', list: 'inv-ings', placeholder: 'add an ingredient you have…', class: 'wide' });
  const addIng = async (name, extra = {}) => {
    name = name.trim();
    if (!name) return;
    const ing = store.all('ingredient').find((i) => i.name.toLowerCase() === name.toLowerCase());
    await store.updateInventory((x) => {
      const key = ing ? ing.id : `n:${name.toLowerCase()}`;
      const ex = (x.items || []).find((i) => (i.ref || `n:${i.name.toLowerCase()}`) === key);
      if (ex) { ex.have = true; ex.updated = new Date().toISOString(); } else x.items = [...(x.items || []), { id: key, ref: ing?.id || null, name: ing?.name || name, have: true, updated: new Date().toISOString(), ...extra }];
    });
    ingInput.value = '';
  };
  ingInput.addEventListener('change', () => addIng(ingInput.value));

  const products = Object.entries(inv.products || {});
  return h('div',
    pageHeader('My kitchen'),
    h('p', { class: 'muted' }, 'What you have shapes the suggestions: recipes that need equipment you lack can be filtered out, and ingredients you have on hand are favored and pre-checked on shopping lists.'),
    section(`Equipment (${owned.size} of ${equipment.length})`, h('div', {},
      h('ul', { class: 'plain check-list' }, equipment.map((e) => h('li', { class: owned.has(e.id) ? '' : '' },
        h('input', { type: 'checkbox', checked: owned.has(e.id), id: `eq-${e.id}`, onchange: (ev) => toggleEq(e, ev.target.checked) }), icon(e, { size: 32 }),
        h('label', { class: 'label', for: `eq-${e.id}` }, e.name, e.desc ? h('small', { style: { display: 'block' } }, e.desc) : ''),
        e.count && owned.has(e.id) ? specInputs(e, inv) : null))),
      h('p', { class: 'muted' }, 'How many of each you have, and how much fits in at once, decide what prep timelines can do in parallel: an oven holding two sheet pans can roast two things at one temperature together.'),
      btn('+ Add other equipment', async () => {
        const name = await promptDialog('Name of the equipment', '');
        if (!name) return;
        const e = await store.save(store.make('equipment', { name, desc: '' }));
        await toggleEq(e, true);
      }, 'small'))),
    section(`Ingredients on hand (${items.filter((i) => i.have !== false).length})`, h('div', {},
      h('datalist', { id: 'inv-ings' }, store.all('ingredient').map((i) => h('option', { value: i.name }))),
      h('div', { class: 'row' }, ingInput, btn('Add', () => addIng(ingInput.value), 'primary'), btn('📷 Scan', async () => {
        const code = await scan();
        if (!code) return;
        const p = store.inventory().products?.[code];
        if (p) { await addIng(p.name, { barcode: code }); toast(`${p.name} added`, 'good'); return; }
        const name = await promptDialog(`New barcode ${code}. What is it?`, '');
        if (!name) return;
        await store.updateInventory((x) => { x.products = { ...(x.products || {}), [code]: { name, ref: store.all('ingredient').find((i) => i.name.toLowerCase() === name.toLowerCase())?.id || null, seen: new Date().toISOString() } }; });
        await addIng(name, { barcode: code });
      })),
      items.length ? h('ul', { class: 'plain check-list' }, items.sort((a, b) => a.name.localeCompare(b.name)).map((i) => h('li', { class: i.have === false ? 'done' : '' },
        h('input', { type: 'checkbox', checked: i.have !== false, 'aria-label': `have ${i.name}`, onchange: (ev) => store.updateInventory((x) => { const t = x.items.find((y) => y.id === i.id); if (t) { t.have = ev.target.checked; t.updated = new Date().toISOString(); } }) }),
        icon(store.get(i.ref) || { type: 'ingredient', name: i.name, aisle: 'other' }, { size: 30 }),
        h('span', { class: 'label' }, i.name, i.have === false ? h('small', ' (ran out)') : ''),
        btn('✕', () => store.updateInventory((x) => { x.items = x.items.filter((y) => y.id !== i.id); }), 'small ghost', { 'aria-label': `forget ${i.name}` })))) : h('p', { class: 'muted' }, 'Nothing recorded yet.'))),
    products.length ? section('Remembered barcodes', h('ul', { class: 'plain' }, products.map(([code, p]) => h('li', { class: 'row', style: { padding: '.3rem 0' } },
      h('code', code), h('span', { class: 'grow' }, `${p.name}${p.product ? ` (${p.product})` : ''}${p.price != null ? ` · $${p.price.toFixed(2)}` : ''}`), h('small', p.seen ? timeAgo(p.seen) : ''),
      btn('✕', () => store.updateInventory((x) => { delete x.products[code]; }), 'small ghost', { 'aria-label': 'forget barcode' }))))) : null);
}
