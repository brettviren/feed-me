"""Records the PWA writes are valid for the backend: the JavaScript store writes tags, ratings and notes and its output is checked against the
JSON Schema and read back by the Python library, so the two implementations agree on what a record is."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from feed_me.serve import open_library
from feed_me.validate import validate_line

HERE = Path(__file__).parent
ANN = HERE / "fodder" / "data" / "ann.jsonl"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def emitted() -> list[dict]:
    done = subprocess.run(["node", str(HERE / "js" / "emit-records.mjs"), str(ANN)], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return [json.loads(line) for line in done.stdout.splitlines() if line]


def test_what_the_pwa_writes_is_valid():
    records = emitted()
    assert len(records) == 7   # four attributes and a note (some changed in place), a kitchen, and a finished session with five events
    for r in records:
        assert [str(p) for p in validate_line(r)] == [], r


def test_the_python_library_reads_it_as_the_pwa_meant(tmp_path):
    out = tmp_path / "pwa.jsonl"
    out.write_text("\n".join(json.dumps(r) for r in emitted()) + "\n")
    lib = open_library(jsonl=[ANN, out])
    live = {(a["attr"], json.dumps(a["value"], sort_keys=True)) for a in lib.annotations()}
    assert ("tag", '"weeknight-dinner"') in live and ("rating", '{"dim": "taste", "score": 5}') in live
    assert ("tag", '"temporary"') not in live                      # removed by a tombstone
    assert ("rating", '{"dim": "taste", "score": 4}') not in live  # changed in place
    assert ("note", '{"text": "Less sugar, more cinnamon\\nnext time"}') in live
    from feed_me import search

    hits = search.search(lib, "tag:weeknight-dinner")
    assert [h.name for h in hits.hits] == ["Apple pie"]


def test_a_cooking_session_is_valid_and_python_reads_its_events(tmp_path):
    records = emitted()
    out = tmp_path / "pwa.jsonl"
    out.write_text("\n".join(json.dumps(r) for r in records) + "\n")
    lib = open_library(jsonl=[ANN, out])
    session = next(r for r in records if r["type"] == "session")
    got = lib.store.get_record(session["id"])
    assert got["state"] == "finished" and got["scale"] == "2"
    assert [e["kind"] for e in got["events"]] == ["start", "wait", "done", "skip", "start"]
    wait = next(e for e in got["events"] if e["kind"] == "wait")
    assert wait["until"] > wait["at"]
    assert lib.store.get_record(got["kitchen"])["name"] == "Home"


def test_keeping_a_share_writes_what_the_python_library_reads_as_an_adoption(tmp_path):
    done = subprocess.run(["node", str(HERE / "js" / "emit-keep.mjs"), str(ANN)], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    records = [json.loads(l) for l in done.stdout.splitlines() if l]
    assert {r["type"] for r in records} == {"user", "catalog", "slug", "equiv"}
    for r in records:
        assert [str(p) for p in validate_line(r)] == [], r
    out = tmp_path / "keep.jsonl"
    out.write_text("\n".join(json.dumps(r) for r in records) + "\n")
    lib = open_library(jsonl=[ANN, out], user="cy")
    lid = next(l["lid"] for l in lib.store.lineages(type="recipe") if lib.name_of(l["lid"]) == "Apple pie")
    entries = lib.entries(lid)
    assert len(entries) == 1 and entries[0]["catalog"] == "Mine" and entries[0]["target"]["vid"]
    assert lib.lid_for_slug("recipe:apple-pie") == lid, "named in the keeper's own namespace"
    tree = lib.tree("Mine")
    assert [n["name"] for n in tree] == ["From Ann"] and [n["name"] for n in tree[0]["children"]] == ["Pies"]
    assert tree[0]["children"][0]["children"][0]["name"] == "Apple pie"
    assert lib.resolve(entries[0]["target"]["vid"]) == entries[0]["target"]["vid"]
    from feed_me import search

    assert [h.name for h in search.search(lib, "in:Pies").hits] == ["Apple pie"]


def test_catalog_edits_in_the_pwa_and_the_library_make_the_same_catalog():
    """The same sequence of edits (folders, slugs, a move, a rename, a removal, a second catalog) in both implementations."""
    from libs import user

    done = subprocess.run(["node", str(HERE / "js" / "emit-catalog.mjs")], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    js = json.loads(done.stdout)

    lib = user("cy", seed=5)
    L = lambda n: f"11111111-1111-4111-8111-{n:012d}"  # noqa: E731
    V = "sha256:" + "a" * 64
    desserts = lib.add_folder("Desserts")
    pies = lib.add_folder("Pies", desserts)
    pies_top = lib.add_folder("Pies")
    pies2 = lib.add_folder("Pies", desserts)
    lib.add_entry({"lid": L(1)}, pies)
    lib.add_entry({"lid": L(2)}, pies)
    pin = lib.add_entry({"lid": L(3), "vid": V}, desserts, follow=True)
    lib.add_entry({"lid": L(4)})
    lib.move(pies2, None)
    lib.rename_folder(desserts, "Sweet things")
    lib.set_follow(pin, False)
    lib.remove_item(pies_top)
    lib.add_folder("Soups", catalog="Weeknight")
    lib.rename_catalog("weeknight", "Quick dinners")
    lib.move(pies, desserts)

    py = {}
    for c in lib.catalogs():
        items = c.get("items", [])
        index = {i["eid"]: n for n, i in enumerate(items)}
        py[c["name"]] = {"slug": lib.catalog_slug(c), "items": [
            {"kind": i["kind"], "name": i.get("name"), "slug": i.get("slug"), "parent": index.get(i["parent"]) if i.get("parent") else None,
             "target": {"lid": i["target"]["lid"], **({"vid": "pin"} if "vid" in i["target"] else {})} if i.get("target") else None,
             "follow": bool(i.get("follow")), "deleted": bool(i.get("deleted"))} for i in items]}
    assert js == py


def test_what_the_editor_makes_is_valid_and_the_library_agrees_it_is_final():
    """A recipe built and finalized by the PWA's editor core: every object validates, Python's plan for the working copy says there is nothing left to
    finalize (the same versions, byte for byte), and the recipe has the time and the partition the steps imply."""
    done = subprocess.run(["node", str(HERE / "js" / "emit-edit.mjs")], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    lines = [json.loads(l) for l in done.stdout.splitlines() if l]
    for line in lines:
        assert [str(p) for p in validate_line(line)] == [], line
    versions = [l for l in lines if l["kind"] == "version"]
    assert {v["body"]["type"] for v in versions} == {"ingredient", "equipment", "recipe", "menu", "meal"}
    assert {l["type"] for l in lines if l["kind"] == "record"} >= {"kitchen", "shopping_list", "session"}, "a kitchen, a list and a saved plan were made too" and len(versions) == 7
    out = Path(__import__("tempfile").mkdtemp()) / "edit.jsonl"
    out.write_text("\n".join(json.dumps(l) for l in lines) + "\n")
    lib = open_library(jsonl=[out], user="cy")
    recipes = {lib.name_of(l["lid"]): l for l in lib.own_lineages("recipe")}
    copy, recipe = recipes["Shortbread (copy)"], recipes["Shortbread"]
    assert lib.store.get_version(lib.store.heads(copy["lid"])[0])["body"]["from"] == [lib.store.heads(recipe["lid"])[0]], "a fork cites what it copied"
    plan = lib.plan_finalize(recipe["lid"])
    assert plan.ok and [i.action for i in plan.items][-1] == "unchanged", plan.problems
    assert plan.vid == lib.store.heads(recipe["lid"])[0]
    body = lib.draft(recipe["lid"]).snapshot()
    assert sum(1 for s in body["steps"] if s.get("auto")) == 1, "the second user of the dough got a partition"


def test_the_backend_accepts_everything_the_editor_makes(tmp_path):
    """Pushed through the protocol as a device would, a recipe built and finalized in the PWA is taken whole: nothing refused, the hub validated each body itself."""
    from protocol_world import Server
    from pwa_client import sync

    done = subprocess.run(["node", str(HERE / "js" / "emit-edit.mjs")], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    out = tmp_path / "edit.jsonl"
    out.write_text(done.stdout)
    lib = open_library(jsonl=[out], user="cy")
    srv = Server()
    phone = srv.person("cy", lib=lib)
    result = sync(phone, push=[{"line": l} for l in lib.store.export_lines()])
    assert result.refused == [], result.refused
    assert result.report["versions"] == 7 and result.report["drafts"] >= 1
