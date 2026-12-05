"""Golden vectors for preparing: the problem :mod:`feed_me.planning` builds from a fodder recipe or menu, a scale and a kitchen, its solution, and the shopping
derivation for the same.  ``tests/vectors/prepare.json`` is read by the PWA's JavaScript tests, which must build the same problems from the same data (the kitchens are
in the file, whole) and solve them the same way.  Fails when the answers change without the file; ``UPDATE_VECTORS=1`` rewrites it."""

import json
import os
from pathlib import Path

from feed_me import planning, shoplist
from feed_me.plan import solve
from feed_me.serve import open_library

HERE = Path(__file__).parent
FILE = HERE / "vectors" / "prepare.json"
FILES = {"ann": HERE / "fodder" / "data" / "ann.jsonl", "ben": HERE / "fodder" / "data" / "ben.jsonl"}


def lid(lib, type_, name):
    return next(li["lid"] for li in sorted(lib.store.lineages(type=type_), key=lambda x: x["lid"]) if lib.name_of(li["lid"]) == name)


def make_kitchens(lib) -> dict:
    """Two kitchens built from the library's own equipment and ingredients: a small one, and one with a big oven and a small oven."""
    def pin(type_, name):
        l = lid(lib, type_, name)
        return {"lid": l, "vid": lib.store.heads(l)[-1]}

    def item(n, type_, name, key, **kw):
        return {"eid": f"00000000-0000-4000-8000-{n:012d}", "stamp": "2026-01-01T00:00:00Z-0001-fixture", key: pin(type_, name), **kw}

    base = {"kind": "record", "type": "kitchen", "owner": lib.uid, "created": "2026-01-01T00:00:00Z", "stamp": "2026-01-01T00:00:00Z-0001-fixture",
            "members": [{"eid": "00000000-0000-4000-8000-0000000000a1", "stamp": "2026-01-01T00:00:00Z-0001-fixture", "uid": lib.uid, "role": "owner"}]}
    small = {**base, "id": "00000000-0000-4000-8000-0000000000b1", "name": "Small", "equipment": [item(1, "equipment", "Oven", "equipment", count=1, capacity=1),
             item(2, "equipment", "Pie pan", "equipment", count=1), item(3, "equipment", "Skillet", "equipment")],
             "supply": [item(4, "ingredient", "Flour", "ingredient", qty={"v": "300", "u": "g"})]}
    big = {**base, "id": "00000000-0000-4000-8000-0000000000b2", "name": "Big", "cooks": 2,
           "equipment": [item(1, "equipment", "Oven", "equipment", count=1, capacity=3), item(5, "equipment", "Oven", "equipment", count=1, capacity=1),
                         item(2, "equipment", "Pie pan", "equipment", count=2), item(3, "equipment", "Skillet", "equipment")],
           "supply": [item(4, "ingredient", "Flour", "ingredient", qty={"v": "1", "u": "kg"}), item(6, "ingredient", "Sugar", "ingredient", qty={"v": "200", "u": "g"})]}
    return {"small": small, "big": big}


