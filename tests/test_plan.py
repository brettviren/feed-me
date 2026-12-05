"""The timeline solver (docs/design/derived-plans.md 3): the worked examples, the properties on random problems, and the golden vectors."""

import copy
import json
import os
from pathlib import Path

import pytest

from feed_me.plan import PlanError, solve
from plan_check import random_problem, violations

HERE = Path(__file__).parent
VECTORS = HERE / "vectors" / "plan.json"


def kind(*caps, tol=None):
    return {"units": [{"capacity": c} for c in caps], "tolerance": tol or {}}


def starts(r):
    return {s["step"]: s["start"] for s in r["plan"]}


TWO_PIES = {
    "cooks": 1, "kinds": {"oven": kind(2, tol={"temp": "10"})},
    "tasks": [{"id": "a.prep", "duration": 600, "active": 600}, {"id": "a.bake", "duration": 1800, "after": ["a.prep"]},
              {"id": "b.prep", "duration": 300, "active": 300}, {"id": "b.bake", "duration": 900, "after": ["b.prep"]},
              {"id": "serve", "duration": 120, "active": 120, "after": ["a.bake", "b.bake"]}],
    "allocs": [{"id": "a.o", "kind": "oven", "state": {"temp": "200"}, "chain": ["a.bake"]}, {"id": "b.o", "kind": "oven", "state": {"temp": "205"}, "chain": ["b.bake"]}],
}


def test_two_pies_share_an_oven():
    asap = solve({**TWO_PIES, "style": "asap"})
    assert starts(asap) == {"a.prep": 0, "b.prep": 600, "a.bake": 600, "b.bake": 900, "serve": 2400} and asap["makespan"] == 2520
    jit = solve(TWO_PIES)
    assert starts(jit) == {"a.prep": 0, "b.prep": 1200, "a.bake": 600, "b.bake": 1500, "serve": 2400} and jit["makespan"] == 2520
    assert jit["units"] == {"a.o": [0], "b.o": [0]}


def test_states_too_far_apart_do_not_share_a_unit():
    p = copy.deepcopy(TWO_PIES)
    p["allocs"][1]["state"] = {"temp": "250"}
    r = solve({**p, "style": "asap"})
    assert starts(r)["b.bake"] >= 600 + 1800 or starts(r)["a.bake"] >= starts(r)["b.bake"] + 900, "one waits for the other"
    assert violations(p, r) == []


def test_preheat_is_held_through_the_bake():
    p = {"cooks": 1, "kinds": {"oven": kind(2, tol={"temp_c": "10"})},
         "tasks": [{"id": "preheat", "duration": 900, "active": 60}, {"id": "dough", "duration": 900, "active": 900},
                   {"id": "bake", "duration": 2400, "after": ["preheat", "dough"]}, {"id": "cool", "duration": 1200, "after": ["bake"]},
                   {"id": "serve", "duration": 300, "active": 300, "after": ["cool"]}],
         "allocs": [{"id": "oven", "kind": "oven", "load": 0, "state": {"temp_c": "200"}, "chain": ["preheat", "bake"], "loads": {"bake": 1}}]}
    for style in ("asap", "just-in-time"):
        r = solve({**p, "style": style})
        assert starts(r) == {"preheat": 0, "dough": 60, "bake": 960, "cool": 3360, "serve": 4560} and r["makespan"] == 4860


def test_a_food_that_must_not_wait():
    p = {"cooks": 1, "kinds": {}, "tasks": [{"id": "roast", "duration": 3600}, {"id": "soup", "duration": 600, "active": 600},
                                              {"id": "serve", "duration": 300, "active": 300, "after": ["roast", "soup"]}],
         "holds": [{"food": "soup.out", "producer": "soup", "consumer": "serve", "max": 600}]}
    asap = solve({**p, "style": "asap"})
    assert [d for d in asap["diagnostics"] if d["code"] == "hold-exceeded"] == [{"code": "hold-exceeded", "food": "soup.out", "producer": "soup", "consumer": "serve", "max": 600, "waited": 3000}]
    jit = solve(p)
    assert starts(jit)["soup"] == 3000 and jit["diagnostics"] == [] and jit["makespan"] == asap["makespan"] == 3900


def test_too_many_cooks_is_clipped_and_reported():
    r = solve({"cooks": 1, "kinds": {}, "tasks": [{"id": "x", "duration": 60, "active": 60, "cooks": 3}]})
    assert r["diagnostics"] == [{"code": "too-many-cooks", "task": "x", "needs": 3, "have": 1}] and r["makespan"] == 60


def test_a_deadlock_relaxes_the_equipment_and_still_plans():
    p = {"cooks": 1, "kinds": {"oven": kind(1)},
         "tasks": [{"id": "a", "duration": 300, "active": 300}, {"id": "b", "duration": 600, "after": ["a"]}, {"id": "c", "duration": 600},
                   {"id": "d", "duration": 300, "after": ["b", "c"]}],
         "allocs": [{"id": "x", "kind": "oven", "chain": ["a", "d"]}, {"id": "y", "kind": "oven", "chain": ["c"]}]}
    r = solve(p)
    assert r["diagnostics"] == [{"code": "deadlock", "tasks": ["c", "d"], "kinds": ["oven"]}] and r["makespan"] > 0


