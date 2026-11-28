"""Level 2: the structural rules of schema.md 3.1 to 3.4 and canonical-form checks."""

import copy
import unicodedata

import pytest

from feed_me.validate import validate_body
from helpers import find
import world as wd

VID = "sha256:" + "a" * 64
EQ = "sha256:" + "b" * 64


def mini() -> dict:
    """The smallest valid recipe: one ingredient, one step, one product."""
    return {
        "type": "recipe", "schema": 1, "lid": wd.lid_for("recipe", "mini"), "author": wd.AUTHOR, "prev": [], "name": "Mini",
        "foods": [
            {"pkey": "aaaaaaaa", "ingredient": VID, "qty": {"v": "1", "u": "each"}, "seq": 1},
            {"pkey": "bbbbbbbb", "name": "Result", "qty": {"v": "1", "u": "portion"}},
        ],
        "steps": [{"pkey": "cccccccc", "duration": 60, "in": ["aaaaaaaa"], "out": ["bbbbbbbb"], "seq": 1}],
    }


def two_step() -> dict:
    """ingredient -> s1 -> mid -> s2 -> result, with an oven allocation acquired by s1."""
    b = mini()
    b["foods"] = [
        {"pkey": "aaaaaaaa", "ingredient": VID, "qty": {"v": "1", "u": "each"}, "seq": 1},
        {"pkey": "bbbbbbbb", "name": "Result", "qty": {"v": "1", "u": "portion"}},
        {"pkey": "dddddddd", "name": "Middle"},
    ]
    b["steps"] = [
        {"pkey": "cccccccc", "duration": 60, "in": ["aaaaaaaa"], "out": ["dddddddd"], "seq": 1,
         "equipment": [{"akey": "eeeeeeee", "equipment": EQ}]},
        {"pkey": "ffffffff", "duration": 60, "in": ["dddddddd"], "out": ["bbbbbbbb"], "seq": 2},
    ]
    return b


def problems(body, mode="final"):
    ps = validate_body(body, mode)
    return {p.level for p in ps}, " | ".join(str(p) for p in ps)


def test_the_minimal_recipe_is_valid():
    assert validate_body(mini(), "final") == []
    assert validate_body(two_step(), "final") == []


def test_pie_has_a_partition_and_a_valid_allocation_chain(world):
    pie = world.body("recipe:apple-pie")
    (part,) = [s for s in pie["steps"] if s.get("auto")]
    assert part["duration"] == 0 and len(part["out"]) == 2 and "name" not in part
    held = {f["name"]: f.get("holds") for f in pie["foods"] if "name" in f}
    assert held["crust"] == held["raw pie"] == held["baked pie"]
    assert held["hot oven"] != held["crust"]
    assert validate_body(pie, "final") == []


CASES = []


def case(label, build, expect, level=2):
    CASES.append(pytest.param(build, level, expect, id=label))


def m(fn):
    def build():
        b = mini()
        fn(b)
        return b
    return build


def t(fn):
    def build():
        b = two_step()
        fn(b)
        return b
    return build


case("duplicate part key", m(lambda b: b["steps"][0].update(pkey="aaaaaaaa")), "already used")
case("allocation key reuses a step key", t(lambda b: b["steps"][0]["equipment"][0].update(akey="ffffffff")), "already used")
case("step reads a food that does not exist", m(lambda b: b["steps"][0].update({"in": ["dddddddd"]})), "refers to nothing")
case("step reads a step", m(lambda b: b["steps"][0].update({"in": ["cccccccc"]})), "a step, not a food")
case("two producers", t(lambda b: b["steps"][1].update(out=["bbbbbbbb", "dddddddd"])), "2 producers")
case("two consumers", t(lambda b: b["steps"][1].update({"in": ["dddddddd", "aaaaaaaa"]})), "2 consumers")


