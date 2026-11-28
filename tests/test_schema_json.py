"""JSON Schema (levels 1 and 2 of docs/design/schema.md section 10): valid examples pass, invalid examples fail."""

import base64
import copy

import pytest
from jsonschema import Draft202012Validator

from feed_me.generations import DEFAULT
from feed_me.canon import bid_of
from feed_me.validate import validate_body, validate_line, validate_record
from helpers import find
import world as wd

U = wd.U


def level_and_text(problems):
    assert problems, "expected the document to be rejected"
    return {p.level for p in problems}, " | ".join(str(p) for p in problems)


# ---- the schema documents themselves ------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(DEFAULT.current_generation.json_documents))
def test_schema_documents_are_valid_json_schema(name):
    gen = DEFAULT.current_generation
    doc = gen.json_documents[name]
    Draft202012Validator.check_schema(doc)
    assert doc["$id"] == gen.base + name


# ---- valid examples ------------------------------------------------------------------------------------------------------


def test_every_version_in_the_world_is_valid(world):
    assert len(world.versions) >= 18
    for name, line in world.versions.items():
        assert validate_line(line) == [], name
        assert validate_body(line["body"], "final") == [], name


def test_every_draft_in_the_world_is_valid(world):
    for name, body in world.drafts.items():
        assert validate_body(body, "draft") == [], name
        assert validate_line({"kind": "draft", "lid": body["lid"], "body": body}) == [], name


def test_every_class_p_record_is_valid(records):
    assert set(records) == {"user", "kitchen", "catalog", "store", "shopping_list", "session", "share_grant", "publication",
                            "attribute", "advisory", "equiv", "slug"}
    for name, rec in records.items():
        assert validate_record(rec) == [], name
        assert validate_line(rec) == [], name


def test_blob_line_is_valid():
    assert validate_line(wd.blob_line()) == []


def test_all_entity_types_are_covered(world):
    assert {v["body"]["type"] for v in world.versions.values()} == {"ingredient", "equipment", "recipe", "menu", "dish"}
    meal = world.body("menu:dinner")
    meal.update({"type": "meal", "of": world.vid("menu:dinner"), "of_lid": world.lid("menu:dinner"), "name": "Sunday dinner"})
    for k in ("members", "foods", "steps", "course"):
        meal.pop(k)
    assert validate_body(meal, "final") == []


def test_draft_references_may_be_lineages_versions_or_unresolved(world):
    d = world.draft("recipe:apple-pie")
    food = find(d["foods"], seq=1)
    assert validate_body(d, "draft") == []
    food["ingredient"] = world.vid("ingredient:apple")
    assert validate_body(d, "draft") == []
    food["ingredient"] = {"unresolved": "granny smith", "hint": "ingredient:granny-smith"}
    assert validate_body(d, "draft") == []


# ---- invalid examples: each is a valid body with one fault ------------------------------------------------------------


def mut(world, name, fn, mode="final"):
    body = world.body(name) if mode == "final" else world.draft(name)
    fn(body)
    return body


def first_food(b):
    return find(b["foods"], seq=1)


def step(b, name):
    return find(b["steps"], name=name)


def food(b, name):
    return find(b["foods"], name=name)


