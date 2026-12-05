// The plan page: a recipe or menu at a scale in a kitchen, solved into a timeline and shown with what is wrong with it (docs/design/pwa.md 13.2).  Three views of one plan:
// the agenda (steps in time order), the equipment (units against time, blocks coloured by recipe in a menu) and the cooks (one lane each).
import { html } from '../vendor/lit-html.js';
import { href } from './router.js';
import { fmtDur } from '../core/text.js';

const hhmm = secs => { const t = ((Math.round(secs) % 86400) + 86400) % 86400; return `${String(Math.floor(t / 3600)).padStart(2, '0')}:${String(Math.floor(t / 60) % 60).padStart(2, '0')}`; };
const offset = secs => `${Math.floor(secs / 3600)}:${String(Math.floor(secs / 60) % 60).padStart(2, '0')}`;
const minutes = secs => (secs < 60 ? `${secs} s` : fmtDur(Math.round(secs / 60) * 60));
const PALETTE = ['c0', 'c1', 'c2', 'c3', 'c4', 'c5'];

/** Names the page needs: a task by id, a recipe's colour by the member prefix, a unit by kind and index. */
function lookups(P) {
  const task = new Map(P.problem.tasks.map(t => [t.id, t]));
  const nameOf = id => (task.get(id)?.name) || (task.get(task.get(id)?.step)?.name) || id;
  const colourOf = id => { const m = /^([a-z2-7]{8})\./.exec(id); return m ? PALETTE[[...new Set(P.problem.tasks.map(t => (/^([a-z2-7]{8})\./.exec(t.id) || [])[1]).filter(Boolean))].indexOf(m[1]) % PALETTE.length] : 'c-menu'; };
  const unitLabel = (kind, i) => { const k = P.problem.kinds[kind], n = P.names.get(kind) || '?'; return k && k.units.length > 1 ? `${n} ${i + 1}${k.units[i] && k.units[i].capacity ? ` (holds ${k.units[i].capacity})` : ''}` : n; };
  return { task, nameOf, colourOf, unitLabel };
}

function describe(P, L, d) {
  const kitchen = P.kitchen ? P.kitchen.name : 'the kitchen';
  switch (d.code) {
    case 'missing-equipment': return html`${kitchen} has no <b>${d.name}</b>, so nothing limits it here.  <a href=${P.kitchen ? href('kitchen', P.kitchen.id) : href('kitchens')}>Add it to the kitchen</a>, or plan to do that part by hand.`;
    case 'in-series': return html`<b>${L.nameOf(d.step)}</b>: ${P.names.get(d.kind) || 'the equipment'} holds ${d.capacity} at a time and this needs ${d.load}, so it is done ${d.rounds} times <b>in series</b> (${minutes(P.result.plan.find(s => s.step === d.step).duration)} in all).`;
    case 'too-many-cooks': return html`<b>${L.nameOf(d.task)}</b> needs ${d.needs} cooks and ${kitchen} has ${d.have}; planned for ${d.have}.`;
    case 'hold-exceeded': return html`<b>${L.nameOf(d.producer)}</b> is ready ${minutes(d.waited)} before <b>${L.nameOf(d.consumer)}</b> starts; it should wait at most ${minutes(d.max)}.`;
    case 'deadlock': return html`Some equipment could not be shared (${d.tasks.map(L.nameOf).join(', ')} could never start), so ${d.kinds.map(k => P.names.get(k) || 'it').join(', ')} was planned as if it had no limit.`;
    default: return d.code;
  }
}

const when = (P, secs) => { const s = view0(P); return s === null ? offset(secs) : hhmm(s + secs); };
const view0 = P => { const { mode, time } = P.params, m = /^(\d{1,2}):(\d{2})$/.exec(time || ''); if (!m || mode === 'now') return null; const t = +m[1] * 3600 + +m[2] * 60; return mode === 'at' ? t : t - P.result.makespan; };

