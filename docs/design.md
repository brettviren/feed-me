# Design notes

Decisions made while building the first vertical slice, and what is left.

## Decisions

* **PWA**: vanilla ES modules, no build step, data in IndexedDB. `feed-me serve` renders
  `sw.js` from a template containing a hash of every PWA file, so editing any file yields a new
  worker. The page shows version and build time, checks for updates on load/focus and on
  demand, and applies a waiting worker only when asked (or when auto-apply is on).
  The IndexedDB schema is disposable for now: bump `SCHEMA` in `js/db.js` and the stores are
  recreated (the UI says so). Schema evolution comes later.
* **Entities** are JSON with `id` (UUID), `type`, `owner`, `rev` (server-incremented),
  `updated`, `tags`, plus type-specific fields. Types: equipment, ingredient, recipe, meal,
  batch (the "week" set; a *batch* of food prepared ahead), shopping_list, prep_timeline,
  constraint, tag (tags can carry tags), tagging (your own tags on something you cannot edit), note, rating (per user, with provenance), instance
  (a *run*: shopping, prep, cooking, meal; holds checkbox state and actual times), inventory
  (equipment owned, ingredients on hand, barcodes), settings.
* **Class vs instance**: a shopping list / prep timeline is the template; checking items makes
  an `instance` that records times. Actual step durations feed the next timeline.
* **Sync**: `POST /api/sync` pushes dirty entities with their base rev and pulls everything newer.
  Conflicts: last-writer-wins per entity on the client `updated` stamp, except shopping lists
  and instances which merge per item/check so two shoppers can tick one list. Every revision is
  kept server side.
* **Auth**: per-device bearer tokens (stored hashed) obtained by claiming a one-time invite code.
* **Reaching the backend**: the PWA keeps an ordered list of URLs for the one backend (`meta:servers`) and the one in use
  (`meta:server`); `sync.api` retries once on another URL when a call fails to connect, times out or gets a proxy's 502/503/504,
  choosing the first that answers `/api/ping` and accepts the token at `/api/me`. The API allows any origin (CORS) for that.
  `serve` can bind several addresses, honours `X-Forwarded-*` (`proxy_hops`) and an unstripped path prefix (`base_path`).
  Registration can be left open in config.
* **Sharing**: grants of `read`/`write`/`none` from owner to user (or everyone) on a selector:
  everything, a type, a tag (transitively through tags of tags), or one entity (which carries its
  members and ingredient/equipment dependencies). The most specific selector wins, so "share
  everything except this" works. Ratings, notes and taggings do not inherit from what they describe.
  Edits to shared items create notices for the owner and everyone else with access.
* **Catalog**: 47 recipes, 108 ingredients with nutrition per 100 g, 24 pieces of equipment, six
  meals/batches, across Japanese, American, Mediterranean, Greek, Indian, Mexican and fusion,
  vegan through beef. Served from `/api/catalog`; the PWA copies the chosen subset locally.
  Editing a catalog recipe forks it; unchecking a cuisine/diet asks whether to keep recipes you
  prepared, rated or built meals from.
* **Timelines**: meal prep as a Resource-Constrained Project Scheduling Problem (see below).
  Steps flagged make-ahead move to the evening before when that is in the future.
* **Constraint finder**: hard clauses over recipe metrics, then a seeded randomised search over
  slot assignments that favours ratings, ease, ingredients on hand, novelty, variety of cuisine
  and shared ingredients. Clauses cover nutrition per portion, both absolute (`n_chol` ≤ 0 mg: no
  cholesterol) and as a percent of the daily value (`dv_chol`); unknown values (too little nutrition
  data, no prices) pass rather than fail. Recipe cost is estimated from per-kg ingredient prices you
  enter on an ingredient's page (kept in the inventory as `prices`), only when over half of the
  recipe's ingredients are priced.
* **Recipe sorting** (`sorting.js`): name, time added, time since last made, times made, rating, cost,
  calories and each nutrient per portion. Each has a natural direction and a reverse button;
  recipes without a value always sort last. The sort value is shown on each card.

## Catalog suggestions