LEVEL1 = [
    ("missing name", "recipe:apple-pie", lambda b: b.pop("name"), "'name' is a required property"),
    ("missing prev in a final body", "recipe:apple-pie", lambda b: b.pop("prev"), "'prev' is a required property"),
    ("missing lid", "recipe:apple-pie", lambda b: b.pop("lid"), "'lid' is a required property"),
    ("unknown top-level field", "recipe:apple-pie", lambda b: b.update(bogus=1), "bogus"),
    ("unknown food field", "recipe:apple-pie", lambda b: first_food(b).update(colour="red"), "colour"),
    ("unknown step field", "recipe:apple-pie", lambda b: b["steps"][0].update(speed=3), "speed"),
    ("wrong type name", "recipe:apple-pie", lambda b: b.update(type="soup"), "soup"),
    ("schema generation 2 is newer", "recipe:apple-pie", lambda b: b.update(schema=2), "newer than this software"),
    ("empty name", "recipe:apple-pie", lambda b: b.update(name=""), "should be non-empty"),
    ("empty optional list", "recipe:apple-pie", lambda b: b.update(tags=[]), "should be non-empty"),
    ("duplicate tag", "recipe:aloo-gobi", lambda b: b.update(tags=["vegan", "vegan"]), "non-unique"),
    ("bad tag word", "recipe:aloo-gobi", lambda b: b.update(tags=["Vegan"]), "does not match"),
    ("bad course", "recipe:apple-pie", lambda b: b.update(course=["brunch"]), "brunch"),
    ("bad aisle", "ingredient:potato", lambda b: b.update(aisle="freezer"), "freezer"),
    ("bad animal", "ingredient:butter", lambda b: b.update(animal="cow"), "cow"),
    ("bad allergen", "ingredient:flour", lambda b: b.update(allergens=["nuts"]), "nuts"),
    ("unknown nutrient", "ingredient:potato", lambda b: b["nutrition"].update(zinc="1"), "zinc"),
    ("nutrition float in a decimal slot", "ingredient:potato", lambda b: b["nutrition"].update(kcal=77.5), "is not of type 'string'"),
    ("decimal with trailing zero", "ingredient:potato", lambda b: b["nutrition"].update(kcal="77.0"), "does not match"),
    ("decimal with exponent", "ingredient:potato", lambda b: b["nutrition"].update(kcal="1e3"), "does not match"),
    ("decimal with leading zero", "ingredient:potato", lambda b: b["nutrition"].update(kcal="077"), "does not match"),
    ("negative nutrient", "ingredient:potato", lambda b: b["nutrition"].update(kcal="-1"), "does not match"),
    ("decimal with trailing newline", "ingredient:potato", lambda b: b["nutrition"].update(kcal="77\n"), "does not match"),
    ("decimal that is an integer", "ingredient:potato", lambda b: b["nutrition"].update(kcal=77), "is not of type 'string'"),
    ("negative quantity", "recipe:apple-pie", lambda b: first_food(b)["qty"].update(v="-1"), "does not match"),
    ("quantity unit with capital", "recipe:apple-pie", lambda b: first_food(b)["qty"].update(u="Each"), "does not match"),
    ("float duration", "recipe:apple-pie", lambda b: b["steps"][0].update(duration=1.5), "is not of type 'integer'"),
    ("negative duration", "recipe:apple-pie", lambda b: b["steps"][0].update(duration=-1), "minimum"),
    ("integer beyond the safe range", "recipe:apple-pie", lambda b: b["steps"][0].update(duration=2**53), "maximum"),
    ("zero cooks", "recipe:apple-pie", lambda b: b["steps"][0].update(cooks=0), "minimum"),
    ("virtual false", "recipe:apple-pie", lambda b: food(b, "hot oven").update(virtual=False), "True was expected"),
    ("auto false", "recipe:apple-pie", lambda b: b["steps"][0].update(auto=False), "True was expected"),
    ("bad part key", "recipe:apple-pie", lambda b: b["steps"][0].update(pkey="ABCDEFGH"), "does not match"),
    ("part key too short", "recipe:apple-pie", lambda b: b["steps"][0].update(pkey="abc"), "does not match"),
    ("node ref with three parts", "recipe:apple-pie", lambda b: b["steps"][0].update(out=["22222223.22222223.22222223"]), "does not match"),
    ("uppercase lineage id", "recipe:apple-pie", lambda b: b.update(lid=b["lid"].upper()), "does not match"),
    ("lineage id of UUID version 1", "recipe:apple-pie", lambda b: b.update(lid="6f1c2d3e-4a5b-1c6d-8e7f-0a1b2c3d4e5f"), "does not match"),
    ("author not a uuid", "recipe:apple-pie", lambda b: b.update(author="brett"), "does not match"),
    ("dependency given as a lineage id in a final body", "recipe:apple-pie", lambda b: first_food(b).update(ingredient=wd.lid_for("ingredient", "apple")), "does not match"),
    ("unresolved reference in a final body", "recipe:apple-pie", lambda b: first_food(b).update(ingredient={"unresolved": "apple"}), "is not of type 'string'"),
    ("short version id", "recipe:apple-pie", lambda b: first_food(b).update(ingredient="sha256:abc"), "does not match"),
    ("uppercase hex version id", "recipe:apple-pie", lambda b: first_food(b).update(ingredient="sha256:" + "A" * 64), "does not match"),
    ("three prev entries", "recipe:apple-pie", lambda b: b.update(prev=["sha256:" + c * 64 for c in "abc"]), "too long"),
    ("duplicate prev", "recipe:apple-pie", lambda b: b.update(prev=["sha256:" + "a" * 64] * 2), "non-unique"),
    ("bad link url", "ingredient:apple", lambda b: b["links"][0].update(url="javascript:alert(1)"), "does not match"),
    ("bad link kind", "ingredient:apple", lambda b: b["links"][0].update(kind="blog"), "blog"),
    ("bad media mime", "ingredient:apple", lambda b: b.update(media=[{"bid": "sha256:" + "a" * 64, "mime": "PNG"}]), "does not match"),
    ("bad difficulty", "recipe:apple-pie", lambda b: b.update(difficulty=6), "maximum"),
    ("empty origin", "recipe:apple-pie", lambda b: b.update(origin={}), "should be non-empty"),
    ("origin with unknown field", "recipe:apple-pie", lambda b: b.update(origin={"country": "us"}), "country"),
    ("allocation without equipment", "recipe:apple-pie", lambda b: step(b, "Preheat the oven")["equipment"][0].pop("equipment"), "'equipment' is a required property"),
    ("allocation count zero", "recipe:apple-pie", lambda b: step(b, "Preheat the oven")["equipment"][0].update(count=0), "minimum"),
    ("allocation state not a scalar", "recipe:apple-pie", lambda b: step(b, "Preheat the oven")["equipment"][0].update(state={"temp_c": 200}), "is not of type 'string'"),
    ("loads with a non-key", "recipe:apple-pie", lambda b: step(b, "Bake").update(loads={"o": 1}), "does not match"),
    ("scaling exponent negative", "recipe:apple-pie", lambda b: b["steps"][0].update(scaling={"active": "-1"}), "does not match"),
    ("step without duration", "recipe:apple-pie", lambda b: b["steps"][0].pop("duration"), "'duration' is a required property"),
    ("equipment capacity zero", "equipment:oven", lambda b: b.update(capacity=0), "minimum"),
    ("equipment state without unit", "equipment:oven", lambda b: b["states"][0].pop("unit"), "'unit' is a required property"),
    ("ingredient without aisle", "ingredient:potato", lambda b: b.pop("aisle"), "'aisle' is a required property"),
    ("staple false", "ingredient:salt", lambda b: b.update(staple=False), "True was expected"),
    ("menu without members key is fine at level 1 but member needs a recipe", "menu:dinner", lambda b: b["members"][0].pop("recipe"), "'recipe' is a required property"),
    ("member scale not decimal", "menu:dinner", lambda b: b["members"][0].update(scale=2), "is not of type 'string'"),
    ("dish without of", "dish:pie-1", lambda b: b.pop("of"), "'of' is a required property"),
    ("dish rating out of range", "dish:pie-1", lambda b: b["product"].update(enjoyment=0), "minimum"),
    ("dish began not a timestamp", "dish:pie-1", lambda b: b["prepare"].update(began="yesterday"), "does not match"),
    ("dish with graph fields", "dish:pie-1", lambda b: b.update(steps=[{"pkey": "22222223", "duration": 1}]), "steps"),
    ("empty prepare", "dish:pie-1", lambda b: b.update(prepare={}), "should be non-empty"),
    ("dish actuals missing ended", "dish:pie-1", lambda b: b["prepare"]["actuals"][0].pop("ended"), "'ended' is a required property"),
]


