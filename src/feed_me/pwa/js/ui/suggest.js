// "Suggest for the catalog": the checkbox and slug entry shared by the recipe editor and the meal/batch details.
//
// A suggestion is just a `suggest: {slug}` field on the item.  When it is synced the server queues it for its admin to
// review (and fills in who suggested it); unchecking the box withdraws a suggestion that has not been reviewed yet.
import * as sync from '../sync.js';
import * as catalog from '../catalog.js';
import { h, slug as washSlug } from '../util.js';
import { field } from './common.js';

export const SLUG_RE = /^[a-z0-9]+(-[a-z0-9]+)*$/;

let known = null; // ids of the built-in catalog, fetched once
async function catalogIds() {
  if (!known) {
    try { known = new Set((await catalog.fetchIndex()).items.map((i) => i.id)); } catch { known = new Set(); }
  }
  return known;
}

/** Why ``slug`` cannot be used for an item of ``type`` ('' when it is fine). */
export async function slugProblem(type, slug) {
  if (!SLUG_RE.test(slug) || slug.length > 60) return 'Use lowercase letters, digits and single hyphens (at most 60 characters).';
  const ids = await catalogIds();
  // meals and batches share one folder of files, so they share names
  const kinds = type === 'recipe' ? ['recipe'] : ['meal', 'batch'];
  return kinds.some((k) => ids.has(`cat:${k}:${slug}`)) ? 'The built-in catalog already has an item with this name.' : '';
}

/**
 * Returns {node, nameChanged(), problem()} or null when this device is not linked to a server (nothing to suggest to).
 * ``draft.suggest`` is kept up to date; it is deleted when the box is unchecked.  ``getName`` gives the item's current name.
 */
export function suggestField(draft, { type, getName }) {
  if (!sync.isLinked()) return null;
  const st = { on: !!draft.suggest, touched: !!draft.suggest?.slug };
  const msg = h('small', { class: 'meta' });
  const input = h('input', { type: 'text', class: 'wide', value: draft.suggest?.slug || '', placeholder: 'file-name-for-the-catalog', autocapitalize: 'off', spellcheck: false, 'aria-label': 'catalog slug',
    oninput: () => { st.touched = true; set(input.value.trim()); } });
  const box = h('div', { hidden: !st.on }, field('Slug (the catalog file name)', input), msg);
  async function show() {
    const v = draft.suggest?.slug || '';
    const p = await slugProblem(type, v);
    msg.textContent = p || 'This name is free. The maintainer may still change it.';
    msg.classList.toggle('pill-warn', !!p);
  }
  function set(v) { draft.suggest = { ...(draft.suggest || {}), slug: v }; show(); }
  const cb = h('input', { type: 'checkbox', checked: st.on, onchange: (e) => {
    st.on = e.target.checked;
    box.hidden = !st.on;
    if (!st.on) { delete draft.suggest; return; }
    if (!st.touched) input.value = washSlug(getName());
    set(input.value.trim());
  } });
  if (st.on) show();
  const by = draft.suggest?.by ? ` (suggested by ${draft.suggest.by}${draft.suggest.via === 'llm' ? ' through the assistant' : ''})` : '';
  return {
    node: h('div', { class: 'card' },
      h('label', { class: 'row' }, cb, h('span', `Suggest for the feed-me catalog${by}`)),
      h('small', { class: 'meta' }, 'Offers this to the server’s maintainer to add to the built-in catalog for everyone. You keep your own copy either way.'), box),
    /** Call when the name changes: until you edit the slug yourself it follows the name. */
    nameChanged() { if (st.on && !st.touched) { input.value = washSlug(getName()); set(input.value); } },
    /** Text to show when the slug blocks saving, else ''. Only checks the format (the server settles clashes). */
    problem() { return st.on && (!SLUG_RE.test(draft.suggest?.slug || '') || draft.suggest.slug.length > 60) ? 'The catalog slug needs lowercase letters, digits and single hyphens.' : ''; },
  };
}
