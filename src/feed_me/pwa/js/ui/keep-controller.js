// Keeping: copying what someone shared with me, or something I opened from Available, into my own catalogs (pwa.md 11.3).  Asks first, saying what comes along
// and what is treated as the same as something I already have; nothing is copied until the person agrees.
import { planKeep, keep, picksFromTree } from '../store/adopt.js';

export function createKeepController({ getStore, view, draw, afterKeep }) {
  const c = () => view.keep;
  view.keep = null;

  async function ask(label, picks) {
    const store = getStore();
    view.keep = { label, picks, plan: null, folder: '', follow: false, working: false, error: '', result: null };
    draw();
    try {
      const plan = await planKeep(store, picks);
      if (!plan.chosen.length) throw new Error('none of it is on this device yet');
      c().plan = plan;
    } catch (e) { c().error = e.message; }
    draw();
  }

  const actions = {
    /** A recipe (or any item) I am looking at: keep every version of it that is here. */
    async keepItem(page) {
      const store = getStore();
      const vids = (await store.db.scan('versions', { index: 'lid', lower: page.lid, upper: page.lid })).map(v => v.vid);
      await ask(page.name, [{ lid: page.lid, vids, path: [] }]);
    },
    /** A share, or one folder or entry of it: `trail` is the folders above it, which are recreated so the structure it came with is kept. */
    async keepShared(label, nodes, trail = []) { await ask(label, picksFromTree(nodes, trail)); },
    set(patch) { Object.assign(c(), patch); draw(); },
    cancel() { view.keep = null; draw(); },
    async confirm() {
      const k = c();
      if (!k || !k.plan || k.working) return;
      k.working = true; k.error = ''; draw();
      try {
        const folder = k.folder.split('/').map(s => s.trim()).filter(Boolean);
        k.result = await keep(getStore(), k.plan, { catalog: 'Mine', folder, follow: k.follow });
        await afterKeep();
      } catch (e) { k.error = e.message; }
      k.working = false; draw();
    },
  };
  return actions;
}
