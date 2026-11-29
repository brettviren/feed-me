"""Editing menus, dishes, meals and external attributes (src/feed_me/edit.py), and the slugs of catalogs and folders."""

import pytest

from feed_me import edit
from feed_me.edit import EditError
from feed_me.env import Env
from feed_me.library import Library, LibraryError
from libs import kind, pie, user


@pytest.fixture
def ann():
    return user("ann")


@pytest.fixture
def cook(ann):
    """Ann with two finalized recipes (a pie and a stew), filed in 'Mine'."""
    flour, pan = kind(ann, "ingredient", "Flour"), kind(ann, "equipment", "Pan")
    out = {"ann": ann}
    for name in ("Pie", "Stew"):
        lid = pie(ann, flour, pan, name)
        ann.finalize(lid)
        ann.file(lid)
        out[name.lower()] = lid
    return type("Cook", (), out)


# ---- slugs of catalogs and folders ------------------------------------------------------------------------------------


def test_a_catalog_and_its_folders_have_slugs(ann):
    a = ann.catalog("Weeknight Dinners")
    assert a["slug"] == "weeknight-dinners"
    assert ann.catalog("Weeknight dinners!")["slug"] == "weeknight-dinners-2"  # another name, the same words
    f = ann.folder("Quick & Easy/Soups", catalog="Weeknight Dinners")
    tree = ann.tree("Weeknight Dinners")
    assert tree[0]["slug"] == "quick-easy" and tree[0]["children"][0]["slug"] == "soups"
    assert ann.folder_at("Weeknight Dinners", ["quick-easy", "soups"])["eid"] == f
    assert ann.folder_at("Weeknight Dinners", ["soups"]) is None
    assert ann.folder_slug_path("Weeknight Dinners", f) == ["quick-easy", "soups"]
    assert ann.catalog_by_ref("weeknight-dinners")["name"] == "Weeknight Dinners"
    assert ann.catalog_by_ref(a["id"])["id"] == a["id"] and ann.catalog_by_ref("nope") is None


def test_folder_slugs_are_unique_among_siblings_only(ann):
    one = ann.add_folder("Pies")
    two = ann.add_folder("Pies")
    inner = ann.add_folder("Pies", one)
    slugs = ann.folder_slugs("Mine")
    assert slugs[one] == "pies" and slugs[two] == "pies-2" and slugs[inner] == "pies"
    ann.move(two, one)  # its new neighbor already has "pies"
    assert ann.folder_slugs("Mine")[two] == "pies-2"
    ann.rename_folder(one, "Tarts")
    assert ann.folder_slugs("Mine")[one] == "pies", "a rename keeps the slug, so links keep working"
    with pytest.raises(LibraryError, match="already has the slug"):
        ann.set_folder_slug(two, "pies")
    ann.set_folder_slug(two, "puddings")
    assert ann.folder_at("Mine", ["pies", "puddings"])["eid"] == two


def test_records_from_before_slugs_get_stable_ones_until_written(ann):
    cat = dict(ann.catalog("Old Stuff"))
    cat.pop("slug")
    ann.store.put_record(cat)
    assert ann.catalog_slugs()[cat["id"]] == "old-stuff"
    assert ann.catalog_slugs() == ann.catalog_slugs(), "derived the same way every time"
    ann.add_folder("Soups", catalog="Old Stuff")  # the next change stores them
    assert ann.catalog("Old Stuff")["slug"] == "old-stuff"
    assert ann.catalog("Old Stuff")["items"][0]["slug"] == "soups"
    ann.rename_catalog("old-stuff", "Ancient")
    assert ann.catalog("Ancient")["slug"] == "old-stuff"


# ---- menus ------------------------------------------------------------------------------------------------------------


def test_a_new_menu_serves_everything_its_recipes_end_with(cook):
    ann = cook.ann
    lid = edit.create_menu(ann, "Sunday", [(cook.pie, None), (cook.stew, "2")], description="Big one")
    assert ann.lid_for_slug("menu:sunday") == lid and edit.problems(ann, lid) == []
    body = ann.draft(lid).body
    assert [m.get("scale") for m in body["members"]] == [None, "2"]
    (serve,) = body["steps"]
    assert serve["name"] == "Serve" and serve["duration"] == 300 and len(serve["in"]) == 2
    assert [e["catalog"] for e in ann.entries(lid)] == ["Mine"]
    vid = edit.publish(ann, lid)
    assert ann.store.heads(lid) == [vid]
    assert [m["recipe"] for m in ann.view(vid).body["members"]] == [ann.store.heads(cook.pie)[0], ann.store.heads(cook.stew)[0]]


