"""The human text format: parse, render, round trips and refusals."""

import copy
import re

import pytest

from feed_me import text
from feed_me.text import SeqKeys, TextError
from feed_me.textcodec import fmt_dur, norm_dec, parse_dur, random_keys
from feed_me.validate import validate_body
from helpers import find, relabel
import world as wd

R = None


def resolver(world):
    return world.resolver


def parse(world, src, **kw):
    kw.setdefault("keygen", SeqKeys())
    kw.setdefault("author", wd.AUTHOR)
    return text.parse(src, resolver=world.resolver, **kw)


ALL = sorted(wd.full_world().drafts)  # "kind:slug" of every parsed example


# ---- parsing the examples ---------------------------------------------------------------------------------------------


def test_aloo_gobi_parses_to_the_expected_graph(world):
    b = parse(world, world.texts["recipe:aloo-gobi"]).body
    assert b["type"] == "recipe" and b["name"] == "Aloo gobi" and b["author"] == wd.AUTHOR
    assert b["course"] == ["main"] and b["origin"] == {"cultures": ["indian"]} and b["difficulty"] == 2
    assert b["tags"] == ["home", "vegan"]
    assert b["credits"] == [{"role": "source", "name": "Prototype catalog", "url": "https://example.org/aloo-gobi"}]
    assert b["notes"] == "Serve with rice.\n\nLeftovers keep three days."
    assert len(b["foods"]) == 4 + 1 + 2 and len(b["steps"]) == 3  # 4 ingredients, the product, two intermediates
    fry = find(b["steps"], name="Fry")
    assert fry["duration"] == 1500 and fry["active"] == 480 and len(fry["in"]) == 4 and len(fry["out"]) == 1
    assert fry["text"].count("\n") == 3 and "\n\n" in fry["text"]
    assert [s["seq"] for s in sorted(b["steps"], key=lambda s: s["seq"])] == [1, 2, 3]
    ingredients = sorted((f for f in b["foods"] if "ingredient" in f), key=lambda f: f["seq"])
    assert [f["qty"] for f in ingredients] == [{"v": "3", "u": "each"}, {"v": "0.75", "u": "each"}, {"v": "3", "u": "tbsp"}, {"v": "1.5", "u": "tsp"}]
    product = find(b["foods"], name="Aloo gobi")
    assert product["qty"] == {"v": "4", "u": "portion"} and "seq" not in product
    assert validate_body(b, "draft") == []


def test_pie_parses_allocations_and_a_partition(world):
    b = parse(world, world.texts["recipe:apple-pie"]).body
    pre = find(b["steps"], name="Preheat the oven")
    (oven,) = pre["equipment"]
    assert oven["state"] == {"temp_c": "200"} and oven["load"] == 0 and oven["equipment"] == world.lid("equipment:oven")
    hot = find(b["foods"], name="hot oven")
    assert hot["virtual"] is True and hot["holds"] == [oven["akey"]]
    assert find(b["steps"], name="Bake")["loads"] == {oven["akey"]: 1}
    assert find(b["foods"], name="baked pie")["max_hold"] == 7200
    (part,) = [s for s in b["steps"] if s.get("auto")]
    assert part["duration"] == 0 and len(part["out"]) == 2 and len(part["in"]) == 1
    sugar = next(f for f in b["foods"] if f["pkey"] == part["in"][0])
    assert sugar["qty"] == {"v": "100", "u": "g"}
    for g in part["out"]:
        assert find(b["foods"], pkey=g).keys() == {"pkey"}
    # the partition sits just before the first step that consumes one of its outputs
    ranked = sorted(b["steps"], key=lambda s: s["seq"])
    i = ranked.index(part)
    assert part["out"][0] in ranked[i + 1].get("in", []) or part["out"][1] in ranked[i + 1].get("in", [])
    assert [s["seq"] for s in ranked] == list(range(1, 8))
    assert validate_body(b, "draft") == []


def test_authoring_from_scratch(world):
    src = "ingredient: Plum\naisle: produce\n"
    with pytest.raises(TextError, match="no author"):
        text.parse(src)
    doc = text.parse(src, author=wd.AUTHOR)
    assert re.match(r"^[0-9a-f-]{36}$", doc.body["lid"]) and doc.slug is None
    assert validate_body(doc.body, "draft") == []
    assert text.parse(src, author=wd.AUTHOR).body["lid"] != doc.body["lid"], "each new document gets its own lineage"


