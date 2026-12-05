// The cook screen and the cook picker (pwa.md 13.3, mockup "Cook").  Two layouts, List and Guided; tracking is the checkbox switch in List and
// always on in Guided; running timers are ONE line however many there are, with a sheet for the rest; an alarm brings the cook to the next step.
import { html } from '../vendor/lit-html.js';
import { href } from './router.js';
import { doneAction, fmtClock, remaining } from '../core/cook.js';
import { fmtDur } from '../core/text.js';

const chips = s => html`${s.active ? html`<span class="chip">${fmtDur(s.active)} active</span>` : ''}${s.wait ? html`<span class="chip">${fmtDur(s.wait)} wait</span>` : ''}`;

export function cookPicker(ctx) {
  const list = ctx.sessions || [];
  return html`
    <h2>Cook</h2>
    ${list.length ? html`<h3>Active</h3>${list.map(s => html`<a class="continue" href=${href('cook', s.id)}><div class="k">Cooking now</div><b>${s.name}</b><div class="sub muted">started ${s.created.replace('T', ' ').replace('Z', ' UTC')} · ${s.events.length} things recorded</div></a>`)}` : html`<p class="muted">Nothing is cooking.</p>`}
    ${(ctx.planned || []).length ? html`<h3>Planned</h3>${ctx.planned.map(s => html`<div class="continue"><div class="k">Planned</div><b>${s.name}</b><div class="sub muted">${s.scale !== '1' ? `× ${s.scale} · ` : ''}${s.plan ? `${Math.round(Math.max(...s.plan.map(p => p.start + p.duration)) / 60)} min` : ''}</div>
      <div class="actions"><button class="btn pri" @click=${() => ctx.startPlanned(s.id)}>Start</button><a class="btn" href=${href('plan', s.of.lid)}>Plan again</a></div></div>`)}` : ''}
    <h3>Start something</h3>
    <p class="muted">Open a recipe and press <b>Cook</b>.  <a href=${href('search')}>Search</a> or <a href=${href('browse')}>browse</a> for one.</p>`;
}

function timerBanner(ctx, timers) {
  if (!timers.length) return '';
  const a = ctx.cookActions, now = ctx.cook.now, first = timers[0];
  return html`
    <button class="tbanner" @click=${() => a.toggleSheet(true)} aria-label=${`Timers: ${timers.length} running`}>
      <span class="t">⏱ ${fmtClock(remaining(first.until, now))}</span><span class="nm">${first.name}</span><span class="more">${timers.length > 1 ? `+${timers.length - 1} more ▾` : '▾'}</span>
    </button>`;
}

function timerSheet(ctx, timers) {
  const a = ctx.cookActions, now = ctx.cook.now;
  return html`<div class="overlay on" @click=${e => { if (e.target === e.currentTarget) a.toggleSheet(false); }}><div class="sheet" role="dialog" aria-label="Timers">
    <h3>Timers</h3>
    ${timers.map(t => html`<div class="titem"><span class="t">⏱ ${fmtClock(remaining(t.until, now))}</span><span class="nm"><b>${t.name}</b><br><span class="muted">${t.local ? 'this device only' : 'recorded in the session'}</span></span>
      <button class="btn small" @click=${() => a.extend(t.pkey, 300)}>+5</button><button class="btn small" @click=${() => a.cancelTimer(t.pkey)}>Cancel</button></div>`)}
    ${!timers.length ? html`<p class="muted">No timers running.</p>` : ''}
    <div class="actions"><button class="btn" @click=${() => a.toggleSheet(false)}>Close</button></div></div></div>`;
}

export function alarmPanel(ctx, d) {
  const r = ctx.cook.ringing, a = ctx.cookActions;
  const next = d.current && d.current.pkey !== r.pkey ? d.current : d.v.find(s => s.state === 'open' && s.blockedBy.every(b => b.pkey === r.pkey));
  return html`<div class="alarm on" role="alertdialog" aria-labelledby="alh">
    <h2 id="alh">⏰ Timer finished</h2>
    <div><b>${r.name}</b>${r.preview ? html` <span class="muted">(preview)</span>` : ''}</div>
    <div class="nx"><div class="muted">NEXT</div><b>${next ? `${next.n}  ${next.name || next.text}` : 'Nothing: everything else is done'}</b></div>
    <div class="actions"><button class="btn big pri" @click=${() => a.acknowledge()}>Go to step</button></div>
    <div class="actions"><button class="btn" @click=${() => a.snooze(300)}>＋5 min</button><button class="btn" @click=${() => a.snooze(60)}>Snooze 1 min</button></div>
  </div>`;
}

