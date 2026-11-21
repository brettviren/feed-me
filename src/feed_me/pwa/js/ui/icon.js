// Pictures: the generated drawing of an item, or the user's own photo when they chose one.
import * as store from '../store.js';
import * as sync from '../sync.js';
import { drawing } from '../art.js';
import { expandPlan } from '../shopping.js';
import { h } from '../util.js';

export const PHOTO_TYPES = new Set(['ingredient', 'recipe', 'meal', 'batch', 'equipment']);

const expand = (set) => {
  const seen = new Set();
  return expandPlan([set.id], store.lookup, 1).map((p) => p.recipe).filter((r) => !seen.has(r.id) && seen.add(r.id));
};

/** A "cover" is a note with a photo that stands in for the drawing: mine first, else the newest. */
export function coverRef(id) {
  const me = store.state.user || 'local';
  const covers = store.notesFor(id).filter((n) => n.cover && n.photo);
  covers.sort((a, b) => (a.owner === me ? 0 : 1) - (b.owner === me ? 0 : 1) || (b.updated || '').localeCompare(a.updated || ''));
  return covers[0]?.photo || null;
}

export const drawingSvg = (ent, size = 64) => drawing(ent, store.lookup, { size, expand });

const urlCache = new Map();

/** An icon element for an entity.  Shows the drawing at once; swaps in the photo when it is available. */
export function icon(ent, { size = 40, cls = '' } = {}) {
  const el = h('span', { class: `ico ${cls}`, style: { width: `${size}px`, height: `${size}px` } });
  if (!ent) return el;
  const ref = PHOTO_TYPES.has(ent.type) ? coverRef(ent.id) : null;
  const showDrawing = () => { el.innerHTML = drawingSvg(ent, size); };
  const showPhoto = (url) => { el.innerHTML = ''; el.append(h('img', { src: url, alt: ent.name || '', loading: 'lazy' })); el.classList.add('photo'); };
  if (ref) {
    if (urlCache.has(ref)) { showPhoto(urlCache.get(ref)); return el; }
    showDrawing();
    sync.blobUrl(ref).then((u) => { if (u) { urlCache.set(ref, u); showPhoto(u); } });
  } else showDrawing();
  return el;
}

export async function setCover(target, file) {
  const ref = await sync.putBlob(file);
  const me = store.state.user || 'local';
  for (const n of store.notesFor(target.id).filter((x) => x.cover && x.owner === me)) await store.remove(n.id);
  return store.save(store.make('note', { target: target.id, cover: true, text: '', photo: ref }));
}

export async function clearCover(target) {
  const me = store.state.user || 'local';
  for (const n of store.notesFor(target.id).filter((x) => x.cover && x.owner === me)) await store.remove(n.id);
}

export const hasMyCover = (target) => store.notesFor(target.id).some((n) => n.cover && n.owner === (store.state.user || 'local'));
