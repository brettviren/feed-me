# Test fodder

Three users, four stores, one short story.  `python tests/fodder.py` rebuilds `data/*.jsonl` (one file per store: `ann`, `ben`, `cy`,
and the shared `hub`); `tests/test_fodder.py` checks that the committed files are exactly what the scenario produces, so any change
to identifiers, validation or the library shows up as a reviewable diff of this data.  Everything is deterministic (seeded
`Env`), so the files are stable across machines and hash seeds.

Sources: `ann.txt` (10 kinds, 2 recipes) and `ben.txt` (5 kinds, 1 recipe) in the human text format, 115 lines in all.

## The story (see `tests/fodder.py`)

1. **Ann** writes ingredients, equipment and two recipes (a curry; a pie with a preheated oven, a retained pie pan and sugar used in
   two steps) as text.  Finalizing the recipes finalizes their kinds first.  She files them in `Weeknight/` and `Dessert/`,
   composes a menu of both, records a dish (cooking the pie), and tags and rates the pie privately.
2. **Ben** writes near-duplicates of Ann's kinds (`Apples`, `Flour`, `Pie Pan`, plus a `Plain flour` that is *not* the same as
   `Flour`) and a recipe that already owns the slug `recipe:apple-pie`.
3. Everyone replicates to the **hub**.  Ann has met Ben and Cy (contacts); Ben trusts Ann, Cy does not.  Ann publishes her versions and grants: the `Dessert` folder to Ben (new versions follow), only the
   ingredients and equipment of that folder to Cy, and the curry to everyone.
4. **Ben** adopts the folder into `Dinner/From Ann` and follows it (his trust made the grant take effect at once).  **Cy** accepts the offer and adopts the kinds into `Pantry`.  Ann then revokes Cy's grant.
5. **Ann** revises the pie (longer bake) and replicates: the grant that follows new versions publishes it.  She marks the first version
   superseded.  **Ben** sees the update, accepts it, pulls the advisory, rates the pie privately, and forks it into a vegan pie
   with his margarine.
6. **Ann's phone** restores from the hub; phone and laptop edit the curry's draft before either syncs.  The later edit wins and the other
   is kept as a conflict copy.

## What exercises what

| Pattern | Where |
|---|---|
| text format: ingredients, food blocks, steps, allocations, loads, partition | `ann.txt` pie |
| virtual food, retained allocation (`holds`), `loads`, `max_hold`-free chain | pie: oven preheat, pan |
| automatic partition step (one food, two consumers) | pie: sugar in `Crust` and `Filling` |
| finalize order (kinds before recipes), idempotence | story step 1 |
| menu pinning recipes by version; member foods | `Dinner` menu |
| dish pinning the exact version cooked | `Pie for Sunday` |
| revise: a second version, `prev` chain, history | pie v1, v2 |
| folder tree, nested folders, entries floating (own) and pinned (adopted) | Ann's and Ben's catalogs |
| private annotations that never cross | Ann's and Ben's ratings; tag |
| slug collision on adoption (`apple-pie-2`, `flour-2`, `pie-pan-2`) | Ben |
| reconciliation: plural and case match, a near name does not, manual merge possible | Ben's classes |
| grants: folder, kinds-of, everyone; publish; follow-new auto-publish | hub |
| contacts; an offer accepted by hand (Cy), a grant from a trusted contact taking effect at once (Ben) | hub |
| adoption at folder granularity (structure recreated) and at kinds granularity (no recipe) | Ben, Cy |
| revocation keeps what was adopted | Cy |
| update review and acceptance (`updates`, `accept_update`) | Ben |
| advisory pulled by a holder, invisible to others | Ben, Cy |
| fork of an adopted recipe with a substituted ingredient; `from`; variants | Ben's vegan pie |
| replicate / restore, multi-device draft conflict and conflict copy | Ann's phone |

## Import fodder

`import/` holds a few recipes copied verbatim from the two large sources the importers read (`open-recipe-archive.jsonl`, `anymeal.mm`), chosen
by rule to show each pattern (`FEATURES.md` says which recipe is there for what), and `feed-me.jsonl`, what importing them produces
(deterministic, so it is committed and compared like the data above).  `python tests/import_fodder.py` reselects from the full
sources; `python tests/import_fodder.py --build` only remakes `feed-me.jsonl`.  See `docs/design/importers.md`.
