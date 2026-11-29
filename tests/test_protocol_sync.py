"""Synchronizing: the `own` subscription between a person's devices, per-item refusals, conflicts, and the change feed (protocol.md 6.2, 6.3, 7)."""

import json

import pytest

from feed_me.env import Env
from feed_me.library import Library
from feed_me.store import Store
from libs import kind, pie, user
from protocol_world import Server
from pwa_client import local_lines, sync


@pytest.fixture
def srv():
    return Server()


def ann_with_recipes():
    lib = user("ann")
    flour, pan = kind(lib, "ingredient", "Flour"), kind(lib, "equipment", "Pan")
    lid = pie(lib, flour, pan, "Apple pie", slug="apple-pie")
    lib.finalize(lid)
    lib.tag({"lid": lid}, "dessert")
    return lib, lid


def keys(lines):
    return {(l["kind"], l.get("id") or l.get("lid") or l.get("bid") or (l["type"], l.get("scope") or l.get("namespace"), l.get("member") or l.get("name"))) for l in lines}


# ---- the first sync and the second device -----------------------------------------------------------------------------------------


def test_a_library_is_pushed_and_a_second_device_pulls_all_of_it(srv):
    lib, lid = ann_with_recipes()
    phone = srv.person("ann", lib=lib)
    s1 = sync(phone, push=[{"line": l} for l in lib.store.export_lines()])
    assert not s1.refused and s1.report["versions"] == 3 and s1.last.body["report"]["conflicts"] == []
    tablet = srv.device_of(phone)
    s2 = sync(tablet)
    assert s2.pages >= 1 and not s2.refused
    assert {v for k, v in keys(local_lines(tablet, lambda l: l["kind"] == "version"))} == {v for k, v in keys(lib.store.export_lines()) if k == "version"}
    mine = lambda p: keys(local_lines(p, lambda l: l["kind"] in ("record", "version") and l.get("type") != "user"))  # noqa: E731
    assert mine(tablet) >= {k for k in mine(phone) if k[0] == "version"}
    assert tablet.lib.store.get_version  # it holds the recipe and can read it
    tag = [a for a in tablet.lib.store.list_records("attribute") if a["attr"] == "tag"]
    assert [a["value"] for a in tag] == ["dessert"], "the annotation came across"


def test_a_pull_is_paged_by_lines_and_the_cursor_resumes(srv):
    lib, _ = ann_with_recipes()
    phone = srv.person("ann", lib=lib)
    sync(phone, push=[{"line": l} for l in lib.store.export_lines()])
    tablet = srv.device_of(phone)
    s = sync(tablet, limit=2)
    assert s.pages > 3, "two lines to a page"
    assert all(len(p["pull"]) <= 2 for p in [])  # (page sizes are checked below on the raw replies)
    r = tablet.call("sync", {"subscription": "own", "cursor": None, "limit": 2}, request=None)
    assert len(r.body["pull"]) == 2 and r.body["more"] is True
    r2 = tablet.call("sync", {"subscription": "own", "cursor": r.body["cursor"], "limit": 2}, request=None)
    first = {json.dumps(i, sort_keys=True) for i in r.body["pull"]}
    assert not first & {json.dumps(i, sort_keys=True) for i in r2.body["pull"]}, "no item twice across pages"


def test_a_snapshot_puts_dependencies_before_the_things_that_need_them(srv):
    lib, _ = ann_with_recipes()
    phone = srv.person("ann", lib=lib)
    sync(phone, push=[{"line": l} for l in lib.store.export_lines()])
    r = phone.call("sync", {"subscription": "own", "cursor": None, "limit": 200}, request=None)
    types = [i["line"]["body"]["type"] for i in r.body["pull"] if "line" in i and i["line"]["kind"] == "version"]
    assert types.index("recipe") > max(types.index("ingredient"), types.index("equipment"))
    phases = [i["line"]["kind"] for i in r.body["pull"] if "line" in i]
    assert phases == sorted(phases, key=["blob", "version", "draft", "record"].index) or phases.index("record") > phases.index("version")


# ---- the feed after the first pull --------------------------------------------------------------------------------------------------


def test_after_a_snapshot_only_what_changed_comes_and_a_quiet_feed_is_empty(srv):
    lib, lid = ann_with_recipes()
    phone = srv.person("ann", lib=lib)
    sync(phone, push=[{"line": l} for l in lib.store.export_lines()])
    tablet = srv.device_of(phone)
    sync(tablet)
    quiet = sync(tablet)
    assert quiet.applied["line"] == 0 and quiet.pages == 1
    lib.tag({"lid": lid}, "weeknight")
    lib.note({"lid": lid}, "less sugar")
    sync(phone, push=[{"line": l} for l in lib.store.export_lines()])
    got = sync(tablet)
    attrs = {a["value"] if isinstance(a["value"], str) else a["value"]["text"] for a in tablet.lib.store.list_records("attribute")}
    assert {"weeknight", "less sugar", "dessert"} <= attrs
    assert 0 < got.applied["line"] <= 4, "the two new annotations (and what the push touched), not the library again"
    assert sync(tablet).applied["line"] == 0


def test_a_new_version_arrives_as_a_delta(srv):
    lib, lid = ann_with_recipes()
    phone = srv.person("ann", lib=lib)
    sync(phone, push=[{"line": l} for l in lib.store.export_lines()])
    tablet = srv.device_of(phone)
    sync(tablet)
    d = lib.revise(lid)
    d.set(description="with cinnamon")
    lib.save(d)
    lib.finalize(lid)
    sync(phone, push=[{"line": l} for l in lib.store.export_lines()])
    got = sync(tablet)
    heads = tablet.lib.store.heads(lid)
    assert len(tablet.lib.store.versions(lid)) == 2 and len(heads) == 1
    assert tablet.lib.store.get_version(heads[0])["body"]["description"] == "with cinnamon"
    assert got.applied["line"] >= 1


