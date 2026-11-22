// Shared UI building blocks.
import * as store from '../store.js';
import { h, clear, uniq } from '../util.js';
import { entityName, TYPE_LABEL, isSet } from '../model.js';
import { search } from '../search.js';
import { icon } from './icon.js';

export const $ = (sel, root = document) => root.querySelector(sel);

export function navigate(path) {
  if (location.hash === '#' + path) window.dispatchEvent(new HashChangeEvent('hashchange'));
  else location.hash = path;
}
export const link = (path, ...kids) => h('a', { href: '#' + path }, ...kids);

// --- toast -----------------------------------------------------------------------------------
export function toast(msg, kind = '') {
  let box = $('#toasts');
  if (!box) {
    box = h('div', { id: 'toasts', role: 'status', 'aria-live': 'polite' });
    document.body.append(box);
  }
  const t = h('div', { class: `toast ${kind}` }, msg);
  box.append(t);
  setTimeout(() => t.remove(), kind === 'error' ? 6000 : 2800);
}

// --- dialogs ------------------------------------------------------------------------------------
export function dialog({ title, body, actions = [], wide = false, onClose }) {
  return new Promise((resolve) => {
    const dlg = h('dialog', { class: wide ? 'wide' : '' });
    const close = (val) => {
      dlg.close();
      dlg.remove();
      onClose?.();
      resolve(val);
    };
    dlg.append(
      h('form', { method: 'dialog', onsubmit: (e) => e.preventDefault() },
        title && h('h2', title),
        h('div', { class: 'dlg-body' }, body),
        h('div', { class: 'dlg-actions' }, actions.map((a) =>
          h('button', { type: 'button', class: `btn ${a.cls || ''}`, onclick: async () => {
            const v = a.onclick ? await a.onclick() : a.value;
            if (v !== false) close(a.value ?? v);
          } }, a.label)))),
    );
    dlg.addEventListener('cancel', (e) => { e.preventDefault(); close(undefined); });
    document.body.append(dlg);
    dlg.showModal();
    const first = dlg.querySelector('input,select,textarea');
    first?.focus();
  });
}

export const confirmDialog = (msg, { ok = 'OK', danger = false, title = '' } = {}) =>
  dialog({ title, body: h('p', msg), actions: [{ label: 'Cancel', value: false }, { label: ok, value: true, cls: danger ? 'danger' : 'primary' }] });

export async function promptDialog(label, value = '', { multiline = false, ok = 'OK', placeholder = '' } = {}) {
  const input = multiline ? h('textarea', { rows: 6, value, placeholder }) : h('input', { type: 'text', value, placeholder });
  const res = await dialog({
    body: h('label', { class: 'field' }, h('span', label), input),
    actions: [{ label: 'Cancel', value: null }, { label: ok, cls: 'primary', onclick: () => input.value }],
  });
  return res ?? null;
}

// --- small controls --------------------------------------------------------------------------------
export const btn = (label, onclick, cls = '', attrs = {}) => h('button', { type: 'button', class: `btn ${cls}`, onclick, ...attrs }, label);

export function field(label, input, hint) {
  return h('label', { class: 'field' }, h('span', label), input, hint && h('small', hint));
}

/** Options are values or [value, label] or [value, label, group]; consecutive options with the same group share an <optgroup>. */
export function select(options, value, onchange, attrs = {}) {
  const children = [];
  let group = null;
  let groupLabel;
  for (const o of options) {
    const [v, l, g] = Array.isArray(o) ? o : [o, o];
    const opt = h('option', { value: v, selected: v === value }, l);
    if (!g) { children.push(opt); group = null; continue; }
    if (g !== groupLabel || !group) { group = h('optgroup', { label: g }); groupLabel = g; children.push(group); }
    group.append(opt);
  }
  return h('select', { onchange: (e) => onchange?.(e.target.value), ...attrs }, children);
}

export function chips(items, { selected = [], onToggle, multi = true } = {}) {
  const sel = new Set(selected);
  return h('div', { class: 'chips' }, items.map((it) => {
    const [v, l] = Array.isArray(it) ? it : [it, it];
    return h('button', {
      type: 'button', class: `chip ${sel.has(v) ? 'on' : ''}`, 'aria-pressed': sel.has(v),
      onclick: (e) => {
        if (multi) sel.has(v) ? sel.delete(v) : sel.add(v);
        else { sel.clear(); sel.add(v); }
        e.currentTarget.parentNode.querySelectorAll('.chip').forEach((c, i) => {
          const val = Array.isArray(items[i]) ? items[i][0] : items[i];
          c.classList.toggle('on', sel.has(val));
          c.setAttribute('aria-pressed', sel.has(val));
        });
        onToggle?.([...sel], v);
      },
    }, l);
  }));
}

export function stars(value, onchange, { label = '' } = {}) {
  const wrap = h('span', { class: 'stars', role: 'radiogroup', 'aria-label': label });
  const draw = (v) => {
    clear(wrap);
    for (let i = 1; i <= 5; i++) {
      wrap.append(h('button', {
        type: 'button', class: i <= (v || 0) ? 'star on' : 'star', role: 'radio', 'aria-checked': i === v, 'aria-label': `${i} of 5`,
        onclick: () => { value = i === value ? null : i; draw(value); onchange?.(value); },
      }, '★'));
    }
  };
  draw(value);
  return wrap;
}

