"""Schema evolution (docs/design/evolution.md), exercised with the contrived generations of contrived.py.

``DEFAULT`` is "old software" (it knows generation 1 only).  ``reg2`` is "new software" (generations 1 and 2, layout 2).
"""

import copy
import json
import sqlite3

import pytest

from feed_me import text
from feed_me.canon import canonical_bytes, normalize, vid_of
from feed_me.generations import DEFAULT, GenerationError, Status
from feed_me.store import MigrationError, Store, StoreError, StoreTooNew
from feed_me.validate import accept_body, accept_line, accept_record, validate_body, validate_line, validate_record
from feed_me.versions import make_version
import world as wd

OLD = DEFAULT


def flour_1(world):
    return world.body("ingredient:flour")


def flour_2(world, **extra):
    """The flour lineage's next version, written by generation 2 software."""
    b = flour_1(world)
    b["schema"] = 2
    b["density_g_ml"] = b.pop("density")
    b["prev"] = [world.vid("ingredient:flour")]
    b["description"] = "Plain flour."
    b.update(extra)
    return b


def honey_2(**extra):
    """A brand new gen-2 ingredient, which gen-1 software has never heard of."""
    b = {
        "type": "ingredient", "schema": 2, "lid": wd.lid_for("ingredient", "honey"), "author": wd.AUTHOR, "prev": [],
        "name": "Honey", "aisle": "baking", "animal": "honey", "density_g_ml": "1.42",
        "seasons": ["autumn", "summer"], "tags": ["sweet"],
    }
    b.update(extra)
    return b


def user_record(units="us", **extra):
    return {"kind": "record", "type": "user", "id": wd.AUTHOR, "owner": wd.AUTHOR, "created": wd.T0, "stamp": wd.STAMP,
            "handle": "bv", "units": units, **extra}


# ---- the registry --------------------------------------------------------------------------------------------------------


def test_shipped_registry_knows_generation_one_only():
    assert OLD.current == 1 and OLD.layout == 1
    assert [(g.n, g.compat) for g in OLD.generations] == [(1, "baseline")]
    assert OLD.generation(1).base == "https://feed-me.example/schema/1/"


def test_contrived_registry(reg2, reg3):
    assert (reg2.current, reg2.layout) == (2, 2)
    assert [(g.n, g.compat) for g in reg3.generations] == [(1, "baseline"), (2, "breaking"), (3, "additive")]
    assert "density_g_ml" in json.dumps(reg2.generation(2).json_documents["body.json"])
    assert "density_g_ml" not in json.dumps(reg2.generation(1).json_documents["body.json"])
    assert reg2.generation(2).json_documents["body.json"]["$id"] == "https://feed-me.example/schema/2/body.json"


def test_registry_refuses_gaps(reg2):
    g2 = reg2.generation(2)
    with pytest.raises(GenerationError, match="without gaps"):
        OLD.extended([type(g2)(3, "additive", "skips 2", g2.root)])
    from feed_me.generations import Migration

    with pytest.raises(GenerationError, match="layouts 2..L"):
        OLD.extended([], migrations=[Migration(3, "gap", "")])


@pytest.mark.parametrize("value, status", [(1, Status.OLD), (2, Status.CURRENT), (3, Status.NEWER), (0, Status.BAD), (-1, Status.BAD),
                                           (1.0, Status.BAD), ("2", Status.BAD), (True, Status.BAD), (None, Status.BAD)])
def test_classification(reg2, value, status):
    assert reg2.classify(value) is status


# ---- upcasting ----------------------------------------------------------------------------------------------------------


def test_upcast_is_pure_and_changes_the_hash(world, reg2):
    old = flour_1(world)
    before = copy.deepcopy(old)
    up = reg2.upcast(old)
    assert old == before, "the input is not touched"
    assert up["schema"] == 2 and "density" not in up and up["density_g_ml"] == old["density"]
    assert vid_of(up) != vid_of(old), "an upcast is a view: re-hashing it does not reproduce the stored ID"
    assert reg2.upcast(up) == up, "upcasting a current body is the identity"


