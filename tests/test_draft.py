"""Draft editing: the operations a UI applies to a working copy."""

import pytest

from feed_me.draft import Draft, DraftError, qty
from feed_me.env import Env
import world as wd

ING = wd.lid_for("ingredient", "x")
EQ = wd.lid_for("equipment", "y")


def new(keys=None) -> Draft:
    env = Env.deterministic(3)
    return Draft.create("recipe", "Test", wd.AUTHOR, wd.lid_for("recipe", "t"), keys or env.key)


def curry() -> Draft:
    d = new()
    a = d.add_ingredient(ING, "3 each")
    b = d.add_ingredient(ING, "1 tsp")
    mid = d.add_food("Mid")
    out = d.add_food("Curry", amount="4 portion")
    d.add_step("Prep", duration=300, active=300, ins=[a], outs=[mid])
    d.add_step("Cook", duration=900, ins=[mid, b], outs=[out])
    return d


def test_a_built_draft_is_valid_and_final_once_references_are_versions():
    d = curry()
    assert d.problems() == []
    for f in d.body["foods"]:
        if "ingredient" in f:
            f["ingredient"] = "sha256:" + "a" * 64
    assert d.problems("final") == []
    assert [s["seq"] for s in d.body["steps"]] == [1, 2]
    assert sorted(f["seq"] for f in d.body["foods"] if "ingredient" in f) == [1, 2]


def test_snapshot_is_normalized_and_independent():
    d = curry()
    snap = d.snapshot()
    assert [f["pkey"] for f in snap["foods"]] == sorted(f["pkey"] for f in snap["foods"])
    snap["name"] = "changed"
    assert d.body["name"] == "Test"


def test_quantities():
    assert qty("0.50 cup") == {"v": "0.5", "u": "cup"}
    with pytest.raises(DraftError):
        qty("lots")


def test_fixed_fields_cannot_be_edited():
    d = new()
    for k in ("type", "lid", "author", "schema", "prev"):
        with pytest.raises(DraftError):
            d.set(**{k: "x"})
    d.set(tags=["a"], description="x")
    d.set(description=None)
    assert "description" not in d.body and d.body["tags"] == ["a"]


def test_keys_never_collide_even_when_the_generator_repeats():
    seq = iter(["aaaaaaaa", "aaaaaaaa", "aaaaaaaa", "bbbbbbbb", "cccccccc"])
    d = new(keys=lambda: next(seq))
    assert [d.add_food("a"), d.add_food("b"), d.add_food("c")] == ["aaaaaaaa", "bbbbbbbb", "cccccccc"]


def test_keys_the_lineage_has_used_are_not_reused():
    d = Draft.create("recipe", "T", wd.AUTHOR, wd.lid_for("recipe", "t"), iter(["aaaaaaaa", "bbbbbbbb"]).__next__, used_keys={"aaaaaaaa"})
    assert d.add_food("x") == "bbbbbbbb"


def test_lookups_by_name_and_key_and_ambiguity():
    d = curry()
    assert d.food("Mid") is d.food(d.food("Mid")["pkey"])
    d.add_food("Mid")
    with pytest.raises(DraftError, match="2 foods"):
        d.food("Mid")
    with pytest.raises(DraftError, match="0 steps"):
        d.step("nope")


def test_a_food_has_one_producer():
    d = curry()
    with pytest.raises(DraftError, match="already produced"):
        d.produce("Prep", "Curry")
    d.produce("Prep", "Mid")  # again: no change


def test_using_a_food_twice_inserts_a_partition_step():
    d = curry()
    salt = d.add_ingredient(ING, "1 tsp")
    d.add_step("Season", duration=60, ins=[salt], outs=[d.add_food("Seasoned")])
    d.consume("Cook", salt)
    (p,) = [s for s in d.body["steps"] if s.get("auto")]
    assert p["duration"] == 0 and p["in"] == [salt] and len(p["out"]) == 2
    assert d.consumer(salt) is p
    assert salt not in d.step("Season")["in"] and salt not in d.step("Cook")["in"]
    assert d.problems() == []
    assert sorted(s["seq"] for s in d.body["steps"]) == [1, 2, 3, 4], "the partition made room in the order"
    consumers = [d.consumer(g) for g in p["out"]]
    assert p["seq"] < min(c["seq"] for c in consumers), "it sits before its first consumer"


