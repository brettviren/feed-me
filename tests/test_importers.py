"""Importers: parsing the two source formats, interpreting recipes, and getting valid, repeatable, round-trippable JSONL."""

import io
import json
from fractions import Fraction
from pathlib import Path

import pytest
from click.testing import CliRunner

import import_fodder
from feed_me import jsonl
from feed_me.cli import cli
from feed_me.env import Env
from feed_me.importers import IMPORTER_UID, Importer, archive, lexicon, times
from feed_me.importers import mealmaster as mm
from feed_me.importers.amounts import split_amount
from feed_me.importers.interpret import amount_in_directions, display_name
from feed_me.jsonl import dumps_line
from feed_me.store import Store

FODDER = Path(__file__).parent / "fodder" / "import"
ARCHIVE = FODDER / "open-recipe-archive.jsonl"
ANYMEAL = FODDER / "anymeal.mm"


def q(text):
    qty, rest = split_amount(text)
    return (None if qty is None else (str(qty.v), qty.u, qty.approx), rest)


# ---- amounts, names, times --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("text,expect", [
    ("two cupfuls of rice flour", (("2", "cup", False), "rice flour")),
    ("one and one half cupfuls of powdered sugar", (("3/2", "cup", False), "powdered sugar")),
    ("half a cupful of blanched almonds", (("1/2", "cup", False), "blanched almonds")),
    ("a quarter of a cupful of almond oil", (("1/4", "cup", False), "almond oil")),
    ("two and a half pounds beef", (("5/2", "lb", False), "beef")),
    ("three quarters pound sugar", (("3/4", "lb", False), "sugar")),
    ("1 1/2 cups flour", (("3/2", "cup", False), "flour")),
    ("¼ cup milk", (("1/4", "cup", False), "milk")),
    ("1-1/2 tsp salt", (("3/2", "tsp", False), "salt")),
    ("1 pound 2 ounces white sugar", (("18", "oz", False), "white sugar")),
    ("1 gill Milk", (("4", "fl_oz", False), "Milk")),
    ("1 T butter", (("1", "tbsp", False), "butter")),
    ("250g flour", (("250", "g", False), "flour")),
    ("a dozen eggs", (("12", "each", False), "eggs")),
    ("two eggs", (("2", "each", False), "eggs")),
    ("a pinch of salt", (("1", "pinch", False), "salt")),
    ("2-3 cups water", (("2", "cup", True), "water")),  # a range keeps its first end and says so
    ("1/3 cup oil", (("1/3", "cup", True), "oil")),  # not exact in decimal: flagged
    ("a scant tablespoonful of chopped onion", (("1", "tbsp", True), "chopped onion")),
    ("a little salt", (("1", "to_taste", True), "salt")),
    ("salt", (None, "salt")),
    ("small hard cabbage", (None, "small hard cabbage")),
])
def test_amounts_are_read_from_prose(text, expect):
    assert q(text) == expect


def test_a_quantity_is_written_as_an_exact_decimal_string():
    assert split_amount("1/4 cup milk")[0].as_dict() == {"v": "0.25", "u": "cup"}
    assert split_amount("1/3 cup oil")[0].as_dict() == {"v": "0.333", "u": "cup"}
    assert split_amount("250 g flour")[0].as_dict() == {"v": "250", "u": "g"}


@pytest.mark.parametrize("text,seconds", [
    ("simmer for twenty minutes", [1200]),
    ("bake one hour in a moderate oven", [3600]),
    ("cook 20 to 25 minutes, stir every 5 minutes", [1500]),  # a range takes its upper end; "every 5 minutes" is a rate
    ("let stand half an hour, then an hour", [1800, 3600]),
    ("chill 1 1/2 hours", [5400]),
    ("no time here", []),
])
def test_stated_times_are_found(text, seconds):
    assert times.durations(text) == seconds


