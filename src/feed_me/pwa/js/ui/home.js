// Home: version stamp, update control, what's in progress, and ways in.
import * as store from '../store.js';
import * as sync from '../sync.js';
import * as update from '../update.js';
import * as catalog from '../catalog.js';
import { h, fmtClock, fmtDateTime, fmtDuration, timeAgo } from '../util.js';
import { entityName } from '../model.js';
import { badge, btn, link, navigate, section, toast } from './common.js';
import { recipeCard } from './recipes.js';
import { icon } from './icon.js';

export async function home(ctx) {
  ctx.live();
  const recipes = store.all('recipe');
  const insts = store.all('instance');
  const activeShops = insts.filter((i) => i.kind === 'shop' && !i.finished && store.get(i.of));
  const activePreps = insts.filter((i) => i.kind === 'prep' && !i.finished && i.of && store.get(i.of));
  const upcoming = store.all('prep_timeline').filter((t) => t.tl && new Date(t.tl.mealAt) > Date.now() - 2 * 3600000 && !insts.some((i) => i.of === t.id && i.finished))
    .sort((a, b) => a.tl.mealAt.localeCompare(b.tl.mealAt));
  const recent = insts.filter((i) => i.kind === 'prep' && i.finished && (i.recipes || []).length).sort((a, b) => b.finished.localeCompare(a.finished)).slice(0, 4);
  const up = update.info;
  const eqCount = (store.inventory().equipment || []).length;
  const out = h('div');
  ctx.onDestroy(update.onUpdate(() => ctx.rerender()));

  out.append(h('div', { class: 'card', style: { background: 'var(--accent-soft)' } },
    h('h1', 'feed-me'),
    h('p', { class: 'meta', id: 'home-version' }, update.versionText()),
    h('div', { class: 'row' },
      btn(up.checking ? 'Checking…' : 'Check for updates', async () => { await update.check(); toast(update.updateAvailable() ? 'An update is ready' : 'You have the latest version', update.updateAvailable() ? 'good' : ''); }, 'small', { disabled: up.checking }),
      update.updateAvailable() ? btn('Update now', () => update.apply(), 'small primary') : null)));

  if (!recipes.length) {
    out.append(h('div', { class: 'card' }, h('h2', 'Welcome'),
      h('p', 'Everything you create is stored in this browser. To get started, load the starter recipes (Japanese, Mediterranean, Greek, Indian, Mexican, American and fusion dishes, from vegan to beef) or write your own.'),
      h('div', { class: 'row' }, btn('Load all starter recipes', async () => {
        try {
          const sel = { enabled: true, ethnicity: [], diet: 'beef', courses: [] };
          const p = await catalog.plan(sel);
          await catalog.apply(p);
          await store.updateSettings({ starter: sel });
          toast(`Loaded ${catalog.catalogCount()} recipes`, 'good');
        } catch (e) { toast(`Could not load the catalog: ${e.message}`, 'error'); }
      }, 'primary'), btn('Choose which…', () => navigate('/settings')), btn('Write a recipe', () => navigate('/recipe/new')))));
  }
  if (recipes.length && !eqCount) {
    out.append(h('div', { class: 'card' }, h('p', 'Tell feed-me what equipment you have so suggestions fit your kitchen.'), btn('Set up my kitchen', () => navigate('/kitchen'), 'small primary')));
  }

  const nextBits = [];
  for (const i of activeShops) {
    const l = store.get(i.of);
    const live = (l.items || []).filter((x) => !x.deleted);
    nextBits.push(h('li', link(`/list/${l.id}`, `🛒 ${l.name}`), h('small', ` ${live.filter((x) => i.checks?.[x.id]).length}/${live.length} checked`)));
  }
  for (const t of upcoming.slice(0, 3)) {
    const i = activePreps.find((x) => x.of === t.id);
    const tasks = t.tl.tasks;
    const next = tasks.find((k) => !i?.checks?.[k.id]?.done);
    nextBits.push(h('li', link(`/prep/${t.id}`, `⏱ ${t.name}`), h('small', ` ready ${fmtDateTime(new Date(t.tl.mealAt))}`), next ? h('small', { style: { display: 'block' } }, `next: ${fmtClock(new Date(next.start))} ${next.text.slice(0, 70)}`) : null));
  }
  if (nextBits.length) out.append(section('In progress', h('ul', { class: 'plain', style: { lineHeight: 1.9 } }, nextBits)));

  out.append(section('Start here', h('div', { class: 'row' },
    btn('🔎 Find me a meal', () => navigate('/find'), 'primary'), btn('📖 Browse recipes', () => navigate('/recipes')),
    btn('🍽️ My meals', () => navigate('/sets')), btn('🛒 Shopping', () => navigate('/lists')), btn('⏱ Prep', () => navigate('/preps')), btn('+ New recipe', () => navigate('/recipe/new')))));

  if (recent.length) {
    out.append(section('Recently cooked', h('ul', { class: 'plain' }, recent.map((i) => h('li', { style: { padding: '.2rem 0' } }, h('small', `${timeAgo(i.finished)}  `), (i.recipes || []).map((r) => store.get(r)).filter(Boolean).map((r, k) => [k ? ', ' : '', link(`/recipe/${r.id}`, r.name)]))))));
  }
  const mine = recipes.filter((r) => !r.catalog).sort((a, b) => (b.updated || '').localeCompare(a.updated || '')).slice(0, 4);
  if (mine.length) out.append(section('Your recent recipes', h('div', { class: 'grid' }, mine.map((r) => recipeCard(r)))));
  return out;
}