def test_upcast_chains(world, reg3):
    up = reg3.upcast(flour_1(world))
    assert up["schema"] == 3 and "density_g_ml" in up
    assert reg3.upcast(flour_1(world), to=2)["schema"] == 2
    assert reg3.upcast(reg3.upcast(flour_1(world), to=2), to=3) == up, "stepwise equals direct"
    assert reg3.upcast(flour_1(world), to=1) == flour_1(world)


def test_upcast_refuses_the_impossible(world, reg2):
    with pytest.raises(GenerationError):
        reg2.upcast(flour_2(world), to=1)
    with pytest.raises(GenerationError):
        reg2.upcast(flour_1(world), to=3)
    with pytest.raises(GenerationError):
        reg2.upcast({**flour_1(world), "schema": 7})
    with pytest.raises(GenerationError):
        reg2.upcast({"type": "ingredient"})


def test_record_upcast(reg2):
    old = user_record("us")
    up = reg2.upcast(old, kind="record")
    assert up["units"] == "us_customary" and up["schema"] == 2 and old["units"] == "us" and "schema" not in old
    assert reg2.upcast(user_record("metric"), kind="record")["units"] == "metric"


def test_view_states(world, reg2):
    cur = reg2.view(flour_2(world))
    assert (cur.status, cur.source, cur.readable, cur.editable) == (Status.CURRENT, 2, True, True)
    old = reg2.view(flour_1(world))
    assert (old.status, old.source, old.readable, old.editable) == (Status.OLD, 1, True, True)
    assert old.body["schema"] == 2 and "density_g_ml" in old.body
    held = OLD.view(flour_2(world))
    assert (held.status, held.source, held.readable, held.editable) == (Status.NEWER, 2, False, False)
    assert held.body == flour_2(world), "opaque bodies are handed back untouched"
    with pytest.raises(GenerationError):
        reg2.view({"type": "ingredient"})


# ---- validation across generations -----------------------------------------------------------------------------------------


def test_old_bodies_validate_at_their_own_generation(world, reg2):
    for name in ("ingredient:flour", "recipe:apple-pie", "menu:dinner", "dish:pie-1"):
        body = world.body(name)
        st, problems = accept_body(body, "final", reg2)
        assert (st, problems) == (Status.OLD, []), name
    assert validate_body(flour_2(world), "final", reg2) == []


def test_each_generation_is_closed_to_the_other_generations_fields(world, reg2):
    bad = flour_1(world)
    bad["density_g_ml"] = "1"
    st, ps = accept_body(bad, "final", reg2)
    assert st is Status.OLD and ps and "density_g_ml" in str(ps[0])
    bad = flour_2(world)
    bad["density"] = "1"
    st, ps = accept_body(bad, "final", reg2)
    assert st is Status.CURRENT and ps and "density" in str(ps[0])


def test_sort_rules_are_per_generation(world, reg2):
    b = flour_2(world, seasons=["winter", "autumn"])
    ps = validate_body(b, "final", reg2)
    assert [p.message for p in ps] == ["unordered collection is not sorted (normalize the body before hashing)"]
    assert ps[0].path == "/seasons/0"
    assert validate_body(normalize(b, reg2), "final", reg2) == []
    assert normalize(b, reg2)["seasons"] == ["autumn", "winter"]
    unchanged = normalize(b, OLD)
    assert unchanged["seasons"] == ["winter", "autumn"], "generation 1 does not know that 'seasons' is a set"


def test_structure_is_checked_on_the_upcast(world, reg2):
    """Level 2 for an old body runs on its upcast: here the check on `grams_per` sees the current shape."""
    b = flour_1(world)
    b["grams_per"] = {"kg": "1000"}
    st, ps = accept_body(b, "final", reg2)
    assert st is Status.OLD and [p.level for p in ps] == [2] and "mass unit" in ps[0].message


def test_an_upcaster_that_crashes_is_reported_not_raised(world, reg2):
    boom = reg2.extended([], upcast_body={2: lambda b: b["nope"]})
    st, ps = accept_body(flour_1(world), "final", boom)
    assert st is Status.OLD and ps[0].level == 2 and "cannot upcast" in ps[0].message


