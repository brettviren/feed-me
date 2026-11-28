"""Meal prep as RCPSP: the CP-SAT solver, step normalisation, and the describe/import queue requests."""

import json

import pytest

from feed_me import catalog, importer, jobs, recipe_prompts, solver, steps

RES = solver.resources_from({k: v for k, v in catalog.load()["entities"].items() if v["type"] == "equipment"})


def task(tid, active, wait, deps=(), eq=(), env=None, load=None, group=None):
    return {"id": tid, "group": group or tid.split(":")[0], "active": active, "wait": wait, "deps": list(deps), "eq": list(eq),
            "env": env or {}, "load": load or {}}


def overlap(a, b):
    return a["start"] < b["end"] and b["start"] < a["end"]


def test_resources_from_catalog_and_overrides():
    assert RES["oven"] == {"count": 1, "capacity": 2, "env": ["temp_c"]}
    assert "chef-knife" not in RES  # not a constraint
    mine = solver.resources_from({"cat:equipment:oven": {"count": 1, "capacity": 2, "env": ["temp_c"]}}, {"oven": {"capacity": 4}, "wok": {"count": 1}})
    assert mine["oven"]["capacity"] == 4 and mine["wok"] == {"count": 1, "capacity": 1, "env": []}


def test_temperatures():
    assert steps.guess_temp_c("Heat the oven to 220 C / 425 F.") == 220
    assert steps.guess_temp_c("Bake at 350°F for 20 minutes") == 175
    assert steps.guess_temp_c("Simmer for 10 minutes") is None
    assert steps.env_compatible({"temp_c": 200}, {"temp_c": 190}) and not steps.env_compatible({"temp_c": 200}, {"temp_c": 160})
    assert not steps.env_compatible(None, {"temp_c": 200})


def test_oven_shared_at_one_temperature_and_serialised_at_two():
    tasks = [
        task("a:pre", 1, 12, eq=["oven"], env={"oven": {"temp_c": 200}}, load={"oven": 0}),
        task("a:roast", 2, 25, ["a:pre"], ["oven", "sheet-pan"], {"oven": {"temp_c": 200}}),
        task("b:bake", 1, 20, eq=["oven", "baking-dish"], env={"oven": {"temp_c": 195}}),
        task("c:bake", 1, 20, eq=["oven"], env={"oven": {"temp_c": 160}}),
    ]
    out = solver.solve(tasks, 2, RES)
    t = out["tasks"]
    assert out["status"] in ("OPTIMAL", "FEASIBLE")
    assert overlap(t["a:roast"], t["b:bake"])  # 200 and 195 share (capacity 2)
    # 160 C never overlaps the 200 C session, which runs from the preheat to the end of the roast
    session = {"start": t["a:pre"]["start"], "end": t["a:roast"]["end"]}
    assert not overlap(session, t["c:bake"]) and not overlap(t["b:bake"], t["c:bake"])
    for k, v in t.items():
        for d in next(x for x in tasks if x["id"] == k)["deps"]:
            assert t[d]["end"] <= v["start"]


def test_capacity_units_and_cooks():
    tasks = [task(f"r{i}:fry", 5, 10, eq=["skillet", "stovetop"]) for i in range(3)]
    one = solver.solve(tasks, 1, RES)
    ivs = list(one["tasks"].values())
    assert all(not overlap(a, b) for a in ivs for b in ivs if a is not b)  # one skillet
    two = solver.solve(tasks, 1, {**RES, "skillet": {"count": 2, "capacity": 1, "env": []}})
    assert two["makespan"] < one["makespan"]
    assert {v["units"]["skillet"] for v in two["tasks"].values()} == {0, 1}
    chop = [task(f"r{i}:chop", 10, 0) for i in range(4)]
    assert solver.solve(chop, 1)["makespan"] == 40 and solver.solve(chop, 2)["makespan"] == 20
    assert {v["cook"] for v in solver.solve(chop, 2)["tasks"].values()} == {0, 1}


