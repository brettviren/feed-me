// More: import queue, tags, settings.
import * as store from '../store.js';
import * as sync from '../sync.js';
import * as update from '../update.js';
import * as catalog from '../catalog.js';
import * as db from '../db.js';
import { h, clear, fmtDateTime, parseServerList, timeAgo, toLocalInput, uid } from '../util.js';
import { COURSES, DIET_LABEL, ETHNICITIES, SPECTRUM, TYPE_LABEL, entityName } from '../model.js';
import { icon } from './icon.js';
import { badge, btn, chips, confirmDialog, dialog, empty, field, link, navigate, pageHeader, photoInput, promptDialog, section, select, tagChips, toast } from './common.js';

// --- hub -----------------------------------------------------------------------------------------------
export async function moreView(ctx) {
  ctx.live();
  const tile = (path, title, text) => h('a', { class: 'recipe-card', href: '#' + path }, h('h3', title), h('p', { class: 'meta' }, text));
  const nots = sync.status.notices.length;
  return h('div', pageHeader('More'), h('div', { class: 'grid' },
    tile('/find', 'Find me a meal', 'Constraint-based suggestions.'),
    tile('/kitchen', 'My kitchen', 'Equipment you own and ingredients on hand.'),
    
    tile('/import', 'Import or ask', 'Import from a web page, text or photo, or describe what you want in words.'),
    tile('/share', 'Sharing', nots ? `${nots} change${nots > 1 ? 's' : ''} to review` : 'Share recipes, ratings and lists with others.'),
    tile('/settings', 'Settings', 'Units, starter recipes, account, updates, backup.')));
}

// Text typed into the import boxes lives here as well as in the field, so it survives the page being redrawn (a sync
// arriving, say) and stays until it is submitted or the user deletes it.
const drafts = { ask: '', describe: '', url: '', text: '' };
const draftOf = (el, key) => { el.value = drafts[key]; el.addEventListener('input', () => { drafts[key] = el.value; }); return el; };
const sent = (el, key) => { drafts[key] = ''; el.value = ''; };