def test_comments_and_blank_lines_are_ignored(world):
    src = "# a comment\n\nrecipe: X\n\n# another\nlid: " + wd.lid_for("recipe", "x") + "\n  \n"
    assert text.parse(src, author=wd.AUTHOR).body["name"] == "X"


def test_decimals_and_durations_are_normalized():
    assert [norm_dec(s) for s in ("0.50", ".5", "3", "3.0", "007", "-0", "1.250")] == ["0.5", "0.5", "3", "3", "7", "0", "1.25"]
    assert parse_dur("1h30m") == 5400 and parse_dur("90s") == 90 and parse_dur("2h") == 7200 and parse_dur("0s") == 0
    assert [fmt_dur(n) for n in (0, 59, 60, 3661, 7200)] == ["0s", "59s", "1m", "1h1m1s", "2h"]
    with pytest.raises(TextError):
        parse_dur("")
    with pytest.raises(TextError):
        parse_dur("1.5h")


def test_unquoted_and_quoted_names_in_lists(world):
    src = """\
recipe: Quotes
ingredients:
  ?"all-purpose flour" = 1 cup
  salt = 1 tsp as sodium

step: First
  time: 1m
  in: all-purpose flour, sodium
  out: "sauce, thick", "_odd", plain ^77777777
"""
    b = text.parse(src, resolver=world.resolver, keygen=SeqKeys(), author=wd.AUTHOR).body
    names = {f.get("name") for f in b["foods"]}
    assert {"sauce, thick", "_odd", "plain"} <= names
    assert find(b["foods"], name="plain")["pkey"] == "77777777"
    flour = find(b["foods"], seq=1)
    assert flour["ingredient"] == {"unresolved": "all-purpose flour"} and "name" not in flour
    assert find(b["foods"], seq=2)["ingredient"] == world.lid("ingredient:salt")


def test_strict_and_lenient_slugs(world):
    src = "recipe: X\ningredients:\n  mystery = 1 each\nstep: S\n  time: 1m\n  in: mystery\n  out: Y\n"
    with pytest.raises(TextError, match="unknown ingredient 'mystery'") as e:
        text.parse(src, resolver=world.resolver, author=wd.AUTHOR)
    assert e.value.line == 3
    b = text.parse(src, resolver=world.resolver, author=wd.AUTHOR, strict=False).body
    assert find(b["foods"], seq=1)["ingredient"] == {"unresolved": "mystery", "hint": "ingredient:mystery"}


# ---- the round trips ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ALL)
def test_text_to_json_to_text_reaches_a_fixed_point(world, name):
    r1 = text.render(parse(world, world.texts[name]).body, resolver=world.resolver)
    r2 = text.render(parse(world, r1).body, resolver=world.resolver)
    assert r1 == r2
    again = text.render(parse(world, r2).body, resolver=world.resolver)
    assert again == r1


@pytest.mark.parametrize("name", ALL)
def test_json_to_text_to_json_is_exact_with_keys(world, name):
    d = world.draft(name)
    slug = world.versions[name]["env"]["slug"]
    t = text.render(d, resolver=world.resolver, slug=slug, keys=True)
    back = text.parse(t, resolver=world.resolver)
    assert back.body == d
    assert back.slug == slug


@pytest.mark.parametrize("name", ALL)
def test_json_to_text_to_json_is_exact_up_to_keys_without_them(world, name):
    d = world.draft(name)
    t = text.render(d, resolver=world.resolver)
    assert "^" not in t.replace("\n^", "") or name.startswith("menu")  # no markers (a menu's m1.<key> refs are not markers)
    back = text.parse(t, resolver=world.resolver, keygen=SeqKeys(1000)).body
    assert relabel(back) == relabel(d)


def test_without_keys_the_partition_is_folded_and_with_keys_it_is_explicit(world):
    d = world.draft("recipe:apple-pie")
    plain = text.render(d, resolver=world.resolver)
    keyed = text.render(d, resolver=world.resolver, keys=True)
    assert "auto: yes" not in plain and plain.count("sugar") == 3  # the line and two consumers
    assert "auto: yes" in keyed and "time: 0s" in keyed
    assert re.search(r"in: .*sugar", plain.split("step: Make the filling")[1])


