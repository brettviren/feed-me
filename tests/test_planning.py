"""Preparing a timeline problem from a recipe, a scale and a kitchen (docs/design/derived-plans.md 3.3): capacity planning, rounds in series, chains, holds."""

import pytest

from feed_me import planning
from feed_me.plan import solve
from libs import kind, user
from plan_check import violations


def kitchen(lib, *ovens, cooks=None, **extra):
    """A kitchen of mine with the given equipment items: (equipment lineage, count, capacity)."""
    env = lib.env
    rec = {"kind": "record", "type": "kitchen", "id": env.uuid(), "owner": lib.uid, "created": env.now(), "stamp": env.stamp(), "name": "Home",
           "members": [{"eid": env.uuid(), "stamp": env.stamp(), "uid": lib.uid, "role": "owner"}],
           "equipment": [{"eid": env.uuid(), "stamp": env.stamp(), "equipment": {"lid": lid, "vid": lib.store.heads(lid)[-1]}, "count": count, **({"capacity": cap} if cap else {})}
                         for lid, count, cap in ovens], **extra}
    if cooks:
        rec["cooks"] = cooks
    lib.store.put_record(rec)
    return rec


def tray_bake(lib, oven):
    """prep (10 min hands-on), preheat (15 min, the oven held at 200 C), bake (30 min, one sheet), cool: the recipe of derived-plans.md 3.10 D."""
    flour = kind(lib, "ingredient", "Flour")
    d = lib.create("recipe", "Tray bake")
    f = d.add_ingredient(flour, "250 g")
    dough = d.add_food("dough")
    hot = d.add_food("hot oven", virtual=True)
    done = d.add_food("Tray bake", amount="8 portion")
    d.add_step("Prep", duration=600, active=600, ins=[f], outs=[dough])
    pre = d.add_step("Preheat", duration=900, active=60, outs=[hot])
    ak = d.add_alloc(pre, oven, load=0, state={"temp_c": "200"})
    d.hold(hot, ak)
    bake = d.add_step("Bake", duration=1800, ins=[dough, hot], outs=[done])
    d.load(bake, ak, 1)
    lib.save(d)
    lib.finalize(d.lid)
    return d.lid


def world():
    lib = user("ann", seed=11)
    oven = kind(lib, "equipment", "Oven", capacity=3)
    return lib, oven, tray_bake(lib, oven)


def plan(lib, lid, *ovens, scale="1", cooks=1):
    k = kitchen(lib, *ovens, cooks=cooks)
    p = planning.prepare(lib, lid, kitchen=k, scale=scale)
    return p, solve(p)


def shape(p):
    """(units held, rounds, shares of the bake in each round)"""
    a = p["allocs"][0]
    bake = [t for t in p["tasks"] if t.get("step", t["id"]) == next(t2 for t2 in p["tasks"] if t2["duration"] == 1800)["id"]]
    return a["count"], len(bake), [a["loads"][t["id"]] for t in bake]


def test_one_sheet_in_the_big_oven_bakes_once():
    lib, oven, lid = world()
    p, r = plan(lib, lid, (oven, 1, 3))
    assert shape(p) == (1, 1, [[1]]) and violations(p, r) == []
    assert not [d for d in p["diagnostics"] if d["code"] == "in-series"]


def test_the_doubled_recipe_bakes_two_sheets_together_in_the_big_oven():
    lib, oven, lid = world()
    p, r = plan(lib, lid, (oven, 1, 3), scale="2")
    assert shape(p) == (1, 1, [[2]])


def test_the_doubled_recipe_bakes_in_series_in_a_small_oven():
    lib, oven, lid = world()
    p, r = plan(lib, lid, (oven, 1, 1), scale="2")
    assert shape(p) == (1, 2, [[1], [1]])
    assert [d for d in p["diagnostics"] if d["code"] == "in-series"][0]["rounds"] == 2
    bake = next(s for s in r["plan"] if s["duration"] == 3600)
    assert bake["duration"] == 3600 and [d["code"] for d in r["diagnostics"]] == ["in-series"]


def test_four_sheets_use_the_big_oven_and_the_small_one_together():
    lib, oven, lid = world()
    p, r = plan(lib, lid, (oven, 1, 3), (oven, 1, 1), scale="4")
    assert shape(p) == (2, 1, [[3, 1]])
    assert [len(u) for u in r["units"].values()] == [2] and violations(p, r) == []


def test_four_sheets_in_the_big_oven_alone_take_two_rounds():
    lib, oven, lid = world()
    p, r = plan(lib, lid, (oven, 1, 3), scale="4")
    assert shape(p) == (1, 2, [[3], [1]])


