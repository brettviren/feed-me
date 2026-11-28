"""The sqlite schema and the store: round trips, integrity rules enforced by the database, derived indexes."""

import copy
import json
import sqlite3

import pytest

from feed_me import jsonl, schema
from feed_me.canon import canonical_bytes
from feed_me.store import Store, StoreError
from feed_me.versions import make_version
import world as wd


def key(line):
    return json.dumps(line, sort_keys=True)


def everything(world, records):
    """Every kind of object the store holds, as JSONL lines."""
    lines = world.lines() + list(records.values()) + [wd.blob_line()]
    for name in ("recipe:apple-pie", "ingredient:potato"):
        d = world.draft(name)
        lines.append({"kind": "draft", "lid": d["lid"], "base": world.vid(name), "stamp": wd.STAMP, "body": d})
    lines.append({"kind": "record", "type": "advisory", "id": wd.U(70), "owner": wd.AUTHOR, "created": wd.T0, "stamp": wd.STAMP,
                  "target": world.vid("recipe:apple-pie"), "advice": "superseded", "by": world.vid("recipe:aloo-gobi"), "reason": "Replaced."})
    return lines


@pytest.fixture
def store(world, records):
    s = Store()
    s.import_lines(everything(world, records))
    return s


# ---- the schema script -----------------------------------------------------------------------------------------------


def test_schema_script_creates_the_tables():
    db = sqlite3.connect(":memory:")
    db.executescript(schema.sql_script())
    names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'view')")}
    assert {"lineage", "version", "draft", "blob", "version_prev", "version_dep", "version_edge", "ingredient_use", "equipment_use",
            "record", "item", "attribute_target", "advisory", "publication", "equiv", "slug", "lineage_head", "version_fts"} <= names
    assert db.execute("SELECT value FROM meta WHERE key = 'schema_generation'").fetchone() == ("1",)


def test_store_on_disk_reopens_without_recreating(tmp_path, world):
    path = tmp_path / "feed.db"
    s = Store(path)
    s.put_version(world.versions["ingredient:potato"])
    s.close()
    s2 = Store(path)
    assert s2.get_version(world.vid("ingredient:potato")) == world.versions["ingredient:potato"]


# ---- round trips ------------------------------------------------------------------------------------------------------


def test_every_object_round_trips_through_sqlite(world, records, store):
    lines = everything(world, records)
    out = store.export_lines()
    assert len(out) == len(lines)
    assert sorted(map(key, out)) == sorted(map(key, lines))


def test_stored_bytes_are_the_canonical_bytes(world, store):
    for name, line in world.versions.items():
        assert store.version_bytes(line["id"]) == canonical_bytes(line["body"]), name
    assert store.check_integrity() == []


def test_jsonl_round_trip_through_a_file_and_a_second_store(tmp_path, world, records, store):
    path = tmp_path / "all.jsonl"
    with open(path, "w") as f:
        assert jsonl.write_lines(store.export_lines(), f) == len(store.export_lines())
    with open(path) as f:
        assert jsonl.validate_lines(f) == []
    other = Store()
    with open(path) as f:
        other.import_lines(jsonl.read_lines(f))
    assert sorted(map(key, other.export_lines())) == sorted(map(key, store.export_lines()))


def test_storing_twice_changes_nothing(world, store):
    before = store.index_snapshot()
    assert store.put_version(world.versions["recipe:apple-pie"]) is False
    assert store.put_blob(wd.blob_line()) is False
    assert store.index_snapshot() == before


def test_every_record_type_round_trips_individually(records):
    for name, rec in records.items():
        s = Store()
        s.put_record(rec)
        if name in ("publication", "equiv", "slug"):
            key_fields = {"publication": ("owner", "vid"), "equiv": ("scope", "member"), "slug": ("namespace", "name")}[name]
            got = s.get_relation(name, *(rec[k] for k in key_fields))
        else:
            got = s.get_record(rec["id"])
        assert got == rec, name


def test_record_collections_keep_order_and_tombstones(records):
    s = Store()
    s.put_record(records["kitchen"])
    got = s.get_record(records["kitchen"]["id"])
    assert [i["eid"] for i in got["equipment"]] == [wd.U(11), wd.U(12)]
    assert got["equipment"][1]["deleted"] is True
    assert "deleted" not in got["equipment"][0]


def test_replacing_a_record_replaces_its_items(records):
    s = Store()
    k = copy.deepcopy(records["kitchen"])
    s.put_record(k)
    k["equipment"] = k["equipment"][:1]
    k.pop("supply")
    s.put_record(k)
    got = s.get_record(k["id"])
    assert len(got["equipment"]) == 1 and "supply" not in got
    assert s.db.execute("SELECT count(*) FROM item").fetchone() == (2,)  # one equipment item and one member


