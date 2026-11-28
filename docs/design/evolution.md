# feed-me schema evolution

Status: **DRAFT for ratification.**  Section 17 lists decisions to confirm.  Section 16 lists what this changes in the other
documents.  Section 15 says what is implemented now (and tested with a contrived generation) and what waits for the backend and PWA.

Builds on `identity.md` (11: stored bytes are never rewritten, readers upcast) and `schema.md` (the `schema` field, closed
bodies, vocabularies).  The PWA sections (13) are the contract the eventual frontend implements.

## 1. Why this is hard here

Most systems evolve a schema by migrating the data.  feed-me cannot do that for its most important data:

- A **version** (class C) is immutable and named by the hash of its bytes.  Rewriting it changes its identity, breaks every pin,
  every `prev` link and every dish that cites it, and forges history in other people's kitchens.
- The data is **shared**.  Other users' devices and backends hold the same bytes and will run different software versions for months.
- The **PWA works offline** and standalone, from browser storage, on phones that update on their own schedule.  There is no moment when
  everyone upgrades together.

So evolution is mostly about *reading* old data and *tolerating* newer data, and only secondarily about migrating data in place.

## 2. What evolves, and how

Each kind of persisted thing has one strategy.  Nothing else is allowed.

| Thing | Mutable? | Strategy |
|-------|----------|----------|
| Versions (class C bodies) | no | **Never rewritten.**  Read through an upcast.  Editing creates a new version in the current generation |
| Blobs | no | Never change |
| Drafts (working copies) | yes | Migrated in place, **gated** (section 9) |
| Class P records | yes | Migrated in place, **gated** (section 9) |
| Derived indexes (`version_*`, FTS, `attribute_target`) | rebuildable | Dropped and rebuilt from stored bytes |
| SQL table layout (backend) | the container | Ordered migration scripts, backup first (section 10) |
| IndexedDB layout (PWA) | the container | Expand/contract, resumable, backup first (section 13.3) |
| JSON Schema, text format, units, vocabularies, sort rules | code | **One directory per generation**, all kept (section 3) |
| Wire protocol | negotiated | Separate RFC; this document only fixes the hello fields (section 12) |

## 3. The numbers

Four different numbers exist.  They change independently and must not be confused.

| Name | What it counts | Lives in | Changes when |
|------|----------------|----------|--------------|
| **generation** (`schema`) | the shape of bodies and records | every body (hashed); optional on class P records | any change to which bodies are valid or what they mean |
| **layout** | the sqlite table layout | `meta.layout` in the database | tables or columns change |
| **ID form** | canonical form and hash algorithm | the `sha256:` prefix of every ID | the canonical form or hash changes (very rare) |
| **software version** | the program | the build | every release; shown to the user |

A software release declares the highest generation it **writes** (`current`), the generations it **reads** (all of them, always, section 11),
and its layout.  Generation numbers are integers starting at 1, never reused, never skipped.

Every generation is *either* **additive** (existing fields keep their meaning, new things are optional) *or* **breaking** (anything else).
That classification lives in the generation manifest, not in the body.  It tells people and tools what to expect; software does not
branch on it (Q1).

## 4. The frozen core

Some fields can never change meaning, in any generation.  They let software that does not understand a generation still store,
relay, index by lineage, and show a title.

```
type  schema  lid  author  prev  from  name      (bodies)
id  kind  env                                   (version lines)
type  id  owner  created  stamp  schema         (class P records, where present)
```

Their schema is `schema/core.json`, not part of any generation.  A new generation may add fields and change everything else.  It may not
rename, remove or reinterpret these.  The canonical form (JCS, SHA-256, section 5.3 of identity.md) is outside the generations: changing
it is a new **ID form** (a new prefix such as `sha3:`), and IDs of different forms never compare equal.

## 5. Kinds of change

| Change | Generation | Upcaster | Notes |
|--------|------------|----------|-------|
| add an optional field | additive | none | the common case |
| add an enum or vocabulary member (aisle, allergen, nutrient, course) | additive | none | closed lists are why this needs a generation (schema.md Q14) |
| add a type (new entity or record) | additive | none | old software sees an unknown `type`: opaque |
| add a required field | breaking | **supplies a value** | derive it, or default it |
| rename or move a field | breaking | maps it | the old name disappears from the new schema |
| remove a field | breaking | drops it | the stored bytes still carry it |
| change a value's meaning or unit | breaking | converts | |
| tighten a structural rule (graph, allocation chains) | breaking | repairs old data | no waivers: old data must still pass (Q6) |
| change how a set is sorted, or add a sorted set | additive/breaking | none | sort rules are per generation (`canon.json`) |
| change the canonical form or hash | **new ID form**, not a generation | | rarely |

