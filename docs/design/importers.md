# Importers (open-recipe-archive and AnyMeal)

Status: implemented, awaiting review.  Code: `src/feed_me/importers/`.  Test fodder: `tests/fodder/import/`.  Tests: `tests/test_importers.py`.

The design (initial-design, Import) asks an importer to interpret recipes that are not graphs, to prefer fewer and bigger honest steps
over many ambiguous ones, to satisfy every reference (ingredients and equipment), and not to make near-identical duplicates.  This
document says how, and lists the choices a person may want to overrule.

```
feed-me import open-recipe-archive collections/japanese-kitchen -o japan.jsonl
feed-me import anymeal recipes.mm --limit 1000 -o meals.jsonl
```

## 1. The two sources

| | Open Recipe Archive | AnyMeal (`recipes.mm`) |
|---|---|---|
| Format | JSONL, one recipe per line, Markdown `body` | Meal-Master text, fixed columns, many recipes per file |
| Size | 54,843 recipes in 31 collections | about 400,000 recipes, 465 MB, Windows code page, CRLF |
| Structure | `## Ingredients` bullet list, `## Directions` numbered list | `Title/Categories/Yield`, ingredient lines (amount 7 columns, unit 2, text; second column at 41), wrapped instructions |
| Ingredient lines | free prose: "one and one half cupfuls of powdered sugar", "salt" | structured amount and unit, free text name: `1/4 c  Seasoned bread crumbs; fine` |
| Provenance | author, book, year, URL, license | `Recipe By:`, `Source:`, `From:` lines inside the instructions |
| Identity | collection and slug | none (the same recipe is posted to many newsletters) |

## 2. Pipeline

```
source file --parser--> SourceRecipe --interpreter--> Library/Store --export_lines--> feed-me JSONL
  archive.py, mealmaster.py   source.py        interpret.py
```

- **Parsers** (`archive.py`, `mealmaster.py`) know the source format and nothing about feed-me.  They produce `SourceRecipe`: title,
  ingredient lines (raw text, text without its amount, a `Qty` when one was read, the section it was in), directions, yield, the source's
  categories, credits.  `amounts.py` reads quantities from prose and `lexicon.py` knows food words; both are shared.
- **The interpreter** (`interpret.py`, class `Importer`) turns a `SourceRecipe` into ingredient, equipment and recipe versions in a
  `Store`, through the library layer's own primitives (`Draft`, `pin_body`, `make_version`, `Library.bind_slug`, `file_many`).
- **JSONL** is the store's export.  Nothing else is written, so what the importer produces is exactly what the database accepts and gives back.

## 3. How a recipe is interpreted

| Source | feed-me |
|---|---|
| title | recipe `name` |
| each ingredient line | an initial food bound to an ingredient kind, with a `qty` |
| directions | the `text` of one step |
| yield (Meal-Master) | `qty` of the final food: `30 Servings` is `30 portion`, `2 loaves` is `2 loaf`, none is no qty |
| categories, collection tags | `tags` (slugged words), plus `imported`; `course` when a category says soup, dessert, ... |
| culture (archive) | `origin.cultures` |
| author, `Recipe By:` | `credits` with role `person` |
| book, year, URL, `Source:`/`From:` | `credits` with role `source` (and `url`) |
| license, "imported from" | `notes` |
| equipment words in the directions | allocations on the step, one equipment kind each |
| times in the directions | the step's `duration`; no times found: 0 and the tag `untimed` |

### 3.1 One step per recipe

The directions do not say which ingredient goes into which sentence, and which foods come out between sentences.  Cutting a recipe into
a chain of steps would mean guessing that, and a guessed graph looks precise and is wrong (it would also invent intermediate foods
nobody named).  So every recipe is **one step**: all ingredients in, the finished dish out, the directions as its text.  That is a
valid, honest graph in the feed-me model, and it keeps everything a person wrote.  Splitting a step is a one-person edit later.  An
ingredient section ("Marinade", "Filling") is kept as a note on each of its foods, not as structure.

