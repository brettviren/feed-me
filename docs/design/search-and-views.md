# Search and the first HTML views

Status: implemented, awaiting review.  Code: `search.py`, `facts.py`, `pages.py`, `serve.py`, `web/`, and the `search` and `web` commands.
Tests: `tests/test_search.py`, `tests/test_web.py`, against `tests/fodder/data/*.jsonl` and `tests/fodder/import/feed-me.jsonl`.

The views are deliberately plain: they exist to show the data structures and what search can do.  Look and usability belong to the PWA.
Vector (semantic) search is not part of this step.

```
feed-me search --jsonl tests/fodder/data/ann.jsonl apple tag:dessert -ingredient:butter time\<2h
feed-me web --jsonl tests/fodder/data/ben.jsonl            # http://127.0.0.1:5000
feed-me web --db feed.db --user ann
```

## 1. Layers

```
Store (SQL: FTS5, version_tag, ingredient_use, equipment_use, lineage_head)
  -> facts.py    derived facts of one recipe: total time, yield, diet, allergens, ingredient and equipment uses
  -> search.py   Query (parse, write, describe), search(): keywords + constraints -> hits
  -> pages.py    what each page shows, as plain dicts (home, catalog tree, recipe/ingredient/equipment, search)
  -> web/        Flask routes and Jinja templates; no logic, no JavaScript
```

`serve.open_library` opens one user's `Library` over a database or JSONL files.  The views are that user's view: their catalogs,
their slugs, their reconciliation table.  A store with several users needs `--user`.  Nothing writes.

## 2. The query

One line, or form fields that extend it.  Anything not `key:value` is a keyword.

| Written | Meaning |
|---|---|
| `apple pie`, `"olive oil"`, `-butter` | keywords: every word, phrase or prefix must be reached (below); `-word` must not be |
| `tag:dessert`, `-tag:fried` | internal tags (`version_tag`) |
| `course:main`, `culture:japan` | `course` (any of) and `origin.cultures` (any of) |
| `ingredient:flour`, `-ingredient:"brown sugar"` | uses it (all required) / does not use it |
| `equipment:oven`, `-equipment:microwave` | likewise |
| `time<45m`, `time>=1h30m`, `time:90` | total time (a bare number is minutes); `<` and `>` are strict |
| `diet:vegan` (or `vegetarian`, `pescatarian`), `allergen:milk` | from what ingredients declare |
| `in:Dessert` | filed in a catalog or folder of that name, at any depth |
| `type:ingredient` | return ingredients (or `equipment`, `menu`) instead of recipes |

`Query.to_text()` writes the same line back and `parse_query` reads it (tested to be inverse), so the results page can show "understood
as ..." and a link can carry a whole query.  Mistakes (a diet that does not exist, a time that is not a duration, `-time`) become
warnings shown with the results; they never raise.

## 3. What matches

**Keywords** use the FTS5 index (name weighted 10, title 5, description 2, instructions and notes 1) over *current* versions only.  A
recipe is reached by a word in two ways: the word is in its own text, **or** it is in the name of an ingredient or equipment kind the recipe
uses.  So `butter` finds every recipe that uses Butter, and `butter pan` finds a recipe that uses Butter and a Pie pan even though no
single document has both words.  Every wanted word must be reached; scores add (a direct hit counts fully, one through a kind half).  Each hit
says why: `name has it`, `text has it`, `uses ingredient Butter`.  Words become quoted FTS terms with a prefix star, so user text
can never be FTS syntax (`AND`, `NEAR(`, a stray quote are just words).

**Equivalent ingredients are one ingredient.**  `ingredient:apple` names a kind, finds every version of it and of everything the user's
reconciliation table maps to it, and compares canonical versions.  Ben's `Apples` and Ann's `Apple` are one for him (tested).  A name is
looked up by slug, then by normalized name; if that finds nothing it uses kinds whose names contain the words, and says so.  An unknown name
is a warning, and the search returns nothing rather than silently dropping the constraint.

