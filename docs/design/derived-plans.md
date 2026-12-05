# feed-me derived plans: the timeline solver and the shopping list

Status: **RATIFIED with two changes, and implemented** (Python `plan.py`, `planning.py`, `shopping.py`, `shoplist.py`, `feed-me plan`, `feed-me list`; JavaScript `core/plan.js`, `core/shopping.js`, `store/planning.js`, `store/shoplist.js`; vectors `plan.json`, `list.json`, `prepare.json`).  The changes: each unit of equipment has its own capacity (a big oven that holds three sheets and a small one that holds one are both considered, and everything in one oven shares its temperature), and a load scales with the recipe and the kitchen's capacity decides whether it is carried in parallel, spread over several units, or done in series (3.3, rule 4; schema `scaling.load`).  What was a draft is kept below as written, with those two points changed.  This is the specification the roadmap asks for before either algorithm is written twice (Python in the backend and
JavaScript in the PWA).  It fixes the inputs, the exact algorithms and their tie rules, the diagnostics, the arithmetic, and the golden vectors that
tie the two implementations together.  Companion documents: `schema.md` (3.4 allocations, 3.6 scaling, 7 records, 11 derived data), `kitchens.md` (5, 8),
`pwa.md` (13), `initial-design.org` (timeline, shopping list).  Section 7 lists the decisions (ratified); section 8 what is not decided.

A prototype of both algorithms was written while this was drafted, to find the mistakes a paper design has: random instances (800 of them, with shared
ovens, burners, several cooks and chains of held equipment) were scheduled and checked by an independent validator.  It found three defects (two
allocations of one step counting the same free capacity twice; a step asking for more cooks than the kitchen has; a deadlock where one held oven waits
for a step that itself needs the oven) and all three are handled below.  The numbers in the worked examples are the prototype's.

## 1. What this settles

| | |
|---|---|
| **Timeline** | for a recipe or a menu, at a scale, against a kitchen's cooks and equipment: when each step starts, which unit of equipment it uses, how long the whole takes, how busy the cooks are, and what is wrong (missing equipment, too few cooks, a food that waits too long) |
| **Shopping list** | for a set of recipes and menus at scales, against a kitchen's supply and a store's aisles: what to buy, in what unit, grouped by aisle, and how a list is refreshed, edited and applied back to the supply |

Out of scope here: the screens (`pwa.md` 13), the records' storage and merge (`kitchens.md`), nutrition (`schema.md` 11), substitutions, optimal
(rather than good) schedules, calendars and time zones.

## 2. Principles

