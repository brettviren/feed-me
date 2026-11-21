// Shopping lists: generated from recipes/sets, grouped by store aisle, with check-off while shopping.
import * as store from '../store.js';
import { h, clear, fmtDateTime, timeAgo, uid } from '../util.js';
import { AISLES, entityName } from '../model.js';
import { fmtQty, normUnit } from '../units.js';
import { groupByAisle, mergeGenerated } from '../shopping.js';
import { UNIT_OPTIONS } from './units-opts.js';
import { badge, btn, confirmDialog, dialog, empty, field, link, navigate, pageHeader, pickEntities, promptDialog, section, select, toast } from './common.js';
import { createShoppingList, generateItems, shopInstance, summarizeNames } from './actions.js';
import { scan } from './barcode.js';
import { icon } from './icon.js';

const itemIcon = (it) => icon(it.ref && store.get(it.ref) ? store.get(it.ref) : { type: it.kind === 'equipment' ? 'equipment' : 'ingredient', name: it.name, aisle: it.aisle0 || it.aisle }, { size: 34 });

export async function listsList(ctx) {
  ctx.live();
  const lists = store.all('shopping_list').sort((a, b) => (b.updated || '').localeCompare(a.updated || ''));
  const cards = lists.map((l) => {
    const inst = store.all('instance').filter((i) => i.kind === 'shop' && i.of === l.id).sort((a, b) => b.started.localeCompare(a.started))[0];
    const live = (l.items || []).filter((i) => !i.deleted);
    const done = inst ? live.filter((i) => inst.checks?.[i.id]).length : 0;
    return h('a', { class: 'recipe-card', href: `#/list/${l.id}` }, h('h3', l.name),
      h('p', { class: 'meta' }, `${live.length} items`, inst && !inst.finished ? ` · ${done} checked` : inst?.finished ? ` · shopped ${timeAgo(inst.finished)}` : ''),
      inst && !inst.finished && live.length ? h('div', { class: 'progress' }, h('i', { style: { width: `${(done / live.length) * 100}%` } })) : null,
      l.owner !== 'local' && l.owner !== store.state.user ? h('p', { class: 'meta' }, `shared by ${l.owner}`) : null);
  });
  return h('div',
    pageHeader('Shopping lists', btn('+ New list…', () => newList(), 'primary')),
    cards.length ? h('div', { class: 'grid' }, cards) : empty('No shopping lists yet. Make one from a recipe, a meal, or a batch plan.',
      btn('Choose recipes…', () => newList(), 'primary'), btn('Find me a meal', () => navigate('/find'))));
}

export async function newList() {
  const ids = await pickEntities({ title: 'Shop for…', types: ['recipe', 'meal', 'batch'] });
  if (!ids?.length) return;
  const mult = h('input', { type: 'number', min: 0.25, step: 0.25, value: 1 });
  const ok = await dialog({ title: 'Portion multiplier', body: [h('p', summarizeNames(ids)), field('Multiply every recipe by', mult, '2 doubles every recipe; sets use their own per-recipe servings first.')], actions: [{ label: 'Cancel', value: false }, { label: 'Create list', cls: 'primary', value: true }] });
  if (!ok) return;
  await createShoppingList(ids, Math.max(0.25, +mult.value || 1));
}

const itemQty = (it, sys) => (it.qty == null ? '' : fmtQty(it.qty, it.unit, sys));