@pytest.mark.parametrize("text,celsius", [
    ("bake at 350 degrees F", 177), ("preheat to 350°F", 177), ("oven 180 C", 180), ("400 degrees", 204),
    ("300 g of flour", None), ("cook 350 grams", None),
])
def test_oven_temperatures_are_read_and_converted(text, celsius):
    assert times.oven_temp_c(text) == celsius


@pytest.mark.parametrize("text,name,notes", [
    ("chopped almonds", "almonds", ["chopped"]),
    ("Egg; beaten", "egg", ["beaten"]),
    ("onions, chopped fine", "onions", ["chopped fine"]),
    ("Tumeric -- ground", "tumeric", ["ground"]),
    ("salt & pepper to taste", "salt & pepper", ["to taste"]),
    ("tomatoes (14 oz)", "tomatoes", ["14 oz"]),
    ("large green tomatoes", "green tomatoes", ["large"]),
])
def test_names_are_separated_from_what_is_said_about_them(text, name, notes):
    assert lexicon.split_name(text) == (name, notes)


def test_equivalent_spellings_are_one_ingredient():
    key = lexicon.ingredient_key
    assert key("Tomatoes") == key("tomato") == key("TOMATO.")
    assert key("egg") != key("egg white")


def test_names_show_in_the_singular():
    assert [display_name(n) for n in ("eggs", "bay leaves", "molasses", "tomatoes", "loaves")] == \
        ["egg", "bay leaf", "molasses", "tomato", "loaf"]


@pytest.mark.parametrize("name,aisle", [("peanut butter", "condiments"), ("butter", "dairy"), ("rice flour", "grains"),
                                         ("bell pepper", "produce"), ("black pepper", "spices"), ("unobtainium", "other")])
def test_aisles_are_guessed_and_default_to_other(name, aisle):
    assert lexicon.aisle_of(name) == aisle


def test_equipment_is_found_by_the_words_that_name_it():
    found = lexicon.equipment_in("Heat a frying pan; mix in a large bowl; bake in a moderate oven, then refrigerate.")
    assert found == ["oven", "skillet", "mixing bowl", "refrigerator"]
    assert lexicon.equipment_in("Stir in a dutch oven") == ["dutch oven"]
    assert lexicon.equipment_in("Stir with a spoon") == []


def test_an_amount_missing_from_the_ingredient_list_is_found_in_the_directions():
    d = "Place in frying pan one tablespoonful of goma oil. Finally add half a teaspoon of goma seeds."
    assert amount_in_directions("goma oil", d).as_dict() == {"v": "1", "u": "tbsp"}
    assert amount_in_directions("goma seed", d).as_dict() == {"v": "0.5", "u": "tsp"}  # the longest phrase wins
    assert amount_in_directions("salt", d) is None


# ---- Meal-Master ------------------------------------------------------------------------------------------------------


def mm_recipes():
    return {r.title: r for r in mm.parse_file(ANYMEAL)}


def test_the_whole_fodder_file_parses_and_identical_recipes_share_a_key():
    rs = list(mm.parse_file(ANYMEAL))
    assert len(rs) == 11
    zucchini = [r for r in rs if "zucchini" in r.title.lower()]
    assert len(zucchini) == 2 and zucchini[0].key == zucchini[1].key and zucchini[0].title != zucchini[1].title


def test_header_yield_and_categories():
    r = mm_recipes()["THAI BARBECUED CHICKEN"]
    assert r.categories == ["Poultry", "Thai"]
    assert (r.yield_qty.v, r.yield_qty.u) == (6, "portion")
    pro = mm_recipes()["Ginger Lime Dip"]  # Pro-Exchange: categories are separated by spaces
    assert pro.categories == ["Dips", "Sauces"] and (pro.yield_qty.v, pro.yield_qty.u) == (1, "portion")
    assert mm_recipes()["CHUTNEY BARBECUE GLAZE"].yield_qty.u not in ("portion", "each")


