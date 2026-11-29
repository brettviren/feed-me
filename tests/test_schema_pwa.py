"""What the PWA design adds to generation 1 (docs/design/pwa.md 13.4 and 14.4): the ``barcode`` attribute and the ``wait`` session event."""

import pytest

from feed_me.validate import validate_record

U = lambda n: f"00000000-0000-4000-8000-{n:012d}"  # noqa: E731
T = "2026-03-01T09:00:00Z"
LATER = "2026-03-01T09:30:00Z"
BASE = {"kind": "record", "owner": U(1), "created": T, "stamp": "s1"}
PIN = {"lid": U(20), "vid": "sha256:" + "0" * 64}


def rec(type_, id_, **fields):
    return {**BASE, "type": type_, "id": U(id_), **fields}


def problems(r):
    return [str(p) for p in validate_record(r)]


def session(*events):
    items = [{"eid": U(100 + i), "stamp": "s", **e} for i, e in enumerate(events)]
    return rec("session", 2, of=PIN, kitchen=U(9), state="active", events=items)


def event(kind, **more):
    return {"step": "abcdefgh", "kind": kind, "at": T, "by": U(1), **more}


# ---- the wait event -------------------------------------------------------------------------------------------------------


def test_a_wait_says_until_when():
    assert problems(session(event("wait", until=LATER), event("done"))) == []


def test_a_wait_needs_an_end_and_only_a_wait_has_one():
    assert problems(session(event("wait")))
    for kind in ("start", "done", "skip"):
        assert problems(session(event(kind, until=LATER))), kind


def test_the_end_of_a_wait_is_a_timestamp():
    assert problems(session(event("wait", until="in half an hour")))


def test_the_old_events_are_still_valid():
    assert problems(session(event("start"), event("done", note="golden"), event("skip"))) == []


# ---- the barcode attribute -------------------------------------------------------------------------------------------------


def attribute(value, **more):
    return rec("attribute", 3, targets=[{"lid": U(20)}], attr="barcode", value=value, **more)


@pytest.mark.parametrize("code", ["5000112637922", "012345678905", "A-123/45+B", "https://x.example/q"])
def test_a_barcode_is_the_code_as_scanned(code):
    assert problems(attribute(code)) == []


@pytest.mark.parametrize("code", ["", "123", "has space 12345", "x" * 65, "café1234", 5000112637922, {"code": "5000112637922"}])
def test_a_barcode_is_printable_text_of_sensible_length(code):
    assert problems(attribute(code))


def test_a_barcode_is_private_by_default_like_every_attribute():
    assert problems(attribute("5000112637922", visibility="private")) == []
