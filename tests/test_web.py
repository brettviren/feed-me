"""The browsing pages: what they contain (feed_me.pages), and that the HTML views render it and link to each other."""

import json
import re
from pathlib import Path

import pytest
from click.testing import CliRunner

from feed_me import pages
from feed_me.canon import vid_of
from feed_me.cli import cli
from feed_me.serve import OpenError, open_library
from feed_me.web import create_app

DATA = Path(__file__).parent / "fodder" / "data"
IMPORT = Path(__file__).parent / "fodder" / "import" / "feed-me.jsonl"


@pytest.fixture(scope="module")
def ann():
    return open_library(jsonl=[DATA / "ann.jsonl"])


@pytest.fixture(scope="module")
def ben():
    return open_library(jsonl=[DATA / "ben.jsonl"])


@pytest.fixture(scope="module")
def imported():
    return open_library(jsonl=[IMPORT])


def client(lib):
    return create_app(lib).test_client()


def text(response) -> str:
    html = re.sub(r"<style.*?</style>", "", response.data.decode(), flags=re.S)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


def links(response) -> list[str]:
    return [h.replace("&amp;", "&") for h in re.findall(r'href="(/[^"]*)"', response.data.decode())]


# ---- what pages contain ---------------------------------------------------------------------------------------------------


def test_the_home_page_lists_catalogs_and_counts(ann):
    h = pages.home(ann)
    assert h["handle"] == "ann" and h["counts"] == {"recipe": 2, "menu": 1, "dish": 1, "ingredient": 7, "equipment": 3}
    (cat,) = h["catalogs"]
    assert cat["name"] == "Mine" and cat["entries"] == 4 and cat["folders"] == 3


def test_a_catalog_is_a_tree_of_folders_and_entries(ann):
    cat = pages.catalog(ann, pages.home(ann)["catalogs"][0]["id"])
    top = {n["name"]: n for n in cat["tree"]}
    assert [n["name"] for n in cat["tree"]] == ["Dessert", "Weeknight"], "folders first, by name"
    assert [c["name"] for c in top["Dessert"]["children"]][0] == "Cooked", "folders nest"
    assert {c["name"] for c in top["Dessert"]["children"]} >= {"Apple pie"}
    assert cat["total"] == 4 and pages.catalog(ann, "nope") is None


def test_a_recipe_page_has_the_graph_the_facts_and_the_links(ann):
    p = pages.item(ann, "recipe", "apple-pie")
    assert p["name"] == "Apple pie" and p["is_head"] and p["mine"] and p["author"]["handle"] == "ann"
    assert [(i["name"], i["qty"]) for i in p["ingredients"]] == [("Apple", "4"), ("Flour", "250 g"), ("Butter", "125 g"), ("Sugar", "100 g")]
    assert all(i["lid"] and i["vid"] for i in p["ingredients"])
    assert [e["name"] for e in p["equipment"]] == ["Oven", "Pie pan"]
    assert p["equipment"][0]["states"] == [{"temp_c": "200"}]
    assert [s["name"] for s in p["steps"] if not s["auto"]] == ["Preheat", "Crust", "Filling", "Bake"]
    assert p["facts"]["diet"] == "vegetarian" and p["facts"]["allergens"] == ["gluten", "milk", "wheat"]
    assert p["facts"]["total_time"] > 0 and p["facts"]["portions"] == "8"
    assert len(p["history"]) == 2 and sum(h["current"] for h in p["history"]) == 1
    assert [(f["catalog"], f["path"]) for f in p["filed"]] == [("Mine", "Dessert")]
    assert any(a["attr"] == "tag" for a in p["annotations"]), "Ann's private tag"


def test_an_older_version_is_shown_as_older(ann):
    lid = ann.slugs()["recipe:apple-pie"]
    old = min(ann.store.versions(lid), key=lambda v: len(ann.ancestors(v)))
    p = pages.item(ann, "recipe", lid, old)
    assert p["vid"] == old and not p["is_head"] and p["heads"] != [old]
    assert pages.item(ann, "recipe", lid, "sha256:" + "0" * 64) is None
    assert pages.item(ann, "recipe", ann.slugs()["recipe:aloo-gobi"], old) is None, "a version of another lineage"