// --- import queue ---------------------------------------------------------------------------------------
export async function importView(ctx) {
  ctx.live();
  if (!sync.isLinked()) {
    return h('div', pageHeader('Import or ask'), empty('Importing from the web or a photo is done by the backend with help from an LLM, so this device needs to be linked to a feed-me server.', link('/settings', h('span', { class: 'btn primary' }, 'Open settings')),
      link('/recipe/new', h('span', { class: 'btn' }, 'Type a recipe in instead'))));
  }
  const url = draftOf(h('input', { type: 'url', class: 'wide', placeholder: 'https://example.com/recipe' }), 'url');
  const text = draftOf(h('textarea', { rows: 6, placeholder: 'Paste a recipe here: its ingredients and method, as written anywhere…', 'aria-label': 'recipe text' }), 'text');
  const describe = draftOf(h('textarea', { rows: 4, placeholder: 'Describe the dish, eg: a couple of low-cholesterol sweet potato and candied pecan sides for Thanksgiving, for 8', 'aria-label': 'recipe description' }), 'describe');
  const describeExamples = ['A make-ahead vegetarian gravy for six', 'A quick weeknight miso salmon with rice for two, one sheet pan', 'Two gluten-free desserts that bake at the same oven temperature'];
  const ask = draftOf(h('textarea', { rows: 4, placeholder: 'Describe what you want, eg: a mostly vegetarian Thanksgiving for two, easy dishes, Japanese and American, with two desserts', 'aria-label': 'request' }), 'ask');
  const examples = ['Find three easy vegan Indian dinners and make them a work-week batch', 'Look online for a good miso-glazed eggplant recipe and add it', 'Make a Greek mezze meal for six, mostly vegetarian, using my equipment'];
  const list = h('div');
  const drawQueue = async () => {
    const items = await sync.refreshQueue();
    clear(list);
    if (!items.length) { list.append(h('p', { class: 'muted' }, 'Nothing queued.')); return; }
    const route = (c) => ({ recipe: 'recipe', meal: 'set', batch: 'set' }[c.type]);
    list.append(h('ul', { class: 'plain' }, items.map((i) => h('li', { style: { padding: '.5rem 0', borderBottom: '1px solid var(--line)' } },
      h('div', { class: 'row' }, badge(i.status, i.status === 'done' ? 'good' : i.status === 'failed' ? 'warn' : ''), badge(i.kind),
        h('span', { class: 'grow' }, i.payload.url || (i.payload.text || '').slice(0, 90) || 'photo'),
        i.result?.created?.length > 1 && i.kind === 'describe' ? null :
        i.result?.entity ? link(`/recipe/${i.result.entity}`, i.result.name) : null, h('small', timeAgo(i.created)),
        i.status !== 'running' ? btn('✕', async () => { await sync.api(`/api/queue/${i.id}`, { method: 'DELETE' }); drawQueue(); }, 'small ghost', { 'aria-label': 'remove' }) : null),
      i.error ? h('small', { class: 'pill-warn', style: { display: 'block' } }, i.error) : null,
      i.result?.summary ? h('p', { class: 'meta' }, i.result.summary) : null,
      i.result?.warnings?.length ? h('details', { class: 'meta' }, h('summary', `${i.result.warnings.length} thing${i.result.warnings.length > 1 ? 's' : ''} to check`), h('ul', i.result.warnings.map((w) => h('li', w)))) : null,
      i.result?.created?.length ? h('div', { class: 'chips' }, i.result.created.filter((c) => route(c)).map((c) => h('a', { class: 'chip', href: `#/${route(c)}/${c.id}` }, `${c.type}: ${c.name}`))) : null))));
  };
  const submit = async (fn) => { try { await fn(); toast('Queued. It will appear in your recipes after the server processes it.', 'good'); drawQueue(); } catch (e) { toast(e.message, 'error'); } };
  drawQueue();
  const timer = setInterval(drawQueue, 8000);
  ctx.onDestroy(() => clearInterval(timer));
  return h('div', pageHeader('Import or ask'),
    h('p', { class: 'muted' }, 'Requests go into the server’s queue. An LLM (or, for pages with recipe markup, a plain parser) converts them into feed-me recipes, which arrive the next time this app syncs. The server admin may process the queue automatically or by hand.'),
    section('Describe a recipe', h('div', {},
      h('p', { class: 'muted' }, 'Say what dish you want and the server’s LLM writes the recipe, with every step timed and tied to its equipment and oven temperature so it fits into prep timelines with your other recipes.'),
      describe, h('div', { class: 'chips' }, describeExamples.map((x) => h('button', { type: 'button', class: 'chip', onclick: () => { describe.value = drafts.describe = x; describe.focus(); } }, x))),
      btn('Write it', () => describe.value.trim() && submit(async () => { await sync.enqueue('describe', { text: describe.value.trim() }); sent(describe, 'describe'); }), 'primary'))),
    section('Import a recipe from text', h('div', {},
      h('p', { class: 'muted' }, 'Paste a recipe you have (from a book, a message, a site). The LLM keeps its ingredients and method but restructures the steps for timelines: implicit work becomes steps, parts that can be made in parallel are separated, and missing times are estimated.'),
      text, btn('Import it', () => text.value.trim() && submit(async () => { await sync.enqueue('text', { text: text.value }); sent(text, 'text'); }), 'primary'))),
    section('Ask feed-me', h('div', {},
      h('p', { class: 'muted' }, 'For bigger requests: an assistant on the server can search the web, read recipe pages, and create recipes, meals and batch plans in your collection (it cannot delete or change anything you already have, or touch other people’s data).'),
      ask, h('div', { class: 'chips' }, examples.map((x) => h('button', { type: 'button', class: 'chip', onclick: () => { ask.value = drafts.ask = x; ask.focus(); } }, x))),
      btn('Queue request', () => ask.value.trim() && submit(async () => { await sync.enqueue('directive', { text: ask.value.trim() }); sent(ask, 'ask'); }), 'primary'))),
    section('From a web page', h('div', {}, url, h('div', { class: 'row', style: { marginTop: '.5rem' } }, btn('Queue URL', () => url.value.trim() && submit(async () => { await sync.enqueue('url', { url: url.value.trim() }); sent(url, 'url'); }), 'primary')))),
    section('From a photo', h('div', {}, h('p', { class: 'muted' }, 'A photo of a recipe page or of a finished dish.'), photoInput((f) => submit(() => sync.enqueuePhoto(f)), 'Take or choose a photo'))),
    section('Queue', h('div', {}, list, btn('Refresh', drawQueue, 'small'))));
}