@pytest.mark.parametrize("label, base, fn, expect", LEVEL1, ids=[c[0] for c in LEVEL1])
def test_invalid_bodies_fail_level_1(world, label, base, fn, expect):
    levels, text = level_and_text(validate_body(mut(world, base, fn), "final"))
    assert levels == {1}, text
    assert expect in text


def test_a_draft_may_not_have_prev(world):
    d = mut(world, "recipe:apple-pie", lambda b: b.update(prev=[]), "draft")
    levels, text = level_and_text(validate_body(d, "draft"))
    assert levels == {1} and "should not be valid" in text


@pytest.mark.parametrize(
    "ref",
    [5, {"unresolved": ""}, {"unresolved": "x", "extra": 1}, {"hint": "x"}, "not-an-id", "6F1C2D3E-4A5B-4C6D-8E7F-0A1B2C3D4E5F"],
    ids=["number", "empty-text", "extra-field", "no-text", "garbage", "uppercase"],
)
def test_bad_draft_references(world, ref):
    d = world.draft("recipe:apple-pie")
    first_food(d)["ingredient"] = ref
    levels, _ = level_and_text(validate_body(d, "draft"))
    assert levels == {1}


def test_pattern_end_anchor_is_ecma(world):
    """Python's `$` would accept a trailing newline; the validator must not."""
    b = world.body("ingredient:potato")
    b["nutrition"]["kcal"] = "5\n"
    assert validate_body(b, "final")


