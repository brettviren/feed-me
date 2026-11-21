// "My food": the user's own folder tree of recipes, meals, batches, saved searches and constraint sets.
import * as store from '../store.js';
import { h, clear, uid, nowIso } from '../util.js';
import { TYPE_LABEL, entityName } from '../model.js';
import { buildTree, countItems, flatten, liveEntries, locate, membersOf, pathOf, subtreeIds, wouldCycle } from '../tree.js';
import { badge, btn, confirmDialog, dialog, empty, field, link, navigate, pageHeader, pickEntities, promptDialog, select, toast } from './common.js';
import { icon } from './icon.js';

const folders = () => store.all('folder');
const byId = () => new Map(folders().map((f) => [f.id, f]));
const OPEN_KEY = 'myfoodOpen';
const openSet = () => new Set(JSON.parse(sessionStorage.getItem(OPEN_KEY) || '[]'));
const setOpen = (s) => sessionStorage.setItem(OPEN_KEY, JSON.stringify([...s]));

// --- data operations -------------------------------------------------------------------------------------------
async function saveFolder(f, patch) {
  const cur = store.get(f.id) || f;
  const next = { ...cur, ...patch };
  next.members = membersOf(next.entries);
  return store.save(next);
}

export async function createFolder(name, parentId = null) {
  const siblings = folders().filter((f) => (f.parent || null) === parentId);
  const f = store.make('folder', { name: name.trim(), parent: parentId, order: siblings.length, entries: [], members: [] });
  return store.save(f);
}

export async function addEntry(folderId, entry) {
  const f = store.get(folderId);
  const e = { id: uid(), updated: nowIso(), ...entry };
  await saveFolder(f, { entries: [...(f.entries || []), e] });
  return e;
}

async function removeEntry(folderId, entryId) {
  const f = store.get(folderId);
  await saveFolder(f, { entries: f.entries.map((e) => (e.id === entryId ? { ...e, deleted: true, updated: nowIso() } : e)) });
}

async function moveEntry(entry, fromId, toId) {
  if (fromId === toId) return;
  await removeEntry(fromId, entry.id);
  const { id, updated, deleted, ...rest } = entry;
  await addEntry(toId, rest);
}

async function moveWithin(f, list, idx, dir) {
  const j = idx + dir;
  if (j < 0 || j >= list.length) return;
  const arr = [...list];
  [arr[idx], arr[j]] = [arr[j], arr[idx]];
  await Promise.all(arr.map((x, i) => store.save({ ...store.get(x.id), order: i })));
}

async function deleteFolder(id) {
  const all = folders();
  for (const fid of subtreeIds(id, all)) await store.remove(fid);
}

/** Choose a folder (or make a new one).  Resolves with a folder id, or null. */
export async function chooseFolder({ title = 'Choose a folder', exclude = new Set(), allowRoot = false } = {}) {
  const flat = flatten(buildTree(folders())).filter(([f]) => !exclude.has(f.id));
  const sel = h('select', {}, allowRoot ? h('option', { value: '' }, '(top level)') : null,
    flat.map(([f, d]) => h('option', { value: f.id }, `${'  '.repeat(d)}${d ? '↳ ' : ''}${f.name}`)),
    h('option', { value: '__new' }, '＋ New folder…'));
  const v = await dialog({ title, body: field('Folder', sel), actions: [{ label: 'Cancel', value: null }, { label: 'Choose', cls: 'primary', onclick: () => sel.value }] });
  if (v == null) return null;
  if (v === '__new') {
    const name = await promptDialog('New folder name', '');
    if (!name) return null;
    return (await createFolder(name, null)).id;
  }
  return v;
}

/** The "My food" button on entity pages. */
export async function addToMyFood(ent) {
  const here = locate(ent.id, folders());
  const map = byId();
  if (here.length) {
    const v = await dialog({
      title: `${entityName(ent)} in My food`,
      body: [h('p', 'Already filed under:'), h('ul', { class: 'plain' }, here.map(({ folder }) => h('li', pathOf(folder, map).join(' / '))))],
      actions: [{ label: 'Close', value: null }, { label: 'Remove from My food', value: 'remove', cls: 'danger' }, { label: 'Also add to another folder…', value: 'add', cls: 'primary' }],
    });
    if (v === 'remove') { for (const { folder, entry } of here) await removeEntry(folder.id, entry.id); toast('Removed from My food'); }
    if (v !== 'add') return;
  }
  const fid = await chooseFolder({ title: `Add “${entityName(ent)}” to…` });
  if (!fid) return;
  await addEntry(fid, { kind: 'entity', ref: ent.id });
  toast(`Added to ${pathOf(store.get(fid), byId()).join(' / ')}`, 'good');
}

export async function addSearchToMyFood(query) {
  const name = await promptDialog('Name this search', query);
  if (!name) return;
  const fid = await chooseFolder({ title: 'Save the search in…' });
  if (!fid) return;
  await addEntry(fid, { kind: 'search', name, query });
  toast('Search saved to My food', 'good');
}