export async function listView(ctx, id) {
  let list = store.get(id);
  if (!list || list.type !== 'shopping_list') return empty('Shopping list not found.', link('/lists', 'Back'));
  ctx.live();
  const sys = store.settings().units;
  const inst = await shopInstance(list);
  const checks = inst?.checks || {};
  const items = (list.items || []).filter((i) => !i.deleted);
  const doneCount = items.filter((i) => checks[i.id]).length;
  let hideDone = sessionStorage.getItem('hideDone') === '1';
  const canEdit = list.owner === (store.state.user || 'local') || list._access === 'write';

  const setCheck = async (item, v) => {
    const cur = await shopInstance(store.get(list.id), { create: true });
    const next = { ...(cur.checks || {}) };
    if (v) next[item.id] = { t: new Date().toISOString(), v }; else delete next[item.id];
    await store.save({ ...cur, checks: next });
  };
  const saveList = async (patch) => { list = await store.save({ ...store.get(list.id), ...patch }); };
  const touch = (it, patch) => ({ ...it, ...patch, updated: new Date().toISOString() });

  const groups = groupByAisle(items);
  const rows = groups.map(([aisle, lab, its]) => {
    const visible = its.filter((it) => !(hideDone && checks[it.id]));
    if (!visible.length) return null;
    return h('div', h('div', { class: 'aisle' }, h('span', lab), h('span', `${its.filter((i) => checks[i.id]).length}/${its.length}`)),
      h('ul', { class: 'plain check-list' }, visible.map((it) => {
        const c = checks[it.id];
        return h('li', { class: c ? (c.v === 'have' ? 'done have' : 'done') : '' },
          h('input', { type: 'checkbox', checked: !!c, 'aria-label': `got ${it.name}`, onchange: (e) => setCheck(it, e.target.checked ? 'got' : null) }),
          itemIcon(it),
          h('span', { class: 'label' }, h('span', { class: 'qty' }, itemQty(it, sys)), it.name, it.alt ? h('small', `  ${it.alt}`) : '',
            it.from?.length ? h('small', { style: { display: 'block' } }, it.from.slice(0, 3).join(', ') + (it.from.length > 3 ? '…' : '')) : '', it.note ? h('small', { style: { display: 'block' } }, it.note) : ''),
          it.kind === 'equipment' ? btn('I own this', async () => {
            await store.updateInventory((inv) => { inv.equipment = [...new Set([...(inv.equipment || []), it.ref])]; });
            await setCheck(it, 'have'); toast(`${it.name} added to your kitchen`, 'good');
          }, 'small') : (c?.v === 'have' ? h('small', 'have it') : btn('have it', () => setCheck(it, c ? null : 'have'), 'small ghost')),
          canEdit ? btn('⋯', () => editItem(it, saveList, list), 'small ghost', { 'aria-label': `edit ${it.name}` }) : null);
      })));
  });

  const text = () => groups.map(([, lab, its]) => `${lab}\n${its.map((i) => `- ${itemQty(i, sys)} ${i.name}`.replace('-  ', '- ')).join('\n')}`).join('\n\n');

  return h('div',
    h('p', link('/lists', '← Shopping lists')),
    h('div', { class: 'hero' }, h('div', { class: 'grow' }, h('h1', list.name),
      h('p', { class: 'meta' }, `${items.length} items`, list.source?.ids ? ` · for ${summarizeNames(list.source.ids)}` : '', list.source?.mult && list.source.mult !== 1 ? ` · ×${list.source.mult}` : ''),
      inst?.finished ? h('p', { class: 'meta' }, `Shopped ${fmtDateTime(new Date(inst.finished))}`) : null),
      h('div', { class: 'row' }, btn('Rename', async () => { const n = await promptDialog('List name', list.name); if (n) await saveList({ name: n }); }),
        btn('Share…', () => navigate(`/share?entity=${list.id}`)))),
    h('div', { class: 'card' },
      h('div', { class: 'progress' }, h('i', { style: { width: `${items.length ? (doneCount / items.length) * 100 : 0}%` } })),
      h('p', { class: 'meta' }, `${doneCount} of ${items.length} checked off`),
      h('div', { class: 'row' },
        btn('📷 Scan barcode', () => scanForList(list, items, setCheck)),
        btn(hideDone ? 'Show checked' : 'Hide checked', () => { sessionStorage.setItem('hideDone', hideDone ? '0' : '1'); ctx.rerender(); }),
        btn('+ Add item', () => editItem(null, saveList, list)),
        inst && !inst.finished ? btn('✓ Finish shopping', async () => { await store.save({ ...inst, finished: new Date().toISOString() }); toast('Shopping recorded', 'good'); }, 'primary') : null,
        inst?.finished ? btn('Shop again', async () => { await shopInstance(list, { create: true }); }) : null)),
    items.length ? rows : empty('This list is empty.'),
    h('div', { class: 'card' }, h('h3', { style: { marginTop: 0 } }, 'List tools'), h('div', { class: 'row' },
      canEdit && list.source?.ids ? btn('Add missing items from recipes', async () => { const gen = generateItems(list.source.ids, list.source.mult || 1); const before = list.items.length; await saveList({ items: mergeGenerated(list.items, gen) }); toast(`${store.get(list.id).items.length - before} new items`); }) : null,
      canEdit && list.source?.ids ? btn('Rebuild from recipes…', async () => rebuild(list, saveList)) : null,
      canEdit ? btn('Merge another list into this…', () => mergeInto(list, saveList)) : null,
      btn('Copy as text', async () => { try { await navigator.clipboard.writeText(text()); toast('Copied', 'good'); } catch { toast('Could not copy', 'error'); } }),
      canEdit ? btn('Delete list', async () => { if (await confirmDialog(`Delete “${list.name}”?`, { ok: 'Delete', danger: true })) { await store.remove(list.id); navigate('/lists'); } }, 'danger') : null)));
}

async function rebuild(list, saveList) {
  const mult = h('input', { type: 'number', min: 0.25, step: 0.25, value: list.source.mult || 1 });
  const ok = await dialog({ title: 'Rebuild from recipes', body: [h('p', 'Regenerates every ingredient item from the recipes. Items you added by hand are kept; edits to generated items are lost.'), field('Portion multiplier', mult)], actions: [{ label: 'Cancel', value: false }, { label: 'Rebuild', cls: 'primary', value: true }] });
  if (!ok) return;
  const m = Math.max(0.25, +mult.value || 1);
  const custom = list.items.filter((i) => !i.id.startsWith('i:') && !i.id.startsWith('e:'));
  await saveList({ items: [...generateItems(list.source.ids, m), ...custom], source: { ...list.source, mult: m }, generated: new Date().toISOString() });
}