### 3.2 Amounts

- Read from prose (`amounts.py`): digits, mixed numbers (`1 1/2`, `1-1/2`), vulgar fractions, number words (`one and one half`,
  `a quarter of a`, `three quarters`), a dozen, `(14 oz) can`, `pound and ounces`.  Units are mapped to the unit table, with exact
  conversions where the table lacks the unit (a gallon is 4 quarts, a gill 4 fl oz, centilitres are ml).  Count words (`clove`,
  `pinch`, `can`, `slice`) pass through; a bare count is `each`.
- **No amount** in the list ("salt"): the importer looks for the amount in the directions ("... one tablespoonful of goma oil") and uses it,
  noting that.  Old recipes do this constantly.  If none is there either, the food gets `1 to_taste`.  `to_taste` is a count word
  chosen by the importer so that every ingredient-bound food has the quantity the graph rules demand.  It carries no mass.
- **Anything rounded or reduced** (a range keeps its first end, 1/3 is `0.333`, "scant" is dropped) is flagged, and the food's
  `description` says `written as: <the line>`.  An exact reading needs no note.  Preparation words taken off the name ("chopped",
  "large", "; beaten") are kept in the `description` too.

### 3.3 Ingredients

An ingredient line gives an **ingredient kind**: a lineage whose identity comes from the normalized name (`reconcile.normalize_name`: case,
accents, punctuation and a plural `s` do not matter).  Every source and every recipe shares one kind per name, so `salt` in a Japanese
cookbook and in a newsletter is the same kind and a shopping list has one `salt` line.  A kind is made once, with a guessed shopping
`aisle` (a small keyword table; `other` when nothing matches), `staple` for water and salt, and the tag `imported`.  `animal`,
`allergens`, `density`, `grams_per` and `nutrition` are **not** guessed: a wrong allergen is worse than a missing one.  They are for a
person, or an LLM request whose output goes to For Review.

### 3.4 Equipment

Words in the directions select equipment kinds from a table (oven, skillet, saucepan, bowl, blender, ... about 25).  Each is an allocation on the step.
An oven temperature stated with a degree sign or word or an F or C ("350 degrees", "180 C") becomes the oven allocation's state
`temp_c`.  Fahrenheit is converted (350 F is 177 C) because a state is a property of the equipment that the scheduler compares between
recipes, not an amount of food.  The original words stay in the step text.  The oven kind declares `temp_c` with tolerance 10.
Nothing sets `capacity`, `load` or `holds`: the text does not say how a pan is held, and the step's single graph has no later step
to retain it for.

### 3.5 Time

The step's `duration` is the sum of the times the directions state ("for twenty minutes", "one and a half hours"; a range takes its upper
end; "every 5 minutes" is a rate, not a time).  The sum treats the stated times as sequential, which is how recipes are written.
`active` is never set: the text does not say which part is hands-on.  A recipe with no stated time has duration 0 and the tag `untimed`,
and its notes say so.

## 4. Identity and duplicates

- **Lineages are derived from the source** (`env.uuid5(importer uid, kind, source key)`).  The same source recipe, ingredient name or equipment name always
  gets the same lineage for the same importing user, so importing twice adds nothing (a recipe whose lineage exists is a *duplicate*, counted and skipped).
- **Version IDs are repeatable.**  Part keys (`pkey`, `akey`) are drawn from a generator seeded by the recipe's source key, so
  re-running the import gives byte-identical bodies and therefore identical version IDs, in any session.
- **A Meal-Master recipe has no ID.**  Its key is a hash of the title, the sorted ingredient names and the directions, each with case,
  punctuation and spacing removed.  The same recipe posted to two newsletters, or typed with different capitals, is one recipe.  Recipes
  that differ in their text are different recipes.  Near-duplicates beyond that (a changed word) are not detected here: that is
  reconciliation's job (a similarity measure is a later item), and silently merging distinct recipes would be worse.
