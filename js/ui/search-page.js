// The Search page (pwa.md 11.2): one query line, filter chips that add to it, "understood as", and results with why, time, diet and a
// snippet with the matched words marked.  Local only for now: Shared and Available need a backend and say so.
import { html } from '../vendor/lit-html.js';
import { href } from './router.js';
import { toText, describe } from '../core/query.js';
import { fmtDur } from '../core/text.js';

export const PAGE = 20;
const FILTERS = [['course:main', 'Main'], ['course:dessert', 'Dessert'], ['diet:vegetarian', 'Vegetarian'], ['diet:vegan', 'Vegan'], ['time<30m', 'Under 30 min'], ['time<1h', 'Under 1 hour']];

const has = (text, token) => text.split(/\s+/).includes(token);
export const toggleToken = (text, token) => (has(text, token) ? text.split(/\s+/).filter(w => w && w !== token).join(' ') : `${text.trim()} ${token}`.trim());
export const searchHref = (text, from = 0) => href('search') + '?q=' + encodeURIComponent(text) + (from ? `&from=${from}` : '');

/** "vegan", or "vegan?" when only some of the ingredients declare an animal source (the coverage is in the title). */
export function dietLabel(f) {
  if (!f || f.diet === 'unknown') return '';
  return f.dietKnown ? f.diet : `${f.diet}?`;
}

const snippetView = parts => html`<span class="snippet">${parts.map(p => (p.mark ? html`<mark>${p.text}</mark>` : p.text))}</span>`;

function hit(h) {
  const f = h.facts;
  return html`
    <a class="row hit" href=${href(h.type, h.lid)}>
      <span class="main">
        <span class="name">${h.name}</span>
        <span class="meta muted">
          ${h.type !== 'recipe' ? html`<span class="chip">${h.type}</span>` : ''}
          ${f && f.totalTime ? html`⏱ ${fmtDur(f.totalTime)}` : ''}
          ${f && dietLabel(f) ? html` · <span title=${`${f.declared} of ${f.total} ingredients declare an animal source`}>${dietLabel(f)}</span>` : ''}
        </span>
        ${h.why.length ? html`<span class="why">${h.why.slice(0, 3).map(w => html`<span class="chip">${w}</span>`)}</span>` : ''}
        ${h.snippet && h.snippet.length ? snippetView(h.snippet) : ''}
      </span><span class="muted">›</span>
    </a>`;
}

export function searchPage(ctx, route) {
  const s = ctx.search, st = ctx.store, text = s.text, r = s.result, from = Number(route.query.from) || 0;
  const noStore = st.status !== 'ready' && st.status !== 'migrating';
  return html`
    <h2>Search</h2>
    <form role="search" class="searchbar" @submit=${ctx.searchSubmit}>
      <input type="search" name="q" .value=${text} placeholder="apple pie, tag:dessert, time<45m…" autocomplete="off" autocapitalize="off" spellcheck="false" @input=${ctx.searchInput} aria-label="Search">
      <button class="btn" type="submit">Search</button>
    </form>
    <div class="scope" role="group" aria-label="Where to look">
      <button class="chip on" aria-pressed="true" disabled>Mine</button>
      ${['shared', 'available'].map(w => (ctx.netLinked
        ? html`<button class="chip" aria-pressed=${ctx.net.chips[w] ? 'true' : 'false'} @click=${() => ctx.netActions.toggleChip(w)}>${w === 'shared' ? 'Shared' : 'Available'}</button>`
        : html`<button class="chip" aria-pressed="false" disabled title="Needs a backend: this copy runs stand-alone"><a data-nochip href=${href('backend')}>${w === 'shared' ? 'Shared' : 'Available'}</a></button>`))}
    </div>
    <div class="filters" role="group" aria-label="Add a filter">
      ${FILTERS.map(([tok, label]) => html`<a class="chip filter" data-nochip role="button" aria-pressed=${has(text, tok) ? 'true' : 'false'} href=${searchHref(toggleToken(text, tok))}>${label}</a>`)}
    </div>
    ${noStore ? html`<div class="warnbox">Local data is not available (${st.status}).</div>` : ''}
    ${!text.trim() ? html`<p class="muted">Type a word, or pick a filter.  ${st.counts ? `${st.counts.lineages} things are on this device.` : ''}  Words reach a recipe through its text <i>and</i> through the ingredients and equipment it uses; <code>-word</code> excludes.</p>` : ''}
    ${s.loading && !r ? html`<p class="muted">Searching…</p>` : ''}
    ${r ? html`
      <p class="understood muted">Understood as <code>${toText(r.query) || '(everything)'}</code></p>
      <details class="muted"><summary>What that means</summary><ul>${describe(r.query).map(d => html`<li>${d}</li>`)}</ul></details>
      ${r.warnings.map(w => html`<div class="warnbox">${w}</div>`)}
      <h3>Mine · ${r.total}${r.total > r.hits.length || from ? html` <span class="muted">showing ${from + 1}–${from + r.hits.length}</span>` : ''}</h3>
      ${r.hits.map(hit)}
      ${!r.total ? html`<p class="muted">Nothing on this device matches.</p>` : ''}
      ${r.relaxed.length ? html`<div class="card"><b>What each part finds on its own</b>
        <ul>${r.relaxed.map(([part, alone, rest]) => html`<li><a data-nochip href=${searchHref(part)}><code>${part}</code></a>: ${alone} on its own · ${rest} for everything else</li>`)}</ul></div>` : ''}
      ${remoteGroups(ctx, text)}
      <div class="actions">
        ${from > 0 ? html`<a class="btn" data-nochip href=${searchHref(text, Math.max(0, from - PAGE))}>‹ Previous</a>` : ''}
        ${from + r.hits.length < r.total ? html`<a class="btn" data-nochip href=${searchHref(text, from + PAGE)}>Next ${Math.min(PAGE, r.total - from - r.hits.length)} ›</a>` : ''}
      </div>` : ''}`;
}