export async function addConstraintToMyFood(c) {
  const fid = await chooseFolder({ title: `Add “${c.name}” to…` });
  if (!fid) return;
  await addEntry(fid, { kind: 'constraint', ref: c.id });
  toast('Added to My food', 'good');
}

/** A star button that reflects whether the entity is already filed. */
export function myFoodButton(ent, after) {
  const filed = locate(ent.id, folders()).length > 0;
  return btn(filed ? '★ In My food' : '☆ My food', async () => { await addToMyFood(ent); after?.(); }, filed ? 'small primary' : 'small');
}

// --- the page -------------------------------------------------------------------------------------------------------------
function openEntry(e) {
  if (e.kind === 'search') navigate(`/recipes?q=${encodeURIComponent(e.query || '')}`);
  else if (e.kind === 'constraint') {
    const c = store.get(e.ref);
    if (!c) return toast('That constraint set no longer exists', 'error');
    sessionStorage.setItem('finderDraft', JSON.stringify({ name: c.name, clauses: c.clauses, slots: c.slots, id: c.id }));
    navigate('/find/run');
  } else {
    const t = store.get(e.ref);
    navigate(`/${{ recipe: 'recipe', meal: 'set', batch: 'set' }[t?.type] || 'recipe'}/${e.ref}`);
  }
}

export async function myFoodView(ctx) {
  ctx.live();
  const open = openSet();
  const all = folders();
  const tree = buildTree(all);
  const map = byId();

  const act = async (f, siblings, idx, what) => {
    if (what === 'add') {
      const have = new Set(liveEntries(f).filter((e) => e.kind === 'entity').map((e) => e.ref));
      const ids = await pickEntities({ title: `Add to ${f.name}`, types: ['recipe', 'meal', 'batch'], exclude: [...have] });
      for (const id of ids || []) await addEntry(f.id, { kind: 'entity', ref: id });
      if (ids?.length) { open.add(f.id); setOpen(open); }
    } else if (what === 'search') {
      const q = await promptDialog('Search words (same syntax as the Recipes search, eg vegan eth:indian time:<30)', '');
      if (!q) return;
      const name = await promptDialog('Name for this search', q);
      if (name) await addEntry(f.id, { kind: 'search', name, query: q });
    } else if (what === 'constraint') {
      const cs = store.all('constraint');
      if (!cs.length) return toast('Save a constraint set in “Find me a meal” first', 'error');
      const sel = select(cs.map((c) => [c.id, c.name]), cs[0].id);
      const v = await dialog({ title: 'Add a constraint set', body: field('Constraint set', sel), actions: [{ label: 'Cancel', value: null }, { label: 'Add', cls: 'primary', onclick: () => sel.value }] });
      if (v) await addEntry(f.id, { kind: 'constraint', ref: v });
    } else if (what === 'sub') {
      const n = await promptDialog('Sub-folder name', '');
      if (n) { const c = await createFolder(n, f.id); open.add(f.id); setOpen(open); }
    } else if (what === 'rename') {
      const n = await promptDialog('Folder name', f.name);
      if (n) await saveFolder(f, { name: n.trim() });
    } else if (what === 'move') {
      const exclude = subtreeIds(f.id, all);
      const target = await chooseFolder({ title: `Move “${f.name}” into…`, exclude, allowRoot: true });
      if (target === null) return;
      const parent = target || null;
      if (parent && wouldCycle(f.id, parent, map)) return toast('A folder cannot go inside itself', 'error');
      await saveFolder(f, { parent });
    } else if (what === 'up' || what === 'down') {
      await moveWithin(f, siblings.map((s) => s.folder), idx, what === 'up' ? -1 : 1);
    } else if (what === 'share') navigate(`/share?entity=${f.id}`);
    else if (what === 'delete') {
      const n = subtreeIds(f.id, all).size;
      if (await confirmDialog(`Delete “${f.name}”${n > 1 ? ` and its ${n - 1} sub-folder${n > 2 ? 's' : ''}` : ''}? The recipes and meals themselves are not deleted.`, { ok: 'Delete', danger: true })) await deleteFolder(f.id);
    }
  };

  const entryMenu = async (f, e, idx, list) => {
    const choice = await dialog({
      title: e.kind === 'search' ? e.name : entityName(store.get(e.ref)),
      body: h('p', { class: 'muted' }, `In ${pathOf(f, map).join(' / ')}`),
      actions: [{ label: 'Close', value: null }, { label: 'Remove', value: 'remove', cls: 'danger' }, { label: 'Move up', value: 'up' }, { label: 'Move down', value: 'down' }, { label: 'Move to…', value: 'move', cls: 'primary' }],
    });
    if (choice === 'remove') await removeEntry(f.id, e.id);
    else if (choice === 'move') {
      const to = await chooseFolder({ title: 'Move to…' });
      if (to) await moveEntry(e, f.id, to);
    } else if (choice === 'up' || choice === 'down') {
      const j = idx + (choice === 'up' ? -1 : 1);
      if (j < 0 || j >= list.length) return;
      const entries = [...f.entries];
      const a = entries.indexOf(list[idx]), b = entries.indexOf(list[j]);
      [entries[a], entries[b]] = [entries[b], entries[a]];
      await saveFolder(f, { entries });
    }
  };

  const renderEntry = (f, e, idx, list) => {
    let label, sub, ico;
    if (e.kind === 'search') { label = e.name; sub = `search: ${e.query}`; ico = h('span', { class: 'ico sq', style: { width: '34px', height: '34px', fontSize: '1.2rem' } }, '🔍'); }
    else if (e.kind === 'constraint') { const c = store.get(e.ref); label = c ? c.name : '(missing constraint set)'; sub = 'constraint set'; ico = h('span', { class: 'ico sq', style: { width: '34px', height: '34px', fontSize: '1.2rem' } }, '⚙️'); }
    else { const t = store.get(e.ref); label = t ? entityName(t) : '(missing item)'; sub = t ? TYPE_LABEL[t.type] : ''; ico = icon(t, { size: 34 }); }
    return h('li', { class: 'tree-leaf' }, ico,
      h('button', { type: 'button', class: 'tree-name', onclick: () => openEntry(e) }, label, h('small', ` · ${sub}`)),
      btn('⋯', () => entryMenu(f, e, idx, list), 'small ghost', { 'aria-label': `options for ${label}` }));
  };

  const renderNode = (n, siblings, idx) => {
    const f = n.folder;
    const isOpen = open.has(f.id);
    const entries = liveEntries(f);
    return h('li', { class: 'tree-folder' },
      h('div', { class: 'tree-row' },
        h('button', { type: 'button', class: 'tree-toggle', 'aria-expanded': isOpen, 'aria-label': `${isOpen ? 'collapse' : 'expand'} ${f.name}`, onclick: () => { isOpen ? open.delete(f.id) : open.add(f.id); setOpen(open); ctx.rerender(); } }, isOpen ? '▾' : '▸'),
        h('span', { class: 'tree-name folder' }, '📁 ', f.name, h('small', ` · ${countItems(n)}`)),
        btn('⋯', async () => { const what = await openFolderMenu(f); if (what) await act(f, siblings, idx, what); }, 'small ghost', { 'aria-label': `options for folder ${f.name}` })),
      isOpen ? h('ul', { class: 'plain tree-children' }, [...n.children.map((c, i) => renderNode(c, n.children, i)), ...entries.map((e, i) => renderEntry(f, e, i, entries))],
        !n.children.length && !entries.length ? h('li', { class: 'muted', style: { padding: '.3rem 0' } }, 'Empty folder. Use ⋯ to add things.') : null) : null);
  };

  const body = tree.length
    ? h('ul', { class: 'plain tree' }, tree.map((n, i) => renderNode(n, tree, i)))
    : empty('Your food is not organised yet. Make folders however you like (“Weeknight dinners”, “Holidays”, “Tried and loved”…) and file recipes, meals, batches, searches and constraint sets in them.',
      btn('+ New folder', async () => { const n = await promptDialog('Folder name', ''); if (n) await createFolder(n); }, 'primary'));
  return h('div',
    pageHeader('My food', tree.length ? btn('Expand all', () => { all.forEach((f) => open.add(f.id)); setOpen(open); ctx.rerender(); }, 'small') : null,
      tree.length ? btn('Collapse all', () => { setOpen(new Set()); ctx.rerender(); }, 'small') : null,
      btn('+ Folder', async () => { const n = await promptDialog('Folder name', ''); if (n) await createFolder(n); }, 'primary')),
    h('p', { class: 'muted' }, 'Your own way of organising recipes, meals and batch plans, with saved searches and constraint sets. Use the ☆ My food button on any recipe or meal to file it here.'),
    h('div', { class: 'card' }, body));
}