- Slugs are the source's own (archive) or from the title; a taken slug gets `-2`.
- **The user.**  The importing user is the author.  The command defaults to a fixed importer user so that two people importing the
  same source and loading both get the same kinds and versions to reconcile; pass `--uid` to import as yourself.
- Recipes are filed in a catalog `Imported: <collection>` per source collection (`Imported: AnyMeal`).

## 5. What is dropped, guessed or kept

| | |
|---|---|
| Kept verbatim | the directions (Meal-Master line wraps are joined into paragraphs; `~----` rulers are dropped), the credit lines, the written ingredient line when it was changed |
| Guessed | aisle, equipment from words, `course` from category words, amounts found in the directions, whether `T`/`t`/`c` are units, the scale of a bare oven number (250 and over is Fahrenheit, below is Celsius) |
| Not read | allergens, animal, nutrition, serving suggestions, "makes N" inside prose, notes like "double all ingredients", multiple yields |
| Lost on purpose | the section's structure (kept as a note), which words were capital in the ingredient list, `-` continuation markers |
| Skipped and reported | recipes with no ingredients (3 to 4 in a thousand Meal-Master recipes: titles, notes, `MEASURES FROM OLDE COOKBOOKS`) |

Languages: the archive has Spanish, Swedish, Czech and other collections.  Their ingredient lines mostly read as unit-less counts
with the whole phrase as the name (`2 tazas de harina` becomes `2 each` of `tazas de harina`), which keeps the words but makes
poor kinds.  A translator (LLM, For Review) is the right fix; the importer does not pretend otherwise.

## 6. Performance

About 40 ms per recipe once the common kinds exist (the 109 Japanese recipes take 4 seconds), and about 100 ms while most ingredient names are new
(800 recipes from eight differently-languaged collections: 79 seconds).  Time is dominated by validating each stored version and record against
JSON Schema (about 6 ms a line).  The whole archive is therefore an hour or two and all 400,000 Meal-Master recipes are many hours: use `--limit` and
`--skip`.  Importing makes versions directly (`_commit`) rather than stored drafts, because a draft would be validated and written only to be
deleted, which cut the time by a factor of five.  A faster validator, or a trusted bulk path for output the importer just built, is the
next step if full-set imports matter.

## 7. Decisions to ratify

1. **One step per recipe**, with sections as notes (3.1).  The alternative (one step per numbered direction, ingredients assigned by
   name match) gives a richer graph and wrong ones; I recommend revisiting it per recipe through an LLM request, not as importer logic.
2. **`1 to_taste`** for an unmeasured ingredient (3.2).  The alternative is allowing a food with no qty, which changes the
   schema rule "an ingredient-bound food needs a quantity".
3. **The importer's kinds are shared and guessed** (3.3): `imported` tag, aisle guessed, no allergens.  The reconcile table still lets a person map them to their own.
4. **Fahrenheit becomes `temp_c` on the oven state** (3.4), while food amounts keep the unit written.
5. **Imports are filed in `Imported: <collection>` catalogs, not For Review.**  For Review is for LLM output; these are interpretations
   by code, marked by tags.  If you want them reviewed too, filing into For Review is a one-line change in `Importer.run`.
6. **No drafts.**  The output has versions and records only.  `Library.revise` makes a working copy when someone edits one.

## 8. Not done

- RecipeClipper capture (its own roadmap item) and LLM-assisted interpretation (the queue is a later item).
- Importing into a store that has a user's own `ingredient:salt` slug: the importer's `salt` takes a free slug (`salt-2`) and reconciliation
  maps the two (tested).
- Deeper Meal-Master variants: the older `MMMMM-----` text-only section style is handled, as are wide amount columns and `;` continuation
  lines; other exporters' layouts surely exist in the 400,000.  The reader reports what it skips and never stops at one bad recipe.
- Splitting recipes into several steps, serving-size conversion, nutrition lookup, language translation.
