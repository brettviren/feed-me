# The library layer

Status: **DRAFT for review.**  This is the low-level API a user interface sits on, written before the protocol and the CLI so that the PWA's
needs drive it.  The modules are in `src/feed_me/`; the test fodder (`tests/fodder.py`, `tests/fodder/README.md`) is the worked example.

Decisions that go beyond `identity.md`, `schema.md` and `evolution.md` are marked **Decision**.

## 1. Layers

```
Draft        editing one working copy: add/connect/remove parts, partitions, keys     draft.py
Library      one user's lineages, drafts, slugs, catalogs, annotations, history       library.py
  finalize   plan and make versions from working copies                               finalize.py
  derive     fork, update references, menus, dishes, conflict copies                  derive.py
  reconcile  one user's table of equivalent ingredients and equipment                 reconcile.py
  diff       what changed between two versions                                        diff.py
Hub          the shared backend's rules: replicate, publish, grant, visibility        sharing.py
  adopt etc. the receiving user's side: adopt, updates, advisories, offline bundles   sharing.py
Store        sqlite, validation, generations (evolution.md)                            store.py
Env          where IDs, keys, times and stamps come from (deterministic in tests)     env.py
```

Nothing above `Store` knows about HTTP or a command line.  The hub and a library talk by direct calls today; the protocol will carry
the same operations.

## 2. What the UI calls

| The user does | Call |
|---|---|
| start a recipe, ingredient, equipment, menu | `lib.create(type, name)` → `Draft` |
| author in text | `lib.parse_text(src)`; `lib.render_text(lid, keys=True)`; `lib.edit_text(lid, src)` |
| edit parts | `Draft.add_ingredient / add_food / add_step / add_alloc / consume / unconsume / remove / hold / load / retarget / move_step` |
| save, throw changes away | `lib.save(d)`; `lib.discard(lid)` |
| check a draft | `d.problems()`; `lib.plan_finalize(lid)` (problems, what will be made, in order) |
| finalize | `lib.finalize(lid, choices=..., merge=...)` |
| edit something finalized | `lib.revise(lid)`; from an older version of a diverged lineage `lib.revise(lid, base=vid)` |
| copy someone's recipe to change it | `lib.fork(vid_or_lid)` |
| bring references up to date | `lib.update_references(lid)` |
| build a menu; record cooking | `lib.compose_menu(...)`, `derive.final_foods(...)`; `lib.new_dish(of)` |
| browse | `lib.tree()`, `lib.info(lid)`, `lib.history(lid)`, `lib.compare(a, b)`, `lib.used_by(lid)`, `lib.variants(lid)` |
| organize | `lib.file / add_folder / move / remove_item / set_follow / repin` |
| tag, rate, note | `lib.tag / rate / note / annotate`; `lib.attributes_for(vid)` |
| merge duplicate ingredients | `lib.classes()`, `lib.reconcile_review()`, `lib.merge_equivalents / separate_equivalent / make_canonical` |
| back up, new device | `lib.replicate_to(hub)`; `lib.restore_from(hub)` |
| share | `hub.publish`, `hub.grant`, `hub.revoke`, `hub.withdraw` |
| see and take what is shared | `lib.shared_with_me(hub)`, `lib.adopt(hub, selector)`, `lib.updates(hub)`, `lib.accept_update(hub, eid)`, `lib.pull_advisories(hub)` |
| warn holders | `hub.advise(...)` |
| share a file | `lib.export_bundle(vids)`, `lib.import_bundle(lines)` |

## 3. Behavior worth stating

- **Finalizing is a plan, then a commit.**  `plan_finalize` is pure: it lists problems (unresolved reference, version not held, wrong
  type, no slug, diverged dependency, invalid final body) or the versions that would be made, dependencies first, with their version IDs.
  `finalize` makes exactly those.  It is idempotent; "unchanged" means the same content as the version the working copy grew from.
