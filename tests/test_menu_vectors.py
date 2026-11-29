"""Golden vectors for menus, dishes and meals: scripts of the form-level edits of ``feed_me.edit`` on the fodder libraries, with what Python answered and the body it left.

``tests/vectors/menus.json`` is read by the PWA's JavaScript tests (`tests/js/menus.test.mjs`), which must make the same bodies, refuse the same things and say why in the same
words.  A step names a function and its arguments; ``"@recipe:Apple pie"`` is the lineage of the (first, by ID) recipe so named in that library, ``"$name"`` the result of an
earlier step, and ``{"vid": "@recipe:Name"}`` the head version of one.  Part keys come from the deterministic generator and the new lineage's ID is replaced by ``"<new>"``, so the
two sides can compare.  This test fails when Python's behavior changes without the file; ``UPDATE_VECTORS=1`` rewrites it.
"""

import json
import os
from pathlib import Path

from feed_me import derive, edit
from feed_me.serve import open_library
from feed_me.textcodec import SeqKeys

HERE = Path(__file__).parent
FILE = HERE / "vectors" / "menus.json"
LIBS = {"ann": ("ann", [HERE / "fodder" / "data" / "ann.jsonl"]), "ben": ("ben", [HERE / "fodder" / "data" / "ben.jsonl"])}


def step(fn, *args, as_=None, **kw):
    return {"fn": fn, "args": list(args), "kwargs": kw, **({"as": as_} if as_ else {})}


SCRIPTS = {
    "ann: a menu of two recipes, served": ("ann", [
        step("create_menu", "Sunday lunch", [["@recipe:Apple pie", None], ["@recipe:Aloo gobi", "2"]], as_="menu"),
        step("member_foods", "$menu"),
        step("set_fields", "$menu", description="  Two things.  ", tags="Sunday, kid-friendly", course="main dessert"),
        step("set_fields", "$menu", course="brunch"), step("set_fields", "$menu", name="  "), step("set_fields", "$menu", colour="red"),
    ]),
    "ann: a menu without a serve step, then its own steps": ("ann", [
        step("create_menu", "Plain", [["@recipe:Apple pie", None]], serve_minutes=None, as_="menu"),
        step("member_foods", "$menu"),
        step("add_step", "$menu", "Plate", "10", makes="Plated", makes_qty="4 portion", text="  Plate it.  ", as_="plate"),
        step("add_step", "$menu", "Carry", "1h30m", active="20m", as_="carry"),
        step("add_step", "$menu", "", "5"), step("add_step", "$menu", "Late", "soon"), step("add_step", "$menu", "Bad", "5", makes="x", makes_qty="lots"),
        step("update_step", "$menu", "$plate", name="Plate up", duration="15m", active="", text=""),
        step("update_step", "$menu", "$plate", duration=""), step("update_step", "$menu", "nope", name="x"),
        step("update_food", "$menu", "nope", name="x"),
        step("remove_step", "$menu", "$carry"), step("remove_step", "$menu", "nope"),
    ]),
    "ann: members": ("ann", [
        step("create_menu", "Members", [["@recipe:Apple pie", "1.50"]], as_="menu"),
        step("add_member", "$menu", "@recipe:Aloo gobi", "0.5", as_="m2"), step("add_member", "$menu", "@menu:Dinner"), step("add_member", "$menu", "nonsense"),
        step("add_member", "$menu", "@recipe:Aloo gobi", "twice"),
        step("set_member_scale", "$menu", "$m2", "3"), step("set_member_scale", "$menu", "$m2", ""), step("set_member_scale", "$menu", "zzzzzzzz", "1"),
        step("member_foods", "$menu"), step("remove_member", "$menu", "$m2"), step("remove_member", "$menu", "$m2"),
    ]),
    "ann: refusals when making a menu": ("ann", [
        step("create_menu", "  ", [["@recipe:Apple pie", None]]), step("create_menu", "Empty", []), step("create_menu", "Wrong", [["@menu:Dinner", None]]),
        step("create_menu", "Wrong", [["@dish:Pie for Sunday", None]]), step("create_menu", "Nothing", [["nonsense", None]]),
        step("set_fields", "@recipe:Apple pie", name="x"), step("add_step", "@recipe:Apple pie", "x", "5"),
    ]),
    "ann: cooking a recipe": ("ann", [
        step("cook", "@recipe:Apple pie", as_="dish"),
        step("set_record", "$dish", began="2026-02-01 18:30", duration="1h45m", cooks="ann, a friend", scale="2", notes=" Used pears. ", accuracy="4", difficulty="2",
             product_name="Pie", product_qty="8 portion", product_notes="Good", enjoyment="5"),
        step("set_record", "$dish", began="tomorrow"), step("set_record", "$dish", accuracy="9"), step("set_record", "$dish", scale="lots"), step("set_record", "$dish", duration="soon"),
        step("set_record", "$dish", product_qty="a few"), step("set_record", "$dish", enjoyment="", notes="", began=""),
        step("set_fields", "$dish", name="Sunday pie", tags="Pie"), step("set_fields", "$dish", course="main"),
        step("cook", "@recipe:Aloo gobi", name="  Thursday curry  ", began="2026-02-02T19:00", duration="40", as_="curry"),
        step("cook", "@dish:Pie for Sunday"),
    ]),
    "ann: cooking a menu is a meal": ("ann", [step("cook", "@menu:Dinner", enjoyment="4", as_="meal"), step("set_record", "$meal", notes="Everyone came.")]),
    "ben: cooking and menus with someone else's recipe, pinned": ("ben", [
        step("create_menu", "Mixed", [["@recipe:Dutch apple pie", None], ["@recipe:Apple pie", None]], as_="menu"), step("member_foods", "$menu"),
        step("cook", "@recipe:Apple pie", as_="theirs"), step("set_record", "$theirs", cooks="ben"),
        step("set_fields", "@recipe:Apple pie", name="x"),
    ]),
}


