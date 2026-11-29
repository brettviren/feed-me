# feed-me identity system

Status: **DRAFT for ratification.**  Section 14 lists the decisions I need you to confirm or change.  Section 13 lists
what this changes in `initial-design.org`.

Inputs: `docs/initial-design.org` (Identity, Sharing, Data model), `docs/redo-design-review.md` (2.1 to 2.6), and the
prototype's UUID + owner + `rev` scheme.

## 1. Scope

This document decides:

- what kinds of identifier exist, what each one names, and who mints it,
- what is hashed and how,
- how "the same thing" is tracked as it changes (the Ship of Theseus problem), including when other users hold copies,
- how drafts become immutable versions,
- how equivalent-but-distinct objects are reconciled and how human-readable slugs are bound,
- the identity consequences of sharing, adoption, forking and correction.

It does not decide field-level schema (next roadmap item), the sync wire protocol, the merge algorithm for collaborative
collections (only the identifiers it needs), or access control details beyond what identity forces.

## 2. The core idea

The Ship of Theseus problem comes from using one identifier for two different questions:

- *Which exact thing is this?* (these planks, this text, these ingredients)
- *Is this still the same recipe?* (after a typo fix, a swapped ingredient, a nutrition correction)

A content hash answers the first question and cannot answer the second.  A stable ID answers the second and cannot
answer the first.  So feed-me uses both, with distinct names:

| Name | Answers | Stability | Minted by |
|------|---------|-----------|-----------|
| **version ID** (`vid`) | which exact content | immutable, content-derived | hash |
| **lineage ID** (`lid`) | is it still the same thing | fixed for life | creator, at first draft |

Four rules follow from that and everything else in this document is detail.

1. **A version is immutable and names exactly one byte string.**  Nothing edits it, including the backend.  Corrections are new versions.
2. **A lineage is a DAG of versions with one owner.**  "The same recipe" means "the same lineage".  It never means "equal hash".
3. **Hashes record what the author said.  Equivalence records what a reader means.**  Hashes never depend on a reader's
   reconciliation choices, so reconciliation can change freely without touching any version.
4. **Drafts point at lineages (floating).  Versions point at versions (pinned).**  Finalizing converts the first into the
   second.  That is the only reference rewriting that ever happens.

## 3. Identifier kinds

| Kind | Form | Names | Scope | Minted by |
|------|------|-------|-------|-----------|
| `vid` | `sha256:<64 hex>` | one finalized version | global | computed |
| `lid` | UUIDv4 | a lineage (a recipe over time) | global, owner-bound | creating client |
| `uid` | UUIDv4 | a user principal | global | creating client, **not** the backend |
| principal ID | UUIDv4 | kitchen, catalog, store, shopping list, cook session, share grant, device | global | creator |
| `pkey` | 8 chars, random base32 | a *part* (node or edge group) inside a lineage | the lineage | authoring client |
| `eid` | UUIDv4 | an item inside a collaborative collection | the collection | the writer |
| `bid` | `sha256:<64 hex>` | a media blob | global | computed |
| slug | `<type>:<name>` | a binding (section 9), never identity | namespace | human |

Notes:

- UUIDs are v4 (random).  v7 would put creation time in IDs that become public on publish.
- `uid` is minted by the client because authorship is hashed into versions (section 5.2).  A backend-assigned user ID would
  force rewriting every version a standalone PWA ever made at first registration, which immutability forbids.
- One person may therefore have several `uid`s (two standalone PWAs later linked to one backend account).  A backend
  **account owns a set of `uid`s**, one primary (`id-auth.md` 6.3).  Authorship stays per `uid`; the account is what is authenticated.
- The hash algorithm is SHA-256 over canonical JSON (section 5.3).  Reason: the PWA gets it from `crypto.subtle` with no
  dependency and the backend gets it from the Python stdlib.  The `sha256:` prefix is an algorithm tag so a later algorithm can
  coexist.  IDs are always stored and compared in full.  UIs may show `recipe 9f2c41ab`.
- A `pkey` is never reused for a different part within a lineage, including after deletion (section 5.6).

## 4. Entity classes

Every entity type is one of two classes.  The class decides how identity works.

