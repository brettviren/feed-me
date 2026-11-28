// Small DOM and general helpers.  Nothing here touches the DOM at import time,
// so the pure logic modules can be unit-tested under Node.

export const uid = () =>
  globalThis.crypto?.randomUUID
    ? crypto.randomUUID()
    : 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (c) => {
        const r = (Math.random() * 16) | 0;
        return (c === 'x' ? r : (r & 3) | 8).toString(16);
      });

export const nowIso = () => new Date().toISOString();
export const clamp = (x, lo, hi) => Math.min(hi, Math.max(lo, x));
export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
export const uniq = (a) => [...new Set(a)];
export const sum = (a, f = (x) => x) => a.reduce((s, x) => s + (f(x) || 0), 0);
export const by = (f) => (a, b) => (f(a) > f(b) ? 1 : f(a) < f(b) ? -1 : 0);

export function debounce(fn, ms) {
  let t;
  return (...a) => {
    clearTimeout(t);
    t = setTimeout(() => fn(...a), ms);
  };
}

export function fmtDuration(min) {
  min = Math.round(min);
  if (min < 1) return '0 min';
  const d = Math.floor(min / 1440);
  const h = Math.floor((min % 1440) / 60);
  const m = min % 60;
  const parts = [];
  if (d) parts.push(`${d} d`);
  if (h) parts.push(`${h} h`);
  if (m && !d) parts.push(`${m} min`);
  return parts.join(' ') || '0 min';
}

const pad = (n) => String(n).padStart(2, '0');
export const fmtClock = (d) => `${pad(d.getHours())}:${pad(d.getMinutes())}`;
export const fmtDay = (d) => d.toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' });
export const fmtDateTime = (d) => `${fmtDay(d)} ${fmtClock(d)}`;
// value for <input type="datetime-local">, in local time
export const toLocalInput = (d) =>
  `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;

export function timeAgo(iso, now = Date.now()) {
  const s = (now - new Date(iso).getTime()) / 1000;
  if (s < 90) return 'just now';
  if (s < 5400) return `${Math.round(s / 60)} min ago`;
  if (s < 86400 * 1.5) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} d ago`;
}

/** A file-name style word for a title: 'Crème brûlée (easy!)' -> 'creme-brulee-easy'.  Like the server's `slugify` (which also falls back to "item" when nothing is left). */
export const slug = (s) => String(s).normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 60).replace(/-$/, '');

export async function sha256Hex(buf) {
  const d = await crypto.subtle.digest('SHA-256', buf);
  return [...new Uint8Array(d)].map((b) => b.toString(16).padStart(2, '0')).join('');
}

// Seeded PRNG (mulberry32) so constraint solving can be reproducible.
export function rng(seed = Date.now()) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// --- DOM builder -------------------------------------------------------------
const PROPS = new Set(['value', 'checked', 'disabled', 'selected', 'hidden', 'indeterminate', 'open', 'readOnly']);

export function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  if (props && (typeof props !== 'object' || props instanceof Node || Array.isArray(props))) {
    kids.unshift(props);
    props = null;
  }
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k === 'style' && typeof v === 'object') for (const [sk, sv] of Object.entries(v)) sk.startsWith('--') ? el.style.setProperty(sk, sv) : (el.style[sk] = sv);
    else if (k === 'dataset') Object.assign(el.dataset, v);
    else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2).toLowerCase(), v);
    else if (PROPS.has(k)) el[k] = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  append(el, kids);
  return el;
}

export function append(el, kids) {
  for (const k of kids.flat(Infinity)) {
    if (k == null || k === false) continue;
    el.append(k instanceof Node ? k : document.createTextNode(String(k)));
  }
  return el;
}

export function clear(el) {
  while (el.firstChild) el.removeChild(el.firstChild);
  return el;
}

// --- backend URLs ------------------------------------------------------------------------------
/** One backend URL without a trailing slash; a path prefix (a reverse proxy mount point) is kept. */
export const normServer = (u) => String(u || '').trim().replace(/[?#].*$/, '').replace(/\/+$/, '');

/** A list of backend URLs typed one per line (or separated by commas/spaces): http(s) only, no duplicates. */
export function parseServerList(text) {
  const out = [];
  for (const part of String(text || '').split(/[\s,]+/)) {
    const u = normServer(part);
    if (!u) continue;
    if (!/^https?:\/\/[^/\s]+/i.test(u)) throw new Error(`“${part}” is not an http(s) URL`);
    if (!out.includes(u)) out.push(u);
  }
  return out;
}