def test_attribute_targets_are_indexed(records, world):
    s = Store()
    s.put_record(records["attribute"])
    lid = world.lid("recipe:apple-pie")
    rows = s.db.execute("SELECT attribute_id FROM attribute_target WHERE lid = ?", (lid,)).fetchall()
    assert rows == [(records["attribute"]["id"],)]
    assert s.db.execute("SELECT pkey FROM attribute_target WHERE vid = ?", (world.vid("recipe:apple-pie"),)).fetchone() == ("22222224",)
    s.db.execute("DELETE FROM record WHERE id = ?", (records["attribute"]["id"],))
    assert s.db.execute("SELECT count(*) FROM attribute_target").fetchone() == (0,)


def test_drafts_replace_and_keep_their_base(world, store):
    d = world.draft("ingredient:potato")
    d["description"] = "Edited."
    store.put_draft({"kind": "draft", "lid": d["lid"], "body": d})
    got = store.get_draft(d["lid"])
    assert got["body"]["description"] == "Edited." and "base" not in got and "stamp" not in got


def test_blob_round_trip_and_refusal(store):
    line = wd.blob_line()
    assert store.get_blob(line["bid"]) == line
    assert store.get_blob("sha256:" + "0" * 64) is None
    with pytest.raises(StoreError):
        store.put_blob({**line, "bid": "sha256:" + "2" * 64})


# ---- refusals ----------------------------------------------------------------------------------------------------------


def test_the_store_refuses_invalid_objects(world):
    s = Store()
    bad = copy.deepcopy(world.versions["ingredient:potato"])
    bad["id"] = "sha256:" + "0" * 64
    with pytest.raises(StoreError, match="does not match the hash") as e:
        s.put_version(bad)
    assert e.value.problems and e.value.problems[0].level == 2
    bad2 = copy.deepcopy(world.versions["ingredient:potato"])
    bad2["body"]["nutrition"]["kcal"] = 77.5
    with pytest.raises(StoreError):
        s.put_version(bad2)
    with pytest.raises(StoreError, match="expected an object of kind version"):
        s.put_version({"kind": "draft"})
    rec = {"kind": "record", "type": "store", "id": wd.U(3)}
    with pytest.raises(StoreError):
        s.put_record(rec)
    assert s.export_lines() == []


def test_lineage_claim_conflict(world, store):
    """Another author cannot append to a lineage (identity 5.4), in the store and in the database itself."""
    body = world.body("ingredient:potato")
    body["author"] = wd.OTHER_USER
    body["description"] = "Mine now."
    with pytest.raises(StoreError, match="lineage claim conflict"):
        store.put_version(make_version(body))
    with pytest.raises(sqlite3.IntegrityError, match="lineage claim conflict"):
        store.db.execute(
            "INSERT INTO version VALUES (?,?,?,?,?,?,NULL)",
            ("sha256:" + "5" * 64, body["lid"], "ingredient", wd.OTHER_USER, 1, b"{}"),
        )
    body = world.body("ingredient:potato")
    body["type"] = "equipment"
    body["name"] = "Not a potato"
    for k in ("aisle", "animal", "nutrition", "grams_per", "tags"):
        body.pop(k, None)
    with pytest.raises(StoreError, match="lineage claim conflict"):
        store.put_version(make_version(body))


def test_versions_and_lineages_are_immutable(world, store):
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        store.db.execute("UPDATE version SET type = 'recipe'")
    with pytest.raises(sqlite3.IntegrityError, match="never changes"):
        store.db.execute("UPDATE lineage SET author = ?", (wd.OTHER_USER,))


@pytest.mark.parametrize(
    "sql, args",
    [
        ("INSERT INTO lineage VALUES ('x', 'recipe', ?)", (wd.AUTHOR,)),
        ("INSERT INTO lineage VALUES (?, 'soup', ?)", (wd.U(1), wd.AUTHOR)),
        ("INSERT INTO blob VALUES ('md5:abc', 'image/png', x'00')", ()),
        ("INSERT INTO record VALUES (?, 'user', ?, 't', 's', 2, '{}')", (wd.U(1), wd.U(1))),
        ("INSERT INTO record VALUES (?, 'soup', ?, 't', 's', 0, '{}')", (wd.U(1), wd.U(1))),
        ("INSERT INTO record VALUES (?, 'user', ?, 't', 's', 0, 'not json')", (wd.U(1), wd.U(1))),
        ("INSERT INTO advisory VALUES (?, ?, 't', 's', 0, 'x', 'bad', NULL, 'r')", (wd.U(1), wd.U(1))),
        ("INSERT INTO equiv VALUES (?, ?, 'a', 'b', 'guess', 'p', 'd', 's', 0)", (wd.U(1), wd.U(1))),
        ("INSERT INTO version_dep VALUES ('sha256:' || hex(zeroblob(32)), 'recipe', 'x')", ()),
        ("INSERT INTO item VALUES (?, 'items', ?, 0, 's', 0, '{}')", (wd.U(1), wd.U(2))),
    ],
    ids=["short lid", "bad type", "bad bid", "bad deleted flag", "bad record type", "bad json", "bad advice", "bad method",
         "dangling derived row", "item without record"],
)
def test_database_constraints(sql, args):
    s = Store()
    with pytest.raises(sqlite3.IntegrityError):
        s.db.execute(sql, args)