**Class C, content.**  Immutable once finalized.  Identity is `lid` + `vid`.  Versions are created by finalizing a draft.

**Class P, principal or collaborative collection.**  Identity is one fixed ID.  There is no `vid`.  The contents change in
place (possibly from several writers), so continuity of identity is *by decree*: a shopping list is the same list because we
say so.  This is the honest answer for things like a user whose name, avatar and devices all change.

| Type | Class | Notes |
|------|-------|-------|
| ingredient | C | a *kind* ("white flour"), not a quantity.  Quantities live on food nodes |
| equipment | C | a kind ("oven, 2 sheets").  A kitchen's physical items are collection items pointing at kinds |
| recipe | C | a graph |
| menu | C | a graph that pins recipe versions |
| dish, meal | C | recipe/menu graph extended by a prepare step and a product node |
| user | P | profile is mutable.  Author ID in hashes never changes |
| kitchen | P | members, equipment items (`eid` each, pointing at equipment kinds), supply (collection of stock items) |
| catalog | P | folder tree and membership (adopted pins, own lineages) |
| store | P | aisle ordering.  Shareable, mutable |
| shopping list | P | collection with per-item check state |
| cook session ("run") | P while cooking | on completion it is frozen into a dish C-version.  Two phones tick steps during the session |
| share grant | P | grantor, grantee, selector, revoked flag |
| external attribute | P | tag, rating, note, link.  Owned by its author.  Targets a lid, vid or part (section 7.3) |
| advisory | P | owner's statement about one of their versions (retracted, superseded, unsafe).  Section 10.4 |
| media blob | content-addressed | `bid`.  Neither lineage nor class P.  Immutable by nature |

Unclassified here, to settle with the schema: batch, LLM request queue.  Neither needs more than a principal ID.  Device and
invite are classified in `id-auth.md` 6.1: a **device** is a principal ID minted by the device and recorded only on the backend; an
**invite** is a backend-only record of which only a hash is kept, never exported, never in a bundle.

### 4.1 Parts

Food nodes, step nodes and edges are **parts**, not entities.  They have no global ID.  A part is addressed as
`(lid, pkey)` ("this step across all versions") or `(vid, pkey)` ("this step in this version").  Reason: the graph is
loaded and hashed whole (review 4.2), a global ID per node would make every ingredient use an entity, and a note like
"too salty" on step 4 needs only a stable per-lineage handle.