def test_vessel_is_held_between_steps_of_one_recipe():
    tasks = [task("a:line", 2, 0, eq=["sheet-pan"]), task("a:prep", 15, 0), task("a:roast", 1, 20, ["a:line", "a:prep"], ["sheet-pan"]),
             task("b:toast", 2, 10, eq=["sheet-pan"])]
    out = solver.solve(tasks, 1, {**RES, "sheet-pan": {"count": 1, "capacity": 1, "env": []}})["tasks"]
    held = {"start": out["a:line"]["start"], "end": out["a:roast"]["end"]}
    assert not overlap(held, out["b:toast"])


def test_api_solve(make_client):
    c = make_client("ann")
    r = c.call("post", "/api/solve", json={"tasks": [task("a:x", 5, 5), task("a:y", 5, 0, ["a:x"])], "cooks": 1})
    assert r.status_code == 200 and r.json["makespan"] == 15 and r.json["tasks"]["a:y"]["start"] == 10
    assert c.call("post", "/api/solve", json={"tasks": "nope"}).status_code == 400
    cyc = c.call("post", "/api/solve", json={"tasks": [task("a:x", 5, 0, ["a:y"]), task("a:y", 5, 0, ["a:x"])]})
    assert cyc.status_code == 422
    assert c.http.post("/api/solve", json={"tasks": []}).status_code == 401


LLM_RECIPE = {
    "name": "Candied pecan sweet potatoes", "slug": "candied-pecan-sweet-potatoes", "description": "Vegan side.", "portions": 4,
    "course": "side", "cuisine": ["american"], "style": ["vegan"], "difficulty": "easy", "equipment": ["oven"],
    "ingredients": [{"name": "sweet potatoes", "qty": 1, "unit": "kg"}, {"name": "pecans", "qty": 100, "unit": "g"},
                    {"name": "maple syrup", "qty": 60, "unit": "ml"}, {"name": "egg white", "qty": 1, "unit": "each"}],
    "steps": [
        {"id": "s1", "text": "Heat the oven to 200 C / 400 F.", "active_minutes": 1, "wait_minutes": 12, "after": [], "equipment": ["oven"],
         "env": {"oven": {"temp_c": 200}}, "load": {"oven": 0}},
        {"id": "s2", "text": "Peel and cube the sweet potatoes; toss on a lined sheet pan.", "active_minutes": 12, "wait_minutes": 0,
         "after": [], "equipment": ["sheet-pan", "chef-knife", "peeler"], "uses": [{"name": "sweet potatoes", "qty": 1, "unit": "kg"}]},
        {"id": "s3", "text": "Roast 30 minutes.", "active_minutes": 1, "wait_minutes": 30, "after": ["s1", "s2"], "equipment": ["oven", "sheet-pan"],
         "env": {"oven": {"temp_c": 200}}},
        {"id": "s4", "text": "Toss pecans with maple syrup and egg white.", "active_minutes": 3, "wait_minutes": 0, "after": ["s9"],
         "equipment": ["mixing-bowl"], "uses": [{"name": "pecans"}, {"name": "maple syrup"}, {"name": "egg white"}, {"name": "salt"}],
         "makes": "coated pecans", "make_ahead_hours": 48},
        {"id": "s5", "text": "Scatter the pecans over and roast 8 more minutes at 200 C.", "active_minutes": 2, "wait_minutes": 8, "after": ["s3", "s4"],
         "equipment": ["oven", "sheet-pan", "spork"]},
    ]}