function controls(P, a) {
  const q = P.params;
  return html`<form class="stack plan-controls" @submit=${e => e.preventDefault()}>
    <div class="two"><label>Kitchen <select aria-label="Kitchen" @change=${e => a.set({ kitchen: e.target.value })}>${P.kitchens.map(k => html`<option value=${k.id} ?selected=${P.kitchen && P.kitchen.id === k.id}>${k.name}</option>`)}<option value="none" ?selected=${!P.kitchen}>(none: no limits)</option></select></label>
      <label>Scale <input class="amount" .value=${q.scale} inputmode="decimal" aria-label="Scale" @change=${e => a.set({ scale: e.target.value })}></label></div>
    <div class="two"><label>Cooks <input class="amount" .value=${q.cooks} placeholder=${String(P.problem.cooks)} inputmode="numeric" aria-label="Cooks" @change=${e => a.set({ cooks: e.target.value })}></label>
      <label>When <select aria-label="When" @change=${e => a.set({ mode: e.target.value })}><option value="now" ?selected=${q.mode === 'now'}>start now</option><option value="at" ?selected=${q.mode === 'at'}>start at…</option><option value="ready" ?selected=${q.mode === 'ready'}>ready by…</option></select></label></div>
    ${q.mode !== 'now' ? html`<label>${q.mode === 'at' ? 'Start at' : 'Ready by'} <input class="amount" .value=${q.time} placeholder="18:30" aria-label="Time" @change=${e => a.set({ time: e.target.value })}></label>` : ''}
    <label class="check"><input type="checkbox" .checked=${q.asap} @change=${e => a.set({ asap: e.target.checked })}> Start everything as early as possible <span class="muted">(otherwise as late as the rest allows, so food is fresh)</span></label></form>`;
}

function agenda(P, L) {
  const gear = step => [...new Set(P.problem.allocs.filter(al => al.chain.some(c => (L.task.get(c)?.step ?? c) === step)).map(al => `${L.unitLabel(al.kind, (P.result.units[al.id] || [0])[0] ?? 0)}${(P.result.units[al.id] || []).length > 1 ? ' + ' + (P.result.units[al.id] || []).slice(1).map(u => u + 1).join(', ') : ''}`))];
  return html`<ol class="agenda">${P.result.plan.map(s => html`<li><span class="at">${when(P, s.start)}</span><span class="what"><b>${L.nameOf(s.step)}</b> <span class="muted">${minutes(s.duration)}</span>${gear(s.step).length ? html`<span class="sub block muted">${gear(s.step).join(' · ')}</span>` : ''}</span></li>`)}</ol>`;
}

const pct = (x, M) => `${(100 * x / Math.max(M, 1)).toFixed(3)}%`;

function ruler(P) {
  const M = P.result.makespan, step = M > 7200 ? 1800 : M > 1800 ? 600 : 300, ticks = [];
  for (let t = 0; t <= M; t += step) ticks.push(t);
  return html`<div class="ruler">${ticks.map(t => html`<span style=${`left:${pct(t, M)}`}>${when(P, t)}</span>`)}</div>`;
}

function gantt(P, L) {
  const M = P.result.makespan, rows = new Map();
  for (const al of P.problem.allocs) {
    const units = P.result.units[al.id];
    if (!units) continue;
    const from = P.result.starts[al.chain[0]], to = Math.max(...al.chain.map(c => P.result.starts[c] + L.task.get(c).duration));
    units.forEach((u, i) => {
      const key = `${al.kind}\u0000${u}`;
      if (!rows.has(key)) rows.set(key, { label: L.unitLabel(al.kind, u), kind: al.kind, u, blocks: [] });
      rows.get(key).blocks.push({ from, to, label: L.nameOf(al.chain.find(c => !L.task.get(c).auto) || al.chain[0]), colour: L.colourOf(al.chain[0]), share: i });
    });
  }
  const sorted = [...rows.values()].sort((a, b) => (a.label < b.label ? -1 : 1));
  if (!sorted.length) return html`<p class="muted">Nothing here uses equipment that limits the plan.</p>`;
  return html`<div class="gantt" role="img" aria-label="Equipment against time">${ruler(P)}${sorted.map(r => html`<div class="lane"><span class="lbl">${r.label}</span><div class="track">${r.blocks.map((b, i) => html`<span class=${`blk ${b.colour}`} title=${`${b.label}: ${when(P, b.from)} to ${when(P, b.to)}`} style=${`left:${pct(b.from, M)};width:${pct(b.to - b.from, M)};top:${(i % 3) * 8}px`}>${b.label}</span>`)}</div></div>`)}</div>`;
}