def test_ingredient_columns_units_sections_and_continuations():
    thai = mm_recipes()["THAI BARBECUED CHICKEN"]
    by_text = {i.text: i for i in thai.ingredients}
    assert by_text["Chicken thighs"].qty.v == 8 and by_text["Chicken thighs"].group is None
    assert by_text["Minced garlic"].group == "Marinade" and by_text["Minced garlic"].qty.u == "tbsp"
    assert by_text["Black pepper"].qty.v == Fraction(1, 2) and by_text["Black pepper"].qty.u == "tsp"
    sopa = mm_recipes()["Sopa De Frijoles (Latin American Bean Soup)"]
    assert next(i for i in sopa.ingredients if i.text.startswith("Pinto")).text == "Pinto beans; or mixed dried beans"


def test_two_columns_make_two_ingredients():
    r = next(r for t, r in mm_recipes().items() if "zucchini" in t.lower())
    assert len(r.ingredients) >= 2 and all(i.qty is not None for i in r.ingredients[:2])
    assert not any(len(i.text) > 40 for i in r.ingredients[:4]), "the second column was split off, not left in the first"


def test_a_wide_amount_column_is_still_read():
    r = mm_recipes()["THAI STYLE BASIL DIPPING SAUCE"]
    assert r.ingredients and all(i.qty is not None for i in r.ingredients[:3])


def test_directions_become_paragraphs():
    r = mm_recipes()["THAI BARBECUED CHICKEN"]
    assert r.directions.startswith("Place the marinade ingredients in a food processor and process to a paste.")
    assert "\n\n" in r.directions and "  " not in r.directions.splitlines()[0]
    assert r.people == ["Everybody's Wokking by Martin Yan"]


def test_line_ends_do_not_matter():
    unix = ANYMEAL.read_bytes().replace(b"\r\n", b"\n").decode("latin-1").splitlines()
    assert [r.key for r in mm.parse(unix)] == [r.key for r in mm.parse_file(ANYMEAL)]


def test_a_stray_byte_and_a_control_character_do_not_stop_the_reader():
    lines = [mm.decode(b) for b in (b"MMMMM----- Recipe via Meal-Master", b"", b"      Title: Caf\xe9 \x14au lait", b" Categories: x",
                                    b"      Yield: 2", b"", b"      1 c  Milk", b"", b"  Heat.", b"MMMMM")]
    (r,) = list(mm.parse(lines))
    assert r.title == "Café au lait"


# ---- Open Recipe Archive ----------------------------------------------------------------------------------------------


def test_archive_records_parse_with_provenance():
    rs = {r.slug: r for r in archive.parse_file(ARCHIVE)}
    cakes = rs["almond-cakes-3"]
    assert cakes.key == "japanese-kitchen/almond-cakes-3"
    assert cakes.people == ["Sara Bosse & Onoto Watanna"] and cakes.source_name == "Chinese-Japanese Cook Book (1914)"
    assert cakes.cultures == ["japan"] and cakes.collection == "The Japanese Kitchen"
    assert [i.qty.u for i in cakes.ingredients] == ["cup", "cup", "cup", "cup", "each"]
    assert cakes.directions.splitlines()[0].startswith("1. Mix thoroughly")
    assert [i.qty for i in rs["amati-tamana-sweet-and-sour-cabbage"].ingredients] == [None] * 7


# ---- interpretation ---------------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def imported():
    store = Store()
    imp = Importer(store, env=Env.deterministic("t"))
    imp.run(archive.parse_file(ARCHIVE))
    imp.run(mm.parse_file(ANYMEAL))
    return imp


def recipe(imp, title):
    for li in imp.lib.store.lineages(type="recipe"):
        body = imp.lib.view(imp.lib.store.heads(li["lid"])[0]).body
        if body["name"] == title:
            return body
    raise KeyError(title)


def ingredient_names(imp, body):
    out = []
    for f in sorted(body["foods"], key=lambda f: f.get("seq", 0)):
        if "ingredient" in f:
            out.append((imp.lib.view(f["ingredient"]).body["name"], f["qty"]))
    return out


