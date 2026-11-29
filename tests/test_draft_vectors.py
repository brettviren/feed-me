"""Golden vectors for draft editing: scripts of operations on a working copy, with the body Python had after each one.

``tests/vectors/draft.json`` is read by the PWA's JavaScript tests (`tests/js/draft.test.mjs`), which must make the same bodies (and refuse the same edits).
A script names its operations as the Python methods; an operation may name its result (`as`) and later ones refer to it as ``"$name"``.  Keys come from the
deterministic generator (`22222223`...), so the same script gives the same keys in both.  After the last operation the vector records what validation said
of the working copy as it stands and as it would be if it were final.  This test fails when Python's behavior changes without the file; ``UPDATE_VECTORS=1`` rewrites it.
"""

import json
import os
from pathlib import Path

from feed_me.draft import Draft, DraftError
from feed_me.textcodec import SeqKeys

FILE = Path(__file__).parent / "vectors" / "draft.json"
AUTHOR = "1e2feb89-414c-443c-9027-c4d1c386bbc4"
FLOUR, BUTTER, APPLE = ("11111111-1111-4111-8111-00000000000%d" % n for n in (1, 2, 3))
OVEN, PAN = "22222222-2222-4222-8222-000000000001", "22222222-2222-4222-8222-000000000002"
V = "sha256:" + "a" * 64


def op(method, *args, as_=None, **kw):
    return {"op": method, "args": list(args), "kwargs": kw, **({"as": as_} if as_ else {})}


SCRIPTS = {
    "a small recipe": ("recipe", [], [
        op("set", description="Crumbly.", course=["dessert"], tags=["b", "a"]),
        op("add_ingredient", FLOUR, "250 g", as_="flour"), op("add_ingredient", BUTTER, "125 g", as_="butter"),
        op("add_food", name="dough", as_="dough"), op("add_food", name="Shortbread", amount="12 portion", as_="done"),
        op("add_step", name="Mix", duration=600, active=600, ins=["$flour", "$butter"], outs=["$dough"], text="Rub together.", as_="mix"),
        op("add_step", name="Bake", duration=1500, ins=["$dough"], outs=["$done"], as_="bake"),
        op("add_alloc", "$bake", OVEN, load=1, as_="a_oven"), op("add_alloc", "$mix", PAN, count=1, state={"temp_c": "180"}, as_="a_pan"),
        op("hold", "$dough", "$a_pan"), op("load", "$bake", "$a_oven", 2),
    ]),
    "one food eaten by two steps is partitioned, and a third extends the partition": ("recipe", [], [
        op("add_ingredient", FLOUR, "500 g", as_="flour"), op("add_step", name="A", duration=60, ins=["$flour"], as_="a"),
        op("add_step", name="B", duration=60, ins=["$flour"], as_="b"), op("add_step", name="C", duration=60, ins=["$flour"], as_="c"),
        op("consume", "$a", "$flour"),
    ]),
    "taking a consumer away collapses the partition": ("recipe", [], [
        op("add_ingredient", FLOUR, "500 g", as_="flour"), op("add_step", name="A", duration=60, ins=["$flour"], as_="a"),
        op("add_step", name="B", duration=60, ins=["$flour"], as_="b"), op("unconsume", "$b", "$flour"), op("unconsume", "$a", "$flour"),
        op("unconsume", "$a", "$flour"),
    ]),
    "removing steps and foods leaves no dangling edge": ("recipe", [], [
        op("add_ingredient", FLOUR, "500 g", as_="flour"), op("add_food", name="dough", as_="dough"), op("add_food", as_="anon"),
        op("add_step", name="Mix", duration=60, ins=["$flour"], outs=["$dough", "$anon"], as_="mix"),
        op("add_step", name="Eat", duration=60, ins=["$anon"], as_="eat"), op("add_alloc", "$mix", OVEN, as_="ak"), op("hold", "$dough", "$ak"),
        op("remove", "$mix"), op("remove", "nothing"), op("remove", "$flour"),
    ]),
    "removing a partitioned food takes the partition with it": ("recipe", [], [
        op("add_ingredient", FLOUR, "500 g", as_="flour"), op("add_step", name="A", duration=60, ins=["$flour"]), op("add_step", name="B", duration=60, ins=["$flour"]),
        op("remove", "$flour"),
    ]),
    "refusals": ("recipe", ["zzzzzzzz"], [
        op("add_step", name="A", duration=60, as_="a"), op("add_step", name="B", duration=60, as_="b"), op("add_food", name="x", as_="x"),
        op("produce", "$a", "$x"), op("produce", "$b", "$x"), op("consume", "$a", "nope"), op("consume", "nope", "$x"),
        op("unconsume", "$a", "$x"), op("set", lid="other"), op("set", prev=[]), op("set", type="menu"), op("add_ingredient", FLOUR, "lots"),
        op("add_ingredient", FLOUR, "-2 g"), op("add_ingredient", FLOUR, "2.50 kg", as_="f"), op("retarget", "$x", FLOUR), op("retarget", "$f", V),
        op("remove", "A"), op("add_step", name="A", duration=60), op("add_step", name="A", duration=60), op("consume", "A", "x"),
    ]),
    "keys the lineage has used are not used again": ("recipe", ["22222223", "22222224", "22222225"], [
        op("add_ingredient", FLOUR, "1 g", as_="f"), op("add_food", as_="g"), op("add_step", duration=1, ins=["$f"], outs=["$g"]),
    ]),
    "order": ("recipe", [], [
        op("add_step", name="A", duration=1, as_="a"), op("add_step", name="B", duration=1, as_="b"), op("add_step", name="C", duration=1, as_="c"),
        op("move_step", "$c", 1), op("move_step", "$a", 99), op("move_step", "$b", 0), op("renumber"),
        op("add_ingredient", FLOUR, "1 g"), op("add_ingredient", BUTTER, "1 g"),
    ]),
    "an emptied list is no list": ("recipe", [], [op("set", tags=["x"]), op("set", tags=[]), op("set", course=[], notes="n"), op("set", notes=None)]),
    "a menu": ("menu", [], [
        op("add_member", V, as_="m1"), op("add_member", V, "2", as_="m2"), op("set_member", "$m2", "3"), op("set_member", "$m1", None), op("set_member", "zzzzzzzz", "1"),
        op("add_food", name="Dinner", amount="6 portion", as_="meal"), op("add_step", name="Serve", duration=300, outs=["$meal"], as_="serve"),
        op("consume_member_food", "$serve", "$m1", "pkeypkey"), op("consume_member_food", "$serve", "$m1", "pkeypkey"), op("consume_member_food", "$serve", "$m2", "otherkey"),
        op("unconsume_member_food", "$serve", "$m2", "otherkey"), op("unconsume_member_food", "$serve", "$m2", "otherkey"), op("remove_member", "$m1"),
    ]),
    "an ingredient and an equipment": ("ingredient", [], [op("set", aisle="baking", grams_per={"cup": "120"}, animal="none"), op("set", aisle=None)]),
    "removing an allocation": ("recipe", [], [
        op("add_food", name="x", as_="x"), op("add_step", name="A", duration=60, outs=["$x"], as_="a"), op("add_alloc", "$a", OVEN, as_="ak"),
        op("hold", "$x", "$ak"), op("load", "$a", "$ak", 1), op("remove_alloc", "$a", "$ak"), op("remove_alloc", "$a", "$ak"),
    ]),
}