def test_a_cycle_is_refused():
    with pytest.raises(PlanError):
        solve({"cooks": 1, "tasks": [{"id": "a", "duration": 1, "after": ["b"]}, {"id": "b", "duration": 1, "after": ["a"]}]})


def test_the_big_oven_holds_three_sheets_at_one_temperature_and_the_small_oven_one():
    """Four sheets of a recipe: three go in the big oven and one in the small, at once (shares [3, 1]); an incompatible neighbour has to wait."""
    p = {"cooks": 1, "kinds": {"oven": kind(3, 1, tol={"temp": "10"})},
         "tasks": [{"id": "preheat", "duration": 900, "active": 60}, {"id": "bake", "duration": 1800, "after": ["preheat"]}],
         "allocs": [{"id": "o", "kind": "oven", "count": 2, "load": 0, "state": {"temp": "200"}, "chain": ["preheat", "bake"], "loads": {"bake": [3, 1]}}]}
    r = solve(p)
    assert r["units"] == {"o": [0, 1]} and starts(r) == {"preheat": 0, "bake": 900} and violations(p, r) == []


def test_a_unit_too_small_for_a_share_is_not_used():
    p = {"cooks": 1, "kinds": {"oven": kind(1, 3)}, "tasks": [{"id": "bake", "duration": 600}],
         "allocs": [{"id": "o", "kind": "oven", "chain": ["bake"], "loads": {"bake": 2}}]}
    assert solve(p)["units"] == {"o": [1]}


def test_rounds_in_series_are_one_step_in_the_plan():
    p = {"cooks": 1, "kinds": {"oven": kind(1)},
         "tasks": [{"id": "bake", "step": "bake", "duration": 1800, "active": 300}, {"id": "bake~2", "step": "bake", "duration": 1800, "active": 300, "after": ["bake"]},
                   {"id": "serve", "duration": 60, "active": 60, "after": ["bake~2"]}],
         "allocs": [{"id": "o", "kind": "oven", "chain": ["bake", "bake~2"], "loads": {"bake": 1, "bake~2": 1}}]}
    r = solve(p)
    assert r["plan"] == [{"step": "bake", "start": 0, "duration": 3600}, {"step": "serve", "start": 3600, "duration": 60}] and r["starts"]["bake~2"] == 1800


def test_replan_pins_what_is_running_and_takes_what_is_held():
    p = {"cooks": 1, "kinds": {"oven": kind(2)}, "style": "asap",
         "tasks": [{"id": "a", "duration": 600, "pin": 0}, {"id": "b", "duration": 300, "active": 300, "after": ["a"]}],
         "allocs": [{"id": "o", "kind": "oven", "chain": ["a", "b"], "held": True, "load_now": 1}]}
    r = solve(p)
    assert starts(r) == {"a": 0, "b": 600} and r["units"] == {"o": [0]}


def test_automatic_steps_are_scheduled_but_not_shown():
    r = solve({"cooks": 1, "kinds": {}, "tasks": [{"id": "a", "duration": 60, "active": 60}, {"id": "p", "duration": 0, "auto": True, "after": ["a"]},
                                                    {"id": "b", "duration": 60, "active": 60, "after": ["p"]}]})
    assert [s["step"] for s in r["plan"]] == ["a", "b"] and r["starts"]["p"] == 60


def test_measures():
    r = solve({"cooks": 2, "kinds": {}, "tasks": [{"id": "a", "duration": 600, "active": 600}, {"id": "b", "duration": 600, "active": 600}]})
    assert (r["makespan"], r["critical_path"], r["cook_seconds"], r["span"], r["efficiency"]) == (600, 600, 1200, 600, 1000)


# ---- properties on random problems ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("seed", range(150))
def test_random_problems_are_valid_deterministic_and_bounded(seed):
    p = random_problem(seed)
    for style in ("asap", "just-in-time"):
        q = {**p, "style": style}
        r = solve(q)
        assert violations(q, r) == [], (seed, style)
        assert solve(copy.deepcopy(q)) == r
        assert r["makespan"] >= r["critical_path"]
    assert solve({**p, "style": "just-in-time"})["makespan"] <= solve({**p, "style": "asap"})["makespan"]


def test_enough_cooks_and_no_limits_give_the_critical_path():
    for seed in range(40):
        p = random_problem(seed)
        p["cooks"] = len(p["tasks"]) * 2
        p["allocs"] = []
        p["tasks"] = [{**t, "cooks": 1} if t.get("active") else t for t in p["tasks"]]
        r = solve(p)
        assert r["makespan"] == r["critical_path"]


# ---- the golden vectors -----------------------------------------------------------------------------------------------------------------