# ---- lines -----------------------------------------------------------------------------------------------------------


def line_cases(world):
    v = world.versions["recipe:apple-pie"]

    def wrong(fn):
        line = copy.deepcopy(v)
        fn(line)
        return line

    blob = wd.blob_line()
    return [
        ("version id does not match the body", wrong(lambda l: l.update(id="sha256:" + "0" * 64)), 2, "does not match the hash"),
        ("version id missing", wrong(lambda l: l.pop("id")), 1, "'id' is a required property"),
        ("version with extra field", wrong(lambda l: l.update(note="x")), 1, "note"),
        ("version env with unknown field", wrong(lambda l: l["env"].update(owner="x")), 1, "owner"),
        ("version body changed after hashing", wrong(lambda l: l["body"].update(name="Apple pie!")), 2, "does not match the hash"),
        ("unknown kind", {"kind": "folder"}, 1, "kind must be one of"),
        ("no kind", {"id": "x"}, 1, "kind must be one of"),
        ("draft lineage differs from body", {"kind": "draft", "lid": wd.U(9), "body": world.draft("recipe:apple-pie")}, 2, "does not match the body's lid"),
        ("draft with a final body", {"kind": "draft", "lid": v["body"]["lid"], "body": v["body"]}, 1, "should not be valid"),
        ("blob hash mismatch", {**blob, "bid": "sha256:" + "1" * 64}, 2, "does not match the hash"),
        ("blob data not base64", {**blob, "data": "@@@"}, 1, "does not match"),
        ("blob bad padding", {**blob, "data": "abc"}, 2, "not valid base64"),
        ("blob without mime", {k: x for k, x in blob.items() if k != "mime"}, 1, "'mime' is a required property"),
    ]


def test_invalid_lines(world):
    for label, line, level, expect in line_cases(world):
        levels, text = level_and_text(validate_line(line))
        assert levels == {level}, (label, text)
        assert expect in text, (label, text)


def test_line_schema_alone_accepts_each_kind(world, records):
    """line.json is the schema other tools use for one exported object."""
    from feed_me.validate import level1

    assert level1(world.versions["recipe:apple-pie"], "line.json") == []
    assert level1(records["user"], "line.json") == []
    assert level1(wd.blob_line(), "line.json") == []
    assert level1({"kind": "version"}, "line.json")


# ---- class P records -------------------------------------------------------------------------------------------------


