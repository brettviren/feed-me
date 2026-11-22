"""Suggesting items for the catalog: the queue, the assistant's part, conversion to catalog files, and the admin's review."""
import json
import shutil

import click
import pytest
from click.testing import CliRunner

from feed_me import catalog, catalog_text, suggest, sync
from feed_me.agent import Toolbox
from feed_me.cli import main as cli_main
from feed_me.store import now_iso

from .conftest import ent


@pytest.fixture
def root(tmp_path):
    """A scratch copy of the catalog, so accepting things never touches the real files."""
    dst = tmp_path / "catalog"
    shutil.copytree(catalog.HERE, dst)
    return dst


def push(store, user, e):
    if not store.user_exists(user):
        store.add_user(user)
    return sync.push_entity(store, user, dict(e, base=0))


def recipe(eid="r1", **kw):
    kw.setdefault("name", "Miso eggplant")
    return ent(eid, course="main", portions=2, difficulty=2, ethnicity=["japanese"], style=["vegan"],
               ingredients=[{"name": "Eggplant", "ref": "cat:ingredient:eggplant", "qty": 2, "unit": "each", "note": "cut in chunks"},
                            {"name": "Dragon fruit", "qty": 1, "unit": "each", "optional": True}, {"name": "Fairy dust", "qty": None, "unit": ""}],
               equipment=[{"ref": "cat:equipment:skillet"}, {"ref": "some-user-equipment"}],
               steps=[{"id": "s1", "text": "Cut the eggplant.", "active": 5, "wait": 0, "after": []},
                      {"id": "s2", "text": "Salt it and wait.", "active": 1, "wait": 20, "after": ["s1"], "ahead": 12},
                      {"id": "s3", "text": "Fry.", "active": 10, "wait": 0, "after": ["s1"], "equipment": ["cat:equipment:skillet"]}], **kw)


def cli(cfg, *args, input=None):
    f = cfg.data_dir.parent / "config.toml"
    f.write_text(f'[paths]\ndata="{cfg.data_dir}"\nstate="{cfg.state_dir}"\n')
    return CliRunner().invoke(cli_main, ["-c", str(f), "-L", "stdout", *args], input=input)


# -- time added ---------------------------------------------------------------------------------------------
def test_time_added_is_recorded_once_and_never_changes(store):
    push(store, "ann", ent("a"))
    first = store.get_entity("a")["created"]
    assert first.endswith("Z")
    sync.push_entity(store, "ann", ent("a", name="renamed", created="2020-01-01T00:00:00.000Z", updated="2026-02-01T00:00:00.000Z", base=1))
    assert store.get_entity("a")["created"] == first and store.get_entity("a")["name"] == "renamed"
    push(store, "ann", ent("b", created="2025-05-05T05:05:05.000Z"))  # a client-supplied time is kept for a new item
    assert store.get_entity("b")["created"] == "2025-05-05T05:05:05.000Z"
    push(store, "ann", ent("c", created="yesterday"))  # junk is replaced
    assert store.get_entity("c")["created"].endswith("Z")


def test_older_items_without_a_time_get_their_first_revision_time(store):
    store.add_user("ann")
    store.put_entity({"id": "old", "type": "recipe", "owner": "ann", "rev": 1, "updated": "2026-01-01T00:00:00.000Z", "name": "Old"}, "ann")
    sync.push_entity(store, "ann", ent("old", name="Old v2", updated="2026-03-01T00:00:00.000Z", base=1))
    assert store.get_entity("old")["created"] == store.first_revision_time("old")


# -- the queue --------------------------------------------------------------------------------------------------
def test_suggesting_queues_the_item_and_the_server_decides_who_and_how(store):
    push(store, "ann", recipe("r1", suggest={"slug": "Miso Eggplant!", "by": "mallory", "via": "llm"}))
    sg = store.get_entity("r1")["suggest"]
    assert (sg["slug"], sg["by"], sg["via"]) == ("miso-eggplant", "ann", "user")
    row = store.suggestion("r1")
    assert (row["status"], row["user"], row["via"], row["slug"], row["type"]) == ("pending", "ann", "user", "miso-eggplant", "recipe")
    # the same name from someone else, and a name the catalog already uses, get numbered
    push(store, "bob", recipe("r2", suggest={"slug": "miso-eggplant"}))
    assert store.suggestion("r2")["slug"] == "miso-eggplant-2"
    push(store, "bob", recipe("r3", suggest={"slug": "miso-soup"}))
    assert store.suggestion("r3")["slug"] == "miso-soup-2"
    # editing keeps its own slug (it does not clash with itself); notes and tags cannot be suggested
    sync.push_entity(store, "ann", dict(recipe("r1", suggest={"slug": "miso-eggplant"}), name="Miso eggplant!", base=1))
    assert store.suggestion("r1")["slug"] == "miso-eggplant" and store.suggestion("r1")["name"] == "Miso eggplant!"
    push(store, "ann", ent("n1", "note", target="r1", suggest={"slug": "x"}))
    assert "suggest" not in store.get_entity("n1") and store.suggestion("n1") is None