`pkey` persists across versions for a part that is edited, so annotations follow it.  A part that is deleted retires its key.
A part split into two keeps its key on one of them (author's choice).  A part that is genuinely replaced gets a new key.

### 4.2 What may reference what

References between class C types form a fixed, acyclic type hierarchy, so hashing is well-founded and drafts cannot form
reference cycles.

| Referrer | May depend on |
|----------|---------------|
| ingredient, equipment | bid |
| recipe | ingredient, equipment, bid |
| menu | recipe, ingredient, equipment, bid |
| dish, meal | recipe or menu (exact version), equipment, bid |

Every version also names its author (a `uid`).  That is not a dependency: the user record is mutable and is looked up by
ID, not pinned.

## 5. Content entities

### 5.1 Object = body + envelope

- **Body**: the hashed part.  `vid = sha256(canonical(body))`.
- **Envelope**: unhashed local and transport metadata: suggested slug, local finalize time, device, signature slot
  (reserved, section 14 Q6).  Two copies with different envelopes are the same version.

The stored canonical bytes of the body are the object.  Systems **verify by hashing the stored bytes**, never by
re-serializing a parsed object (section 11 explains why).

### 5.2 What the body contains

Always:

| Field | Meaning |
|-------|---------|
| `type`, `schema` | entity type and the schema version the body was written under |
| `lid` | lineage this version belongs to |
| `author` | `uid` of the lineage owner |
| `prev` | list of `vid`, the previous versions in this lineage.  Empty for the first.  Two entries is an explicit merge |
| `from` | list of `vid`, citations to other lineages' versions this was forked or adapted from |
| content | all internal attributes, parts, pinned dependency `vid`s, `bid`s |

Not in the body, on purpose:

- **Timestamps.**  Version ordering comes from `prev`.  Wall clocks differ between devices.  A timestamp in the hash would
  make finalizing the same draft twice produce two IDs.
- **Slug**, **external attributes**, and **local mutable IDs of anything**.
- **Reader-specific resolution** (canonical ingredient, aisle, nutrition override).

Author is in the body because provenance is part of what a shared recipe *is*.  Consequence: two users who independently
create bit-identical content get different `vid`s.  Recipes should not silently collapse across authors.  Ingredient
duplication across authors is the job of reconciliation (section 8), not of hashing.

### 5.3 Canonical form

The same body must hash identically in Python and JavaScript.  Rules (to be backed by shared test vectors, section 12):

- JSON Canonicalization Scheme (RFC 8785): sorted keys, no insignificant whitespace, UTF-8.
- **No binary floating point in hashed bodies.**  Quantities, nutrition values and temperatures are integers or normalized
  decimal strings (no trailing zeros, no exponent).  Durations are integer seconds.  The schema defines the exact types.  This
  is the likeliest place for the two implementations to diverge, so it is fixed up front.
- Text is Unicode NFC with `\n` line endings.
- Unset optional fields are omitted.  Defaults are never materialized into the body.
- Unordered collections (tags, node set, edge set) are sorted by a defined key.  Ordered ones (step text paragraphs) keep order.
- Nodes are sorted by `pkey`.  Two graphs that are isomorphic but use different `pkey`s hash differently.  This is accepted:
  graph canonical labeling is not worth it, and `pkey` stability is more valuable than hash coincidence.

### 5.4 Lineage

A lineage has exactly one owner, its `author`.  Only the owner appends versions.  Anyone else who wants to change it
**forks**: new lineage, `from` = the version they started from.  Forking never alters the original.

A receiver checks: every version claiming `lid` L must have the same `author` as the first version it saw for L.  A
conflicting claim is treated as an unrelated object ("lineage claim conflict") and not merged into L.  The backend
enforces this at publish and, in addition, that the authenticated account owns the author `uid` (an account may own several,
`id-auth.md` 6.3).

Heads: `heads(L)` = versions in L that no other version lists in `prev`.  Normally one.  More than one means the owner
finalized from the same base on two devices (divergence).  This is allowed, shown to the owner, and resolved by finalizing a
merge version with both heads in `prev`.  The system never auto-merges content.

### 5.5 Draft, working copy and finalize

A lineage has at most one **working copy** (the draft), owned by the owner.  It has a `base` (the version it grew from, or
none) and floats on its references.

Finalizing is a snapshot, like `git commit`: the working copy continues to exist after it.  This differs from the initial
design (13.1).  Mutable ID is not "replaced"; it becomes the lineage ID and persists.

```
finalize(L):
  W = working copy of L
  1. Collect W's floating dependencies, each a lid M.
  2. Build a plan, in dependency order (post-order over the type hierarchy of 4.2, so it terminates):
       - M has no working copy and a head            -> pin head
       - M is someone else's lineage                  -> pin the version in my catalog (or the newest I hold)
       - M has a working copy that differs from head  -> finalize M first (or pin its head, by user choice; Q9)
       - M never finalized                            -> finalize M first
       - M unresolved (missing ingredient)            -> FAIL, naming the reference
  3. Show the plan to the user (a dry run is always available).  It lists every lineage that will gain a version.
  4. For each lineage in the plan: body = W with refs replaced by pinned vids, prev = [base], lid, author.
     Canonicalize and hash.  If the hash equals the base's vid, do nothing (no empty versions).
  5. Store the new version.  Set W.base = new vid.
```

Properties:

- Finalizing is **idempotent**: same working copy and same pins give the same `vid`, so a retry after a failed sync or a
  second device doing the same thing cannot create a duplicate.
- **No reference rewriting cascade.**  Other drafts referenced this one by `lid`, which has not changed.  External attributes
  target `lid` by default.  Finalized objects were already pinned.  The "copy and finalize" alternative of the initial design is
  not needed (13.1).
- Finalizing a draft does not make anything visible to anyone else (5.7).

### 5.6 Part keys across versions

A working copy tracks the set of `pkey`s ever used in its lineage, including deleted ones, so keys are never reused.  Keys are
random rather than sequential so two forks of a lineage, or two devices editing one draft, cannot mint colliding keys that
mean different things.  When a fork is adapted back, parts that share a `pkey` with the original are *not* assumed to
be the same part unless the lineage is the same.  Part identity is `(lid, pkey)`, not `pkey` alone.

### 5.7 Replicate vs publish

The initial design makes finalizing implicit on sync.  That makes backup freeze drafts (review 2.2).  Replace with three
distinct operations:

| Operation | What moves | Visibility | Mutable? |
|-----------|-----------|------------|----------|
| **Replicate** | working copies and class P data, owner to own account on the backend | owner only (any of their devices) | yes |
| **Finalize** | creates a version locally | local | no |
| **Publish** | uploads a version and its dependency closure, marks it visible to existing share grants | grantees | no |

Finalized versions are also replicated to the owner's account for backup, owner-visible only, until published.  Backup
therefore never requires freezing a draft, and sharing never exposes one.

Working copies replicate as whole documents keyed by `lid`.  Concurrent edits to one working copy on two devices keep the
later HLC-stamped write and save the other as a **conflict copy**: a new lineage owned by the same user, `from` = nothing, named
"<title> (conflict from <device>)".  The user reconciles manually.  Merging graph drafts item by item is deliberately out of
scope.

## 6. Principals and collaborative collections (class P)

- A principal keeps its ID forever.  Display name, avatar and handle are mutable fields on the record.
- A user account that is deleted becomes a tombstoned principal: the `uid` stays valid so that `author` fields in existing
  versions still resolve (to "deleted user"), and personal fields are cleared.  Versions are never rewritten.
- Every item in a collaborative collection has its own `eid`, which is how two writers merge without positional
  confusion.  Removing an item writes a tombstone `eid`.  The merge algorithm itself (union by `eid`, last-writer-wins per item
  with a hybrid logical clock, tombstones win over older writes) belongs to the sync design.  This document only requires that
  every such type uses `eid` items and tombstones, which closes review 2.1.
- Writers are identified by `(uid, device ID)`.  A device ID is a principal ID minted by the device and **registered** with the backend when an
  invite is redeemed and, by default, approved by the issuer (`id-auth.md` 5.1, 6.2).
- Collection items that refer to content hold a **pin** (`vid`), plus the `lid` for grouping.  A shopping list built from a
  recipe holds the version it was built from.

## 7. References

### 7.1 Dependency vs citation

- **Dependency**: needed to interpret the object (ingredients, equipment, recipes in a menu, blobs).  Always `vid`.  Must
  resolve to a stored version to finalize, publish or share.  The closure of an object's dependencies is what a share must carry.
- **Citation**: `prev`, `from`, and a dish's `recipe_lineage` hint.  May dangle (the cited version might never have been
  published or might be unavailable to this reader).  The UI shows "derived from <unavailable>" and works anyway.