An upcaster is a pure function from generation *n-1* body to generation *n* body.  The registry chains them.  Writers never
upcast to *store*; only to *read*.

## 6. Reading

When software reads a body (from the store, a share, a file) it classifies its `schema`:

| Status | Condition | What the software does |
|--------|-----------|------------------------|
| **current** | `schema == current` | validates and uses it |
| **old** | `schema < current` | validates it **against its own generation's JSON Schema**, upcasts a copy to current, and uses the copy |
| **newer** | `schema > current` | validates only the **core**, stores and relays it, and treats it as **opaque** |
| **bad** | `schema` missing, not a positive integer | refuses |

Details:

- **Old.**  Level 1 (shape) uses the schema of the body's generation.  Level 2 (structure: graph rules, allocation chains) is written
  for the current shape and runs on the **upcast** copy.  The "sorted collections" and canonical-text checks run on the stored body, with its own
  generation's sort rules.  The hash is always over the stored bytes.  The upcast is a view: it is never hashed and never stored for class C.
- **Newer.**  Nothing in it is interpreted beyond the core.  It is *stored* verbatim, *relayed* (sync, backup, export, import),
  and *listed* (title, author, lineage, `prev`).  It is **not** indexed (software cannot know its dependencies, tags or text), **not** used for
  derivations (shopping, nutrition, timelines), **not** edited, forked or finalized against, and **not** shared onward as a publication
  closure (the backend cannot compute the closure).  When the software is upgraded the object becomes old or current and is indexed.
- A software release never partially interprets a newer body, even when the change "looks additive".  Guessing is how data is lost.

Upcasting must not lose what the current software needs, and need not preserve what it does not (a removed field is dropped from the view;
the stored bytes keep it).

## 7. Writing

- Software only ever **writes at its current generation**: new drafts, new versions, new records (Q12).  There is no write-down to an older
  generation, even to please an older backend (section 13.6).
- **Editing an old version** starts from its upcast: the working copy is a current-generation draft whose base is the old version.
  Finalizing makes a new version at the current generation with `prev` pointing at the old one.  The old version is untouched, other users' pins
  are untouched, and the lineage simply continues in the new generation.  Nobody is asked to do anything.
- **No automatic re-finalization** of anything (Q4).  A library can sit at generation 1 forever and work.  An explicit owner action,
  *modernize*, may re-finalize selected own versions as new versions of their lineages; it is a convenience (it makes edits to old items
  unnecessary to explain), never a requirement.  Its design is deferred to the backend item.
- A body is only ever finalized when it validates **in full** under the current generation.

## 8. Reading data written for other software

Two people on different releases share a recipe.  The rule is symmetric:

| Writer | Reader | Result |
|--------|--------|--------|
| same generation | | normal |
| older | newer | reader upcasts; fully usable |
| newer | older | reader sees an opaque object: listed, never lost, not usable until updated |

Opaque objects are **not errors**.  They are the normal state of a device that is behind.  They stay in the store, in backups, in
exports, in sync, and in the user's catalogs, and come alive when the software updates.

## 9. Drafts and class P records

These are mutable, so they *can* be migrated in place.  They are also replicated between a user's devices, and devices update at
different times.  A device that migrates a draft to generation *n* makes it opaque to the user's phone that is still at *n-1*.

Rules:

1. **Gate.**  A client migrates a draft or record to generation *n* only when every device the backend knows for that user (devices report their
   generation in the hello, section 12) supports *n*; a standalone PWA with no backend migrates immediately.  Until then a device that supports *n* keeps
   *writing* at *n* for new objects but leaves old mutable ones alone and reads them through the upcast.
2. **Never replicate down.**  When two copies of one draft or record differ in generation, the **higher generation wins**, whatever the stamps say, and the
   lower one is discarded after the winner is accepted.  A device that cannot read the winner shows it opaque and does not write it.
3. **Migration is not an edit.**  It keeps the stamp, so it does not look like a conflict.
4. Records carry an optional `schema` (omitted means 1), exactly for this.  Relation rows (`publication`, `equiv`, `slug`), advisories and blobs have none; they evolve
   only through layout migrations and a version of the protocol.

## 10. Backend storage

- `meta.layout` is the table layout.  The code knows the layout it needs.  **Newer** than the code: refuse to open (`StoreTooNew`) and say
  which release is needed.  **Older**: copy the file (a backup beside it, named by the old layout), apply the ordered scripts in
  `schema/sql/migrations/NNNN-name.sql` each in its own transaction, update `meta.layout` as each completes.  A failure leaves the database as it was before
  that script, plus the backup.