def test_every_recipe_is_one_honest_step_from_all_its_ingredients_to_the_dish(imported):
    for li in imported.lib.store.lineages(type="recipe"):
        body = imported.lib.view(imported.lib.store.heads(li["lid"])[0]).body
        (step,) = body["steps"]
        initial = [f["pkey"] for f in body["foods"] if "ingredient" in f]
        assert sorted(step["in"]) == sorted(initial) and len(step["out"]) == 1
        assert not step.get("auto") and "imported" in body["tags"]


def test_the_report_counts_what_happened(imported):
    r = imported.report
    assert (r.recipes, r.duplicates) == (22, 1)
    assert r.skipped == [("MEASURES FROM OLDE COOKBOOKS--TEASPOONS", "no ingredients")]
    assert r.from_directions > 0 and r.unmeasured > 0 and r.lines > 100


def test_the_same_recipe_posted_twice_is_one_recipe(imported):
    titles = [b["name"] for b in (imported.lib.view(imported.lib.store.heads(li["lid"])[0]).body
                                  for li in imported.lib.store.lineages(type="recipe"))]
    assert sum("zucchini" in t.lower() for t in titles) == 1


def test_an_old_recipe_gets_amounts_times_and_equipment_from_its_prose(imported):
    body = recipe(imported, "Almond Cakes")
    assert ingredient_names(imported, body) == [
        ("rice flour", {"v": "2", "u": "cup"}), ("almond oil", {"v": "0.25", "u": "cup"}), ("almond", {"v": "0.5", "u": "cup"}),
        ("powdered sugar", {"v": "1.5", "u": "cup"}), ("egg", {"v": "2", "u": "each"})]
    (step,) = body["steps"]
    assert step["duration"] == 3600 and "active" not in step
    assert [imported.lib.view(a["equipment"]).body["name"] for a in step["equipment"]] == ["oven"]
    assert "state" not in step["equipment"][0], "no temperature was stated"
    assert body["origin"] == {"cultures": ["japan"]}
    assert {c["role"] for c in body["credits"]} == {"person", "source"}
    cabbage = ingredient_names(imported, recipe(imported, "Amati Tamana (Sweet and Sour Cabbage)"))
    assert ("goma oil", {"v": "1", "u": "tbsp"}) in cabbage, "its amount is in the directions"
    assert ("salt", {"v": "1", "u": "to_taste"}) in cabbage, "unmeasured stays unmeasured, and says so"


def test_an_oven_temperature_becomes_an_allocation_state(imported):
    body = recipe(imported, "Beef En Croute")
    oven = next(a for a in body["steps"][0]["equipment"] if imported.lib.view(a["equipment"]).body["name"] == "oven")
    assert oven["state"] == {"temp_c": "204"}
    assert imported.lib.view(oven["equipment"]).body["states"][0]["key"] == "temp_c"


def one_recipe(*lines, directions="Mix.", **kw):
    """Import a single synthetic recipe whose ingredient lines are given as written; returns (importer, body)."""
    from feed_me.importers.source import SourceIngredient, SourceRecipe

    ings = [SourceIngredient(raw, text, qty) for raw in lines for qty, text in [split_amount(raw)]]
    imp = Importer(Store(), env=Env.deterministic("one"))
    imp.run([SourceRecipe("test", "k", "Test dish", ings, directions, **kw)])
    (li,) = imp.lib.store.lineages(type="recipe")
    return imp, imp.lib.view(imp.lib.store.heads(li["lid"])[0]).body


def test_a_guess_leaves_the_words_that_were_written():
    imp, body = one_recipe("2-3 cups water", "1/3 cup oil", "3 eggs", "olive oil")
    foods = {imp.lib.view(f["ingredient"]).body["name"]: f for f in body["foods"] if "ingredient" in f}
    assert foods["water"]["qty"] == {"v": "2", "u": "cup"} and foods["water"]["description"] == "written as: 2-3 cups water"
    assert foods["oil"]["description"] == "written as: 1/3 cup oil" and foods["oil"]["qty"]["v"] == "0.333"
    assert "description" not in foods["egg"], "an exact reading needs no note"
    assert foods["olive oil"]["qty"] == {"v": "1", "u": "to_taste"} and "description" not in foods["olive oil"]