function remoteHit(ctx, h) {
  const a = ctx.netActions, f = h.facts;
  return html`
    <a class="row hit" href=${href(h.type, h.lid)} @click=${e => { e.preventDefault(); a.openHit(h); }}>
      <span class="main">
        <span class="name">${h.name}</span>
        <span class="meta muted"><span class="chip ${h.source}">${h.source}</span> by ${h.owner.handle || 'someone'}${h.type !== 'recipe' ? html` · <span class="chip">${h.type}</span>` : ''}${f && f.time ? html` · ⏱ ${fmtDur(f.time)}` : ''}${f && dietLabel({ diet: f.diet, dietKnown: f.dietKnown }) ? html` · ${dietLabel({ diet: f.diet, dietKnown: f.dietKnown })}` : ''}</span>
        ${h.why.length ? html`<span class="why">${h.why.slice(0, 3).map(w => html`<span class="chip">${w}</span>`)}</span>` : ''}
        ${h.snippet && h.snippet.length ? snippetView(h.snippet) : ''}
        ${ctx.net.remote.opening === h.vid ? html`<span class="sub block muted">Fetching…</span>` : ''}
      </span><span class="muted">›</span>
    </a>`;
}

/** What the backend found in shared and available content, below my own results, each group with its count (pwa.md 11.2). */
function remoteGroups(ctx, text) {
  const r = ctx.net.remote;
  if (!ctx.netLinked || !(ctx.net.chips.shared || ctx.net.chips.available)) return '';
  return html`
    ${r.loading ? html`<p class="muted">Asking the backend…</p>` : ''}
    ${r.error ? html`<div class="warnbox">${r.error}</div>` : ''}
    ${['shared', 'available'].filter(s => ctx.net.chips[s] && r.results[s]).map(scope => {
      const g = r.results[scope];
      return html`<h3>${scope === 'shared' ? 'Shared with me' : 'Available'} · ${g.total}${g.hits.length < g.total ? html` <span class="muted">showing ${g.hits.length}</span>` : ''}</h3>
        ${g.warnings && g.warnings.length && !r.results.available ? '' : ''}
        ${g.hits.map(h => remoteHit(ctx, h))}
        ${g.hits.length + g.offset < g.total ? html`<div class="actions"><button class="btn" @click=${() => ctx.netActions.moreRemote(scope, text)}>Show ${Math.min(20, g.total - g.hits.length - g.offset)} more</button></div>` : ''}`;
    })}`;
}