// --- settings ----------------------------------------------------------------------------------------------------
function download(name, data) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 1)], { type: 'application/json' }));
  const a = h('a', { href: url, download: name });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
}

const updateLine = () => {
  const up = update.info;
  return up.latest ? (up.latest.build === up.running?.build && !up.waiting ? 'You are running the latest build.' : `Server has build ${up.latest.build} (built ${fmtDateTime(new Date(up.latest.built))}).`) : 'Not checked yet.';
};

export async function settingsView(ctx) {
  const s = store.settings();
  const body = h('div');
  const draw = async () => {
    clear(body);
    const linked = sync.isLinked();
    const up = update.info;
    body.append(
      section('This app', h('div', {},
        h('p', { id: 'ver-line' }, update.versionText()),
        h('p', { class: 'meta', id: 'upd-line' }, updateLine(), up.error ? ` (${up.error})` : ''),
        h('div', { class: 'row' },
          btn(up.checking ? 'Checking…' : 'Check for updates', () => update.check().then(draw), '', { disabled: up.checking }),
          update.updateAvailable() ? btn('Update now', () => update.apply(), 'primary') : null,
          btn('Clear app cache', async () => { if (await confirmDialog('Delete the cached app files and reload? Your recipes and lists are not touched.', { ok: 'Clear' })) update.hardRefresh(); })),
        h('label', { class: 'row', style: { marginTop: '.5rem' } }, h('input', { type: 'checkbox', checked: update.getAutoApply(), onchange: (e) => update.setAutoApply(e.target.checked) }), 'Apply updates automatically (handy while developing)'))),
      section('Cooking preferences', h('div', {},
        field('Measurement units', select([['us', 'US (cups, oz, lb)'], ['metric', 'Metric (ml, g)']], s.units, (v) => store.updateSettings({ units: v }))),
        field('People cooking at once', h('input', { type: 'number', min: 1, max: 6, value: s.cooks, onchange: (e) => store.updateSettings({ cooks: Math.max(1, +e.target.value || 1) }) })),
        h('label', { class: 'row' }, h('input', { type: 'checkbox', checked: s.prepAhead, onchange: (e) => store.updateSettings({ prepAhead: e.target.checked }) }), 'Prepare make-ahead steps the evening before when a meal is more than a day away'),
        field('Evening-before prep should be done by', h('input', { type: 'time', value: s.prepEvening, onchange: (e) => store.updateSettings({ prepEvening: e.target.value || '19:00' }) })))),
      await catalogSection(s, draw),
      accountSection(linked, draw),
      section('Your data', h('div', {},
        h('p', { class: 'muted' }, 'All data is stored in this browser. Backups: export a JSON file here, or link a backend and it will be backed up each sync.'),
        h('div', { class: 'row' },
          btn('Export everything (JSON)', () => { const ents = store.allIncludingDeleted().filter((e) => !e.catalog).map(store.stripLocal); download(`feed-me-${new Date().toISOString().slice(0, 10)}.json`, { app: 'feed-me', exported: new Date().toISOString(), entities: ents }); }),
          h('span', {}, h('input', { type: 'file', accept: 'application/json', hidden: true, id: 'imp-file', onchange: async (e) => { await importFile(e.target.files[0]); e.target.value = ''; } }), btn('Import JSON…', () => document.getElementById('imp-file').click())),
          btn('Erase all local data…', async () => {
            if (!(await confirmDialog('Erase every recipe, list, note and setting stored in this browser? This cannot be undone (data already synced to a backend stays there).', { ok: 'Erase everything', danger: true }))) return;
            await db.wipeAll();
            location.hash = '#/';
            location.reload();
          }, 'danger')),
        h('p', { class: 'meta' }, `${store.allIncludingDeleted().filter((e) => !e.catalog && !e.deleted).length} items of yours · ${catalog.catalogCount()} built-in recipes loaded · local format v${db.SCHEMA}`))));
  };
  await draw();
  const off = update.onUpdate(() => { const l = document.getElementById('upd-line'); if (l) l.textContent = updateLine() + (update.info.error ? ` (${update.info.error})` : ''); });
  ctx.onDestroy(off);
  return h('div', pageHeader('Settings'), body);
}