def test_a_partition_that_cannot_be_folded_is_written_out(world):
    d = world.draft("recipe:apple-pie")
    (part,) = [s for s in d["steps"] if s.get("auto")]
    part["name"] = "Divide the sugar"
    t = text.render(d, resolver=world.resolver)
    assert "step: Divide the sugar" in t and "auto: yes" in t
    back = text.parse(t, resolver=world.resolver, keygen=SeqKeys(2000)).body
    assert relabel(back) == relabel(d)


def test_explicit_seq_survives(world):
    d = world.draft("recipe:aloo-gobi")
    for s in d["steps"]:
        s["seq"] = {1: 30, 2: 20, 3: 10}[s["seq"]]
    ingredients = [f for f in d["foods"] if "ingredient" in f]
    ingredients[0].pop("seq")
    ingredients[1]["seq"] = 9
    t = text.render(d, resolver=world.resolver, keys=True)
    assert "seq: 30" in t and "seq: -" in t and "seq: 9" in t
    assert text.parse(t, resolver=world.resolver).body == d
    t2 = text.render(d, resolver=world.resolver)
    assert relabel(text.parse(t2, resolver=world.resolver, keygen=SeqKeys(500)).body) == relabel(d)


def test_odd_names_round_trip(world):
    d = world.draft("recipe:aloo-gobi")
    find(d["foods"], name="Aloo gobi")["name"] = 'It\'s a "quote", with a comma'
    find(d["foods"], name="florets")["name"] = "_leading"
    find(d["foods"], name="cubed potatoes")["name"] = "ends like a marker ^22222223"
    d["steps"][0]["name"] = '"quoted" step'
    t = text.render(d, resolver=world.resolver, keys=True)
    assert text.parse(t, resolver=world.resolver).body == d


def test_unresolved_references_round_trip(world):
    d = world.draft("recipe:aloo-gobi")
    f = find(d["foods"], seq=1)
    f["ingredient"] = {"unresolved": "baby potato"}
    g = find(d["foods"], seq=2)
    g["ingredient"] = {"unresolved": "kala-namak", "hint": "ingredient:kala-namak"}
    t = text.render(d, resolver=world.resolver, keys=True)
    assert '?"baby potato" = 3 each' in t and "+kala-namak = 0.75 each" in t
    assert text.parse(t, resolver=world.resolver).body == d
    g["ingredient"] = {"unresolved": "kala-namak", "hint": "something else"}
    with pytest.raises(TextError, match="hint"):
        text.render(d, resolver=world.resolver)


def test_raw_ids_when_the_resolver_does_not_know_the_slug(world):
    d = world.draft("recipe:aloo-gobi")
    t = text.render(d)
    assert "@" + world.lid("ingredient:potato") in t
    assert text.parse(t, keygen=SeqKeys(7000)).body["foods"]  # parses with no resolver at all
    assert relabel(text.parse(t, keygen=SeqKeys(7000)).body) == relabel(d)


def test_allocation_states_and_options_round_trip(world):
    d = world.draft("recipe:apple-pie")
    pre = find(d["steps"], name="Preheat the oven")
    pre["equipment"][0]["state"] = {"temp_c": "200", "fan": "on"}
    pre["equipment"][0]["count"] = 2
    t = text.render(d, resolver=world.resolver, keys=True)
    assert "count=2" in t and "fan=on" in t and "temp_c=200" in t
    assert text.parse(t, resolver=world.resolver).body == d


def test_ingredient_and_equipment_text(world):
    for name in ("ingredient:apple", "ingredient:butter", "equipment:oven", "equipment:pie-pan"):
        d = world.draft(name)
        t = text.render(d, resolver=world.resolver, slug=name)
        assert text.parse(t, resolver=world.resolver).body == d, name
    oven = text.render(world.draft("equipment:oven"), resolver=world.resolver)
    assert "state: temp_c c tolerance=10" in oven and "capacity: 2" in oven
    apple = text.render(world.draft("ingredient:apple"), resolver=world.resolver)
    assert "link: wikipedia https://en.wikipedia.org/wiki/Apple | Apple" in apple