def test_a_load_that_does_not_scale_stays_one_sheet():
    lib = user("ann", seed=12)
    oven = kind(lib, "equipment", "Oven", capacity=1)
    d = lib.create("recipe", "Pot")
    flour = kind(lib, "ingredient", "Flour")
    f = d.add_ingredient(flour, "1 kg")
    out = d.add_food("Stew", amount="4 portion")
    s = d.add_step("Simmer", duration=3600, ins=[f], outs=[out])
    d.add_alloc(s, oven)
    d.step(s)["scaling"] = {"load": "0"}
    lib.save(d)
    lib.finalize(d.lid)
    p, _ = plan(lib, d.lid, (oven, 1, 1), scale="3")
    assert len(p["tasks"]) == 1 and p["allocs"][0]["loads"] == {p["tasks"][0]["id"]: [1]}


def test_missing_equipment_is_reported_and_does_not_limit():
    lib, oven, lid = world()
    other = kind(lib, "equipment", "Mixer")
    k = kitchen(lib, (other, 1, None))
    p = planning.prepare(lib, lid, kitchen=k)
    assert [d["code"] for d in p["diagnostics"]] == ["missing-equipment"] and p["allocs"] == []
    assert solve(p)["makespan"] > 0


def test_no_kitchen_means_no_limits_and_no_complaints():
    lib, oven, lid = world()
    p = planning.prepare(lib, lid)
    assert p["allocs"] == [] and p["diagnostics"] == [] and p["cooks"] == 1


def test_scale_changes_active_time_by_the_exponent_and_passive_time_not_at_all():
    lib, oven, lid = world()
    p1 = planning.prepare(lib, lid)
    p4 = planning.prepare(lib, lid, scale="4")
    prep1 = next(t for t in p1["tasks"] if t["duration"] == 600)
    prep4 = next(t for t in p4["tasks"] if t.get("active", 0) > 600)
    assert prep4["active"] == round(600 * 4 ** 0.4) and prep4["duration"] == prep4["active"]
    assert any(t["duration"] == 1800 for t in p4["tasks"]) and prep1["active"] == 600


def test_cooks_come_from_the_option_then_the_kitchen():
    lib, oven, lid = world()
    k = kitchen(lib, (oven, 1, 3))
    assert planning.prepare(lib, lid, kitchen=k)["cooks"] == 1
    assert planning.prepare(lib, lid, kitchen=k, cooks=3)["cooks"] == 3
    assert planning.prepare(lib, lid, kitchen=kitchen(lib, (oven, 1, 3), cooks=2))["cooks"] == 2


def test_a_menu_plans_its_members_together():
    lib, oven, lid = world()
    other = tray_bake(lib, oven)
    m = lib.create("menu", "Tea")
    a, b = m.add_member(lid), m.add_member(other, "2")
    fa, fb = m.add_food("Tea", amount="6 portion"), None
    serve = m.add_step("Serve", duration=300, active=300, outs=[fa])
    for mk, lg in ((a, lid), (b, other)):
        final = [f for f in lib.view(lib.store.heads(lg)[-1]).body["foods"] if f.get("qty", {}).get("u") == "portion"][0]
        m.consume_member_food(serve, mk, final["pkey"])
    lib.save(m)
    lib.finalize(m.lid)
    k = kitchen(lib, (oven, 1, 3), cooks=2)
    p = planning.prepare(lib, m.lid, kitchen=k)
    ids = [t["id"] for t in p["tasks"]]
    assert sum(1 for i in ids if i.startswith(a + ".")) == 3 and sum(1 for i in ids if i.startswith(b + ".")) == 3 and len(ids) == 7
    r = solve(p)
    assert violations(p, r) == [] and r["plan"][-1]["step"] == serve


def test_replan_drops_what_is_done_and_pins_what_is_running():
    lib, oven, lid = world()
    k = kitchen(lib, (oven, 1, 3))
    full = planning.prepare(lib, lid, kitchen=k)
    ids = {t["name"]: t["id"] for t in full["tasks"]}
    p = planning.prepare(lib, lid, kitchen=k, done=(ids["Prep"],), running={ids["Preheat"]: 300})
    assert ids["Prep"] not in [t["id"] for t in p["tasks"]] and p["style"] == "asap"
    pre = next(t for t in p["tasks"] if t["id"] == ids["Preheat"])
    assert pre["pin"] == 0 and pre["duration"] == 600
    r = solve(p)
    assert r["starts"][ids["Preheat"]] == 0 and r["starts"][ids["Bake"]] == 600