def test_references_are_by_lineage_or_slug_and_must_be_the_right_type(ann):
    lid = ann.slugs()["recipe:apple-pie"]
    assert pages.item(ann, "recipe", lid)["lid"] == pages.item(ann, "recipe", "apple-pie")["lid"] == lid
    assert pages.item(ann, "ingredient", lid) is None and pages.item(ann, "recipe", "nonesuch") is None


def test_an_ingredient_page_lists_what_uses_it_and_what_is_treated_as_the_same(ben):
    p = pages.item(ben, "ingredient", "apples")
    assert [e["name"] for e in p["equivalents"]] == ["Apple"]
    assert sorted(u["name"] for u in p["used_by"]) == ["Apple pie", "Dutch apple pie", "Vegan apple pie"]
    assert p["fields"]["aisle"] == "produce"
    flour = pages.item(ben, "ingredient", "flour")
    assert flour["fields"] == {"aisle": "baking"} and [e["name"] for e in flour["equivalents"]] == ["Flour"]
    anns = pages.item(ben, "ingredient", flour["equivalents"][0]["lid"])
    assert anns["fields"]["allergens"] == ["gluten", "wheat"] and anns["fields"]["density"] == "0.53" and anns["author"]["uid"] != ben.uid
    pan = pages.item(ben, "equipment", "pie-pan")
    assert pan["fields"]["capacity"] == 1 and pan["used_by"]


def test_a_variant_page_knows_where_it_came_from(ben):
    vegan = pages.item(ben, "recipe", "vegan-pie")
    assert [o["name"] for o in vegan["derived_from"]] == ["Apple pie"]
    ann_pie = next(r for r in pages.search_page(ben, {"q": "apple pie", "go": "1"})["hits"] if r["name"] == "Apple pie")
    assert [v["name"] for v in pages.item(ben, "recipe", ann_pie["lid"])["variants"]] == ["Vegan apple pie"]


def test_menus_and_dishes_link_to_their_parts(ann):
    menu = pages.item(ann, "menu", next(iter(l for s, l in ann.slugs().items() if s.startswith("menu:"))))
    assert sorted(m["name"] for m in menu["members"]) == ["Aloo gobi", "Apple pie"]
    dish = pages.item(ann, "dish", next(iter(l for s, l in ann.slugs().items() if s.startswith("dish:"))))
    assert dish["of"]["name"] == "Apple pie" and dish["of"]["vid"]


# ---- the HTML -------------------------------------------------------------------------------------------------------------


def test_the_home_page_links_to_catalogs_and_search(ann):
    r = client(ann).get("/")
    t = text(r)
    assert r.status_code == 200 and "ann's library" in t and "Mine" in t and "4 entries, 3 folders" in t
    assert any(link.startswith("/catalog/") for link in links(r)) and "/search?q=course:dessert" in " ".join(links(r))


def test_browsing_catalog_to_recipe_to_ingredient_and_back(ann):
    c = client(ann)
    cat = next(l for l in links(c.get("/")) if l.startswith("/catalog/"))
    page = c.get(cat)
    t = text(page)
    assert "Dessert" in t and "Weeknight" in t and "Apple pie" in t and "Aloo gobi" in t
    recipe = next(l for l in links(page) if l.startswith("/recipe/") and "Apple pie" in text(c.get(l)))
    r = c.get(recipe)
    t = text(r)
    assert "Apple pie" in t and "Total time" in t and "250 g" in t and "Flour" in t and "Preheat" in t and "temp_c=200" in t
    ingredient = next(l for l in links(r) if l.startswith("/ingredient/"))
    back = c.get(ingredient)
    assert "Used in" in text(back) and "Apple pie" in text(back), "the ingredient page lists the recipe it came from"
    assert any(l.startswith(recipe.split("?")[0]) for l in links(back))
    equipment = next(l for l in links(r) if l.startswith("/equipment/"))
    assert c.get(equipment).status_code == 200