async function importFile(file) {
  if (!file) return;
  try {
    const doc = JSON.parse(await file.text());
    const ents = Array.isArray(doc) ? doc : doc.entities;
    if (!Array.isArray(ents)) throw new Error('no entities found');
    const me = store.state.user || 'local';
    const recs = ents.filter((e) => e?.type && TYPE_LABEL[e.type]).map((e) => ({ ...e, id: e.id || uid(), owner: me, rev: 0, _base: 0, _dirty: true, updated: e.updated || new Date().toISOString(), deleted: !!e.deleted, tags: e.tags || [] }));
    await store.putRaw(recs);
    toast(`Imported ${recs.length} items`, 'good');
  } catch (e) { toast(`Import failed: ${e.message}`, 'error'); }
}

// --- starter catalog selection ----------------------------------------------------------------------------------------
async function catalogSection(s, redraw) {
  const cur = { enabled: false, ethnicity: [], diet: 'beef', courses: [], ...(s.starter || {}) };
  const box = h('div');
  let idx = null;
  try { idx = await catalog.fetchIndex(); } catch { /* offline */ }
  const sel = { ...cur };
  const preview = h('p', { class: 'meta' }, '');
  const refreshPreview = async () => {
    if (!idx) return;
    try {
      const p = await catalog.plan(sel);
      preview.textContent = sel.enabled ? `Would add ${p.add.filter((e) => e.type === 'recipe').length} recipes, update ${p.update.filter((e) => e.type === 'recipe').length}, remove ${p.remove.length}${p.keep.length ? ` (${p.keep.length} more kept because you used them)` : ''}.` : `Would remove ${p.remove.length} built-in recipes${p.keep.length ? ` and ask about ${p.keep.length} you used` : ''}.`;
    } catch (e) { preview.textContent = `Can’t reach the server for the catalog: ${e.message}`; }
  };
  if (!idx) return section('Starter recipes', h('p', { class: 'muted' }, `The catalog comes from the feed-me server. ${catalog.catalogCount()} built-in recipes are loaded now. Connect to the server to change the selection.`));
  const ethOpts = [...new Set(idx.items.filter((i) => i.type === 'recipe').flatMap((i) => i.ethnicity || []))].sort();
  box.append(
    h('p', { class: 'muted' }, `The catalog has ${idx.counts.recipe} recipes, ${idx.counts.meal + idx.counts.batch} ready-made meals and batch plans. Choose what to include; unchecking later removes them (after asking).`),
    h('label', { class: 'row' }, h('input', { type: 'checkbox', checked: sel.enabled, onchange: (e) => { sel.enabled = e.target.checked; refreshPreview(); } }), 'Include built-in recipes'),
    field('Cuisines (none selected = all)', chips(ethOpts, { selected: sel.ethnicity, onToggle: (v) => { sel.ethnicity = v; refreshPreview(); } })),
    field('Include recipes up to this point on the plant-to-animal spectrum', select(SPECTRUM.map((d) => [d, DIET_LABEL[d]]), sel.diet, (v) => { sel.diet = v; refreshPreview(); })),
    field('Courses (none selected = all)', chips(COURSES, { selected: sel.courses, onToggle: (v) => { sel.courses = v; refreshPreview(); } })),
    preview,
    btn('Apply', async () => {
      try {
        const p = await catalog.plan(sel);
        let removeUsed = false;
        if (p.remove.length || p.keep.length) {
          const choice = await dialog({
            title: 'Remove unchecked recipes?',
            body: h('div', {}, h('p', `${p.remove.length} built-in recipes/sets no longer match your selection and will be removed.`),
              p.keep.length ? h('p', `${p.keep.length} others no longer match but you have prepared, rated, noted, tagged or built meals from them: ${p.keep.slice(0, 6).map((e) => e.name).join(', ')}${p.keep.length > 6 ? '…' : ''}`) : null,
              h('p', { class: 'muted' }, 'Recipes you copied or edited are yours and are never removed.')),
            actions: [{ label: 'Cancel', value: 'cancel' }, p.keep.length ? { label: 'Remove all unchecked', value: 'all', cls: 'danger' } : null, { label: p.keep.length ? 'Remove, keep the ones I used' : 'Remove', value: 'unused', cls: 'primary' }].filter(Boolean),
          });
          if (!choice || choice === 'cancel') return;
          removeUsed = choice === 'all';
        }
        await catalog.apply(p, { removeUsed });
        await store.updateSettings({ starter: sel });
        toast(`Catalog updated: ${catalog.catalogCount()} recipes`, 'good');
        redraw();
      } catch (e) { toast(`Catalog update failed: ${e.message}`, 'error'); }
    }, 'primary'));
  refreshPreview();
  return section(`Starter recipes (${catalog.catalogCount()} loaded)`, box);
}