### 7.2 Pinned, floating, resolved

- Finalized objects pin by `vid`.  Pins are never silently updated.  A menu keeps meaning the recipes it was built with.
- Drafts float by `lid`.
- Catalog items and shopping list items pin a `vid`.  An optional per-item **follow** flag asks to be told when the lineage gets a newer
  version.  The pin moves only when the user accepts.
- "Update to latest" is an explicit operation.  On a finalized object it means: edit a working copy so refs point at newer
  versions, and finalize, giving a successor in the same lineage.

### 7.3 External attributes

An external attribute (tag, rating, note, link, ranking) is a class P record: `id`, `owner` (the writing user), `targets`,
`kind`, `value`, stamps, tombstone.  Rules:

- **Owned by the writer.**  Never part of a shared object, never travels with a share or an adoption.  Visibility is owner-only
  unless the owner explicitly shares attributes.  ("Sharing a recipe never leaks your ratings", from the prototype.)
- Each target is one of: `lid` (the work, follows revisions: "I love this recipe"), `vid` (this version: "this version is
  under-salted"), or a part, `(lid, pkey)` or `(vid, pkey)`.  The writer picks.  Default for ratings, tags and notes is `lid`.
- Display for a version V gathers attributes targeting V, V's lineage, and V's parts, written by the viewing user.
- Attributes do **not** follow reconciliation equivalence (section 8) by default.  A tag on A's "white flour" is not
  automatically on B's.  Equivalence changes derived data only (shopping merge, nutrition source, search).  See Q5.
- Tags: a tag's identity is its normalized string.  A tag hierarchy ("sourdough is-a bread") is a set of owner-written external
  statements about tag strings, not a new entity type.  This resolves a conflict in the initial design (13.5).

## 8. Reconciliation (equivalence)

Goal: different ingredient (or equipment) versions that mean the same thing should be treated as one for shopping lists,
nutrition and search, without changing either object.

### 8.1 Equivalence key

An **equivalence profile** (named and versioned, e.g. `ingredient/1`) selects a subset of body fields, normalizes them
(case, Unicode, singular/plural rules, punctuation), and hashes the result into an **ekey**.

An ekey never includes: author, `lid`, `prev`, `from`, quantities, nutrition values, images, description text or timestamps.
It includes the normalized name and whichever classification fields the profile names.  Per review 2.4, nutrition is read from
the canonical instance, so nutrition differences must not prevent a match.

Exact ekey match auto-maps.  Fuzzy matches ("all-purpose" vs "white flour") are **proposals** (rules, LLM) that a human accepts.
This is the prototype's `doctor` experience, kept.

### 8.2 The join table

Scope is a **user** (v1, Q4).  Rows: `(scope, member_vid, canonical_vid, method, profile, decided_at)` with `method` in
`{self, ekey, manual}`.

- The table is flat.  Every `vid` the scope can see has a row, a canonical maps to itself.  `resolve(v) = table[v]`, one lookup.
- Changing the canonical from C to C' rewrites rows with `canonical = C`.
- `manual` rows are never overwritten by `ekey` re-runs.
- The canonical is a real version.  If its owner revises it, the table does not move automatically (see below).

### 8.3 Equivalence and lineage (Theseus case)

Lineage is the unit people think in, versions are the unit the table stores.  When a new version V2 of lineage L appears where
V1 was mapped:

- if `ekey(V2) == ekey(V1)` under the profile in the row, V2 **inherits** the mapping of V1;
- if not (the owner renamed "white flour" to "cake flour"), V2 gets a `self` row and is flagged "drifted: review".

This stops a rename from silently dragging recipes into the wrong shopping line, and stops a typo fix from detaching a good mapping.

### 8.4 What recipes see

A recipe pins ingredient versions it was written with.  Consumers resolve through the table for anything computed across
recipes.  Therefore **an ingredient correction never forces recipes to be re-finalized**: fix the canonical, and every recipe
that resolves to it is corrected.

## 9. Slugs

A slug is a human handle: `<type>:<name>`, e.g. `ingredient:white-flour`.  It is a **binding**, not an identity.

- A slug binds in a namespace to a **lineage**, not a version.  Resolving a slug gives the lineage's head (or the pin for an
  adopted item).