def test_unchecking_or_deleting_withdraws_a_pending_suggestion(store):
    push(store, "ann", recipe("r1", suggest={"slug": "a"}))
    push(store, "ann", recipe("r2", suggest={"slug": "b"}))
    sync.push_entity(store, "ann", dict(recipe("r1"), base=1))  # box unchecked
    assert store.suggestion("r1") is None and "suggest" not in store.get_entity("r1")
    sync.push_entity(store, "ann", dict(recipe("r2", suggest={"slug": "b"}), deleted=True, base=1))
    assert store.suggestion("r2") is None


def test_decided_suggestions_stay_decided(store):
    push(store, "ann", recipe("r1", suggest={"slug": "a"}))
    suggest.drop(store, store.suggestion("r1"))
    sync.push_entity(store, "ann", dict(recipe("r1", suggest={"slug": "other"}), base=1))
    assert store.suggestion("r1")["status"] == "dropped" and store.suggestion("r1")["slug"] == "a"
    assert store.suggestions() == []  # nothing pending
    # a dropped slug can be used again
    push(store, "bob", recipe("r2", suggest={"slug": "a"}))
    assert store.suggestion("r2")["slug"] == "a"


def test_slugs_are_washed():
    assert suggest.slugify("Crème brûlée (easy!)") == "creme-brulee-easy"
    assert suggest.slugify("  ---  ") == "item" and len(suggest.slugify("x" * 200)) == 60
    assert suggest.valid_slug("a-b-2") and not suggest.valid_slug("A-b") and not suggest.valid_slug("a--b")


# -- the assistant ----------------------------------------------------------------------------------------------------
def test_assistant_creations_are_suggested_under_the_slug_it_gives(store):
    store.add_user("ann")
    b = Toolbox(store, "ann", 7)
    made = json.loads(b.create_recipe("Test stew", [{"name": "lentils", "qty": 1, "unit": "cup"}], [{"text": "Simmer.", "active_minutes": 5}], slug="Lentil Stew"))
    assert made["slug"] == "lentil-stew"
    row = store.suggestion(made["id"])
    assert (row["status"], row["user"], row["via"], row["slug"]) == ("pending", "ann", "llm", "lentil-stew")
    assert store.get_entity(made["id"])["suggest"]["via"] == "llm"
    dup = json.loads(b.create_recipe("Another stew", [{"name": "lentils", "qty": 1, "unit": "cup"}], [{"text": "Simmer."}], slug="lentil-stew"))
    assert dup["slug"] == "lentil-stew-2"
    no_slug = json.loads(b.create_meal("Stew night", [made["id"], "cat:recipe:miso-soup"]))  # the LLM forgot: washed from the name
    assert no_slug["slug"] == "stew-night" and store.suggestion(no_slug["id"])["type"] == "meal"
    batch = json.loads(b.create_batch("Lunches", [made["id"]], slug="stew-night"))  # meals and batches share a folder of files
    assert batch["slug"] == "stew-night-2" and store.suggestion(batch["id"])["type"] == "batch"
    b.add_tags(made["id"], ["soup"])
    b.add_note(made["id"], "yum")
    assert len(store.suggestions()) == 4 and [c.get("slug") for c in b.created if c["type"] in ("tag", "note")] == [None, None]
    assert "slug" in Toolbox.create_recipe.__doc__ and "slug" in b.tools()[5].__doc__
    assert store.get_entity(made["id"])["suggest"]["slug"] == "lentil-stew"  # still there after add_tags re-saved it


def test_import_by_url_is_not_suggested(store, monkeypatch):
    from feed_me import importer

    store.add_user("ann")
    item = {"id": 1, "user": "ann", "kind": "text", "payload": {"text": "Toast: bread. Toast it."}}
    out = importer.process(store, item, llm_call=lambda p, m, a=None: json.dumps({"name": "Toast", "ingredients": [{"name": "bread"}], "steps": [{"text": "Toast."}]}))
    assert store.suggestion(out["entity"]) is None