* Every entity records `created` (when it was added; set by the PWA, or by the server for the assistant and imports, and
  never changed afterwards; older items without it fall back to their first stored revision on the server and their last
  edit in the PWA, and built-in recipes get the time they were copied in). "Time added" is a recipe sort.
* A recipe, meal or batch is *suggested* by carrying `suggest: {slug}`: the checkbox (with a slug entry that follows the
  washed name until edited, shown only when linked to a server) on the recipe editor and a meal/batch's Details dialog.
  Everything created through "Ask feed-me" gets it automatically; the assistant supplies the slug (`slug` argument of
  `create_recipe/meal/batch`, washed and numbered if taken). Imports from a URL, text or photo are not suggested.
* On every push the server rewrites it to `{slug, by, via, at}` (`by` is the owner and `via` is `user` or `llm`, both
  decided server side), makes the slug unique among catalog files of that folder (meals and batches share `meals/`) and
  other live suggestions, and keeps a row in the `suggestions` table: the review queue. Unchecking or deleting withdraws
  a pending row; accepted and dropped rows are final. Access to the server (the invite) is the only authorization.
* `feed-me catalog review` is the admin's side: accept, edit (a text form, `catalog_text.py`, in `$EDITOR`), drop or leave.
  Accepting converts the entity to the catalog's compact source format (`suggest.entity_to_doc`: catalog ingredient and
  equipment refs become slugs, other ingredients stay as free text rows `[null, qty, unit, {"name": …}]`, private tags,
  photos and user equipment are dropped, a `contributor` records who suggested it and how), checks it loads, and writes
  the file; the document is kept in the table so `catalog dump` can write it again. A meal needs its recipes in the
  catalog already, so recipes are reviewed first. The catalog loader notices new files by modification time, so a
  running server serves accepted items at once.
* Not done: telling the user the outcome of a review (the PWA keeps showing the box ticked), and a web UI for the admin.

## Pictures

* Every ingredient, equipment item and recipe has an SVG drawing, generated in the browser by
  `js/art.js` from a tiny `art` spec stored on the entity (`{k: 'ball', c: '#e0402f', …}` for an
  ingredient, `{vessel, fill, items}` for a recipe). Recipes without a spec (anything you write or an
  LLM creates) get one worked out from their ingredients and course, so everything has a picture.
  A meal or batch is drawn from its recipes' drawings (up to nine, main dishes first).