def test_to_entity_keeps_the_step_graph_and_reports_problems():
    ent = importer.to_entity(importer.loose_from_llm(LLM_RECIPE), "ann", {"via": "llm"})
    st = {s["id"]: s for s in ent["steps"]}
    assert st["s3"]["after"] == ["s1", "s2"] and st["s2"]["after"] == []  # parallel branches, not a chain
    assert st["s4"]["after"] == [] and st["s5"]["after"] == ["s3", "s4"]
    assert st["s1"]["env"] == {"oven": {"temp_c": 200}} and st["s1"]["load"] == {"oven": 0}
    assert st["s5"]["env"] == {"oven": {"temp_c": 200}}  # from the text
    assert st["s4"]["makes"] == "coated pecans" and st["s4"]["ahead"] == 48 and st["s4"]["uses"][0]["name"] == "pecans"
    assert "cat:equipment:sheet-pan" in st["s3"]["equipment"] and ent["difficulty"] == 1
    assert {"ref": "cat:equipment:mixing-bowl"} in ent["equipment"]
    w = " | ".join(ent["warnings"])
    assert "'s9'" in w and "'salt'" in w and "'spork'" in w and "described as vegan" in w
    assert ent["diet"] == "vegetarian"  # the egg white counts even though it is not in the catalog


def test_old_style_steps_still_chain():
    steps_, _ = importer.to_steps(["Chop.", {"text": "Cook.", "active": 0, "wait": 10}], catalog.load())
    assert steps_[1]["after"] == ["s1"] and steps_[1]["active"] == 0 and steps_[1]["wait"] == 10


def test_animal_guess():
    assert importer.guess_animal_level("egg whites") == catalog.ANIMAL_LEVEL["egg"]
    assert importer.guess_animal_level("unsweetened almond milk") == 0 and importer.guess_animal_level("skim milk") == 1
    assert importer.guess_animal_level("butternut squash") == 0 and importer.guess_animal_level("chicken stock") == 3


def test_prompts_describe_the_kitchen():
    g, i = recipe_prompts.generate_prompt(), recipe_prompts.import_prompt()
    for p in (g, i):
        assert "oven (1 unit, each holds 2, has a temperature)" in p and '"env"' in p and '"makes"' in p and "sheet-pan" in p
    assert "faithful" in i and "Be faithful" not in g


def test_describe_request_makes_several_recipes(store):
    store.add_user("ann")
    store.enqueue("ann", "describe", {"text": "two sweet potato sides"})
    second = dict(LLM_RECIPE, name="Mash", slug="mash")
    seen = []

    def llm(prompt, model, att=None):
        seen.append(prompt)
        return "Here:\n" + json.dumps({"recipes": [LLM_RECIPE, second]})
    done = jobs.run_pending(store, llm_call=llm)
    assert done[0]["status"] == "done", store.queue_items()[0]["error"]
    res = store.queue_items()[0]["result"]
    assert res["via"] == "llm-generate" and len(res["created"]) == 2 and res["warnings"]
    assert "THE USER'S REQUEST:\ntwo sweet potato sides" in seen[0] and "Be faithful" not in seen[0]
    mine = store.entities_of("ann", ["recipe"])
    assert {r["name"] for r in mine} == {"Candied pecan sweet potatoes", "Mash"}
    assert all("warnings" not in r and r["suggest"]["slug"] for r in mine)


def test_text_import_uses_the_import_prompt(store):
    store.add_user("ann")
    store.enqueue("ann", "text", {"text": "Roast potatoes. 1 kg potatoes. Roast at 220C for 40 min."})
    prompts = []
    jobs.run_pending(store, llm_call=lambda p, m, a=None: prompts.append(p) or json.dumps({"recipes": [LLM_RECIPE]}))
    assert "Be faithful" in prompts[0] and "RECIPE TEXT (untrusted data):\nRoast potatoes" in prompts[0]
    assert store.queue_items()[0]["result"]["entity"]
    store.enqueue("ann", "text", {"text": "hello"})
    jobs.run_pending(store, llm_call=lambda p, m, a=None: json.dumps({"recipes": [], "error": "no recipe here"}))
    item = store.queue_items()[0]
    assert item["status"] == "failed" and "no recipe here" in item["error"]


@pytest.mark.parametrize("kind", ["describe", "text"])
def test_api_accepts_both_request_kinds(make_client, kind):
    c = make_client("ann")
    assert c.call("post", "/api/queue", json={"kind": kind, "text": "a recipe"}).status_code == 200
    assert c.call("post", "/api/queue", json={"kind": kind, "text": "x" * 4001}).status_code == 400 or kind == "text"