export function cookPage(ctx, route) {
  const k = ctx.cook, a = ctx.cookActions;
  if (k.status === 'loading') return html`<p class="muted">Opening…</p>`;
  if (k.status === 'nostore') return html`<div class="warnbox">Local data is not available.</div>`;
  if (k.status === 'missing') return html`<h2>Cook</h2><p class="muted">This session, or the recipe version it cooks, is not on this device.  <a href=${href('cook')}>Back to Cook</a>.</p>`;
  const d = ctx.cookDerived(), guided = k.layout === 'guided', tracked = ctx.cookTracked(), now = k.now;
  const extras = new Map((k.page.steps || []).map(s => [s.pkey, s]));
  const ended = k.session.state !== 'active';
  const allDone = d.v.length > 0 && d.v.every(s => ['done', 'skip'].includes(s.state));
  const label = s => doneAction(s).label;

  const meta = s => { const x = extras.get(s.pkey) || {}; const pl = ((k.session && k.session.plan) || []).find(p => p.step === s.pkey); return html`<div class="chips">${chips(s)}${(x.equipment || []).map(e => html`<span class="chip">${e.name}</span>`)}${pl ? html`<span class="chip planned" title="from the plan">planned +${Math.floor(pl.start / 3600) ? Math.floor(pl.start / 3600) + 'h' : ''}${Math.floor(pl.start / 60) % 60}m</span>` : ''}</div>`; };
  const state = s => (s.state === 'wait' ? html`<div class="sub">⏱ waiting · ${fmtClock(remaining(s.until, now))} left${s.until <= now ? ' (ready)' : ''}</div>`
    : s.blockedBy.length ? html`<div class="sub muted">after ${s.blockedBy.map(b => b.name || `step ${b.n}`).join(', ')}</div>` : '');
  const localTimer = s => d.timers.find(t => t.local && t.pkey === s.pkey);

  const row = s => {
    const box = tracked ? html`<input type="checkbox" class="check" aria-label=${`Step ${s.n} done`} ?checked=${['done', 'skip', 'wait'].includes(s.state)} ?disabled=${ended || s.state === 'wait'} @change=${e => a.tick(s.pkey, e.target.checked)}>` : '';
    const lt = localTimer(s);
    const timerBtn = !tracked && s.wait && !lt && !ended ? html`<button class="btn small" @click=${() => a.startLocal(s.pkey)}>⏱ ${fmtDur(s.wait)} timer</button>` : '';
    return html`<div class=${`st ${s.state === 'wait' ? 'waiting' : s.state}${guided && ['done', 'skip'].includes(s.state) ? ' compact' : ''}${s.blockedBy.length ? ' blocked' : ''}${k.highlight === s.pkey ? ' hl' : ''}`} id=${`step-${s.pkey}`}>
      ${box}<span class="no">${s.n}</span><span class="tx"><b>${s.name || ''}</b>${s.text ? html`<div>${s.text}</div>` : ''}${meta(s)}${state(s)}${lt ? html`<div class="sub">⏱ ${fmtClock(remaining(lt.until, now))} left (this device)</div>` : ''}</span>${timerBtn}</div>`;
  };
  const big = s => html`<div class="st cur" id=${`step-${s.pkey}`}><span class="no">${s.n}</span><b>${s.name || ''}</b>${s.text ? html`<div>${s.text}</div>` : ''}${meta(s)}
    ${ended ? '' : html`<div class="actions"><button class="btn big pri" @click=${() => a.done(s.pkey)}>${label(s)}</button><button class="btn big" @click=${() => a.skip(s.pkey)}>Skip</button></div>`}</div>`;
  const steps = guided ? d.v.map(s => (d.current && d.current.pkey === s.pkey ? big(s) : row(s))) : d.v.map(row);

  return html`
    <nav class="crumbs"><a data-nochip href=${href('cook')}>Cook</a><span class="sep">›</span><span>${k.page.name}</span> <span class="chip kitchen">🏠 Home</span></nav>
    <h2>${k.page.name}</h2>
    ${ended ? html`<div class="okbox">${k.session.state === 'finished' ? 'Finished.' : 'Abandoned.'}  What was recorded stays.  <a data-nochip href=${href('home')}>Home</a>
      ${k.session.state === 'finished' ? html`<div class="actions"><button class="btn pri" @click=${() => ctx.editActions.cook(k.session.of.vid, ctx.cookRecord(k))}>Record this as a ${k.page.type === 'menu' ? 'meal' : 'dish'}…</button></div>` : ''}</div>` : ''}
    <div class="cbar">
      <span class="seg" role="group" aria-label="Layout"><button aria-pressed=${!guided ? 'true' : 'false'} @click=${() => a.setLayout('list')}>List</button><button aria-pressed=${guided ? 'true' : 'false'} @click=${() => a.setLayout('guided')}>Guided</button></span>
      <label><input type="checkbox" .checked=${guided || k.checkboxes} ?disabled=${guided} @change=${e => a.setCheckboxes(e.target.checked)}> ${guided ? 'Tracking on' : 'Show checkboxes'}</label>
    </div>
    <div class="sub muted">${guided ? 'Guided shows the current step large and always records.' : k.checkboxes ? 'List with checkboxes: ticking greys a step out and records it.' : 'Plain list: nothing is recorded; timers still work on this device.'}</div>
    ${timerBanner(ctx, d.timers)}
    ${guided && !d.current && !allDone && d.timers.length ? html`<div class="okbox">Waiting for the timer${d.timers.length > 1 ? 's' : ''}.  ${d.v.filter(s => s.state === 'open').length} steps still to do.</div>` : ''}
    <div id="steps">${steps}</div>
    ${allDone && !ended ? html`<div class="okbox">Everything is done.</div>` : ''}
    <div class="status">Keep this page open: sound and vibration only work while it is.  Timers keep the right time if the page sleeps.</div>
    <div class="actions"><a class="btn" data-nochip href=${href('home')}>Leave (keeps cooking)</a>${ended ? '' : html`<button class="btn pri" @click=${() => a.finish()}>Finish</button><button class="btn" @click=${() => a.abandon()}>Abandon</button>`}</div>
    <label class="check"><input type="checkbox" .checked=${k.sound} @change=${e => a.setSound(e.target.checked)}> Sound and vibration <button class="btn small" @click=${() => a.previewAlarm()}>Preview alarm</button></label>
    ${k.sheet ? timerSheet(ctx, d.timers) : ''}`;
}