def test_media_links_and_credits_round_trip(world):
    d = world.draft("ingredient:apple")
    d["media"] = [{"bid": "sha256:" + "a" * 64, "mime": "image/png", "alt": "An apple", "caption": "Red"},
                  {"bid": "sha256:" + "b" * 64, "mime": "image/jpeg"}]
    d["links"] = [{"url": "https://example.org/a"}, {"kind": "video", "url": "https://example.org/v", "title": "How"}]
    d["from"] = ["sha256:" + "c" * 64]
    t = text.render(d, resolver=world.resolver)
    assert text.parse(t, resolver=world.resolver).body == d


def test_ids_can_be_left_out_and_the_slug_written(world):
    d = world.draft("recipe:aloo-gobi")
    t = text.render(d, resolver=world.resolver, slug="recipe:aloo-gobi", ids=False)
    assert "lid:" not in t and "author:" not in t and "slug: aloo-gobi" in t
    again = text.parse(t, resolver=world.resolver, author=wd.AUTHOR, lid=d["lid"], keygen=SeqKeys(900))
    assert again.slug == "recipe:aloo-gobi" and again.body["lid"] == d["lid"]


# ---- menus -------------------------------------------------------------------------------------------------------------


def test_menu_text(world):
    d = world.draft("menu:dinner")
    t = text.render(d, resolver=world.resolver)
    assert "member: m1" in t and "member: m2" in t and "recipe: aloo-gobi" in t and "scale: 2" in t
    assert re.search(r"in: m1\.[a-z2-7]{8}, m2\.[a-z2-7]{8}", t)
    assert [m["scale"] for m in d["members"] if "scale" in m] == ["2"]
    back = text.parse(t, resolver=world.resolver, keygen=SeqKeys(300)).body
    assert relabel(back) == relabel(d)
    assert validate_body(back, "draft") == []


def test_menu_errors(world):
    base = "menu: M\nmember: m1\n  recipe: aloo-gobi\nstep: S\n  time: 1m\n  in: {}\n  out: Z\n"
    with pytest.raises(TextError, match="unknown food 'm9.22222223'"):
        text.parse(base.format("m9.22222223"), resolver=world.resolver, author=wd.AUTHOR)
    with pytest.raises(TextError, match="members belong to menus"):
        text.parse("recipe: R\nmember: m1\n  recipe: aloo-gobi\n", resolver=world.resolver, author=wd.AUTHOR)
    with pytest.raises(TextError, match="needs a recipe"):
        text.parse("menu: M\nmember: m1\n  scale: 2\n", resolver=world.resolver, author=wd.AUTHOR)


# ---- refusals ----------------------------------------------------------------------------------------------------------