- Layout scripts only ever **add** (tables, columns, indexes).  Removal waits for a later layout, after the new code has been the only code for a
  release (expand/contract, as in 13.3).
- `meta.indexed_generation` is the highest generation the derived indexes were built for.  When it is lower than the code's highest readable
  generation (the software was upgraded), opening the store **rebuilds the indexes** (opaque versions become indexed), then records the new value.  A rebuild
  must be a no-op for data it already covers: it reproduces the same rows.
- Creating a database runs the baseline script and then every migration, so there is one definition of the layout, not two.

## 11. Support policy and the regression corpus

- **Read support is forever** (Q9).  The software reads every generation it has ever defined; `generations.json` only grows and old
  generation directories are never deleted.  Dropping a generation needs a ratified decision and a modernize campaign first.
- Each generation, when it is retired from being `current`, gets a frozen **corpus**: `tests/corpus/gN/*.jsonl`, real objects with real IDs written by
  that generation's code.  CI must always show for every corpus file: every line is accepted; every `vid` still equals the hash of the stored bytes;
  every version upcasts to a body that is valid at the current generation; the store round-trips it byte for byte.  A change that fails the corpus is
  a bug in the change, not in the corpus.
- Adding a generation is a checklist: copy `schema/g<n-1>/` to `g<n>/` and edit it; add the manifest entry (with `compat` and a one-line summary); write the
  upcaster (and the record upcaster if records changed); add a layout migration if tables change; freeze the corpus of generation *n-1*; extend the text format
  (it only ever writes the current generation); update `docs/design/schema.md`; run the corpus.

## 12. Protocol hooks

The protocol RFC will say the details.  Evolution needs these fixed now:

- The **hello** message of each side carries `software` (string), `generation` (highest it writes and reads), `layout` (backend only) and `reads` (list of generations
  it reads: normally `1..generation`).
- Both sides agree on `min(generation_a, generation_b)` for **what to send as usable** and still send everything else as opaque pass-through.
- The backend records, per device token, the last generation the device reported.  That is what the migration gate of section 9 reads.
- A device is never refused because its generation is old or new.  Refusal is only for an incompatible *protocol* version.
- A share to a user whose devices are older delivers the objects anyway; they show as opaque there.

## 13. The PWA

The PWA is served by the backend, runs offline from IndexedDB, and updates through a service worker.  Its relationship to evolution is
what the user experiences, so it is specified here.

### 13.1 What the app knows about itself

Constants compiled into each build: `APP_VERSION`, `BUILD_TIME`, `GENERATION` (highest generation it writes and reads), `LAYOUT` (its IndexedDB layout).  The app
shows version and build time on its first page and in **Settings → Data and versions** (13.8).  IndexedDB holds a `meta` store with the layout and `indexed_generation`.

### 13.2 Updates are consented to, never forced

```
 running ──(new service worker installed, waiting)──▶ UPDATE AVAILABLE banner
 UPDATE AVAILABLE ──(user presses "Update now")──▶ reload with the new worker
 new page load ──▶ BOOT GATE ──(layout and indexes current)──▶ ready
                        └──(needs migration)──▶ MIGRATING screen ──(done)──▶ ready
                                                    └──(fails)──▶ SAFE MODE
```

- The service worker never calls `skipWaiting` on its own.  The page shows a non-modal banner *Update available (v0.4.2, built 2026-12-01)*  with **Update now** and **Later**.  A
  user in the middle of a cook session is never interrupted; the banner waits.
- The **boot gate** runs before any screen touches data.  It compares `meta.layout` and `meta.indexed_generation` with the build's constants.

### 13.3 IndexedDB layout migrations

- The IndexedDB *version integer* is the layout.  `onupgradeneeded` does only synchronous, additive work: create stores and indexes, never transform data (a
  transaction cannot wait for async work).
- Data transforms happen after the open, in **resumable batches**, with progress recorded in a `migrations` store (`name`, `cursor`, `done`).  Closing the tab
  mid-way resumes next load.
- **Expand/contract.**  New layout stores are created beside the old ones.  The old ones are removed in a later release, after the new code has run
  at least once without error, and never in the same release that creates the new ones.  So a failed or rolled-back app can still read the old stores.
- **Backup first.**  Before any layout migration the app offers a JSONL export download (default: on) and always keeps a snapshot copy in the Origin Private File System
  until the migration finishes cleanly.
- **Other tabs.**  When the database is upgraded, other open tabs receive `versionchange`; they close their connections, stop writing and show *Reload to finish
  updating*.  Opening blocked by an old tab shows *Close other feed-me tabs to continue*.