def test_a_recipe_without_a_time_says_so_and_is_tagged():
    _, body = one_recipe("1 cup flour", directions="Mix it up.")
    assert body["steps"][0]["duration"] == 0 and "untimed" in body["tags"] and "No time is stated" in body["notes"]
    _, timed = one_recipe("1 cup flour", directions="Bake for 20 minutes.")
    assert timed["steps"][0]["duration"] == 1200 and "untimed" not in timed["tags"]


def test_a_source_url_that_is_not_a_url_is_left_out_of_the_credit():
    _, body = one_recipe("1 cup flour", source_name="A Book", source_url="not a url")
    assert body["credits"] == [{"name": "A Book", "role": "source"}]


def test_a_recipe_without_ingredients_is_skipped_and_reported():
    imp = Importer(Store(), env=Env.deterministic("x"))
    empty = archive.parse_record({"title": "Empty", "slug": "empty", "collection": "c", "body": "## Directions\n\n1. Wait."})
    imp.run([empty])
    assert imp.report.skipped == [("Empty", "no ingredients")] and imp.report.recipes == 0
    assert imp.lib.store.lineages(type="recipe") == []


def test_ingredients_are_shared_across_recipes_and_sources(imported):
    store = imported.lib.store
    names = [imported.lib.view(store.heads(li["lid"])[0]).body["name"] for li in store.lineages(type="ingredient")]
    assert len(names) == len(set(lexicon.ingredient_key(n) for n in names)), "one kind per normalized name"
    salt = [li for li in store.lineages(type="ingredient") if imported.lib.name_of(li["lid"]) == "salt"]
    assert len(salt) == 1 and len(imported.lib.used_by(salt[0]["lid"])) > 3


def test_recipes_are_filed_in_a_catalog_per_collection(imported):
    from collections import Counter

    expect = Counter(r.collection for r in archive.parse_file(ARCHIVE))
    expect["AnyMeal"] = 10  # eleven in the file, one of them a duplicate and one with no ingredients
    expect["AnyMeal"] = len({r.key for r in mm.parse_file(ANYMEAL) if r.ingredients})
    got = {c["name"].removeprefix("Imported: "): len([i for i in c["items"] if i["kind"] == "entry"]) for c in imported.lib.catalogs()}
    assert got == dict(expect) and got["The Japanese Kitchen"] == 3


# ---- JSONL: valid, repeatable, round trip -----------------------------------------------------------------------------


def text_of(lines):
    return "".join(dumps_line(x) + "\n" for x in lines)


def test_the_output_is_valid_jsonl_and_round_trips_through_a_store(imported):
    text = text_of(imported.lib.store.export_lines())
    assert jsonl.validate_lines(io.StringIO(text)) == []
    again = Store()
    again.import_lines(jsonl.read_lines(io.StringIO(text)))
    assert again.check_integrity() == []
    assert sorted(text.splitlines()) == sorted(dumps_line(x) for x in again.export_lines())
    assert {v["body"]["type"] for v in again.export_lines() if v["kind"] == "version"} == {"ingredient", "equipment", "recipe"}


def test_importing_again_adds_nothing_even_in_a_different_session(imported):
    first = Store()
    first.import_lines(imported.lib.store.export_lines())
    imp = Importer(first, env=Env.deterministic("another"))
    imp.run(archive.parse_file(ARCHIVE))
    imp.run(mm.parse_file(ANYMEAL))
    assert imp.report.recipes == 0 and imp.report.duplicates == 23 and imp.report.ingredients == 0
    assert sorted(map(dumps_line, first.export_lines())) == sorted(map(dumps_line, imported.lib.store.export_lines()))