def test_every_link_the_views_make_leads_somewhere(ben):
    c = client(ben)
    seen, todo = set(), ["/"]
    while todo:
        url = todo.pop()
        if url in seen:
            continue
        seen.add(url)
        r = c.get(url, follow_redirects=True)
        assert r.status_code == 200, url
        todo += [l for l in links(r) if not l.startswith("/raw/")]
    assert len(seen) > 40, "the crawl reached recipes, ingredients, equipment, versions, searches"


def test_the_raw_view_is_the_stored_body_and_its_hash(ann):
    r = client(ann).get("/raw/recipe/apple-pie")
    d = json.loads(r.data)
    assert r.mimetype == "application/json" and vid_of(d["body"]) == d["id"]


def test_unknown_things_are_404s(ann):
    c = client(ann)
    for url in ("/recipe/nonesuch", "/catalog/nope", "/version/sha256:" + "0" * 64, "/ingredient/" + ann.slugs()["recipe:apple-pie"],
                "/raw/recipe/nonesuch", "/elsewhere"):
        assert c.get(url).status_code == 404, url
    assert "Not found" in text(c.get("/recipe/nonesuch"))


def test_a_version_link_redirects_to_its_item(ann):
    lid = ann.slugs()["recipe:apple-pie"]
    vid = ann.store.versions(lid)[0]
    r = client(ann).get(f"/version/{vid}")
    assert r.status_code == 302 and f"/recipe/{lid}" in r.headers["Location"] and vid in r.headers["Location"]


def test_the_search_page_shows_results_what_was_understood_and_why(ann):
    r = client(ann).get("/search?q=butter+course:dessert")
    t = text(r)
    assert "1 result" in t and "Apple pie" in t and "uses ingredient Butter" in t and "keywords: butter" in t and "course: dessert" in t
    assert any(l.startswith("/recipe/") for l in links(r))


def test_the_search_form_fields_extend_the_query(ben):
    r = client(ben).get("/search?q=pie&diet=vegan&max_minutes=120&exclude=butter&go=1")
    t = text(r)
    assert "Dutch apple pie" in t and "Vegan apple pie" in t and "2 results" in t
    assert "diet:vegan" in t and "does not use: butter" in t
    assert 'value="pie"' in r.data.decode() and '<option selected>vegan</option>' in r.data.decode()


def test_search_warns_instead_of_failing(ann):
    t = text(client(ann).get("/search?q=ingredient:zzz+diet:keto&max_minutes=soon&go=1"))
    assert "no ingredient named" in t and "keto" in t and "not a number" in t and "0 results" in t


def test_the_search_page_without_a_query_explains_itself(ann):
    t = text(client(ann).get("/search"))
    assert "Constraints:" in t and "result" not in t.split("Constraints:")[0]


def test_what_the_user_typed_is_escaped_and_no_page_runs_script(ann):
    c = client(ann)
    r = c.get("/search?q=%3Cscript%3Ealert(1)%3C/script%3E+%22%3Cb%3E&go=1")
    assert b"<script" not in r.data and b"&lt;script&gt;" in r.data
    for url in ("/", "/search", "/recipe/apple-pie", "/ingredient/flour"):
        assert b"<script" not in c.get(url).data, url


def test_imported_recipes_show_their_notes_and_written_words(imported):
    c = client(imported)
    hit = next(h for h in pages.search_page(imported, {"q": "almond cakes", "go": "1"})["hits"])
    r = c.get(f"/recipe/{hit['lid']}")
    t = text(r)
    assert "1h" in t and "oven" in t.lower() and "Imported from The Japanese Kitchen" in t and "Chinese-Japanese Cook Book" in t
    assert "archive.org" in r.data.decode()
    cabbage = next(h for h in pages.search_page(imported, {"q": "cabbage", "go": "1"})["hits"] if "Amati" in h["name"])
    t = text(c.get(f"/recipe/{cabbage['lid']}"))
    assert "to taste" in t and "amount from the directions" in t


def test_the_imported_library_can_be_browsed_by_tag_and_culture(imported):
    c = client(imported)
    assert "Almond Cakes" in text(c.get("/search?q=culture:japan"))
    first_tag = pages.home(imported)["tags"][0][0]
    assert f"/tag/{first_tag}" in links(c.get("/"))
    assert f"/search?q=tag:{first_tag}" in links(c.get(f"/tag/{first_tag}"))


