// Find a thing by name among a list and choose it, optionally with an amount: the small search box the editor, the kitchen and the lists share.  The page owns the state
// (what is typed, what is chosen, the amount) and the actions; this draws it.
import { html } from '../vendor/lit-html.js';

/**
 * @param {{text: string, chosen: {lid: string, name: string}|null, amount: string}} p  the picker's state
 * @param {{kinds: Array<{lid: string, name: string, mine?: boolean}>, label: string, placeholder?: string, amountPlaceholder?: string|null, set: (patch: object) => void,
 *   pick: (kind: object, amount: string) => void, make?: (name: string) => void, makeLabel?: string}} o
 */
export function picker(p, o) {
  const q = p.text.trim().toLowerCase();
  const found = q ? o.kinds.filter(k => k.name.toLowerCase().includes(q)).slice(0, 8) : [];
  const exact = o.kinds.some(k => k.name.toLowerCase() === q);
  const choose = k => (o.amountPlaceholder ? o.set({ chosen: k, text: k.name }) : o.pick(k, ''));
  return html`<div class="picker">
    <input type="search" .value=${p.text} placeholder=${o.placeholder || 'Find…'} aria-label=${o.label} autocomplete="off" @input=${e => o.set({ text: e.target.value, chosen: null })}>
    ${q && !p.chosen ? html`<div class="picks">${found.map(k => html`<button class="chip" type="button" @click=${() => choose(k)}>${k.name}${k.mine === false ? html` <span class="muted">(theirs)</span>` : ''}</button>`)}
      ${!exact && o.make ? html`<button class="chip" type="button" @click=${() => o.make(p.text.trim())}>＋ ${o.makeLabel || 'New'} “${p.text.trim()}”</button>` : ''}
      ${!found.length && !o.make ? html`<span class="muted">Nothing here by that name.</span>` : ''}</div>` : ''}
    ${o.amountPlaceholder && p.chosen ? html`<form class="row-form" @submit=${e => { e.preventDefault(); o.pick(p.chosen, p.amount); }}>
      <b>${p.chosen.name}</b><input .value=${p.amount} placeholder=${o.amountPlaceholder} aria-label="Amount" autocomplete="off" @input=${e => o.set({ amount: e.target.value })} required><button class="btn pri" type="submit">Add</button></form>` : ''}</div>`;
}