/** Folder action menu: a list of buttons in a dialog; resolves with the chosen action. */
function openFolderMenu(f) {
  return new Promise((resolve) => {
    const items = [
      ['add', '＋ Add a recipe, meal or batch…'], ['search', '🔍 Add a saved search…'], ['constraint', '⚙ Add a constraint set…'], ['sub', '📁 New sub-folder…'],
      ['rename', 'Rename…'], ['move', 'Move to another folder…'], ['up', 'Move up'], ['down', 'Move down'], ['share', 'Share this folder…'], ['delete', 'Delete folder…'],
    ];
    const dlg = h('dialog', {},
      h('h2', f.name),
      h('div', { class: 'dlg-body' }, items.map(([v, l]) => h('button', { type: 'button', class: `btn ${v === 'delete' ? 'danger' : ''}`, style: { width: '100%', justifyContent: 'flex-start', marginBottom: '.3rem' }, onclick: () => { dlg.close(); dlg.remove(); resolve(v); } }, l))),
      h('div', { class: 'dlg-actions' }, h('button', { type: 'button', class: 'btn', onclick: () => { dlg.close(); dlg.remove(); resolve(null); } }, 'Close')));
    dlg.addEventListener('cancel', (e) => { e.preventDefault(); dlg.close(); dlg.remove(); resolve(null); });
    document.body.append(dlg);
    dlg.showModal();
  });
}
