# feed-me PWA: structure, navigation, pages and behavior

Status: **DRAFT for iteration.**  Written to be read beside the clickable mockup in `docs/design/pwa-mockup/` (open `index.html` in a
browser; it is static and works offline; `?wide=1` shows the tablet layout and `?walk=home,recipe#/ingredient` shows a page as if reached from
those pages; `?cook=list|plain|wait|ring|many` opens the cook page with checkboxes, with no tracking, with a timer running, or with the alarm showing).  Where the two disagree, this text is the intent and the mockup is the thing to change.

Inputs: your roadmap note on the PWA, `initial-design.org` (Presentation, Timeline, Shopping list, Sharing), `identity.md`, `schema.md`,
`library.md`, `evolution.md` section 13, `id-auth.md`, `kitchens.md`, `search-and-views.md`, `menus-and-editing.md`, and the prototype's PWA
(vanilla ES modules, 338 KB of JavaScript, no build step), whose lessons are in `redo-design-review.md` 4.1.

Decisions that go beyond what you wrote are marked *new* and listed in section 21 with a recommendation (**R**).

**Review 1** (your notes on the first draft and mockup), applied below:

- The mockup and the layout are accepted.  The toolbar entry is labelled **New** (the ＋ sheet still offers Scan; 7.4).
- **Breadcrumb and Back chip stay, both** (8).  **Inbox stays a bell, and approvals never interrupt** (7.3).  The rest of the first review questions (22) are settled as drawn.
- **Cooking gets two modes and a tracking choice, and steps with waiting time get timers and alarms** (13.3).  This is the one substantial change: it adds the decisions
  P17 and P18 and one proposed schema amendment (a `wait` session event, 13.4).

**Review 3:** P17, P18 and P19 are ratified, and with them the two schema amendments (P13 `barcode`, P18 `wait`), applied in `schema.md` (item 16), the JSON Schema and `tests/test_schema_pwa.py`.  Development continues with the local store (6); a static build for GitHub Pages is specified in 15.4 and exported by `feed-me pwa export`.

**Review 2:** running timers are one non-growing banner; the version, build and date are shown and updates are explicit (15.3, P19); the initial development may begin.

## 1. What this document settles, and what it leaves

Settles: the stance on frameworks and weight (4); which logic runs in the PWA (5); what the PWA stores (6); the shape of the app (7 to 10);
search and the user / shared / available choice (11); the common treatment of attributes (12); timelines and shopping lists as users meet them
(13); sharing and kitchens as users meet them (14); offline and sync behavior (15); what the PWA needs from the protocol (19).

Leaves: colors, type and icons (the mockup is deliberately plain); the wire format (the protocol item); the timeline solver and the shopping
list derivation as algorithms (a spec of their own, proposed in 20); the detailed IndexedDB layout, which is the later roadmap item *Design PWA UI
elements and behavior ... IndexedDB schema evolution*.  Section 6 sketches storage only far enough that the pages make sense.

## 2. Summary of the answers

1. **Pages are described independently of any framework** (7 to 10).  A framework changes only how a page is drawn and how its state is held, so
   section 4 lists exactly what would change.  The design does not depend on the choice.
2. **No framework in the core, a very small one for drawing, no build step.**  Everything that is not drawing (hashing, validation, search, facts,
   shopping, timeline, merge) is plain, DOM-free JavaScript that runs in the page, a worker and Node.  Drawing uses `lit-html` (about 5 KB, no virtual
   tree, escapes text by default), vendored.  A one-week **spike** proves the weight budgets before anything else is built (4.3).  If it fails, the
   fallback is the prototype's plain DOM code, not a heavier framework.
3. **Offline is the normal state.**  Once the shell is cached nothing needs the network except sync, the backend's catalog (*available*), importing
   from a URL, LLM requests and talking to other people.  Those things queue in an outbox and say so.