def named_problems() -> dict:
    """The worked examples, the edge cases and some generated problems, by name."""
    out = {"two pies share an oven": TWO_PIES, "two pies, asap": {**TWO_PIES, "style": "asap"}}
    out["states too far apart"] = {**copy.deepcopy(TWO_PIES), "allocs": [TWO_PIES["allocs"][0], {**TWO_PIES["allocs"][1], "state": {"temp": "250"}}]}
    out["preheat chain"] = {"cooks": 1, "kinds": {"oven": kind(2, tol={"temp_c": "10"})},
                            "tasks": [{"id": "preheat", "duration": 900, "active": 60}, {"id": "dough", "duration": 900, "active": 900}, {"id": "bake", "duration": 2400, "after": ["preheat", "dough"]},
                                      {"id": "cool", "duration": 1200, "after": ["bake"]}, {"id": "serve", "duration": 300, "active": 300, "after": ["cool"]}],
                            "allocs": [{"id": "oven", "kind": "oven", "load": 0, "state": {"temp_c": "200"}, "chain": ["preheat", "bake"], "loads": {"bake": 1}}]}
    hold = {"cooks": 1, "kinds": {}, "tasks": [{"id": "roast", "duration": 3600}, {"id": "soup", "duration": 600, "active": 600}, {"id": "serve", "duration": 300, "active": 300, "after": ["roast", "soup"]}],
            "holds": [{"food": "soup.out", "producer": "soup", "consumer": "serve", "max": 600}]}
    out["a food that must not wait"], out["a food that must not wait, asap"] = hold, {**hold, "style": "asap"}
    out["too many cooks"] = {"cooks": 1, "kinds": {}, "tasks": [{"id": "x", "duration": 60, "active": 60, "cooks": 3}]}
    out["deadlock"] = {"cooks": 1, "kinds": {"oven": kind(1)}, "tasks": [{"id": "a", "duration": 300, "active": 300}, {"id": "b", "duration": 600, "after": ["a"]}, {"id": "c", "duration": 600},
                                                                         {"id": "d", "duration": 300, "after": ["b", "c"]}],
                       "allocs": [{"id": "x", "kind": "oven", "chain": ["a", "d"]}, {"id": "y", "kind": "oven", "chain": ["c"]}]}
    out["big oven and small oven, four sheets"] = {"cooks": 1, "kinds": {"oven": kind(3, 1, tol={"temp": "10"})}, "tasks": [{"id": "preheat", "duration": 900, "active": 60}, {"id": "bake", "duration": 1800, "after": ["preheat"]}],
                                                  "allocs": [{"id": "o", "kind": "oven", "count": 2, "load": 0, "state": {"temp": "200"}, "chain": ["preheat", "bake"], "loads": {"bake": [3, 1]}}]}
    out["a share too big for the first unit"] = {"cooks": 1, "kinds": {"oven": kind(1, 3)}, "tasks": [{"id": "bake", "duration": 600}], "allocs": [{"id": "o", "kind": "oven", "chain": ["bake"], "loads": {"bake": 2}}]}
    out["rounds in series"] = {"cooks": 1, "kinds": {"oven": kind(1)}, "tasks": [{"id": "bake", "step": "bake", "duration": 1800, "active": 300}, {"id": "bake~2", "step": "bake", "duration": 1800, "active": 300, "after": ["bake"]},
                                                                               {"id": "serve", "duration": 60, "active": 60, "after": ["bake~2"]}],
                               "allocs": [{"id": "o", "kind": "oven", "chain": ["bake", "bake~2"], "loads": {"bake": 1, "bake~2": 1}}]}
    out["replan"] = {"cooks": 1, "kinds": {"oven": kind(2)}, "style": "asap", "tasks": [{"id": "a", "duration": 600, "pin": 0}, {"id": "b", "duration": 300, "active": 300, "after": ["a"]}],
                     "allocs": [{"id": "o", "kind": "oven", "chain": ["a", "b"], "held": True, "load_now": 1}]}
    out["automatic steps"] = {"cooks": 1, "kinds": {}, "tasks": [{"id": "a", "duration": 60, "active": 60}, {"id": "p", "duration": 0, "auto": True, "after": ["a"]}, {"id": "b", "duration": 60, "active": 60, "after": ["p"]}]}
    out["two cooks, two tasks"] = {"cooks": 2, "kinds": {}, "tasks": [{"id": "a", "duration": 600, "active": 600}, {"id": "b", "duration": 600, "active": 600}]}
    for seed in range(60):
        out[f"random {seed}"] = random_problem(seed)
    return out


def test_the_plan_vectors_match_python():
    built = [{"name": n, "problem": p, "result": solve(p)} for n, p in named_problems().items()]
    assert len(built) > 70
    if os.environ.get("UPDATE_VECTORS"):
        VECTORS.write_text(json.dumps(built, separators=(",", ":")) + "\n")
    assert json.loads(VECTORS.read_text()) == built, "the solver changed: run with UPDATE_VECTORS=1 and review the diff"