1. **Two layers, one of them pure.**  *Prepare* reads the store (a recipe's graph, a kitchen, equivalences, scales) and turns it into a **problem**: plain
   JSON with every reference resolved.  *Solve* (and *derive*) is a pure function of a problem: no store, no clock, no randomness, no I/O.  Golden vectors are
   problems and their exact answers, so they carry no fodder dependency and any language can replay them.
2. **Exact arithmetic.**  Times are integer seconds.  Quantities are exact rationals (Python `Fraction`; JavaScript a pair of `BigInt`) and decimals
   in and out are strings.  The only floating point is the scaling exponent (3.3), and its result is rounded to whole seconds before anything else sees it.
3. **Deterministic.**  Every choice has a tie rule that ends in the input order, so the same problem gives the same answer in both languages, byte for
   byte, and the answer can be a golden vector.
4. **A plan is always produced.**  What cannot be satisfied is *relaxed* and reported as a diagnostic (3.7); the person decides.  The solver never refuses.
5. **Derived, never stored.**  Only `session.plan` (`[{step, start, duration}]`, already in the schema) and the shopping list's items are stored.  Unit
   assignments, metrics and diagnostics are recomputed.
6. **Heuristic, honestly.**  The scheduler is a good list scheduler, not an optimizer.  It is exact where the problem is easy (with enough cooks and
   equipment the total time is the critical path) and says so in a checked property (3.9); where resources are scarce it is a sensible answer, not the best.

## 3. The timeline

### 3.1 The pipeline

```
recipe or menu version  ┐
scale, cooks, kitchen   ├─ prepare (store) ─►  problem (JSON) ── solve (pure) ─►  result (JSON) ── present (UI)
equivalences            ┘                                              ▲
                                                          golden vectors live here
```

### 3.2 The problem

All durations are integer seconds, already scaled (3.3).  Every id is a string, unique in the problem.

```
problem := {
  cooks:   int >= 1                       people who can do hands-on work at once
  kinds:   { kind: {units: [ {capacity: int >= 1 | null} ], tolerance: {state-key: dec}} }
  tasks:   [ {id, step?: id, name?, duration, active?, cooks?, after: [id], auto?: true, pin?: int} ]
  allocs:  [ {id, kind, count?: int, load?: int, state?: {key: dec}, chain: [id], loads?: {id: int | [int]},
              held?: true, load_now?: int | [int]} ]
  holds:   [ {food, producer: id, consumer: id, max: int} ]
  style?:  "just-in-time" | "asap"        default just-in-time
  now?:    0
}
```

- **Task.**  One step of a recipe, or of a menu, or of a menu member.  `duration` includes `active`, the hands-on part, which is the **first** `active`
  seconds (`schema.md` 3.4).  `cooks` is how many people the hands-on part needs (default 1 if `active > 0`, else 0).  `after` lists the tasks whose output
  it consumes: it may start only when all of them have ended.  `auto` marks a structural partition step (duration 0, no cooks, no equipment); it is
  scheduled like any task but left out of the plan.  `step` names the plan step a task belongs to when a step has been split into rounds (3.3); it defaults to `id`.
  `pin` is used when replanning (3.8).
- **Kind.**  An equipment kind the kitchen has, with **each unit listed on its own**: a "big oven" that holds three sheets and a "small oven" that holds one are
  `units: [{capacity: 3}, {capacity: 1}]`, in the order they are preferred (largest first, then the kitchen's order).  A unit's `capacity` is how many loads
  it holds at once, or `null`: **unconstrained** (a knife, a board).  A kind that is not listed is unconstrained too (and reported, 3.3).  Everything on one unit
  shares its state: three sheets in the big oven see one temperature.  `tolerance` says how far apart two values of a state key (an oven's `temp_c`) may be
  while sharing a unit; an unlisted key must match exactly.
- **Alloc.**  One equipment allocation of a recipe (`akey`), with the steps it is held through.  `chain` is those steps in order: the step that acquires
  it, then each step that keeps it because it consumes a food that holds it (`schema.md` 3.4 *Retention*), up to the last.  The allocation is held **from the
  start of `chain[0]` to the end of the last step**, including the waits between steps.  Its load on its unit is `loads[task]` while that step runs
  (a step's `loads`), else `load` (default 1); between two chain steps it keeps the load of the one that last started.  `count` units are taken (default 1).
  A step's load is one number, carried by each of the `count` units, or a list with one number for each unit taken (a chain that fills the big oven and
  puts one more sheet in the small one is `[3, 1]`).  `state` is matched against the other allocations on the same unit.  `held`/`load_now` are for replanning.
- **Hold.**  A food's `max_hold`: its `consumer` must start no later than `max` seconds after its `producer` ends.  (Initial foods have none.)

### 3.3 Preparing: from a body to a problem

Prepare is the only part that touches the store.  Its rules:

1. **Tasks.**  A recipe's steps become tasks with the step's `pkey`.  A menu's own steps keep their `pkey`; each member recipe's steps become tasks named
   `"<mkey>.<pkey>"`.  A step `after` the producer of each food in its `in`; a menu step that consumes `"<mkey>.<pkey>"` is `after` the member step that
   makes that food.  A recipe's initial foods have no producer (ingredients are on the shelf).  Task order is the input order for every tie: menu members by
   `mkey`, then steps by `seq` and `pkey`.
2. **Scale.**  The scale of a member is `menu member.scale × plan scale` (each default 1).  A step's active time becomes `round(active × s^ea)` and its
   passive time (`duration − active`) `round(passive × s^ep)`, with the step's `scaling.active`/`scaling.passive` or the defaults `ea = 0.4`, `ep = 0`
   (`schema.md` 3.6); the duration is their sum.  Rounding is to the nearest second, halves up.  The power uses the platform's double precision
   `pow`; the vectors avoid arguments whose result lies within `1e-6` of a half second, which is where two correct libraries could differ.
   A step's **load** scales too: the load it puts on an allocation (`loads`, else `load`) becomes `ceil(load × s^el)`, with `el` the step's `scaling.load`
   (default 1; `0` for a thing that does not multiply, such as a pot on a burner).  Counts are not scaled.  What a larger load means for the kitchen is rule 4, below.
3. **Chains.**  For an allocation acquired by step `S`: if `S` has an output food whose `holds` contains the `akey`, the next chain step is that food's
   consumer (through a partition step if there is one), and so on; the chain ends at a step none of whose outputs hold the `akey`, or at a food nobody
   consumes.  A step may be in several chains.  An allocation of a member recipe is named `"<mkey>.<akey>"`.
4. **Kinds and capacity.**  An allocation's equipment version is resolved to its canonical version through the kitchen's equivalences first, then the person's
   (`kitchens.md` 8.2).  The kitchen's equipment items are resolved the same way.  Each item contributes `count` **units of its own capacity** (the item's
   `capacity`, else the version's, else unconstrained); the units of a kind are listed largest capacity first, ties in the kitchen's item order, unconstrained
   last.  `tolerance` comes from the version's declared `states`.  An allocation whose kind no item of the kitchen resolves to is **missing**: it is left out of
   `kinds`, so it does not limit anything, and prepare reports `missing-equipment` (3.7) so the person can substitute, do it by hand or ignore it.
   **Capacity planning.**  For each allocation of a kind with limited capacity, at each step `x` of its chain the allocation puts `S(x) = count × load(x)` loads
   on the kitchen (the scaled `load(x)` of rule 2; a step with no `loads` entry puts the allocation's `load`), and `S*` is the largest.  Prepare then decides, from
   capacities alone:
   - **Units held** `n`: the larger of `count` and the fewest units, taken in the kind's order, whose capacities add up to `S*`; at most the units there are.
   - **Rounds** of a step: `r(x) = ceil(S(x) ÷ C)`, where `C` is the sum of the capacities of the `n` units (at least 1).  If the load fits, the step is done once;
     if not, **the step is done in series**, `r(x)` times, each time with the full duration and hands-on time.  The step becomes `r` tasks `x`, `x~2`, … each
     `after` the one before; the first has the step's predecessors, whatever followed the step now follows the last; they all carry `step: x`, so the plan shows
     one step whose duration is the whole.  All chains through the step use its largest `r`.
   - **Shares**: a round's loads are spread over the `n` units one load at a time, each to the unit with the most room left (ties: the first), so the big oven is
     filled before the small one, and a load of two on two big ovens goes one to each.
   So a recipe that needs one sheet on a kitchen with a three-sheet oven bakes once; doubled, it still bakes once (two sheets in the one oven); on a kitchen
   whose only oven holds one sheet, doubled, it bakes twice in series; with both ovens, four sheets go three and one at once.  It is the kitchen's actual
   capacity that decides, and the plan says when it had to serialize (`in-series`, 3.7).
5. **Cooks.**  The plan's `cooks`, else the kitchen's `cooks`, else the number of its owners and cooks (at least 1).
6. **Holds.**  Each food with `max_hold` that has a producer and a consumer; the consumer is the first round of the consuming step, the producer the last round of the producing one.
7. **Style.**  `just-in-time` unless the person asks for `asap`.

The prepare step is tested against the fodder (it builds the same problem both ways); the golden vectors begin after it.

### 3.4 Solving

**Validation first** (all clipping is reported): a task needing more cooks than `cooks` is clipped to `cooks` (`too-many-cooks`); an allocation asking for more units
than the kind has is clipped to the units there are; a unit-share above the unit's capacity cannot be placed there, and an allocation whose shares cannot be placed on any
units at all is a `deadlock` at the end (below).

**Forward pass.**  A *parallel schedule generation* in time order:

```
t = now;  unscheduled = all tasks
loop until unscheduled is empty:
    repeat:
        release every allocation whose last chain step has ended by t
        ready = unscheduled tasks whose every `after` task has ended by t, sorted by priority
        for x in ready, in order:
            if x can start at t:  start x at t;  remove it;  go back to "repeat"      # one start at a time, then re-evaluate
    until nothing started
    if unscheduled is empty: stop
    t = the earliest of: the end of a running task, the end of a hands-on window, after t     # nothing else changes the resources
    if there is no such time: deadlock (3.7)
```

*Priority* (the **bottom level**): the longest chain of durations from the task to the end of the graph, own duration included, largest first; ties by input order.
This is the classical rule that starts the long chains first.

*x can start at t* if **both** hold:

1. **Cooks.**  For every instant of `[t, t + active)` the cooks already committed plus `x`'s do not exceed `cooks`.  (Committed hands-on windows of tasks
   started earlier all begin at or before `t`, so only their ends matter.)
2. **Equipment**, for each allocation `a` whose chain contains `x`, taken **one after the other** (so two allocations never count the same free capacity twice):
   - if `x` is `a.chain[0]`: the allocation takes `count` distinct units of `a.kind`.  Its **peak shares** are, per unit taken, the largest load any step of the
     chain puts on it (a scalar load is the same share for every unit; the shares are taken largest first).  For each share in turn the unit chosen is the first
     (lowest index, so the preferred kind order) whose capacity is at least the peak share, on which the loads currently held plus `x`'s share do not exceed the
     capacity, **and** whose current holders are state-compatible with `a.state` (below);
   - otherwise (`x` is later in the chain): the allocation is already held; where `x`'s share on a unit is larger than its current share, the other holds on that
     unit plus the new share must still fit.  (A step that needs more room than there is waits, holding what it has.)
   A unit with `capacity: null`, and a kind that is not in `kinds`, always pass: such an allocation is given unit 0 and never limits anything.

*Compatible states* (a pair of allocations on one unit, which is what makes everything in one oven see one temperature): for every key present in both, `|a − b| ≤ tolerance[key]` (exact decimals; a key without a tolerance
must be equal).  A key present in only one imposes nothing.  Allocations with load 0 still count, so a preheated oven keeps its temperature.

Starting `x` records `start`, adds its hands-on window to the cooks, and applies each allocation's acquisition or new load.  The pass ends with every task
placed (or a deadlock), and `M₁`, the makespan.

**Justification (the default style, `just-in-time`).**  Run the same algorithm on the **time-reversed** problem and flip it back.  The reversed problem has
every `after` edge reversed, every chain reversed, each task's hands-on window at the *end* of its duration (`[duration − active, duration)`), the same
loads, and the priority "latest forward end first" (ties: latest forward start first, then input order).  Its schedule `r(x)` gives
`start(x) = M₂ − r(x) − duration(x)` with `M₂ = max(r + duration) ≤ M₁`.  The effect is that every task is as late as the resources allow without
lengthening the whole, so a short dish is cooked just before the long one is ready and a food with a `max_hold` is fresh when it is eaten.  The reversed
pass is not guaranteed to be no longer than the forward one (that is a theorem of the simple scheduling problem, not of this one with held equipment), so the
result keeps the forward schedule whenever the reversed one fails or is longer; in the 400 random problems it was never longer.  `asap` keeps the forward pass.

**Unit assignments** are those of the pass that produced the answer.

### 3.5 The result

```
result := {
  plan:        [ {step: id, start: int, duration: int} ]       no `auto` tasks; the rounds of a step in series are one entry (the first round's start to
                                                                the last round's end); sorted by (start, input order); this is session.plan
  starts:      { task id: int }                                 every task, rounds and automatic steps included, in input order
  makespan:    int                                              seconds from the first start to the last end
  critical_path: int                                            the longest chain of durations: the least time with unlimited cooks and equipment
  units:       { alloc id: [unit index] }                       for the Gantt view; unconstrained kinds get [0]
  cook_seconds: int                                             sum over tasks of  active × cooks
  span:        int                                              last hands-on end minus first hands-on start
  efficiency:  int                                              permille: cook_seconds × 1000 ÷ (cooks × span), rounded half up; 0 when span is 0
  diagnostics: [ {code, ...} ]                                  3.7, sorted by code, then by the first id
}
```

### 3.6 Ready-by and start-at

The solver works in **seconds from the start**; it knows no clock.  *Start now* or *start at T*: the plan's absolute times are `T + start`.  *Ready by R*:
the first start is `R − makespan` (the plan is shifted, not re-solved: with `just-in-time` it is already right-aligned).  Time zones and calendars are the
presenter's.

### 3.7 Diagnostics

| code | when | data |
|---|---|---|
| `missing-equipment` | prepare: no kitchen item resolves to the allocation's kind | `alloc`, `equipment` (version), `name` |
| `too-many-cooks` | a task needs more cooks than there are | `task`, `needs`, `have` |
| `in-series` | a step's load did not fit the kitchen's units at once, so it is done in series (prepare) | `step`, `rounds`, `kind`, `load`, `capacity` |
| `hold-exceeded` | a consumer starts more than `max` after its producer ends | `food`, `producer`, `consumer`, `max`, `waited` |
| `deadlock` | some tasks could never start (a held unit waits for a step that needs it, or a share fits no unit) | `tasks`, `kinds` |

On a **deadlock** the solver relaxes: it makes the kinds of the stuck tasks' allocations unconstrained and solves again, so a plan exists, and reports
`deadlock` naming what it relaxed.  `hold-exceeded` is only reported: v1 does not search for a better schedule beyond justification (Q2).  Missing supply is
not a timeline diagnostic; the plan page derives a list (4) and shows its difference.

### 3.8 Replanning from now

*I'm behind* replans the unfinished part.  Prepare builds a problem for the tasks not yet **done**, at `now = 0`: a task that is running gets `pin: 0`, its
`duration` and `active` become what remains, and it is started at 0 without asking the resources; an allocation already held (its chain started, not ended)
gets `held: true` and `load_now`, and is taken at 0.  A replan uses `asap` (justification would move pinned tasks).  Tasks already done are dropped and
their successors lose the `after` edge.

### 3.9 Properties (checked on every vector and on random problems)

1. **Valid.**  Every `after` is respected; at no instant do hands-on windows exceed `cooks`; on every unit, loads never exceed `capacity` and any two
   allocations present together are state-compatible; every allocation is held continuously over its chain.
2. **Deterministic.**  The same problem gives the same result, and the two implementations give equal results.
3. **Bounded.**  `makespan ≥ critical_path`; with `cooks` ≥ the number of tasks and no capacity limits, `makespan = critical_path`.
4. **Justification never lengthens.**  `just-in-time.makespan ≤ asap.makespan`.
5. **Scale 1 is the identity** of scaling; a task with no active time never uses a cook.

### 3.10 Worked examples (the prototype's answers)

**A. Two pies, one cook, one oven that holds two** (`capacity 2`, `temp` tolerance 10).  Pie *a*: prep 10 min (hands-on), bake 30 min at 200.  Pie *b*: prep 5 min,
bake 15 min at 205.  Serve 2 min.

| style | a.prep | b.prep | a.bake | b.bake | serve | makespan |
|---|---|---|---|---|---|---|
| `asap` | 0 | 600 | 600 | 900 | 2400 | 2520 |
| `just-in-time` | 0 | 1200 | 600 | 1500 | 2400 | 2520 |

The ovens share (loads 1 + 1 ≤ 2, states 200 and 205 within 10).  Both finish at 2400; with `just-in-time` the smaller pie goes in at 1500 so it comes out when
the other does.

**B. Preheat.**  `preheat` (15 min, 1 min hands-on; allocation of the oven at load 0 and `temp_c 200`, held through `bake`), `dough` (15 min hands-on), `bake`
(40 min passive, `loads {oven: 1}`), `cool` 20 min, `serve` 5 min; one cook.  Start 0 / 60 / 960 / 3360 / 4560, makespan 4860 in both styles: the cook
preheats (one minute), makes the dough, and the bake starts when both are ready; the oven is held from 0 to 3360.

**C. A food that must not wait.**  A roast (60 min, passive) and a soup (10 min hands-on, `max_hold` 10 min) for one `serve`.  `asap` starts both at 0 and the
soup waits 50 minutes (`hold-exceeded`, `waited 3000`); `just-in-time` starts the soup at 3000 and serves it at 3600 with no waiting.  Same makespan, 3900.

**D. A tray bake at two scales in three kitchens.**  The recipe: `prep` (10 min hands-on), then `bake` (30 min passive) with one sheet in an oven held from a 15-min preheat at
200 °C.  The kitchen has a *big oven* (3 sheets) and a *small oven* (1 sheet), one cook.

| scale | ovens the kitchen has | what prepare plans | bake |
|---|---|---|---|
| 1 | big and small | 1 sheet: `n = 1` unit (the big one), 1 round | once |
| 2 | big and small | 2 sheets: `n = 1` (3 ≥ 2), 1 round, shares `[2]` | once, two sheets in the big oven |
| 2 | small only | 2 sheets, capacity 1: `n = 1`, `r = 2` | **twice in series**, 60 min, `in-series` reported |
| 4 | big and small | 4 sheets: `n = 2` (3 + 1 ≥ 4), 1 round, shares `[3, 1]` | once, both ovens preheated and filled together |
| 4 | big only | 4 sheets, capacity 3: `n = 1`, `r = 2` | twice: three sheets, then one |

Both ovens in the fourth row are held (preheated) from the start and carry one temperature each; a recipe at 200 °C and another at 205 °C could share the big oven but not
mix with one at 250 °C, which would wait for it or use the small one.

## 4. The shopping list

### 4.1 The pipeline

```
sources (recipes, menus, scales)  ┐
kitchen supply, equivalences      ├─ prepare (store) ─► demands, supply, aisles ── derive (pure) ─► items ──► the record
store aisles                      ┘
```

### 4.2 Demands and supply

```
demand := {ingredient: key, name, aisle, staple?, density?: dec, grams_per?: {unit: dec}, qty: {v: dec, u: unit}, source: eid}
supply := {ingredient: key, qty: {v, u}}
aisles := [word]                         the store's order, front to back
```

`key` is the **canonical** ingredient: its version resolved through the kitchen's equivalences, then the person's (so "all-purpose flour" in one recipe and
"white flour" in another are one line); `name`, `aisle`, `staple`, `density` and `grams_per` are the canonical version's.  Prepare expands each source:
a recipe's **initial ingredient foods** (those with `ingredient` and `qty`; virtual foods have neither) times the source's `scale`; a menu's members' foods times
`member.scale × source.scale`, plus the menu's own initial foods.  A source that cannot be read (held by a newer generation, not on this device) is **skipped
and listed** with a reason (`evolution.md` 13.6): never silently omitted.  Without a kitchen there is no supply.

### 4.3 Quantities

All arithmetic is on exact rationals.  The unit table (`units.json`) gives each mass and volume unit as a factor of `g` and `ml`.

**Convert `v` of unit `u` to unit `w`** for one ingredient:

1. `u = w`: `v`.
2. both mass, or both volume: `v × factor(u) ÷ factor(w)`.  No density needed.
3. otherwise through grams: `grams(v u)` is `v × factor(u)` for a mass unit; else `v × grams_per[u]` if the ingredient has one for that unit (which wins over
   density, `schema.md` 4); else `v × factor(u) × density` for a volume unit with a density; else *unknown*.  `from_grams(g, w)` is the inverse.  Unknown on
   either side means **not convertible**.

**Rounding.**  A need is rounded **up** to 3 decimal places (never ask for less than is needed) and written as a normalized decimal string.  Totals are exact
until then.

### 4.4 Deriving the items

For each canonical ingredient with demands, in the order of its first demand:

1. **Target unit** = the unit of the first demand.  Every demand convertible to it is added (exactly); the others are kept as separate **leftovers**
   by unit.  (Two incompatible units of one ingredient, "2 each" and "100 g" of something with no `grams_per`, give two lines.)
2. **Supply.**  Each supply item of that ingredient convertible to the target unit is subtracted from the total; one that is not, and has the same unit as a
   leftover, is subtracted from that leftover; any other is ignored and noted (`supply-unit`, 4.5).
3. **Lines.**  A total or leftover above zero becomes one item `{ingredient, name, aisle, qty, from, staple}`; zero or less is *covered* and produces no item (it is
   reported in `covered`).  `from` is the sorted source eids that contributed.

**Staples** (`staple: true`) are not asked for as if they were missing: they are listed in the item's aisle, flagged `staple`, and only when the kitchen has *none*
of the ingredient in its supply (any unit); then the page shows them as "check you have it".

**Order.**  Items are grouped by `aisle` in the store's order, the aisles the store does not list after it in the vocabulary's order; within an aisle by name
(case- and accent-folded), then unit.

```
result := {items: [...], covered: [{ingredient, name}], skipped: [{source, reason}], notes: [{code: "supply-unit", ingredient, ...}]}
```

### 4.5 Editing and refreshing a stored list

The stored item is `{eid, ingredient: pin, qty, from?, manual?, note?, checked?}` (`schema.md` 7).  A **derived** item is one without `manual`; its identity is
`(canonical ingredient lineage, unit)`.

- **Refresh** derives again and compares by identity: *new* (added), *changed* (a different quantity or `from`), *gone* (derived before, not now).  The page shows
  the difference first; applying it adds the new ones, rewrites the changed ones **keeping their `eid` and `checked`**, and removes the gone ones.  A **manual**
  item (added by hand, or a derived one the person edited, which becomes manual and keeps its `from`) is never touched, and an edited one keeps its line: the derived
  item is not added beside it.  A derived item the person removed stays removed: it is kept
  as a tombstone (`deleted`) and refresh does not bring it back.
- **Check state** belongs to the item and survives a refresh (two shoppers: the merge of `kitchens.md` 7.3).

### 4.6 Applying a list to the supply

*Done shopping* turns each checked item into supply: for an item with ingredient `i`, amount `q` (the list's, or the person's edit): if the supply has an item of `i`
whose unit `q` converts to, `q` is added to it (converted, exact, written with up to 6 decimal places, half up); otherwise a new supply item is made with `acquired`
set.  The list records `applied_at`.  The kitchen's authority rules decide who may do it (`kitchens.md` 7.2).

### 4.7 Worked example

Flour (aisle `baking`, density 0.53 g/ml, `grams_per {cup: 125}`): Pie wants 250 g, Tart wants 1 cup and 2 tbsp; the kitchen has 100 g.  Target unit `g`.  250 + 125
(1 cup, by `grams_per`) + 15.67 (2 tbsp, by density: 2 × 14.78676478125 ml × 0.53) = 390.674 g; minus 100 g = **290.674 g** (rounded up from 290.6739…), `from` Pie and Tart.

## 5. Golden vectors and tests

| File | Holds | Replayed by |
|---|---|---|
| `tests/vectors/plan.json` | problems and their exact results: the worked examples, the edge cases (a deadlock, clipped cooks and counts, a replan), and about 60 generated problems | Python and JavaScript, equality |
| `tests/vectors/list.json` | demands, supply and aisles with the exact items, covered, skipped and notes; units that convert, that do not, staples, ties | both |
| `tests/vectors/prepare.json` | for fodder recipes and menus: the problem prepare builds (from `ann` and `ben`, with a made-up kitchen) | both |

Python writes the files (`UPDATE_VECTORS=1`), JavaScript must match (the convention of the search and validation vectors).  The properties of 3.9 are tested on the
vectors and on random problems in both languages (the validator in the tests is independent of the solver).  A test also fails if a problem's solution takes more than a
generous time bound (it is a few milliseconds for a recipe; a menu of five recipes, a few hundred tasks, well under a second).

## 6. Where it goes

| Part | Python | JavaScript |
|---|---|---|
| solve, derive | `feed_me/plan.py`, `feed_me/shopping.py` (pure) | `core/plan.js`, `core/shopping.js` (pure, DOM-free) |
| prepare | `feed_me/planning.py` (reads the library) | `store/planning.js` (reads the store) |
| CLI | `feed-me plan RECIPE [--scale --kitchen --cooks --ready-by --asap --json]`, `feed-me list SOURCE... [--kitchen --store --json]` | |
| PWA | | the plan page (Agenda, Rail, Gantt, Cooks views), *Add to list*, shop mode, Done shopping, `session.plan` for cook mode |

Cook mode (`core/cook.js`) today waits on a step's producers only; with a plan it also shows each step's planned start.  Nothing in it changes until the plan exists.

## 7. Decisions to ratify

1. **Prepare and solve are separate, and only the pure layer has golden vectors.**  Alternative: vectors from the fodder end to end (they would break whenever the fodder
   changes, and say nothing about the algorithm).
2. **The solver is a parallel list scheduler with bottom-level priority**, deterministic, not optimal.  Alternative: constraint programming or branch and bound (better
   schedules, no determinism across languages, a large dependency).
3. **The default style is `just-in-time`** (forward pass, then a justification pass on the reversed problem); `asap` is an option and what a replan uses.
4. **Allocations are held continuously over their chain at the load of the latest started step**, units are chosen lowest index first (each unit with its own capacity,
   the kitchen's actual ones), states are compatible pairwise within tolerance on a unit, and unconstrained equipment never limits.
5. **Cooks are a count**: a task's demand is clipped to the number there are and reported.  Per-person skills and shifts are not modelled.
6. **`max_hold` is checked, not enforced.**  Justification usually satisfies it; the rest is reported as `hold-exceeded`.
7. **A deadlock relaxes equipment and still plans**, reporting what it relaxed.
8. **Scaling uses the platform's double `pow`, rounded to whole seconds.  A step's load scales with the recipe** (`ceil(load × s^el)`, `el` = the step's `scaling.load`,
   default 1) and the kitchen's capacity decides how it is carried: in parallel in one unit, spread over several, or **in series** when the units are too small.  This
   adds one optional field to the schema, `scaling.load` on a step (an exponent like the others, `0` = does not scale), and so amends generation 1 as `scaling.active`
   did; it is the one schema change this spec makes.
9. **`session.plan` keeps its shape**; units, metrics and diagnostics are recomputed.
10. **Quantities are exact rationals, converted through grams when units differ in kind; needs round up at 3 places; the target unit is the first demand's.**
    Alternative: the largest unit that gives a number of at least 1 (nicer to read, harder to predict).
11. **Staples are listed only when the kitchen has none, flagged.**  Alternative: never list them.
12. **A derived item's identity is `(canonical ingredient lineage, unit)`**, so refresh keeps `eid` and `checked`; a removed derived item is a tombstone.
13. **Supply that cannot be converted to the need's unit is ignored and noted**, not guessed.

## 8. Not decided here

- **Q1  Efficiency.**  The initial design defines it as active time over the span from the first hands-on start to the last hands-on end.  With several cooks this
  spec divides by `cooks × span`, so one cook working without a break is 1000.  Say if you want the single-cook form.
- **Q2  Repairing holds.**  A search that delays a producer (or splits the plan) to satisfy a `max_hold` after justification.  Not in v1.
- **Q3  Chains of equal-capacity series.**  Rounds repeat a step's whole duration and hands-on time.  A cook who could load the second tray while the first bakes is not
  modelled; neither is a kind of step whose first round is longer (an oven that must reheat).
- **Q4  Substitutes** for missing equipment are a prepare option (a map from a kind to another), not part of the solver.