def test_newer_bodies_are_opaque_but_still_checked_for_their_core(world):
    b = flour_2(world, seasons=["autumn"], mystery={"anything": [1.5, None]})
    assert accept_body(b, "final", OLD) == (Status.NEWER, [])
    assert [str(p) for p in validate_body(b, "final", OLD)] == ["L1 /schema: generation 2 is newer than this software understands (up to 1)"]
    for fault, mutate in [
        ("no lineage", lambda x: x.pop("lid")),
        ("no author", lambda x: x.pop("author")),
        ("no type", lambda x: x.pop("type")),
        ("bad prev", lambda x: x.update(prev=["nope"])),
        ("three prev", lambda x: x.update(prev=["sha256:" + c * 64 for c in "abc"])),
        ("empty name", lambda x: x.update(name="")),
        ("no prev in a final body", lambda x: x.pop("prev")),
    ]:
        c = copy.deepcopy(b)
        mutate(c)
        st, ps = accept_body(c, "final", OLD)
        assert st is Status.NEWER and ps, fault
    d = copy.deepcopy(b)
    d.pop("prev")
    assert accept_body(d, "draft", OLD) == (Status.NEWER, [])
    d["prev"] = []
    assert accept_body(d, "draft", OLD)[1], "a draft may not have prev, in any generation"


def test_bodies_without_a_usable_generation_are_refused(world, reg2):
    for value in (0, -3, 1.5, "1", None, True):
        b = flour_1(world)
        b["schema"] = value
        st, ps = accept_body(b, "final", reg2)
        assert st is Status.BAD and ps and ps[0].level == 1, value
    b = flour_1(world)
    del b["schema"]
    assert accept_body(b, "final", reg2)[0] is Status.BAD
    assert accept_body([1], "final", reg2)[0] is Status.BAD


def test_lines_of_each_status(world, reg2):
    old_line = world.versions["ingredient:flour"]
    new_line = make_version(flour_2(world))
    assert accept_line(old_line, reg2) == (Status.OLD, [])
    assert accept_line(new_line, reg2) == (Status.CURRENT, [])
    assert accept_line(new_line, OLD) == (Status.NEWER, [])
    assert "newer than this software" in str(validate_line(new_line, OLD)[0])
    wrong = {**new_line, "id": "sha256:" + "0" * 64}
    st, ps = accept_line(wrong, OLD)
    assert st is Status.NEWER and "does not match the hash" in str(ps[0]), "an opaque version is still held to its ID"
    st, ps = accept_line({**new_line, "body": {**new_line["body"], "lid": "nope"}}, OLD)
    assert st is Status.NEWER and ps
    draft = {"kind": "draft", "lid": honey_2()["lid"], "body": honey_2()}
    draft["body"].pop("prev")
    assert accept_line(draft, OLD) == (Status.NEWER, [])
    assert accept_line({"kind": "draft", "lid": wd.U(9), "body": {**draft["body"], "schema": 0}}, OLD)[0] is Status.BAD


def test_records_across_generations(reg2):
    assert accept_record(user_record("us"), reg2) == (Status.OLD, [])
    assert accept_record(user_record("us_customary", schema=2), reg2) == (Status.CURRENT, [])
    st, ps = accept_record(user_record("us_customary", schema=2), OLD)
    assert st is Status.NEWER and ps == []
    assert "newer than this software" in str(validate_record(user_record("us_customary", schema=2), OLD)[0])
    st, ps = accept_record(user_record("us", schema=2), reg2)
    assert st is Status.CURRENT and ps, "'us' is not a generation 2 value"
    assert accept_record(user_record("us_customary", schema=2, id="nope"), OLD)[1], "the core of a record is still checked"
    assert accept_record({**user_record("us"), "schema": 0}, reg2)[0] is Status.BAD


# ---- the store: opaque objects ---------------------------------------------------------------------------------------------