def test_menu_members_can_be_added_scaled_and_removed(cook):
    ann = cook.ann
    lid = edit.create_menu(ann, "Sunday", [(cook.pie, None)], serve_minutes=None)
    assert [p for p in edit.problems(ann, lid)] == ["Sunday: L2 /steps: a graph needs at least one step"], "no step to serve it"
    mk = edit.add_member(ann, lid, cook.stew, "0.5")
    foods = edit.member_foods(ann, lid)
    assert sorted(f["member"] for f in foods) == ["Pie", "Stew"] and all(f["taken_by"] is None for f in foods)
    step = edit.add_step(ann, lid, "Plate", "10m", active="10m", text="Plate both.", consumes=[f["ref"] for f in foods],
                         makes="Plated dinner", makes_qty="4 portion")
    assert edit.problems(ann, lid) == [], edit.problems(ann, lid)
    assert all(f["taken_by"] == step for f in edit.member_foods(ann, lid))
    edit.set_member_scale(ann, lid, mk, "3")
    pie_food = next(f["ref"] for f in foods if f["mkey"] != mk)
    edit.update_step(ann, lid, step, name="Plate up", duration="15", consumes=[pie_food])
    s = next(s for s in ann.draft(lid).body["steps"] if s["pkey"] == step)
    assert s["name"] == "Plate up" and s["duration"] == 900 and s["in"] == [pie_food]
    assert any("not connected" in p for p in edit.problems(ann, lid)), "the stew is loose again"
    edit.remove_member(ann, lid, mk)
    assert edit.problems(ann, lid) == []
    with pytest.raises(EditError, match="at least one"):
        edit.remove_member(ann, lid, ann.draft(lid).body["members"][0]["mkey"])
    edit.remove_step(ann, lid, step)
    assert ann.draft(lid).body.get("steps", []) == []


def test_menu_edits_are_checked(cook):
    ann = cook.ann
    with pytest.raises(EditError, match="needs a name"):
        edit.create_menu(ann, " ", [(cook.pie, None)])
    with pytest.raises(EditError, match="at least one recipe"):
        edit.create_menu(ann, "x", [])
    with pytest.raises(EditError, match="only recipes"):
        edit.create_menu(ann, "x", [(kind(ann, "ingredient", "Salt"), None)])
    with pytest.raises(EditError, match="multiplier"):
        edit.create_menu(ann, "x", [(cook.pie, "lots")])
    lid = edit.create_menu(ann, "ok", [(cook.pie, None)])
    with pytest.raises(EditError, match="not a duration"):
        edit.add_step(ann, lid, "Rest", "a while")
    with pytest.raises(EditError, match="needs a name"):
        edit.add_step(ann, lid, "", "5m")
    with pytest.raises(EditError, match="only menu"):
        edit.add_member(ann, cook.pie, cook.stew)
    bob = Library(ann.store, "00000000-0000-4000-8000-0000000000b0", Env.deterministic(2))
    with pytest.raises(EditError, match="someone else"):
        edit.set_fields(bob, lid, name="Mine now")


def test_menu_fields_publish_revise_and_delete(cook):
    ann = cook.ann
    lid = edit.create_menu(ann, "Sunday", [(cook.pie, None)])
    edit.set_fields(ann, lid, title="Sunday lunch", description="Slow", notes="Start early", course="main, dessert", tags="family, Sunday")
    first = edit.publish(ann, lid)
    body = ann.view(first).body
    assert body["course"] == ["dessert", "main"] and body["tags"] == ["family", "sunday"] and body["notes"] == "Start early"
    edit.set_fields(ann, lid, description="", tags="")
    second = edit.publish(ann, lid)
    assert ann.view(second).body["prev"] == [first] and "description" not in ann.view(second).body and "tags" not in ann.view(second).body
    with pytest.raises(EditError, match="not a course"):
        edit.set_fields(ann, lid, course="brunch")
    with pytest.raises(EditError, match="no 'difficulty'"):
        edit.set_fields(ann, lid, difficulty="3")
    edit.set_fields(ann, lid, name="Lunch")
    edit.revert(ann, lid)
    assert ann.name_of(lid) == "Sunday"
    assert edit.delete_item(ann, lid) == "unfiled" and ann.entries(lid) == [] and ann.store.versions(lid)
    fresh = edit.create_menu(ann, "Draft only", [(cook.pie, None)])
    assert edit.delete_item(ann, fresh) == "discarded" and ann.store.lineage(fresh) is None