PLANS = [  # (library, type, name, scale, kitchen, cooks, style)
    ("ann", "recipe", "Apple pie", "1", None, None, "just-in-time"), ("ann", "recipe", "Apple pie", "1", "small", None, "just-in-time"), ("ann", "recipe", "Apple pie", "1", "big", None, "just-in-time"),
    ("ann", "recipe", "Apple pie", "2", "small", None, "just-in-time"), ("ann", "recipe", "Apple pie", "2", "big", None, "just-in-time"), ("ann", "recipe", "Apple pie", "4", "big", None, "just-in-time"),
    ("ann", "recipe", "Apple pie", "4", "small", 2, "asap"), ("ann", "recipe", "Apple pie", "1.5", "big", None, "just-in-time"),
    ("ann", "recipe", "Aloo gobi", "1", "big", None, "just-in-time"), ("ann", "recipe", "Aloo gobi", "3", "small", None, "just-in-time"),
    ("ann", "menu", "Dinner", "1", None, None, "just-in-time"), ("ann", "menu", "Dinner", "1", "small", None, "just-in-time"), ("ann", "menu", "Dinner", "2", "big", None, "just-in-time"),
    ("ann", "menu", "Dinner", "2", "big", 1, "asap"), ("ben", "recipe", "Dutch apple pie", "1", None, None, "just-in-time"),
]
REPLANS = [("ann", "recipe", "Apple pie", "big", ["Crust"], {"Preheat": 300})]
LISTS = [  # (library, [(type, name, scale)], kitchen)
    ("ann", [("recipe", "Apple pie", "1")], None), ("ann", [("recipe", "Apple pie", "2")], "small"), ("ann", [("recipe", "Apple pie", "2"), ("recipe", "Aloo gobi", "1")], "big"),
    ("ann", [("menu", "Dinner", "1")], "big"), ("ann", [("menu", "Dinner", "3"), ("recipe", "Apple pie", "0.5")], None), ("ben", [("recipe", "Dutch apple pie", "1")], None),
]


def build() -> list[dict]:
    out = []
    libs = {k: open_library(jsonl=[f], user=k) for k, f in FILES.items()}
    kitchens = {k: make_kitchens(libs["ann"]) for k in ("ann",)}
    for key, type_, name, scale, kname, cooks, style in PLANS:
        lib = libs[key]
        kitchen = kitchens[key][kname] if kname else None
        if kitchen:
            lib.store.put_record(kitchen)
        problem = planning.prepare(lib, lid(lib, type_, name), kitchen=kitchen, scale=scale, cooks=cooks, style=style)
        out.append({"kind": "plan", "lib": key, "of": {"type": type_, "name": name}, "scale": scale, "kitchen": kitchen, "cooks": cooks, "style": style, "problem": problem, "result": solve(problem)})
    for key, type_, name, kname, done, running in REPLANS:
        lib, kitchen = libs[key], kitchens[key][kname]
        lib.store.put_record(kitchen)
        full = planning.prepare(lib, lid(lib, type_, name), kitchen=kitchen)
        ids = {t["name"]: t["id"] for t in full["tasks"] if t.get("name")}
        problem = planning.prepare(lib, lid(lib, type_, name), kitchen=kitchen, done=tuple(ids[n] for n in done), running={ids[n]: s for n, s in running.items()})
        out.append({"kind": "replan", "lib": key, "of": {"type": type_, "name": name}, "kitchen": kitchen, "done": done, "running": running, "problem": problem, "result": solve(problem)})
    for key, srcs, kname in LISTS:
        lib = libs[key]
        kitchen = kitchens[key][kname] if kname else None
        if kitchen:
            lib.store.put_record(kitchen)
        sources = [{"eid": f"00000000-0000-4000-8000-{i + 1:012d}", "target": {"lid": lid(lib, t, n)}, "scale": sc} for i, (t, n, sc) in enumerate(srcs)]
        out.append({"kind": "list", "lib": key, "sources": [{**s, "of": {"type": t, "name": n}} for s, (t, n, _) in zip(sources, srcs)], "kitchen": kitchen, "result": shoplist.derive_list(lib, sources, kitchen)})
    return out


def test_the_prepare_vectors_match_python():
    built = build()
    plans = [v for v in built if v["kind"] == "plan"]
    assert any(d["code"] == "in-series" for v in plans for d in v["result"]["diagnostics"]) and any(len(a["loads"][next(iter(a["loads"]))]) == 2 for v in plans for a in v["problem"]["allocs"])
    assert any(v["result"]["items"] for v in built if v["kind"] == "list")
    if os.environ.get("UPDATE_VECTORS"):
        FILE.write_text(json.dumps(built, indent=1) + "\n")
    assert json.loads(FILE.read_text()) == built, "preparing changed: run with UPDATE_VECTORS=1 and review the diff"