### 13.4 The MIGRATING screen and SAFE MODE

- MIGRATING is the only blocking screen: a title, a step list (*Backing up · Updating storage · Rebuilding search · Done*), a progress bar, and a note that the
  work is local and safe to leave (it resumes).  It appears only when work is needed (usually: never).
- If a step fails, the app enters **SAFE MODE**: it shows the error with a copyable report, offers *Download my data* (JSONL of everything readable), and exposes a
  read-only view over the old stores.  It never deletes anything while in SAFE MODE.

### 13.5 How an object looks and behaves

Every card and detail view derives a **state** from the object's stored generation and the app's `GENERATION`.

| State | Meaning | Look | Allowed |
|-------|---------|------|---------|
| **ready** | current generation | normal | everything |
| **upgraded** | older generation, read through the upcast | normal; no marker | everything.  The first edit makes a new version at the current generation, invisibly |
| **held** | newer generation, opaque | greyed card with the title and author, an "app update needed" chip; detail view says *This item was saved by a newer version of feed-me. Update the app to open it.* with an **Update** button | move, tag, hide, remove from a catalog, keep in lists; nothing else |

Actions on a **held** object are disabled with the reason in a tooltip/label (not silently hidden): open, edit, fork, cook, add to menu, add to shopping list, share onward, adopt
(adopting is allowed: the bytes are replicated and the pin recorded, because adoption copies bytes, identity 10.2).  Deleting the *pin* is always allowed.

### 13.6 Surfaces that combine objects

- **Shopping lists and menus.**  Held recipes are skipped, and the list says so *2 recipes skipped (they need a newer app)* with their titles.  The list never silently
  omits them.
- **Search.**  Keyword search indexes only readable objects; a held object still matches on its core title.  Constraint and semantic search skip held objects and the
  results page shows *Not searched: 3 items need an update*.
- **Timelines and cook sessions.**  A session references a pinned version; if that version is held the session cannot start.  A running session started before an update
  keeps working: sessions are class P records, migrated under the gate.
- **Sync status panel.**  Counts of *sent*, *received*, and *held (newer than this app)*.  Held items are replicated, never dropped.

### 13.7 Backend and app out of step

The backend serves the PWA, so they are normally the same generation.  They differ when a device has a cached old app, or a standalone PWA talks to someone else's backend.

| Situation | Behavior |
|-----------|----------|
| app older than backend | The app reads everything; newer objects are held.  A banner *Server has newer data. Update the app* (13.2) |
| app newer than backend | Nothing is written down.  New versions are made at the app's generation and kept locally; the sync panel shows *Waiting for server update: 4 items* and retries each sync; the app keeps working fully offline.  Older-generation items sync as usual |
| layout mismatch | Not visible: layout is private to each side |
| protocol incompatible | A blocking *Cannot talk to this server* notice with the two versions; local use continues |

### 13.8 Settings → Data and versions

A single read-only page, also the first thing support asks for: app version and build time; app generation and layout; backend version, generation, layout (when linked);
a table of how many objects are at each generation and how many are held; drafts and records still awaiting migration and *why* (e.g. *waiting for Pixel 7 to update*); the
last migration and its result; **Download my data** and **Rebuild search index** buttons.

### 13.9 Testing the UI against evolution

The same fixtures drive the backend and the frontend tests: the frozen corpora (section 11) and a **future-generation fixture** (a copy of current objects with `schema` set above the app's, plus
unknown fields), which must render as held and survive a sync round trip byte for byte.  Scenarios the end-to-end tests cover: update banner then migrate; migration interrupted and resumed; SAFE MODE entry; held card and its disabled actions; shopping
list with a skipped recipe; app newer than backend (queue and retry); two tabs during an upgrade.

## 14. Alternatives rejected

- **Rewrite stored bytes to the new generation.**  Changes IDs; breaks pins and history; forges other people's data.
- **Semver in the body** (`schema: "1.3"`).  Hashes the minor number into identity for no benefit; software cannot know whether an unseen minor is safe anyway (section 6).
- **Per-field versions or JSON-Patch migrations.**  More machinery than a pure upcast function per generation, and harder to test.
- **Write down to the lowest connected generation.**  Pins every user to the slowest device; hides bugs; multiplies the write paths we must keep correct.
- **Partial interpretation of newer bodies** ("additive so just ignore unknown fields").  Silently loses data on the first edit and cannot be told safe from unsafe.
- **Automatic migration of all data on update.**  Not needed, for class C impossible, for class P unsafe across devices without a gate.
- **Forced updates / `skipWaiting`.**  Interrupts a cook in progress; the app is a kitchen tool used with messy hands.

