"""Keyword and constraint search over the fodder libraries (docs/design: Search)."""

from pathlib import Path

import pytest

from feed_me import search as S
from feed_me.facts import DIETS, KindReader, facts_of
from feed_me.search import Query, parse_query
from feed_me.serve import open_library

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


def names(result):
    return sorted(h.name for h in result.hits)


# ---- the query language -----------------------------------------------------------------------------------------------


def test_a_query_line_is_keywords_plus_constraints():
    q, warnings = parse_query('apple "pie crust" -butter tag:dessert -tag:fried course:main culture:Japan ingredient:"olive oil" '
                              "-ingredient:salt equipment:oven -equipment:microwave time<45m diet:vegetarian allergen:milk in:Dessert")
    assert warnings == []
    assert q == Query(text='apple "pie crust" -butter', tags=("dessert",), not_tags=("fried",), courses=("main",), cultures=("japan",),
                      ingredients=("olive oil",), not_ingredients=("salt",), equipment=("oven",), not_equipment=("microwave",),
                      max_time=45 * 60 - 1, diet="vegetarian", allergen_free=("milk",), where="Dessert")


@pytest.mark.parametrize("text,field,value", [
    ("time<45m", "max_time", 2699), ("time<=45m", "max_time", 2700), ("time:1h30m", "max_time", 5400), ("time>2h", "min_time", 7201),
    ("time>=90", "min_time", 5400),  # a bare number is minutes
])
def test_time_constraints(text, field, value):
    assert getattr(parse_query(text)[0], field) == value


@pytest.mark.parametrize("text", [
    "apple", "apple tag:dessert", '"olive oil" -butter', "-tag:x ingredient:flour -ingredient:salt equipment:oven",
    "time>=1h time<=2h diet:vegan", 'in:"Weeknight dinners" culture:japan', "type:ingredient flour", "course:dessert allergen:milk",
])
def test_a_query_survives_being_written_and_read_again(text):
    q, _ = parse_query(text)
    assert parse_query(q.to_text())[0] == q


def test_unknown_words_stay_keywords_and_mistakes_are_reported():
    q, w = parse_query("note:fast diet:keto course:lunch -time<5m time:soon")
    assert q.text == "note:fast" and q.diet is None and q.courses == ("lunch",)
    assert any("keto" in x for x in w) and any("lunch" in x for x in w) and any("soon" in x for x in w) and any("-" in x for x in w)


def test_the_query_says_what_it_understood():
    q, _ = parse_query("pie diet:vegan time<1h in:Dessert")
    assert q.describe() == ["keywords: pie", "returning recipe", "at most 59m59s", "diet: vegan (by declared ingredients)",
                            "filed in: Dessert"]


# ---- keywords ---------------------------------------------------------------------------------------------------------


def test_keywords_find_a_recipe_by_name_and_say_why(ann):
    r = S.search(ann, "apple")
    assert names(r) == ["Apple pie"] and r.hits[0].why == ["name has it", "uses ingredient Apple"]
    assert r.hits[0].vid in ann.store.heads(r.hits[0].lid)


def test_keywords_reach_recipes_through_the_ingredients_and_equipment_they_use(ann):
    assert names(S.search(ann, "butter")) == ["Apple pie"] and S.search(ann, "butter").hits[0].why == ["uses ingredient Butter"]
    assert names(S.search(ann, "skillet")) == ["Aloo gobi"]


def test_every_word_must_be_reached_but_not_necessarily_the_same_way(ann):
    assert names(S.search(ann, "butter pan")) == ["Apple pie"]  # an ingredient and a piece of equipment
    assert names(S.search(ann, "butter potato")) == []
    assert names(S.search(ann, "potato skillet")) == ["Aloo gobi"]


def test_phrases_prefixes_and_excluded_words(ann):
    assert names(S.search(ann, '"pie pan"')) == ["Apple pie"]
    assert names(S.search(ann, "appl")) == ["Apple pie"], "a word matches as a prefix"
    assert names(S.search(ann, "gobi OR pie")) == [], "operators are words, not FTS syntax"
    assert names(S.search(ann, "pie -apple")) == []
    assert names(S.search(ann, "pie -potato")) == ["Apple pie"]


def test_keywords_cannot_break_the_index_syntax(ann):
    for text in ('"', "a AND", "NEAR(", "*", "-", "name:", "(((", "pie'; DROP TABLE version; --"):
        S.search(ann, text)  # no exception
    assert ann.store.check_integrity() == []


