import re

from feed_me.env import Env, slugify, uuid5
from feed_me.validate import level1


def test_deterministic_env_repeats():
    a, b = Env.deterministic(7), Env.deterministic(7)
    assert [a.uuid() for _ in range(3)] == [b.uuid() for _ in range(3)]
    assert [a.key() for _ in range(3)] == [b.key() for _ in range(3)]
    assert [a.now() for _ in range(3)] == [b.now() for _ in range(3)]
    assert Env.deterministic(8).uuid() != Env.deterministic(7).uuid()


def test_generated_values_have_the_schema_forms():
    e = Env.deterministic(1)
    assert level1(e.uuid(), "defs.json#/$defs/uuid") == []
    assert re.fullmatch(r"[a-z2-7]{8}", e.key())
    assert level1(e.now(), "defs.json#/$defs/ts") == []
    assert level1(e.device, "defs.json#/$defs/uuid") == []


def test_time_advances_and_stamps_sort():
    e = Env.deterministic(1, step_seconds=30)
    t1, t2 = e.now(), e.now()
    assert t1 < t2
    stamps = [e.stamp() for _ in range(5)]
    assert stamps == sorted(stamps) and len(set(stamps)) == 5


def test_system_env_makes_valid_values():
    e = Env.system()
    assert level1(e.uuid(), "defs.json#/$defs/uuid") == [] and level1(e.now(), "defs.json#/$defs/ts") == []
    assert len({e.key() for _ in range(50)}) == 50


def test_imported_lineages_are_stable():
    ns = Env.deterministic(1).uuid()
    assert uuid5(ns, "recipe", "ora:123") == uuid5(ns, "recipe", "ora:123")
    assert uuid5(ns, "recipe", "ora:123") != uuid5(ns, "recipe", "ora:124")
    assert uuid5(ns, "recipe", "x") != uuid5(Env.deterministic(2).uuid(), "recipe", "x")
    assert level1(uuid5(ns, "recipe", "x"), "defs.json#/$defs/uuid") == []


def test_slugify():
    assert slugify("Crème brûlée & más!") == "creme-brulee-mas"
    assert slugify("  ---  ") == "untitled"
    assert slugify("Aloo gobi") == "aloo-gobi"