- Namespaces: the reader's own (own lineages first, then adopted), then qualified `@<handle>/<type>:<name>` for others.
  Handles are mutable convenience, so qualified slugs are never stored in objects.
- Uniqueness is per namespace, not global.  This replaces "unique across all known instances", which cannot be enforced
  offline with sharing.  Two standalone PWAs both minting `ingredient:white-flour` is not a conflict.
- Collision on adoption: the adopter keeps their own binding, and the adopted lineage gets a suffixed alias chosen by the adopter
  (`white-flour-2`), or is only reachable qualified.  Rebinding is a local action.
- The author's suggested slug lives in the envelope, so the text authoring format and importers have a name to propose.  It is
  not hashed, so renaming a slug never makes a version.
- A slug must be supplied before finalizing (kept from the initial design).  It is only required to exist locally.
- Text-form references (`ingredient:white-flour`) are resolved to `lid` while authoring and pinned to `vid` at finalize.
  An unresolved slug is the prototype's `+slug` and blocks finalize, not saving.

## 10. Sharing, adoption, forking, correction

### 10.1 Share

A share grant selects lineages by selector: a lineage, a folder, a catalog, or "just the ingredients (or equipment)
reachable from X".  A share of a recipe necessarily includes its **dependency closure** (the ingredient and equipment versions it
pins), because pins must resolve.  Citations are not included.

