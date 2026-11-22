// Procedural SVG drawings for ingredients, equipment, recipes and sets.  Pure functions
// that return SVG markup strings (no DOM), so they run in the browser and under Node.
//
// Everything is drawn on a 64x64 canvas in flat colours.  An ingredient carries a small
// `art` spec ({k: 'ball', c: '#e0402f', ...}); a recipe carries {vessel, fill, items:[ids]} or,
// when it has none (anything you write or import), one is worked out from its ingredients.
// A meal or batch is composed from the drawings of its recipes.

const OUT = 'stroke="#2a1a0c" stroke-opacity=".38" stroke-width="1.1" stroke-linejoin="round" stroke-linecap="round"';
const shade = (hex, f) => {
  const m = /^#?([0-9a-f]{6})$/i.exec(hex || '');
  if (!m) return hex || '#999';
  const n = parseInt(m[1], 16);
  const ch = [(n >> 16) & 255, (n >> 8) & 255, n & 255].map((v) => Math.max(0, Math.min(255, Math.round(f >= 0 ? v + (255 - v) * f : v * (1 + f)))));
  return `#${ch.map((v) => v.toString(16).padStart(2, '0')).join('')}`;
};
const f1 = (x) => Math.round(x * 10) / 10;
const ell = (cx, cy, rx, ry, fill, extra = '') => `<ellipse cx="${f1(cx)}" cy="${f1(cy)}" rx="${f1(rx)}" ry="${f1(ry)}" fill="${fill}" ${OUT} ${extra}/>`;
const circ = (cx, cy, r, fill, extra = '') => `<circle cx="${f1(cx)}" cy="${f1(cy)}" r="${f1(r)}" fill="${fill}" ${OUT} ${extra}/>`;
const path = (d, fill, extra = '') => `<path d="${d}" fill="${fill}" ${OUT} ${extra}/>`;
const line = (d, stroke, w = 1.5) => `<path d="${d}" fill="none" stroke="${stroke}" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round"/>`;
const rect = (x, y, w, h, r, fill, extra = '') => `<rect x="${f1(x)}" y="${f1(y)}" width="${f1(w)}" height="${f1(h)}" rx="${r}" fill="${fill}" ${OUT} ${extra}/>`;
const shine = (cx, cy, rx, ry) => `<ellipse cx="${f1(cx)}" cy="${f1(cy)}" rx="${f1(rx)}" ry="${f1(ry)}" fill="#fff" fill-opacity=".3"/>`;
const leaf = (x, y, len, ang, fill) => `<g transform="translate(${x} ${y}) rotate(${ang})">${path(`M0 0 Q${len * 0.5} ${-len * 0.38} ${len} 0 Q${len * 0.5} ${len * 0.38} 0 0Z`, fill)}${line(`M2 0 L${len * 0.85} 0`, shade(fill, -0.3), 0.8)}</g>`;
const rot = (inner, ang, cx = 32, cy = 32) => `<g transform="rotate(${ang} ${cx} ${cy})">${inner}</g>`;
const at = (inner, x, y, s = 1) => `<g transform="translate(${x} ${y}) scale(${s}) translate(-32 -32)">${inner}</g>`;

