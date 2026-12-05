// The frame around every page: top bar, update banner, page, toolbar (pwa.md 7).
import { html } from '../vendor/lit-html.js';
import { href } from './router.js';
import { pageOf, titleOf, home, stub, settings, banner, browse, data, ITEM_TYPES } from './pages.js';
import { searchPage } from './search-page.js';
import { itemPage } from './item-page.js';
import { cookPage, cookPicker, alarmPanel } from './cook-page.js';
import { backendPage } from './backend-page.js';
import { availablePage, sharedPage } from './available-page.js';
import { inboxPage } from './inbox-page.js';
import { catalogPage } from './catalog-page.js';
import { editPage, newPage } from './edit-page.js';
import { kitchenPage } from './kitchen-page.js';
import { planPage } from './plan-page.js';
import { listsPage } from './lists-page.js';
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
  if (route.name === 'search') return searchPage(ctx, route);
  if (route.name === 'backend') return backendPage(ctx);
  if (route.name === 'available') return availablePage(ctx, route);
  if (route.name === 'shared') return sharedPage(ctx);
  if (route.name === 'inbox') return inboxPage(ctx);
  if (route.name === 'catalog') return catalogPage(ctx, route);
  if (route.name === 'draft') return newPage(ctx);
  if (route.name === 'edit') return editPage(ctx, route);
  if (route.name === 'kitchens' || route.name === 'kitchen') return kitchenPage(ctx, route);
  if (route.name === 'plan') return planPage(ctx, route);
  if (route.name === 'lists' || route.name === 'list') return listsPage(ctx, route);
  if (route.name === 'cook') return route.args[0] ? cookPage(ctx, route) : cookPicker(ctx);
  if (ITEM_TYPES.includes(route.name)) return itemPage(ctx, route);
  return stub(route);
}

export function shell(route, ctx) {
  const page = pageOf(route);
  const unread = (ctx.net && ctx.net.link && ctx.net.sync.unread) || 0;
  const showBanner = bannerVisible({ phase: ctx.update.phase, route: route.name, dirty: ctx.dirty, later: ctx.laterPressed });
  return html`
    <div class="device">
      <header class="topbar">
        <span class="title">${titleOf(route, ctx)}</span>
        <a class="icon" href=${href('search')} aria-label="Search">⌕</a>
        <a class="icon bell" href=${href('inbox')} aria-label=${unread ? `Inbox, ${unread} unread` : 'Inbox'}>🔔${unread ? html`<span class="badge">${unread > 9 ? '9+' : unread}</span>` : ''}</a>
      </header>
      ${showBanner ? banner(ctx) : ''}
      ${route.name === 'cook' && route.args[0] && ctx.cook.ringing ? alarmPanel(ctx, ctx.cookDerived()) : ''}
      <main id="main">${ctx.back ? html`<a class="backchip" data-nochip href=${ctx.back.href}>← Back to ${ctx.back.title}</a>` : ''}${body(route, ctx)}</main>
      <nav class="tool" aria-label="Main">
        ${TOOLBAR.map(([name, glyph, text, nav]) => html`
          <a href=${href(name)} class=${page.nav === nav ? 'on' : ''} aria-current=${page.nav === nav ? 'page' : 'false'}><span class="g">${glyph}</span>${text}</a>`)}
      </nav>
    </div>`;
}