A grant is made to a **contact** (`id-auth.md` 7.2) and is *offered*: it takes effect for the grantee's views when the grantee
accepts, unless the grantor is a contact the grantee marked trusted (`id-auth.md` 7.5).  Public grants (`*`) are never pushed.
A grant makes *published* versions visible.  Whether new versions of a shared lineage are visible automatically is a per-lineage
toggle, default off (Q3).

### 10.2 Adopt

Adoption writes a pin (and optional follow) into the adopter's catalog and **replicates the version bytes and closure** into
the adopter's account.  Reason: all shared items are immutable, so the copy is cheap (the backend stores by `vid` once) and
it makes adoption survive revocation.  Adopting never creates a new lineage or version.  The adopter holds the *same* `vid`
under the *same* `lid`.

### 10.3 Fork

Editing an adopted recipe creates a new lineage owned by the editor, with `from` = the version adapted.  Credit stays visible
through `from`.  The original is unaffected.  Pulling in the original author's later revision is a fork-and-merge: the fork's
next version lists the adapted-from version in `from`.  Different lineages are never merged automatically.

### 10.4 Corrections, retraction, unsharing

- There is no edit-in-place and no backend-side editing.  A fix is a new version in the lineage.  Followers are told.  Others see
  the lineage has a newer head when they look.
- An **advisory** is an owner-written class P record about one of their versions: `superseded(by)`, `retracted`, `unsafe`
  (allergen, undercooked temperature).  It does not alter the version.  Clients show it wherever the version is shown or cooked.
  Holders (adopters, shopping lists, dishes) receive it.
- **Unshare**: revoking a grant stops new visibility.  Anything already adopted stays adopted.  This is a documented property, not
  a bug: immutable content cannot be taken back.  Advisories are the safety channel.
- Legal takedown of content is out of scope for v1.

### 10.5 Dishes

A dish pins the exact recipe/menu `vid` that was cooked and carries the recipe's `lid` as a citation.  "All dishes from this
recipe" is a query by `lid` (indexed), so it stays complete across revisions.  "Dishes made from this exact version" is a query
by `vid`.  When the recipe version is unavailable, the dish remains valid.

## 11. Schema evolution and hash stability

- **Stored canonical bytes are never rewritten**, so `vid` never changes when the schema does.
- Readers **upcast** old bodies to the current schema in memory (the schema-evolution roadmap item defines how).  Re-serializing an
  upcast body does not reproduce the `vid`, so integrity checks and export use stored bytes.
- Changing the canonical form itself (section 5.3), the hash algorithm, or the body envelope defines a new `schema` generation.  A
  version created under the new rules is a new version.  Old and new may be related by `prev` if the owner re-finalizes, otherwise
  they stay separate and the owner chooses.  We never claim an old object "is" a new hash.
- `sha256:` is a tag.  A second algorithm would be a second prefix.  IDs under different prefixes never compare equal.

## 12. Verification obligations

These are testable and belong in the first backend's test suite.

- **Golden vectors**: a checked-in set of bodies, their canonical bytes and `vid`s.  Both the Python and JS implementations must
  reproduce them (review 4.1).  Include Unicode, decimals, empty collections, sort order, and numbers.
- **Finalize idempotence**: finalize twice gives one version; same content on two devices gives one `vid`.
- **Round trip**: JSONL import then export reproduces stored bytes.  sqlite storage reproduces stored bytes.
- **Pin stability**: finalizing a dependency does not change any existing version.
- **Closure**: publish or share of an object includes every dependency, nothing more.
- **Reconciliation**: join table stays flat, canonical maps to itself, drift rule, manual beats auto.
- **Lineage rules**: foreign-author claim rejected, divergent heads allowed, merge version resolves them.
- **Import idempotence** (Q12): importing the same source twice yields the same lineage and no new version when content is equal.