def test_old_software_stores_newer_versions_without_interpreting_them(world):
    s = Store()
    s.put_version(world.versions["ingredient:potato"])
    line = make_version(honey_2(), {"slug": "ingredient:honey"})
    assert s.put_version(line) is True
    assert s.put_version(line) is False
    assert s.get_version(line["id"]) == line, "relayed byte for byte"
    assert s.version_bytes(line["id"]) == canonical_bytes(line["body"])
    assert s.opaque_versions() == [line["id"]]
    idx = s.index_snapshot()
    assert all(row[0] != line["id"] for table in idx.values() for row in table), "an opaque version has no derived rows"
    view = s.read_view(line["id"])
    assert view.status is Status.NEWER and view.body == line["body"]
    assert s.read_view(world.vid("ingredient:potato")).status is Status.CURRENT
    assert s.generation_report()["held"] == 1
    assert [i["id"] for i in s.export_lines() if i["kind"] == "version"].count(line["id"]) == 1
    # an opaque version still obeys the lineage rule
    stolen = honey_2(author=wd.OTHER_USER, description="mine")
    with pytest.raises(StoreError, match="lineage claim conflict"):
        s.put_version(make_version(stolen))
        s.put_version(make_version({**stolen, "name": "Other", "description": "x"}))


def test_opaque_objects_of_other_kinds(world):
    s = Store()
    held = {"kind": "draft", "lid": honey_2()["lid"], "stamp": wd.STAMP, "body": {k: v for k, v in honey_2().items() if k != "prev"}}
    s.put_draft(held)
    assert s.get_draft(held["lid"]) == held
    assert s.generation_report()["drafts"] == {2: 1}
    rec = user_record("us_customary", schema=2, new_field={"x": 1})
    s.put_record(rec)
    assert s.get_record(wd.AUTHOR) == rec
    unknown = {"kind": "record", "type": "pantry", "id": wd.U(77), "owner": wd.AUTHOR, "created": wd.T0, "stamp": wd.STAMP, "schema": 2, "shelves": [1, 2]}
    s.put_record(unknown)
    assert s.get_record(wd.U(77)) == unknown, "a record type this software has never heard of is still kept"
    relation = {"kind": "record", "type": "slug", "owner": wd.AUTHOR, "stamp": wd.STAMP, "schema": 2, "namespace": wd.AUTHOR, "name": "recipe:x", "lid": wd.U(1)}
    with pytest.raises(StoreError):
        s.put_record(relation)


# ---- the store: migration of a database file ----------------------------------------------------------------------------------


def old_database(path, world, records):
    """What a database looks like after months of use by generation 1 software, plus one newer object relayed to it."""
    s = Store(path)
    s.import_lines(world.lines() + [wd.blob_line()])
    flour_draft = world.draft("ingredient:flour")
    s.put_draft({"kind": "draft", "lid": flour_draft["lid"], "base": world.vid("ingredient:flour"), "stamp": wd.STAMP, "body": flour_draft})
    s.put_record(user_record("us"))
    s.put_record(records["kitchen"])
    held = make_version(honey_2(), {"slug": "ingredient:honey"})
    s.put_version(held)
    s.close()
    return held


def test_upgrading_software_migrates_the_layout_after_a_backup(tmp_path, world, records, reg2):
    path = tmp_path / "feed.db"
    held = old_database(path, world, records)
    stored = {l["id"]: Store(path).version_bytes(l["id"]) for l in world.lines()}

    s = Store(path, registry=reg2)
    assert s.layout == 2 and s.indexed_generation == 2
    assert s.last_backup == tmp_path / "feed.db.bak-layout1" and s.last_backup.exists()
    backup = sqlite3.connect(s.last_backup)
    assert backup.execute("SELECT value FROM meta WHERE key = 'layout'").fetchone() == ("1",)
    assert not backup.execute("SELECT 1 FROM sqlite_master WHERE name = 'ingredient_season'").fetchone()
    backup.close()
    assert s.db.execute("SELECT 1 FROM sqlite_master WHERE name = 'ingredient_season'").fetchone(), "the migration ran"

    for vid, raw in stored.items():
        assert s.version_bytes(vid) == raw, "stored bytes never change"
        assert vid_of(json.loads(raw)) == vid
    assert s.check_integrity() == []

    # the version that was opaque to the old software is now understood and indexed
    assert s.opaque_versions() == []
    assert s.read_view(held["id"]).status is Status.CURRENT
    assert s.db.execute("SELECT tag FROM version_tag WHERE vid = ?", (held["id"],)).fetchall() == [("sweet",)]
    assert s.db.execute("SELECT vid FROM version_fts WHERE version_fts MATCH 'honey'").fetchall() == [(held["id"],)]

    # old versions are read through the upcast
    v = s.read_view(world.vid("ingredient:flour"))
    assert v.status is Status.OLD and v.body["density_g_ml"] == "0.53" and "density" not in v.body
    assert validate_body(v.body, "final", reg2) == []
    assert s.get_version(world.vid("ingredient:flour"))["body"]["density"] == "0.53"

    # reopening is quiet: no second backup, no rebuild
    s.close()
    calls = []
    original = Store.rebuild_indexes
    Store.rebuild_indexes = lambda self: (calls.append(1), original(self))[1]
    try:
        s = Store(path, registry=reg2)
    finally:
        Store.rebuild_indexes = original
    assert s.last_backup is None and calls == []