def resolve(v, names):
    if isinstance(v, str) and v.startswith("$"):
        return names[v[1:]]
    if isinstance(v, list):
        return [resolve(x, names) for x in v]
    return v


def run(name: str, type_: str, used: list[str], ops: list[dict]) -> dict:
    d = Draft.create(type_, "Thing", AUTHOR, "33333333-3333-4333-8333-333333333333", SeqKeys(), used_keys=used)
    names, steps = {}, []
    for o in ops:
        args = [resolve(a, names) for a in o["args"]]
        kwargs = {k: resolve(v, names) for k, v in o["kwargs"].items()}
        try:
            res = getattr(d, o["op"])(*args, **kwargs)
            err = False
        except DraftError:
            res, err = None, True
        if "as" in o:
            names[o["as"]] = res
        steps.append({"error": err, "snapshot": d.snapshot()})
    return {"name": name, "type": type_, "used": used, "ops": ops, "steps": steps,
            "draft": [[p.level, p.path, p.message] for p in d.problems("draft")], "final": [[p.level, p.path, p.message] for p in d.problems("final")]}


def build() -> list[dict]:
    return [run(n, t, u, o) for n, (t, u, o) in SCRIPTS.items()]


def test_the_draft_vectors_match_python():
    built = build()
    assert any(s["error"] for v in built for s in v["steps"]) and len(built) >= 10
    if os.environ.get("UPDATE_VECTORS"):
        FILE.write_text(json.dumps(built, indent=1) + "\n")
    assert json.loads(FILE.read_text()) == built, "draft editing changed: run with UPDATE_VECTORS=1 and review the diff"