def cyclic(b):
    b["foods"] = [
        {"pkey": "aaaaaaaa", "ingredient": VID, "qty": {"v": "1", "u": "each"}, "seq": 1},
        {"pkey": "bbbbbbbb", "name": "One"}, {"pkey": "dddddddd", "name": "Two"}, {"pkey": "gggggggg", "name": "Result"},
    ]
    b["steps"] = [
        {"pkey": "cccccccc", "duration": 1, "in": ["aaaaaaaa", "dddddddd"], "out": ["bbbbbbbb"], "seq": 1},
        {"pkey": "ffffffff", "duration": 1, "in": ["bbbbbbbb"], "out": ["dddddddd", "gggggggg"], "seq": 2},
    ]


case("cycle", m(cyclic), "has a cycle")
case("initial food with no ingredient", m(lambda b: b["foods"].append({"pkey": "dddddddd", "name": "Lonely"}) or b["steps"][0].update({"in": ["aaaaaaaa", "dddddddd"]})),
     "must be bound to an ingredient or be virtual")
case("ingredient without quantity", m(lambda b: b["foods"][0].pop("qty")), "needs a quantity")
case("produced food bound to an ingredient", m(lambda b: b["foods"][1].update(ingredient=VID)), "produced food is not bound")
case("virtual food with a quantity", m(lambda b: b["foods"][1].update(virtual=True)), "virtual food has no qty")
case("nutrition on a produced food", m(lambda b: b["foods"][1].update(nutrition={"kcal": "1"})), "nutrition overrides apply to ingredient-bound")
case("portion of an ingredient", m(lambda b: b["foods"][0]["qty"].update(u="portion")), "portion is for produced food")
case("holds an allocation that is never acquired", m(lambda b: b["foods"][1].update(holds=["eeeeeeee"])), "never acquired")


def misplaced_hold(b):
    b["foods"][2]["holds"] = ["eeeeeeee"]
    b["steps"][1]["equipment"] = b["steps"][0].pop("equipment")


case("holds an allocation its producer does not hold", t(misplaced_hold), "not held by the step that produces")
case("initial food holds an allocation", t(lambda b: b["foods"][0].update(holds=["eeeeeeee"])), "initial food cannot hold")
case("loads on an allocation the step does not hold", t(lambda b: b["steps"][1].update(loads={"eeeeeeee": 1})), "does not hold allocation")
case("allocation passed to two outputs", t(lambda b: (b["foods"].append({"pkey": "hhhhhhhh", "name": "Other", "holds": ["eeeeeeee"]}),
                                                      b["foods"][2].update(holds=["eeeeeeee"]),
                                                      b["steps"][0].update(out=["dddddddd", "hhhhhhhh"]),
                                                      b["steps"][1].update({"in": ["dddddddd", "hhhhhhhh"]}))), "passed on by both")
case("active exceeds duration", m(lambda b: b["steps"][0].update(active=61)), "active time exceeds")
case("only a virtual final food", m(lambda b: b["foods"][1].pop("qty") and b["foods"][1].update(virtual=True)), "at least one final")
case("two disconnected parts", m(lambda b: (b["foods"].extend([{"pkey": "dddddddd", "ingredient": VID, "qty": {"v": "1", "u": "g"}, "seq": 2}, {"pkey": "gggggggg", "name": "Other"}]),
                                          b["steps"].append({"pkey": "ffffffff", "duration": 1, "in": ["dddddddd"], "out": ["gggggggg"], "seq": 2}))), "not connected")
case("no steps", m(lambda b: b.pop("steps")), "at least one step")
case("member reference in a recipe", m(lambda b: b["steps"][0].update({"in": ["aaaaaaaa", "dddddddd.eeeeeeee"]})), "outside a menu")
case("tags out of order", lambda: {**mini(), "tags": ["b", "a"]}, "not sorted")
case("foods out of order", m(lambda b: b["foods"].reverse()), "not sorted")
case("step inputs out of order", t(lambda b: (b["foods"].append({"pkey": "hhhhhhhh", "ingredient": VID, "qty": {"v": "2", "u": "g"}, "seq": 2}),
                                              b["steps"][0].update({"in": ["hhhhhhhh", "aaaaaaaa"]}))), "not sorted")
case("name not in NFC", m(lambda b: b.update(name=unicodedata.normalize("NFD", "Café"))), "NFC")
case("step text with trailing space", m(lambda b: b["steps"][0].update(text="Mix \nwell")), "trailing whitespace")
case("description ending in newline", m(lambda b: b.update(description="Nice.\n")), "ends with a newline")
case("ingredient converts a mass unit", lambda: {**wd_body("ingredient:potato"), "grams_per": {"kg": "1000"}}, "mass unit")