def test_a_publish_that_cannot_work_says_why(cook):
    ann = cook.ann
    lid = edit.create_menu(ann, "Sunday", [(cook.pie, None), (cook.stew, None)], serve_minutes=None)
    with pytest.raises(EditError):
        edit.publish(ann, lid)
    assert ann.store.versions(lid) == []


# ---- dishes and meals -------------------------------------------------------------------------------------------------


def test_cooking_a_recipe_records_a_dish(cook):
    ann = cook.ann
    lid = edit.cook(ann, cook.pie, name="Pie for Sunday", began="2026-01-04 16:00", duration="1h45m", cooks="ann, Grandpa",
                    notes="Used Granny Smith.", accuracy="4", difficulty="2", enjoyment="5", product_qty="3 portion")
    body = ann.draft(lid).body
    assert body["type"] == "dish" and body["of"] == cook.pie and body["of_lid"] == cook.pie
    assert body["prepare"] == {"began": "2026-01-04T16:00:00Z", "duration": 6300, "cooks": [ann.uid, "Grandpa"], "notes": "Used Granny Smith.",
                               "accuracy": 4, "difficulty": 2}
    assert body["product"] == {"enjoyment": 5, "qty": {"v": "3", "u": "portion"}}
    assert [e["catalog"] for e in ann.entries(lid)] == ["Mine"]
    vid = edit.publish(ann, lid)
    assert ann.view(vid).body["of"] == ann.store.heads(cook.pie)[0], "the dish pins the exact version cooked"
    assert ann.cooked(cook.pie) == [lid] and ann.cooked(cook.stew) == []


def test_a_record_of_cooking_can_be_edited_and_cleared(cook):
    ann = cook.ann
    lid = edit.cook(ann, cook.pie, notes="First try")
    edit.set_record(ann, lid, notes="", enjoyment="3", scale="2")
    edit.set_record(ann, lid, enjoyment="")
    body = ann.draft(lid).body
    assert body["prepare"] == {"scale": "2"} and "product" not in body
    edit.set_record(ann, lid, scale="")
    assert "prepare" not in ann.draft(lid).body, "an empty prepare is not stored"
    for bad, msg in (({"began": "yesterday"}, "a time is like"), ({"duration": "ages"}, "not a duration"),
                     ({"accuracy": "9"}, "1 to 5"), ({"scale": "x"}, "multiplier"), ({"product_qty": "lots"}, "quantity")):
        with pytest.raises(EditError, match=msg):
            edit.set_record(ann, lid, **bad)
    edit.set_fields(ann, lid, name="Pie, take one", tags="sunday")
    assert edit.publish(ann, lid)


def test_a_menu_is_cooked_as_a_meal(cook):
    ann = cook.ann
    menu = edit.create_menu(ann, "Sunday", [(cook.pie, None)])
    edit.publish(ann, menu)
    meal = edit.cook(ann, menu, enjoyment="4")
    assert ann.draft(meal).body["type"] == "meal" and ann.draft(meal).body["of_lid"] == menu
    assert edit.publish(ann, meal)
    with pytest.raises(EditError, match="recipe.*menu"):
        edit.cook(ann, kind(ann, "ingredient", "Salt"))


# ---- external attributes ----------------------------------------------------------------------------------------------