Storage sketch (to be made real in the schema item): `lineage(lid, type, owner, head set, slug)`, `version(vid, lid, body bytes)`,
`draft(lid, doc, base, hlc)`, `equiv(scope, member, canonical, method, profile)`, `slug(namespace, name, lid)`, plus class P
tables with `eid` and tombstones.

## 13. Changes to `initial-design.org`

1. **Identity / Data model, finalizing.**  Replace "finalizing replaces the local mutable ID with a finalized content hash, with a cascade"
   by: the mutable ID becomes the lineage ID and persists; finalizing is a snapshot that creates a pinned `vid`.  The "finalize or
   copy-and-finalize" cascade becomes the dependency-ordered plan of 5.5.  No rewriting of references is required.
2. **Implicit finalization on sync** is removed (replicate vs publish, 5.7).
3. **"Mutable identity is only meaningful locally"** becomes meaningful within the owner's account (several devices), because drafts replicate.
4. **Slug uniqueness** is per namespace and binds to a lineage (section 9).
5. **Tags**: "tags do not need IDs" and "tags are also entities that may have tags" conflict.  Resolved in 7.3.
6. **Reconciliation** table keys, scope and the approximate-hash exclusions (section 8).
7. **Sharing** gains: dependency closure, adoption replicates bytes, unshare does not retract, advisories (section 10).
8. **Ownership of external attributes** is stated (7.3).  Closes review 2.6, first bullet.
9. Review 2.3 (hash vs in-place `version` bump) is closed by rule 1: no in-place edits exist.

## 14. Decisions to ratify

Recommendation is marked **R**.

**Q1. Lineage ID.**  R: a random UUID that is the draft's mutable ID, retained.  Alternative: lineage = hash of the first
version.  That needs no minting authority, but publishing a later version would require publishing the chain, and a squashed
history would change the ID.

**Q2. Author in the hash.**  R: yes.  Cost: no cross-author recipe dedup, which reconciliation and import detection handle.

**Q3. Publish.**  R: explicit per version, with a per-lineage "auto-publish new versions to existing grants" toggle, default off.
Reason: so a half-considered revision doesn't reach followers.

**Q4. Reconciliation scope.**  R: per user in v1.  A household sharing one kitchen would want a kitchen-level table.  Leave the
`scope` column general so a `kitchen` scope can be added.  *Taken up in `kitchens.md` 8.2: kitchen-bound computations resolve through the
kitchen's scope first and the user's second.*

**Q5. External attributes and equivalence.**  R: attributes follow `lid`/`vid`/part, not equivalence.  Alternative: attributes
on an ingredient also apply to its equivalents.

**Q6. Signatures.**  R: defer.  Reserve a signature slot in the envelope.  The backend authenticates the author at publish.
Without signatures, the identity of an author in a published version is only as trustworthy as the backend that hosted it, which is
acceptable for a household-scale system.  Federation is out of scope.  The key material a signature scheme would anchor to is
collected meanwhile: a device public key at enrollment and a key fingerprint at in-person contact exchange (`id-auth.md` 5.4, 7.4).

**Q7. Shared ownership of a lineage.**  R: not in v1.  A household recipe has one owner, and others fork.  Revisit if household
editing proves common.  A kitchen principal as `author` would be the extension.

**Q8. Tag hierarchy as owner-written statements** (7.3).  R: yes.

**Q9. Finalize with a dirty dependency.**  R: plan lists it and defaults to "finalize its current working copy", with a per-item
"pin its last head instead".  Never silent.

**Q10. SHA-256 + RFC 8785.**  R: yes, see section 3.

**Q11. No floats in hashed bodies** (5.3).  R: yes.  This constrains the schema item.

**Q12. Import idempotence.**  R: import derives the lineage ID deterministically, `UUIDv5(importing uid, source type + source key)`,
so re-import of the same source item is a new version or nothing, never a duplicate.  Same recipe from a different user is a
different lineage.

**Q13. Conflict copies for concurrently edited drafts** (5.7) rather than item-level graph merge.  R: yes.

**Q14. Adoption replicates bytes** (10.2) so unsharing cannot reach into adopters' kitchens.  R: yes.