def rec_cases():
    def f(name, base, fn, level, expect):
        return pytest.param(base, fn, level, expect, id=name)

    return [
        f("user without handle", "user", lambda r: r.pop("handle"), 1, "'handle' is a required property"),
        f("user owned by someone else", "user", lambda r: r.update(owner=wd.OTHER_USER), 2, "owns itself"),
        f("bad units", "user", lambda r: r.update(units="imperial"), 1, "imperial"),
        f("record without stamp", "store", lambda r: r.pop("stamp"), 1, "'stamp' is a required property"),
        f("record without id", "store", lambda r: r.pop("id"), 1, "'id' is a required property"),
        f("unknown record type", "store", lambda r: r.update(type="shelf"), 1, "shelf"),
        f("tombstone false", "store", lambda r: r.update(deleted=False), 1, "True was expected"),
        f("store with a bad aisle", "store", lambda r: r.update(aisles=["moon"]), 1, "moon"),
        f("store with a repeated aisle", "store", lambda r: r.update(aisles=["dairy", "dairy"]), 1, "non-unique"),
        f("kitchen item without eid", "kitchen", lambda r: r["equipment"][0].pop("eid"), 1, "'eid' is a required property"),
        f("kitchen duplicate eid", "kitchen", lambda r: r["equipment"][1].update(eid=r["equipment"][0]["eid"]), 2, "duplicate eid"),
        f("kitchen supply stored somewhere unknown", "kitchen", lambda r: r["supply"][0].update(where=wd.U(99)), 2, "where must name"),
        f("kitchen member role", "kitchen", lambda r: r["members"][0].update(role="chef"), 1, "chef"),
        f("kitchen item pin without lid", "kitchen", lambda r: r["equipment"][0]["equipment"].pop("lid"), 1, "'lid' is a required property"),
        f("catalog entry without target", "catalog", lambda r: r["items"][1].pop("target"), 1, "'target' is a required property"),
        f("catalog folder with a target", "catalog", lambda r: r["items"][0].update(target={"lid": wd.U(1)}), 1, "should not be valid"),
        f("catalog folder without a name", "catalog", lambda r: r["items"][0].pop("name"), 1, "'name' is a required property"),
        f("catalog parent is not a folder", "catalog", lambda r: r["items"][0].update(parent=r["items"][1]["eid"]), 2, "parent must be a folder"),
        f("catalog folders in a cycle", "catalog", lambda r: (r["items"].append({"eid": wd.U(22), "stamp": wd.STAMP, "kind": "folder", "name": "B", "parent": wd.U(20)}),
                                                              r["items"][0].update(parent=wd.U(22))), 2, "cycle"),
        f("shopping item from an unknown source", "shopping_list", lambda r: r["items"][0].update(**{"from": [wd.U(77)]}), 2, "from must name"),
        f("shopping check without time", "shopping_list", lambda r: r["items"][0]["checked"].pop("at"), 1, "'at' is a required property"),
        f("shopping manual false", "shopping_list", lambda r: r["items"][1].update(manual=False), 1, "True was expected"),
        f("session state", "session", lambda r: r.update(state="paused"), 1, "paused"),
        f("session event kind", "session", lambda r: r["events"][0].update(kind="finish"), 1, "finish"),
        f("session plan step", "session", lambda r: r["plan"][0].update(step="x"), 1, "does not match"),
        f("share grant to nobody", "share_grant", lambda r: r.pop("grantee"), 1, "'grantee' is a required property"),
        f("share grant selector empty", "share_grant", lambda r: r.update(selector={}), 1, "is a required property"),
        f("share grant selector two forms", "share_grant", lambda r: r.update(selector={"lineage": wd.U(1), "folder": wd.U(2)}), 1, "was unexpected"),
        f("publication without time", "publication", lambda r: r.pop("at"), 1, "'at' is a required property"),
        f("attribute rating out of range", "attribute", lambda r: r["value"].update(score=6), 1, "maximum"),
        f("attribute rating dimension", "attribute", lambda r: r["value"].update(dim="looks"), 1, "looks"),
        f("attribute kind tag with a rating value", "attribute", lambda r: r.update(attr="tag"), 1, "is not of type 'string'"),
        f("attribute without targets", "attribute", lambda r: r.update(targets=[]), 1, "should be non-empty"),
        f("attribute target of two kinds", "attribute", lambda r: r["targets"].append({"lid": wd.U(1), "vid": "sha256:" + "a" * 64}), 1, "was unexpected"),
        f("advisory without reason", "advisory", lambda r: r.pop("reason"), 1, "'reason' is a required property"),
        f("superseded advisory without successor", "advisory", lambda r: r.update(advice="superseded"), 2, "names its successor"),
        f("equiv self mapping to another", "equiv", lambda r: r.update(canonical="sha256:" + "b" * 64), 2, "self mapping"),
        f("equiv method", "equiv", lambda r: r.update(method="guess"), 1, "guess"),
        f("slug with no type", "slug", lambda r: r.update(name="apple-pie"), 1, "does not match"),
        f("slug with capital", "slug", lambda r: r.update(name="recipe:Apple"), 1, "does not match"),
    ]


@pytest.mark.parametrize("base, fn, level, expect", rec_cases())
def test_invalid_records(records, base, fn, level, expect):
    rec = copy.deepcopy(records[base])
    fn(rec)
    levels, text = level_and_text(validate_record(rec))
    assert levels == {level}, text
    assert expect in text, text


def test_blob_round_trip_in_base64():
    data = bytes(range(256))
    line = {"kind": "blob", "bid": bid_of(data), "mime": "application/octet-stream", "data": base64.b64encode(data).decode()}
    assert validate_line(line) == []
