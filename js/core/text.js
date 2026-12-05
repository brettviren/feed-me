// Text handling shared by the index and the query: how words are found, how names are compared, how durations are read and shown.
// The same rules as feed_me/reconcile.py (normalize_name), feed_me/textcodec.py (durations) and the store's FTS5 tokenizer
// (unicode61: letters and digits, lower case, accents removed).  DOM-free.

/** A word as the index keeps it: lower case, accents removed. */
export const fold = w => w.normalize('NFD').replace(/\p{M}+/gu, '').toLowerCase();

/** The words of a text, folded, in order.  Anything that is not a letter or a digit separates words. */
export const tokens = text => (String(text).normalize('NFC').match(/[\p{L}\p{N}]+/gu) || []).map(fold);

const singular = w => {
  if (w.length > 4 && w.endsWith('ies')) return w.slice(0, -3) + 'y';
  if (w.length > 4 && /(oes|ches|shes|xes)$/.test(w)) return w.slice(0, -2);
  if (w.length > 3 && w.endsWith('s') && !/(ss|us)$/.test(w)) return w.slice(0, -1);
  return w;
};

/** Case, accents, punctuation and a plural `s` do not make a different thing: "Tomatoes." is "tomato". */
export const normalizeName = name => {
  const s = String(name).normalize('NFKD').replace(/[^\x00-\x7f]/g, '').toLowerCase();
  return s.replace(/[^a-z0-9]+/g, ' ').trim().split(' ').filter(Boolean).map(singular).join(' ');
};

/** "Brown sugar" -> "brown-sugar": how a name finds its slug. */
export const slugify = name => String(name).toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');

const DUR = /^(?:([0-9]+)h)?(?:([0-9]+)m)?(?:([0-9]+)s)?$/;

/** Seconds in "1h30m", "45m", "90s"; null when it is not a duration. */
export function parseDur(s) {
  const m = DUR.exec(s);
  if (!s || !m) return null;
  const [h, mi, se] = [m[1], m[2], m[3]].map(x => (x ? parseInt(x, 10) : 0));
  return h * 3600 + mi * 60 + se;
}

/** 5400 -> "1h30m"; 0 -> "0s". */
export function fmtDur(n) {
  if (n === 0) return '0s';
  const h = Math.floor(n / 3600), m = Math.floor((n % 3600) / 60), s = n % 60;
  return (h ? `${h}h` : '') + (m ? `${m}m` : '') + (s ? `${s}s` : '');
}

/** What a person typed as text a record may hold: NFC, no carriage returns, no trailing space on any line, none at either end.  '' when nothing is left. */
export const cleanText = s => String(s).normalize('NFC').replace(/\r\n?/g, '\n').split('\n').map(l => l.replace(/[ \t]+$/, '')).join('\n').replace(/^\s+|\s+$/g, '');

/** A tag as the schema writes one: lower case letters, digits, `-` and `_`, not starting with a symbol.  '' when nothing is left. */
export const toWord = s => String(s).normalize('NFKD').replace(/[^\x00-\x7f]/g, '').toLowerCase().replace(/[^a-z0-9_-]+/g, '-').replace(/^[^a-z0-9]+|-+$/g, '');

/** A slug for a title, as the backend makes one (feed_me.env.slugify): accents folded, lower case, words joined by hyphens; "untitled" if nothing is left. */
export const slugName = name => String(name).normalize('NFKD').replace(/[^\x00-\x7f]/g, '').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '') || 'untitled';

const WORD = /^[a-z0-9][a-z0-9_-]*$/;
const DEC_IN = /^-?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)$/;

export class TextError extends Error {}

/** The normalized decimal string for author-written decimal text (`0.50` -> `0.5`, `.5` -> `0.5`, `007` -> `7`); throws TextError if it is not a decimal. */
export function normDec(s) {
  if (!DEC_IN.test(s)) throw new TextError(`not a decimal number: '${s}'`);
  const neg = s.startsWith('-');
  let [int, frac = ''] = (neg ? s.slice(1) : s).split('.');
  int = int.replace(/^0+(?=\d)/, '');
  frac = frac.replace(/0+$/, '');
  if (/^0*$/.test(int) && !frac) return '0';
  return (neg ? '-' : '') + (int || '0') + (frac ? '.' + frac : '');
}

/** "250 g" -> {v: "250", u: "g"} (feed_me.textcodec.parse_qty). */
export function parseQty(s) {
  const parts = String(s).trim().split(/\s+/);
  if (parts.length !== 2 || !WORD.test(parts[1])) throw new TextError(`a quantity is '<number> <unit>', not '${s}'`);
  if (parts[0].startsWith('-')) throw new TextError('a quantity cannot be negative');
  return { v: normDec(parts[0]), u: parts[1] };
}