BAD = [
    ("tab", "recipe: X\n\ttags: a\n", 2, "tabs"),
    ("odd indent", "recipe: X\nstep: S\n   time: 1m\n", 3, "multiple of two"),
    ("deep indent", "recipe: X\nstep: S\n      time: 1m\n", 3, "deeper indentation"),
    ("no entity line", "title: X\n", 1, "first line"),
    ("unknown type", "soup: X\n", 1, "first line"),
    ("empty name", "recipe:\n", 1, "needs a name"),
    ("not a field", "recipe: X\nnonsense\n", 2, "key: value"),
    ("header after a block", "recipe: X\ningredients:\n  salt = 1 tsp\ntags: a\n", 4, "after the first block"),
    ("unknown header field", "recipe: X\nspeed: 3\n", 2, "unknown field 'speed'"),
    ("field of another type", "ingredient: X\ncapacity: 2\n", 2, "unknown field"),
    ("blocks in an ingredient", "ingredient: X\nstep: S\n  time: 1m\n", 2, "no blocks"),
    ("bad slug", "recipe: X\nslug: Bad Slug\n", 2, "bad slug"),
    ("bad integer", "recipe: X\ndifficulty: hard\n", 2, "not an integer"),
    ("bad word", "recipe: X\ntags: Vegan\n", 2, "lowercase word"),
    ("bad credit", "recipe: X\ncredit: nobody\n", 2, "credit is"),
    ("bad media", "recipe: X\nmedia: justone\n", 2, "media is"),
    ("empty text block", "recipe: X\nnotes: |\ntags: a\n", 2, "empty text block"),
    ("ingredient line without =", "recipe: X\ningredients:\n  salt 1 tsp\n", 3, "ingredient line"),
    ("bad quantity", "recipe: X\ningredients:\n  salt = lots\n", 3, "ingredient line"),
    ("negative quantity", "recipe: X\ningredients:\n  salt = -1 tsp\n", 3, "negative"),
    ("bad decimal", "recipe: X\ningredients:\n  salt = 1,5 tsp\n", 3, "not a decimal"),
    ("bad ingredient token", "recipe: X\ningredients:\n  Salt = 1 tsp\n", 3, "not a slug"),
    ("bad raw id", "recipe: X\ningredients:\n  @nope = 1 tsp\n", 3, "lineage or version ID"),
    ("food declared twice", "recipe: X\ningredients:\n  salt = 1 tsp\n  salt = 2 tsp\n", 4, "declared twice"),
    ("step without time", "recipe: X\nstep: S\n  in: salt\n", 2, "needs 'time:'"),
    ("bad time", "recipe: X\nstep: S\n  time: soon\n", 3, "not a duration"),
    ("bad time form", "recipe: X\nstep: S\n  time: 5m 3m\n", 3, "time is"),
    ("unknown step field", "recipe: X\nstep: S\n  time: 1m\n  hurry: yes\n", 4, "unknown step field"),
    ("unknown food", "recipe: X\nstep: S\n  time: 1m\n  in: ghost\n", 4, "unknown food 'ghost'"),
    ("two producers", "recipe: X\nstep: A\n  time: 1m\n  out: Z\nstep: B\n  time: 1m\n  out: Z\n", 7, "produced by two steps"),
    ("food listed twice", "recipe: X\nstep: A\n  time: 1m\n  out: Z\nstep: B\n  time: 1m\n  in: Z, Z\n", 7, "listed twice"),
    ("empty list item", "recipe: X\nstep: A\n  time: 1m\n  out: Z,, Y\n", 4, "empty item"),
    ("unterminated quote", 'recipe: X\nstep: A\n  time: 1m\n  out: "Z\n', 4, "bad quoted"),
    ("bad escape", 'recipe: X\nstep: A\n  time: 1m\n  out: "Z\\q"\n', 4, "bad escape"),
    ("marker on a food declared elsewhere", "recipe: X\nfood: Z\nstep: A\n  time: 1m\n  out: Z ^22222222\n", 5, "declared elsewhere"),
    ("same key twice", "recipe: X\nstep: A ^22222222\n  time: 1m\n  out: Z ^22222222\n", 4, "used twice"),
    ("unknown allocation label", "recipe: X\nfood: Z\n  holds: nope\nstep: A\n  time: 1m\n  out: Z\n", None, "unknown allocation #nope"),
    ("loads unknown label", "recipe: X\nstep: A\n  time: 1m\n  loads: nope=1\n", None, "unknown allocation #nope"),
    ("allocation label twice", "recipe: X\nstep: A\n  time: 1m\n  with: skillet #a, stovetop #a\n", 4, "used twice"),
    ("bad allocation option", "recipe: X\nstep: A\n  time: 1m\n  with: skillet fast\n", 4, "unrecognized allocation option"),
    ("bad count", "recipe: X\nstep: A\n  time: 1m\n  with: skillet count=two\n", 4, "not an integer"),
    ("unknown equipment", "recipe: X\nstep: A\n  time: 1m\n  with: wok\n", 4, "unknown equipment 'wok'"),
    ("bad scaling", "recipe: X\nstep: A\n  time: 1m\n  scaling: active\n", 4, "key=value"),
    ("bad yes", "recipe: X\nfood: Z\n  virtual: true\n", 3, "expected 'yes'"),
    ("unknown food field", "recipe: X\nfood: Z\n  colour: red\n", 3, "unknown food field"),
    ("ingredients with a value", "recipe: X\ningredients: salt\n", 2, "takes no value"),
    ("carriage return", "recipe: X\r\n", None, "carriage"),
    ("bad equipment state", "equipment: X\nstate: temp_c\n", 2, "state is"),
    ("unknown state option", "equipment: X\nstate: temp_c c wide=1\n", 2, "unknown state option"),
]


@pytest.mark.parametrize("label, src, line, expect", BAD, ids=[b[0] for b in BAD])
def test_bad_text_is_refused_with_its_line(world, label, src, line, expect):
    with pytest.raises(TextError) as e:
        text.parse(src, resolver=world.resolver, author=wd.AUTHOR)
    assert expect in str(e.value)
    if line is not None:
        assert e.value.line == line, str(e.value)