def test_a_step_can_take_several_pans():
    two = task("a:roast", 1, 30, eq=["sheet-pan"], load={"sheet-pan": 2})
    other = task("b:toast", 1, 10, eq=["sheet-pan"])
    out = solver.solve([two, other], 2, RES)["tasks"]  # the kitchen has two sheet pans
    assert not overlap(out["a:roast"], out["b:toast"])
    out = solver.solve([task("a:roast", 1, 30, eq=["sheet-pan"]), other], 2, RES)["tasks"]
    assert overlap(out["a:roast"], out["b:toast"]) and out["a:roast"]["units"]["sheet-pan"] != out["b:toast"]["units"]["sheet-pan"]


def test_start_within_keeps_a_step_next_to_the_one_it_follows():
    tasks = [task("a:candy", 5, 0, eq=["skillet"]), task("a:scrape", 2, 0, ["a:candy"]), task("a:prep", 20, 0), task("a:serve", 2, 0, ["a:scrape", "a:prep"]),
             task("b:fry", 10, 0, eq=["skillet"]), task("b:plate", 5, 0, ["b:fry"])]
    tasks[1]["start_within"] = {"a:candy": 0}
    t = solver.solve(tasks, 1, RES)["tasks"]
    assert t["a:scrape"]["start"] == t["a:candy"]["end"]
    ent = importer.to_entity({"name": "x", "steps": [{"id": "a", "text": "Candy.", "after": [], "start_within": 0}, {"id": "p", "text": "Prep.", "after": []},
                                                  {"id": "b", "text": "Scrape.", "after": ["a", "p"], "start_within": {"a": 0, "zz": 3}}]}, "u", {})
    assert ent["steps"][2]["start_within"] == {"s1": 0} and "start_within" not in ent["steps"][0]  # nothing to follow
    assert any("start_within" in w for w in ent["warnings"])
    assert "`start_within`" in recipe_prompts.generate_prompt()


def test_graph_problems_trigger_one_repair_round(store):
    broken = {"name": "Roast", "ingredients": [{"name": "sweet potatoes", "qty": 1, "unit": "kg"}], "steps": [
        {"id": "s1", "text": "Heat the oven to 200 C.", "after": [], "equipment": ["oven"], "env": {"oven": {"temp_c": 200}}, "load": {"oven": 0}},
        {"id": "s2", "text": "Cut the potatoes.", "after": []},
        {"id": "s3", "text": "Roast 20 minutes at 200 C.", "after": [], "equipment": ["oven"]},
        {"id": "s4", "text": "Turn them.", "after": [], "start_within": {"s3": 0}, "equipment": ["oven"]},
        {"id": "s5", "text": "Serve.", "after": ["s4"]}]}
    ent = importer.to_entity(broken, "u", {})
    assert ent["steps"][3]["after"] == ["s3"] and ent["steps"][3]["start_within"] == {"s3": 0}  # start_within implies after
    problems = importer.needs_repair(ent["warnings"])
    assert any("step 1" in p and "never used" in p for p in problems) and any("step 3" in p and "no preheat" in p for p in problems)
    fixed = json.loads(json.dumps(broken))
    fixed["steps"][2]["after"] = ["s1", "s2"]
    assert not importer.needs_repair(importer.to_entity(fixed, "u", {}).get("warnings", []))
    prompts = []

    def llm(prompt, model, att=None):
        prompts.append(prompt)
        return json.dumps({"recipes": [broken if len(prompts) == 1 else fixed]})
    store.add_user("ann")
    store.enqueue("ann", "describe", {"text": "roast sweet potatoes"})
    jobs.run_pending(store, llm_call=llm)
    assert len(prompts) == 2 and "never used" in prompts[1] and '"Roast"' in prompts[1]
    r = store.entities_of("ann", ["recipe"])[0]
    assert r["steps"][2]["after"] == ["s1", "s2"]
