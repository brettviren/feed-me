import json
from pathlib import Path

import pytest

from feed_me.canon import CanonError, bid_of, canonical_bytes, check_canonical, check_text, normalize, vid_of

VECTORS = json.loads((Path(__file__).parent / "vectors" / "canon.json").read_text())


@pytest.mark.parametrize("case", VECTORS, ids=[c["name"] for c in VECTORS])
def test_golden_vectors(case):
    value = json.loads(case["input"])
    assert canonical_bytes(value).decode("utf-8") == case["canonical"]
    assert vid_of(value) == case["vid"]


def test_key_order_of_input_does_not_matter():
    a = {"x": 1, "y": {"b": 2, "a": 3}}
    b = {"y": {"a": 3, "b": 2}, "x": 1}
    assert canonical_bytes(a) == canonical_bytes(b)


def test_blob_id_is_sha256_of_bytes():
    assert bid_of(b"") == "sha256:e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"


@pytest.mark.parametrize(
    "value, why",
    [
        ({"a": 1.5}, "floating point"),
        ({"a": 1.0}, "floating point"),
        ({"a": None}, "null"),
        ({"a": 2**53}, "safe range"),
        ({"a": -(2**53)}, "safe range"),
        ({"a": "é"}, "NFC"),
        ({"a": "line\r\n"}, "carriage"),
        ({"a": "trailing "}, "trailing whitespace"),
        ({"a": "para \nnext"}, "trailing whitespace"),
        ({"a": "ends\n"}, "newline"),
        ({"é": 1}, "NFC"),
        ({1: "x"}, "non-string key"),
        ({"a": (1, 2)}, "unsupported"),
    ],
)
def test_values_without_a_canonical_form_are_refused(value, why):
    problems = check_canonical(value)
    assert problems and why in str(problems[0])
    with pytest.raises(CanonError):
        canonical_bytes(value)


def test_problem_paths_point_at_the_value():
    (p,) = check_canonical({"steps": [{"duration": 1.5}]})
    assert p.path == "/steps/0/duration"


def test_check_text():
    assert check_text("two\nlines") is None
    assert check_text("") is None
    assert check_text("x\n\ny") is None
    assert check_text("tab\t") is not None


def test_normalize_sorts_sets_and_keeps_meaningful_order():
    body = {
        "tags": ["b", "a"],
        "prev": ["sha256:" + "b" * 64, "sha256:" + "a" * 64],
        "foods": [{"pkey": "bbbbbbbb", "holds": ["z", "y"]}, {"pkey": "aaaaaaaa"}],
        "steps": [{"pkey": "dddddddd", "in": ["x", "w"], "out": ["v"], "equipment": [{"akey": "q"}, {"akey": "p"}]}],
        "media": [{"bid": "2"}, {"bid": "1"}],
        "prepare": {"cooks": ["zed", "abe"]},
    }
    n = normalize(body)
    assert n["tags"] == ["a", "b"]
    assert n["prev"][0].endswith("a" * 64)
    assert [f["pkey"] for f in n["foods"]] == ["aaaaaaaa", "bbbbbbbb"]
    assert n["foods"][1]["holds"] == ["y", "z"]
    assert n["steps"][0]["in"] == ["w", "x"]
    assert [a["akey"] for a in n["steps"][0]["equipment"]] == ["p", "q"]
    assert [m["bid"] for m in n["media"]] == ["2", "1"]  # order carries meaning
    assert n["prepare"]["cooks"] == ["zed", "abe"]
    assert body["tags"] == ["b", "a"], "normalize copies"
    assert normalize(n) == n


def test_sorting_uses_utf16_order_like_jcs():
    n = normalize({"tags": ["", "\U00010000"]})
    assert n["tags"] == ["\U00010000", ""]


def test_version_id_depends_on_content_only(world):
    a = world.body("recipe:apple-pie")
    b = json.loads(json.dumps(a, sort_keys=True))
    assert vid_of(a) == vid_of(b) == world.vid("recipe:apple-pie")
    b["name"] = "Apple pie!"
    assert vid_of(b) != vid_of(a)
