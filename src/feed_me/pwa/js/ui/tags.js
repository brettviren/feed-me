// Tags: a tag cloud and navigation between tags and the things they label.
import * as store from '../store.js';
import { h, clear } from '../util.js';
import { TYPE_LABEL, entityName } from '../model.js';
import { badge, btn, chips, confirmDialog, empty, link, navigate, pageHeader, promptDialog, section, tagChips } from './common.js';
import { icon } from './icon.js';

const ROUTE = { recipe: 'recipe', meal: 'set', batch: 'set', shopping_list: 'list', prep_timeline: 'prep', ingredient: 'ingredient', tag: 'tag', constraint: null, equipment: null, folder: null };
export const routeFor = (e) => ROUTE[e.type];

const tagged = () => store.allIncludingDeleted().filter((e) => !e.deleted && !['note', 'rating', 'instance', 'settings', 'inventory', 'tagging'].includes(e.type) && store.tagsOf(e).length);

/** id -> number of things the tag is applied to (tags may be applied to tags too). */
export function tagCounts() {
  const n = new Map();
  for (const e of tagged()) for (const t of store.tagsOf(e)) n.set(t, (n.get(t) || 0) + 1);
  return n;
}

/** Font size in rem for a tag with count ``c``, on a log scale between the least and most used. */
export function cloudSize(c, max) {
  return 0.85 + 1.5 * (Math.log(c + 1) / Math.log(max + 1));
}

function cloud(tags, counts) {
  const max = Math.max(1, ...tags.map((t) => counts.get(t.id) || 0));
  return h('div', { class: 'tag-cloud' }, tags.map((t, i) => {
    const c = counts.get(t.id) || 0;
    return h('a', { href: `#/tag/${t.id}`, class: `cloud-tag c${i % 5}`, style: { fontSize: `${cloudSize(c, max).toFixed(2)}rem`, opacity: c ? 1 : 0.65 }, title: `${c} item${c === 1 ? '' : 's'}` }, `#${t.name}`);
  }));
}

function outline(tags, counts) {
  const kids = new Map();
  for (const t of tags) for (const p of t.tags || []) (kids.get(p) || kids.set(p, []).get(p)).push(t);
  const ids = new Set(tags.map((t) => t.id));
  const roots = tags.filter((t) => !(t.tags || []).some((p) => ids.has(p)));
  const node = (t, seen) => h('li', link(`/tag/${t.id}`, `#${t.name}`), h('small', ` ${counts.get(t.id) || 0}`),
    kids.get(t.id)?.length && !seen.has(t.id) ? h('ul', { class: 'plain tag-outline' }, kids.get(t.id).sort((a, b) => a.name.localeCompare(b.name)).map((k) => node(k, new Set(seen).add(t.id)))) : null);
  return h('ul', { class: 'plain tag-outline' }, roots.sort((a, b) => a.name.localeCompare(b.name)).map((t) => node(t, new Set())));
}