- **A dependency with unfinalized changes** is finalized with its user by default (the plan says so); `choices={lid: "head"}` pins its last
  version instead and leaves its working copy alone.
- **Partitions are automatic.**  `Draft.consume` inserts, extends and (via `unconsume`/`remove`) removes the structural partition steps; callers never write one.
- **Keys are never reused** within a lineage (the keys of all its versions are excluded when minting new ones).
- **Forks cite**, they do not merge: a fork has a new lineage, `from` naming the version, and keeps the original's exact pins.
- **Reconciliation is per user.**  Ingredients and equipment get a row in the user's table as they are finalized or adopted; equal keys
  join a class; manual decisions win; a rename stops following the old mapping and is listed by `reconcile_review()`.  A revision whose key is unchanged
  inherits its predecessor's mapping, which is the *older* version when the predecessor stood alone (identity 8.3: the table does not move by itself);
  `make_canonical` moves it.

## 4. Sharing rules

- **Decision: only the author shares.**  `publish` and `grant` act on lineages the actor authored (any `uid` of the actor's account, `id-auth.md` 6.3).  Adopted items cannot be re-shared by the adopter; the
  author can share to more people.  (Dependencies authored by others ride along in a share's closure, which is not re-sharing: pins must resolve.)
- **Visibility is computed**, never stored: a user sees (a) what they authored and hold (their catalog pins and the closure of both), plus
  (b) the closure of published, un-withdrawn versions that grants to them (or to `*`) reach.  `kinds_of` grants reach only the ingredient and equipment versions inside what the inner selector
  reaches.
- **A grant goes to a contact and is offered, then accepted** (`id-auth.md` 7.2, 7.5): visibility counts only accepted grants.  A grantee who marked the grantor
  trusted, a public grant, and a grant made by redeeming an introduction that named it are accepted at once.  Declining records the offer as revoked.
- **Publishing is explicit per version;** a grant with `follow_new` auto-publishes new versions of the lineages it reaches when the author next replicates.
- **Revoking removes visibility, not adopted copies.**  Adoption copies bytes; a user's holdings stay readable to them at the hub.
- **Adoption** copies the selected versions and their closure, pins one catalog entry per selected lineage (the latest visible head), mirrors folder structure
  below a chosen folder, binds a slug alias to everything copied (suffixed when taken), and updates reconciliation.  `follow` flags entries for `updates`.
- **Replication is owner-only,** except for records other people write too.  Drafts that two devices changed concurrently resolve by stamp, and the loser is kept as a new lineage (a *conflict copy*); a draft of an
  older generation never replaces a newer one; a version that claims another user's lineage is rejected and reported.  Kitchens and the lists and sessions bound to them
  are merged item by item under their access rules (`kitchens.md` 7.3); a device edits only its own notes on a contact; grants, publications and advisories are made
  through the hub and refused if a library carries them; equivalences for a scope that is not the account's own are refused; a handle belongs to one account.
- **Annotations never leave their writer's library.**  Ratings, notes and tags are not part of any bundle or share.

## 5. Not done, on purpose

- **Authorship of a copied version is not verified.**  Accounts are authenticated now (`auth.py`, `id-auth.md`) and the hub acts for an authenticated account, but a
  user who replicates a hand-made version that claims another author, as an "adopted copy", is still stored under the claimed author: only signatures (`id-auth.md` M12, identity Q6) can tell
  a copy from a forgery.  Only the claimed author can publish it, so it is never offered to anyone as theirs; it does appear in that author's own holdings and restore.
- **Catalogs and other collections are replaced whole** (last stamp wins); the item-level merge with tombstones is the sync design's job.  The library writes
  tombstones and `eid`s so that merge will have what it needs.
- **The migration gate** of evolution.md 9 (migrate drafts only when all of a user's devices can read them) needs the protocol's device registry.
- **Shopping lists, nutrition, timelines and search** are derived data and have their own roadmap items.  The reconciliation table is what they will read through.
- **`modernize`** (re-finalizing old-generation versions on request) is not written.
