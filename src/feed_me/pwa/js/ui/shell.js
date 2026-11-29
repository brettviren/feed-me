// The frame around every page: top bar, update banner, page, toolbar (pwa.md 7).
import { html } from '../vendor/lit-html.js';
import { href } from './router.js';
import { pageOf, home, stub, settings, banner, browse, data } from './pages.js';
import { bannerVisible } from './update.js';

const TOOLBAR = [
  ['home', '⌂', 'Home', 'home'], ['browse', '▦', 'Browse', 'browse'], ['draft', '＋', 'New', 'new'],
  ['cook', '🍳', 'Cook', 'cook'], ['kitchens', '🏠', 'Kitchen', 'kitchen'],
];

function body(route, ctx) {
  if (route.name === 'home') return home(ctx);
  if (route.name === 'settings') return settings(ctx);
  if (route.name === 'browse') return browse(ctx, route);
  if (route.name === 'data') return data(ctx);
  return stub(route);
}

export function shell(route, ctx) {
  const page = pageOf(route);
  const showBanner = bannerVisible({ phase: ctx.update.phase, route: route.name, dirty: ctx.dirty, later: ctx.laterPressed });
  return html`
    <div class="device">
      <header class="topbar">
        <span class="title">${page.title}</span>
        <a class="icon" href=${href('search')} aria-label="Search">⌕</a>
        <a class="icon" href=${href('inbox')} aria-label="Inbox">🔔</a>
      </header>
      ${showBanner ? banner(ctx) : ''}
      <main id="main">${body(route, ctx)}</main>
      <nav class="tool" aria-label="Main">
        ${TOOLBAR.map(([name, glyph, text, nav]) => html`
          <a href=${href(name)} class=${page.nav === nav ? 'on' : ''} aria-current=${page.nav === nav ? 'page' : 'false'}><span class="g">${glyph}</span>${text}</a>`)}
      </nav>
    </div>`;
}
