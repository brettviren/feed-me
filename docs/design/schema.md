# feed-me schema (informal)

Status: **DRAFT for ratification.**  Section 14 lists decisions to confirm.  Section 13 lists what this changes in the
other documents.

This is the field-level description of every entity.  It is deliberately informal.  The next roadmap item turns it into
JSON Schema, SQL tables and a text-format grammar, with tests.  Where this document says "the schema item", that
is where the exact detail is fixed.

Inputs: `initial-design.org`, `design/identity.md` (ratified), `redo-design-review.md`, and the prototype's
`steps.py`, catalog JSON and `docs/design.md`.

## 1. Conventions

- Field names are `snake_case`.  Type names are lowercase singular: `recipe`, `ingredient`.
- `?` after a type means optional.  Optional fields are omitted when unset, never `null` and never a materialized default
  (identity 5.3).  `[T]` is a list.  `{K: V}` is a map.
- **Hashed bodies** (class C versions) obey the canonical-form rules of identity 5.3: no binary floats, NFC text, sorted
  unordered collections.  **Class P records** are not hashed and use the same value types, but their timestamps and stamps may
  be ordinary strings.
- **Closed vs open.**  Bodies are closed: unknown fields are a validation error at finalize.  Readers of older or newer
  schema generations ignore fields they don't know, but never rewrite them (identity 11).

### 1.1 Value types

| Type | Form | Notes |
|------|------|-------|
| `dec` | string `-?(0\|[1-9]\d*)(\.\d*[1-9])?` | decimal, normalized (no trailing zeros, no exponent, no `-0`).  Used for quantities, densities, nutrition, temperatures |
| `int` | JSON integer | counts, loads, scores.  Safe-integer range |
| `dur` | `int` | seconds |
| `text` | string | NFC, `\n` line endings, no trailing whitespace on lines |
| `word` | string `[a-z0-9][a-z0-9_-]*` | tags, unit names, enum members |
| `ts` | string | UTC `YYYY-MM-DDThh:mm:ssZ`.  Only for facts a person reports ("cooked at"), never for finalize time |
| `bid` | `sha256:<hex>` | media blob |
| `ref<T>` | string | a dependency on a `T` entity.  UUID form (`lid`) in drafts, `sha256:` form (`vid`) in versions (identity 7.2).  See 1.2 |
| `pin` | `{lid, vid?}` | class P reference to content.  `vid` absent means "follow my own head" and is only valid for the owner's own lineages |
| `uid` | UUID | a user |
| `qty` | `{v: dec, u: word}` | quantity and unit (1.3) |

### 1.2 Unresolved references (drafts only)

A draft may hold, in place of a `ref<T>`, an **unresolved reference** `{"unresolved": "<text>", "hint": "<slug>?"}`: the
words an importer or author used ("all-purpose flour") that no entity yet satisfies.  A draft with these can be saved,
replicated, listed in a "For Review" catalog and edited.  **Finalize refuses it** (identity 9, last bullet).

### 1.3 Units and quantities

A unit is one of three kinds, and the kind decides how it converts to mass:

| Kind | Examples | To grams |
|------|----------|----------|
| mass | `g kg oz lb` | fixed factor |
| volume | `ml l tsp tbsp cup fl_oz pint quart` | needs the ingredient's `density`, or an entry in its `grams_per` |
| count | `each clove can pinch slice block bag inch` | needs the ingredient's `grams_per[unit]`.  `each` is just the default count unit |

The fixed conversion factors for mass and volume units ship with the code in a units table (one file, shared by Python and JS,
with golden vectors).  They are **not** in any entity, so correcting a factor never changes a version.  Count units are
open-ended words.  Only an ingredient says what they weigh.  `portion` is a count unit reserved for produced food and has no
mass.

Metric vs US is a display and input preference (user setting), not a storage property.  Quantities are stored in the unit the
author wrote.  No automatic normalization, so an imported "2 cups" stays "2 cups" and the hash is stable.

## 2. Common fields

### 2.1 Version bodies (class C)

Every version body has (identity 5.2):

| Field | Type | Notes |
|-------|------|-------|
| `type` | word | `ingredient equipment recipe menu dish meal` |
| `schema` | int | generation of this schema (starts at 1) |
| `lid`, `author` | | as identity.md |
| `prev` | [vid] | |
| `from` | [vid] | |

and the **descriptive block**, common to every class C type and to every node inside a graph:

| Field | Type | Notes |
|-------|------|-------|
| `name` | text? | short label used in lists and matching ("Aloo gobi", "white flour", "chopped onion"). Required on ingredient, equipment, recipe, menu.  Optional on graph nodes |
| `title` | text? | longer display heading when `name` is not enough |
| `description` | text? | prose |
| `media` | [media]? | see 2.2 |
| `links` | [link]? | see 2.2 |
| `tags` | [word]? | internal tags, sorted set |