# -- converting to a catalog entry ------------------------------------------------------------------------------------
def accepted_recipe(store, root, eid="r1", slug="miso-eggplant", **kw):
    push(store, "ann", recipe(eid, suggest={"slug": slug}, **kw))
    return suggest.accept(store, store.suggestion(eid), root)


def test_accepting_a_recipe_writes_a_valid_catalog_file(store, root):
    path = accepted_recipe(store, root)
    assert path == root / "recipes" / "miso-eggplant.json"
    doc = json.loads(path.read_text())
    assert doc["ingredients"][0] == ["eggplant", 2, "each", "cut in chunks"]
    assert doc["ingredients"][1] == [None, 1, "each", {"name": "Dragon fruit", "optional": True}]
    assert doc["equipment"] == ["skillet"]  # the user's own equipment has no catalog slug
    assert doc["steps"][0] == ["Cut the eggplant.", 5, 0]  # the default "after the previous step" is not spelled out
    assert doc["steps"][1] == ["Salt it and wait.", 1, 20, {"ahead": 12}]  # follows step 1 which is the previous one
    assert doc["steps"][2] == ["Fry.", 10, 0, {"after": [1], "eq": ["skillet"]}]
    assert doc["contributor"]["user"] == "ann" and doc["contributor"]["via"] == "user"
    cat = catalog.load(root)  # the catalog still loads and has the new recipe, picked up without any restart
    e = cat["entities"]["cat:recipe:miso-eggplant"]
    assert e["diet"] == "vegan" and e["contributor"]["user"] == "ann" and e["steps"][2]["after"] == ["s1"]
    assert e["ingredients"][1] == {"qty": 1, "unit": "each", "name": "Dragon fruit", "optional": True}
    assert e["ingredients"][0]["ref"] == "cat:ingredient:eggplant"
    assert store.suggestion("r1")["status"] == "accepted" and json.loads(store.suggestion("r1")["doc"]) == doc
    assert "cat:recipe:miso-eggplant" not in catalog.load()["entities"]  # the real catalog was not touched


def test_free_text_ingredients_are_a_catalog_feature_now():
    ok = {"name": "x", "ingredients": [[None, 1, "each", {"name": "Thing"}]], "steps": [["Do.", 1, 0]]}
    raw = catalog.expand_recipe("x", ok, set(), set())
    assert raw["ingredients"] == [{"qty": 1, "unit": "each", "name": "Thing"}]
    with pytest.raises(ValueError, match="needs a name"):
        catalog.expand_recipe("x", dict(ok, ingredients=[[None, 1, "each"]]), set(), set())
    with pytest.raises(ValueError, match="unknown ingredient"):
        catalog.expand_recipe("x", dict(ok, ingredients=[["nope", 1, "each"]]), set(), set())


def test_accept_refuses_bad_slugs_clashes_and_broken_items(store, root):
    path = accepted_recipe(store, root)
    push(store, "bob", recipe("r2", suggest={"slug": "other"}))
    row = store.suggestion("r2")
    with pytest.raises(suggest.SuggestError, match="already in the catalog"):
        suggest.accept(store, row, root, slug="miso-eggplant")
    with pytest.raises(suggest.SuggestError, match="bad slug"):
        suggest.accept(store, row, root, slug="Bad Slug")
    with pytest.raises(suggest.SuggestError, match="needs a name, ingredients and steps"):
        suggest.accept(store, row, root, doc={"name": "x", "ingredients": [], "steps": []})
    assert not (root / "recipes" / "other.json").exists() and path.exists()
    push(store, "bob", ent("empty", name="Nothing", suggest={"slug": "nothing"}, ingredients=[], steps=[]))
    with pytest.raises(suggest.SuggestError):
        suggest.accept(store, store.suggestion("empty"), root)


