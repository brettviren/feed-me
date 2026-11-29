// Start-up: the router, the update flow and the first frame.  Pages and state are in ui/; this file only wires them.
import { render } from './vendor/lit-html.js';
import { APP_VERSION, BUILD, BUILT } from './build.js';
import { parse } from './ui/router.js';
import { shell } from './ui/shell.js';
import { createUpdater, autoApplyNow } from './ui/update.js';
import * as prefs from './ui/prefs.js';

const root = document.getElementById('app');
const running = { version: APP_VERSION, build: BUILD, built: BUILT };
const view = { update: null, laterPressed: false, autoApply: !!prefs.get('autoApply', false), dirty: false };

const updater = createUpdater({
  container: 'serviceWorker' in navigator ? navigator.serviceWorker : null,
  reload: () => location.reload(),
  beforeApply: async () => { /* unsaved drafts are written on every change; the storage layer will flush here */ },
  onChange: s => {
    view.update = s;
    if (s.checkedAt) prefs.set('checkedAt', s.checkedAt);
    draw();
    if (autoApplyNow({ enabled: view.autoApply, phase: s.phase, route: parse(location.hash).name, dirty: view.dirty })) updater.apply();
  },
});
view.update = { ...updater.state };

const clock = ms => new Date(ms).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });

function draw() {
  const route = parse(location.hash);
  const checked = view.update.checkedAt || prefs.get('checkedAt');
  render(shell(route, {
    ...view, running,
    checkedAtText: checked ? clock(checked) : '',
    check: () => updater.check(),
    apply: () => updater.apply(),
    later: () => { view.laterPressed = true; draw(); },
    setAutoApply: e => { view.autoApply = e.target.checked; prefs.set('autoApply', view.autoApply); draw(); },
  }), root);
  document.title = `feed-me`;
}

addEventListener('hashchange', () => { draw(); document.getElementById('main')?.scrollTo(0, 0); });
// Check when the page opens (init) and when it returns to the foreground; there is no timer (pwa.md 15.3).
document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') updater.check(); });
addEventListener('online', () => updater.check());

root.replaceChildren();   // the "Starting…" text of index.html: lit-html adds to a container, it does not clear it
draw();
updater.init();