# ---- opening a library and the commands ---------------------------------------------------------------------------------------


def test_a_library_needs_a_user_when_there_are_several():
    with pytest.raises(OpenError, match="several users"):
        open_library(jsonl=[DATA / "ann.jsonl", DATA / "ben.jsonl"])
    both = open_library(jsonl=[DATA / "ann.jsonl", DATA / "ben.jsonl"], user="ben")
    assert pages.home(both)["handle"] == "ben"
    with pytest.raises(OpenError, match="no user"):
        open_library(jsonl=[DATA / "ann.jsonl"], user="zed")
    with pytest.raises(OpenError, match="not both"):
        open_library(db=Path("x"), jsonl=[DATA / "ann.jsonl"])


def test_the_search_command(tmp_path):
    r = CliRunner().invoke(cli, ["search", "--jsonl", str(DATA / "ann.jsonl"), "course:dessert", "time>=1h"])
    assert r.exit_code == 0 and "Apple pie" in r.output and "vegetarian" in r.output
    r = CliRunner().invoke(cli, ["search", "--jsonl", str(DATA / "ann.jsonl"), "ingredient:zzz"])
    assert r.exit_code == 0 and "warning: no ingredient named 'zzz'" in r.output and "0 result(s)" in r.output
    r = CliRunner().invoke(cli, ["search", "--jsonl", str(DATA / "ann.jsonl"), "--jsonl", str(DATA / "ben.jsonl"), "pie"])
    assert r.exit_code == 2 and "choose one with --user" in r.output


def test_a_database_file_can_be_browsed(tmp_path):
    from feed_me.store import Store

    path = tmp_path / "ann.db"
    s = Store(path)
    from feed_me.jsonl import read_lines
    with open(DATA / "ann.jsonl") as f:
        s.import_lines(read_lines(f))
    s.close()
    lib = open_library(db=path)
    assert client(lib).get("/recipe/apple-pie").status_code == 200


def test_the_web_command_is_documented():
    r = CliRunner().invoke(cli, ["web", "--help"])
    assert r.exit_code == 0 and "--port" in r.output and "--jsonl" in r.output and "--user" in r.output


def test_a_server_answers_from_its_own_threads(ann):
    """The library is opened in one thread and a real server answers in others (the test client alone never showed this)."""
    import threading
    import urllib.request
    from concurrent.futures import ThreadPoolExecutor

    from werkzeug.serving import make_server

    server = make_server("127.0.0.1", 0, create_app(ann), threaded=True)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        paths = ["/", "/search?q=apple", "/recipe/apple-pie", "/search?q=pie+course:dessert"] * 4
        with ThreadPoolExecutor(4) as pool:
            codes = list(pool.map(lambda p: urllib.request.urlopen(base + p).status, paths))
        assert codes == [200] * len(paths)
    finally:
        server.shutdown()
        t.join()


def test_search_arguments_need_no_quoting_but_angle_brackets():
    args = ["search", "--jsonl", str(DATA / "ann.jsonl"), "apple", "course:dessert", "-ingredient:cinnamon", "time<2h"]
    r = CliRunner().invoke(cli, args)
    assert r.exit_code == 0 and "Apple pie" in r.output and "does not use: cinnamon" in r.output


def test_a_search_that_finds_nothing_says_which_part_to_blame(ann):
    r = CliRunner().invoke(cli, ["search", "--jsonl", str(DATA / "ann.jsonl"), "apple", "tag:dessert", "-ingredient:butter"])
    assert r.exit_code == 0 and "0 result(s)" in r.output
    assert "'dessert' is a course, not a tag: try course:dessert" in r.output
    assert "tag:dessert: 0 alone" in r.output and "apple: 1 alone" in r.output
    page = client(ann).get("/search?q=apple+tag:dessert+-ingredient:butter")
    assert "0 on its own" in text(page) and "is a course, not a tag" in text(page)
    assert pages.search_page(ann, {"q": "apple course:dessert"})["relaxed"] == []