// Specs can arrive from other users or an LLM, so every value that reaches the markup is vetted here.
const NUM_KEYS = new Set(['rx', 'ry', 'len', 'w', 'h', 'r', 'n', 'ridges', 'ang']);
const COLOR_KEYS = new Set(['c', 'c2', 'lid', 'label', 'cap', 'mark', 'markc', 'grain', 'fat', 'wrap', 'fill', 'bowl']);
export function sanitizeSpec(spec) {
  const out = {};
  if (!spec || typeof spec !== 'object') return out;
  for (const [k, v] of Object.entries(spec)) {
    if (!/^[a-z0-9]{1,8}$/i.test(k)) continue;
    if (k === 'items') { if (Array.isArray(v)) out.items = v.filter((x) => typeof x === 'string').slice(0, 4); continue; }
    if (NUM_KEYS.has(k) && typeof v !== 'number') continue;
    if (typeof v === 'number') { if (Number.isFinite(v)) out[k] = Math.max(-200, Math.min(200, v)); continue; }
    if (typeof v === 'boolean') { out[k] = v; continue; }
    if (typeof v !== 'string') continue;
    if (COLOR_KEYS.has(k)) { if (/^#[0-9a-f]{3,8}$/i.test(v)) out[k] = v; }
    else if (/^[a-z-]{1,16}$/.test(v)) out[k] = v;
  }
  return out;
}

// A catalog item with no motif that fits carries `art: {svg}`: the inside of a 64x64 drawing, written by the doctor from an LLM's or the
// admin's SVG.  The server already rewrote it from an allow-list; it is checked again here, token by token, and anything that is not
// a plain shape in flat colours (so no script, link, style, image, gradient or event handler) means the whole drawing is not used.
const SVG_NUM = /^[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?$/;
const SVG_COLOR = /^(?:none|#[0-9a-fA-F]{3,8}|[a-zA-Z]{3,20})$/;
const SVG_UNIT = /^(?:0|1|0?\.\d+|0\.\d+|1\.0+)$/;
const SVG_ATTRS = {
  d: /^[MmLlHhVvCcSsQqTtAaZz0-9eE+\-.,\s]+$/, points: /^[0-9eE+\-.,\s]+$/,
  transform: /^(?:(?:translate|scale|rotate|skewX|skewY|matrix)\([0-9eE+\-.,\s]+\)\s*)+$/,
  fill: SVG_COLOR, stroke: SVG_COLOR, 'stroke-width': SVG_NUM, 'fill-opacity': SVG_UNIT, 'stroke-opacity': SVG_UNIT, opacity: SVG_UNIT,
  'stroke-linecap': /^(?:butt|round|square)$/, 'stroke-linejoin': /^(?:miter|round|bevel)$/, 'fill-rule': /^(?:nonzero|evenodd)$/,
  ...Object.fromEntries(['x', 'y', 'cx', 'cy', 'r', 'rx', 'ry', 'x1', 'y1', 'x2', 'y2', 'width', 'height'].map((k) => [k, SVG_NUM])),
};
const hasSvg = (art) => !!art && typeof art === 'object' && 'svg' in art;
const SVG_TAGS = new Set(['g', 'path', 'circle', 'ellipse', 'rect', 'line', 'polyline', 'polygon']);

/** The drawing as safe markup, or null when any of it is not an allowed shape with allowed attributes. */
export function safeSvg(markup) {
  if (typeof markup !== 'string' || !markup || markup.length > 12000) return null;
  const tag = /<(\/?)([a-z]+)((?:\s+[a-z][a-z0-9-]*="[^"<>&]*")*)\s*(\/?)>/y;
  const stack = [];
  let out = '';
  for (let i = 0; i < markup.length; i = tag.lastIndex) {
    tag.lastIndex = i;
    const m = tag.exec(markup);
    if (!m || !SVG_TAGS.has(m[2])) return null;
    const [, close, name, attrs, self] = m;
    if (close) {
      if (self || attrs.trim() || stack.pop() !== name) return null;
      out += `</${name}>`;
      continue;
    }
    let text = '';
    for (const a of attrs.matchAll(/\s+([a-z][a-z0-9-]*)="([^"]*)"/g)) {
      if (!SVG_ATTRS[a[1]]?.test(a[2].trim()) || /url\(/i.test(a[2])) return null;
      text += ` ${a[1]}="${a[2].trim()}"`;
    }
    out += `<${name}${text}${self ? '/' : ''}>`;
    if (!self) stack.push(name);
  }
  return stack.length ? null : out;
}

// --- ingredient motifs -----------------------------------------------------------------------
const M = {};

M.ball = (o) => {
  const c = o.c || '#d9533f';
  const rx = o.rx ?? 20, ry = o.ry ?? 19, cy = 36;
  let s = '';
  if (o.tuft) s += line('M32 18 Q30 11 27 9 M32 18 Q34 11 38 9', shade(o.c2 || c, -0.2), 2);
  s += o.point
    ? path(`M${32 - rx} ${cy - 3} Q${32 - rx} ${cy - ry - 2} 32 ${cy - ry} Q${32 + rx} ${cy - ry - 2} ${32 + rx} ${cy - 3} Q${32 + rx * 0.7} ${cy + ry} 32 ${cy + ry + 6} Q${32 - rx * 0.7} ${cy + ry} ${32 - rx} ${cy - 3}Z`, c)
    : ell(32, cy, rx, ry, c);
  for (let i = 1; i <= (o.ridges || 0); i++) {
    const t = i / (o.ridges + 1);
    const x = 32 - rx + 2 * rx * t;
    s += line(`M${f1(32 + (x - 32) * 0.35)} ${cy - ry + 1} Q${f1(x)} ${cy} ${f1(32 + (x - 32) * 0.35)} ${cy + ry - 1}`, shade(c, -0.25), 1.1);
  }
  if (o.layers) s += line(`M${32 - rx + 4} ${cy - 2} Q32 ${cy + 8} ${32 + rx - 4} ${cy - 2} M${32 - rx + 8} ${cy + 6} Q32 ${cy + 14} ${32 + rx - 8} ${cy + 6}`, shade(c, -0.22), 1.1);
  if (o.stem) s += line(`M32 ${cy - ry + 2} Q31 ${cy - ry - 5} 35 ${cy - ry - 8}`, o.c2 || '#4c7a34', 2.4);
  if (o.cap) s += path(`M24 ${cy - ry + 3} Q32 ${cy - ry - 3} 40 ${cy - ry + 3} Q32 ${cy - ry + 8} 24 ${cy - ry + 3}Z`, o.c2 || '#4c9a3c');
  if (o.leaf) s += leaf(34, cy - ry - 3, 12, -30, '#58a14a');
  if (o.tip) s += ell(32 + rx, cy, 3, 2.4, shade(c, -0.1));
  if (o.eyes) s += [[24, 33], [38, 40], [30, 45], [40, 30]].map(([x, y]) => circ(x, y, 1.2, shade(c, -0.3), 'stroke="none"')).join('');
  if (o.pit) s += circ(32, cy + 4, 6, '#7a4a25') + ell(32, cy - 8, 15, 9, shade(c, 0.35), 'stroke="none" fill-opacity=".6"');
  return s + shine(25, cy - ry * 0.4, 5, 3.2);
};

M.cluster = (o) => {
  const c = o.c || '#c0334d';
  const r = o.r || 7;
  const pts = o.n === 3 ? [[24, 38], [40, 38], [32, 24]] : o.n === 4 ? [[22, 40], [42, 40], [32, 28], [32, 46]] : [[20, 40], [32, 42], [44, 40], [26, 28], [38, 28], [32, 18], [32, 32]];
  return pts.map(([x, y], i) => circ(x, y, r, i % 2 ? shade(c, -0.08) : c) + shine(x - r * 0.3, y - r * 0.35, r * 0.28, r * 0.2)).join('') + (o.stem ? line('M32 18 L32 10', o.c2 || '#4c7a34', 2) : '');
};

M.long = (o) => {
  const c = o.c || '#e8892b';
  const L = o.len ?? 46, W = o.w ?? 12;
  const x0 = 32 - L / 2;
  let body;
  if (o.taper) body = path(`M${x0} ${32 - W / 2} Q${x0 + L * 0.7} ${32 - W / 2 - 1} ${x0 + L} 32 Q${x0 + L * 0.7} ${32 + W / 2 + 1} ${x0} ${32 + W / 2}Z`, c);
  else body = rect(x0, 32 - W / 2, L, W, W / 2.2, c);
  let s = body;
  if (o.bulb) s = ell(x0 + W * 0.9, 32, W * 0.95, W * 0.62, c) + path(`M${x0 + W} ${32 - W * 0.55} L${x0 + L} 32 L${x0 + W} ${32 + W * 0.55}Z`, c);
  if (o.rings) for (let i = 1; i < 6; i++) s += line(`M${x0 + (L * i) / 6} ${32 - W / 2 + 1.5} L${x0 + (L * i) / 6 - 1} ${32 + W / 2 - 1.5}`, shade(c, -0.22), 1);
  if (o.dots) for (let i = 0; i < 7; i++) s += circ(x0 + 6 + i * (L - 12) / 6, 32 + ((i % 2) - 0.5) * W * 0.4, 0.9, shade(c, -0.28), 'stroke="none"');
  if (o.cap) s += path(`M${x0 + 1} 32 q-4 -4 -9 -2 q3 2 3 4 q-3 1 -4 4 q6 0 10 -6z`, o.c2 || '#4c9a3c');
  if (o.top) s += leaf(x0 + 1, 32, 14, 180 - 25, o.c2 || '#58a14a') + leaf(x0 + 1, 32, 13, 180 + 5, o.c2 || '#4c8f3e') + leaf(x0 + 1, 32, 12, 180 + 32, shade(o.c2 || '#58a14a', 0.1));
  if (o.curl) s = line(`M${x0} 40 Q32 14 ${x0 + L} 34`, c, W * 0.55) + (o.cap ? line(`M${x0 + 1} 40 l-4 4`, o.c2 || '#4c7a34', 2) : '');
  return rot(s + shine(x0 + L * 0.45, 32 - W * 0.22, L * 0.18, 1.6), o.ang ?? -32);
};

M.pods = (o) => {
  const c = o.c || '#7bb04a';
  const one = (ang, dy) => rot(path('M10 32 Q18 22 32 24 Q46 24 54 32 Q46 40 32 40 Q18 40 10 32Z', c) + [20, 29, 38, 46].map((x) => circ(x, 32, 2.6, shade(c, -0.18), 'stroke="none"')).join('') + line('M12 31 Q32 26 52 31', shade(c, 0.3), 1), ang, 32, 32);
  return `<g transform="translate(0 ${-6 + 0})">${one(-18, 0)}</g><g transform="translate(0 10)">${one(10, 0)}</g>`;
};

M.sprig = (o) => {
  const c = o.c || '#4c9a3c';
  let s = line('M32 56 Q31 38 32 14', shade(c, -0.25), 2);
  const st = o.style || 'round';
  for (let i = 0; i < 5; i++) {
    const y = 48 - i * 8;
    for (const side of [-1, 1]) {
      const x = 32 + side * 2;
      if (st === 'feather') s += line(`M${x} ${y} l${side * 12} -5 M${x} ${y} l${side * 13} 0 M${x} ${y} l${side * 11} 5`, c, 1.4);
      else if (st === 'lobed') s += path(`M${x} ${y} q${side * 6} -9 ${side * 14} -4 q${side * 2} 6 ${side * -3} 8 q${side * 3} 5 ${side * -5} 6z`, i % 2 ? c : shade(c, 0.12));
      else s += leaf(x, y, 13, side < 0 ? 190 + i * 4 : -10 - i * 4, i % 2 ? c : shade(c, 0.12));
    }
  }
  return s + (st === 'feather' ? '' : leaf(32, 14, 11, -90, c));
};

M.leafy = (o) => {
  const c = o.c || '#3f8f3a';
  const big = (x, y, ang, f) => `<g transform="translate(${x} ${y}) rotate(${ang})">${path('M0 0 Q10 -18 26 -14 Q38 -6 26 6 Q10 14 0 0Z', f)}${line('M2 0 Q14 -4 30 -4', shade(f, -0.25), 1)}</g>`;
  return big(14, 44, -50, shade(c, 0.1)) + big(30, 52, -100, c) + big(44, 40, -10, shade(c, -0.08)) + big(16, 34, -20, shade(c, 0.05));
};

M.bulb = (o) => {
  const c = o.c || '#f4eee0';
  return path('M32 12 Q36 22 44 28 Q52 36 46 46 Q40 54 32 54 Q24 54 18 46 Q12 36 20 28 Q28 22 32 12Z', c)
    + [-8, 0, 8].map((dx) => line(`M32 16 Q${32 + dx * 1.8} 34 ${32 + dx} 53`, shade(c, -0.2), 1.1)).join('')
    + line('M32 54 q-1 4 -3 5 M32 54 q1 4 3 5', '#a89c80', 1.4) + shine(25, 34, 3, 6);
};

M.knob = (o) => {
  const c = o.c || '#d9b27a';
  return path('M10 40 Q8 30 18 28 Q22 20 30 24 Q36 14 44 22 Q56 22 54 32 Q58 42 48 44 Q42 52 32 46 Q24 54 14 48Z', c)
    + [[22, 38], [38, 34], [44, 40], [28, 30]].map(([x, y]) => line(`M${x - 3} ${y} q3 -2 6 0`, shade(c, -0.3), 1)).join('')
    + ell(15, 33, 3, 2.2, shade(c, 0.3), 'stroke="none"');
};

M.cap = (o) => {
  const c = o.c || '#b8895a';
  return path('M26 36 L26 52 Q32 55 38 52 L38 36Z', '#efe3cf') + path('M8 38 Q8 14 32 14 Q56 14 56 38 Q32 42 8 38Z', c)
    + [[22, 26], [32, 22], [42, 27], [30, 32]].map(([x, y]) => circ(x, y, 1.6, shade(c, 0.25), 'stroke="none"')).join('');
};

M.florets = (o) => {
  const c = o.c || '#f2ecd5';
  return leaf(20, 46, 18, -140, '#6bab4f') + leaf(44, 46, 18, -40, '#5a9a44')
    + [[22, 36, 11], [42, 36, 11], [32, 26, 12], [32, 40, 11], [18, 28, 8], [46, 28, 8]].map(([x, y, r]) => circ(x, y, r, c)).join('')
    + [[28, 24], [38, 30], [24, 38], [40, 42]].map(([x, y]) => circ(x, y, 1.6, shade(c, -0.15), 'stroke="none"')).join('');
};

M.strip = (o) => {
  const c = o.c || '#2d4a35';
  const frill = o.frill;
  const d = frill
    ? 'M8 40 Q14 20 20 34 Q24 14 30 30 Q36 10 40 30 Q48 16 52 36 Q56 46 44 50 Q30 56 14 50Z'
    : 'M6 46 Q20 18 36 34 Q48 44 58 20 L60 26 Q50 52 34 42 Q20 30 10 52Z';
  return path(d, c) + line(frill ? 'M16 44 Q30 40 46 44' : 'M10 48 Q30 24 56 24', shade(c, 0.3), 1);
};

M.bottle = (o) => {
  const c = o.c || '#5a2d14';
  const h = o.h ?? 40;
  const top = 58 - h;
  return rect(25, top + 8, 14, 6, 1.5, o.cap || '#2a2a2a') + path(`M27 ${top + 14} L27 ${top + 20} Q20 ${top + 24} 20 ${top + 32} L20 56 Q20 59 23 59 L41 59 Q44 59 44 56 L44 ${top + 32} Q44 ${top + 24} 37 ${top + 20} L37 ${top + 14}Z`, c)
    + rect(21.5, top + 33, 21, 15, 2, o.label || '#f6efe0') + (o.mark ? circ(32, top + 40.5, 3.2, o.markc || shade(c, -0.1), 'stroke="none"') : line(`M25 ${top + 40.5} h14`, shade(c, -0.1), 1.6)) + shine(24, top + 30, 1.8, 6);
};

M.jar = (o) => {
  const c = o.c || '#d9a032';
  return rect(19, 14, 26, 7, 2, o.lid || '#b83b2b') + path('M20 21 L20 54 Q20 58 24 58 L40 58 Q44 58 44 54 L44 21Z', shade(c, 0.12), 'fill-opacity=".92"')
    + path('M21 30 L21 54 Q21 57 24 57 L40 57 Q43 57 43 54 L43 30Z', c, 'stroke="none"')
    + rect(22, 32, 20, 14, 2, o.label || '#f6efe0') + (o.mark ? circ(32, 39, 3.2, c, 'stroke="none"') : line('M26 39 h12', c, 1.8)) + shine(24, 30, 1.6, 9);
};

M.can = (o) => {
  const c = o.c || '#c9402f';
  return path('M16 20 L16 52 Q32 62 48 52 L48 20Z', '#c9ccd1') + path('M16 26 L16 46 Q32 55 48 46 L48 26 Q32 35 16 26Z', c)
    + ell(32, 20, 16, 5.5, '#e7e9ec') + ell(32, 20, 11, 3.2, '#b9bcc2', 'stroke="none"')
    + (o.mark ? circ(32, 38, 4.2, o.markc || '#f6efe0', 'stroke="none"') : line('M24 36 h16', '#f6efe0', 2));
};

M.sack = (o) => {
  const c = o.c || '#e9dcc0';
  return path('M18 22 Q14 38 16 54 Q32 60 48 54 Q50 38 46 22 Q32 26 18 22Z', c) + path('M18 22 Q22 12 26 14 Q32 18 38 14 Q42 12 46 22 Q32 26 18 22Z', shade(c, -0.08))
    + line('M24 20 q8 3 16 0', shade(c, -0.3), 1.1) + ell(32, 40, 10, 8.5, o.label || '#f6efe0', 'stroke="none"') + (o.grain
      ? [[28, 38], [34, 36], [31, 43], [37, 42]].map(([x, y]) => ell(x, y, 2.6, 1.3, o.grain, 'stroke="none"').replace('/>', ` transform="rotate(35 ${x} ${y})"/>`)).join('')
      : circ(32, 40, 4, o.mark || '#8a6a3a', 'stroke="none"'));
};

M.shaker = (o) => {
  const c = o.c || '#a8743a';
  return rect(20, 28, 24, 28, 5, '#f4f1ea', 'fill-opacity=".85"') + rect(22, 38, 20, 16, 3, c, 'stroke="none"')
    + rect(18, 16, 28, 12, 3, o.lid || '#c1c6cc') + [26, 32, 38].map((x) => circ(x, 22, 1.2, '#5a5f66', 'stroke="none"')).join('')
    + rect(23, 40, 18, 9, 2, '#f6efe0', 'stroke="none"') + line('M26 44.5 h12', shade(c, -0.1), 1.6) + shine(25, 36, 1.6, 7);
};

M.pile = (o) => {
  const c = o.c || '#e8e2d0';
  return path('M8 52 Q14 22 32 20 Q50 22 56 52Z', c) + ell(32, 52, 24, 5, shade(c, -0.12))
    + [[26, 42], [34, 38], [40, 46], [22, 48], [32, 48], [30, 31]].map(([x, y]) => circ(x, y, 1.3, shade(c, -0.3), 'stroke="none"')).join('');
};

M.cube = (o) => {
  const c = o.c || '#f2ead6';
  const one = (x, y, s) => `<g transform="translate(${x} ${y}) scale(${s})">${path('M0 -10 L18 -4 L0 4 L-18 -4Z', shade(c, 0.25))}${path('M-18 -4 L0 4 L0 24 L-18 16Z', shade(c, -0.05))}${path('M18 -4 L0 4 L0 24 L18 16Z', shade(c, -0.16))}</g>`;
  if (o.many) return one(20, 28, 0.78) + one(44, 32, 0.78) + one(32, 44, 0.78);
  return one(32, 26, 1.2) + (o.wrap ? path('M14 31 L32 38 L32 57 L14 50Z', o.wrap, 'fill-opacity=".8"') : '');
};

M.wedge = (o) => {
  const c = o.c || '#f2c94c';
  return path('M8 40 L40 20 L56 34 L56 46 L8 52Z', c) + path('M8 40 L40 20 L56 34 L24 44Z', shade(c, 0.22))
    + [[40, 42], [28, 47], [48, 40]].map(([x, y]) => circ(x, y, 2.6, shade(c, -0.25), 'stroke="none"')).join('');
};

M.tub = (o) => {
  const c = o.c || '#f4f1ea';
  return path('M14 26 L18 56 Q32 61 46 56 L50 26Z', c) + ell(32, 26, 18, 5.5, o.lid || '#7fb2d9') + ell(32, 25, 14, 3.4, shade(o.lid || '#7fb2d9', 0.3), 'stroke="none"')
    + rect(21, 36, 22, 12, 3, o.label || '#fff', 'stroke="none"') + (o.mark ? circ(32, 42, 3.2, o.lid || '#7fb2d9', 'stroke="none"') : line('M26 42 h12', o.lid || '#7fb2d9', 1.8));
};

M.carton = (o) => {
  const c = o.c || '#f6f6f6';
  return path('M18 24 L18 56 L46 56 L46 24 L32 12Z', c) + path('M18 24 L32 12 L46 24Z', shade(o.c2 || '#3b82c4', 0.1)) + rect(18, 34, 28, 14, 0, o.c2 || '#3b82c4', 'stroke="none"')
    + (o.mark ? circ(32, 41, 4, '#fff', 'stroke="none"') : ell(32, 41, 6, 3.5, '#fff', 'stroke="none"')) + shine(22, 44, 1.5, 9);
};

M.egg = (o) => {
  const c = o.c || '#e9cba2';
  const one = (x, y, r) => path(`M${x} ${y - r * 1.2} Q${x + r * 1.1} ${y - r * 0.4} ${x + r} ${y + r * 0.35} Q${x + r * 0.6} ${y + r * 1.2} ${x} ${y + r * 1.2} Q${x - r * 0.6} ${y + r * 1.2} ${x - r} ${y + r * 0.35} Q${x - r * 1.1} ${y - r * 0.4} ${x} ${y - r * 1.2}Z`, c) + shine(x - r * 0.35, y - r * 0.2, r * 0.22, r * 0.4);
  return one(22, 40, 10) + one(42, 38, 10) + one(32, 22, 9.5);
};

M.loaf = (o) => {
  const c = o.c || '#c98b45';
  return path('M8 40 Q6 22 32 22 Q58 22 56 40 Q56 52 46 52 L18 52 Q8 52 8 40Z', c) + path('M14 40 Q14 30 32 30 Q50 30 50 40', shade(c, 0.2), 'stroke="none" fill-opacity=".5"')
    + [[22, 28], [32, 26], [42, 28]].map(([x, y]) => line(`M${x - 3} ${y + 5} l5 -6`, shade(c, 0.45), 2.2)).join('');
};

M.pita = (o) => {
  const c = o.c || '#e6c690';
  return path('M10 44 Q10 18 32 18 Q54 18 54 44Z', c) + path('M16 44 Q16 24 32 24 Q48 24 48 44Z', shade(c, 0.2), 'stroke="none"') + line('M10 44 H54', shade(c, -0.25), 1.5)
    + [[24, 32], [36, 30], [30, 38], [42, 38]].map(([x, y]) => circ(x, y, 1.3, shade(c, -0.25), 'stroke="none"')).join('');
};

M.stack = (o) => {
  const c = o.c || '#e8cf8f';
  return [44, 38, 32, 26].map((y, i) => ell(32, y, 21 - (i % 2), 7, i % 2 ? shade(c, -0.06) : c) ).join('') + [[24, 24], [36, 26], [30, 22]].map(([x, y]) => circ(x, y, 1.1, shade(c, -0.3), 'stroke="none"')).join('');
};

M.meat = (o) => {
  const c = o.c || '#d97b7b';
  const t = o.t || 'steak';
  if (t === 'leg') return rot(path('M8 32 Q8 18 26 18 Q42 18 44 28 L58 28 Q62 24 62 30 Q62 36 58 36 L44 36 Q42 46 26 46 Q8 46 8 32Z', c) + path('M44 28 L56 30 L56 34 L44 36Z', '#f1e8d3') + circ(61, 28, 3, '#f1e8d3') + circ(61, 36, 3, '#f1e8d3') + shine(20, 26, 6, 3), -20, 32, 32);
  if (t === 'ground') return path('M8 52 Q10 24 32 22 Q54 24 56 52Z', c) + [[22, 40], [34, 34], [44, 44], [28, 48], [38, 46], [30, 30]].map(([x, y]) => line(`M${x - 4} ${y} q4 -3 8 0`, shade(c, -0.3), 1.6)).join('');
  if (t === 'chunk') return path('M10 38 L22 20 L48 18 L56 34 L44 52 L18 52Z', c) + path('M22 20 L48 18 L44 28 L26 30Z', o.fat || '#f4dfd0') + [[24, 40], [38, 40], [32, 46]].map(([x, y]) => line(`M${x - 3} ${y} h6`, shade(c, -0.25), 1.4)).join('');
  if (t === 'slices') return rot(path('M6 40 Q8 28 24 28 L52 24 Q58 34 50 44 L12 48Z', c) + path('M10 30 Q16 20 32 20 L56 16 Q60 24 54 30', shade(c, -0.1)) + line('M16 40 q10 -6 30 -6', shade(c, 0.3), 1.2), 0, 32, 32);
  return path('M10 34 Q10 18 30 18 Q54 18 56 36 Q54 52 30 52 Q10 52 10 34Z', c) + path('M14 34 Q16 22 30 22', o.fat || '#f4dfd0', 'fill-opacity=".9" stroke="none"') + circ(40, 38, 4, '#f4dfd0') + shine(22, 30, 5, 2.5);
};

M.fish = (o) => {
  const c = o.c || '#f08a52';
  return path('M6 24 L50 20 Q58 28 52 44 L8 46Z', c) + [14, 22, 30, 38].map((x) => line(`M${x} 23 Q${x + 4} 32 ${x} 44`, '#fde8d6', 2.2)).join('') + shine(20, 28, 8, 2);
};

M.nut = (o) => {
  const c = o.c || '#8a5a2e';
  const t = o.t || 'pecan';
  if (t === 'walnut') return [[24, 38], [42, 34]].map(([x, y]) => circ(x, y, 12, c) + line(`M${x} ${y - 11} q3 11 0 22`, shade(c, -0.3), 1.2) + line(`M${x - 8} ${y - 4} q8 6 16 0`, shade(c, -0.25), 1)).join('');
  if (t === 'almond') return [[22, 38, -20], [40, 34, 15], [32, 46, 5]].map(([x, y, a]) => rot(path(`M${x - 11} ${y} Q${x - 4} ${y - 9} ${x + 11} ${y} Q${x - 4} ${y + 9} ${x - 11} ${y}Z`, c), a, x, y)).join('');
  if (t === 'seed') return [...Array(16)].map((_, i) => ell(20 + (i % 5) * 6.5, 26 + Math.floor(i / 5) * 7, 2.8, 1.5, c, 'stroke-width=".7"')).join('');
  return [[22, 36, -15], [40, 30, 10], [34, 46, 0]].map(([x, y, a]) => rot(ell(x, y, 10, 7, c) + line(`M${x - 8} ${y} q8 -3 16 0`, shade(c, -0.3), 1), a, x, y)).join('');
};

M.drop = (o) => path('M32 8 Q50 30 48 42 Q46 56 32 56 Q18 56 16 42 Q14 30 32 8Z', o.c || '#58a6e0') + shine(25, 40, 3, 7);
M.bean = (o) => [[22, 26], [40, 24], [30, 38], [46, 40], [18, 44], [34, 52]].map(([x, y], i) => ell(x, y, 8, 5.5, i % 2 ? shade(o.c || '#3a2d2a', 0.1) : o.c || '#3a2d2a', `transform="rotate(${i * 25} ${x} ${y})"`)).join('');
M.disc = (o) => ell(32, 38, 22, 9, shade(o.c || '#f2ead6', -0.1)) + ell(32, 34, 22, 9, o.c || '#f2ead6') + [[24, 33], [36, 31], [42, 36], [30, 37]].map(([x, y]) => circ(x, y, 1.2, shade(o.c || '#f2ead6', -0.3), 'stroke="none"')).join('');

// fallback by aisle when an ingredient has no explicit art
const AISLE_ART = {
  produce: { k: 'ball', c: '#6fae4a', stem: 1 }, bakery: { k: 'loaf' }, meat: { k: 'meat' }, seafood: { k: 'fish' }, dairy: { k: 'carton' },
  refrigerated: { k: 'cube' }, frozen: { k: 'cube', c: '#cfe6f5' }, grains: { k: 'sack' }, canned: { k: 'can' }, baking: { k: 'sack', c: '#f1ead9' },
  condiments: { k: 'bottle', c: '#c58a2c' }, international: { k: 'bottle', c: '#6a3a1c' }, spices: { k: 'shaker' }, snacks: { k: 'nut' },
  beverages: { k: 'bottle', c: '#7ec0e6' }, other: { k: 'drop' },
};

export function ingredientArt(ing) {
  if (hasSvg(ing?.art)) {
    const svg = safeSvg(ing.art.svg);
    return svg ? { k: 'svg', svg } : AISLE_ART[ing?.aisle] || AISLE_ART.other;
  }
  return ing?.art ? sanitizeSpec(ing.art) : AISLE_ART[ing?.aisle] || AISLE_ART.other;
}

export function ingredientInner(ing) {
  const spec = ingredientArt(ing);
  if (spec.svg) return spec.svg;
  return (M[spec.k] || M.ball)(spec);
}

// --- equipment -------------------------------------------------------------------------------------
const E = {};
E.appliance = (o) => rect(8, 16, 48, 38, 5, o.c || '#8c939c') + rect(14, 22, 28, 26, 3, '#2b2f35') + shine(20, 30, 4, 7)
  + circ(49, 28, 3.5, '#d9dde2') + circ(49, 40, 3.5, '#d9dde2') + (o.vent ? [0, 1, 2].map((i) => line(`M18 ${28 + i * 6} h20`, '#4b5058', 1.3)).join('') : '');
E.pot = (o) => rect(12, 22, 40, 28, 5, o.c || '#9aa3ad') + ell(32, 22, 20, 5, shade(o.c || '#9aa3ad', 0.2)) + rect(4, 28, 9, 4, 2, '#4a4f56') + rect(51, 28, 9, 4, 2, '#4a4f56') + shine(18, 38, 2.4, 8);
E.pan = (o) => ell(30, 36, 22, 10, '#3a3d42') + ell(30, 34, 19, 7.5, '#55595f') + rect(50, 33, 12, 4, 2, '#7a4a28') + shine(22, 31, 6, 1.6);
E.tray = (o) => path('M6 40 L16 22 L58 22 L50 44Z', o.c || '#aab1b9') + path('M10 40 L18 26 L54 26 L47 41Z', shade(o.c || '#aab1b9', 0.25));
E.bowl = (o) => path('M8 28 Q10 54 32 54 Q54 54 56 28Z', o.c || '#7fb2d9') + ell(32, 28, 24, 6, shade(o.c || '#7fb2d9', 0.3));
E.jug = (o) => path('M16 14 L48 14 L44 52 Q32 58 20 52Z', 'rgba(190,220,240,.7)') + rect(18, 48, 28, 8, 2, '#3a3d42') + rect(14, 10, 36, 6, 2, '#3a3d42') + rect(48, 22, 8, 16, 4, 'none', 'stroke-width="2"');
E.knife = () => rot(path('M6 30 L40 30 Q46 30 50 34 L6 36Z', '#d5d9de') + rect(40, 29, 20, 7, 3, '#4a3426'), -25);
E.board = (o) => rot(rect(8, 22, 48, 22, 5, '#d9a768') + circ(14, 33, 2, '#a97a40', 'stroke="none"'), -8);
E.whisk = () => rot(path('M32 6 Q18 24 32 44 Q46 24 32 6Z', 'none', 'stroke-width="1.5"') + path('M32 6 Q26 24 32 44 Q38 24 32 6Z', 'none', 'stroke-width="1.5"') + rect(28, 42, 8, 16, 3, '#4a4f56'), 0);
E.colander = () => path('M8 24 Q10 52 32 52 Q54 52 56 24Z', '#aab1b9') + ell(32, 24, 24, 6, '#d5d9de') + [[24, 36], [32, 40], [40, 36], [28, 46], [36, 46]].map(([x, y]) => circ(x, y, 1.4, '#555', 'stroke="none"')).join('');
E.tool = () => rot(rect(28, 8, 8, 50, 4, '#4a4f56') + ell(32, 16, 12, 7, '#aab1b9'), 25);

export function equipmentInner(eq) {
  if (hasSvg(eq?.art)) { const svg = safeSvg(eq.art.svg); if (svg) return svg; }
  const spec = eq?.art ? sanitizeSpec(eq.art) : { k: 'tool' };
  return (E[spec.k] || E.tool)(spec);
}

// --- recipes -----------------------------------------------------------------------------------------
const SOUPY = /soup|stew|chili|curry|dal\b|masala|shakshuka|ratatouille|nimono|kheer|pudding|donburi|don\b|oyakodon|gyudon/i;
const DIPPY = /hummus|guacamole|tzatziki|raita|pico|dip|salsa|sauce/i;
const HANDHELD = /taco|pita|falafel|souvlaki|tikka|nuts|edamame/i;

/** Vessel and contents for a recipe: its own `art`, or a guess from its course and ingredients. */
export function recipeArt(recipe, lookup) {
  if (recipe?.art?.vessel) { const a = sanitizeSpec(recipe.art); if (a.vessel) return a; }
  const name = recipe?.name || '';
  const course = recipe?.course;
  let vessel = 'plate';
  if (course === 'soup' || /soup/i.test(name)) vessel = 'soup';
  else if (DIPPY.test(name)) vessel = 'dip';
  else if (course === 'dessert' || course === 'drink') vessel = /crisp|pie|cake/i.test(name) ? 'bowl' : 'cup';
  else if (SOUPY.test(name)) vessel = 'bowl';
  else if (course === 'salad' || course === 'side') vessel = 'bowl';
  else if (HANDHELD.test(name) || course === 'snack') vessel = /nuts|edamame/i.test(name) ? 'bowl' : 'tray';
  const lines = (recipe?.ingredients || []).map((l) => {
    const ing = l.ref && lookup ? lookup(l.ref) : null;
    return { id: l.ref, ing, w: ing && !ing.free && !ing.staple ? 1 : 0, qty: l.qty || 0, unit: l.unit };
  });
  const ranked = lines.filter((l) => l.ing && l.w).sort((a, b) => weigh(b) - weigh(a));
  const picks = [];
  for (const l of ranked) if (!picks.some((p) => ingredientArt(p.ing).k === ingredientArt(l.ing).k && ingredientArt(p.ing).c === ingredientArt(l.ing).c && ingredientArt(p.ing).svg === ingredientArt(l.ing).svg) && !/^(shaker|bottle)$/.test(ingredientArt(l.ing).k)) picks.push(l);
  const top = picks.slice(0, 3);
  const fill = top[0] ? (ingredientArt(top[0].ing).c || '#c98b45') : '#c98b45';
  return { vessel, fill: soften(fill), items: top.map((l) => l.id), steam: !/salad|dip|cup|tray/.test(vessel) && course !== 'dessert' && course !== 'snack' };
}

const UNIT_W = { g: 1, kg: 1000, ml: 1, l: 1000, cup: 200, tbsp: 15, tsp: 5, each: 80, can: 250, block: 400, clove: 3, slice: 28, bag: 340, lb: 450, oz: 28 };
const weigh = (l) => (l.qty || 1) * (UNIT_W[l.unit] || 20);
const soften = (c) => shade(c, 0.12);

function items(o, lookup, positions, scale) {
  return (o.items || []).slice(0, positions.length).map((id, i) => {
    const ing = lookup ? lookup(id) : null;
    const [x, y] = positions[i];
    return at(ingredientInner(ing), x, y, scale);
  }).join('');
}

export function recipeInner(recipe, lookup) {
  const o = recipeArt(recipe, lookup);
  const fill = o.fill || '#c98b45';
  const steam = o.steam ? [24, 32, 40].map((x) => line(`M${x} 21 q-3 -4 0 -8 q3 -4 0 -8`, '#8c8c8c', 1.6)).join('') : '';
  switch (o.vessel) {
    case 'soup':
      return steam + ell(32, 31, 25, 8, '#f3efe6') + ell(32, 31, 21, 6, fill) + items(o, lookup, [[32, 26], [21, 29], [43, 29]], 0.42)
        + path('M7 31 Q9 56 32 56 Q55 56 57 31 Q32 38 7 31Z', '#f3efe6') + line('M12 44 Q32 52 52 44', '#cdbfa8', 1.2);
    case 'bowl':
      return steam + ell(32, 31, 25, 8, '#f3efe6') + path('M10 31 Q32 22 54 31 Q32 40 10 31Z', fill, 'stroke="none"') + items(o, lookup, [[32, 22], [20, 26], [44, 26]], 0.52)
        + path('M7 31 Q9 56 32 56 Q55 56 57 31 Q32 40 7 31Z', '#f3efe6') + line('M12 44 Q32 52 52 44', '#cdbfa8', 1.2);
    case 'dip':
      return [[46, 22, 20], [50, 30, -8], [12, 24, -30]].map(([x, y, ang]) => `<g transform="translate(${x} ${y}) rotate(${ang})">${path('M0 0 L14 0 L7 -13Z', '#e8cf8f')}</g>`).join('')
        + path('M9 34 Q10 54 32 54 Q54 54 55 34Z', '#d9825a') + ell(32, 34, 23, 8, '#c76f49') + ell(32, 34, 19, 6, fill) + line('M20 34 q6 -3 12 0 q6 3 12 0', shade(fill, 0.3), 1.3) + items(o, lookup, [[32, 24], [21, 28], [43, 28]], 0.42);
    case 'cup':
      return path('M16 24 L20 54 Q32 58 44 54 L48 24Z', '#f3efe6') + ell(32, 24, 16, 5, fill) + items(o, lookup, [[32, 21]], 0.46) + path('M16 24 L20 54 Q32 58 44 54 L48 24 Q32 30 16 24Z', '#f3efe6') + line('M20 40 q12 5 24 0', '#cdbfa8', 1.2) + (o.steam ? steam : '');
    case 'tray':
      return path('M4 46 L14 26 L60 26 L54 48Z', '#b4bbc3') + path('M9 45 L17 30 L56 30 L51 46Z', '#dfe3e8') + items(o, lookup, [[22, 34], [36, 31], [47, 38]], 0.55);
    case 'pot':
      return steam + rect(12, 26, 40, 28, 5, '#9aa3ad') + ell(32, 26, 20, 5, fill) + items(o, lookup, [[32, 23]], 0.4) + path('M12 26 L12 52 Q12 54 16 54 L48 54 Q52 54 52 52 L52 26 Q32 33 12 26Z', '#9aa3ad') + rect(4, 32, 9, 4, 2, '#4a4f56') + rect(51, 32, 9, 4, 2, '#4a4f56');
    case 'pan':
      return steam + ell(30, 40, 24, 11, '#3a3d42') + ell(30, 38, 21, 8.5, fill) + items(o, lookup, [[30, 32], [18, 38], [42, 38]], 0.52) + rect(52, 37, 11, 4.5, 2, '#7a4a28');
    default: // plate
      return steam + ell(32, 42, 27, 11, '#f3efe6') + ell(32, 41, 20, 7.5, '#e8e1d2', 'stroke="none"') + ell(32, 40, 15, 5.5, fill) + items(o, lookup, [[32, 32], [20, 37], [44, 37]], 0.56);
  }
}

// --- sets -------------------------------------------------------------------------------------------------
const COURSE_ORDER = ['main', 'soup', 'salad', 'side', 'appetizer', 'snack', 'breakfast', 'dessert', 'drink'];

/** One picture made from the drawings of up to nine member recipes (main dishes first). */
export function setInner(recipes, lookup) {
  const rs = recipes.slice().sort((a, b) => COURSE_ORDER.indexOf(a.course) - COURSE_ORDER.indexOf(b.course)).slice(0, 9);
  const table = `<circle cx="32" cy="32" r="30" fill="#e6cfa6" ${OUT}/><circle cx="32" cy="32" r="24" fill="#f0dfbd" fill-opacity=".55"/>`;
  if (!rs.length) return table + at(M.loaf({}), 32, 32, 0.8);
  const n = rs.length;
  let pos, s;
  if (n === 1) { pos = [[32, 33]]; s = 0.85; }
  else if (n === 2) { pos = [[20, 30], [44, 38]]; s = 0.62; }
  else if (n === 3) { pos = [[32, 21], [20, 43], [44, 43]]; s = 0.56; }
  else if (n === 4) { pos = [[20, 21], [44, 21], [20, 44], [44, 44]]; s = 0.52; }
  else if (n <= 6) { pos = [[16, 20], [32, 20], [48, 20], [16, 44], [32, 44], [48, 44]]; s = 0.36; }
  else { pos = [[14, 17], [32, 17], [50, 17], [14, 34], [32, 34], [50, 34], [14, 51], [32, 51], [50, 51]]; s = 0.3; }
  return table + rs.map((r, i) => at(recipeInner(r, lookup), pos[i][0], pos[i][1], s)).join('');
}

// --- public rendering -----------------------------------------------------------------------------------------
export const svgWrap = (inner, { size = 64, title = '' } = {}) =>
  `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="${size}" height="${size}" role="img"${title ? ` aria-label="${String(title).replace(/[<>&"]/g, '')}"` : ' aria-hidden="true"'}>${inner}</svg>`;

/** Markup of the drawing for any entity; `lookup(id)` resolves references and set members. */
export function drawingInner(ent, lookup, expand) {
  if (!ent) return M.drop({});
  switch (ent.type) {
    case 'ingredient': return ingredientInner(ent);
    case 'equipment': return equipmentInner(ent);
    case 'recipe': return recipeInner(ent, lookup);
    case 'meal': case 'batch': return setInner(expand ? expand(ent) : [], lookup);
    case 'shopping_list': return at(M.sack({ c: '#e9dcc0', grain: '#8a6a3a' }), 32, 32, 0.9);
    case 'prep_timeline': return circ(32, 34, 22, '#fff8ec') + line('M32 34 V20 M32 34 L42 40', '#c2410c', 3) + circ(32, 34, 2.4, '#c2410c', 'stroke="none"') + rect(26, 8, 12, 4, 2, '#c2410c', 'stroke="none"');
    case 'tag': return path('M8 30 L30 8 L56 8 L56 34 L34 56Z', '#e4a05a') + circ(46, 18, 4, '#fff8ec');
    default: return M.drop({ c: '#d9c9ad' });
  }
}

export function drawing(ent, lookup, opts = {}) {
  return svgWrap(drawingInner(ent, lookup, opts.expand), { size: opts.size ?? 64, title: opts.title ?? ent?.name });
}

export const MOTIFS = Object.keys(M);
export const EQUIPMENT_MOTIFS = Object.keys(E);