export const starText = (v) => (v == null ? '–' : '★'.repeat(Math.round(v)) + '☆'.repeat(5 - Math.round(v)));

export function badge(text, cls = '') {
  return h('span', { class: `badge ${cls}` }, text);
}

export const dietBadge = (diet) => badge(diet, `diet-${diet}`);

export function empty(msg, ...actions) {
  return h('div', { class: 'empty' }, h('p', msg), actions.length ? h('div', { class: 'row' }, actions) : null);
}

export function section(title, content, actions) {
  return h('section', { class: 'card' }, h('header', { class: 'card-h' }, h('h2', title), actions), content);
}

export function pageHeader(title, ...actions) {
  return h('div', { class: 'page-h' }, h('h1', title), h('div', { class: 'row' }, actions));
}

/**
 * Tag chips for an entity.  ``editable`` edits ``ent.tags`` directly.  ``overlay`` is for things you cannot edit (catalog
 * recipes, other people's): its own tags are shown fixed, and the ones you add are kept in a separate tagging entity.
 */
export function tagChips(ent, { editable = false, overlay = false, onChange } = {}) {
  const wrap = h('div', { class: 'tags' });
  let mine = overlay ? [...store.overlayTags(ent.id)] : null;
  const ids = () => (overlay ? [...new Set([...(ent.tags || []), ...mine])] : ent.tags || []);
  const set = (next) => {
    if (overlay) { mine = next; store.setOverlayTags(ent.id, mine); } else ent.tags = next;
    draw();
    onChange?.(next);
  };
  const draw = () => {
    clear(wrap);
    for (const id of ids()) {
      const t = store.get(id);
      if (!t) continue;
      const removable = overlay ? mine.includes(id) : editable;
      wrap.append(h('span', { class: 'tag' },
        link(`/tag/${id}`, '#', t.name),
        removable && h('button', { type: 'button', class: 'x', 'aria-label': `remove tag ${t.name}`, onclick: () => set((overlay ? mine : ent.tags).filter((x) => x !== id)) }, '×')));
    }
    if (editable || overlay) {
      const input = h('input', { type: 'text', placeholder: 'add tag…', list: 'taglist', class: 'tag-input' });
      const add = async () => {
        const name = input.value.trim().replace(/^#/, '');
        input.value = ''; // so the blur/change that follows a redraw cannot add it twice
        if (!name) return;
        let tag = store.all('tag').find((t) => t.name.toLowerCase() === name.toLowerCase());
        if (!tag) tag = await store.save(store.make('tag', { name }));
        if (!ids().includes(tag.id)) set([...(overlay ? mine : ent.tags || []), tag.id]);
      };
      input.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); add(); } });
      input.addEventListener('change', add);
      wrap.append(input, h('datalist', { id: 'taglist' }, store.all('tag').map((t) => h('option', { value: t.name }))));
    }
  };
  draw();
  return wrap;
}

// --- entity picker ---------------------------------------------------------------------------------------
/** Modal search-and-choose over recipes/sets.  Resolves with an array of ids (or undefined if cancelled). */
export async function pickEntities({ title = 'Choose', types = ['recipe'], multi = true, exclude = [], selected = [] } = {}) {
  const chosen = new Set(selected);
  const list = h('div', { class: 'picker-list' });
  const q = h('input', { type: 'search', placeholder: 'search recipes, tags, ingredients…', autofocus: true });
  const ctx = () => ({ lookup: store.lookup, haveRefs: store.haveRefs(), equipOwned: store.equipmentOwned(), ratings: store.all('rating'), instances: store.all('instance'), now: Date.now(), tagName: store.tagName, tagsOf: store.tagsOf });
  const pool = () => types.flatMap((t) => store.all(t)).filter((e) => !exclude.includes(e.id));
  const draw = () => {
    clear(list);
    const rows = q.value.trim() ? search(pool(), q.value, ctx()) : pool().sort((a, b) => entityName(a).localeCompare(entityName(b)));
    for (const e of rows.slice(0, 80)) {
      list.append(h('label', { class: 'pick-row' },
        h('input', { type: multi ? 'checkbox' : 'radio', name: 'pick', checked: chosen.has(e.id), onchange: (ev) => {
          if (!multi) chosen.clear();
          ev.target.checked ? chosen.add(e.id) : chosen.delete(e.id);
        } }),
        icon(e, { size: 30 }),
        h('span', { class: 'grow' }, entityName(e), e.course ? h('small', ` · ${e.course}`) : isSet(e) ? h('small', ` · ${TYPE_LABEL[e.type]}`) : ''),
        e.diet && dietBadge(e.diet)));
    }
    if (!rows.length) list.append(h('p', { class: 'muted' }, 'Nothing matches.'));
  };
  q.addEventListener('input', draw);
  draw();
  return dialog({
    title, wide: true, body: [q, list],
    actions: [{ label: 'Cancel', value: undefined }, { label: multi ? 'Add selected' : 'Choose', cls: 'primary', onclick: () => [...chosen] }],
  });
}

export function photoInput(onfile, label = 'Add photo') {
  const inp = h('input', { type: 'file', accept: 'image/*', capture: 'environment', hidden: true, onchange: (e) => e.target.files[0] && onfile(e.target.files[0]) });
  return h('span', {}, inp, btn(label, () => inp.click()));
}

export const metaLine = (...parts) => h('p', { class: 'meta' }, uniq(parts.flat().filter(Boolean)).join(' · '));