def wd_body(name):
    return copy.deepcopy(_world().versions[name]["body"])


_W = []


def _world():
    if not _W:
        _W.append(wd.full_world())
    return _W[0]


def duplicate_state():
    b = wd_body("equipment:oven")
    b["states"].append(dict(b["states"][0]))
    return b


case("equipment declares a state twice", duplicate_state, "declared twice")


@pytest.mark.parametrize("build, level, expect", CASES)
def test_structural_faults_fail_level_2(build, level, expect):
    levels, text = problems(build())
    assert levels == {level}, text
    assert expect in text, text


# ---- menus -----------------------------------------------------------------------------------------------------------


def menu(world):
    return world.body("menu:dinner")


def test_menu_faults(world):
    m1 = menu(world)["members"][0]["mkey"]
    m2 = menu(world)["members"][1]["mkey"]

    b = menu(world)
    b["steps"][0]["in"] = [f"{m1}.22222223", "77777777.22222223"]
    assert "unknown member" in problems(b)[1]

    b = menu(world)
    b["steps"][0]["out"].append(f"{m1}.22222223")
    assert "may not produce a member's food" in problems(b)[1]

    b = menu(world)
    b["steps"][0]["in"] = b["steps"][0]["in"][:1]
    assert problems(b) == ({2}, "L2 /: the graph is not connected (2 separate parts)")

    b = menu(world)
    b["steps"].append({"pkey": "ffffffff", "duration": 1, "in": list(b["steps"][0]["in"]), "out": ["gggggggg"], "seq": 2})
    b["foods"].append({"pkey": "gggggggg"})
    assert "2 consumers" in problems(b)[1]

    b = menu(world)
    del b["members"]
    levels, text = problems(b)
    assert levels == {2} and "at least one member" in text

    b = menu(world)
    assert m1 != m2 and validate_body(b, "final") == []


def test_menu_can_use_one_recipe_twice(world):
    b = menu(world)
    pie = b["members"][1]
    b["members"].append({"mkey": "77777777", "recipe": pie["recipe"]})
    b["members"].sort(key=lambda x: x["mkey"])
    final_food = b["steps"][0]["in"][1].split(".")[1]
    b["steps"][0]["in"] = sorted(b["steps"][0]["in"] + [f"77777777.{final_food}"])
    assert validate_body(b, "final") == []


# ---- draft profile ---------------------------------------------------------------------------------------------------


def test_drafts_may_be_incomplete():
    b = mini()
    b.pop("prev")
    b.pop("steps")
    assert validate_body(b, "draft") == []
    b["foods"].append({"pkey": "dddddddd", "name": "Lonely"})
    assert validate_body(b, "draft") == []
    b["foods"][0].pop("qty")
    assert validate_body(b, "draft") == []


def test_drafts_may_hold_unchecked_allocations():
    b = two_step()
    b.pop("prev")
    b["foods"][1]["holds"] = ["eeeeeeee"]
    assert validate_body(b, "draft") == []
    assert validate_body({**b, "prev": []}, "final") != []


def test_drafts_need_not_be_sorted():
    b = mini()
    b.pop("prev")
    b["foods"].reverse()
    b["tags"] = ["b", "a"]
    assert validate_body(b, "draft") == []


def test_drafts_still_reject_broken_graphs():
    b = mini()
    b.pop("prev")
    cyclic(b)
    assert "cycle" in problems(b, "draft")[1]
    b = mini()
    b.pop("prev")
    b["steps"][0]["out"] = ["bbbbbbbb", "zzzzzzzz"]
    assert "refers to nothing" in problems(b, "draft")[1]
    b = mini()
    b.pop("prev")
    b["steps"][0]["pkey"] = "aaaaaaaa"
    assert "already used" in problems(b, "draft")[1]


def test_nodes_can_be_found_by_helper(world):
    pie = world.body("recipe:apple-pie")
    assert find(pie["steps"], name="Bake")["loads"]
