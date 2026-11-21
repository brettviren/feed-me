// Sharing: who may see or edit what, plus notices of changes made by others.
import * as store from '../store.js';
import * as sync from '../sync.js';
import { h, clear, timeAgo } from '../util.js';
import { TYPE_LABEL, entityName } from '../model.js';
import { badge, btn, chips, empty, field, link, navigate, pageHeader, pickEntities, section, select, toast } from './common.js';
import { icon } from './icon.js';

const ACCESS_TEXT = { read: 'can view', write: 'can edit', none: 'is blocked from' };

function describe(g) {
  if (g.kind === 'all') return 'everything of mine';
  if (g.kind === 'type') return `all my ${TYPE_LABEL[g.value]?.toLowerCase() || g.value}s`;
  const e = store.get(g.value);
  if (g.kind === 'tag') return `everything tagged #${e?.name || g.value}`;
  return e ? `“${entityName(e)}”${e.type === 'meal' || e.type === 'batch' ? ' and its recipes' : ''}` : g.value;
}

export async function shareView(ctx) {
  if (!sync.isLinked()) {
    return h('div', pageHeader('Sharing'), empty('Sharing needs a feed-me backend. Link this device to one in Settings to share recipes, ratings and shopping lists with other people.', link('/settings', h('span', { class: 'btn primary' }, 'Open settings'))));
  }
  const q = new URLSearchParams(ctx.query || '');
  const target = q.get('entity') ? store.get(q.get('entity')) : null;
  if (target?.catalog) {
    return h('div', pageHeader('Sharing'), h('div', { class: 'card' }, h('p', `“${entityName(target)}” is a built-in recipe that everyone already has.`),
      h('p', { class: 'muted' }, 'To share your own version (with your changes, ratings and notes), make a copy first.'),
      h('div', { class: 'row' }, btn('Make a copy and share it', async () => { const c = await store.fork(target.id); navigate(`/share?entity=${c.id}`); }, 'primary'), btn('Back', () => history.back()))));
  }
  const body = h('div');
  const draw = async () => {
    clear(body);
    let data;
    try { data = await sync.grants(); } catch (e) { body.append(h('p', { class: 'pill-warn' }, `Can’t reach the server: ${e.message}`)); return; }
    const notices = sync.status.notices;

    // new share form
    const friends = friendList(data);
    const picked = new Set(q.get('with') ? [q.get('with')] : []);
    const who = h('input', { type: 'text', placeholder: friends.length ? 'type a name to find a friend…' : 'their feed-me username', list: 'known-users', autocomplete: 'off', 'aria-label': 'friend’s username' });
    const friendBox = h('div', { class: 'friend-chips' });
    const drawFriends = () => {
      clear(friendBox);
      const names = [...new Set([...friends, ...picked])];
      friendBox.append(names.length ? chips(names.map((n) => [n, n]), { selected: [...picked], onToggle: (v) => { picked.clear(); v.forEach((x) => picked.add(x)); } }) : h('p', { class: 'muted' }, 'No friends yet. Type a username below; people you share with are remembered here.'));
    };
    const addFriend = async () => {
      const name = who.value.trim().toLowerCase();
      if (!name) return;
      if (name === store.state.user) { toast('That is you', 'error'); return; }
      who.value = ''; // clear at once so typing the next name is not lost while we check this one
      if (!(await sync.userExists(name))) { who.value = name; toast(`No feed-me user named “${name}” on this server`, 'error'); return; }
      picked.add(name);
      if (!friends.includes(name)) { friends.push(name); await store.updateSettings({ friends: [...new Set([...(store.settings().friends || []), name])] }); }
      drawFriends();
    };
    who.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); addFriend(); } });
    who.addEventListener('change', () => { if (friends.includes(who.value.trim().toLowerCase())) addFriend(); });
    drawFriends();
    const subject = q.get('entity') ? store.get(q.get('entity')) : null;
    let kind = subject ? 'entity' : 'type';
    let value = q.get('entity') || 'recipe';
    let access = 'read';
    const valueBox = h('div');
    const drawValue = () => {
      clear(valueBox);
      if (kind === 'all') valueBox.append(h('p', { class: 'muted' }, 'Everything you own, now and in future.'));
      else if (kind === 'type') valueBox.append(select(Object.entries(TYPE_LABEL).filter(([k]) => !['settings', 'inventory'].includes(k)).map(([k, v]) => [k, `All ${v.toLowerCase()}s`]), value, (v) => { value = v; }));
      else if (kind === 'tag') {
        valueBox.append(select([['', '— choose a tag —'], ...store.all('tag').map((t) => [t.id, `#${t.name}`])], value, (v) => { value = v; }));
      } else {
        const label = h('span', { class: 'meta' }, store.get(value) ? entityName(store.get(value)) : 'nothing chosen');
        valueBox.append(h('div', { class: 'row' }, btn('Choose…', async () => {
          const ids = await pickEntities({ title: 'Choose what to share', types: ['recipe', 'meal', 'batch', 'shopping_list', 'prep_timeline'], multi: false });
          if (ids?.[0]) { value = ids[0]; label.textContent = entityName(store.get(value)); }
        }), label));
      }
    };
    const kindSel = select([['entity', subject ? `Just “${entityName(subject)}”` : 'One recipe, meal, list…'], ['type', 'All of one kind (eg all recipes)'], ['tag', 'Everything with a tag'], ['all', 'Everything I have']], kind, (v) => {
      kind = v; value = v === 'type' ? 'recipe' : v === 'entity' && subject ? subject.id : ''; drawValue();
    });
    drawValue();

    body.append(
      notices.length ? section('Changes by others', h('div', {}, h('ul', { class: 'plain' }, notices.map((n) => h('li', { style: { padding: '.3rem 0' } },
        h('b', n.by), ` ${n.kind === 'edited' ? 'edited' : 'changed'} `, link(`/${routeFor(n.entity)}/${n.entity}`, entityName(store.get(n.entity)) || n.entity), ` (${n.summary}) `, h('small', timeAgo(n.ts))))),
        btn('Mark all as read', () => sync.ackNotices().then(draw), 'small'))) : null,
      section('Share something', h('div', {},
        h('datalist', { id: 'known-users' }, friends.map((n) => h('option', { value: n }))),
        h('div', { class: 'field' }, h('span', 'With'), friendBox, h('div', { class: 'row' }, who, btn('Add person', addFriend, 'small'))),
        subject ? h('div', { class: 'card', style: { background: 'var(--accent-soft)' } }, h('div', { class: 'with-icon' }, icon(subject, { size: 48 }), h('div', {}, h('b', entityName(subject)), h('div', { class: 'meta' }, `${TYPE_LABEL[subject.type]}${['meal', 'batch', 'folder'].includes(subject.type) ? ' (the recipes in it come along)' : ''}`)))) : null,
        field('What', kindSel), valueBox,
        field('Access', select([['read', 'Can view'], ['write', 'Can view and edit'], ['none', 'Blocked (hides it, even if a broader share includes it)']], 'read', (v) => { access = v; })),
        h('p', { class: 'muted' }, 'More specific shares win over broader ones. A recipe you share brings its ingredients along; sharing a meal shares its recipes. Your ratings and notes are separate things and are only shared when you share them.'),
        btn('Share', async () => {
          if (who.value.trim()) await addFriend();
          if (!picked.size) return toast('Choose at least one person', 'error');
          if (kind !== 'all' && !value) return toast('Choose what to share', 'error');
          try {
            await sync.syncNow(); // make sure the thing exists on the server
            for (const name of picked) await sync.grant({ grantee: name, kind, value, access });
            toast(`Shared with ${[...picked].join(', ')}`, 'good');
            await sync.syncNow();
            draw();
          } catch (e) { toast(e.message, 'error'); }
        }, 'primary'))),
      section('What you share', data.by_me.length ? h('ul', { class: 'plain' }, data.by_me.map((g) => h('li', { class: 'row', style: { padding: '.35rem 0', borderBottom: '1px solid var(--line)' } },
        h('span', { class: 'grow' }, h('b', g.grantee === '*' ? 'everyone' : g.grantee), ` ${ACCESS_TEXT[g.access]} ${describe(g)}`),
        btn('Stop', async () => { await sync.revokeGrant(g.id); draw(); }, 'small danger')))) : h('p', { class: 'muted' }, 'You are not sharing anything yet.')),
      section('Shared with you', h('div', {}, data.to_me.length ? h('ul', { class: 'plain' }, data.to_me.map((g) => h('li', h('b', g.owner), ` ${ACCESS_TEXT[g.access]} → ${g.kind === 'all' ? 'everything' : g.kind === 'type' ? `all ${g.value}s` : `${g.kind} ${g.value.slice(0, 8)}…`}`))) : h('p', { class: 'muted' }, 'Nobody shares with you yet.'),
        sharedList())));
  };
  await draw();
  return h('div', pageHeader('Sharing'), body);
}