def test_a_third_use_extends_the_partition_and_unusing_collapses_it():
    d = curry()
    salt = d.add_ingredient(ING, "1 tsp")
    for n in ("A", "B", "C"):
        d.add_step(n, duration=1, ins=[salt], outs=[d.add_food(n + "out")])
    (p,) = [s for s in d.body["steps"] if s.get("auto")]
    assert len(p["out"]) == 3
    d.unconsume("C", salt)
    assert len(p["out"]) == 2 and "in" not in d.step("C")
    d.unconsume("B", salt)
    assert not [s for s in d.body["steps"] if s.get("auto")], "a partition with one output disappears"
    assert d.step("A")["in"] == [salt]
    assert len([f for f in d.body["foods"] if set(f) == {"pkey"}]) == 0, "its anonymous outputs went too"


def test_removing_a_partitioned_food_removes_the_partition():
    d = curry()
    salt = d.add_ingredient(ING, "1 tsp")
    for n in ("A", "B"):
        d.add_step(n, duration=1, ins=[salt], outs=[d.add_food(n + "out")])
    d.remove(salt)
    assert not [s for s in d.body["steps"] if s.get("auto")]
    assert "in" not in d.step("A") and "in" not in d.step("B")


def test_removing_a_step_cleans_everything_that_mentions_it():
    d = new()
    i = d.add_ingredient(ING, "1 each")
    hot = d.add_food("Hot", virtual=True)
    pre = d.add_step("Pre", duration=1, outs=[hot])
    ak = d.add_alloc(pre, EQ, load=0, state={"temp_c": "200"})
    d.hold(hot, ak)
    mid = d.add_food()
    bake = d.add_step("Bake", duration=1, ins=[i, hot], outs=[mid])
    d.load(bake, ak, 1)
    d.add_step("Serve", duration=1, ins=[mid], outs=[d.add_food("Done")])
    d.remove("Pre")
    assert "holds" not in d.food("Hot") and "loads" not in d.step("Bake")
    d.remove("Bake")
    assert mid not in {f["pkey"] for f in d.body["foods"]}, "an anonymous output goes with its producer"
    assert "in" not in d.step("Serve")
    with pytest.raises(DraftError):
        d.remove("Pre")


def test_remove_alloc_and_retarget():
    d = new()
    i = d.add_ingredient(ING, "1 each")
    s = d.add_step("S", duration=1, ins=[i], outs=[d.add_food("F", holds=[])])
    ak = d.add_alloc(s, EQ, count=2)
    d.hold("F", ak)
    d.load(s, ak, 2)
    d.remove_alloc(s, ak)
    assert "equipment" not in d.step("S") and "holds" not in d.food("F") and "loads" not in d.step("S")
    d.retarget(i, {"unresolved": "granny smith"})
    assert d.food(i)["ingredient"] == {"unresolved": "granny smith"}
    with pytest.raises(DraftError):
        d.retarget(d.food("F")["pkey"], ING)


def test_order_operations():
    d = curry()
    d.add_step("Last", duration=1)
    d.move_step("Last", 1)
    assert [s["name"] for s in sorted(d.body["steps"], key=lambda s: s["seq"])] == ["Last", "Prep", "Cook"]
    d.body["steps"][0]["seq"] = 40
    d.renumber()
    assert sorted(s["seq"] for s in d.body["steps"]) == [1, 2, 3]


def test_menu_members():
    m = Draft.create("menu", "M", wd.AUTHOR, wd.lid_for("menu", "m"), Env.deterministic(1).key)
    k1, k2 = m.add_member(wd.lid_for("recipe", "a")), m.add_member(wd.lid_for("recipe", "b"), "2")
    s = m.add_step("Serve", duration=1, outs=[m.add_food("Meal")])
    m.consume_member_food(s, k1, "22222222")
    with pytest.raises(DraftError, match="already consumed"):
        m.consume_member_food(s, k1, "22222222")
    m.consume_member_food(s, k2, "33333333")
    m.remove_member(k1)
    assert m.step("Serve")["in"] == [f"{k2}.33333333"]
    m.remove_member(k2)
    assert "members" not in m.body and "in" not in m.step("Serve")


def test_dish_drafts_are_not_graphs():
    d = Draft.create("dish", "Cooked", wd.AUTHOR, wd.lid_for("dish", "d"), Env.deterministic(1).key, of=wd.lid_for("recipe", "r"),
                     of_lid=wd.lid_for("recipe", "r"))
    assert d.problems() == []