def test_version_ids_do_not_depend_on_the_session():
    def vids(seed):
        imp = Importer(Store(), env=Env.deterministic(seed))
        imp.run(archive.parse_file(ARCHIVE))
        imp.run(mm.parse_file(ANYMEAL))
        return sorted(v["id"] for v in imp.lib.store.export_lines() if v["kind"] == "version")

    assert vids("a") == vids("b")
    system = Importer(Store())  # real random identifiers for everything that is not derived from the source
    system.run(archive.parse_file(ARCHIVE))
    assert set(vids("a")) >= {v["id"] for v in system.lib.store.export_lines() if v["kind"] == "version" and v["body"]["type"] == "recipe"}


def test_another_user_gets_their_own_lineages_but_the_same_content():
    other = Importer(Store(), uid="11111111-1111-4111-8111-111111111111", env=Env.deterministic("o"))
    other.run(archive.parse_file(ARCHIVE))
    mine = Importer(Store(), env=Env.deterministic("m"))
    mine.run(archive.parse_file(ARCHIVE))
    lids = lambda imp: {li["lid"] for li in imp.lib.store.lineages(type="recipe")}  # noqa: E731
    assert lids(other).isdisjoint(lids(mine)) and len(lids(other)) == len(lids(mine)) == 13


def test_the_committed_output_is_what_the_importers_make_from_the_committed_sources():
    lines, _ = import_fodder.build()
    committed = (FODDER / "feed-me.jsonl").read_text(encoding="utf-8")
    assert committed == text_of(lines), "run `uv run python tests/import_fodder.py --build` and review the diff: the import changed"
    assert jsonl.validate_lines(io.StringIO(committed)) == []


# ---- the command ------------------------------------------------------------------------------------------------------


def test_the_command_writes_valid_jsonl_that_the_validate_command_accepts(tmp_path):
    out = tmp_path / "x.jsonl"
    r = CliRunner()
    for fmt, src in (("open-recipe-archive", ARCHIVE), ("anymeal", ANYMEAL)):
        res = r.invoke(cli, ["import", fmt, str(src), "-o", str(out), "--limit", "3"])
        assert res.exit_code == 0, res.output
        assert json.loads(res.stderr.splitlines()[0])["recipes"] == 3
        assert r.invoke(cli, ["validate", str(out)]).exit_code == 0
    assert out.read_text().count('"type":"recipe"') >= 3


def test_the_command_defaults_to_the_fixed_importer_user(tmp_path):
    out = tmp_path / "x.jsonl"
    CliRunner().invoke(cli, ["import", "anymeal", str(ANYMEAL), "-o", str(out), "--limit", "1"])
    assert IMPORTER_UID in out.read_text()


def test_importing_into_a_library_that_has_its_own_salt_takes_a_free_slug_and_reconciles():
    from libs import kind, user

    ann = user("ann")
    own = kind(ann, "ingredient", "Salt")
    imp = Importer(ann.store, uid=ann.uid, env=Env.deterministic("imp"))
    imp.run([archive.parse_record({"title": "Plain", "slug": "plain", "collection": "c", "body": "## Ingredients\n\n- 1 tsp salt\n\n## Directions\n\n1. Mix."})])
    slugs = ann.slugs()
    assert slugs["ingredient:salt"] == own and "ingredient:salt-2" in slugs
    theirs = slugs["ingredient:salt-2"]
    assert theirs != own
    assert ann.resolve(ann.store.heads(theirs)[0]) == ann.resolve(ann.store.heads(own)[0]), "one canonical salt for shopping"


def test_an_ingredient_line_that_is_only_a_unit_keeps_its_words():
    imp, body = one_recipe("2 cups sugar", "1 Heaped tbsp")
    names = {imp.lib.view(f["ingredient"]).body["name"] for f in body["foods"] if "ingredient" in f}
    assert names == {"sugar", "heaped tbsp"}