def test_meals_need_their_recipes_in_the_catalog_first(store, root):
    push(store, "ann", recipe("r1", suggest={"slug": "miso-eggplant"}))
    push(store, "ann", ent("m1", "meal", name="Dinner", description="d", meal_type="dinner", occasion="weekday", members=["r1", "cat:recipe:miso-soup"], suggest={"slug": "eggplant-dinner"}))
    push(store, "ann", ent("b1", "batch", name="Lunches", members=["cat:recipe:miso-soup"], period_days=3, suggest={"slug": "eggplant-dinner"}))
    meal, batch = store.suggestion("m1"), store.suggestion("b1")
    assert batch["slug"] == "eggplant-dinner-2"
    doc = suggest.entity_to_doc(store, meal, root)
    assert doc["recipes"] == ["miso-eggplant", "miso-soup"]  # the pending recipe is named by the slug it will get
    with pytest.raises(suggest.SuggestError, match="not in the catalog"):
        suggest.accept(store, meal, root)
    suggest.accept(store, store.suggestion("r1"), root)
    path = suggest.accept(store, meal, root)
    e = catalog.load(root)["entities"]["cat:meal:eggplant-dinner"]
    assert path.parent.name == "meals" and e["members"] == ["cat:recipe:miso-eggplant", "cat:recipe:miso-soup"] and e["occasion"] == "weekday"
    suggest.accept(store, batch, root)
    b = catalog.load(root)["entities"]["cat:batch:eggplant-dinner-2"]
    assert b["type"] == "batch" and b["period_days"] == 3 and b["contributor"]["user"] == "ann"
    # a meal built from someone's private recipe that was never suggested cannot go in
    push(store, "ann", recipe("private"))
    push(store, "ann", ent("m2", "meal", name="Odd", members=["private"], suggest={"slug": "odd"}))
    with pytest.raises(suggest.SuggestError, match="not in the catalog"):
        suggest.accept(store, store.suggestion("m2"), root)


def test_dump_rewrites_accepted_files(store, root):
    path = accepted_recipe(store, root)
    text = path.read_text()
    path.unlink()
    written, skipped = suggest.dump_all(store, root)
    assert written == [path] and path.read_text() == text and skipped == []
    assert suggest.dump_all(store, root) == ([], [path])
    path.write_text("{}")
    assert suggest.dump_all(store, root, overwrite=True) == ([path], []) and path.read_text() == text


def test_the_catalog_picks_up_new_files_without_a_restart(root):
    n = len(catalog.load(root)["entities"])
    (root / "meals" / "extra.json").write_text(json.dumps({"name": "Extra", "recipes": ["miso-soup"]}))
    assert len(catalog.load(root)["entities"]) == n + 1


# -- the text form for $EDITOR ----------------------------------------------------------------------------------------
def test_text_form_round_trips_and_applies_edits(store, root):
    push(store, "ann", recipe("r1", suggest={"slug": "miso-eggplant"}, description="Soft and salty."))
    row = store.suggestion("r1")
    doc = suggest.entity_to_doc(store, row, root)
    cat = catalog.load(root)
    text = catalog_text.to_text("recipe", "miso-eggplant", doc, cat, "Edit me.")
    assert text.startswith("# Edit me.") and "400" not in text and "2 | each | Eggplant | cut in chunks" in text
    assert "1 | each | Dragon fruit |  | optional" in text and "[active=10 wait=0 after=1 eq=skillet] Fry." in text
    slug, back = catalog_text.from_text("recipe", text, doc, cat)
    assert slug == "miso-eggplant" and back == doc and list(back) == list(doc)
    edited = text.replace("name: Miso eggplant", "name: Better eggplant").replace("slug: miso-eggplant", "slug: better-eggplant").replace("2 | each | Eggplant", "3 | each | eggplant")
    edited = edited.replace("  3. [", "  3. [").replace("Fry.", "Fry in a hot pan,\n     until brown.").replace("cuisine: japanese", "cuisine: japanese, fusion")
    slug, new = catalog_text.from_text("recipe", edited, doc, cat)
    assert slug == "better-eggplant" and new["name"] == "Better eggplant" and new["ethnicity"] == ["japanese", "fusion"]
    assert new["ingredients"][0][:3] == ["eggplant", 3, "each"] and new["steps"][2][0] == "Fry in a hot pan, until brown."
    assert new["contributor"] == doc["contributor"]  # what the form does not show is kept
    meal = {"name": "Dinner", "description": "", "meal_type": "dinner", "recipes": ["miso-soup", "edamame"], "contributor": {"user": "ann"}}
    mt = catalog_text.to_text("meal", "dinner", meal, cat)
    assert "miso-soup   # Miso soup" in mt
    assert catalog_text.from_text("meal", mt, meal, cat) == ("dinner", meal)


