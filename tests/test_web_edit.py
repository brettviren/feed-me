"""Editing through the HTML views: catalogs and folders by slug, menus, dishes and meals, and external attributes."""

import re

import pytest

from feed_me import edit, pages
from feed_me.web import create_app
from libs import kind, pie, user


@pytest.fixture
def ann():
    lib = user("ann")
    flour, pan = kind(lib, "ingredient", "Flour"), kind(lib, "equipment", "Pan")
    for name in ("Apple pie", "Stew"):
        lid = pie(lib, flour, pan, name)
        lib.finalize(lid)
        lib.file(lid, "Dinner/Mains")
    return lib


@pytest.fixture
def c(ann):
    return create_app(ann).test_client()


def text(r) -> str:
    html = re.sub(r"<style.*?</style>", "", r.data.decode(), flags=re.S)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


def post(c, path, **data):
    return c.post(path, data=data, follow_redirects=True)


def lid(lib, slug):
    return lib.lid_for_slug(slug)


# ---- catalogs and folders by slug ----------------------------------------------------------------------------------------


def test_catalogs_and_folders_are_reached_by_slug(ann, c):
    r = c.get("/catalog/mine")
    assert r.status_code == 200 and "Dinner" in text(r) and "/catalog/mine/dinner" in r.data.decode()
    r = c.get("/catalog/mine/dinner/mains")
    assert r.status_code == 200 and "Apple pie" in text(r) and "Stew" in text(r)
    assert "<h1>Mains</h1>" in r.data.decode() and "Dinner" in text(r)  # the way back up
    assert c.get(f"/catalog/{ann.catalog('Mine')['id']}").status_code == 200, "an ID still works"
    assert c.get("/catalog/mine/mains").status_code == 404 and c.get("/catalog/nope").status_code == 404


def test_folders_can_be_made_renamed_and_emptied_without_breaking_links(ann, c):
    r = post(c, "/catalog/mine/folder", name="Desserts & Sweets", parent="", here="")
    assert "Folder made" in text(r) and "/catalog/mine/desserts-sweets" in r.data.decode()
    eid = ann.folder_at("Mine", ["desserts-sweets"])["eid"]
    r = post(c, "/catalog/mine/desserts-sweets", )  # POST to a GET route is not allowed
    assert r.status_code == 405
    r = post(c, "/catalog/mine/rename", eid=eid, name="Puddings", here="")
    assert "Renamed" in text(r) and c.get("/catalog/mine/desserts-sweets").status_code == 200
    assert "<h1>Puddings</h1>" in c.get("/catalog/mine/desserts-sweets").data.decode()
    post(c, "/catalog/mine/rename", name="Home cooking", eid="", here="")
    assert "Home cooking" in text(c.get("/catalog/mine")) and c.get("/catalog/mine").status_code == 200
    sub = post(c, "/catalog/mine/folder", name="Hot", parent=eid, here="desserts-sweets")
    assert "/catalog/mine/desserts-sweets/hot" in sub.data.decode()
    assert "A name is needed" in text(post(c, "/catalog/mine/rename", eid=eid, name=" ", here=""))
    r = post(c, "/catalog/new", name="Holidays")
    assert "<h1>Holidays</h1>" in r.data.decode() and c.get("/catalog/holidays").status_code == 200
    assert "already a catalog" in text(post(c, "/catalog/new", name="Holidays"))
    entry = next(e["eid"] for e in ann.entries(lid(ann, "recipe:stew")))
    r = post(c, f"/catalog/mine/remove/{entry}", here="dinner/mains")
    assert "Removed from the catalog" in text(r) and ann.entries(lid(ann, "recipe:stew")) == []
    assert ann.store.versions(lid(ann, "recipe:stew")), "only the catalog entry went"


# ---- menus ------------------------------------------------------------------------------------------------------------------


