"""Frozen corpora: what an older generation wrote must stay readable forever (docs/design/evolution.md section 11)."""

import hashlib
import json
from pathlib import Path

import pytest

from feed_me.canon import vid_of
from feed_me.generations import DEFAULT, Status
from feed_me.store import Store
from feed_me.validate import accept_line, validate_body, validate_line

CORPUS = Path(__file__).parent / "corpus"
FILES = sorted(CORPUS.glob("g*/*.jsonl"))

# The corpus is frozen: these hashes make an accidental edit or regeneration fail loudly.
FROZEN = {"g1/world.jsonl": "sha256:c1983b3ca1954c5280c047045a50a052aa3aebb05767c0a1484ebcc617c50326"}


def load(path):
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]


def gen_of(path):
    return int(path.parent.name[1:])


def key(o):
    return json.dumps(o, sort_keys=True)


@pytest.fixture(params=["default", "reg2", "reg3"])
def registry(request):
    return DEFAULT if request.param == "default" else request.getfixturevalue(request.param)


def test_there_is_a_corpus_for_generation_one():
    assert [f.relative_to(CORPUS).as_posix() for f in FILES] == ["g1/world.jsonl"]


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.relative_to(CORPUS).as_posix())
def test_the_corpus_has_not_been_edited(path):
    digest = "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
    name = path.relative_to(CORPUS).as_posix()
    assert digest == FROZEN[name], f"{name} changed (hash {digest}); corpora are frozen"


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.relative_to(CORPUS).as_posix())
def test_every_line_is_accepted_and_every_id_still_matches(path, registry):
    lines = load(path)
    assert len(lines) >= 40
    for line in lines:
        assert validate_line(line, registry) == [], line.get("id") or line.get("type")
        if line["kind"] == "version":
            assert vid_of(line["body"]) == line["id"], "stored bytes still hash to the stored ID"
            expect = Status.OLD if gen_of(path) < registry.current else Status.CURRENT
            assert accept_line(line, registry)[0] is expect


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.relative_to(CORPUS).as_posix())
def test_every_object_upcasts_to_a_valid_current_object(path, registry):
    for line in load(path):
        if line["kind"] == "version":
            view = registry.view(line["body"])
            assert view.readable and view.body["schema"] == registry.current
            assert validate_body(view.body, "final", registry) == [], line["id"]
        elif line["kind"] == "draft":
            up = registry.view(line["body"]).body
            assert validate_body(up, "draft", registry) == [], line["lid"]
        elif line["kind"] == "record":
            up = registry.upcast(line, kind="record")
            from feed_me.validate import check_record

            assert check_record(up) == []


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.relative_to(CORPUS).as_posix())
def test_the_store_returns_every_object_unchanged(path, registry):
    lines = load(path)
    s = Store(registry=registry)
    s.import_lines(lines)
    assert sorted(map(key, s.export_lines())) == sorted(map(key, lines))
    assert s.check_integrity() == []
    assert s.opaque_versions() == []
    report = s.generation_report()
    assert report["versions"] == {gen_of(path): sum(1 for l in lines if l["kind"] == "version")}
