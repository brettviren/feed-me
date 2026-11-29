# Catalog slugs, menus, dishes and meals, external attributes

Status: implemented, awaiting review.  Code: `src/feed_me/edit.py` (every change), `editpages.py` (what the forms show), `web/` (routes and
templates), additions to `library.py`, `draft.py`, `facts.py` and `search.py`.  Tests: `tests/test_edit.py`, `tests/test_web_edit.py`.

The views of `search-and-views.md` could only read.  This item makes them write, for the parts of the model the roadmap names: **menus** (recipes
joined by steps of their own), **dishes and meals** (the record of cooking a recipe or a menu: the graph extended by a *prepare* step), and **external
attributes** (a person's own tags, ratings, notes and links).  Recipes themselves are still not edited in the browser: that is the PWA's job, and the
text format covers it until then.

## 1. Slugs for catalogs and folders

Catalogs and their folders had a name and an ID.  They now have a **slug** (`schema.md` 7, `catalog`): `weeknight-dinners`, and for a folder
`dinner/mains` as the slugs of the folders from the top.  The URL of a catalog or a folder is therefore readable and stable:

```
/catalog/mine                  /catalog/mine/dinner/mains
```

- A catalog slug is unique among the user's catalogs; a folder slug is unique **among its siblings** (so a path names exactly one folder).
- A slug is made from the name when the catalog or folder is made and **stays when it is renamed**, so links do not break.  `set_folder_slug`
  changes one on purpose.  A move that puts a folder beside one with the same slug gives it the next free one (`pies-2`).
- Records written before slugs existed have none.  Reading derives one the same way every time (so the URL is the same until the catalog is next
  changed), and the next change stores them.  Nothing is written by looking.
- The catalog's ID still works in a URL.

## 2. Menus

A menu is a draft first.  The page of a menu (or dish or meal) of mine that has changes not yet finalized shows its **working copy** with a banner:
what is wrong with it if anything (the same problems `plan_finalize` reports), a *finalize* button that is disabled until it is valid, and *throw
the changes away*.  A working copy whose only difference from the current version is which versions its references pin is not shown as changed.

| Page | Does | Call |
|---|---|---|
| `/menus/new` | start a menu: name, recipes (found by search), a *Serve* step, where to file it | `edit.create_menu` |
| menu page, *edit* | name, title, description, notes, course, tags | `edit.set_fields` |
| members | add (found by search, with a portions multiplier), scale, remove; each member lists the final foods it offers and which step uses them | `add_member`, `set_member_scale`, `remove_member`, `member_foods` |
| steps | add, change, remove a step of the menu itself: name, duration (`15` is minutes, or `1h30m`), hands-on time, text, which member foods it uses, the food it makes and its quantity | `add_step`, `update_step`, `remove_step`, `update_food` |
| banner | finalize (a new version), revert | `publish`, `revert` |
| *Delete* | take it out of every catalog, or discard it if it never had a version | `delete_item` |

- **A new menu gets a *Serve* step** that uses every final food of every member and makes the meal.  `schema.md` says a menu with one member needs no
  stitching, but the validator (like every graph) wants at least one step; a one-step menu is the smallest valid one.  Leave the box empty to start
  with none and see the validator say so.
- **Members float or pin as everything else does:** one of my own recipes follows its current version until the menu is finalized, which pins the
  exact versions (identity 7).  Someone else's recipe is pinned from the start.
- A step may use a member's final food only (`schema.md` 6.2); a food one step uses cannot be used by another (the form disables it).
- **Facts of a menu include its members'**: total time is the longest chain, with the members cooking in parallel and a menu step waiting for the
  member foods it uses; hands-on time and the number of steps add up; ingredients, equipment, diet and allergens are the members' together.  (Before,
  a menu showed only its own steps, and so every menu looked vegan.)  The members' multiplier does not change a time.

## 3. Dishes and meals

*I cooked this* on a recipe (or menu) makes a **dish** (or **meal**): `of` the exact version cooked (pinned when finalized), `of_lid`, a `prepare`
record and a `product` record, as `schema.md` 6.3.  The page shows it as the design describes it: **the graph of the recipe, extended by a *prepare*
step** that takes the recipe's final foods and makes the dish.