### 2.2 media, link, credit

```
media  := {bid, mime: text, alt?: text, caption?: text}
link   := {url: text, title?: text, kind?: word}     kind in: source, wikipedia, video, other
credit := {name: text, role: word, url?: text}       role in: person, source, llm, adapted_from
```

Render rule from the design: an object with no media gets a type-default placeholder.  Placeholders are code, not data.

An LLM-produced recipe has `author` = the requester's `uid` and a `credit` with `role: llm` and `name` the model.  Both are
attributed, as the design asks.

## 3. Graph model (shared by recipe, menu and dish/meal)

A graph body has **`foods`** (food nodes), **`steps`** (step nodes) and the edges, which live on steps.

```
step.in   : [pkey]     food nodes this step consumes   (food -> step)
step.out  : [pkey]     food nodes this step produces   (step -> food)
```

Edges have no type and no attributes, as in the design.  Putting them on the step guarantees bipartiteness (an edge can only
join a step and a food).  Storage (SQL) keeps an edge table.  Lists are sorted by `pkey`.

### 3.1 Structural rules (checked by code, not by JSON Schema)

1. `pkey`s are unique within the body, and every `in`/`out` names an existing node.
2. The graph is acyclic.
3. **Each food node has at most one producer and at most one consumer.**  (Clarifies "zero or one step node" in the design.)
4. A food with no producer is an **initial** food (ingredient).  A food with no consumer is a **final** food (product).  A
   recipe has at least one step, and at least one final food.
5. An initial food is either ingredient-bound (`ingredient` and `qty`) or `virtual`.  A produced food has no `ingredient` field.
6. Every `akey` is defined once, and every `holds` entry is legal (3.4).
7. A recipe is one weakly connected graph.  A menu's members are joined by its stitching steps, or the menu has one member.

Checks 1 to 7 are the validator's second level (section 12).

### 3.2 Food node

```
food := descriptive block +
  pkey:        key
  seq?:        int          display order among foods; ties by pkey
  ingredient?: ref<ingredient>      initial foods that are an ingredient
  qty?:        qty          amount.  Required for ingredient-bound; optional elsewhere (a yield, in portions, on final foods)
  virtual?:    true         foodless node (3.3); no ingredient, no qty
  holds?:      [akey]       equipment allocations retained by this food (3.4)
  max_hold?:   dur          longest a consumer may wait after production.  Absent = unlimited
  nutrition?:  {nutrient: dec}   per 100 g override for an ingredient-bound node.  Absent = use the canonical ingredient
```

- A produced food may be anonymous.  Display name falls back to the producing step's name (`makes`).  The text format
  creates these automatically.
- `max_hold` absent means **unlimited**.  Other values are real constraints for the scheduler.
- No nutrition on produced foods.  It is derived by summing the initial ingredients, per final product (section 11).
- `nutrition` partial maps are allowed.  An absent nutrient is **unknown**, never zero.

### 3.3 Virtual foods

A virtual food is the output of a step that produces no edible thing (preheat oven, line pan, open cans), so that downstream
steps can depend on it.  It has a `name` and normally a `holds`.  It never has `ingredient` or `qty`.  Virtual foods do not enter
nutrition or shopping.  The one-consumer rule applies as for any food (partition step for several consumers, 3.5).

### 3.4 Step node and equipment allocation

```
step := descriptive block +
  pkey:       key
  seq?:       int
  text?:      text           the instructions (the main content; description is meta)
  in, out:    [pkey]
  duration:   dur            total, including active
  active?:    dur            hands-on time at the start of the step.  <= duration.  Absent = 0 (fully passive)
  cooks?:     int            cooks needed during `active`.  Default 1 (ignored if active is absent)
  equipment?: [alloc]        allocations acquired by this step (below)
  loads?:     {akey: int}    capacity this step's food puts on a held allocation
  auto?:      true           structural step synthesized by tooling (partition/join); presentation may elide it
  scaling?:   {active?: dec, passive?: dec, load?: dec}   scaling exponents (3.6)

alloc := {akey: key, equipment: ref<equipment>, count?: int, load?: int, state?: {word: dec|word}}
```

**Active fraction.**  The initial design stores an "active fraction".  This schema stores `active` as a duration instead and treats the
fraction `active / duration` as derived.  Reason: a fraction in a hashed body needs a rational canonical form, and "6 min active"
is how people and the prototype write it.  See Q2.

**Allocation semantics.**  This resolves review 2.5.

