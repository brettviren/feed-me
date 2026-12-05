// The catalog editor's side of the app: which catalog and folder is open, which row is being changed, and the edits (docs/design/pwa.md 10.4, menus-and-editing.md 5).
// The edits themselves are store/catalogs.js; this file decides what to show and tells the person when something cannot be done.
import * as C from '../store/catalogs.js';
import { href } from './router.js';

export function createCatalogController({ getStore, view, draw, changed }) {
  const fresh = () => ({ status: 'loading', list: [], cat: null, folder: null, trail: [], rows: [], paths: [], editing: null, adding: null, error: '', ref: null });
  view.catalog = fresh();
  const s = () => view.catalog;

  /** Show the list of my catalogs (`ref` null) or one catalog and folder (`ref` the catalog's slug, `slugs` the folders below it). */
  async function load(ref = null, slugs = []) {
    const store = getStore();
    if (!store) return;
    const keep = { editing: s().editing, error: s().error };
    view.catalog = { ...fresh(), ...keep, ref };
    try {
      const list = await C.listCatalogs(store);
      view.catalog.list = list;
      if (ref) {
        const cat = list.find(c => c.slug === ref || c.id === ref);
        if (!cat) { view.catalog.status = 'missing'; return draw(); }
        const folder = C.folderBySlugs(cat, slugs);
        if (!folder) { view.catalog.status = 'missing'; return draw(); }
        const names = [], all = (cat.items || []).filter(i => !i.deleted), by = new Map(all.map(i => [i.eid, i]));
        const slugOf = C.folderSlugs(all);
        for (let f = folder.eid ? folder : null; f; f = f.parent ? by.get(f.parent) : null) names.unshift({ eid: f.eid, name: f.name, slug: slugOf.get(f.eid) });
        Object.assign(view.catalog, { cat, folder, trail: names, rows: await C.level(store, cat, folder.eid), paths: C.folderPaths(cat) });
      }
      view.catalog.status = 'ready';
    } catch (e) { view.catalog.status = 'error'; view.catalog.error = e.message; }
    draw();
  }

  /** Do an edit, say why if it cannot be done, and show the result. */
  async function edit(fn, { stay = true } = {}) {
    s().error = '';
    try { await fn(getStore()); } catch (e) { s().error = e instanceof C.CatalogError ? e.message : `Could not save: ${e.message}`; draw(); return false; }
    s().editing = null; s().adding = null;
    await changed();
    return true;
  }

  const here = () => s().cat && s().cat.name;
  const actions = {
    load,
    edit: eid => { s().editing = s().editing === eid ? null : eid; s().adding = null; s().error = ''; draw(); },
    adding: what => { s().adding = s().adding === what ? null : what; s().editing = null; s().error = ''; draw(); },

    newCatalog: name => edit(async store => { const n = name.trim(); if (!n) throw new C.CatalogError('a catalog needs a name'); if ((await C.listCatalogs(store)).some(c => c.name === n)) throw new C.CatalogError(`there is already a catalog named ${n}`); await C.ensureCatalog(store, n); }),
    newFolder: name => edit(store => { if (!name.trim()) throw new C.CatalogError('a folder needs a name'); return C.addFolder(store, name.trim(), s().folder.eid, here()); }),
    renameHere: name => edit(async store => {
      const n = name.trim();
      if (!n) throw new C.CatalogError('a name is needed');
      if (s().folder.eid) await C.renameFolder(store, s().folder.eid, n, here()); else await C.renameCatalog(store, s().cat.slug, n);
    }),
    move: (eid, folder) => edit(store => C.move(store, eid, folder || null, here())),
    remove: eid => edit(store => C.removeItem(store, eid, here())),
    /** Remove the folder that is open, with what is in it, and go up one level. */
    removeHere: async () => {
      const cat = s().cat, up = href('catalog', cat.slug, ...s().trail.slice(0, -1).map(f => f.slug));
      const eid = s().folder.eid;
      if (await edit(store => C.removeItem(store, eid, cat.name))) location.hash = up;
    },
    follow: (eid, on) => edit(store => C.setFollow(store, eid, on, here())),

    /** From an item's page: file one of my lineages in a catalog, under a path of folder names (made if they are new). */
    file: (lid, catalog, path) => edit(async store => {
      const cat = (catalog || 'Mine').trim() || 'Mine';
      await C.fileMany(store, [lid], path.split('/').map(p => p.trim()).filter(Boolean), cat);
    }),
    unfile: (eid, catalog) => edit(store => C.removeItem(store, eid, catalog)),
  };
  return actions;
}
