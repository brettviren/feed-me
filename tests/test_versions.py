"""Assembling versions from drafts (the mechanical half of finalize, identity 5.5) and the identity properties it must have."""

import copy

import pytest

from feed_me import refs
from feed_me.canon import vid_of
from feed_me.validate import validate_body, validate_line
from feed_me.versions import make_version, pin_body
import world as wd


def pins_of(world):
    return {v["body"]["lid"]: v["id"] for v in world.versions.values()}


def test_pinning_replaces_every_lineage_reference_with_a_version(world):
    d = world.draft("recipe:apple-pie")
    assert all(refs.UUID.match(r) for _, r in refs.dependencies(d))
    final = pin_body(d, pins_of(world))
    assert final["prev"] == []
    assert all(refs.VID.match(r) for _, r in refs.dependencies(final))
    assert validate_body(final, "final") == []


def test_finalizing_is_idempotent(world):
    d = world.draft("recipe:apple-pie")
    a = make_version(pin_body(d, pins_of(world)))
    b = make_version(pin_body(copy.deepcopy(d), pins_of(world)))
    assert a["id"] == b["id"] == world.vid("recipe:apple-pie")


def test_order_of_unordered_collections_in_the_draft_does_not_change_the_id(world):
    d = world.draft("recipe:apple-pie")
    shuffled = copy.deepcopy(d)
    shuffled["foods"].reverse()
    shuffled["steps"].reverse()
    shuffled["course"] = list(reversed(shuffled["course"] + ["snack"]))
    d["course"] = d["course"] + ["snack"]
    assert make_version(pin_body(shuffled, pins_of(world)))["id"] == make_version(pin_body(d, pins_of(world)))["id"]


def test_a_dependency_change_makes_a_new_version_but_leaves_the_old_one_alone(world):
    """Pinned references (identity rule 4): fixing an ingredient does not touch recipes that pinned the earlier version."""
    potato2 = world.body("ingredient:potato")
    potato2["prev"] = [world.vid("ingredient:potato")]
    potato2["nutrition"]["kcal"] = "78"
    v2 = make_version(potato2)
    assert v2["id"] != world.vid("ingredient:potato") and validate_line(v2) == []
    old = world.versions["recipe:aloo-gobi"]
    assert validate_line(old) == [] and vid_of(old["body"]) == old["id"]
    assert world.vid("ingredient:potato") in {r for _, r in refs.dependencies(old["body"])}
    pins = pins_of(world)
    pins[world.lid("ingredient:potato")] = v2["id"]
    new = make_version(pin_body(world.draft("recipe:aloo-gobi"), pins))
    assert new["id"] != old["id"], "re-finalizing against the new ingredient version gives a new recipe version"


def test_prev_is_part_of_the_hash(world):
    d = world.draft("recipe:apple-pie")
    a = make_version(pin_body(d, pins_of(world), prev=[]))
    b = make_version(pin_body(d, pins_of(world), prev=[a["id"]]))
    assert a["id"] != b["id"] and b["body"]["prev"] == [a["id"]]


def test_author_is_part_of_the_hash(world):
    """Two users who write identical recipes get different versions (identity 5.2)."""
    d = world.draft("ingredient:potato")
    other = copy.deepcopy(d)
    other["author"] = wd.OTHER_USER
    assert make_version(pin_body(d, {}))["id"] != make_version(pin_body(other, {}))["id"]


def test_unresolved_and_unpinned_references_are_refused(world):
    d = world.draft("recipe:apple-pie")
    pins = pins_of(world)
    del pins[world.lid("ingredient:apple")]
    with pytest.raises(KeyError):
        pin_body(d, pins)
    d = world.draft("recipe:apple-pie")
    next(f for f in d["foods"] if f.get("seq") == 1)["ingredient"] = {"unresolved": "granny smith"}
    with pytest.raises(KeyError, match="granny smith"):
        pin_body(d, pins_of(world))


def test_a_version_pinned_in_a_draft_is_kept(world):
    d = world.draft("recipe:apple-pie")
    food = next(f for f in d["foods"] if f.get("seq") == 1)
    food["ingredient"] = world.vid("ingredient:apple")
    assert pin_body(d, pins_of(world)) == world.body("recipe:apple-pie")


def test_dependencies_citations_and_blobs(world):
    pie = world.body("recipe:apple-pie")
    roles = {r for r, _ in refs.dependencies(pie)}
    assert roles == {"ingredient", "equipment"}
    assert len(refs.dependencies(pie)) == 4 + 4  # four ingredients and four equipment slots: oven, pie-pan, cutting-board, chef-knife
    dish = world.body("dish:pie-1")
    assert refs.dependencies(dish) == [("graph", world.vid("recipe:apple-pie"))]
    assert refs.citations(dish) == [world.lid("recipe:apple-pie")]
    apple = world.body("ingredient:apple")
    apple["media"] = [{"bid": "sha256:" + "a" * 64, "mime": "image/png"}]
    assert refs.blobs(apple) == ["sha256:" + "a" * 64]
    menu = world.body("menu:dinner")
    assert {r for r, _ in refs.dependencies(menu)} == {"recipe"}