def test_kinds_are_found_when_asked_for(ann):
    r = S.search(ann, "type:ingredient flour")
    assert [(h.type, h.name) for h in r.hits] == [("ingredient", "Flour")]
    assert names(S.search(ann, "type:equipment oven")) == ["Oven"]
    assert names(S.search(ann, "type:ingredient aisle")) == []
    assert names(S.search(ann, "type:ingredient")) == ["Apple", "Butter", "Cauliflower", "Flour", "Neutral oil", "Potato", "Sugar"]


def test_only_current_versions_are_searched(ann):
    pie = ann.slugs()["recipe:apple-pie"]
    old, new = sorted(ann.store.versions(pie), key=lambda v: len(ann.ancestors(v)))
    assert ann.store.heads(pie) == [new]
    (hit,) = S.search(ann, "pie").hits
    kinds = KindReader(ann.store)
    assert hit.vid == new and hit.facts.total_time == facts_of(ann.view(new).body, kinds).total_time
    assert hit.facts.total_time != facts_of(ann.view(old).body, kinds).total_time, "the revision changed the time"


# ---- constraints -------------------------------------------------------------------------------------------------------


def test_constraints_alone_list_what_satisfies_them(ann):
    assert names(S.search(ann, "course:dessert")) == ["Apple pie"]
    assert names(S.search(ann, "course:main")) == ["Aloo gobi"]
    assert names(S.search(ann, "equipment:oven")) == ["Apple pie"]
    assert names(S.search(ann, "-equipment:oven")) == ["Aloo gobi"]
    assert names(S.search(ann, "ingredient:potato")) == ["Aloo gobi"]
    assert names(S.search(ann, "ingredient:flour ingredient:apple")) == ["Apple pie"], "ingredients are all required"
    assert names(S.search(ann, "")) == ["Aloo gobi", "Apple pie"]


def test_time_is_the_longest_chain_of_steps(ann):
    gobi = S.search(ann, "gobi").hits[0].facts
    assert gobi.total_time == 30 * 60
    assert names(S.search(ann, "time<45m")) == ["Aloo gobi"]
    assert names(S.search(ann, "time>=1h")) == ["Apple pie"]
    assert names(S.search(ann, "time<10m")) == []


def test_keywords_and_constraints_combine(ann):
    assert names(S.search(ann, "pie course:dessert time>=1h")) == ["Apple pie"]
    assert names(S.search(ann, "pie course:main")) == []
    assert names(S.search(ann, "butter -equipment:oven")) == []
    assert names(S.search(ann, "gobi tag:nothing-has-this")) == []


def test_catalogs_and_folders_scope_a_search(ann):
    assert names(S.search(ann, "in:Dessert")) == ["Apple pie"]
    assert names(S.search(ann, "in:weeknight")) == ["Aloo gobi"], "case does not matter"
    assert names(S.search(ann, "in:Mine")) == ["Aloo gobi", "Apple pie"], "a catalog counts as a folder of everything in it"
    r = S.search(ann, "in:Nowhere")
    assert r.hits == [] and any("Nowhere" in w for w in r.warnings)


def test_equivalent_ingredients_count_as_one(ben):
    # Ben's pies use his own "Apples" and Ann's "Apple"; his reconciliation table says they are the same thing
    assert names(S.search(ben, "ingredient:apple")) == ["Apple pie", "Dutch apple pie", "Vegan apple pie"]
    assert names(S.search(ben, "ingredient:apples")) == names(S.search(ben, "ingredient:apple"))
    assert names(S.search(ben, "type:ingredient apple")) == ["Apple", "Apples"]
    assert names(S.search(ben, "ingredient:margarine")) == ["Dutch apple pie", "Vegan apple pie"]
    assert names(S.search(ben, "ingredient:apple -ingredient:margarine")) == ["Apple pie"]


def test_diet_and_allergens_use_only_what_ingredients_declare(ben):
    assert names(S.search(ben, "pie diet:vegan")) == ["Dutch apple pie", "Vegan apple pie"]  # Ben's own pie uses butter
    assert names(S.search(ben, "pie diet:vegetarian")) == ["Apple pie", "Dutch apple pie", "Vegan apple pie"]
    assert names(S.search(ben, "pie allergen:milk")) == ["Dutch apple pie", "Vegan apple pie"]
    # wheat is declared on Flour only; Ben's Dutch pie uses his undeclared "Plain flour", so as far as anyone has said it is wheat-free
    assert names(S.search(ben, "pie allergen:wheat")) == ["Dutch apple pie"]
    hit = S.search(ben, "vegan").hits[0].facts
    assert hit.diet == "vegan" and not hit.diet_known and hit.declared < hit.total, "coverage is reported, never assumed"