def test_text_that_parses_but_is_not_valid_is_caught_by_validation(world):
    src = "recipe: X\ningredients:\n  salt = 1 tsp\nstep: A\n  time: 1m active 5m\n  in: salt\n  out: Z\n"
    b = text.parse(src, resolver=world.resolver, author=wd.AUTHOR).body
    problems = validate_body(b, "draft")
    assert any("active time exceeds" in p.message for p in problems)
    src = "recipe: X\ningredients:\n  salt = 1 tsp\nstep: A\n  time: 1m\n  in: salt, B\n  out: A2\nstep: B\n  time: 1m\n  in: A2\n  out: B\n"
    b = text.parse(src, resolver=world.resolver, author=wd.AUTHOR).body
    assert any("cycle" in p.message for p in validate_body(b, "draft"))


# ---- what cannot be written ----------------------------------------------------------------------------------------------


def test_dishes_are_not_text(world):
    with pytest.raises(TextError, match="does not cover dish"):
        text.render(world.body("dish:pie-1"))


def test_duplicate_food_names_are_refused_not_mangled(world):
    d = world.draft("recipe:aloo-gobi")
    find(d["foods"], name="florets")["name"] = "cubed potatoes"
    with pytest.raises(TextError, match="share the handle"):
        text.render(d, resolver=world.resolver)


def test_slug_of_the_wrong_type_is_refused(world):
    with pytest.raises(TextError, match="not a recipe slug"):
        text.render(world.draft("recipe:aloo-gobi"), slug="ingredient:potato")


def test_allocation_referenced_but_never_acquired_is_refused(world):
    d = world.draft("recipe:apple-pie")
    find(d["steps"], name="Preheat the oven").pop("equipment")
    with pytest.raises(TextError, match="never acquired"):
        text.render(d, resolver=world.resolver)


def test_duplicate_ingredient_handles_get_suffixes(world):
    d = world.draft("recipe:aloo-gobi")
    salt = find(d["foods"], ingredient=world.lid("ingredient:salt"))
    second = copy.deepcopy(salt)
    second["pkey"] = "77777777"
    second["seq"] = 5
    d["foods"].append(second)
    step = find(d["steps"], name="Cut the potatoes")
    step["in"] = sorted(step["in"] + ["77777777"])
    t = text.render(d, resolver=world.resolver, keys=True)
    assert "salt = 1.5 tsp ^" in t and "as salt-2" in t
    assert text.parse(t, resolver=world.resolver).body == d


# ---- keys ----------------------------------------------------------------------------------------------------------------


def test_seq_keys_are_deterministic_increasing_and_valid():
    k = SeqKeys()
    keys = [k() for _ in range(40)]
    assert keys == sorted(keys) and len(set(keys)) == 40
    assert all(re.match(r"^[a-z2-7]{8}$", x) for x in keys)
    assert SeqKeys()() == keys[0]


def test_random_keys_look_right_and_differ():
    k = random_keys()
    keys = {k() for _ in range(200)}
    assert len(keys) == 200 and all(re.match(r"^[a-z2-7]{8}$", x) for x in keys)


def test_markers_keep_part_identity_across_an_edit(world):
    """Editing the text of a stored draft keeps the keys of parts that were not removed (identity 5.6)."""
    d = world.draft("recipe:aloo-gobi")
    t = text.render(d, resolver=world.resolver, keys=True)
    edited = t.replace("time: 6m active 6m", "time: 8m active 8m", 1).replace("step: Fry", "step: Fry the lot")
    b = text.parse(edited, resolver=world.resolver).body
    assert {s["pkey"] for s in b["steps"]} == {s["pkey"] for s in d["steps"]}
    assert {f["pkey"] for f in b["foods"]} == {f["pkey"] for f in d["foods"]}
    assert find(b["steps"], name="Fry the lot")["pkey"] == find(d["steps"], name="Fry")["pkey"]
    t_new = edited.replace("step: Fry the lot", "step: Garnish\n  time: 1m\n\nstep: Fry the lot", 1)
    b2 = text.parse(t_new, resolver=world.resolver, keygen=SeqKeys(4000)).body
    assert len(b2["steps"]) == 4 and {s["pkey"] for s in d["steps"]} <= {s["pkey"] for s in b2["steps"]}