- An `alloc` in `equipment` is acquired at the **start** of the step and held at least for the step's duration.
- `count` (default 1) is how many interchangeable units of that equipment kind are taken ("two sheet pans").  Several pans are
  `count: 2` of the pan kind.
- `load` (default 1) is how much of one unit's **capacity** the allocation's food occupies.  A preheated oven (capacity 2) takes
  `load: 0` at preheat.  Two pans going in is `loads: {<akey of oven>: 2}` on the "place in oven" step.  A load never comes
  from a pan count automatically.  The author or importer says it.
- `state` values are matched against the equipment's declared `states` (3.7).  Typical: `{temp_c: "200"}`.
- Equipment with no declared capacity is **unconstrained** (knife, board): it still appears in the step for display and
  shopping, but never limits the schedule.
- A step with no `equipment` and no inherited allocations needs only cooks.

**Retention.**  A food's `holds` lists `akey`s that ride on it.  A `holds` entry is legal when the **producing** step either
acquires that `akey` in its `equipment` or has an input food that `holds` it.  An allocation is held from the start of the step that
acquires it until the end of the last step on its carry chain.  A consuming step keeps every allocation held by its input
foods for its duration.  It passes one on only by putting the `akey` in an output food's `holds`.  Not passed means released at
the end of that step.

```
preheat            equipment: [{akey: A, equipment: oven, load: 0, state: {temp_c: "200"}}]   out: [hot_oven(virtual, holds [A])]
line pan, make pie equipment: [{akey: P, equipment: pie-pan}]                                 out: [pie (holds [P])]
bake pie           in: [pie, hot_oven]   loads: {A: 1}   out: [baked_pie (holds [P])]     # A not passed: oven released after
cut and serve      in: [baked_pie]                        # P not passed: pan released after
```