4. **Three sources, chosen by the user, never mixed silently:** *mine*, *shared with me*, *available* (the backend's own, large catalog).  Search and
   browsing use the same selector.  The default is *mine* only.
5. **Five destinations in a toolbar** (default: Home, Browse, Cook, Kitchen, and a **＋** labelled *New*, which opens New and Scan), a top bar with the menu, search and
   inbox, and a full menu of every entry.  The toolbar is user-configurable.
6. **"Up" and "Back" are different things and both are shown.**  A breadcrumb says where something lives; a *Back to Apple pie* chip says how I came here.
7. **Two layers of attributes on every page:** what is *part of this version* (locked once finalized) and *Yours* (tags, ratings, notes, links, photos,
   always editable, never shared by accident).  One component draws them for every type of thing.
8. **There is no current kitchen.**  A screen that depends on a kitchen shows a kitchen chip, so the context is visible and cannot be got wrong by
   forgetting a mode (`kitchens.md` 4).
9. **Timelines and shopping lists are derived in the PWA**, offline, by one specified algorithm shared with the backend through golden test vectors,
   and stored where `kitchens.md` already put them (`session.plan`, `shopping_list`).

## 3. Principles and constraints

1. **Local first.**  The default answer to any question comes from the device.  Reaching the backend or other people is a visible choice.
2. **Light.**  Memory and power are budgets (4.3), checked in the spike and in CI.  No polling timers, no animation loops, no work while hidden.
3. **Messy hands.**  Cooking and shopping happen one-handed with a phone propped on a counter.  Targets are large (48 px minimum, 64 px in cook
   mode), the screen stays on only while the cook screen is in view, and nothing interrupts a cook (`evolution.md` 13.2).
4. **Never lose work.**  Drafts are saved as you type.  A refused write says why and keeps what you typed.
5. **Say what the data says.**  Sharing state, source, version, held-for-update and unsaved state are visible on the thing they describe.
6. **Everything has an address.**  Each page has a URL, so back works, links work and a cook can bookmark a session.
7. **Nothing the user did not ask for.**  No auto-redeeming a link, no downloading the backend's catalog, no notifications they did not enable.
8. **Same words as the backend.**  Page paths, the query language, slugs and states are the ones the backend's HTML views already use, so the PWA is
   their superset (section 9.3).

## 4. Framework and build

### 4.1 What is asked of it

Work offline from a service worker; start fast and stay small on a low-end phone; draw lists of thousands without holding them all in memory;
escape hostile shared text by construction; survive upgrades (`evolution.md` 13); be testable without a browser; not make the Python-first project
depend on a JavaScript toolchain to run or release.

### 4.2 Options

| Option | Size at runtime | For | Against |
|---|---|---|---|
| **Plain DOM, ES modules** (the prototype) | 0 | no dependency; proven here; no build | every page hand-rolls update and escaping; 338 KB grew ad hoc; easy to write an `innerHTML` hole |
| **lit-html**, vendored, no build | about 5 KB | templates, targeted DOM updates (no virtual tree to hold in memory), text escaped by default, plain functions as components | no router or state (we write 100 lines) |
| **Preact + htm**, vendored, no build | about 5 KB | familiar component model; large ecosystem | keeps a virtual tree; its model invites state in components, which fights offline-first stores |
| **Svelte (compiled)** | about 3 KB runtime, but each component compiles to code | smallest output, no runtime diff, best battery | needs Node at build time and a bundler in the release path; the build becomes part of the Python package |
| **React, Vue, Angular** | 40 KB and up, plus a heavy tree | | memory and startup on the target phones; far more than this app needs |
| **SQLite compiled to WebAssembly** (for storage) | about 1 MB plus its page cache | same SQL and FTS5 as the backend, so no second search engine | memory and startup cost; a worker and OPFS everywhere; would replace the ratified IndexedDB layout of `evolution.md` 13.3 |

### 4.3 Recommendation (P1)

**Core in plain modules, views in `lit-html`, no bundler.**  The layers:

```
core/    DOM-free, pure functions and classes.  Runs in a page, a worker and Node.
         canon+hash (WebCrypto), validate, graph and draft operations, facts, query (parse, write, run), reconcile,
         shopping, timeline, merge, units, sync planning, text sanitizing
store/   IndexedDB: versions, records, drafts, indexes, outbox (6); the only code that touches storage
net/     the protocol client: ping, enroll, sync, search, blobs, notices (the protocol item)
ui/      lit-html templates as functions of plain state, a 100-line router, a tiny event/state store; no other dependency
sw.js    precache of the shell, versioned, update on consent (`evolution.md` 13.2)
```

Rules that keep the framework choice reversible: `core/` and `store/` never import `ui/`; a page is a function `(route, state) -> template`; all text
goes into the DOM through template bindings (never `innerHTML`); all user actions are calls into `core/`.  If lit-html disappears or a Svelte move
is wanted later, `ui/` is the only directory rewritten and every test below it stands.

**What would change with another framework:** component granularity and local state (a Svelte rewrite would turn each page function into a
component), form handling, and the build (a bundler step in the release).  Routes, stores, storage, sync, derived logic, page contents and tests do
not.

**Budgets** (targets, to be measured in the spike on a mid-range phone, not promises):

| Budget | Target |
|---|---|
| Shell: JavaScript + CSS, gzipped, excluding the solver worker and images | at most 150 KB |
| Start from the service worker cache to first useful screen | under 1 s |
| JavaScript heap with 2,000 local recipes, browsing | under 60 MB |
| Idle power | no timers, no network, no layout while hidden |
| Cook mode | one scheduled wake-up for the earliest timer end, never polling; a 1 s display tick only while a timer is on screen and the page visible; wake lock held only while the cook screen is visible and a timer runs (13.3) |
| Lists | at most 50 rows in the DOM, windowed, however long the result |
| Images | thumbnails (320 px) decoded on view; full size only on tap |

**Spike (first work item after ratification, about a week):** the shell, router, `core/` canon+hash against the frozen corpus, a local store loaded
with the import fodder (22 recipes, 139 ingredients and 13 equipment: 174 versions) plus a synthetic 5,000 recipes, Home, Browse, Recipe, Search, the service worker and an install on one phone.  It
measures the budgets above.  It decides P1.  Measuring comes before building because a framework decision made on taste is the expensive kind.

**Tooling:** Node 20 or later for tests only (`node --test`, no packages); JSDoc types checked with `tsc --checkJs` as a dev tool; a Python script
(`feed-me` command) hashes the shell files into `sw.js`, as the prototype's `serve` did.  Nothing needs Node to run or install the product.

## 5. What runs where

The prototype's chief recurring cost was writing the same logic in Python and JavaScript (`redo-design-review.md` 4.1).  Here the split is
decided up front and the shared parts are pinned by **golden vectors**: files produced by the Python code and consumed by the JavaScript tests (and
the reverse where the JS is the first implementation).

| Capability | PWA (offline) | Backend | How the two are kept equal |
|---|:---:|:---:|---|
| canonical form, hash, version IDs | yes | yes | the frozen corpus `tests/corpus/g1/world.jsonl`: every `vid` must reproduce |
| structural validation (levels 1 and 2) | yes | yes (the backend never trusts a device) | the same corpus plus the invalid examples |
| draft editing, finalize plan and commit | yes | yes | `library.py` behavior as vectors: the plan, the new body, the new `vid` |
| facts (time, active time, yield, diet, allergens) | yes | yes | vectors over the fodder |
| query language: parse, write, run, "understood as" | yes | yes | `Query` round trip and result sets over the fodder |
| local keyword search, constraints | yes (the user's and held data) | yes | as above |
| search of the whole catalog (*available*) | no, asks | yes | the PWA sends a `Query` |
| reconciliation table, equivalence | yes (own table, kitchen tables) | yes | `reconcile.py` vectors |
| shopping list derivation | yes | yes | a spec and vectors (20) |
| timeline solving | yes (worker) | yes | a spec and checked properties, not byte equality (20) |
| merge of class P records | yes (to apply what it pulls) | yes (authoritative, with access rules) | `kitchens.merge` vectors |
| access rules, grants, auth | no (shown, not enforced) | yes | n/a: the backend is the authority |
| import from URL or free text; LLM | no, queues a request | yes | n/a |
| PDF render | no | yes | n/a |
| the text authoring format | **not in v1** | yes | the PWA edits structure; text editing needs the backend (*Edit as text* when linked) |

Consequences: the PWA is a full offline editor and cook's tool for the user's own data; it is **not** a second backend (it enforces no access
rule); and the Python and JavaScript code for the shared rows are tested against one set of files.

## 6. What the PWA stores

Browser storage is IndexedDB, with the layout and migration rules of `evolution.md` 13.3.  Sketch (names illustrative):

| Store | Key | Holds | Replicated |
|---|---|---|---|
| `versions` | `vid` | canonical body text, `lid`, generation | content-addressed: any copy is the same copy |
| `held` | `[vid, reason]` | why a version is here: `own`, `adopted`, `shared:<uid>`, `pinned-by:<vid>`, `mirrored:<catalog>` (a *Load all*, never evicted), `viewed` (a cache, with last-used time) | no |
| `lineages` | `lid` | type, author, heads | derived from versions |
| `drafts` | `lid` | working copies | to the owner's account (`identity.md` 5.7) |
| `records` | `rk`, index by `type` | class P: catalog, kitchen, shopping_list, session, attribute, contact, equiv, slug, store, user, publication, advisory.  `rk` is the record's `id`, or for publication, equiv and slug their natural key (`type/owner/vid`, `type/scope/member`, `type/namespace/name`) as the backend's tables use | per record rules (`kitchens.md` 11) |
| `blobs` | `bid` | image bytes, mime, size, thumbnail | pulled on demand; own blobs pushed |
| `postings`, `uses`, `tags`, `facts` | `[term, seg]`, `[kind, ref, ord, pkey]`, `[tag, ord]`, `ord` | derived, **current versions only**: word posting lists by segment of 128 ords, what a graph uses, internal tags, and one row per recipe or menu (name, time, course, cultures) | no; kept by every write, rebuilt by a migration when `INDEX_VERSION` or the layout moves |
| `outbox` | sequence | pending pushes and requests (import, LLM, share offers) | until acknowledged |
| `sync` | subscription | cursors: own account, one per kitchen, shared, notices | no |
| `recent` | `[type, lid]` | when and how I last looked | no (per device, 200 entries) |
| `timers` | `[session, step]` | untracked cook timers: absolute end time, label | no (per device) |
| `meta`, `auth` | key | layout, backend list and ID, device ID, credential, settings | no |

**Built so far** (`js/store/`, layout 1): `versions`, `held`, `lineages`, `drafts`, `records`, `blobs`, `meta`, `migrations`.  A version's ID is checked against the hash of its body on
the way in, so nothing wrongly named can be stored; a lineage keeps its heads (a version is a head unless a stored version names it in `prev`, so arrival order does not matter and
a fork shows two); a window of a type is an index range by name, continued by a cursor that lives in the address (`#/browse?type=recipe&after=...`), so Back and bookmarks work.
The boot gate reports `ready`, `migrating`, `newer-layout` (data from a newer app: nothing touched, *Update the app*), `blocked`, `unavailable` or `failed`; another tab upgrading closes
this connection and says so; data migrations are resumable batches recorded in `migrations` (none yet).  Layout 2 added the search index and a small integer `ord` on every version (so index rows are short); layout 3 grouped the word index into posting lists.  The migrations `assign-ords-1` and `rebuild-index-2` upgrade older data in resumable batches (a database made just now counts them as done).  Still to come, each as an additive layout bump: `outbox`, `sync`, `recent`.  The same adapter contract (`tests/js/contract.mjs`) runs against an in-memory twin under Node and against IndexedDB in Chromium.

**Measurements** (headless Chromium on a desktop, not a phone: they show the shape, and the phone numbers decide), with the fodder plus 5,000 synthetic recipes and the full search index: loading takes
17.6 s (3.5 s per 1,000: hashing each body, the version, its lineage, its index rows); the first window of 50 takes 3 ms and a window at row 2,500 takes 3 ms; the per-type counts take 64 ms
(14 queries; to be reduced); a cold open with 5,022 recipes held, the counts and the first window take 62 ms; they occupy 57.6 MB of IndexedDB (the versions themselves are about a fifth of it); a page
that only browses holds about 1 MB of JavaScript heap for the data (the library is never in memory).  Searches over those 5,022 recipes: a word 54 ms, a word in 2,741 recipes 236 ms, an
ingredient 133 ms, `time<30m` 312 ms, `diet:vegan` over all of them 770 ms (every recipe's ingredients are read, as in Python), a kind (`type:ingredient salt`) 5 ms.  Loading is the slow part and is a
one-time or sync-time cost, not a browsing cost; a library of a few hundred loads in about a second and a half.  An earlier design wrote one index row per word per document and took 8.7 s per 1,000
and 71 MB: posting lists by segment halved the time and the size.

Three things follow from content addressing:

- **The three sources are labels, not copies.**  A version is stored once.  `held` says why it is on the device: mine (own or adopted, in my catalogs),
  shared with me by someone, or just looked at (**viewed**, a cache).  Eviction deletes only what is held for no reason except `viewed`, oldest first,
  down to a size cap (default 100 MB, shown in Settings).  Anything in a catalog, pinned by a draft, a list, a session or a dish is never evicted.
- **Viewing *available* content offline** works for what was viewed before.  Anything else says "not on this device".
- **Adopting** (`library.md` 4) is writing `own`/`adopted` pins; it copies nothing that is already here.

Search never loads the library into memory.  Keyword lookups are index range reads in `terms`; constraints read `uses` and `facts`; results are
windowed.  The ratified rules of `search-and-views.md` (words reach recipes through the kinds they use; declared diet and allergens with coverage;
untimed recipes match no time constraint) are the same code.

## 7. The shape of the app

### 7.1 Layout

Phone first.  One column, a top bar, a bottom toolbar, content in between.

```
┌────────────────────────────────┐   top bar
│ ☰   Apple pie              ⌕ 🔔│   ☰ menu · where I am (crumbs below it) · search · inbox
├────────────────────────────────┤
│ Library › Mine › Desserts      │   breadcrumb: where this lives  (UP)
│ ← Back to Dinner menu          │   back chip: how I got here     (BACK), only when I came from somewhere
│                                │
│          page content          │
│                                │
├────────────────────────────────┤
│  ⌂      ▦      ＋      🍳     🏠 │   toolbar: Home · Browse · New · Cook · Kitchen
└────────────────────────────────┘
```

- **Tablet, desktop and the kitchen tablet:** a left rail replaces the toolbar and shows every entry (no hamburger); content gets a main column, and
  where useful a second pane: a recipe beside its timeline, a list beside the recipe it came from.  Cook mode uses the whole screen with larger type.
- **Sheets, not modals.**  Picking (a list, a kitchen, a folder) and confirming use a sheet from the bottom that never covers the page's only
  way out.  No state lives in a modal; closing one is Back.
- **Dark and light** follow the system (dark saves power on OLED), plus a text size setting per device.

### 7.2 Landing page: Home

In order:

1. **Search box** with the scope chips (11).  Typing opens Search.
2. **Continue**, only when it applies: active cook sessions (with the next step and the time it is due), planned sessions for today, drafts being edited,
   queued requests that came back (an import to review), and shopping lists with open items for kitchens I belong to.  This is what a person returning to
   the phone needs most, so it comes before browsing.
3. **Recent recipes** (viewed or edited): a horizontal strip of cards, six, then *See all*.
4. **Recent preparations** (dishes and meals I made): a strip, six, then *See all*.
5. **Collections:** one tile per catalog of mine with its count, then *Shared with me (3)* and *Browse available...* if a backend is linked.  A tile opens
   Browse at that catalog.
6. **Footer line:** sync status (*synced 10:42*, *3 changes waiting*, *offline*, *link lost: relink*) and app version.

Home has no feeds, recommendations or counts that nudge.  Search is the first thing; what you were doing is the second.

### 7.3 Entry pages (answering your list)

| Entry | Page type | Toolbar default | Notes and changes from your list |
|---|---|:---:|---|
| **Home** | landing (7.2) | yes | as you described, plus *Continue* |
| **Browse** | catalogs with the source chips | yes | entry to catalogs, folders, tags, ingredients, equipment, people (9) |
| **Search** | search page | no | **also a persistent ⌕ in the top bar**, reachable from every page, so it needs no toolbar slot; the page is the full query builder (11) |
| **Recent** | recent page | no | four tabs: *Viewed*, *Edited*, *Made*, **In progress** (drafts, planned and active sessions, queued requests).  Home shows the top of each; this page is *See all* |
| **Scan** | a **camera action**, not a page | in **＋** | opens the camera over the current page and dispatches by what it reads (10.2); also offered inline wherever scanning makes sense (add ingredient, join, introduce) |
| **New** | chooser page | in **＋** | recipe (blank, derive, from menu, import), menu, ingredient, equipment, catalog, kitchen, shopping list (9.2).  Most things are also created from their own context (*Add ingredient* on a kitchen) |
| **Kitchen** | kitchens list, then one kitchen | yes | *no current kitchen*: the list shows all my kitchens with role and sharing; a kitchen has tabs Supply, Equipment, Lists, Cooking, People |
| **Cook** | cook picker, plan, cook mode | yes | active sessions first; then start a new one: choose a recipe or menu, a kitchen and a scale (13.2) |
| **Settings** | settings index | no (menu) | sharing status, devices and link, toolbar, units, data and versions, appearance, about |

Additions I recommend (*new*):

- **Inbox** (the 🔔 in the top bar, a badge with a count): the things other people and devices ask of me, in one place.  Items: a device waiting for my
  approval, someone joining a kitchen, a contact formed or removed, a grant *offered* to me to accept, a kitchen access ended, an advisory on something I
  hold, a finished import.  `id-auth.md` made all of these approvals or notices; they need one home or they get missed.  It is a page, reached from the bell
  or the menu, not a toolbar entry.
- **Shop** (*candidate for the toolbar*): shopping happens in a store, one-handed, often with poor signal.  It is the most time-critical thing the app
  does outside cooking.  By default it lives in Home's *Continue* and in each kitchen's *Lists* tab, and in the menu; the user may promote it to the toolbar.
  Which of Kitchen and Shop earns the fifth default slot is the first thing to learn from users.
- **Relegated:** *Settings* and *Recent* live in the menu, not the toolbar, as you suspected.

### 7.4 Toolbar and menu

- **Toolbar** (phone): four destinations and the **＋** in the middle.  Default: Home, Browse, [＋], Cook, Kitchen.  Settings > *Toolbar* lets the user pick
  any four from Home, Browse, Search, Recent, Cook, Kitchen, Shop, Inbox, Settings, and order them; ＋ is fixed.  The choice is per device.
- **Menu** (☰): every entry, grouped *Find* (Home, Browse, Search, Recent), *Make* (New, Scan, Cook, Shop), *My places* (Kitchen, each kitchen by name),
  *People* (Inbox, Sharing), *App* (Settings, Data and versions, Help).  Each kitchen appears by name so a person can go straight to one.
- **＋** opens a sheet: *Scan*, *New recipe*, *New menu*, *Add ingredient to a kitchen*, *Import*.  Five rows, no more.
- **Rail** (wide): the same entries as the menu, always open.

## 8. Navigation conventions

1. **URLs are hash routes that mirror the backend's paths**: `#/recipe/apple-pie`, `#/catalog/mine/dinner/mains`, `#/ingredient/butter`, `#/search?q=...`.
   A hash keeps one shell for every path (no server rewrites, no base-path trouble behind a proxy, `id-auth.md` 9.2 already puts invite payloads in the
   fragment).  Slugs are used where the backend has them, IDs otherwise.
2. **Up is structural: the breadcrumb.**  Where the thing lives in the taxonomy (section 9), always shown, each crumb a link:
   `Library › Mine › Dinner › Mains › Apple pie`.  On a narrow screen only the last two crumbs show, and an ellipsis opens the rest.
3. **Back is historical: the back chip.**  When I arrive from another page, a chip *← Back to Apple pie* names the page I came from.  It is the same as
   the system back gesture but says where it goes.  A deep link, a bookmark or a reload has no chip, only the breadcrumb.  The previous page is kept in
   `history.state`, never in the URL.
4. **Going to an ingredient from a recipe** therefore gives the crumbs `Library › Ingredients › Butter` and the chip *← Back to Apple pie*.  Going
   from that ingredient to another recipe that uses it, and so on, the chip always names the previous page, and the system back unwinds the whole walk.
5. **The system back button is always honored and never traps.**  Unsaved edits are not a reason to block it: a draft is saved continuously, so
   leaving is safe, and a form that is not yet a draft (a new list's name) keeps its text.
6. **Tapping the toolbar item for the page you are on goes to that section's top** (and scrolls to the top if already there).  The toolbar does not keep
   a separate history per tab (it costs memory and surprises); each tab remembers only its last *route*.
7. **A kitchen is shown, not selected.**  Pages that depend on one show its chip (*🏠 Home* in the kitchen's color) at the top and it links to the kitchen.
8. **Actions are reachable from where they make sense** (your note on *add ingredient* from a kitchen): each page has a small fixed action row of the
   verbs that apply to it, and the same verbs are the entry pages' content.  Section 10 lists them.
9. **Every list has the same row** (thumbnail or type icon, name, one line of facts, source badge, sharing badge, state chip) so results look the same
   in Browse, Search, Recent and a menu's members.
10. **No dead ends offline.**  A link to something not on the device opens a page that says so, with *Fetch when online* (puts it in the outbox) and the
    breadcrumb still working.

## 9. The taxonomy and its pages

### 9.1 The tree

What lives under what, and so what the breadcrumbs say.  Types are those of `schema.md`; arrows show what may reference what (`identity.md` 4.2).

```
Home
├── Library ............................... scope chips: Mine · Shared · Available
│   ├── Catalogs
│   │   └── Catalog ── Folder ── Folder ... ── Recipe │ Menu │ Dish │ Meal
│   ├── Tags ── Tag ── (kinds of tag) ── what carries it
│   ├── Ingredients ── Ingredient ── recipes that use it
│   ├── Equipment ── Equipment ── recipes that use it
│   └── People ── Person ── what they share with me
├── Kitchens
│   └── Kitchen ── Supply ── supply item ───────────► Ingredient
│       │      ├── Equipment ── equipment item ──────► Equipment
│       │      ├── Lists ── Shopping list ── list item ► Ingredient, and the Recipe it came from
│       │      ├── Cooking ── Session (planned │ active │ finished) ── Plan ── Step
│       │      └── People ── member (role, until)
├── Recipe ── Ingredients, Steps, Equipment, Timeline, Nutrition, History, Variants, Cooked
│      │         (a food node ► Ingredient;  a step's equipment ► Equipment)
│      └── Dish ── "made from" ► Recipe              Menu ── members ► Recipes ── ...   Meal ── "made from" ► Menu
├── Inbox
└── Settings ── Sharing ── Devices and link ── Data and versions ── Toolbar ── Units
```

Rules the diagram stands for:

- **A page has one structural home (its crumbs) and any number of links in and out.**  A recipe's home is the folder that holds it (or *Library ›
  Recipes* when it is in none); an ingredient's is *Library › Ingredients*; a session's is its kitchen.  If something is in several places, the crumbs
  show the one I came through (carried in the route's `from`), else the first.
- **Descending is drilling in, ascending is a crumb.**  From a recipe the way down is its parts and what they reference; the way up is the folder.
- **Cross-links change `from`, not `home`.**  Ingredient to recipe to ingredient: the back chip remembers the last hop; the crumbs stay structural.

### 9.2 Page types

Routes are shown without the `#`.  *Offline* says what works with no network.

| Page | Route | Purpose | Main actions | Offline |
|---|---|---|---|---|
| **Home** | `/` | landing (7.2) | search, continue, open | yes |
| **Library** | `/library` | the sources and kinds of things | choose scope, open | mine yes; shared as cached; available needs a link |
| **Catalog or folder** | `/catalog/<slug>/<folders...>` | folder tree, entries | open, file, new folder, move, share, keep (adopt) | yes |
| **Search** | `/search?q=...&in=mine,shared` | query builder and results (11) | refine, open, keep | mine and shared yes |
| **Recent** | `/recent/<tab>` | viewed, edited, made, in progress | open, resume, discard draft | yes |
| **Recipe, menu, dish, meal** | `/recipe/<ref>`, `/menu/`, `/dish/`, `/meal/` (`?v=<vid>` for an older version) | the graph and everything about it (10.1) | cook, add to list, add to menu, revise, fork, share, finalize | yes |
| **Ingredient, equipment** | `/ingredient/<ref>`, `/equipment/<ref>` | properties, what is treated as the same, uses | add to kitchen or list, edit, tag | yes |
| **Tag** | `/tag/<word>` | what carries it, what it is a kind of | add, is-a | yes |
| **Draft editor** | `/edit/<lid>` | edit a working copy (10.3) | add, connect, move, remove, check, finalize, discard | yes |
| **History and compare** | `/history/<lid>`, `/compare/<a>/<b>` | versions, what changed | open, compare, revise from | yes |
| **New** | `/new` | chooser: recipe (blank, derive, combine, import), menu, ingredient, equipment, catalog, kitchen, list | choose | partly: import needs the backend |
| **Import** | `/new/import` | paste text or a URL, send, review the result in *For Review* | send, review | queues |
| **Scan** | camera over any page | read a code and dispatch (10.2) | confirm, cancel | camera yes; join needs the network |
| **Kitchens** | `/kitchens` | all my kitchens, roles, status | open, create, join | yes |
| **Kitchen** | `/kitchen/<id>/<tab>` | Supply, Equipment, Lists, Cooking, People | add ingredient (scan or by hand), add equipment, new list, plan, invite | yes |
| **Shopping list** | `/list/<id>` | shop mode (13.1) | check, add, edit, refresh, apply to supply | yes |
| **Plan** | `/plan/<session>` | a solved timeline in four views (13.2) | change cooks, start time, scale; start cooking | yes |
| **Cook mode** | `/cook/<session>` | List or Guided layout, optional tracking, timers and alarms (13.3) | done, skip, note, photo, start or adjust a timer, replan, finish | yes |
| **Finish** | `/cook/<session>/finish` | record the dish or meal | save, apply to supply (13.3) | yes |
| **Share** | `/share/<type>/<ref>` | what is shared and with whom; change it (14.1) | offer, revoke, QR, link, export | offer needs the network |
| **Inbox** | `/inbox` | approvals, offers, notices | approve, deny, accept, decline | cached; acting needs the network |
| **Person** | `/person/<uid>` | a contact: what they share, trust, petname | share, remove | yes |
| **Settings** and subpages | `/settings/...` | sharing status, devices, toolbar, units, data and versions, appearance | | yes |
| **Link a backend, join** | `/join?p=...` | enroll this device or accept an invite (id-auth 9.2) | join, cancel | needs the network |
| **Welcome** | `/welcome` (first run) | start here or link; the starter catalog | start, link, restore a file | yes |
| **Not on this device** | any | a link to something not held | fetch when online | yes |

### 9.3 Relation to the backend's HTML views

`feed-me web` is the demonstration, and the PWA is a superset by construction.

| Backend page | PWA page | Added in the PWA |
|---|---|---|
| `/` | Home | continue, recents, scope chips, inbox |
| `/catalog/...` | Catalog or folder | scopes, file, move, keep, offline |
| `/recipe/...` (also menu, dish, meal) | Recipe page | edit recipes (it could not), cook, plan, lists, rail and Gantt views |
| `/ingredient/...`, `/equipment/...` | Ingredient, Equipment | add to kitchen or list; barcode |
| `/search?q=` | Search | source choice, filter builder, offline |
| `/tag/...` | Tag | same |
| `/menus/new`, dishes, forms | New, Draft editor, Finish | the same operations (`edit.py`), in place |
| `/raw/...`, `/version/...` | History, *View JSON* in the page's menu | |

## 10. The pages in detail

### 10.1 The recipe page (and menu, dish, meal)

One page serves all four, as in the backend; the *kind* changes a few labels and which sections show.

```
┌────────────────────────────────┐
│ ☰  Apple pie            ⌕  🔔 │
│ Library › Mine › Desserts      │  crumbs
│ ← Back to Sunday menu          │  back chip
├────────────────────────────────┤
│ [photo or placeholder]         │
│ Apple pie            ★ 4.5 you │  name, your rating
│ dessert · american  ▣ mine     │  tags, origin; source badge; sharing badge
│ ⏱ 1h 45m · 25m hands-on · 8    │  facts (derived)
│ ✓ vegetarian (4 of 6 declare)  │  diet with coverage
│ [🍳 Cook] [＋ List] [⋯ More]   │  action row
├────────────────────────────────┤
│ Portions  − 8 +   (scale)      │  a view parameter, not a change
│ Ingredients  ▸ 6               │  linked to ingredient pages, amounts scaled
│ Equipment    ▸ oven, pie pan   │
│ Steps        ▸ 5               │  inputs, outputs, equipment, text
│ Views   Steps | Rail | Gantt | Nutrition │
│ Part of this version ▸         │  12.1: locked layer
│ Yours ▸ tags, rating, notes    │  12.1: your layer
│ Cooked 3 times ▸  History ▸    │
└────────────────────────────────┘
```

- Sections are collapsed lists on a phone, panes on a tablet.  They are the same data the backend page prints.
- **Scale** is a view parameter: amounts, the shopping list and a timeline use it, and the recipe never changes (`redo-design-review.md` 3.2).
- **The action row** differs by state.  A finalized recipe I own: *Cook, Add to list, Add to menu, Revise, Share*, and in ⋯: *Fork, History, View JSON,
  Edit as text (linked), File in..., Delete*.  Someone else's: *Cook, Add to list, Keep, Fork*.  A draft: *Continue editing, Finalize, Discard* replace Revise.
- **A held version** (`evolution.md` 13.5) shows the title and a banner, and disables each action with its reason.
- **A menu** adds *Members* (each a recipe with its portion multiplier and the foods it offers) and its own steps; **a dish or meal** shows the recipe
  graph extended by its *prepare* step with the time, cooks, notes and photos; its recipe is a link.
- **Views** are the presentation of the initial design: **Steps** (the list), **Rail** (rails and joins, vertical, natural on a phone), **Gantt** (rows
  of equipment against time, horizontal scroll, pinch to zoom) and **Nutrition** (per portion).  Rail and Gantt need a plan, so they appear when one is
  solved (13.2); before that the page offers *Show timeline*.

**Built (read-only):** the recipe, menu, dish and meal pages show the facts, diet with its coverage, course, tags, made-from, members, ingredients and equipment (linked), the visible steps, foods made, the
*Part of this version* layer, where it is filed, and the history with older versions marked; ingredient and equipment pages show their fields, nutrition, what is treated as the same, and every current
recipe that uses them with the amount.  A version from a newer generation shows a held banner and nothing of its body.  The **Back chip** (8) is in: it names the page I came from, is kept in `history.state`
so the system Back button and a reload keep it, and going back goes back (it does not add a page).  Not yet: the action row, scaling, *Yours*, the timeline views, working copies of unfinished drafts.

### 10.2 Scan

The camera opens over the current page and **dispatches by what it reads**.  A reader accepts only the kinds the current context allows
(`id-auth.md` 9.3: a device code in a contact screen is refused).

| It reads | Becomes |
|---|---|
| a feed-me link or QR with purpose `device`, `introduction`, `kitchen`, `register` | the Join page for that purpose, naming the backend, the issuer and what will happen, with *Join* (never automatic) |
| a contact QR (`uid`, handle, fingerprint) shown by a person | the in-person scan of `id-auth.md` 7.4: my screen then shows mine, both are needed for *verified* |
| a **barcode** (EAN or UPC) | an ingredient or equipment kind: found by my own barcode attributes (14.4); else a new-kind form with the code attached; *add to which kitchen's supply or list* is asked |
| a recipe QR (later: PWA to PWA, the roadmap's possible future) | not in v1 |
| anything else | "Nothing feed-me understands in this code", with the text selectable |

Camera support differs by browser (`id-auth.md` 9.4): the platform scanner where it exists, a small decoder library otherwise, the typed code always.  Scanning
is an accelerator and never the only way.

### 10.3 The draft editor

Editing a graph in a phone is the hard UI.  v1 edits **structure through forms, step by step**, and offers *Edit as text* (the existing format) where
there is a backend.

- A draft shows its steps as a vertical list of cards.  A step card: name, what it uses (from earlier foods or the ingredient list), what it makes, equipment,
  duration, hands-on share, text.  Tap to edit in place.
- **Add** (a step, an ingredient, equipment) is a row at the end of the relevant section.  Connections are chosen from a list of what is available at that
  point (what is not yet used), never drawn: partitions are inserted automatically (`library.md` 3).
- **The checker** is a persistent line (*2 problems*) that expands to the same messages `plan_finalize` gives.  *Finalize* shows the plan (what versions it
  will make) and is disabled while there are problems.
- **Autosave** on every change, to `drafts`; and replication to the account when linked.  A draft that two devices changed is kept both ways as a *conflict copy*
  (`identity.md` 5.7) and appears in *In progress* with that explanation.
- Dragging nodes and drawing edges is a possible later feature and is **not** needed for the model.

**Built** (`core/draft.js`, `core/graph.js`, `core/validate.js`, `core/refs.js`, `store/drafts.js`, `ui/edit-controller.js`, `ui/edit-page.js`): the editor for **recipes, ingredients and equipment**.  *New* (the
toolbar's ＋, `#/draft`) starts one by kind and name and lists the working copies; a recipe's page offers *Revise…* (or *Continue editing* when a working copy is left, which it is after finalizing: it
floats on its references and its *base* moves to the new version), and *Fork…* (a copy of mine or of someone else's, citing it in `from` and keeping its pins).  The editor page (`#/edit/<lid>`) has the
checker line, then *Recipe* (name, title, description, notes, course, tags), *Ingredients* (found by name among what is held, or made on the spot; each with its amount) and *Steps* as cards: name, how long
it takes and how much of that is hands-on, instructions, **Uses** (a checkbox for every food it can read; a food two steps read is partitioned for you), **Makes** (named foods with amounts, the last
step's being the dish in portions) and **Equipment**; steps move up and down and are removed.  Ingredients and equipment have their own few fields (aisle, where it comes from, allergens; capacity).  Every
change is made on a copy, refused in words if it cannot be made (*a quantity is '<number> <unit>', not 'lots'*), and otherwise kept at once: there is no Save.  The checker shows the draft's problems, or
the finalize plan's: the same words Python's `plan_finalize` gives, because the plan is a port of it.  *Finalize…* shows what it will make (a recipe and the new things it needs are finalized together) and
makes it.  Everything is held to the backend: the validator runs the backend's own schema documents (served to the shell under `schema/`, one copy) with a vendored validator and agrees with Python on
1,847 damaged bodies; draft editing agrees on 12 scripts; the finalize plan on 169 cases of the fodder; and what the editor makes is accepted by the Python validator, the library and the hub
(`tests/test_js_records.py`).  Menus, dishes and meals are below.  Not yet: the text format; allocation counts, loads and retention (holds); step scaling; photos; discarding a working copy on the other devices of
the account (the protocol has no delete for a draft: a re-linked device gets it back); *Delete*.

### 10.4 Browse and the people view

Browse's root is the library; the **People** branch groups *Shared* content by the person who shared it, and *Available* is one clearly labelled catalog
tile per backend catalog (11.3).  Inside a catalog the tree behaves identically for every source; only the badge and the actions differ (*Keep* instead
of *File* on content that is not mine).

## 11. Search and the three sources

### 11.1 The selector

Three chips, any combination: **Mine**, **Shared**, **Available**.  The same control on Home, Search, Browse and the pickers.

- **Mine**: what is in my catalogs, drafts, adopted items and the kinds they use.  Always local.
- **Shared**: what other people offered and I accepted (`id-auth.md` 7.5).  Local if the shared items were replicated; else asks when online.
- **Available**: the backend's own catalog, readable by everyone on it (public `*` shares, `id-auth.md` 7.8), potentially 10,000 recipes or many more.
  Always asks the backend; needs a link and the network.

Defaults and persistence (**P4**): **Mine** is on at every launch.  *Shared* is remembered per device.  *Available* is remembered **within a session only**
and is off at the next launch, because you asked that the user choose to be exposed to the full set.  Changing it is one tap.  When offline, Available is
dimmed with the reason; Shared shows its cached part marked *as of 10:42*.

### 11.2 Search

- **One query language** (`search-and-views.md` 2): words, `-word`, `tag:`, `course:`, `culture:`, `ingredient:`, `equipment:`, `time<`, `diet:`, `allergen:`,
  `in:`, `type:`.  The page builds it from chips (course, diet, time, ingredient, equipment, tag) and shows *Understood as ...* as text the user can edit.
  Warnings (an unknown diet, a time that is not a duration) are shown, not raised.
- **Results are grouped by source** in this order: *Mine*, *Shared (by person)*, *Available*.  Mine and Shared show up to 20 each with *more*.  **Available
  shows the count and the first 10 only**, then *show more* in pages of 20, so a large catalog is never a wall.  A hit says why (*name has it*, *uses
  ingredient Butter*) and has a source badge.
- **Search while typing** is debounced (200 ms) and cancelled when the text changes; local search is instant, Available waits for a pause of 500 ms or Enter.
- **Searching type kinds**: `type:ingredient`, and the *ingredient* and *equipment* pickers use the same engine, scoped to kinds.
- **Offline**: Available is skipped and the results say *Available not searched: offline*.
- **Held items** that need a newer app are listed as *Not searched: 3 items need an update* (`evolution.md` 13.6).

**Built** (`js/core/query.js`, `facts.js`, `indexrows.js`, `js/store/search.js`, `views.js`, `ui/search-page.js`, `item-page.js`): the engine is a port of `search.py`, held to it by golden vectors
(`tests/vectors/search.json`, written by `tests/test_search_vectors.py`): for 81 queries over the three fodder libraries the understood-as line, the warnings, the total and the **set** of hits with
their why and derived facts are identical; so are the item pages (`tests/vectors/pages.json`: every recipe, menu, dish, meal, ingredient and equipment).  **Ranking differs by design**: FTS5's bm25 is
not reproducible without SQLite, so keyword hits are scored by this file's own weights (name 10, title 5, description 2, text 1, damped by repeats), and may order differently from the backend; with no keywords
the order is by name and is identical.  The Search page has the query line, filter chips that add to it, *Understood as*, warnings, results with why, time, diet (marked `?` when only some ingredients
declare) and a snippet with the matched words marked, 20 to a page; Shared and Available are shown dimmed with the reason (a stand-alone copy has no backend).  Not yet: grouping by source, typing the
filters as chips that edit the line, the equivalence table's review.

### 11.3 Browsing the three

Browse is the same chips applied to a tree.

- **Mine**: my catalogs, as the backend shows them, plus *Tags*, *Ingredients*, *Equipment*.
- **Shared**: grouped by person, then the shared catalogs, folders and recipes **as the grantor structured them** (the grantor's folder names and order arrive with the share, `protocol.md` 6.5.1); a *new
  since I last looked* marker; *Keep* at any level copies it into my own catalogs, where I may reorganize it freely (`library.md` 4: catalog, folder, recipe, only ingredients or only equipment).  The shared view
  itself stays as the grantor made it.
- **Available**: a list of the backend's catalogs (tile with a title, count and who published them); **nothing is loaded until I go there**: descending a catalog or folder asks the backend for that one level,
  opening a recipe fetches that recipe (kept as *viewed*, a cache), and a search result opens the same way.  At any level a **Load all** button mirrors everything **at or below** it, after showing what that is
  (*412 recipes, 41 MB*); what it loads is held as *mirrored* (never evicted by the cache limit, removed by *Unload*) and is not refreshed by itself: press *Load all* again for what was added.  No flat list of
  everything exists, and searching inside a catalog is the normal Search with `in:` set.

Keeping is explicit and says what will be copied (*12 recipes, 40 ingredients, 9 equipment, 3.2 MB of photos*), with the reconciliation consequence shown
if some of them would be treated as the same as mine.

## 12. Attributes

### 12.1 Two layers, one component

Every taxon (recipe, menu, dish, meal, ingredient, equipment, catalog, folder, kitchen, tag, list, session, person) shows the same attribute sets through one
component, because the model gives them the same shape.

| Set | Internal (part of the version) | External (**Yours**) |
|---|---|---|
| name, title | yes, locked once finalized | no (a petname for people) |
| description | yes | a **note** |
| tags | the recipe's own tags | your tags (dashed chips), searched together with the internal ones |
| photos and media | the author's | **cover**: your own photo replacing a placeholder |
| links | the author's credits and links | your links |
| ratings | no | yes (ease, enjoyment, taste, repeat) |
| origin, culture, author | yes | no |
| notes | the recipe's notes | yours, on the item, a version, or one step or food |
| sharing | no | the sharing state, drawn here |

- **Internal** is drawn under *Part of this version*.  On a finalized version it shows a lock and *Revise to change* (which makes a working copy).  On a draft
  it is editable in place.
- **Yours** is always editable, immediately, no draft, no finalize; it is private (`identity.md` 7.3), and the section says so (*Only you see this*).
- **Per-section editing.**  Each group has its own small *edit* control, not one global edit mode, so changing a tag does not open a form for everything.
  An edit saves when the field loses focus or on *Done*; the page never shows both a read and an edit version of the same group at once.
- **Pickers are shared:** tag chips with a type-ahead from my tags and the tag tree, a star control for ratings, a note field with a photo attach, a
  link row with URL, title and kind.  A note, rating or tag can be aimed at *the whole item* (follows revisions), *this version* or *one step or food*; the control
  states the target in words (*on all versions of Apple pie*).
- **Media:** a photo is resized on the device (a 1600 px original and a 320 px thumbnail), stored in `blobs`, pushed when linked, and drawn lazily.  A type
  default placeholder shows when there is none (`initial-design.org`, Images).  User SVG is never drawn inline: it is an image or it is refused.

**Built** (`js/store/yours.js`, `core/env.js`): on every item page the *Yours* layer lets a person add and remove tags, rate on four dimensions (tap the same star again to clear), and write, edit and remove notes.
Each is an attribute record owned by me, private, on the lineage (so it follows revisions), written with a fresh stamp; removing writes a tombstone.  `tag:` in search sees a new tag at once.  The first time,
an empty device offers **Start here** (a handle, which becomes a `user` record and this device's owner); a device holding several people's data asks *Whose library is this?*.  What the JavaScript writes is
held to the Python schema and read back by the Python library (`tests/test_js_records.py`).  Not yet: tags and notes on a *part* of a recipe (a step, an ingredient line), links, covers, the scan of barcodes.

### 12.2 Identity header

All types start with the same header: kind icon, name, **source badge** (*mine*, *from Ann*, *available*), **sharing badge** (14.1), **state chips**
(*draft*, *older version*, *held: needs app update*, *conflict copy*, *advisory*), and the action row.  The facts line depends on the type.

## 13. Shopping lists and timelines

The derivation algorithms are their own spec (20).  This section is what a person sees and what is stored.

### 13.1 Shopping lists

A shopping list is a class P record bound to a kitchen (`kitchens.md` 5), with `sources` (recipes and menus with a scale), derived and manual `items`, a
`store`, and `applied_at`.

- **Make one:** *Add to list* on a recipe or menu (sheet: *Home › groceries*, *Ben's kitchen › weekend*, *New list...*; every row shows its kitchen chip), from a
  plan (*What do I need?*), or *New* in a kitchen's *Lists* tab.
- **What it contains:** each source's initial ingredients at its scale, matched through the kitchen's equivalences first, then mine; units combined where
  they can be (density when weight and volume meet); **minus what the kitchen's supply has**; grouped by the store's aisles, front of the store first;
  staples noted.  A line says what it is *for* (*Apple pie ×2, Tart*).  A held or missing recipe is listed as skipped (`evolution.md` 13.6), never silently
  omitted.
- **Shop mode** is the list page: aisle headers, big check targets, a progress count, add and edit at the top.  It works offline; two shoppers tick items
  and the per-item merge settles it (`kitchens.md` 7.3); the name of who ticked an item and when is shown.  Checked items sink and can be unchecked.
- **Editing** a derived item (quantity, note) turns it into a manual item that refresh will not touch; removing a derived item hides it and stays hidden.
  *Refresh* recomputes derived items from sources and supply and **shows the difference** (what would be added, changed, dropped) before applying.
- **Applying** (*Done shopping*): a review step lists each checked item with the amount to add to supply (default the list's amount, editable); the owner or
  cook of the kitchen confirms; supply gains items with `acquired`; the list records `applied_at`.  A **guest** sees the list and ticks and adds items but cannot apply
  (`kitchens.md` K4); the page says so and offers *Ask a cook* (a notice).

### 13.2 Timelines

A timeline is a **plan**: for a recipe or menu, at a scale, against a kitchen, solved into `session.plan` (`kitchens.md` 5).

- **Make one:** *Plan* on a recipe or menu, from *Cook*, or from a kitchen's *Cooking* tab.  The plan page asks only: **kitchen** (chip, required), **scale**,
  **cooks** (default the kitchen's), and **time** (*start now*, *start at ...*, or **ready by 18:30**, scheduled backwards).  It is solved at once and **shown with
  diagnostics**, never hidden:
  - *Missing equipment*: "Home has no stand mixer" with *use a substitute*, *do it by hand* (note) or *ignore*.
  - *Not enough supply*: with *Add missing to a list* (13.1).
  - *Holds*: a food that must be served within its `max_hold` and is not.
  - *Too many cooks needed* at some moment, and what it costs to fix (an extra cook, or a longer time).
- **Four views** on one plan:
  | View | Shows |
  |---|---|
  | **Agenda** | the steps in time order, with start, duration, who and what equipment; the default on a phone |
  | **Rail** | the rail-switch picture of the initial design: rails vertically, steps as points in time order, joins at merging steps |
  | **Gantt** | equipment rows against time, blocks colored by recipe when a menu |
  | **Cooks** | one lane per cook (active time) with the idle waits visible |
- **A plan is a draft until I start.**  *Save plan* writes a `planned` session (private to me unless I name participants).  Changing the kitchen re-solves.
  A plan for a kitchen I am not in (a hotel planning dinner for home) is an ordinary plan against that kitchen's read access (`kitchens.md` S4); it changes nothing there.
- **Menus** are plans too: the members cook in parallel, constrained by the same equipment and cooks.

### 13.3 Cooking

Starting a session makes it `active` (the plan is its snapshot; a cook who does not want a plan may *Cook without a plan*, which still names the kitchen and takes
the steps in recipe order with their own durations).  **Cook mode** (`/cook/<session>`) is a screen of its own, with the screen kept awake, large type and 64 px
targets.  Two choices shape it, and a cook makes them without leaving the page.

**Layout: List or Guided** (a two-way switch at the top; remembered per device, default in Settings > *Cooking*, changeable mid-cook).

| | **List** | **Guided** |
|---|---|---|
| Shows | every step in order, plain: number, text, time and equipment chips | one **current step, large** (text, ingredients it uses, equipment, its timer button), with the steps before it (greyed) and after it in the same column |
| Moving | scroll; nothing is current | the page scrolls to keep the current step centered; the earlier and later steps are reached by scrolling; tap any step to make it current |
| Tracking | **optional**: *Show checkboxes* | **always on** (the current step is the tracking) |

**Tracking** is the question of whether the app records what I did.  It is a per-session switch, not a mode of its own:

- **Off** (List, no checkboxes): the page is a recipe card with timers.  It writes no session event; nothing is asked of the cook.
- **On** (List with checkboxes, or Guided): ticking a step's box (or *Done* on the current step) **greys the entry out** and writes a `done` event; unticking
  restores it.  Ticking a later step while earlier ones are open asks once, "mark the earlier steps done too?"  Switching tracking on mid-cook starts from the
  first open step.  Switching it off keeps the events already written.

What tracking buys and costs, said on the switch itself: **on** gives the actual times at *Finish* (the dish records what really happened), *I'm behind* (replan from now),
a *Continue* card on Home that names the next step, and a second phone or cook seeing progress.  **Off** gives none of these: *Finish* files the dish with the plan's
times and no actuals, and *Replan* is not offered.  Neither is better; a cook who finds clicking each step a chore turns it off and loses only those four things.

**Now / Next / Later and two cooks.**  In Guided the *Now* step is mine; a **one-line timer banner** at the top shows the soonest timer and a count (*⏱ 14:58 Place pie in oven · +2 more*); tapping it opens a sheet with every timer (adjust, cancel).  The banner is
always one line, so any number of timers never takes more screen or hides the next step.  A cook can work on something else while the pie bakes.  With two cooks each sees their own lane's current step and the other's in one line.  Steps the plan blocks (their inputs are
still waiting) are shown as *waiting for ...*, not hidden.

**Buttons**: *Done*, *Skip*, *Note*, *Photo*, *I'm behind*.  Each tracked action writes a session event (`kitchens.md`, `session.events`) stamped with the device and
`by`; events merge as a union, so two phones agree.  *Note* and *Photo* work with tracking off too (they go to the session's `notes`).

**Timers and alarms.**  A step has hands-on time (`active`) and a *wait* (`duration − active`, scaled by the session's scale): the pie in the oven, dough resting, a
sauce simmering.  A step with a wait gets a timer, and the cook's one tap does both things:

1. The *Done* button on a step with a wait says what it will do: **✓ Done · start 30:00 timer**.  Tapping it finishes the hands-on part ("Place pie in oven") and
   starts the wait.  A step with no hands-on time (*Let rest 20 min*) shows **Start 20:00 timer** instead.  The time can be adjusted before or during a run (±1, ±5,
   typed); the plan's value is only the default.
2. The step is now *waiting*: it joins the timer banner with its remaining time, and the cook is free to do other things.  Following steps that depend on it show
   *after the timer*.
3. **When it ends** the page rings an **alarm** (a repeating sound and vibration, up to two minutes, then silent but still visible), and a panel names the step that
   finished and **brings the cook to the next step**: "Pie is done baking: **next, remove pie from oven and let it cool 20 minutes**".  The panel offers *Go to
   step*, *+5 min* (the wait was not enough) and *Snooze 1 min*.  When the cook acts on the panel the waiting step is marked done with its **end time**, so the recorded time is when it ended and not when
   the cook noticed; *+5 min* and *Snooze* leave it waiting.  The next step is *blocked* ("after the timer") until then.  In Guided the next step becomes the large current step; in List the page scrolls to it and highlights it.
4. If that next step also has a wait, *Done* on it starts the next timer in the same way ("remove pie ... for 20 minutes": the removal is the hands-on part and the
   cooling is the wait).  A setting, *Start timers when I arrive at a waiting step*, lets a cook who wants fewer taps have the timer start the moment the alarm hands
   over to a step with a wait (off by default, since the hands-on part comes first).

Timers work in every layout and with tracking off.  Untracked timers belong to this device only (stored locally, so they survive reloading the page, but no other device
knows about them); tracked timers are recorded in the session as a `wait` event and so appear on every device that has the session open (13.4).

**What a web page can and cannot do.**  Timers are **absolute end times**, never counted down by accumulation, so a suspended or closed page shows the right remaining
time on return, and an alarm that came due while the page was asleep shows at once as "rang 3 min ago".  The page schedules **one** wake-up for the earliest end time
(no polling), plus a 1 s display tick only while a timer is on screen and the page visible.  Sound and vibration need the page open and a user gesture earlier in the
session, and tapping *Start timer* is that gesture.  A phone may stop a page in the background, and notifications triggered at a time are not generally available, so
the page says once, the first time a timer starts: **keep this page open**.  It holds the screen awake while a timer runs unless the cook turns that off (the wake lock
is released when the screen is not visible).  When the device is linked to the backend, an optional **Web Push** at the end time can wake a closed page (P10), and
that is the only way an alarm reaches a closed app.  On a kitchen tablet left open on the counter none of this matters.  Every device with the session open rings (a
device may be muted), and dismissing on one writes the `done` that quiets the others at their next sync, so two phones may ring until then.

**Other behavior.**

- **Replan** ("I'm behind", tracked sessions) re-solves from *now* with done steps fixed and **running timers fixed** (they are facts), and shows what moved
  (`redo-design-review.md` 3.2).  *Skip* on a waiting step cancels its timer.
- **Leaving** the page keeps the session and its timers.  Home's *Continue* card shows the next alarm.
- **Settings > Cooking**: layout (List or Guided), checkboxes in List (on or off), sound and vibration, wake lock, start-timers-on-arrival, default timer adjustments.
- **Finish** records the dish or meal (the *prepare* step: actual times from the events when tracked, cooks, notes, photos, ratings: `menus-and-editing.md` 3), offers to
  **apply to supply** (what the recipe consumed, editable, for cooks and owners), and files the result.  Cancelling at any point keeps the events.
- A session that has `participants` shows who is cooking; a guest participant ticks steps and notes, and their account shows the recipe while it runs
  (`kitchens.md` 7.3).

**Built** (`core/cook.js`, `store/sessions.js`, `ui/cook-controller.js`, `ui/cook-page.js`): a **Cook** button on a recipe or menu I hold starts a session (a `session` record pinning the version, in my kitchen "Home", made the first time) and opens the cook screen;
**Cook** in the toolbar lists the sessions in progress, and Home shows them.  The screen has the **List** and **Guided** layouts, the *Show checkboxes* switch (Guided always records), the grey-out on ticking, the
**one-line timer banner** with a sheet for all timers (+5, cancel), and Done on a step with a wait starting its timer (`✓ Done · start 10:00 timer`) as a `wait` event with an absolute end.  Steps wait for what makes
their inputs (looking through automatic partition steps): the cook is moved on to the next step they can do while the oven heats.  The **alarm** comes due from one scheduled wake-up (no polling; a one-second
redraw only while a timer is on screen and the page is visible), rings (sound and vibration, up to two minutes, only after a tap has unlocked audio), and its panel names the step and the next one: *Go to step*
records `done` at the moment the wait **ended**, *+5 min* and *Snooze* keep it waiting.  The screen is held awake while a timer runs.  With tracking off, timers are kept on this device only (`timers` store).
Python validates every record this writes (`tests/test_js_records.py`).  Not yet: the plan page (kitchen, scale, cooks, *ready by*, the solver), two cooks, Web Push, *Start timers when I arrive*, *I'm behind*, notes
and photos during cooking, recording the dish or meal at Finish, applying consumption to a kitchen's supply.

### 13.4 What cooking needs from the schema

`session.events` has `kind: start|done|skip`, and a timer's absolute end time needs a field.  **Ratified and applied (P18):** a fourth kind **`wait`** with `until: ts`, required on a `wait` and forbidden on the others:

```
events: item{eid, step, kind: start|wait|done|skip, at: ts, by: uid, until?: ts, note?: text}
```

`wait` says "the hands-on part of `step` is finished at `at`; it is waiting until `until`".  Adjusting a timer writes a newer `wait` for the same step (the latest by `at`
wins, as for any event merge).  A `done` follows when the cook acts on the alarm, with `at = until` (the time it ended).  This is additive, like `until` on grants and the
`barcode` kind (P13): old events stay valid and old readers ignore `wait`.  Untracked timers are not in the schema; they are device state (6).

## 14. Sharing and kitchens in the PWA

### 14.1 Share state is visible everywhere

Every taxon page, row and the header (12.2) carries a **sharing badge**:

| Badge | Means |
|---|---|
| *private* | only me |
| *shared with Ann, Ben* | active grants; a tap opens the Share page |
| *offered to Cy (waiting)* | the grant is offered and not accepted |
| *public* | a `*` grant on this backend |
| *from Ann* | it is Ann's; I can read it; *Keep* to adopt |
| *in kitchen Home* | bound to a kitchen (a list or session) or a member of it |
| *draft: not shareable* | working copies are never shared (`identity.md` 5.7) |

**Share** (button on every shareable page, in the action row) opens the Share page: *what* (this item, the folder, the catalog, only its ingredients, only its
equipment), *with whom* (my contacts, or *everyone on this backend* if allowed), *follow new versions?*, a plain summary of the **closure** that will be
carried (*Apple pie, 6 ingredients, 3 equipment, 4 photos*), and *Finalize first* if there is a draft.  Sending makes an offer (`id-auth.md` 7.5); the page then shows it
as *waiting*.  *Revoke* is on the same page and says what it does not undo (copies already adopted).

### 14.2 People and the Settings view

Settings > **Sharing** is the status: *Contacts* (with the verified and trusted marks), *Offers waiting for me*, *What I share* (every grant, grouped by person and by
item, with revoke), *Kitchens* (membership and role, with the end date), *Devices*.  It is the one place that answers *who can see what of mine*.  Inbox is where the
requests arrive.

### 14.3 Kitchens

- **Kitchens page**: one card per kitchen: name, my role, until-date if any, who else, whether a list or session is active, and the sync state.  *Create* and *Join*
  (scan or typed code).  There is a per-device default kitchen (a setting, `kitchens.md` 5) that only chooses the preselected chip; nothing is hidden by it.
- **Kitchen page** tabs: **Supply** (items with quantity and where; *Add ingredient*), **Equipment**, **Lists**, **Cooking**, **People**.  *Add ingredient* offers *Scan a
  barcode*, *Search my ingredients*, *New ingredient*.  A guest sees Supply and Equipment read-only, with the reason.
- **Visiting** (`kitchens.md` S2): the friend's invitation arrives as a code or QR; Join shows the kitchen name, my role and end date; the owner approves; the kitchen appears
  in Kitchens as a separate subscription (its own sync state); when the membership ends, the page says *Access ended*, offers to purge the local copy, and my own lists
  and sessions stay readable (`kitchens.md` K10).
- **A kitchen tablet** is a device enrolled as `cook` bound to one kitchen (`id-auth.md` 10.2).  Its toolbar is fixed to that kitchen's Cook, Lists and Supply and it has no
  Settings beyond the link; there is nothing to pick wrongly.

### 14.4 Barcodes (*new*, a schema gap)

Scanning a barcode needs somewhere to say "this code is Butter".  The schema has no field for it.  **R:** an external attribute kind `barcode` (value: the code)
targeting an ingredient or equipment kind, owned by the person who scanned it: each user teaches their own scanner, nothing is shared by accident, and a
shared code can later be an advisory.  Looking up an *unknown* code in a public database is optional and **only from the backend** (privacy, and browsers
block most such requests); it proposes a new kind for review, never creates one.  This changes `schema.md` 7 (a new attribute `kind`, optional, an additive
amendment of generation 1 like `until` was), ratified as P13 and applied (value: the code as scanned, 4 to 64 printable ASCII characters).

## 15. Offline, sync and states

### 15.1 First run

The **Welcome** page offers three things: **Start here** (standalone; loads a small bundled starter catalog the user may decline), **Link to a backend** (scan or
type an invite, `id-auth.md` 5.1) and **Restore from a file**.  It says plainly that standalone data lives only in this browser, asks for persistent storage
(`navigator.storage.persist()`) and shows how to export.  Linking later is always possible: a standalone `uid` is added to the account (`id-auth.md` 6.3).

### 15.2 Sync

- **Triggers**: app open, return to foreground, the `online` event, a local change (after 5 s, coalesced), and a *Sync now* button.  **No timer polls.**  The
  notices cursor is read with each sync.
- **What syncs**: the account's own data; one subscription per kitchen; shared content the user accepted; notices; blobs on demand.  Each has its own cursor and
  status in *Settings > Data and versions* (`evolution.md` 13.8).
- **The outbox** holds pushes and requests (an import, an LLM request, a share offer, a fetch of a link not held).  The Home footer and the page that made the request
  show *waiting*, and a request's result arrives as an Inbox item and, for an import, a page in *For Review*.
- **Status chip** (one line, in Home and Settings): *synced 10:42*, *3 changes waiting*, *offline*, *syncing*, *link lost, relink* (401: all local data kept,
  `id-auth.md` 5.5), *server newer: update the app*, *waiting for server update: 4 items*.
- **Conflicts** never block: concurrent drafts become conflict copies; list and session items merge; a refused item (access ended, not allowed) is reported with its reason
  and kept locally until the user decides.
- **Evolution**: held cards and disabled actions, the update banner that never interrupts a cook, the migrating screen and safe mode are exactly `evolution.md` 13.

### 15.3 Version, build and updating

The prototype showed a version and a build time and applied a waiting build only when asked.  This keeps that and adds a clear label and one rule: **an update is always a
button the user presses.**  It follows `evolution.md` 13.1 and 13.2 and makes them concrete.

- **What a running copy says about itself.**  *version* (the release, from `pyproject.toml`: `0.1.0`), *build* (12 hex digits of a hash of every shell file and the worker
  template) and *built* (UTC date and time of the newest shell file).  One line: `feed-me 0.1.0 · build a1b2c3d4e5f6 · built 2026-11-29 14:02 UTC`.  They are constants compiled
  into the running code (`APP_VERSION`, `BUILD`, `BUILT`), so they describe the code actually running, even offline and even while a newer copy waits.
- **Why the build and the date.**  Every edit to a shell file changes the build, so two copies with the same version are still told apart during the many iterations ahead.  The
  version moves only at a release.
- **Where it is shown.**  The Home footer (a link to Settings), *Settings > About this app*, the Welcome page, the safe-mode screen, and the header of an exported log or bug report.
- **Checking** happens on app open, on return to the foreground and on **Check for updates** (the button in *About*).  There is no timer.  The result is one of: *Up to date, checked 10:42*;
  *Update available: 0.1.1 · build f00d5e7a91c3 · built 2026-11-30 09:15 UTC*; or *Could not check: offline* (the copy still works; updating needs the network).
- **Offering.**  A new worker installs the new shell into a new cache and **waits**; it never calls `skipWaiting` by itself.  The page shows a non-modal banner, *Update available: 0.1.1 · build ... · built ...*, with **Update now** and **Later**, on every page except cook mode and the draft editor with unsaved changes, where it waits and the *About* row carries the same
  button.  *Later* hides the banner for this session; it returns at the next launch.
- **Applying.**  *Update now* flushes unsaved drafts and the outbox to IndexedDB, tells the waiting worker to take over, and reloads once when it does.  Nothing the user holds is
  touched; if the new build needs a layout migration the boot gate shows its screen (`evolution.md` 13.2).  After the reload a one-line note says *Updated to 0.1.1* and the *About* row
  shows the new build.  A second open window shows *Reload to finish the update*, and a window in cook mode waits for the cook.
- **For development**, *About* has *Apply updates when idle* (off by default; the prototype's auto-apply).  It applies a waiting build only when the app is not in cook mode and has no
  unsaved edit.  It is a convenience for the iterations to come and never the default.
- **App older than the backend** uses the same banner (*Server has newer data. Update the app*, `evolution.md` 13.7).  There is no rollback in version 1: a bad build is replaced by a
  newer one, and safe mode keeps the data readable and exportable.

**Menus, dishes and meals** (`store/derive.js`, `store/edit.js`, `ui/edit-page.js`): *New > Menu* opens a menu in the editor: *Recipes* (found by name; a recipe of mine follows its latest version until the menu is
finalized, someone else's is fixed to the version I hold; each with a portions multiplier) and *Steps of the menu* (name, time, hands-on, instructions, **Uses** the foods the member recipes make, **Makes**), with
*Add a Serve step that uses everything* as the one-tap start.  **I cooked this…** on a recipe's or menu's page makes a *dish* or *meal* working copy, pinned to the exact version cooked, with fields for when, how
long, who cooked, the multiplier, how well the recipe matched and how hard it was, notes, what it made and how it was enjoyed; it is finalized like anything else.  A **finished cooking session** offers *Record this as
a dish…* with the start time, who cooked, the scale and, when steps were recorded, how long it took already filled in.  The form-level operations are a port of `feed_me/edit.py` and `derive.py`, held to them by 8
scripts on the fodder (`tests/vectors/menus.json`: the same bodies, the same refusals in the same words), and a menu and a meal made here are accepted by the Python validator, the library and the hub.  Not yet:
photos and *actuals* (per-step times) on a dish; applying what was cooked to a kitchen's supply.

**Kitchens, plans and shopping lists** (`store/kitchens.js`, `core/plan.js`, `core/shopping.js`, `store/planning.js`, `store/shoplist.js`, `ui/kitchen-*.js`, `ui/plan-*.js`, `ui/lists-*.js`; the specification is
`derived-plans.md`, the vectors are shared with Python): *Kitchen* in the toolbar lists my kitchens (Home is made at first) and opens one: how many cook at once, its **equipment unit by unit**
(a kind, how many, and what one holds: a big oven that holds three sheets and a small one that holds one are two lines), and its supply.  *Plan…* on a recipe or menu solves a timeline for a kitchen, a scale,
the cooks and a time (*start now*, *start at*, *ready by 18:30*), as late as the rest allows by default so food is fresh, or as early as possible, and shows it as an **Agenda**, the **Equipment** against time (each
oven named by what it holds) and the **Cooks**, with what is wrong in words: a step too big for one unit of equipment is **done in series** and the plan says so and how long that takes; equipment the kitchen
lacks, too few cooks, a food that waits too long.  *Save plan* keeps it as a planned session under *Cook*; *Start* (or *Cook now with this plan*) opens cook mode, whose steps show when the plan had them start.
*Add to list…* on a recipe or menu puts it (at a scale) on a shopping list; a list is shop mode (aisle headers, big tick targets, a count, ticked items greyed with who ticked them, an amount you can change,
things you add by hand), with the recipes it is for, *Refresh…* (the difference first: added, changed, no longer needed; ticks and hand edits are kept) and *Done shopping…* (a review of the ticked items, then they
are added to the kitchen's supply).  Not yet: the Rail view, substituting equipment from the plan page, stores (aisles follow the standard order), a kitchen shared with others through the backend (the records
merge there; the editor is local), splitting a load over equipment that is busy with something else (the units are chosen from capacity alone).

**Catalogs** (`store/catalogs.js`, `ui/catalog-page.js`): *Browse > Catalogs…* lists my catalogs, opens one and its folders by their slugs (`#/catalog/mine/dessert`), and changes them: new catalog, new
folder, rename (the slug stays, so addresses keep working), move an entry or folder, remove (never deletes a version), follow updates of a pin; on an item's page *File in…* files it under a path of folders (made
if new) and each place it is filed has a × to take it out.  A port of the library's catalog code, held to it by the same sequence of edits run in both (`tests/test_js_records.py`).

**Built** (`js/net/`, `ui/net-controller.js`, `ui/backend-page.js`, `ui/available-page.js`): the protocol client (`client.js`: version choice, headers, idempotency keys, the `backend_id` rule, measured skew, the
error model), the credential kept in a database of its own (`credentials.js`), linking (`link.js`: look, ask, enroll with a hash of a secret made on the device, wait for approval), the **outbox** (one row per
changed thing; a refusal is kept apart and never resent), and the **sync engine** (`sync.js`: `me`, then for `own`, each kitchen and `shared`: push in chunks, pull pages, keep the cursor after each page; a
cursor the backend cannot honor restarts that subscription; every pulled line is verified by `ingest`; `drop`s release what was held for that reason; a revoked credential is *link lost* with all data kept).
It runs on open, on return to the foreground, when the network returns, five seconds after a local change, and on *Sync now*: no timer polls.  The **Backend** page (Settings) links and unlinks and shows the
status line (`synced 10:42 · 3 changes waiting`, offline, link lost, waiting for approval); a library made stand-alone is queued at link time and sent by the first pass.  **Search** has live *Shared* and
*Available* chips once linked (Available remembered for the session only): results below my own, grouped with their count (10 first, then 20 at a time); opening one fetches only that recipe (held as
*viewed*).  **Browse > Available** lists catalogs and opens one level at a time; **Load all** at any level asks first (*3 recipes, about 2 KB*), fetches at or below it with progress and holds it as
*mirrored* (never evicted, removed by *Unload*); **Browse > Shared** shows what was shared as the grantor structured it.  Tested against a fake backend that misbehaves on purpose, against the Python backend's
recorded transcripts (`tests/vectors/protocol/`), and in two real browsers against the real hub (`tests/e2e/net.mjs`).  **Inbox and Keep** (`net/inbox.js`, `ui/inbox-page.js`, `store/adopt.js`, `store/reconcile.js`, `store/catalogs.js`, `ui/keep-*.js`): the bell carries the unread count the backend reports.  The
Inbox page has three parts: *Waiting for you* (devices and people asking in, and step-ups, each with the four digits to compare; Approve or Deny), *Offered to you* (a grant offered, with who it is from and what
it covers; Accept starts a sync, so the share arrives as *Shared* in the grantor's structure; Decline), and *What happened* (the notice log kept on the device, newest first, with *Mark read*).  What is waiting
is asked of the backend when the page opens and the last answer is kept, so offline it shows what it last saw and says that deciding needs the backend.  **Keep** (on a recipe that is not mine, on any entry or
folder of a share, or on a whole share) first asks: what is copied (the item and what it needs: ingredients, equipment, a menu's recipes), how much, which ingredients are treated as the same as ones I already
have, and which folder to file under; it then holds the versions as *adopted* (they stay if the share is taken back), files them in my catalog **Mine** recreating the grantor's folders, gives each lineage a
name in my namespace, and runs the same reconciliation as the Python library (the equivalence key and the *equiv* rows are held to the fodder's own).  What is not on the device cannot be kept until it is: the
card says so.  Not yet: Web Push, requests, resumable *Load all* across a reload, image display from the backend, changing a reconciliation by hand.

### 15.4 Hosting: the backend, or a static site

The same shell is served two ways, and the design keeps them one set of files:

| | **From the backend** | **From a static host (GitHub Pages)** |
|---|---|---|
| Where | `feed-me web` serves `/app/` | `feed-me pwa export DIR` writes the site; a workflow publishes it at `https://<user>.github.io/<repo>/` |
| Worker and build constants | rendered per request, so editing a file while the server runs makes a new build | rendered once by the export; `SOURCE_DATE_EPOCH` stamps a reproducible build date |
| Security policy | `Content-Security-Policy` header | the same policy as a `<meta>` in `index.html` (a static host cannot set headers; `frame-ancestors` cannot be carried by a `<meta>`) |
| Backend | the one it is served by, linkable (15.1) | **none**: stand-alone mode only (Welcome offers *Start here*; *Link to a backend* explains why it is unavailable) |
| Updates | the same flow (15.3) | the same flow; the worker fetches each file past the HTTP cache (Pages lets browsers keep files for minutes) |

What this asks of the code, all in force now: **every address is relative** (`./`, `sw.js`, `js/...`, hash routes), so the shell works from any folder; no feature may assume
the page's origin is a backend; the worker's scope is its own folder; `connect-src 'self'` means a static copy can reach only its own origin.  Linking a static copy to someone's
backend would need that backend to allow cross-origin requests and a policy that names it, which a static `<meta>` cannot do per user: so it is deliberately out of scope, and the
static site is the way for anyone to **try the app stand-alone**.  Stand-alone needs data to try: the Welcome page offers the bundled starter catalog (15.1), which the static site
must carry (a roadmap item, below).  `tests/e2e/static.mjs` serves the export from a sub-folder with a plain file server and checks that it installs and starts offline.

### 15.5 Storage

The app asks for persistent storage, shows usage against the quota, keeps the cache of *viewed* content under its cap and never evicts what is in a catalog, a draft, a list or
a session.  *Settings > Data and versions* offers **Download my data** (JSONL), **Clear cached content** and **Rebuild search index**.

## 16. Security touchpoints in the PWA

Everything is specified in `id-auth.md`; for the PWA specifically:

- A strict **Content-Security-Policy** on the shell: no inline script, scripts only from the app's own origin, `connect-src` only the configured backends.
- **All content is text.**  Shared and imported strings reach the DOM only through template bindings; links are checked for scheme (http, https, mailto) before
  they become `href`; SVG is never inlined; the backend's own HTML views are not embedded.
- **The credential** is in IndexedDB (a separate small database, so *Clear cached content* never touches it) and is sent only to a URL whose `ping` returns the stored
  `backend_id` (`id-auth.md` 5.3).
- **Join links** are read from the fragment, removed from the address bar at once, never redeemed without a tap, and checked against the purpose of the screen
  that scanned them (9.3 of `id-auth.md`).
- **Kitchen access ending** purges the local copy of that kitchen's records when told, as a request the browser can honor and the backend cannot enforce.

## 17. Accessibility, language and kitchen ergonomics

- Touch targets 48 px, 64 px in cook mode; a contrast ratio of at least 4.5:1 and a *large text* setting that scales type and rows; focus order that follows reading order;
  every icon has a text label (visible in the menu and rail, available to screen readers in the toolbar).
- Works with a keyboard on a desktop: the same routes, `/` focuses search, `g` then a letter goes to an entry, `Esc` is Back from a sheet.
- `prefers-reduced-motion` removes all transitions; there are no animation loops.
- Units follow the user's `units` setting (metric or US) with a per-page toggle; times and dates follow the locale; the language is English in v1 and strings are kept
  in one table so translation is possible later.
- **Cook mode** keeps the screen awake while visible, uses large type, high contrast and no gestures that need precision.

## 18. Testing

1. **`core/` in Node**, no browser: the golden vectors of section 5 (canon and hash against the frozen corpus; query, facts, shopping and timeline properties;
   merge), and the future-generation fixture (`evolution.md` 13.9).
2. **Store tests in Node** with an IndexedDB shim, including migration interrupted and resumed.
3. **End-to-end in a headless browser** against `feed-me web` with the protocol on, on the fodder: install and work offline, search with each source chip, the walk Recipe >
   Ingredient > *Back to recipe*, plan and cook with two sessions on two pages, shopping with two tickers, join a kitchen and lose it, the update banner.  (Which runner
   is a tooling decision for the implementation item; Playwright is the likely one and is dev-only.)
4. **Budgets** (4.3) are tests: a size check on the shell and a heap and start-time measurement on the synthetic 5,000-recipe store, run in CI where possible and by hand on a
   phone otherwise.
5. **Accessibility checks** (axe) on every page type in the mockup-derived fixtures.

## 19. What the PWA needs from the backend (input to the protocol spec)

*The protocol is now specified in `docs/design/protocol.md`; this table was its input.*

Existing (`id-auth.md` 11): `ping`, `enroll`, `me`, device, invite, approval, contact, kitchen and grant messages, notices.  The PWA adds:

| Need | Message | Backend work |
|---|---|---|
| sync of one's own data and of one kitchen, with cursors | `sync { subscription, cursor, push[] }` returning `pull[]`, new cursor, per-item refusals | wrap `Hub.replicate`, `restore`, `kitchen_lines`, `merge_records` |
| search of the *available* set and of the shared set | `search { query, scope, page }` returning hits with *why* and source | **new:** a hub-level search over what an account may see (`search-and-views.md` Q5 said search reads one library); the `Query` is the wire form |
| browse of available catalogs | `catalogs { scope }`, then the normal catalog tree | **new:** list the `*`-shared catalogs and their trees, paged |
| fetch an item and its closure | `get { vid, closure? }` | `Hub.visible` plus bundle export |
| blobs | `blob-get { bid, size }`, `blob-put` | resize on the device; the backend serves the stored sizes |
| a request that needs the backend | `request { kind: import-text | import-url | llm, payload }`, `request-status` | **new:** the queue of `initial-design.org` (LLM), run by the importers |
| optional Web Push | `push-subscribe { endpoint, keys }`, a timer at an end time | per device; a capability (`id-auth.md` 11.2.6) |
| optional barcode proposal | `barcode-lookup { code }` | optional; backend only (14.4) |
| the shell | `GET /`, `sw.js`, `manifest.webmanifest`, versioned assets, a `base_path` | the Deployment item |

The protocol must keep: idempotent pushes (an outbox retry is safe), per-item refusals (not whole-request failure), a version hello with the generation (`evolution.md` 12), and
cursors per subscription.

## 20. New roadmap items this implies

Proposed for you to order (they are added to `docs/roadmap.org` as unchecked):

1. **Specify the timeline solver and the shopping-list derivation** (`docs/design/derived-plans.md`): inputs, the deterministic list-scheduling algorithm and its tie rules, the
   constraints of the initial design (DAG order, equipment capacity and state, cooks, `max_hold`, scale, ready-by, replan from now), the diagnostics, the units and
   equivalence rules for lists; with golden vectors and the checked properties.  It precedes both implementations.
2. **Implement them in Python** (backend, CLI `feed-me plan` and `feed-me list`) with tests against the fodder; the first to produce the vectors.
3. **PWA spike** (4.3): shell, router, store, core canon and hash, three pages, measured against the budgets.  Its report ratifies or changes P1.
4. The existing items *Formalize the protocol* and *Initial PWA implementation* gain the needs of section 19.
5. **Two additive generation-1 schema amendments** (ratified and applied): the `barcode` attribute kind (P13) and the `wait` session event with `until` (P18).  Each touches
   `schema.md`, the JSON Schema, the validator and the tests, like `until` on grants did.

## 21. Decisions to ratify

**R** marks my recommendation.  The mockup is the place to challenge the ones about appearance.

**P1.** *new* **Core in plain DOM-free modules, drawing with vendored lit-html, no bundler, proven by a spike against stated budgets** (4).  R: yes.  Alternatives: plain DOM again; Svelte
(smaller output, but a build in the release); Preact (a virtual tree in memory).

**P2.** **Hash routes that mirror the backend's paths** (8.1).  R: yes.  Alternative: History API routes, which need server rewrites and base-path care.

**P3.** **The PWA is a full offline editor and cook's tool for the user's own data and not a backend**; the split of 5, with golden vectors.  R: yes.

**P4.** **Source chips *Mine*, *Shared*, *Available*, any combination; *Mine* the default; *Available* remembered only within a session** (11.1).  R: yes.

**P5.** **Entries** (7.3): Home, Browse, Cook, Kitchen and **＋** in the toolbar; Search as a persistent top-bar icon; Scan as an action in ＋; Recent in the menu with *In progress*;
**Inbox** as a new bell; **Shop** a candidate for promotion.  R: yes, to be tested with users.  *Review 1:* the toolbar entry is labelled **New**; the Inbox is a bell and
**approvals never interrupt** (they wait there and in the badge).

**P6.** **Up is a breadcrumb and Back is a named chip, kept in route state** (8).  R: yes.

**P7.** **Two attribute layers, *Part of this version* and *Yours*, with per-section editing** (12).  R: yes.

**P8.** **Local search reads an IndexedDB index and never loads the library into memory** (6).  R: yes.  Alternative: an in-memory index (faster, simple, and 5,000 recipes would cost
tens of megabytes).

**P9.** **`held` reasons and a size-capped cache of viewed content**; nothing in a catalog, draft, list, session or dish is ever evicted (6).  R: yes.

**P10.** **Timers are absolute and honest about background limits; Web Push is optional and needs the backend** (13.3).  R: yes.

**P11.** **One timeline and list algorithm, specified once, implemented twice, tied by vectors and properties** (5, 20).  R: yes.  Alternative: a stronger solver (CP-SAT) in the
backend and a simple one in the PWA, which is what the prototype did and had to keep reconciling.

**P12.** **No current kitchen: a kitchen chip on every screen that depends on one, and a per-device default that only preselects** (8.7, 14.3).  R: yes.

**P13.** *new* **A `barcode` external attribute kind**, an additive generation-1 amendment (14.4).  R: yes.  Alternative: a field on ingredient and equipment versions, which makes the
code part of identity and shared by everyone.

**P14.** *new* **Importing from text or a URL is a backend request that queues when offline; the PWA has no importer and no text-format editor in v1** (5).  R: yes.

**P15.** *new* **Editing derived list items turns them into manual ones; refresh shows the difference first** (13.1).  R: yes.  Alternative: an `edited` flag in the schema.

**P16.** *new* **Shell, routes and storage designed for installation on a phone and a kitchen tablet, the same code, different toolbar** (7.1, 14.3).  R: yes.

**P17.** *new, from review 1* **Cook mode has two layouts, List and Guided, and tracking is a switch**: List is a plain step list with optional checkboxes (ticking greys the
entry); Guided shows the current step large with the others scrollable; Guided always tracks; with tracking off no event is written and the dish is filed without actuals
and without Replan (13.3).  R: yes.  Alternative: tracking always on (simpler, and the first draft); rejected because many cooks will not tap each step.

**P18.** *new, from review 1* **Steps with a wait get a timer started by the cook's *Done*, an alarm when it ends that brings the cook to the next step, and a `wait` session
event with an absolute `until`** (13.3, 13.4).  Timers work in every layout; untracked timers stay on the device.  R: yes, with the `wait` kind as an additive generation-1
amendment.  Alternative: timers only in the PWA and never in the session, which cannot show a timer on a second device.

**P19.** *new, from review 2* **A running copy states its version, build and date; updates are checked on open, on foreground and on demand, offered in a banner and applied only by
the user's press, never during cooking or unsaved editing; development may opt in to idle auto-apply** (15.3).  R: yes.  Alternative: apply on next launch without asking, which the prototype
tried and `evolution.md` 13.2 rejected.

**P20.** *new, from review 3* **One shell, two hosts: the backend and a static site (GitHub Pages) that runs stand-alone with no backend** (15.4).  Everything relative, the policy
also in a `<meta>`, the worker fetching past the HTTP cache, `feed-me pwa export` to build the site.  R: yes.  Open: the publishing workflow, and the bundled starter catalog.

## 22. Questions for the mockup

**Settled in review 1:** the recipe page order, the five toolbar entries (labelled *New*, not *New / Scan*), breadcrumb with Back chip, the three source chips, the Inbox as a
bell without interruptions, and the share badges.

**Settled in review 2:** the barcode kind, timers and step focus, *Show checkboxes* inside List, and the grey-out on ticking stay as drawn.  Running timers are shown by a **one-line banner
that never grows** (13.3), with a sheet for all of them, instead of a pinned strip.  **The version, build and date are shown and updates are explicit** (15.3).  The initial development may begin.

**Still open, small:** the alarm panel takes the whole screen as drawn (a banner over the current step is the alternative); and whether *Start timers when I arrive at a waiting step*
(off by default) is wanted at all.