**Derived facts** (`facts.py`, never stored): *total time* is the longest chain of step durations (a step starts when what it consumes is
done); active time sums `active`; yield is the `portion` quantity of a produced food.  A recipe that states no time (importers set 0 and the
tag `untimed`) matches neither `time<` nor `time>`: unknown is not quick.

**Diet and allergens come only from declarations.**  `animal` is a spectrum (`none honey dairy egg fish shellfish poultry pork beef lamb`);
vegan allows `none`, vegetarian also honey, dairy and egg, pescatarian also fish and shellfish.  A recipe passes `diet:X` if no ingredient
*declares* something X forbids.  An ingredient that declares nothing is unknown, not "none", so each hit carries its coverage
("1 of 4 ingredients declare an animal source") and the label becomes `vegan?` in the list when coverage is partial.  Imported recipes declare
nothing at all (the importers do not guess), so their diet is `unknown`.  `allergen:milk` means "none of the declared allergens is milk".

**Order and cost.**  Best score first; with no keywords, by name.  Tags, ingredient and equipment constraints narrow the candidates in SQL
(the derived tables); everything else is checked on the facts of the survivors.  About 0.1 s on 700 imported recipes.  Search is linear in the
candidate set, which is fine for a personal library and not a design for a hundred thousand recipes.

## 4. The pages

| Path | Shows |
|---|---|
| `/` | the user's catalogs, counts of current versions by type, courses and tags as search links |
| `/catalog/<slug>` and `/catalog/<slug>/<folder>/...` | the folder tree (of the catalog, or of one folder), folders first; each entry says whether it follows, is pinned, or is adopted.  The catalog's ID also works. |
| `/recipe/<lid or slug>` (also `menu`, `dish`, `meal`) | description, tags and course, derived facts, ingredients (linked, with amounts and notes), equipment (linked, with states), steps (inputs, outputs, equipment, text), foods made, credits, "derived from", variants, where filed, the viewer's own annotations, advisories, version history |
| `?v=<vid>` | an older version, marked as older |
| `/ingredient/...`, `/equipment/...` | properties, what the user's reconciliation treats as the same, and every current recipe that uses it with the amount |
| `/search?q=...` | the form, "understood as", and results with why, time, diet and an escaped snippet with the matched words marked |
| `/raw/<type>/<ref>` | the stored body as JSON (its hash is the version ID) |
| `/version/<vid>` | redirects to the item that version belongs to |

Links use lineage IDs, so a link to a recipe keeps working as the recipe is revised; an ingredient link inside a recipe pins the version that recipe
uses, and the ingredient page says if that is no longer current.  Every page escapes what it prints and the HTML has no script; a test crawls every
link of Ben's library and checks each is a 200.

## 5. Decisions to ratify

1. **Words reach recipes through the kinds they use.**  It makes `butter` useful and costs some noise (a recipe that mentions a "butter knife" in an
   ingredient is found).  The alternative, searching only recipe text, finds nothing for most ingredient queries.
2. **Diet and allergen filters trust declarations and show coverage**, rather than requiring complete declarations (which finds nothing in imports)
   or treating unknown as safe.  A real allergen-safe mode would need a "complete" notion and belongs with the shopping and diet work.
3. **Untimed recipes never match a time constraint.**
4. **One query language for the one-line box and links**, with form fields adding to it.  The PWA can build `Query` objects directly (the dataclass is the contract).
5. **Search and views read one user's library** (their reconciliation, slugs and catalogs), not the union of a store.  Cross-user visibility is the hub's job.

## 6. Not done

- Vector/semantic search (separate roadmap item), ranking beyond bm25, stemming (only prefixes), spelling help, facets with counts other than tags.
- Nutrition constraints (needs `grams_per`/density coverage first), cost, "can make with what I have" (needs the supply and shopping items).
- Authentication; the config file and XDG handling the CLI conventions call for.  (Writes through the pages came with `menus-and-editing.md`; this document describes the read side.)
- Pagination (a limit only), sorting options, search inside a catalog's tree view.
