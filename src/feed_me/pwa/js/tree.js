// "My food": a user-defined folder tree.  Pure functions over folder entities.
//
// A folder is {type:'folder', name, parent: folderId|null, order, entries:[...], members:[...]}.
// An entry is {id, kind:'entity'|'search'|'constraint', ref?, name?, query?, updated, deleted?}.
// Entries live inside the folder so that two devices adding to one folder merge cleanly.

export const liveEntries = (f) => (f?.entries || []).filter((e) => !e.deleted);

/** Everything a folder points at (so sharing the folder shares these too). */
export const membersOf = (entries) => [...new Set((entries || []).filter((e) => !e.deleted && e.ref && (e.kind === 'entity' || e.kind === 'constraint')).map((e) => e.ref))];

const byOrder = (a, b) => (a.order ?? 0) - (b.order ?? 0) || String(a.name).localeCompare(String(b.name));

/** Roots with nested `children`, cycles and orphans handled (an orphan becomes a root). */
export function buildTree(folders) {
  const live = folders.filter((f) => !f.deleted);
  const byId = new Map(live.map((f) => [f.id, f]));
  const kids = new Map();
  const roots = [];
  for (const f of live) {
    let p = f.parent && byId.has(f.parent) ? f.parent : null;
    if (p && wouldCycle(f.id, p, byId)) p = null;
    if (p) (kids.get(p) || kids.set(p, []).get(p)).push(f);
    else roots.push(f);
  }
  const node = (f) => ({ folder: f, children: (kids.get(f.id) || []).sort(byOrder).map(node) });
  return roots.sort(byOrder).map(node);
}

/** Would making ``parent`` the parent of ``id`` create a loop? */
export function wouldCycle(id, parent, byId) {
  let cur = parent;
  const seen = new Set();
  while (cur) {
    if (cur === id) return true;
    if (seen.has(cur)) return true;
    seen.add(cur);
    cur = byId.get(cur)?.parent;
  }
  return false;
}

export function pathOf(folder, byId) {
  const names = [];
  const seen = new Set();
  for (let f = folder; f && !seen.has(f.id); f = byId.get(f.parent)) {
    seen.add(f.id);
    names.unshift(f.name);
  }
  return names;
}

/** Flat list of [folder, depth] in display order, for "choose a folder" menus. */
export function flatten(tree, depth = 0, out = []) {
  for (const n of tree) {
    out.push([n.folder, depth]);
    flatten(n.children, depth + 1, out);
  }
  return out;
}

/** Every place an entity appears in the tree: [{folder, entry}]. */
export function locate(entityId, folders) {
  const out = [];
  for (const f of folders) if (!f.deleted) for (const e of liveEntries(f)) if (e.kind === 'entity' && e.ref === entityId) out.push({ folder: f, entry: e });
  return out;
}

/** The ids of ``id`` and all folders below it. */
export function subtreeIds(id, folders) {
  const out = new Set([id]);
  let grew = true;
  while (grew) {
    grew = false;
    for (const f of folders) if (!f.deleted && f.parent && out.has(f.parent) && !out.has(f.id)) { out.add(f.id); grew = true; }
  }
  return out;
}

export function countItems(node) {
  return liveEntries(node.folder).length + node.children.reduce((s, c) => s + countItems(c), 0);
}
