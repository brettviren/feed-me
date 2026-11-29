// The question that comes before Keep, and its answer (pwa.md 11.3).
import { html } from '../vendor/lit-html.js';
import { href } from './router.js';

const plural = (n, one, many = one + 's') => `${n} ${n === 1 ? one : many}`;
const kb = n => (n < 1024 ? `${n} bytes` : n < 1048576 ? `${Math.round(n / 1024)} KB` : `${(n / 1048576).toFixed(1)} MB`);

export function keepCard(ctx) {
  const k = ctx.keep, a = ctx.keepActions;
  if (!k) return '';
  if (k.result) {
    return html`<div class="okbox" role="status"><b>Kept ${k.label}.</b>  ${plural(k.result.entries, 'entry', 'entries')} filed in <a href=${href('catalog')}>Mine</a>${k.result.mapped ? `; ${plural(k.result.mapped, 'ingredient or tool')} matched up with yours` : ''}.
      It is yours now: if the share is taken back, it stays.<div class="actions"><button class="btn" @click=${a.cancel}>Done</button></div></div>`;
  }
  const p = k.plan;
  return html`<div class="card keepcard" role="group" aria-label="Keep">
    <b>Keep ${k.label}</b>
    ${!p && !k.error ? html`<div class="muted">Looking…</div>` : ''}
    ${p ? html`
      <div>This copies ${plural(p.chosen.length, 'item')}${p.closure.length > p.chosen.length ? ` and the ${plural(p.closure.length - p.chosen.length, 'thing')} they need` : ''} to your own library
        (${Object.entries(p.counts).map(([t, n]) => plural(n, t)).join(', ')}${p.bytes ? `, ${kb(p.bytes)} of pictures` : ''}), and files ${p.chosen.length === 1 ? 'it' : 'them'} in your catalog <b>Mine</b>.
        A kept copy stays yours if the share is later taken back.</div>
      ${p.missing.length ? html`<div class="warnbox">Some of what this needs is not on this device yet.  Open it while online, then keep it.</div>` : ''}
      ${p.sameAs.length ? html`<div class="muted">Treated as the same as yours: ${p.sameAs.map(s => `${s.name}`).join(', ')}.  You can change that later.</div>` : ''}
      ${p.alreadyFiled.length ? html`<div class="muted">${plural(p.alreadyFiled.length, 'item is', 'items are')} already filed; those are not filed twice.</div>` : ''}
      <label>File under folder <span class="muted">(optional; the structure it came with is kept below it)</span>
        <input .value=${k.folder} @input=${e => a.set({ folder: e.target.value })} placeholder="e.g. From Ann" autocomplete="off"></label>
      <label class="check"><input type="checkbox" .checked=${k.follow} @change=${e => a.set({ follow: e.target.checked })}> Tell me when the author makes a new version</label>
      <div class="actions"><button class="btn pri" @click=${a.confirm} ?disabled=${k.working || p.missing.length}>${k.working ? 'Keeping…' : 'Keep'}</button><button class="btn" @click=${a.cancel}>Cancel</button></div>` : ''}
    ${k.error ? html`<div class="warnbox" role="alert">${k.error}</div>` : ''}
    ${!p ? html`<div class="actions"><button class="btn" @click=${a.cancel}>Close</button></div>` : ''}
  </div>`;
}
