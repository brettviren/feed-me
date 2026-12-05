// A short piece of text around the first match, as parts a page can print safely: [{text, mark}] (no markup is ever built from text).
import { fold } from './text.js';

const WORD = /[\p{L}\p{N}]+/gu;

/**
 * @param {Record<string, string>} fields  name, title, description, text: the first with a match is used
 * @param {{tokens: string[], prefix: boolean}[]} wanted  the operands that were searched for
 * @param {number} [around]  how many words to keep on each side of the first match
 */
export function snippet(fields, wanted, around = 7) {
  const hit = (word, op) => op.tokens.some((t, i) => (op.prefix && i === op.tokens.length - 1 ? word.startsWith(t) : word === t));
  const matches = w => wanted.some(op => hit(fold(w), op));
  for (const field of ['name', 'title', 'description', 'text']) {
    const text = fields[field] || '';
    const words = [...text.matchAll(WORD)];
    const first = words.findIndex(m => matches(m[0]));
    if (first < 0) continue;
    const from = Math.max(0, first - around), to = Math.min(words.length - 1, first + around);
    const start = from === 0 ? 0 : words[from].index, end = words[to].index + words[to][0].length;
    const parts = [];
    let at = start;
    if (from > 0) parts.push({ text: '…', mark: false });
    for (let i = from; i <= to; i++) {
      const w = words[i];
      if (w.index > at) parts.push({ text: text.slice(at, w.index), mark: false });
      parts.push({ text: w[0], mark: matches(w[0]) });
      at = w.index + w[0].length;
    }
    if (end < text.length && to < words.length - 1) parts.push({ text: '…', mark: false });
    return parts;
  }
  return [];
}