@pytest.mark.parametrize("bad, msg", [
    ("slug: Bad Slug\nname: x\n", "slug"),
    ("slug: ok\nname:\n", "name is empty"),
    ("slug: ok\nname: x\nportions: many\n", "not a number"),
    ("slug: ok\nname: x\ningredients:\n  two | cups\n", "quantity | unit"),
    ("slug: ok\nname: x\ningredients:\n  lots | cups | flour\n", "not a quantity"),
    ("slug: ok\nname: x\nsteps:\n  1. [after=3] hi\n", "earlier steps"),
    ("slug: ok\nname: x\nsteps:\n  1. [speed=3] hi\n", "unknown option"),
    ("slug: ok\nname: x\nwhat is this\n", "line 3"),
])
def test_text_form_explains_mistakes(bad, msg):
    with pytest.raises(suggest.SuggestError, match=msg):
        catalog_text.from_text("recipe", bad, {}, catalog.load())


# -- the review command ----------------------------------------------------------------------------------------------------
def test_review_accepts_drops_and_leaves(cfg, store, root):
    push(store, "ann", recipe("r1", suggest={"slug": "miso-eggplant"}))
    push(store, "bob", recipe("r2", name="Second", suggest={"slug": "second"}))
    push(store, "bob", recipe("r3", name="Third", suggest={"slug": "third"}))
    listing = cli(cfg, "catalog", "suggestions").output
    assert "miso-eggplant" in listing and "ann" in listing and listing.count("pending") == 3
    r = cli(cfg, "catalog", "review", "-d", str(root), input="a\nd\ny\nl\n")
    assert r.exit_code == 0, r.output
    assert "Miso eggplant" in r.output and "suggested by ann (user)" in r.output and "accepted: wrote" in r.output
    assert "done: 1 accepted, 1 dropped, 1 left" in r.output
    status = {s["entity"]: s["status"] for s in store.suggestions(None)}
    assert status == {"r1": "accepted", "r2": "dropped", "r3": "pending"}
    assert (root / "recipes" / "miso-eggplant.json").exists() and not (root / "recipes" / "second.json").exists()
    assert "third" in cli(cfg, "catalog", "suggestions").output and "second" not in cli(cfg, "catalog", "suggestions").output
    assert "dropped" in cli(cfg, "catalog", "suggestions", "-a").output
    assert "no suggestions are waiting" in cli(cfg, "catalog", "review", "-d", str(root), "-u", "nobody").output


def test_review_edits_in_the_editor_and_recovers_from_mistakes(cfg, store, root, monkeypatch):
    push(store, "ann", recipe("r1", suggest={"slug": "miso-eggplant"}))
    seen = []

    def fake_edit(text, **kw):
        seen.append(text)
        if len(seen) == 1:
            return text.replace("slug: miso-eggplant", "slug: BAD SLUG")  # a mistake...
        return seen[-1 - 0].replace("slug: BAD SLUG", "slug: fixed-eggplant").replace("name: Miso eggplant", "name: Fixed eggplant")  # ...fixed on the second try

    monkeypatch.setattr(click, "edit", fake_edit)
    r = cli(cfg, "catalog", "review", "-d", str(root), input="e\ny\na\n")  # edit, "edit again?" yes, accept
    assert r.exit_code == 0, r.output
    assert "could not read that" in r.output and "accepted: wrote" in r.output
    assert "slug: BAD SLUG" in seen[1] and "Edit, save and quit" in seen[0]
    doc = json.loads((root / "recipes" / "fixed-eggplant.json").read_text())
    assert doc["name"] == "Fixed eggplant" and doc["contributor"]["user"] == "ann"
    row = store.suggestion("r1")
    assert row["status"] == "accepted" and row["slug"] == "fixed-eggplant"


def test_review_shows_problems_and_refuses_to_accept_them(cfg, store, root):
    push(store, "ann", recipe("r1", suggest={"slug": "miso-eggplant"}))
    push(store, "ann", ent("m1", "meal", name="Dinner", members=["r1"], suggest={"slug": "dinner"}))
    # the meal comes after its recipe, but the recipe is left for later, so the meal cannot go in
    r = cli(cfg, "catalog", "review", "-d", str(root), input="l\na\nl\n")
    assert "cannot be accepted yet" in r.output and "not in the catalog" in r.output and "not accepted:" in r.output
    assert not list((root / "meals").glob("dinner.json"))
    assert {s["status"] for s in store.suggestions(None)} == {"pending"}


def test_dump_command(cfg, store, root):
    path = accepted_recipe(store, root)
    path.unlink()
    r = cli(cfg, "catalog", "dump", "-d", str(root))
    assert "1 written" in r.output and path.exists()
    assert "1 already there" in cli(cfg, "catalog", "dump", "-d", str(root)).output