* An ingredient or equipment item that no motif fits can instead carry `art: {svg: "<path …/>…"}`, the inside of a 64x64
  drawing (`feed-me doctor`'s `item-art` check writes it from an LLM's or the admin's SVG). `svg_art.sanitize` parses the
  SVG as XML and re-serializes it from an allow-list (shapes, a few presentation attributes with values of fixed shape,
  flat colours, no references, at most 80 elements / 8000 characters); `safeSvg` in `art.js` re-checks the stored text token
  by token and falls back to the aisle (or `tool`) drawing if anything is outside it. A test runs Python's output through
  the JS checker so the two cannot drift, and another keeps the Python list of motifs equal to the one in `art.js`.
* Specs may come from other users or an LLM, so `sanitizeSpec` allows only hex colours, short
  lowercase words and finite numbers before anything reaches the markup.
* A user photo replaces a drawing via a *cover*: a `note` with `cover: true` and a photo targeting the
  item. It works for catalog items and shared items too, syncs like any note, and "Use the drawing"
  removes it. Icons appear wherever an item is listed (cards, pickers, shopping lists, timelines…).

## Prep timelines as RCPSP

Every step of every recipe in a meal is a task (`feed_me/steps.py` documents the fields):

* duration: `active` hands-on minutes, done by one cook at the start of the step, then `wait` unattended minutes;
* `after`: the steps whose result it needs.  A recipe's independent parts (topping, sauce, main element) are
  branches; the step finishing a part names its product in `makes`, and the parts join where they are combined.
  A meal is the same graph with several recipes, all ending at the meal;
* `equipment`, occupied for the whole step, in an environment `env` (`{"oven": {"temp_c": 200}}`) and taking
  `load` of its capacity (a preheat takes `{"oven": 0}`, two sheet pans in the oven `{"oven": 2}`);
* `uses`: the ingredients combined in the step; `start_within` (`{"s7": 0}`): how soon after a step it follows it must start (0: at once).

The kitchen (`catalog/equipment.json`, overridden per user in *My kitchen*) says how many of each piece of
equipment there are (`count`), how much each holds (`capacity`) and which environment keys apply (`env`);
equipment without a count (knives, boards) does not limit anything.  Uses of one piece within a recipe are grouped
into *claims* (a sheet pan held from lining it until the roast comes off; an oven held at 200 C from the preheat
to the end of the roast that needed it).  Claims on one unit must fit its capacity, and claims at different
temperatures (beyond 10 C) never overlap; interchangeable pieces that hold one thing each (pans, pots, bowls) are
a pool, so a step can take two.  A step without a stated temperature takes the one of the step it continues.

`feed_me/solver.py` solves it exactly with OR-Tools CP-SAT (`POST /api/solve`, used whenever the PWA is linked):
minimise total time, then the time food waits between steps.  Offline, `pwa/js/timeline.js` uses a backward list
scheduler with the same model.  The prep page shows the result four ways (`pwa/js/ui/tlviews.js`): the
chronological list with a coloured rail per recipe (cooking mode), a gitk-style branch graph of how the parts
come together, equipment Gantt lanes (cooks, oven with temperatures, pans…) and per-recipe clusters.  Colour is the
recipe; gold is equipment claims; tapping a step explains what it shares and what moved it.

## Recipes from the LLM

Two queue kinds turn text into recipes with the prompts in `feed_me/recipe_prompts.py`: `describe` (the user
describes a dish; the LLM writes new recipes) and `text` (the user pastes a recipe; the LLM interprets it
faithfully, also used for pages without recipe markup and for photos).  Both prompts explain the scheduler and
require complete, self-contained steps with the fields above; they come from the recipe-generation experiment in
`experiments/recipe-gen` (prompts P1/P2, judged best one-shot, extended as P3).  The importer reports problems it
can see (unknown equipment, dependencies on later steps, ingredients not in the catalog, diet claims the
ingredients contradict) with the queue result.  The default model for the claude-code backend is Sonnet.

## Directives (natural-language requests)

`queue` kind `directive` runs `agent.process_directive` (its system prompt includes the step rules above): the `llm` package's tool loop with
`Toolbox` (web_search, read_web_page, find_recipes, get_recipe, get_my_kitchen, create_recipe,
create_meal, create_batch, add_tags, add_note). Safety lives in the tools: writes only to the
requester's own data, nothing deleted or overwritten, budgets on calls/searches/page reads/created
items, public-hosts-only fetching with redirect checks, and page text marked untrusted. The result
(summary plus links to what was created) shows in the PWA's queue list; the items arrive on the
next sync. Search uses DuckDuckGo's HTML endpoint by default or a SearxNG instance.

## My food, tags, friends

* **My food** is a user-defined tree of `folder` entities (`parent`, `order`, `entries`). An entry is a
  recipe/meal/batch reference, a saved search (the Recipes search syntax) or a constraint set. Entries
  live inside their folder and merge per entry on conflict, so two devices can file things at once.
  A folder lists what it points at in `members`, and a sub-folder counts as contained in its parent,
  so sharing a folder shares its contents. The ☆ My food button is on recipe and meal pages.
* **Tags** page: cloud (size = number of things carrying the tag), hierarchy and A–Z views, and a tag page
  that shows parents, sub-tags, items (including those reached through sub-tags) and tags that often
  occur alongside, so you can hop from tag to items to tag. Tags on any entity page link there.
  Things you cannot edit (catalog recipes, ingredients, other people's recipes and meals) take your
  tags through a separate `tagging` entity `{target, applied: [tag ids]}`, the way notes work, so no
  copy is needed. Effective tags (`store.tagsOf`) are the entity's own plus yours, and that is what the
  tag pages, search and constraints see. A copy starts with the tags you could see on the original.
* **Sharing** defaults to the item you came from (built-in recipes offer "make a copy and share it").
  Friends are remembered in your settings plus anyone you already share with, offered as chips and
  as completions; several people can be chosen at once.

## Doctor

`feed_me.doctor` holds the framework and `CHECKS` the checks (a check class has `find`, `guess`, `resolve`, `fix`). All items a
check finds are one row of the `findings` table (items are numbered, never reused; states `open`, `delegated`, `kept`;
answered-and-fixed items are removed). The text form, the editor, the LLM reply and an outside agent's reply are all read by one
parser (`from_text`), so validation is identical. Repairs go through `edit_entity`, a new revision by editor `feed-me-doctor`
with the usual owner notice. A check's fixes should only ever add information the user can still override.

An answer `+slug` asks for an ingredient the catalog lacks. `feed_me.new_ingredient` reads the `+slug` blocks of the form
(`parse_blocks`), validates one into the compact `ingredients.json` entry (`build_doc`; never an existing slug or name) and appends
it to the file (`add_to_catalog`, one line, checked before the file is replaced, `contributor` records `via: doctor`). `apply` adds
the ingredients first, once per slug, then links every line to `cat:ingredient:<slug>`, so a failure to add leaves the lines queued with the reason.
The LLM's `+slug` answers are only *held* (`from_text(new="hold")`): the item keeps `guess: "+slug"` and `draft: {slug, doc}`, the form shows
`?+slug` and the block, and the admin accepts by deleting the `?`; a catalog entry is permanent and its numbers come from the model's memory,
unlike a link, which the admin can re-point. Checks that can define ingredients have `define` and `create`; the others never see a `+`.

The checks share these hooks: `find`, `guess`, `describe`, `vocabulary`, `resolve(…, payload, files)` (the value an answer stands for),
`fix(…, root)` (returns `{item key: why not}`), `hold`/`accept`/`after_line`/`appendix` (proposals kept with an item), `batch` (items per
LLM call) and optionally `extract` (take multi-line payloads out of the form before it is parsed by line). A *draft* is a proposal
held with an item (`item["draft"]`, shown as `=> ?guess`); `accept_proposed` turns every draft into the decision the admin would have made by
deleting the `?`. `item-art` is the second check: it finds catalog ingredients and equipment with no art, art of no known motif, or the
equipment `tool`, keyed by catalog id with owner `@catalog`. Its answers are `svg` (the `<svg>` under the line, taken out of the form
by `extract` and attached to the numbered line it follows) or a file path (only when `files=True`: the editor and `doctor apply`, never
an LLM reply), `fix` writes `art` into the item's one line of the catalog file (`svg_art.set_art`), and the LLM's drawings are always
held. `doctor preview` writes a page of the held drawings.

## LLM backends

`[queue] backend = "claude-code"` shells out to `claude -p` (model from `claude_model`) with built-in
tools limited to WebSearch (or none, for plain imports), `--strict-mcp-config`, `dontAsk` permissions and an
allow-list of exactly the feed-me tools, served by `python -m feed_me.mcp_tools` bound to one user and
one queue item. The server process must run as a user logged in to Claude Code.

## Known gaps / next

* Nutrition values are typical figures typed from memory; treat them as estimates and audit them.
* Ingredient prices are typed in per ingredient (no catalog prices, and scanned-barcode prices do not feed
  cost estimates); an Open Food Facts lookup for scanned barcodes.
  Barcode scanning uses `BarcodeDetector` (Chromium, not Firefox); elsewhere codes are typed.
* The LLM paths are tested with a scripted stand-in and a fake tool-calling `llm` model, not a real provider; try them with one. DuckDuckGo's HTML endpoint may rate-limit or change, so a SearxNG instance is more dependable.
* The fetch guard checks the resolved address before connecting, which does not fully stop DNS rebinding.
* Directives cannot yet build shopping lists or timelines (that logic lives in the PWA).
* Sharing changes are applied immediately; routing them through the queue (for moderation or
  email) is not done. Notices show *that* something changed and which fields, not a diff view.
* Sharing UI lists grants to you by selector id rather than by name for tag/entity grants.
* No push notifications, no per-user rate limits beyond invite-code guessing, no TLS helper.
* More catalog content, recipe photos, and schema evolution for the local database.