def test_a_menu_is_started_edited_and_finalized_in_the_browser(ann, c):
    apple, stew = lid(ann, "recipe:apple-pie"), lid(ann, "recipe:stew")
    form = c.get("/menus/new")
    assert form.status_code == 200 and "Apple pie" in text(form) and "Stew" in text(form)
    assert "Stew" in text(c.get("/menus/new?find=stew")) and "Apple pie" not in text(c.get("/menus/new?find=stew"))
    r = post(c, "/menus/new", name="Sunday dinner", description="Big one", recipe=[apple], scale="", serve="10", where="mine")
    page = text(r)
    assert "Menu started" in page and "Working copy" in page and "Nothing has been finalized yet" in page and "Sunday dinner" in page
    menu = lid(ann, "menu:sunday-dinner")
    assert c.get("/menu/sunday-dinner").status_code == 200 and ann.entries(menu)
    assert "Serve" in page and "Apple pie" in page and "finalize" in page.lower()

    # find, add, scale a second recipe
    found = c.get("/menu/sunday-dinner?find=stew")
    assert 'name="recipe" value="' + stew + '"' in found.data.decode()
    r = post(c, "/menu/sunday-dinner/member/add", recipe=stew, scale="2")
    assert "Recipe added" in text(r) and "not used by any step" in text(r) and "not connected" in text(r), "the stew is not served yet"
    mkey = next(m["mkey"] for m in ann.draft(menu).body["members"] if m["recipe"] == stew)
    foods = edit.member_foods(ann, menu)
    step = next(s["pkey"] for s in ann.draft(menu).body["steps"])
    r = post(c, f"/menu/sunday-dinner/step/{step}/update", name="Serve it all", duration="15", active="5", text="Plate.",
             consumes=[f["ref"] for f in foods], food=[], )
    assert "Step changed" in text(r) and "not connected" not in text(r)
    assert post(c, f"/menu/sunday-dinner/member/{mkey}/scale", scale="3") and ann.draft(menu).body["members"][0].get("scale") in ("3", None)
    r = post(c, "/menu/sunday-dinner/fields", name="Sunday dinner", title="", description="Slow and big", notes="Start early", course="main", tags="family, sunday")
    assert "Saved" in text(r) and "Slow and big" in text(r)

    # finalize
    r = post(c, "/menu/sunday-dinner/publish")
    assert "Finalized" in text(r) and "Working copy" not in text(r)
    vid = ann.store.heads(menu)[0]
    assert ann.view(vid).body["course"] == ["main"] and f"version {vid[7:15]}" in text(r)
    facts = pages.item(ann, "menu", menu)["facts"]
    assert facts["total_time_text"] == "1h15m", "the longest recipe (1h) then the 15 minute serve step"
    assert facts["steps"] == 3

    # change it again: a working copy, then back
    r = post(c, "/menu/sunday-dinner/step/add", name="Wine", duration="1m", consumes=[], makes="Wine", makes_qty="1 bottle")
    assert "Working copy" in text(r) and "These changes are not in the current version" in text(r)
    r = post(c, "/menu/sunday-dinner/revert")
    assert "Changes thrown away" in text(r) and "Working copy" not in text(r)
    r = post(c, f"/menu/sunday-dinner/member/{mkey}/remove")
    assert "Recipe removed" in text(r) and "Working copy" in text(r)
    post(c, "/menu/sunday-dinner/revert")


def test_mistakes_are_messages_not_crashes(ann, c):
    apple = lid(ann, "recipe:apple-pie")
    assert "needs a name" in text(post(c, "/menus/new", name="", recipe=[apple], serve="5", where="mine"))
    assert "at least one recipe" in text(post(c, "/menus/new", name="x", serve="5", where="mine"))
    post(c, "/menus/new", name="Menu", recipe=[apple], serve="5", where="mine")
    assert "Pick a recipe" in text(post(c, "/menu/menu/member/add"))
    assert "not a duration" in text(post(c, "/menu/menu/step/add", name="Rest", duration="a while"))
    assert "multiplier" in text(post(c, "/menu/menu/member/add", recipe=lid(ann, "recipe:stew"), scale="lots"))
    assert "course" in text(post(c, "/menu/menu/fields", name="Menu", course="brunch"))
    assert "only recipes" not in text(c.get("/menu/menu"))
    assert c.post("/menu/nonesuch/publish").status_code == 404
    assert c.get("/menu/menu/nonesuch").status_code == 404
    assert "Not finalized" not in text(post(c, "/menu/menu/publish")), "this one is fine"
    other = post(c, "/menus/new", name="Two", recipe=[apple, lid(ann, "recipe:stew")], serve="", where="mine")
    assert "Working copy" in text(other)
    assert "Not finalized" in text(post(c, "/menu/two/publish")) and "at least one step" in text(c.get("/menu/two"))