def test_the_old_software_refuses_a_newer_layout(tmp_path, world, records, reg2):
    path = tmp_path / "feed.db"
    old_database(path, world, records)
    Store(path, registry=reg2).close()
    with pytest.raises(StoreTooNew) as e:
        Store(path)
    assert (e.value.found, e.value.supported) == (2, 1)
    assert "layout 2" in str(e.value)


def test_a_failed_migration_rolls_back_and_leaves_a_backup(tmp_path, world, records):
    from feed_me.generations import Migration

    path = tmp_path / "feed.db"
    old_database(path, world, records)
    broken = OLD.extended([], migrations=[Migration(2, "broken", "CREATE TABLE half_done (x INTEGER);\nCREATE TABLE version (x INTEGER);")])
    with pytest.raises(MigrationError, match="layout migration 2 .broken. failed") as e:
        Store(path, registry=broken)
    assert e.value.backup == tmp_path / "feed.db.bak-layout1" and e.value.backup.exists()
    s = Store(path)
    assert s.layout == 1, "the database is as it was"
    assert not s.db.execute("SELECT 1 FROM sqlite_master WHERE name = 'half_done'").fetchone(), "the failed script left nothing behind"
    assert s.check_integrity() == []


def test_migration_without_backup_and_in_memory(tmp_path, world, records, reg2):
    path = tmp_path / "feed.db"
    old_database(path, world, records)
    s = Store(path, registry=reg2, backup=False)
    assert s.layout == 2 and s.last_backup is None and not list(tmp_path.glob("*.bak*"))
    m = Store(registry=reg2)
    assert (m.layout, m.indexed_generation) == (2, 2) and m.last_backup is None


def test_new_database_has_every_layout_at_once(reg2):
    s = Store(registry=reg2)
    names = {r[0] for r in s.db.execute("SELECT name FROM sqlite_master")}
    assert {"version", "ingredient_season"} <= names
    assert "-- migration 2: ingredient-season" in reg2.sql_script()


# ---- drafts and records ------------------------------------------------------------------------------------------------------


def test_drafts_migrate_in_place_without_looking_like_an_edit(tmp_path, world, records, reg2):
    path = tmp_path / "feed.db"
    old_database(path, world, records)
    s = Store(path, registry=reg2)
    lid = world.draft("ingredient:flour")["lid"]
    before = s.get_draft(lid)
    assert before["body"]["schema"] == 1 and "density" in before["body"]
    assert s.generation_report()["drafts_to_migrate"] == 1
    assert s.migrate_drafts() == 1
    after = s.get_draft(lid)
    assert after["body"]["schema"] == 2 and after["body"]["density_g_ml"] == "0.53" and "density" not in after["body"]
    assert (after["stamp"], after.get("base")) == (before["stamp"], before.get("base"))
    assert s.migrate_drafts() == 0
    assert s.generation_report()["drafts_to_migrate"] == 0
    assert validate_body(after["body"], "draft", reg2) == []