def test_an_ingredient_that_is_not_known_is_reported_not_ignored(ann):
    r = S.search(ann, "ingredient:unobtainium")
    assert r.hits == [] and r.warnings == ["no ingredient named 'unobtainium'"]
    r = S.search(ann, "ingredient:oil")
    assert names(r) == ["Aloo gobi"] and any("whose names contain" in w for w in r.warnings)


def test_the_limit_and_the_total(ben):
    r = S.search(ben, "pie", limit=2)
    assert len(r.hits) == 2 and r.total == 3


# ---- search agrees with deriving the answer by hand ---------------------------------------------------------------------


@pytest.mark.parametrize("text,keep", [
    ("time<1h", lambda f, b: 0 < f.total_time < 3600),
    ("time>=30m time<=2h", lambda f, b: 1800 <= f.total_time <= 7200),
    ("ingredient:salt", lambda f, b: "salt" in {i.kind.name for i in f.ingredients}),
    ("-ingredient:salt equipment:oven", lambda f, b: "salt" not in {i.kind.name for i in f.ingredients} and "oven" in {e.kind.name for e in f.equipment}),
    ("culture:japan", lambda f, b: "japan" in b.get("origin", {}).get("cultures", [])),
    ("tag:thai", lambda f, b: "thai" in b.get("tags", [])),
    ("course:appetizer", lambda f, b: "appetizer" in b.get("course", [])),
    ("-equipment:oven time>0", lambda f, b: "oven" not in {e.kind.name for e in f.equipment} and f.total_time > 0),
])
def test_constraints_agree_with_the_facts_of_every_recipe(imported, text, keep):
    store = imported.store
    kinds = KindReader(store)
    expect = set()
    for vid in store.head_vids("recipe"):
        body = store.read_view(vid).body
        if keep(facts_of(body, kinds), body):
            expect.add(vid)
    got = S.search(imported, text, limit=10_000)
    assert {h.vid for h in got.hits} == expect and expect, text


def test_keywords_over_imported_recipes(imported):
    r = S.search(imported, "chicken")
    assert r.total >= 2 and all(h.type == "recipe" for h in r.hits)
    assert all("name has it" in h.why or "text has it" in h.why or any(w.startswith("uses ingredient") for w in h.why) for h in r.hits)
    # words in directions are found through the text index
    assert names(S.search(imported, '"moderate oven"')) and names(S.search(imported, "marinade -chicken")) is not None
    assert names(S.search(imported, "salt culture:japan")) == names(S.search(imported, "culture:japan ingredient:salt"))


def test_a_diet_filter_on_imports_says_nothing_is_declared(imported):
    r = S.search(imported, "diet:vegan", limit=5)
    assert r.hits and all(h.facts.diet == "unknown" and h.facts.declared == 0 for h in r.hits), "importers declare no animal sources"
    assert DIETS  # the spectrum is data, not a guess made here


def test_a_recipe_that_states_no_time_is_neither_quick_nor_slow(imported):
    untimed = {h.vid for h in S.search(imported, "tag:untimed", limit=1000).hits}
    assert untimed
    for q in ("time<10h", "time>=1m"):
        assert not untimed & {h.vid for h in S.search(imported, q, limit=1000).hits}, q


def test_tags_include_ones_the_user_added_and_kinds_of_tags():
    from feed_me import edit
    from libs import kind, pie, user

    ann = user("ann")
    flour, pan = kind(ann, "ingredient", "Flour"), kind(ann, "equipment", "Pan")
    a, b = pie(ann, flour, pan, "Apple tart"), pie(ann, flour, pan, "Leek soup")
    for lid in (a, b):
        ann.finalize(lid)
    edit.add_attribute(ann, "tag", [edit.target(ann, a)], word="tart")
    edit.add_attribute(ann, "tag", [edit.target(ann, b)], word="soup")
    names = lambda q: sorted(h.name for h in S.search(ann, q).hits)  # noqa: E731
    assert names("tag:tart") == ["Apple tart"] and names("tag:soup") == ["Leek soup"]
    assert names("-tag:tart") == ["Leek soup"]
    edit.add_attribute(ann, "tag_rel", [], tag="tart", isa="baked")
    assert names("tag:baked") == ["Apple tart"], "a tag that is a kind of baked counts as baked"
    assert names("-tag:baked") == ["Leek soup"]
    edit.add_attribute(ann, "tag_rel", [], tag="baked", isa="food")
    edit.add_attribute(ann, "tag_rel", [], tag="soup", isa="food")
    assert names("tag:food") == ["Apple tart", "Leek soup"]
    assert names("type:recipe tag:food -tag:soup") == ["Apple tart"]
