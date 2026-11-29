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