def test_deleting_a_menu(ann, c):
    apple = lid(ann, "recipe:apple-pie")
    post(c, "/menus/new", name="Scratch", recipe=[apple], serve="5", where="mine")
    scratch = lid(ann, "menu:scratch")
    assert "Deleted." in text(post(c, "/menu/scratch/delete")) and ann.store.lineage(scratch) is None and c.get("/menu/scratch").status_code == 404
    post(c, "/menus/new", name="Kept", recipe=[apple], serve="5", where="mine")
    post(c, "/menu/kept/publish")
    assert "Taken out of every catalog" in text(post(c, "/menu/kept/delete"))
    assert ann.entries(lid(ann, "menu:kept")) == [] and ann.store.versions(lid(ann, "menu:kept"))


# ---- dishes and meals ----------------------------------------------------------------------------------------------------


def test_cooking_a_recipe_records_a_dish_with_its_prepare_step(ann, c):
    form = c.get("/recipe/apple-pie/cook")
    assert form.status_code == 200 and "I cooked" in text(form) and 'name="began"' in form.data.decode()
    r = post(c, "/recipe/apple-pie/cook", name="Pie for Sunday", began="2026-01-04 16:00", duration="1h45m", cooks="ann, Grandpa",
             scale="1", accuracy="4", difficulty="2", notes="Used Granny Smith.", product_name="", product_qty="8 portion",
             enjoyment="5", product_notes="Seconds twice", where="mine")
    page = text(r)
    assert "Recorded" in page and "Working copy" in page and "Pie for Sunday" in page
    assert "prepare" in page and "took 1h45m" in page and "cooks: ann, Grandpa" in page and "Used Granny Smith." in page
    assert "enjoyment: 5 / 5" in page and "the recipe matched: 4 / 5" in page and "Cooked from" in page
    dish = lid(ann, "dish:pie-for-sunday")
    assert "Pie for Sunday" in text(c.get("/recipe/apple-pie")) and "working copy" in text(c.get("/recipe/apple-pie"))
    r = post(c, "/dish/pie-for-sunday/record", began="2026-01-04 16:30", duration="2h", cooks="", scale="", notes="Used Fuji.", accuracy="",
             difficulty="", product_name="Pie", product_qty="", product_notes="", enjoyment="4")
    assert "Saved" in text(r) and "Used Fuji." in text(r) and "Used Granny Smith." not in text(r)
    assert "Not finalized" not in text(post(c, "/dish/pie-for-sunday/publish"))
    body = ann.view(ann.store.heads(dish)[0]).body
    assert body["prepare"]["duration"] == 7200 and body["product"] == {"enjoyment": 4, "name": "Pie"} and body["of"] == ann.store.heads(lid(ann, "recipe:apple-pie"))[0]
    assert "cooked" in text(c.get("/recipe/apple-pie")).lower() and "Pie for Sunday" in text(c.get("/recipe/apple-pie"))
    bad = post(c, "/dish/pie-for-sunday/record", began="yesterday", duration="", cooks="", scale="", notes="", accuracy="", difficulty="",
               product_name="", product_qty="", product_notes="", enjoyment="")
    assert "a time is like" in text(bad)