def test_drafts_need_a_real_base(world):
    s = Store()
    d = world.draft("ingredient:potato")
    with pytest.raises(StoreError):
        s.put_draft({"kind": "draft", "lid": d["lid"], "base": "sha256:" + "9" * 64, "body": d})


# ---- derived indexes -----------------------------------------------------------------------------------------------------


def test_rebuilding_indexes_reproduces_them(store):
    before = store.index_snapshot()
    assert all(before[t] for t in ("version_dep", "version_edge", "ingredient_use", "equipment_use", "version_tag", "version_fts"))
    store.db.execute("DELETE FROM version_dep")
    store.db.execute("DELETE FROM version_fts")
    store.db.execute("INSERT INTO version_tag VALUES (?, 'bogus')", (next(iter(r[0] for r in store.db.execute("SELECT vid FROM version"))),))
    assert store.index_snapshot() != before
    store.rebuild_indexes()
    assert store.index_snapshot() == before


def test_what_uses_an_ingredient(world, store):
    lid_vid = world.vid("ingredient:potato")
    users = [r[0] for r in store.db.execute("SELECT vid FROM ingredient_use WHERE ingredient = ?", (lid_vid,))]
    assert users == [world.vid("recipe:aloo-gobi")]
    deps = {r[0] for r in store.db.execute("SELECT vid FROM version_dep WHERE dep = ?", (lid_vid,))}
    assert deps == {world.vid("recipe:aloo-gobi")}
    oven = world.vid("equipment:oven")
    assert [r[0] for r in store.db.execute("SELECT DISTINCT vid FROM equipment_use WHERE equipment = ?", (oven,))] == [world.vid("recipe:apple-pie")]
    members = {r[0] for r in store.db.execute("SELECT dep FROM version_dep WHERE vid = ? AND role = 'recipe'", (world.vid("menu:dinner"),))}
    assert members == {world.vid("recipe:aloo-gobi"), world.vid("recipe:apple-pie")}


def test_edges_are_indexed(world, store):
    pie = world.body("recipe:apple-pie")
    n_in = sum(len(s.get("in", [])) for s in pie["steps"])
    n_out = sum(len(s.get("out", [])) for s in pie["steps"])
    rows = store.db.execute("SELECT dir, count(*) FROM version_edge WHERE vid = ? GROUP BY dir", (world.vid("recipe:apple-pie"),)).fetchall()
    assert dict(rows) == {"in": n_in, "out": n_out}


def test_keyword_search(world, store):
    def find(q):
        return {r[0] for r in store.db.execute("SELECT vid FROM version_fts WHERE version_fts MATCH ?", (q,))}

    assert find("crust") == {world.vid("recipe:apple-pie")}
    assert find("potatoes") == {world.vid("recipe:aloo-gobi")}
    assert find("name:aloo") == {world.vid("recipe:aloo-gobi")}
    assert find("xylophone") == set()


def test_heads_and_divergence(world):
    s = Store()
    v1 = world.versions["ingredient:potato"]
    s.put_version(v1)
    assert s.heads(v1["body"]["lid"]) == [v1["id"]]

    def successor(vid, **changes):
        b = world.body("ingredient:potato")
        b["prev"] = [vid] if isinstance(vid, str) else sorted(vid)
        b.update(changes)
        return make_version(b)

    a = successor(v1["id"], description="Edit on the phone.")
    b = successor(v1["id"], description="Edit on the laptop.")
    s.put_version(a)
    assert s.heads(a["body"]["lid"]) == [a["id"]]
    s.put_version(b)
    assert sorted(s.heads(a["body"]["lid"])) == sorted([a["id"], b["id"]]), "two heads: divergence is allowed and visible"
    merge = successor([a["id"], b["id"]], description="Merged.")
    s.put_version(merge)
    assert s.heads(a["body"]["lid"]) == [merge["id"]]
    assert len(s.versions(a["body"]["lid"])) == 4
