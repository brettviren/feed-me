// Hash routes mirror the backend's paths: #/recipe/apple-pie, #/settings, #/search?q=pie  (pwa.md 8).
// Pure: no DOM, so Node tests run it.

/** @param {string} hash  e.g. "#/recipe/apple-pie?v=3"  @returns {{name: string, args: string[], query: Record<string, string>}} */
export function parse(hash) {
  const raw = String(hash || '').replace(/^#\/?/, '');
  const [path, qs = ''] = raw.split('?');
  let args = [];
  try { args = path.split('/').filter(Boolean).map(decodeURIComponent); } catch { args = []; }
  return { name: args.shift() || 'home', args, query: Object.fromEntries(new URLSearchParams(qs)) };
}

/** The address of a page: only ever a hash on this page, never a scheme or host. */
export function href(name, ...args) {
  return '#/' + [name, ...args].map(encodeURIComponent).join('/');
}