**Compatibility of allocations** (the scheduler's rule, declared by data):  two allocations of one equipment kind may overlap in time
if their loads fit the unit's capacity and every declared state key is within the kind's tolerance.  Different recipes of a menu
that each preheat the oven therefore can share it.  The solver implements the rule.  The schema only supplies capacity, load, state and
tolerance.

### 3.5 Partition

A food with several consumers is expressed with a **partition step** (`auto: true`, `duration: 0`) that consumes it and
produces several foods.  A join is an ordinary step.  The text format and importer insert partition steps and hide them
(`auto`), as review 2.5 asked.  Quantities of the outputs are optional.

### 3.6 Scaling

Scaling a recipe (portions multiplier) is a parameter of the thing that uses the recipe: a menu member, a shopping list source or
a cook session.  It is never a derived edit of the recipe.  The recipe supplies how time responds: `scaling.active` and
`scaling.passive` are exponents `e` so that time at scale `s` is `time * s^e`.  Defaults are `0.4` for active and `0` for passive,
the prototype's values.  A step may override (chopping `"1"`, roasting `"0"`).  `scaling.load` is the same for the **load** a step puts on an allocation
(`loads`, else the allocation's `load`): the load at scale `s` is `ceil(load * s^e)`, default `e = 1` (twice the recipe, twice the trays) and `"0"` for something that
does not multiply (a pot on a burner).  What a larger load does to the schedule is the solver's, not the schema's: it fits the kitchen's units one by one, in parallel
in a big oven or in series in a small one (`derived-plans.md` 3.3).

### 3.7 Equipment states

See 5.2.  An equipment kind declares `states: [{key, unit, tolerance?}]`.  An allocation `state` may only use declared keys.

## 4. Ingredient

```
ingredient := version header + descriptive block +
  aisle:      word            from the aisle vocabulary (4.1)
  animal?:    word            none, honey, dairy, egg, fish, shellfish, poultry, pork, beef, lamb  (diet spectrum)
  allergens?: [word]          milk egg fish shellfish tree_nut peanut wheat gluten soy sesame
  staple?:    true            normally on hand; shopping lists ask rather than list it
  density?:   dec             g per ml
  grams_per?: {word: dec}     grams in one of a unit: {each: "110", clove: "3", cup: "160"}   overrides density for that unit
  nutrition?: {nutrient: dec} per 100 g.  Absent keys = unknown
```

- An ingredient is a **kind**.  Amounts belong to food nodes and supply items.
- Nutrition is always per 100 g.  A volume or count amount is converted to grams first (1.3).  An ingredient with no way to get
  grams for a used unit contributes **unknown** nutrition, and the nutrition view reports coverage (section 11).
- Nutrients are a closed, versioned list: `kcal protein carb fat satfat fiber sugar sodium chol calcium iron potassium vitc vita`,
  with fixed units (kcal, g, g, g, g, g, g, mg, mg, mg, mg, mg, mg, µg).  The prototype's 14.  Extending the list is a schema
  change.  Units are not stored per value.
- `animal` and `allergens` are **declared** per ingredient.  Recipe-level diet and allergen sets are derived (union / max), never stored.
- Equivalence: the profile `ingredient/1` hashes normalized `name` and `animal` only (identity 8.1).  `aisle`, nutrition,
  density, media, description are excluded.

### 4.1 Aisle vocabulary

`produce bakery meat seafood dairy refrigerated frozen grains canned baking condiments international spices snacks beverages other equipment staples`
(the prototype's list).  This is a classification of the ingredient.  A **store** orders the vocabulary, and an ingredient
never says where in a given store it sits.

## 5. Equipment

```
equipment := version header + descriptive block +
  capacity?:  int             loads one unit can hold at once.  Absent = unconstrained (3.4)
  states?:    [{key: word, unit: word, tolerance?: dec}]    e.g. {temp_c, C, "10"}
  volume?:    qty             informational (bowl size)
  aisle?:     word            default `equipment`
```

How many units a kitchen has is a **kitchen** property (6.2), not the kind's.  This differs from the prototype, which put `count`
on the catalog entry and let users override it.

An oven is one kind with `capacity: 2`.  A cooktop with four independent burners is either one kind with `capacity: 4` or a kind
`burner` with count 4 in the kitchen.  Both work.  The first makes "burner 3" inexpressible, which is intended.

## 6. Recipe, menu, dish, meal

### 6.1 Recipe

```
recipe := version header + descriptive block +
  notes?:     text            author's notes (not the step text)
  course?:    [word]          breakfast snack appetizer soup salad side main dessert drink
  origin?:    {cultures?: [word], region?: text}
  difficulty?: int            1..5, the author's estimate (user ratings are external)
  credits?:   [credit]
  foods, steps                the graph (section 3)
```

- **Yield** is the `qty` of the final food node(s): `{v: "4", u: "portion"}`.  There is no separate `portions` field.
- Time to prepare, total calories, shopping list, diet and allergen sets are derived.  Nothing derived is stored in a body.
- Cultural and style tags are plain `tags`.  `course` and `origin` are fields because constraint search uses them heavily.
- A **batch** (prepared ahead and stored) has no entity.  It is a recipe or menu whose graph ends in a "store" step that acquires
  the storage equipment (holding it on the stored product) and a product with `max_hold` set to its shelf life.  Tag `batch` marks
  the intent.  See Q5.

### 6.2 Menu

```
menu := version header + descriptive block + notes?, course?, credits? as recipe +
  members:    [{mkey: key, recipe: ref<recipe>, scale?: dec}]
  foods, steps                new nodes only (stitching steps, new products)
```

- A menu does not copy member graphs.  It pins them by `vid`, so the member recipe's own identity is retained (design).
- A step or food in the menu may refer to a member's node as `"<mkey>.<pkey>"` in `in`/`out`.  Only a member's **final** foods may
  be consumed by a menu step.  The member's nodes are otherwise read-only.  Consuming a member's final food **turns it into an ingredient of
  the menu graph**, as the design says.
- The same recipe may appear twice (two pies), with two `mkey`s.
- `scale` is the menu author's intended portions multiplier (default `"1"`).  A runtime scale lives on the cook session.
- Menu-level products not consumed by a menu step are the menu's final foods (what is served).

### 6.3 Dish and meal

A dish is the realization of a recipe, a meal of a menu.  Same shape, different `type`.

```
dish/meal := version header + descriptive block +
  of:         ref<recipe|menu>      exact version cooked (dependency)
  of_lid:     lid                   citation, so "all dishes from this recipe" works when the version is unavailable
  prepare:    {                     the real "prepare" step
    began?:    ts
    duration?: dur                  total
    cooks?:    [uid | text]         people (users, or free-text guests)
    scale?:    dec                  portions multiplier used, default "1"
    notes?:    text
    media?:    [media]
    accuracy?: int                  1..5  how well the recipe graph matched what happened
    difficulty?: int                1..5
    actuals?:  [{step: pkey|"mkey.pkey", began: ts, ended: ts}]     from the cook session
  }
  product:    {name?, qty?, media?, notes?, enjoyment?: int}        the dish node, a food
```

- A dish or meal has no `foods`/`steps`.  Together with `of`, it **is** the graph extended by the prepare step, without copying it.
- Substitutions and changes made while cooking are recorded in `prepare.notes` (v1).  Structured substitutions are deferred.
- Ratings given **later** ("better the next day") are external attributes (identity 7.3).  The fields here are what the cook recorded when
  finalizing the session.

## 7. Class P records

Common fields on every record: `id` (UUID), `type`, `owner` (`uid`), `created` (ts), `stamp` (opaque, totally ordered
string from the sync layer, used by the merge), `deleted?` (tombstone).  Items in a collection additionally have
`eid` and the same `stamp` and `deleted?` per item (identity 6).

```
user      := id=uid, handle: text, display_name?: text, avatar?: bid, units?: metric|us, locale?: text, retired?: true

kitchen   := name, members: [{uid, role: word, until?: ts}],          role in: owner, cook, guest; `until`: the membership ends then (kitchens.md 7)
             cooks?: int                                              concurrent active cooks. Default: count of owner/cook members, min 1
             equipment: [item{eid, equipment: pin, count?: int, capacity?: int, note?}]
             supply:    [item{eid, ingredient: pin, qty: qty, where?: eid, acquired?: ts, note?}]     where = an equipment item (fridge)

catalog   := name, items: [item{eid, kind: folder|entry, parent?: eid, name?: text, target?: pin, follow?: true}]
             # folders are items with a parent pointer, so moves merge as a field write.  An entry's target is a recipe, menu, dish or meal.
             # `target.vid` absent: floats on the owner's own lineage.  Present: a pin (adopted items always have it).

store     := name, address?: text, aisles: [word], labels?: {word: text}      ordered front to back; unlisted aisles last

shopping_list := name, kitchen?: id, store?: id, sources: [item{eid, target: pin, scale?: dec}],
             items: [item{eid, ingredient: pin, qty: qty, from?: [eid], manual?: true, note?: text, checked?: {by: uid, at: ts}}],
             applied_at?: ts
             # items are derived from sources minus kitchen supply and then edited.  Two shoppers tick check state per item.
             # `kitchen` absent: not tied to a kitchen, no supply is subtracted, visible to the owner only (kitchens.md 5)

session   := of: pin, kitchen: id, scale?: dec, state: planned|active|finished|abandoned, participants?: [uid],
             plan?: [{step: pkey|"mkey.pkey", start: dur, duration: dur}],        solved timeline snapshot; replanning replaces it
             events: [item{eid, step, kind: start|wait|done|skip, at: ts, by: uid, until?: ts, note?: text}],   append-only: merges as a union
             #   `wait`: the hands-on part of `step` ended at `at`; it waits until `until` (required for `wait`, forbidden on the others), pwa.md 13.4
             notes?: [item{eid, text, media?: [media], at: ts, by: uid}]
             result?: pin                                             the dish/meal made at finish

share_grant := grantor (= owner), grantee: uid | "*", selector, follow_new?: true, accepted?: ts, revoked?: ts
               # grantee is a contact; offered = no `accepted`; active = `accepted` and no `revoked` (id-auth 7.5)
               selector := {lineage: lid} | {folder: eid} | {catalog: id} | {kinds_of: selector, types: [ingredient|equipment]}
publication := vid, lid, at: ts, withdrawn?: ts                            owner marks a version visible to grants (identity 5.7)

attribute := targets: [target], kind: tag|rating|note|link|cover|tag_rel|barcode, value (by kind), visibility?: private|shared
             target := {lid|vid: ..., pkey?: key} | {tag: word}
             tag:     value = word
             rating:  value = {dim: ease|enjoyment|taste|repeat, score: int 1..5}
             note:    value = {text, media?: [media]}
             link:    value = link
             cover:   value = media           a user photo replacing a placeholder
             tag_rel: value = {isa: word}     target {tag: X}: "X is-a Y"
             barcode: value = text            the code as scanned (printable ASCII, 4 to 64, no spaces); targets an ingredient or equipment lineage; pwa.md 14.4

advisory  := target: vid, kind: superseded|retracted|unsafe, by?: vid (successor), reason: text

equiv     := scope: id, member: vid, canonical: vid, method: self|ekey|manual, profile: word, decided: ts       (identity 8.2)
slug      := namespace: id, name: text (`type:name`), lid, alias_of?: ...                                       (identity 9)
```

Accounts, devices, invites and contacts (`id-auth.md` 6.1, 7, 11.3).  `account`, `device`, `invite`, `approval` and `notice` are
**backend-only**: they are never replicated to a device as data, never exported and never in a bundle.  Only `contact` is the user's own
data and replicates with them.

```
account   := id=primary uid, uids: [uid], capabilities: {word: bool|int}, quota?: {word: int}, registered: ts      the backend's record of a user
             # capabilities: publish, llm, invite_user, public_share.  `user` (above) stays the profile; `account` is authentication and policy
device    := id (minted by the device), account: uid, label, scope: full|cook|view, kitchen?: id (required for cook), cred_hash, key?: text (public key), created,
             last_seen, expires?: ts, state: pending|active|revoked
invite    := id, purpose: device|introduction|kitchen|register, issuer?: uid (absent: the admin), account?: uid (the account a device invite adds to),
             code_hash (an HMAC under a secret kept outside the database), kind: typed|long, scope?, selector?, kitchen?: id, role?: owner|cook|guest,
             until?: ts, handle?: text (the issuer's handle, which a typed code is redeemed with; for `register`, the handle proposed), created, expires,
             state: open|used|cancelled
approval  := id, subject: device|contact|kitchen|step_up, requester (a device ID, or a uid), issuer: uid ('' is the admin), check: text (four digits both
             screens can show), state: pending|approved|denied|used, data: object, created, decided?: ts
notice    := id, to: uid, kind: word (device-added, device-approved, device-revoked, invite-minted, invite-redeemed, contact-formed,
             grant-offered, grant-accepted, grant-revoked, member-added, member-removed, access-ended, advisory, ...), subject?: id, at: ts, read?: ts
contact   := owner (= this side's uid), other: uid, handle: text, display_name?: text, petname?: text, how: code|scan, verified?: true,
             trusted?: true, formed: ts, removed?: ts                         one record per side; conveys no access (id-auth 7.2)
```

Invite and credential hashes never leave the backend.  The JSON Schema and SQL do not carry these types yet; they arrive with the
protocol implementation item (id-auth.md 12).  Not designed here (backend-only bookkeeping, schema in the protocol item): LLM
request queue, sync cursors.  Each needs only a principal ID.

Sharing attributes with another user (`visibility: shared`) is in the schema but its access rule is part of the sharing/protocol
design.  Default is private.

## 8. Envelope and wire forms

A version travels as:

```
{ "kind": "version",
  "id":   "sha256:...",                        vid; must equal hash of the body
  "env":  {"slug": "recipe:aloo-gobi", "finalized_at": "...", "device": "...", "sig": null},
  "body": { ... }}
```

A draft (working copy) as `{"kind": "draft", "lid", "base"?, "body": {...with lid-form refs...}}` and a class P record as
`{"kind": "record", ...fields...}`.  Blobs are `{"kind": "blob", "bid", "mime", "data": <base64>}` in JSONL, files in a directory
export.  JSONL has one object per line and is order-independent except that a version's dependencies should precede it.

**Validation never trusts `id`.**  Validators recompute the hash from `body`.

## 9. The three schema forms

| Form | Describes | Authoritative for |
|------|-----------|-------------------|
| JSON Schema | version bodies, drafts, class P records, JSONL line envelopes | shape, types, enumerations |
| SQL (sqlite) | storage and indexes | **nothing** beyond storage.  See below |
| Text format | human authoring and LLM output of drafts | nothing.  It is a lossless view of a draft |

**SQL**: a version is stored as one row holding the **canonical body bytes** plus `vid`, `lid`, `type`, `author`.  Everything else
is a derived index rebuilt from the bytes: tags, ingredient and equipment usage, edges, text search, nutrition cache.  Rebuilding
the indexes from bytes must always work, and the round-trip test compares bytes.  Class P records are ordinary relational rows
(items with `eid` and tombstones).

**Text format** (grammar fixed in the schema item).  Requirements, so the schema doesn't block them:

1. One entity per file section.  Indentation or line-prefix structure.  Comfortable in Emacs/org and in an LLM's output.
2. Foods are inferred.  A step lists `in` as ingredient slugs and quantities or as the name of an earlier step's product.  Intermediate
   foods are anonymous unless named.  Partition steps are inserted automatically when a food is used twice.  Virtual foods
   are written as "needs: hot oven" style, built from allocation.
3. Durations as `6m`, `1h30m`, with `(2m active)`.  Allocations as `oven@200C`, `pan x2`, `oven load 2`.
4. `pkey` and `akey` are **hidden** in normal use and written as trailing `^<key>` markers only when the document is a draft being
   edited, so edits preserve part identity (identity 5.6).  A new part without a marker gets a fresh key.
5. `+slug` introduces a new ingredient that does not exist yet.  `?text` is an unresolved reference (1.2).
6. It must round-trip: `text -> JSON -> text` is stable, and `JSON -> text -> JSON` is lossless for any valid draft.

## 10. Validation levels

| Level | Checks | Where |
|-------|--------|-------|
| 1 shape | types, enums, closed fields, value forms (1.1) | JSON Schema |
| 2 structure | graph rules (3.1), allocation chains (3.4), unique keys, menu member references, `active <= duration`, unit/ingredient consistency | Python and JS validator code, golden vectors in common |
| 3 finalize | no unresolved references, every dependency resolves and is the right type, slug present, author is the owner of `lid`, `prev` heads consistent | finalize |
| 4 publish | dependency closure present, author authenticated | backend |

Drafts must pass levels 1 and 2 except the explicit unresolved references allowed by 1.2, and may violate rules marked "draft allowed":
a draft graph may be incomplete (no final food yet, disconnected parts).  Level 2 therefore has a **draft profile** (unique keys,
types, no cycles) and a **final profile** (all of 3.1).

## 11. Derived data (never stored in bodies)

Computed by shared logic with golden vectors (review 4.1):

- Per-final-food nutrition per portion: sum of ingredient `qty` converted to grams times nutrition per 100 g (canonical
  ingredient, node override if present), divided by the product's `qty`.  Output includes **coverage** (grams with known
  nutrition / total grams, and which nutrients are unknown).  Unknown never counts as zero.  Selection passes unknown (prototype).
- Shopping quantities per canonical ingredient, merged across recipes in a common unit when convertible, else listed per unit.
- Diet level, allergen set: max / union over initial ingredients.
- Timeline, equipment claims, critical path, efficiency: solver.
- Total and active time, cook count.
- Search text index, ingredient usage index.

Yield and cooking losses (oil left in the pan, water lost) are **deferred**.  Allowed extension: an optional `retained` fraction on
a step's ingredient inputs.  Not in v1 (Q8).

## 12. Examples to build

The schema item should include, with passing and failing variants:

- the pie example of the design (preheat, pan retained, bake, serve) with the oven shared by two recipes,
- a prototype recipe (aloo gobi) written as the graph,
- an ingredient with count units and incomplete nutrition,
- a menu of two recipes with a stitching step and the same recipe used twice,
- a dish with actuals, a shopping list with two checkers, a catalog with a moved folder.

Failing: cycle, food with two consumers, `holds` that was never acquired, `active > duration`, float in a body, unknown field,
unresolved reference at finalize, duplicate `pkey`, mismatched `vid`.

## 13. Changes to other documents

1. **`initial-design.org`, step node.**  "Active fraction" becomes `active` duration (Q2).  Edges stored on steps.
2. **Retention** gets the precise `holds` and `loads` model of 3.4, which supersedes the prototype's inferred claims.
3. **Batch** is not an entity (Q5).
4. **Kitchen supplies counts.**  Equipment kinds carry `capacity` only (5).
5. **`identity.md`**: no changes required.  The schema uses `pkey` for nodes, `akey`/`eid`/`mkey` as additional local keys, and `pin`
   for class P references.  It adds one concrete rule to identity 4.1: **part addressing in menus** `"mkey.pkey"`.
6. **`redo-design-review.md`** items closed by this document: 2.5 (allocations, load, partition, multiplicity), 2.4 (nutrition
   source), 3.1 (count units, coverage), 3.2 (scaling, plan vs actual via session `events` and dish `actuals`).  Open: time windows,
   cook availability and multi-day horizon are not in the schema (Q9).

## 14. Decisions to ratify

**R** marks my recommendation.

**Q1. Edges on steps (`in`/`out`) rather than a top-level edge list.**  R: yes.  Bipartite by construction.

**Q2. `active` stored as a duration, the fraction derived.**  R: yes.  The alternative is a decimal fraction, which hashes
less naturally and loses the prototype's numbers.

**Q3. Allocation model of 3.4**: `equipment` acquires, `holds` carries, `loads` sets capacity per step, `count` is units, `load` is
share of capacity, and retention is by explicit food `holds`.  R: yes.  It replaces inferred claims entirely.

**Q4. Nutrition only on ingredients, per 100 g, 14 fixed nutrients, absent means unknown, with an optional per-node override.**  R: yes.

**Q5. A batch is not an entity.**  R: it is a recipe/menu with a storage step and tag `batch`.  Alternative: an optional `batch` attribute
`{storage, span}`.

**Q6. Menus pin recipes and refer to member nodes as `mkey.pkey`**, no copying.  R: yes.

**Q7. Dishes are `of` + `prepare` + `product`, not a copied graph.**  Ratings the cook gave at the time are internal and optional, later ones external.  R: yes.

**Q8. Defer yield and cooking-loss modeling.**  R: yes.

**Q9. Defer time windows and cook availability.**  R: yes.  They are properties of a kitchen and a plan, not a recipe.  Kitchen `cooks`
is a plain integer in v1.

**Q10. Scaling as exponents on steps (defaults 0.4 and 0), the scale itself on the user of the recipe.**  R: yes.

**Q11. Unit factors for mass and volume live in a shared units table, not in entities.  Count units are open words.**  R: yes.

**Q12. SQL authoritative store is the canonical body bytes, with all indexes derived.**  R: yes.

**Q13. Unresolved references allowed in drafts, forbidden at finalize** (1.2).  R: yes.

**Q14. Controlled vocabularies (aisles, animal, allergens, courses, nutrients, units) are closed lists in the schema**, extended by schema evolution.  R: yes.
Alternative: open words with a recommended list.  Closed makes constraint search and the stores reliable.

## 15. Resolved during implementation

Writing the JSON Schema, SQL and text format (`src/feed_me/schema/`) forced these details.  None changes a ratified decision;
they make something exact that this document left loose.  The files are authoritative where they differ from the prose above.

1. **Empty collections are omitted.**  An optional list or map, if it would be empty, must be absent (`minItems: 1`, `minProperties: 1`).
   Without this, `tags: []` and no `tags` are two hashes for one meaning.  `prev` is the exception: required, and `[]` for a first version.
2. **`kind` is reserved for the JSONL line discriminator** (`version draft record blob`).  So an attribute's own kind is `attr`
   and an advisory's is `advice` (in 7 they were both `kind`).  Items inside collections (catalog entries, session events) keep `kind`.
3. **Relation rows** (`publication`, `equiv`, `slug`) have `type`, `owner`, `stamp`, optional `deleted` and their natural key, and no
   `id` or `created`.  `slug` has no `alias_of`.  Kitchen `members` are items with an `eid`, like every other collection.
4. **Timestamps** are UTC to the second, `YYYY-MM-DDThh:mm:ssZ`.  UUIDs are lowercase, version 4 or 5 (import lineages are v5).
5. **Equipment state units** are lowercase words (`temp_c`, unit `c`), since `unit` is a `word`.
6. **`in` and `out` are optional** on a step (a preheat has no inputs).  `seq` is an integer at least 1.
7. **Canonical text** (NFC, no carriage returns, no trailing whitespace on a line, no final newline) is a level 2 check, not a
   JSON Schema pattern, because regular expressions cannot say NFC.  Floats and `null` are level 2 as well when they are in the wrong
   slot for JSON Schema to see.
8. **Unordered collections must be sorted in a finalized body** (level 2: "not sorted"); `canon.normalize` does it.  Drafts need not be.
9. **Draft and final share one body schema.**  `final.json` requires `prev`; `draft.json` forbids it and redefines the dynamic anchor
   `ref` (JSON Schema `$dynamicRef`) so dependencies may be lineage IDs or unresolved references.
10. **Patterns are strict about the end of input.**  ECMA `$` means end of input; Python's `$` also matches before a final newline.  The
    Python validator rewrites `$` to `(?![\s\S])` when it loads the schemas, so the files keep the portable form and `"5\n"` is rejected.
11. **SQL**: class P principals are `record` (one JSON `doc` of the non-collection fields) plus `item` rows per collection item;
    advisories and the three relation types have their own typed tables; `attribute_target` is a derived index.  Typed tables for
    the rest can be added when a query needs them.  Triggers enforce the lineage rule (type and author fixed, versions immutable).
12. **Text format**: foods are named by handle; unnamed ingredient-bound foods and unnamed produced foods are written with an `_n`
    handle; allocation labels (`#a1`) exist only in the text; menus refer to member nodes as `label.pkey` with the raw key.
    Food names must be unique within a graph to be written as text.  Full specification: `schema/text/format.md`.
13. **Generations** (docs/design/evolution.md): the schema files live under `schema/g1/`, and the SQL baseline is `schema/sql/baseline.sql` with later layouts in
    `schema/sql/migrations/`.  A class P principal record may carry `schema` (omitted means 1); `record.type` in sqlite is not constrained.
14. **Generation 1 was amended again** for `docs/design/kitchens.md` and `id-auth.md`, as it was for catalog slugs: `kitchen.members[].until`, `shopping_list.kitchen`,
    `session.participants` and the session state `planned`, `share_grant.accepted`, and the record type `contact`.  Every addition is optional, so no existing
    record becomes invalid and no version ID changes.  The frozen corpus is untouched.
15. **Backend-only state is not in the layouts.**  `account`, `device`, `invite`, `approval`, `notice` and the rate-limit, scan and usage tables live in
    `schema/sql/auth.sql`, which is idempotent and runs every time a store opens.  They are never exported, so they have no JSON Schema and no generation.
16. **Generation 1 was amended a third time** for `docs/design/pwa.md` (ratified as P13 and P18): the attribute kind `barcode` and the session event kind `wait` with its
    `until`.  Both are additive: no existing record becomes invalid and no version ID changes.  The frozen corpus is untouched.
17. **A grant's state is derived**, not stored: offered (no `accepted`), active (`accepted`, no `revoked`), revoked.  A grantee declining records `revoked`.