// --- account / backend -------------------------------------------------------------------------------------------------
function accountSection(linked, redraw) {
  const box = h('div');
  const serverIn = h('textarea', { class: 'wide', rows: Math.max(2, sync.servers().length), spellcheck: false, value: sync.servers().join('\n'), placeholder: 'https://feed-me.example.org\nhttp://192.168.1.10:8765' });
  const urls = () => parseServerList(serverIn.value);
  const nameIn = h('input', { type: 'text', placeholder: 'username', autocomplete: 'username' });
  const codeIn = h('input', { type: 'text', placeholder: 'invite code, eg 1a2b-3c4d-5e6f', autocomplete: 'one-time-code' });
  const label = `${navigator.userAgentData?.platform || navigator.platform || 'browser'} ${new Date().toISOString().slice(0, 10)}`;
  const run = async (fn, okMsg) => { try { await fn(); toast(okMsg, 'good'); redraw(); } catch (e) { toast(e.message, 'error'); } };
  if (!linked) {
    box.append(
      h('p', { class: 'muted' }, 'Optional. Link this device to a feed-me server to back up your data, share with other people and import recipes. Ask the server’s admin for a username and invite code (`feed-me user add NAME`).'),
      field('Server URLs (one per line; the first that answers is used)', serverIn), field('Username', nameIn), field('Invite code', codeIn),
      h('div', { class: 'row' }, btn('Link this device', () => run(() => sync.claim(urls(), nameIn.value.trim().toLowerCase(), codeIn.value.trim(), label), 'Linked and synced'), 'primary'),
        btn('Register (if the server allows)', () => run(() => sync.register(urls(), nameIn.value.trim().toLowerCase(), label), 'Registered and synced'))));
  } else {
    const st = sync.status;
    box.append(
      h('p', {}, 'Linked to ', h('b', store.meta('server') || sync.servers()[0]), ' as ', h('b', store.state.user)),
      h('details', { class: 'muted' }, h('summary', sync.servers().length > 1 ? `${sync.servers().length} backend URLs known` : 'Backend URL'),
        h('p', 'Give every address this backend answers on (home network, tailnet, a proxy). When the one in use stops answering, the app tries the others in order.'),
        serverIn, h('div', { class: 'row' }, btn('Save URLs', () => run(() => sync.setServers(urls()), 'Saved')))),
      h('p', { class: 'meta' }, st.last ? `Last sync ${fmtDateTime(new Date(st.last))}` : 'Not synced yet', st.error ? ` · ${st.error}` : '', ` · ${store.dirtyCount()} changes waiting`),
      h('div', { class: 'row' }, btn('Sync now', () => run(() => sync.syncNow(), 'Synced'), 'primary'),
        btn('Add another device…', async () => { try { const r = await sync.newInvite(); await dialog({ title: 'Invite code', body: [h('p', 'On the other device open feed-me, go to Settings and link with:'), h('p', h('b', store.state.user), ' / ', h('code', { style: { fontSize: '1.3rem' } }, r.code)), h('p', { class: 'muted' }, `Valid for ${r.hours} hours, one use.`)], actions: [{ label: 'Done', value: true, cls: 'primary' }] }); } catch (e) { toast(e.message, 'error'); } }),
        btn('Unlink…', async () => { if (await confirmDialog('Unlink this device? Your own recipes and lists stay here, but anything other people shared with you is removed from this device.', { ok: 'Unlink', danger: true })) { await sync.unlink(); redraw(); } }, 'danger')));
    sync.me().then((me) => {
      box.append(h('h3', 'Your devices'), h('ul', { class: 'plain' }, me.devices.filter((d) => !d.revoked).map((d) => h('li', { class: 'row', style: { padding: '.2rem 0' } },
        h('span', { class: 'grow' }, `${d.label || 'device'} ${d.id === me.device ? '(this one)' : ''}`), h('small', d.last_seen ? timeAgo(d.last_seen) : ''),
        d.id !== me.device ? btn('Revoke', async () => { await sync.revokeDevice(d.id); redraw(); }, 'small danger') : null))));
    }).catch(() => {});
  }
  return section('Backend account', box);
}