def pick(lib, token):
    kind, _, name = token[1:].partition(":")
    for li in sorted(lib.store.lineages(type=kind), key=lambda x: x["lid"]):
        if lib.name_of(li["lid"]) == name:
            return li["lid"]
    raise KeyError(token)


def resolve(v, lib, names):
    if isinstance(v, str) and v.startswith("@"):
        return pick(lib, v)
    if isinstance(v, str) and v.startswith("$"):
        return names[v[1:]]
    if isinstance(v, list):
        return [resolve(x, lib, names) for x in v]
    return v


def norm(v, new):
    """Replace the new lineage's ID, and make tuples lists."""
    if isinstance(v, str):
        return "<new>" if v in new else v
    if isinstance(v, (list, tuple)):
        return [norm(x, new) for x in v]
    if isinstance(v, dict):
        return {k: norm(x, new) for k, x in v.items()}
    return v


def run(lib_key, steps) -> dict:
    user, files = LIBS[lib_key]
    lib = open_library(jsonl=files, user=user)
    lib.env = lib.env.keyed(SeqKeys())
    names, new, out = {}, set(), []
    for s in steps:
        args = [resolve(a, lib, names) for a in s["args"]]
        kwargs = {k: resolve(v, lib, names) for k, v in s["kwargs"].items()}
        before = {d["lid"] for d in lib.drafts()}
        try:
            res = getattr(edit, s["fn"])(lib, *args, **kwargs)
            err = None
        except edit.EditError as e:
            res, err = None, str(e)
        new |= {d["lid"] for d in lib.drafts()} - before
        if "as" in s:
            names[s["as"]] = res
        lid = res if isinstance(res, str) and lib.draft(res) else next((a for a in args if isinstance(a, str) and (a in new or lib.draft(a))), None)
        draft = lib.draft(lid) if lid and lib.store.lineage(lid) else None
        out.append({"error": err, "result": norm(res, new), "draft": norm(draft.snapshot(), new) if draft else None})
    return {"lib": lib_key, "steps": steps, "out": out}


def build() -> list[dict]:
    return [{"name": n, **run(k, s)} for n, (k, s) in SCRIPTS.items()]


def test_the_menu_vectors_match_python():
    built = build()
    errors = [o["error"] for v in built for o in v["out"] if o["error"]]
    assert len(errors) > 15 and sum(1 for v in built for o in v["out"] if o["draft"]) > 40
    if os.environ.get("UPDATE_VECTORS"):
        FILE.write_text(json.dumps(built, indent=1) + "\n")
    assert json.loads(FILE.read_text()) == built, "menus or dishes changed: run with UPDATE_VECTORS=1 and review the diff"