function cooks(P, L) {
  const M = P.result.makespan, K = P.problem.cooks, lanes = Array.from({ length: K }, () => []);
  const w = P.problem.tasks.filter(t => Math.min(t.active || 0, t.duration) > 0).map(t => ({ id: t.id, from: P.result.starts[t.id], to: P.result.starts[t.id] + Math.min(t.active, t.duration), n: Math.min(t.cooks ?? 1, K) }))
    .sort((a, b) => (a.from - b.from) || (a.to - b.to));
  for (const b of w) for (let k = 0, placed = 0; k < K && placed < b.n; k++) if (!lanes[k].some(x => x.from < b.to && b.from < x.to)) { lanes[k].push(b); placed++; }
  return html`<div class="gantt" role="img" aria-label="Cooks against time">${ruler(P)}${lanes.map((l, i) => html`<div class="lane"><span class="lbl">Cook ${i + 1}</span><div class="track">${l.map(b => html`<span class=${`blk ${L.colourOf(b.id)}`} title=${`${L.nameOf(b.id)}: ${when(P, b.from)} to ${when(P, b.to)}`} style=${`left:${pct(b.from, M)};width:${pct(b.to - b.from, M)}`}>${L.nameOf(b.id)}</span>`)}</div></div>`)}
    <p class="muted">Hands-on time only; the rest of each step needs no one.</p></div>`;
}

export function planPage(ctx, route) {
  const P = ctx.plan, a = ctx.planActions, lid = route.args[0];
  if (!ctx.store.me && ctx.store.status === 'ready') return html`<h2>Plan</h2><p class="muted">Say who you are first (Start here on Home).</p>`;
  if (P.status === 'loading' || P.lid !== lid) return html`<h2>Plan</h2><p class="muted">Working it out…</p>`;
  if (P.status === 'error') return html`<h2>Plan</h2><div class="warnbox" role="alert">${P.error}</div>`;
  const L = lookups(P), r = P.result, notes = r.diagnostics;
  return html`<h2>Plan: ${P.name}</h2>
    <nav class="crumbs"><a data-nochip href=${href(P.type, lid)}>${P.name}</a></nav>
    ${controls(P, a)}
    <div class="card summary" role="status"><b>${minutes(r.makespan)}</b> start to finish${r.critical_path < r.makespan ? html`, <span class="muted">${minutes(r.critical_path)} if nothing had to wait for equipment or a cook</span>` : ''}
      <div class="muted">${P.problem.cooks} ${P.problem.cooks === 1 ? 'cook' : 'cooks'} · busy ${Math.round(r.efficiency / 10)}% of the time between the first and last hands-on work${P.params.mode === 'ready' && view0(P) !== null ? ` · starts at ${hhmm(view0(P))}` : ''}</div></div>
    ${notes.length ? html`<ul class="diag" aria-label="Problems with this plan">${notes.map(d => html`<li class=${d.code === 'in-series' ? 'note' : 'warn'}>${describe(P, L, d)}</li>`)}</ul>` : ''}
    <div class="tabs" role="tablist">${[['agenda', 'Agenda'], ['gantt', 'Equipment'], ['cooks', 'Cooks']].map(([k, label]) => html`<button role="tab" aria-selected=${P.tab === k ? 'true' : 'false'} @click=${() => a.tab(k)}>${label}</button>`)}</div>
    ${P.tab === 'agenda' ? agenda(P, L) : P.tab === 'gantt' ? gantt(P, L) : cooks(P, L)}
    ${P.error ? html`<div class="warnbox" role="alert">${P.error}</div>` : ''}
    ${P.saved ? html`<div class="okbox" role="status">Plan saved.  <a href=${href('cook')}>It is under Cook, ready to start.</a></div>` : ''}
    <div class="actions"><button class="btn pri" @click=${a.cookNow}>Cook now with this plan</button><button class="btn" @click=${a.save} ?disabled=${!!P.saved}>Save plan</button></div>`;
}