## 15. What is implemented now

Everything in sections 3 to 11 that does not need the backend server or the PWA, tested with contrived generations 2 and 3 of
`tests/contrived.py` (never shipped; generation 1 is the only real one):

- **Files.**  `schema/generations.json` (the manifest), `schema/g1/` (JSON Schema, `canon.json` sort rules, `units.json`, the text format spec; one directory per
  generation), `schema/core.json` (the frozen core), `schema/sql/baseline.sql` and `schema/sql/migrations/NNNN-name.sql`.
- **`feed_me.generations`.**  `Registry` (generations, upcasters, layout migrations; `extended()` adds more), `Status` (`CURRENT OLD NEWER BAD`), `View` (a body as software may
  use it), `upcast()`, `view()`.  `feed_me.upcasters` holds the real upcasters (none yet).
- **`feed_me.validate`.**  `accept_body`, `accept_record`, `accept_line` return `(status, problems)` and validate each object at its own generation (the core only for a
  newer one); `validate_*` are the strict forms that report a newer generation as a problem.  Sorting and canonical-text checks use the object's generation; structure runs on the upcast.
- **`feed_me.store`.**  Layout migration with a backup (`feed.db.bak-layoutN`) and per-script rollback; `StoreTooNew`; index rebuild when the software gains a generation; opaque
  versions (stored, hashed, relayed, not indexed); opaque drafts and records; the draft and record downgrade guards; `migrate_drafts`, `migrate_records`, `read_view`,
  `opaque_versions`, `generation_report`.
- **Text format.**  Writes the current generation; shows an older body through the upcast; refuses a newer one.
- **CLI.**  `feed-me generations`, `feed-me upcast`, `feed-me migrate [--check] [--drafts] [--records]`, `feed-me schema core`.
- **Corpus.**  `tests/corpus/g1/world.jsonl` is frozen and checked (section 11) against the real registry and both contrived ones.

Details settled while implementing:

- A class P record has an optional `schema` (omitted means 1).  Advisories and relation rows (`publication`, `equiv`, `slug`) have none, and a relation row that claims a newer
  generation is refused: it needs a newer *layout*, not just a newer schema.
- A principal record of a `type` this software has never seen is stored whole (the `record.type` column is not constrained) and relayed.
- Opaque versions are still held to their ID (the hash form does not depend on the generation).
- `meta` has two numbers: `layout` and `indexed_generation`.

Waits for later items: the protocol hello and the device generation registry (backend), the *modernize* operation (backend), the migration gate that reads device generations (backend),
everything in 13 (PWA).

## 16. Changes to other documents

1. `schema.md` section 7: class P principal records gain an optional `schema` (omitted = 1).  Section 15 notes it.
2. `identity.md` 11: refined by sections 3, 4 and 6 here (the core, the ID form, opaque).  No change of decision.
3. `initial-design.org`, Protocol: the hello fields of section 12.
4. `roadmap.org`: the PWA design item inherits section 13.

## 17. Decisions to ratify

**R** marks my recommendation.

**Q1.** Every change to the set of valid bodies bumps `schema`, additive or not; additive/breaking is recorded in the manifest only.  R: yes.
**Q2.** Software treats a newer-generation object as opaque (core only), never partially.  R: yes.
**Q3.** Old data is read through an in-memory upcast; stored bytes are never rewritten; editing an old version makes a new current-generation version.  R: yes.
**Q4.** No automatic re-finalization; an explicit owner *modernize* action may come later.  R: yes.
**Q5.** Drafts and records migrate in place, gated by the lowest generation among the user's known devices, with "higher generation wins" conflict resolution.  R: yes.
**Q6.** Level 2 rules are the current ones, run on the upcast; tightening a rule requires an upcaster; no waivers.  R: yes.
**Q7.** Layout migrations are ordered additive SQL scripts with a file backup first; a database newer than the code is refused; indexes are rebuilt when the software gains a generation.  R: yes.
**Q8.** A frozen regression corpus per generation, checked forever.  R: yes.
**Q9.** Read support for every generation, forever.  R: yes.
**Q10.** A change to the canonical form or hash is a new ID form (prefix), not a generation.  R: yes.
**Q11.** PWA: consented updates (no `skipWaiting`), a boot gate with a blocking MIGRATING screen only when work is needed, expand/contract IndexedDB migrations, backup first, SAFE MODE.  R: yes.
**Q12.** Software writes only at its current generation; an app newer than its backend queues rather than writes down.  R: yes.