def test_a_replica_never_overwrites_a_draft_with_an_older_generation(tmp_path, world, records, reg2):
    path = tmp_path / "feed.db"
    old_database(path, world, records)
    s = Store(path, registry=reg2)
    s.migrate_drafts()
    lid = world.draft("ingredient:flour")["lid"]
    stale = {"kind": "draft", "lid": lid, "stamp": "2099-01-01T00:00:00Z-9999-late", "body": world.draft("ingredient:flour")}
    with pytest.raises(StoreError, match="refusing to replace a generation 2 draft"):
        s.put_draft(stale)
    assert s.get_draft(lid)["body"]["schema"] == 2
    current = {"kind": "draft", "lid": lid, "body": {**s.get_draft(lid)["body"], "description": "Edited"}}
    s.put_draft(current)
    assert s.get_draft(lid)["body"]["description"] == "Edited"


def test_records_migrate_and_never_go_back(tmp_path, world, records, reg2):
    path = tmp_path / "feed.db"
    old_database(path, world, records)
    s = Store(path, registry=reg2)
    assert s.get_record(wd.AUTHOR)["units"] == "us"
    assert s.generation_report()["records_to_migrate"] == 2  # the user and the kitchen
    assert s.migrate_records() == 2
    u = s.get_record(wd.AUTHOR)
    assert u["units"] == "us_customary" and u["schema"] == 2 and u["stamp"] == wd.STAMP
    k = s.get_record(records["kitchen"]["id"])
    assert k["schema"] == 2 and [i["eid"] for i in k["equipment"]] == [i["eid"] for i in records["kitchen"]["equipment"]]
    assert s.migrate_records() == 0
    with pytest.raises(StoreError, match="refusing to replace a generation 2 record"):
        s.put_record(user_record("us"))
    s.put_record(user_record("us_customary", schema=2, display_name="B"))
    assert s.get_record(wd.AUTHOR)["display_name"] == "B"
    assert s.generation_report()["records"] == {2: 2}


# ---- writing at the new generation ------------------------------------------------------------------------------------------------


def test_editing_an_old_version_continues_the_lineage_in_the_new_generation(tmp_path, world, records, reg2):
    path = tmp_path / "feed.db"
    old_database(path, world, records)
    s = Store(path, registry=reg2)
    old_vid = world.vid("ingredient:flour")
    draft_body = s.read_view(old_vid).body  # what an editor starts from: the upcast
    draft_body.pop("prev")
    draft_body["description"] = "Plain white flour."
    from feed_me.versions import pin_body

    new = make_version(pin_body(draft_body, {}, prev=[old_vid]), {"slug": "ingredient:flour"})
    assert new["body"]["schema"] == 2 and validate_line(new, reg2) == []
    assert s.put_version(new)
    assert s.heads(new["body"]["lid"]) == [new["id"]]
    assert sorted(s.versions(new["body"]["lid"])) == sorted([old_vid, new["id"]])
    assert s.get_version(old_vid) == world.versions["ingredient:flour"], "the old version is untouched"
    assert s.check_integrity() == []
    with pytest.raises(StoreError):  # the same edit written at the old generation is not a valid generation 2 body
        s.put_version(make_version(pin_body({**draft_body, "schema": 2, "density": "1"}, {}, prev=[old_vid])))


def test_text_shows_old_bodies_through_the_upcast_and_refuses_newer_ones(world):
    assert text.render(world.draft("ingredient:flour")).startswith("ingredient: Flour")
    held = {**world.draft("ingredient:flour"), "schema": 2}
    with pytest.raises(text.TextError, match="cannot show generation 2"):
        text.render(held)
    assert text.parse("ingredient: Plum\naisle: produce\n", author=wd.AUTHOR).body["schema"] == OLD.current


# ---- chains of software versions -------------------------------------------------------------------------------------------------


def test_generation_report(tmp_path, world, records, reg2):
    path = tmp_path / "feed.db"
    old_database(path, world, records)
    old = Store(path).generation_report()
    assert old["versions"] == {1: len(world.versions), 2: 1} and old["held"] == 1 and old["current_generation"] == 1
    assert old["layout"] == old["software_layout"] == 1
    new = Store(path, registry=reg2).generation_report()
    assert new["versions"] == old["versions"] and new["held"] == 0 and new["current_generation"] == 2
    assert (new["layout"], new["indexed_generation"]) == (2, 2)
    assert new["drafts"] == {1: 1} and new["records"] == {1: 2}