Form fields (all optional): began (UTC, `2026-01-04 16:00`), took (`1h45m`), cooks (handles of people in this library, which become their IDs, or any
names), portions multiplier, how well the recipe matched and how hard it was (1 to 5), notes, what it made (name, quantity), enjoyment (1 to 5), notes
on it.  An empty field removes the value; a `prepare` or `product` with nothing in it is not stored (the schema needs at least one field).

The page of a recipe or menu lists what has been cooked from it (including working copies) with date and enjoyment.  This is the backward
association of the design, found by `of_lid` so it still works when the exact version is not held.

Not recorded yet: `actuals` (they come from a cook session, a later item) and `media` (needs the media upload of the PWA).

## 4. External attributes

Every page of a recipe, menu, dish, meal, ingredient and equipment has **Yours: tags, ratings, notes and links**.  They are records of the
`attribute` type, owned by the writer, never part of a version, never shared, and can change at any time.

- **What it is about:** the whole item (its lineage, so it follows new versions), this exact version, or one **step or food** (a part).
- **Tag:** words, lowercased; adding one twice does nothing.  **Rating:** one score (1 to 5) per dimension (ease, enjoyment, taste, repeat) per
  target; rating again replaces it.  **Note:** text.  **Link:** URL, title, kind (source, wikipedia, video, other).  Notes, ratings and links can be
  changed; every attribute can be removed.
- **Tags are entities.**  `/tag/<word>` lists what carries the tag, what it is a kind of, and what is a kind of it, and lets you say "tart is a kind of
  baked".  Search honors this: **`tag:baked` also finds what is tagged `tart`**, and a tag you added yourself is found like one written in the
  recipe, `-tag:` too (the kind-of relation may overlap and must not make a circle).
- Visibility is `private` and is not offered as a choice: the access rule for shared attributes is the sharing/protocol design's.
- Covers (a photo replacing a placeholder) need the media upload and are not in the views.

## 5. Filing and catalogs

Anything of mine can be filed from its own page (any catalog and folder, taken out again); new menus and dishes are filed when made.  A catalog page
has *new folder* and *rename* (catalog or folder, the slug staying put); *make a catalog* is on the home page.  Removing an entry from a catalog never
deletes a version.

## 6. How the web layer writes

Every change is a `POST` that redirects back to the page it changed with a one-line message (a refused change is a message, never an error page).
There is no script and no page state.  `edit.py` takes text exactly as a form sends it: `None` leaves a value alone and the empty string removes it;
a person's mistake raises `EditError` with the reason in words.  The server answers requests on several threads over one SQLite connection, so
requests take turns (`web/__init__.py`).  `feed-me web --db FILE` keeps the changes; with `--jsonl` they live in memory and the command says so.

## 7. Decisions to ratify

1. **Catalog slugs amend generation 1, they are not generation 2.**  `evolution.md` Q1 says every change to what is valid bumps the generation.  A
   generation is a whole machine (an upcaster, a frozen corpus of the old one, text format changes) and generation 1 has shipped to no one: nothing
   would be gained by freezing it before its first user.  The change is an optional field on a record, so every existing record is still valid and
   the committed fodder only gained slugs (records are not hashed, no version ID moved).  If you would rather keep the rule, this is the change to
   hold back and make part of generation 2.
2. **Dishes and meals are drafts you finalize**, like everything else, so a recorded cooking can be edited later (a new version of the same
   lineage).  The alternative, a dish that is final when made, loses the "I forgot to write down..." case.
3. **Delete means "take it out of my catalogs"** for anything that has a version.  Versions are immutable and others may pin them (and dishes cite them).
4. **No authentication, no CSRF protection.**  The server is a development view of one user's library on `127.0.0.1`.  It must not face a network
   until the protocol item decides how a device proves who it is.
5. **A menu's tags and a user's tags are two things**, shown apart (dashed border for yours), searched together.

## 8. Not done

- Editing recipes, ingredients and equipment in the browser; media upload (covers, photos, step pictures); structured substitutions and `actuals`.
- Reordering a menu's steps by hand (they follow the order they were added); a member scaling its quantities (the multiplier is stored, and used by the
  shopping list item, not here).
- Sharing an attribute with another person; searching by rating (the data is there: `rating>=4` would be one more constraint).
- A menu's members cannot be pinned or unpinned from the page (they follow until finalized).
