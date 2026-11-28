import io
import json

import pytest

from feed_me import jsonl
import world as wd


def test_write_then_read_returns_the_objects(world, records):
    objs = world.lines() + list(records.values()) + [wd.blob_line()]
    buf = io.StringIO()
    assert jsonl.write_lines(objs, buf) == len(objs)
    text = buf.getvalue()
    assert text.count("\n") == len(objs) and "\n\n" not in text
    assert list(jsonl.read_lines(io.StringIO(text))) == objs
    assert jsonl.validate_lines(io.StringIO(text)) == []


def test_lines_are_compact_and_sorted(world):
    line = jsonl.dumps_line({"b": 1, "a": "é"})
    assert line == '{"a":"é","b":1}'


def test_validate_lines_reports_line_numbers(world):
    good = jsonl.dumps_line(world.versions["ingredient:potato"])
    bad_hash = json.loads(good)
    bad_hash["id"] = "sha256:" + "0" * 64
    src = "\n".join([good, "", "{not json", jsonl.dumps_line(bad_hash), '{"kind": "mystery"}', "[1]"]) + "\n"
    found = [(n, p.level) for n, p in jsonl.validate_lines(io.StringIO(src))]
    assert found == [(3, 1), (4, 2), (5, 1), (6, 1)]


def test_read_lines_refuses_malformed_json_and_non_objects():
    with pytest.raises(jsonl.JsonlError, match="line 2: not JSON"):
        list(jsonl.read_lines(io.StringIO('{"a": 1}\n{oops\n')))
    with pytest.raises(jsonl.JsonlError, match="line 1: a line must be a JSON object"):
        list(jsonl.read_lines(io.StringIO("[1, 2]\n")))