def test_attributes_on_an_item_a_version_and_a_part(cook):
    ann = cook.ann
    v1 = ann.store.heads(cook.pie)[0]
    step = ann.view(v1).body["steps"][0]["pkey"]
    item, ver = edit.target(ann, cook.pie), edit.target(ann, cook.pie, scope="version", vid=v1)
    part = edit.target(ann, cook.pie, scope="part", pkey=step)
    edit.add_attribute(ann, "tag", [item], word="Favorite, weeknight")
    edit.add_attribute(ann, "tag", [item], word="favorite")  # again: nothing new
    r = edit.add_attribute(ann, "rating", [item], dim="taste", score="4")
    assert edit.add_attribute(ann, "rating", [item], dim="taste", score="5") == r, "rating the same thing again replaces it"
    edit.add_attribute(ann, "note", [part], text="Watch the crust.")
    edit.add_attribute(ann, "link", [ver], url="https://example.org/pie", title="Where it came from", link_kind="source")
    mine = {(a["attr"], a["scope"]): a["value"] for a in ann.attributes_for(v1)}
    assert mine[("rating", "lineage")] == {"dim": "taste", "score": 5}
    assert mine[("note", "part-of-lineage")] == {"text": "Watch the crust."}
    assert mine[("link", "version")]["title"] == "Where it came from"
    assert ann.external_tags(v1) == {"favorite", "weeknight"}
    assert ann.tagged_vids("favorite") == {v1}
    with pytest.raises(EditError, match="1 to 5"):
        edit.add_attribute(ann, "rating", [item], dim="taste", score="6")
    with pytest.raises(EditError, match="rate one of"):
        edit.add_attribute(ann, "rating", [item], dim="looks", score="3")
    with pytest.raises(EditError, match="needs some text"):
        edit.add_attribute(ann, "note", [item], text="  ")
    with pytest.raises(EditError):
        edit.add_attribute(ann, "link", [item], url="not a url")
    with pytest.raises(EditError, match="not of this item"):
        edit.target(ann, cook.pie, scope="version", vid=ann.store.heads(cook.stew)[0])
    with pytest.raises(EditError, match="which step"):
        edit.target(ann, cook.pie, scope="part")


def test_attributes_are_changed_and_removed(cook):
    ann = cook.ann
    item = edit.target(ann, cook.pie)
    note = edit.add_attribute(ann, "note", [item], text="Good")
    edit.update_attribute(ann, note, text="Very good")
    rate = edit.add_attribute(ann, "rating", [item], dim="ease", score="2")
    edit.update_attribute(ann, rate, score="3")
    link = edit.add_attribute(ann, "link", [item], url="https://example.org/a", title="A")
    edit.update_attribute(ann, link, url="https://example.org/b", title="")
    word = edit.add_attribute(ann, "tag", [item], word="x")
    values = {r["id"]: r["value"] for r in ann.annotations()}
    assert values[note] == {"text": "Very good"} and values[rate] == {"dim": "ease", "score": 3}
    assert values[link] == {"url": "https://example.org/b"}
    with pytest.raises(EditError, match="cannot be changed"):
        edit.update_attribute(ann, word, word="y")
    edit.remove_attribute(ann, note)
    assert note not in {r["id"] for r in ann.annotations()}
    with pytest.raises(EditError, match="no such annotation"):
        edit.remove_attribute(ann, note)
    with pytest.raises(EditError, match="no such annotation"):
        edit.update_attribute(ann, note, text="again")
    bob = Library(ann.store, "00000000-0000-4000-8000-0000000000b0", Env.deterministic(2))
    with pytest.raises(EditError, match="no such annotation"):
        edit.remove_attribute(bob, rate)


def test_tags_can_be_kinds_of_tags(cook):
    ann = cook.ann
    edit.add_attribute(ann, "tag", [edit.target(ann, cook.pie)], word="tart")
    edit.add_attribute(ann, "tag", [edit.target(ann, cook.stew)], word="soup")
    edit.add_attribute(ann, "tag_rel", [], tag="tart", isa="baked")
    edit.add_attribute(ann, "tag_rel", [], tag="baked", isa="food")
    assert ann.tag_closure("food") == {"food", "baked", "tart"} and ann.tag_closure("tart") == {"tart"}
    assert ann.tagged_vids("baked") == {ann.store.heads(cook.pie)[0]} and ann.tagged_vids("soup") == {ann.store.heads(cook.stew)[0]}
    with pytest.raises(EditError, match="circle"):
        edit.add_attribute(ann, "tag_rel", [], tag="food", isa="tart")
    with pytest.raises(EditError, match="circle"):
        edit.add_attribute(ann, "tag_rel", [], tag="food", isa="food")
    with pytest.raises(EditError, match="which tag"):
        edit.add_attribute(ann, "tag_rel", [], tag="", isa="food")


def test_a_menus_facts_include_its_recipes(cook):
    from feed_me import search

    ann = cook.ann
    lid = edit.create_menu(ann, "Sunday", [(cook.pie, None), (cook.stew, None)], serve_minutes=10)
    edit.publish(ann, lid)
    f = search.search(ann, "type:menu sunday").hits[0].facts
    assert f.total_time == 3600 + 600, "both recipes cook at once, then the menu's own step"
    assert f.active_time == 600 * 2 + 600 and f.steps == 3 and f.total == 2, "ingredients and hands-on time of the members count"
    assert f.diet == "unknown" and not f.diet_known, "its recipes' ingredients declare nothing, so the menu's diet is unknown too"