const routeFor = (id) => {
  const e = store.get(id);
  return { recipe: 'recipe', meal: 'set', batch: 'set', shopping_list: 'list', prep_timeline: 'prep', folder: 'myfood', tag: 'tag' }[e?.type] || 'recipe';
};

/** People you may want to share with: saved friends plus anyone you already share with or who shares with you. */
export function friendList(data) {
  const me = store.state.user;
  const names = [...(store.settings().friends || []), ...data.by_me.map((g) => g.grantee), ...data.to_me.map((g) => g.owner)];
  return [...new Set(names.filter((n) => n && n !== '*' && n !== me))].sort();
}

function sharedList() {
  const foreign = store.allIncludingDeleted().filter((e) => !e.catalog && !e.deleted && e.owner !== 'local' && e.owner !== store.state.user && !['rating', 'note', 'tag', 'ingredient', 'equipment', 'instance'].includes(e.type));
  if (!foreign.length) return null;
  return h('div', h('h3', 'Items'), h('ul', { class: 'plain' }, foreign.sort((a, b) => a.owner.localeCompare(b.owner)).map((e) => h('li', { style: { padding: '.2rem 0' } },
    badge(e.owner), ' ', badge(TYPE_LABEL[e.type]), ' ', link(`/${routeFor(e.id)}/${e.id}`, entityName(e)), e._access === 'write' ? h('small', ' (you can edit)') : null))));
}