export async function tagsView(ctx) {
  ctx.live();
  const tags = store.all('tag').sort((a, b) => a.name.localeCompare(b.name));
  const counts = tagCounts();
  let mode = sessionStorage.getItem('tagMode') || 'cloud';
  let filter = '';
  const box = h('div');
  const draw = () => {
    clear(box);
    const shown = tags.filter((t) => t.name.toLowerCase().includes(filter));
    if (!shown.length) box.append(h('p', { class: 'muted' }, tags.length ? 'No tags match.' : ''));
    else if (mode === 'cloud') box.append(cloud(shown, counts));
    else if (mode === 'tree') box.append(outline(shown, counts));
    else box.append(h('ul', { class: 'plain' }, shown.sort((a, b) => (counts.get(b.id) || 0) - (counts.get(a.id) || 0) || a.name.localeCompare(b.name))
      .map((t) => h('li', { style: { padding: '.2rem 0' } }, link(`/tag/${t.id}`, `#${t.name}`), h('small', ` · ${counts.get(t.id) || 0} item${counts.get(t.id) === 1 ? '' : 's'}`)))));
  };
  const search = h('input', { type: 'search', placeholder: 'find a tag…', 'aria-label': 'find a tag', oninput: (e) => { filter = e.target.value.trim().toLowerCase(); draw(); } });
  draw();
  return h('div',
    pageHeader('Tags', btn('+ New tag', async () => { const n = await promptDialog('Tag name', ''); if (n) { const t = await store.save(store.make('tag', { name: n.replace(/^#/, '') })); navigate(`/tag/${t.id}`); } }, 'primary')),
    h('p', { class: 'muted' }, 'Tags label recipes, meals and more, and can themselves be tagged to build groups (put #thanksgiving and #christmas under #holidays). Bigger means used more often.'),
    tags.length ? h('div', { class: 'row' }, search, chips([['cloud', 'Cloud'], ['tree', 'Hierarchy'], ['list', 'A–Z by use']], { selected: [mode], multi: false, onToggle: ([v]) => { mode = v; sessionStorage.setItem('tagMode', v); draw(); } })) : null,
    tags.length ? h('div', { class: 'card' }, box) : empty('No tags yet. Add tags on any recipe or meal, or make one here.'));
}

export async function tagView(ctx, id) {
  const t = store.get(id);
  if (!t || t.type !== 'tag') return empty('Tag not found.', link('/tags', 'All tags'));
  ctx.live();
  const allTags = store.all('tag');
  const parents = store.tagsOf(t).map((p) => store.get(p)).filter(Boolean);
  const children = allTags.filter((x) => store.tagsOf(x).includes(id)).sort((a, b) => a.name.localeCompare(b.name));
  const counts = tagCounts();

  const direct = tagged().filter((e) => e.type !== 'tag' && store.tagsOf(e).includes(id));
  const via = new Map();
  const walk = (tid, seen) => {
    for (const c of allTags.filter((x) => store.tagsOf(x).includes(tid) && !seen.has(x.id))) {
      seen.add(c.id);
      for (const e of tagged().filter((e2) => e2.type !== 'tag' && store.tagsOf(e2).includes(c.id))) if (!direct.includes(e)) via.set(e.id, { e, through: c });
      walk(c.id, seen);
    }
  };
  walk(id, new Set([id]));
  const items = [...direct.map((e) => ({ e })), ...via.values()];

  // other tags that appear together with this one: a way to hop sideways through the items
  const related = new Map();
  for (const { e } of items) for (const x of store.tagsOf(e)) if (x !== id && store.get(x)) related.set(x, (related.get(x) || 0) + 1);
  const relTags = [...related].filter(([x]) => !children.some((c) => c.id === x) && !parents.some((p) => p.id === x)).sort((a, b) => b[1] - a[1]).slice(0, 14);

  let typeFilter = [];
  const list = h('div');
  const draw = () => {
    clear(list);
    const rows = items.filter((x) => !typeFilter.length || typeFilter.includes(x.e.type));
    if (!rows.length) { list.append(h('p', { class: 'muted' }, 'Nothing is tagged with this yet.')); return; }
    list.append(h('ul', { class: 'plain' }, rows.sort((a, b) => entityName(a.e).localeCompare(entityName(b.e))).map(({ e, through }) =>
      h('li', { class: 'with-icon', style: { padding: '.3rem 0', borderBottom: '1px solid var(--line)' } }, icon(e, { size: 34 }),
        h('span', { class: 'grow' }, routeFor(e) ? link(`/${routeFor(e)}/${e.id}`, entityName(e)) : entityName(e), through ? h('small', ` via #${through.name}`) : ''),
        badge(TYPE_LABEL[e.type])))));
  };
  const typesPresent = [...new Set(items.map((x) => x.e.type))];
  draw();
  return h('div', h('p', link('/tags', '← All tags')),
    pageHeader(`#${t.name}`, btn('Rename', async () => { const n = await promptDialog('Tag name', t.name); if (n) await store.save({ ...store.get(id), name: n.replace(/^#/, '') }); }),
      btn('Share…', () => navigate(`/share?entity=${id}`)),
      btn('Delete', async () => { if (await confirmDialog(`Delete tag #${t.name}? Items keep their other tags.`, { ok: 'Delete', danger: true })) { for (const e of store.allIncludingDeleted().filter((x) => !x.catalog && x.tags?.includes(id))) await store.save({ ...e, tags: e.tags.filter((x) => x !== id) }); for (const g of store.all('tagging').filter((x) => x.applied?.includes(id))) await store.setOverlayTags(g.target, g.applied.filter((x) => x !== id)); await store.remove(id); navigate('/tags'); } }, 'danger')),
    parents.length ? h('p', { class: 'meta' }, 'Part of: ', parents.map((p, i) => [i ? ', ' : '', link(`/tag/${p.id}`, `#${p.name}`)])) : null,
    section('Tag this tag', tagChips(t, { editable: true, onChange: (tags) => store.save({ ...store.get(id), tags }) })),
    children.length ? section(`Sub-tags (${children.length})`, cloud(children, counts)) : null,
    section(`Tagged items (${items.length})`, h('div', {}, typesPresent.length > 1 ? chips(typesPresent.map((x) => [x, TYPE_LABEL[x]]), { selected: [], onToggle: (v) => { typeFilter = v; draw(); } }) : null, list)),
    relTags.length ? section('Often together with', h('div', { class: 'tag-cloud' }, relTags.map(([x, n]) => h('a', { href: `#/tag/${x}`, class: 'cloud-tag c2', style: { fontSize: '.95rem' } }, `#${store.get(x).name}`, h('small', ` ${n}`))))) : null);
}