async function mergeInto(list, saveList) {
  const others = store.all('shopping_list').filter((l) => l.id !== list.id);
  if (!others.length) { toast('There are no other lists', 'error'); return; }
  const sel = select(others.map((l) => [l.id, l.name]), others[0].id);
  const v = await dialog({ title: 'Merge a list', body: [field('Add the items of', sel), h('p', { class: 'muted' }, 'Quantities of the same ingredient in the same unit are added together.')], actions: [{ label: 'Cancel', value: null }, { label: 'Merge', cls: 'primary', onclick: () => sel.value }] });
  if (!v) return;
  const other = store.get(v);
  const items = list.items.map((i) => ({ ...i }));
  for (const o of other.items.filter((x) => !x.deleted)) {
    const mine = items.find((i) => i.id === o.id && !i.deleted);
    if (mine && mine.unit === o.unit && mine.qty != null && o.qty != null) {
      mine.qty += o.qty; mine.from = [...new Set([...(mine.from || []), ...(o.from || [])])]; mine.updated = new Date().toISOString(); mine.alt = '';
    } else if (!mine) items.push({ ...o, updated: new Date().toISOString() });
    else items.push({ ...o, id: `${o.id}:${uid().slice(0, 6)}`, updated: new Date().toISOString() });
  }
  await saveList({ items, source: { ids: [...new Set([...(list.source?.ids || []), ...(other.source?.ids || [])])], mult: 1 } });
  toast('Merged', 'good');
}

async function editItem(item, saveList, list) {
  const it = item || { id: uid(), name: '', qty: null, unit: 'each', aisle: 'other', kind: 'ingredient' };
  const name = h('input', { type: 'text', class: 'wide', value: it.name });
  const qty = h('input', { type: 'number', step: 'any', value: it.qty ?? '', style: { width: '6rem' } });
  let unit = normUnit(it.unit) || 'each';
  let aisle = it.aisle || 'other';
  const note = h('input', { type: 'text', class: 'wide', value: it.note || '' });
  const res = await dialog({
    title: item ? 'Edit item' : 'Add item',
    body: [field('Item', name), h('div', { class: 'inline-fields' }, field('Quantity', qty), field('Unit', select(UNIT_OPTIONS, unit, (v) => { unit = v; }))),
      field('Aisle', select(AISLES, aisle, (v) => { aisle = v; })), field('Note', note)],
    actions: [...(item ? [{ label: 'Remove', value: 'remove', cls: 'danger' }] : []), { label: 'Cancel', value: null }, { label: 'Save', cls: 'primary', value: 'save' }],
  });
  if (!res) return;
  const now = new Date().toISOString();
  if (res === 'remove') return saveList({ items: list.items.map((x) => (x.id === it.id ? { ...x, deleted: true, updated: now } : x)) });
  if (!name.value.trim()) return;
  const next = { ...it, name: name.value.trim(), qty: qty.value === '' ? null : +qty.value, unit, aisle, note: note.value.trim(), updated: now };
  const exists = list.items.some((x) => x.id === it.id);
  await saveList({ items: exists ? list.items.map((x) => (x.id === it.id ? next : x)) : [...list.items, next] });
}

async function scanForList(list, items, setCheck) {
  const code = await scan();
  if (!code) return;
  const inv = store.inventory();
  const known = inv.products?.[code];
  const open = items.filter((i) => i.kind !== 'equipment');
  if (known) {
    const hit = open.find((i) => (known.ref && i.ref === known.ref) || i.name.toLowerCase() === known.name.toLowerCase());
    if (hit) { await setCheck(hit, 'got'); toast(`${hit.name}: got it`, 'good'); return; }
    toast(`${known.name} isn’t on this list`);
    return;
  }
  const sel = select([['', 'Not on this list'], ...open.map((i) => [i.id, i.name])], '');
  const label = h('input', { type: 'text', class: 'wide', placeholder: 'brand / product name (optional)' });
  const price = h('input', { type: 'number', step: '0.01', min: 0, placeholder: 'price (optional)', style: { width: '9rem' } });
  const ok = await dialog({ title: `New barcode ${code}`, body: [h('p', 'Which item on your list is this? feed-me will remember the barcode.'), field('Item', sel), field('Product', label), field('Price', price)], actions: [{ label: 'Skip', value: false }, { label: 'Save', cls: 'primary', value: true }] });
  if (!ok) return;
  const item = open.find((i) => i.id === sel.value);
  await store.updateInventory((inv2) => {
    inv2.products = { ...(inv2.products || {}), [code]: { ref: item?.ref || null, name: item?.name || label.value || code, product: label.value || '', price: price.value ? +price.value : null, seen: new Date().toISOString() } };
  });
  if (item) { await setCheck(item, 'got'); toast(`${item.name}: got it`, 'good'); }
}