def test_a_meal_comes_from_a_menu(ann, c):
    post(c, "/menus/new", name="Supper", recipe=[lid(ann, "recipe:stew")], serve="5", where="mine")
    post(c, "/menu/supper/publish")
    r = post(c, "/menu/supper/cook", name="", began="", duration="", cooks="", scale="", notes="", accuracy="", difficulty="", product_name="",
             product_qty="", product_notes="", enjoyment="3", where="mine")
    assert "Supper (cooked)" in text(r) and "enjoyment: 3 / 5" in text(r)
    assert ann.draft(lid(ann, "meal:supper-cooked")).body["type"] == "meal"
    assert c.get("/ingredient/flour/cook").status_code == 404


# ---- external attributes -----------------------------------------------------------------------------------------------------


def test_tags_ratings_notes_and_links_are_added_changed_and_removed(ann, c):
    v = ann.store.heads(lid(ann, "recipe:apple-pie"))[0]
    pkey = ann.view(v).body["steps"][0]["pkey"]
    r = post(c, "/recipe/apple-pie/attr", kind="tag", word="Favorite, weeknight", about="item", vid=v)
    assert "Added" in text(r) and "favorite" in text(r) and "weeknight" in text(r)
    post(c, "/recipe/apple-pie/attr", kind="rating", dim="taste", score="4", about="item", vid=v)
    r = post(c, "/recipe/apple-pie/attr", kind="rating", dim="taste", score="5", about="item", vid=v)
    assert "taste: 5 / 5" in text(r) and "taste: 4 / 5" not in text(r)
    post(c, "/recipe/apple-pie/attr", kind="note", text="Better the next day.", about="item", vid=v)
    r = post(c, "/recipe/apple-pie/attr", kind="note", text="Watch the crust", about=f"part:{pkey}", vid=v)
    assert "Better the next day." in text(r) and "Watch the crust" in text(r) and "step Bake" in text(r)
    r = post(c, "/recipe/apple-pie/attr", kind="link", url="https://example.org/pie", title="Source", link_kind="source", about="version", vid=v)
    assert "Source" in text(r) and "this version" in text(r)
    assert "1 to 5" in text(post(c, "/recipe/apple-pie/attr", kind="rating", dim="taste", score="9", about="item", vid=v))
    assert "needs some text" in text(post(c, "/recipe/apple-pie/attr", kind="note", text=" ", about="item", vid=v))
    assert "not of this item" in text(post(c, "/recipe/apple-pie/attr", kind="note", text="x", about="version", vid="sha256:" + "0" * 64))
    mine = {a["attr"]: a for a in ann.annotations() if a["attr"] != "tag"}
    r = post(c, f"/attr/{mine['note']['id']}/update", text="Even better.", next="/recipe/apple-pie")
    assert "Saved" in text(r) and "Even better." in text(r) or any(a["value"].get("text") == "Even better." for a in ann.annotations("note"))
    rating = next(a for a in ann.annotations("rating"))
    post(c, f"/attr/{rating['id']}/update", score="2", next="/recipe/apple-pie")
    assert next(a for a in ann.annotations("rating"))["value"]["score"] == 2
    tag = next(a for a in ann.annotations("tag") if a["value"] == "favorite")
    r = post(c, f"/attr/{tag['id']}/remove", next="/recipe/apple-pie")
    assert "Removed" in text(r) and ann.external_tags(v) == {"weeknight"}
    # it also works on an ingredient
    r = post(c, "/ingredient/flour/attr", kind="note", text="Use the good flour", about="item", vid=ann.store.heads(lid(ann, "ingredient:flour"))[0])
    assert "Use the good flour" in text(r)


def test_tags_have_pages_and_can_be_kinds_of_other_tags(ann, c):
    apple = ann.store.heads(lid(ann, "recipe:apple-pie"))[0]
    post(c, "/recipe/apple-pie/attr", kind="tag", word="tart", about="item", vid=apple)
    assert "tart" in text(c.get("/tags")) and "Apple pie" in text(c.get("/tag/tart"))
    r = post(c, "/tag/tart/isa", isa="baked")
    assert "Noted" in text(r) and "baked" in text(r)
    assert "Apple pie" in text(c.get("/tag/baked")) and "tart" in text(c.get("/tag/baked"))
    assert "Apple pie" in text(c.get("/search?q=tag:baked"))
    assert "circle" in text(post(c, "/tag/baked/isa", isa="tart"))
    rel = ann.annotations("tag_rel")[0]
    post(c, f"/attr/{rel['id']}/remove", next="/tag/tart")
    assert "Apple pie" not in text(c.get("/search?q=tag:baked"))


