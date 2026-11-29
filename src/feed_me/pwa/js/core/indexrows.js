// The derived index rows of a version body: words, what it uses, its tags, and the numbers search sorts and filters by.
// Pure.  Port of feed_me/indexing.py (index_rows, search_text) for the tables the PWA keeps: terms, uses, tags, facts.

import { tokens } from './text.js';
import { totalTime } from './facts.js';

/** Bump when what these functions produce changes: the stored index is then rebuilt on the next open (store/migrations.js). */
export const INDEX_VERSION = 2;

export const FIELD_WEIGHT = { name: 10, title: 5, description: 2, text: 1 };

/** `{name, title, description, text}` for the word index: `text` gathers step text, step and food descriptions, and notes. */
export function searchText(body) {
  const steps = body.steps || [], foods = body.foods || [];
  const parts = steps.filter(s => 'text' in s).map(s => s.text);
  parts.push(...[...steps, ...foods].filter(s => 'description' in s).map(s => s.description));
  if ('notes' in body) parts.push(body.notes);
  return { name: body.name || '', title: body.title || '', description: body.description || '', text: parts.join('\n') };
}

/**
 * @returns {{terms: {term: string, field: string, n: number}[], uses: object[], tags: string[], facts: object|null}}
 *  `uses`: one row per ingredient food and per equipment allocation: `{kind, ref, pkey, v, u}`.
 *  `facts`: the numbers a recipe or menu's own body gives (`time`, `active`, `steps`); null for other types.
 */
export function indexRows(body) {
  const counts = new Map();
  for (const [field, text] of Object.entries(searchText(body))) {
    for (const term of tokens(text)) {
      const key = `${field}\0${term}`;
      counts.set(key, (counts.get(key) || 0) + 1);
    }
  }
  const terms = [...counts].map(([key, n]) => { const [field, term] = key.split('\0'); return { term, field, n }; });
  const uses = [];
  for (const f of body.foods || []) {
    if (typeof f.ingredient === 'string') uses.push({ kind: 'ingredient', ref: f.ingredient, pkey: f.pkey, v: f.qty ? f.qty.v : null, u: f.qty ? f.qty.u : null });
  }
  for (const s of body.steps || []) {
    for (const a of s.equipment || []) if (typeof a.equipment === 'string') uses.push({ kind: 'equipment', ref: a.equipment, pkey: `${s.pkey}/${a.akey}`, v: null, u: null });
  }
  const facts = body.type === 'recipe' || body.type === 'menu'       // a menu's own time is not its meal's: the search reads its members for that
    ? { time: totalTime(body), active: (body.steps || []).reduce((n, s) => n + (s.active || 0), 0), steps: (body.steps || []).filter(s => !s.auto).length }
    : null;
  return { terms, uses, tags: [...new Set(body.tags || [])], facts };
}