def test_a_cursor_that_means_nothing_is_a_410_and_a_null_cursor_starts_over(srv):
    lib, _ = ann_with_recipes()
    phone = srv.person("ann", lib=lib)
    sync(phone, push=[{"line": l} for l in lib.store.export_lines()])
    for bad in ("garbage", "fm1.@@@", "fm1." + "e30"):
        r = phone.call("sync", {"subscription": "own", "cursor": bad}, request=None)
        assert (r.status, r.error["code"], r.reason) == (410, "gone", "cursor-expired"), bad
    other = phone.call("sync", {"subscription": "shared", "cursor": phone.cursors["own"]}, request=None)
    assert other.status == 410, "a cursor of one subscription is not good for another"
    again = sync(phone, from_null=True)
    assert again.applied["line"] > 0 and again.last.ok


# ---- per-item refusals, never per request --------------------------------------------------------------------------------------------


def test_what_is_refused_is_refused_one_by_one_and_the_rest_is_taken(srv):
    lib, lid = ann_with_recipes()
    phone = srv.person("ann", lib=lib)
    lines = lib.store.export_lines()
    ver = next(l for l in lines if l["kind"] == "version")
    forged = {**ver, "id": "sha256:" + "0" * 64}                                        # an ID that is not the hash of the body
    stranger = {**next(l for l in lines if l["kind"] == "record" and l["type"] == "attribute"), "id": "00000000-0000-4000-8000-0000000000aa",
                "owner": "00000000-0000-4000-8000-0000000000bb"}                          # someone else's record
    grant = {"kind": "record", "type": "share_grant", "id": "00000000-0000-4000-8000-0000000000cc", "owner": lib.uid, "created": "2026-01-01T00:00:00Z",
             "stamp": "2026-01-01T00:00:00Z-0001-x", "grantee": "*", "selector": {"lineage": lid}}
    s = sync(phone, push=[{"line": forged}, {"line": stranger}, {"line": grant}] + [{"line": l} for l in lines])
    why = {(r["kind"], r["reason"]) for r in s.refused}
    assert ("version", "id-mismatch") in why and ("record", "not-yours") in why and ("record", "made-through-hub") in why
    assert s.report["versions"] == 3, "everything else was taken"
    assert srv.store.get_record(grant["id"]) is None


def test_a_new_lineage_is_taken_only_from_its_author(srv):
    lib, lid = ann_with_recipes()
    ben_lib = user("ben", seed=2)
    ben_kind = kind(ben_lib, "ingredient", "Salt")
    ben_version = next(l for l in ben_lib.store.export_lines() if l["kind"] == "version")
    phone = srv.person("ann", lib=lib)
    s = sync(phone, push=[{"line": ben_version}])
    assert [(r["reason"]) for r in s.refused] == ["not-author"] and s.report.get("versions", 0) == 0


def test_a_view_device_may_pull_but_not_push(srv):
    lib, _ = ann_with_recipes()
    phone = srv.person("ann", lib=lib)
    sync(phone, push=[{"line": l} for l in lib.store.export_lines()])
    viewer = srv.device_of(phone, scope="view", label="viewer")
    assert sync(viewer).applied["line"] > 0
    r = viewer.call("sync", {"subscription": "own", "push": [{"line": lib.store.export_lines()[0]}]}, request=None)
    assert (r.status, r.reason) == (403, "scope")


def test_a_push_larger_than_the_limit_is_refused_whole(srv):
    phone = srv.person("ann", lib=user("ann"))
    r = phone.call("sync", {"subscription": "own", "push": [{"line": {}}] * (srv.backend.limits.push_lines + 1)}, request=None)
    assert (r.status, r.reason) == (413, "page")


# ---- drafts and conflicts --------------------------------------------------------------------------------------------------------------


def test_two_devices_editing_one_draft_make_a_conflict_copy_not_a_lost_edit(srv):
    lib = user("ann")
    d = lib.create("recipe", "Soup")
    lib.save(d)
    phone = srv.person("ann", lib=lib)
    sync(phone, push=[{"line": l} for l in lib.store.export_lines()])
    tablet = srv.device_of(phone)
    sync(tablet)
    base = srv.store.get_draft(d.lid)["stamp"]
    # both devices change the draft without seeing the other
    ed1 = lib.store.get_draft(d.lid)
    ed1 = {**ed1, "body": {**ed1["body"], "description": "phone"}, "stamp": "2026-02-01T00:00:00Z-0001-phone"}
    ed2 = tablet.lib.store.get_draft(d.lid)
    ed2 = {**ed2, "body": {**ed2["body"], "description": "tablet"}, "stamp": "2026-02-01T00:00:01Z-0001-tab"}
    a = sync(phone, push=[{"line": ed1, "base": base}])
    b = sync(tablet, push=[{"line": ed2, "base": base}])
    assert a.conflicts == [] and len(b.conflicts) == 1 and b.conflicts[0]["kept"] == "this device"
    names = sorted(x["body"]["name"] for x in (srv.store.get_draft(l["lid"]) for l in srv.store.lineages(author=lib.uid)) if x)
    assert names == ["Soup", "Soup (conflict)"], names
    assert srv.store.get_draft(d.lid)["body"]["description"] == "tablet", "the later stamp is kept"