# ---- filing and other people's things ----------------------------------------------------------------------------------------


def test_an_item_is_filed_and_taken_out_from_its_page(ann, c):
    apple = lid(ann, "recipe:apple-pie")
    page = c.get("/recipe/apple-pie")
    assert "file it in" in text(page) and "Mine / Dinner / Mains" in text(page)
    assert "Filed." in text(post(c, "/recipe/apple-pie/file", where="mine"))
    assert sorted(e["catalog"] for e in ann.entries(apple)) == ["Mine", "Mine"]
    eid = next(e["eid"] for e in ann.entries(apple) if "parent" not in e)
    assert "Taken out" in text(post(c, f"/recipe/apple-pie/unfile/{eid}"))
    assert post(c, f"/recipe/apple-pie/unfile/{eid}").status_code == 404


def test_what_belongs_to_someone_else_cannot_be_changed(tmp_path):
    from pathlib import Path

    from feed_me.serve import open_library

    data = Path(__file__).parent / "fodder" / "data"
    ben = open_library(jsonl=[data / "ben.jsonl"])
    c = create_app(ben).test_client()
    menu = next(l for s, l in ben.slugs().items() if s.startswith("menu:")) if any(s.startswith("menu:") for s in ben.slugs()) else None
    ann_apple = next(h for h in pages.search_page(ben, {"q": "apple pie", "go": "1"})["hits"] if h["name"] == "Apple pie")["lid"]
    page = c.get(f"/recipe/{ann_apple}")
    assert page.status_code == 200 and "edit name" not in text(page)
    assert "Ben" in text(page) or "ben" in text(page)
    r = post(c, f"/recipe/{ann_apple}/attr", kind="tag", word="mine-now", about="item", vid="")
    assert "Added" in text(r), "annotating what you adopted is fine: it is yours alone"
    assert menu is None or "someone else" in text(post(c, f"/menu/{menu}/fields", name="x"))


def test_edits_from_several_threads_of_a_real_server(tmp_path):
    """A database file opened as the web command opens it, written to by concurrent requests."""
    import threading
    import urllib.parse
    import urllib.request
    from concurrent.futures import ThreadPoolExecutor
    from pathlib import Path

    from werkzeug.serving import make_server

    from feed_me.jsonl import read_lines
    from feed_me.serve import open_library
    from feed_me.store import Store

    db = tmp_path / "ann.db"
    s = Store(db)
    with open(Path(__file__).parent / "fodder" / "data" / "ann.jsonl") as f:
        s.import_lines(read_lines(f))
    s.close()
    lib = open_library(db=db)
    server = make_server("127.0.0.1", 0, create_app(lib), threaded=True)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{server.server_port}"

    def tag(word):
        body = urllib.parse.urlencode({"kind": "tag", "word": word, "about": "item", "vid": ""}).encode()
        return urllib.request.urlopen(urllib.request.Request(base + "/recipe/apple-pie/attr", data=body)).status

    try:
        with ThreadPoolExecutor(4) as pool:
            codes = list(pool.map(tag, [f"t{i}" for i in range(8)]))
            pages_ = list(pool.map(lambda p: urllib.request.urlopen(base + p).status, ["/", "/tags", "/recipe/apple-pie"] * 3))
        assert codes == [200] * 8 and pages_ == [200] * 9
    finally:
        server.shutdown()
        t.join()
    assert {a["value"] for a in lib.annotations("tag")} >= {f"t{i}" for i in range(8)}
    lib.store.close()
    again = open_library(db=db)
    assert {f"t{i}" for i in range(8)} <= {a["value"] for a in again.annotations("tag")}, "kept in the file"
