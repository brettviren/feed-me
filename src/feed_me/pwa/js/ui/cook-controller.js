// The cook screen's behavior (docs/design/pwa.md 13.3): which session is open, what its steps are doing, the timers and the alarm.  The screen
// itself is cook-page.js; the rules about steps are core/cook.js.  This is the only place that reads the clock for cooking, and it never polls:
// one wake-up is scheduled for the moment the next timer ends, plus a one-second redraw only while a timer is on screen and the page is visible.
import { cookSteps, view as stepView, currentStep, doneAction, doneEvent, isoPlus, remaining } from '../core/cook.js';
import { itemView } from '../store/views.js';
import { getSession, addEvent, endSession, setLocalTimer, clearLocalTimer, localTimers } from '../store/sessions.js';
import * as prefs from './prefs.js';

const nowIso = () => new Date().toISOString().replace(/\.\d{3}Z$/, 'Z');
const MAX_WAKE = 2 ** 31 - 1;

/** @param {{getStore: () => object|null, view: object, draw: () => void}} o */
export function createCookController({ getStore, view, draw }) {
  let wake = null, tick = null, ringLoop = null, audio = null, lock = null, openId = null;

  const fresh = () => ({
    status: 'loading', id: null, session: null, page: null, steps: [], local: [], sheet: false, ringing: null, highlight: null,
    layout: prefs.get('cook.layout', 'guided'), checkboxes: prefs.get('cook.checkboxes', true), sound: prefs.get('cook.sound', true), keepAwake: prefs.get('cook.awake', true),
    now: nowIso(),
  });
  view.cook = fresh();
  const c = () => view.cook;

  // ---- what the steps are doing -------------------------------------------------------------------------------------------

  /** Steps with their state; and every running timer, recorded or not, soonest first. */
  function derived() {
    const v = c().session ? stepView(c().steps, c().session.events) : [];
    const timers = [
      ...v.filter(s => s.state === 'wait').map(s => ({ pkey: s.pkey, name: s.name || s.text, until: s.until, local: false })),
      ...c().local.map(t => ({ pkey: t.step, name: t.label, until: t.until, local: true })),
    ].sort((a, b) => (a.until < b.until ? -1 : 1));
    return { v, timers, current: currentStep(v) };
  }
  const tracked = () => c().layout === 'guided' || c().checkboxes;
  const stepOf = pkey => c().steps.find(s => s.pkey === pkey);

  // ---- opening and leaving ------------------------------------------------------------------------------------------------

  async function open(id) {
    const store = getStore();
    if (!store) { view.cook = { ...fresh(), status: 'nostore' }; return draw(); }
    if (openId !== id) { view.cook = { ...fresh(), id }; openId = id; draw(); }
    const session = await getSession(store, id);
    if (!session) { view.cook = { ...c(), status: 'missing', session: null }; return draw(); }
    const page = await itemView(store, 'recipe', session.of.lid, session.of.vid) || await itemView(store, 'menu', session.of.lid, session.of.vid) ||
      await itemView(store, 'dish', session.of.lid, session.of.vid) || await itemView(store, 'meal', session.of.lid, session.of.vid);
    view.cook = { ...c(), status: page && !page.unreadable ? 'ready' : 'missing', session, page, steps: page && page.body ? cookSteps(page.body, session.scale) : [], local: await localTimers(store, id), now: nowIso() };
    draw(); arm();
  }

  /** Leaving the screen: nothing keeps running (the wake-up, the redraw, the sound, the screen lock); timers keep their end times. */
  function leave() { clearTimeout(wake); clearInterval(tick); stopRinging(); releaseLock(); wake = tick = null; openId = null; }

  /** Read the session and the device's timers again after a change, keeping the screen as it is. */
  async function refresh() {
    const store = getStore();
    c().session = await getSession(store, c().id);
    c().local = await localTimers(store, c().id);
    c().now = nowIso();
    draw(); arm();
  }
  const reload = refresh;

  // ---- the clock: one wake-up, one redraw per second while visible -------------------------------------------------------------

  function arm() {
    clearTimeout(wake); clearInterval(tick); wake = tick = null;
    const { timers } = derived();
    if (c().status !== 'ready' || !timers.length) { releaseLock(); return; }
    const ms = Math.max(0, Date.parse(timers[0].until) - Date.now());
    wake = setTimeout(check, Math.min(ms, MAX_WAKE));
    if (document.visibilityState === 'visible') { tick = setInterval(() => { c().now = nowIso(); draw(); }, 1000); takeLock(); }
    check();
  }

  /** Any timer whose time has come rings, once: the alarm stays until the cook acts on it. */
  function check() {
    const now = nowIso();
    c().now = now;
    const { timers } = derived();
    const dueNow = timers.filter(t => t.until <= now);
    if (dueNow.length && !c().ringing) { c().ringing = { ...dueNow[0], rangAt: now }; startRinging(); }
    draw();
  }

  document.addEventListener('visibilitychange', () => { if (view.cook && view.cook.status === 'ready' && location.hash.startsWith('#/cook/')) arm(); else releaseLock(); });

  // ---- sound, vibration, screen lock: only while the page is open (a page cannot ring when it is not) ---------------------------

  /** Called from a tap, because a page may not make sound until the person has touched it. */
  function unlockAudio() {
    try { audio = audio || new (window.AudioContext || window.webkitAudioContext)(); if (audio.state === 'suspended') audio.resume(); } catch { /* no sound is not fatal */ }
  }
  function beep() {
    if (c().sound && audio) {
      try {
        [0, 0.25, 0.5].forEach(d => { const o = audio.createOscillator(), g = audio.createGain(); o.connect(g); g.connect(audio.destination); o.frequency.value = 880; g.gain.value = 0.2;
          o.start(audio.currentTime + d); o.stop(audio.currentTime + d + 0.15); });
      } catch { /* ignore */ }
    }
    try { if (c().sound && navigator.vibrate) navigator.vibrate([200, 100, 200]); } catch { /* ignore */ }
  }
  function startRinging() {
    stopRinging(); beep();
    const stopAt = Date.now() + 120000;                          // two minutes of sound, then the alarm stays on screen in silence
    ringLoop = setInterval(() => { if (Date.now() > stopAt) stopRinging(); else beep(); }, 4000);
  }
  function stopRinging() { clearInterval(ringLoop); ringLoop = null; }
  async function takeLock() {
    if (!c().keepAwake || lock || !navigator.wakeLock) return;
    try { lock = await navigator.wakeLock.request('screen'); lock.addEventListener('release', () => { lock = null; }); } catch { lock = null; }
  }
  function releaseLock() { try { if (lock) lock.release(); } catch { /* ignore */ } lock = null; }

  // ---- what the cook does -------------------------------------------------------------------------------------------------------

  async function record(ev) { await addEvent(getStore(), c().id, ev); await reload(); }

  const actions = {
    open, leave, check,
    /** Done on a step: records it (and starts its wait) when tracking; with tracking off there is nothing to record. */
    async done(pkey) {
      unlockAudio();
      const s = derived().v.find(x => x.pkey === pkey);
      if (!s || !tracked()) return;
      await record(doneEvent(s, nowIso(), isoPlus));
    },
    /** A checkbox: ticking is Done; unticking reopens the step. */
    async tick(pkey, on) { if (on) return actions.done(pkey); unlockAudio(); await record({ step: pkey, kind: 'start' }); },
    async skip(pkey) { await record({ step: pkey, kind: 'skip' }); },
    /** The timer button of a step when nothing is being tracked: the wait runs on this device only. */
    async startLocal(pkey) {
      unlockAudio();
      const s = stepOf(pkey);
      await setLocalTimer(getStore(), c().id, pkey, isoPlus(nowIso(), s.wait), s.name || s.text || `step ${s.n}`);
      c().local = await localTimers(getStore(), c().id); draw(); arm();
    },
    /** More time on a timer (the wait was not enough), or none: cancelling reopens a recorded step. */
    async extend(pkey, seconds) {
      const t = derived().timers.find(x => x.pkey === pkey);
      if (!t) return;
      const base = t.until > nowIso() ? t.until : nowIso();
      if (t.local) { await setLocalTimer(getStore(), c().id, pkey, isoPlus(base, seconds), t.name); c().local = await localTimers(getStore(), c().id); arm(); draw(); }
      else await record({ step: pkey, kind: 'wait', until: isoPlus(base, seconds) });
    },
    async cancelTimer(pkey) {
      const t = derived().timers.find(x => x.pkey === pkey);
      if (!t) return;
      if (t.local) { await clearLocalTimer(getStore(), c().id, pkey); c().local = await localTimers(getStore(), c().id); arm(); draw(); }
      else await record({ step: pkey, kind: 'start' });
    },
    /** The alarm: Go to step.  A recorded wait is marked done at the moment it ended, not at the moment the cook noticed. */
    async acknowledge() {
      const r = c().ringing;
      if (!r) return;
      stopRinging(); c().ringing = null;
      if (r.local) await clearLocalTimer(getStore(), c().id, r.pkey);
      else await addEvent(getStore(), c().id, { step: r.pkey, kind: 'done', at: r.until });
      await reload();
      const next = derived().current;
      c().highlight = next ? next.pkey : null;
      draw();
      if (next) setTimeout(() => { const el = document.getElementById(`step-${next.pkey}`); if (el) el.scrollIntoView({ block: 'center' }); }, 50);
      setTimeout(() => { c().highlight = null; draw(); }, 3000);
    },
    async snooze(seconds) { const r = c().ringing; if (!r) return; stopRinging(); c().ringing = null; await actions.extend(r.pkey, seconds); },
    async finish() { await endSession(getStore(), c().id, 'finished'); leave(); await reload(); },
    async abandon() { await endSession(getStore(), c().id, 'abandoned'); leave(); await reload(); },
    setLayout(l) { c().layout = l; prefs.set('cook.layout', l); draw(); setTimeout(() => { const cur = derived().current; const el = cur && document.getElementById(`step-${cur.pkey}`); if (el && l === 'guided') el.scrollIntoView({ block: 'center' }); }, 30); },
    setCheckboxes(on) { c().checkboxes = on; prefs.set('cook.checkboxes', on); draw(); },
    setSound(on) { c().sound = on; prefs.set('cook.sound', on); draw(); },
    toggleSheet(open) { c().sheet = open; draw(); },
    previewAlarm() { unlockAudio(); const t = derived().timers[0]; c().ringing = { pkey: t ? t.pkey : 'preview', name: t ? t.name : 'Preview', until: nowIso(), local: t ? t.local : true, rangAt: nowIso(), preview: true }; startRinging(); draw(); },
  };
  return { actions, derived, tracked, nowIso, remaining };
}
