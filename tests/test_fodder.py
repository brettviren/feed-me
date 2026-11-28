"""The fodder scenario: it is deterministic, valid, small, committed, and it exercises the sharing and deriving code paths."""

import io
import json

import pytest

import fodder
from feed_me import jsonl
from feed_me.jsonl import dumps_line
from feed_me.store import Store
from feed_me.sharing import AccessDenied


@pytest.fixture(scope="module")
def f():
    return fodder.build()


def test_the_scenario_repeats_exactly(f):
    again = fodder.build()
    assert f.exports() == again.exports()


@pytest.mark.parametrize("name", ["ann", "ben", "cy", "hub"])
def test_committed_data_matches_the_scenario(f, name):
    committed = (fodder.DATA / f"{name}.jsonl").read_text()
    current = "".join(dumps_line(l) + "\n" for l in f.exports()[name])
    assert committed == current, "run `python tests/fodder.py` and review the diff: the fodder changed"


@pytest.mark.parametrize("name", ["ann", "ben", "cy", "hub"])
def test_every_line_is_valid_and_loads_into_a_store(name):
    text = (fodder.DATA / f"{name}.jsonl").read_text()
    assert jsonl.validate_lines(io.StringIO(text)) == []
    s = Store()
    s.import_lines(jsonl.read_lines(io.StringIO(text)))
    assert s.check_integrity() == []
    assert sorted(text.splitlines()) == sorted(dumps_line(x) for x in s.export_lines()), "the store gives back exactly what was loaded"


def test_the_fodder_is_small(f):
    assert sum(len(d.split("\n")) for d in fodder.documents("ann.txt") + fodder.documents("ben.txt")) < 120
    assert len(f.ann.own_lineages("recipe")) == 3, "aloo gobi, the pie, and the conflict copy of aloo gobi"
    assert len(f.ann.own_lineages("ingredient")) == 7 and len(f.ben.own_lineages("ingredient")) == 4


# ---- what the story leaves behind ---------------------------------------------------------------------------------------


def test_ann_has_a_tree_and_every_kind_of_graph(f):
    names = [n["name"] for n in f.ann.tree()]
    assert names == ["Dessert", "Weeknight"]
    dessert = f.ann.tree()[0]["children"]
    assert [c["name"] for c in dessert] == ["Cooked", "Apple pie"] and f.ann.tree()[1]["children"][0]["type"] in ("recipe", "menu")
    types = {l["type"] for l in f.ann.own_lineages()}
    assert types == {"ingredient", "equipment", "recipe", "menu", "dish"}
    pie = f.ann.store.get_version(f.ids["ann_pie_v1"])["body"]
    assert any(s.get("auto") for s in pie["steps"]), "the sugar is partitioned"
    assert any(f_.get("virtual") for f_ in pie["foods"]) and any("holds" in f_ for f_ in pie["foods"]), "the oven allocation chain"
    assert [h["vid"] for h in f.ann.history(f.ids["ann_pie"])] == [f.ids["ann_pie_v1"], f.ids["ann_pie_v2"]]


def test_the_menu_pins_both_recipes_and_the_dish_pins_the_version_cooked(f):
    menu = f.ann.store.get_version(f.ann.heads(f.ids["ann_menu"])[0])["body"]
    assert {m["recipe"] for m in menu["members"]} == {f.ann.heads(f.ids["ann_aloo"])[0], f.ids["ann_pie_v1"]}
    dish = f.ann.store.get_version(f.ann.heads(f.ids["ann_dish"])[0])["body"]
    assert dish["of"] == f.ids["ann_pie_v1"] and dish["of_lid"] == f.ids["ann_pie"]


def test_ben_adopted_the_pie_with_its_closure_and_a_suffixed_alias(f):
    r = f.ids["ben_adopt"]
    pie = f.ids["ann_pie"]
    assert r.lineages == [pie] and r.versions == 7 and len(r.entries) == 1
    assert f.ben.slug_of(pie) == "recipe:apple-pie-2" and f.ben.slug_of(f.ids["ben_pie"]) == "recipe:apple-pie"
    (e,) = f.ben.entries(pie)
    assert e["target"] == {"lid": pie, "vid": f.ids["ann_pie_v2"]} and e["follow"] is True, "accepted the update"
    assert f.ben.store.has_version(f.ids["ann_pie_v1"]) and f.ben.store.has_version(f.ids["ann_pie_v2"])
    assert [c["name"] for c in f.ben.tree()[0]["children"]] == ["From Ann", "Dutch apple pie", "Vegan apple pie"]


def test_near_duplicates_became_classes(f):
    names = sorted(sorted(f.ben.view(m).body["name"] for m in ms) for ms in f.ben.classes().values() if len(ms) > 1)
    assert ["Apple", "Apples"] in names and ["Flour", "Flour"] in names and ["Pie Pan", "Pie pan"] in names
    plain = f.ben.heads(f.ben.slugs()["ingredient:plain-flour"])[0]
    assert f.ben.classes()[plain] == [plain], "'Plain flour' is not 'Flour' until a person says so"
    flour = f.ben.heads(f.ben.slugs()["ingredient:flour"])[0]
    f.ben.merge_equivalents(plain, flour)
    assert f.ben.resolve(plain) == f.ben.resolve(flour)


def test_ben_forked_and_the_original_is_untouched(f):
    vegan = f.ben.store.get_version(f.ben.heads(f.ids["ben_vegan"])[0])["body"]
    assert vegan["from"] == [f.ids["ann_pie_v2"]], "Ben had accepted the update before forking"
    margarine = f.ben.heads(f.ben.slugs()["ingredient:margarine"])[0]
    assert margarine in {x["ingredient"] for x in vegan["foods"] if "ingredient" in x}
    assert f.ids["ann_pie_v1"] in {v["vid"] for v in f.ann.history(f.ids["ann_pie"])}
    assert f.ben.origin(f.ids["ben_vegan"]) == vegan["from"]
    assert f.ann.variants(f.ids["ann_pie"]) == [], "Ann's library does not know Ben's fork"
    assert [v["lid"] for v in f.ben.variants(f.ids["ann_pie"])] == [f.ids["ben_vegan"]]


def test_cy_adopted_only_kinds_and_keeps_them_after_the_revocation(f):
    assert f.cy.store.lineage(f.ids["ann_pie"]) is None
    kinds = {l["type"] for l in f.cy.store.lineages() if l["author"] != f.cy.uid}
    assert kinds == {"ingredient", "equipment"}
    assert f.hub.visible(f.cy.uid).roots == {f.ann.heads(f.ids["ann_aloo"])[0]}, "only the public curry is still visible to Cy"
    assert [n["name"] for n in f.cy.tree()] == ["Pantry"]
    assert f.cy.store.check_integrity() == []
    with pytest.raises(AccessDenied):
        f.hub.read(f.cy.uid, f.ids["ann_pie_v1"])


def test_the_public_grant_reaches_everyone(f):
    assert f.ann.heads(f.ids["ann_aloo"])[0] in f.hub.visible(f.cy.uid).roots
    assert f.ann.heads(f.ids["ann_aloo"])[0] in f.hub.visible(f.ben.uid).roots


def test_advisory_and_privacy(f):
    assert [a["advice"] for a in f.ben.advisories(f.ids["ann_pie_v1"])] == ["superseded"]
    assert f.cy.advisories(f.ids["ann_pie_v1"]) == []
    assert all(a["owner"] == f.ann.uid for a in f.ann.store.list_records("attribute"))
    assert all(a["owner"] == f.ben.uid for a in f.ben.store.list_records("attribute"))
    assert sorted(json.dumps(a["value"]) for a in f.ann.attributes_for(f.ids["ann_pie_v1"])) == sorted(['"favorite"', '{"dim": "enjoyment", "score": 5}'])


def test_the_two_devices_conflicted_and_nothing_was_lost(f):
    (c,) = f.ids["conflict"]
    assert c["lid"] == f.ids["ann_aloo"] and c["kept"] == "this device"
    assert f.hub.store.get_draft(c["lid"])["body"]["description"] == "Edited on the phone."
    assert f.hub.store.get_draft(c["copy"])["body"]["description"] == "Edited on the laptop again."
    assert f.ann.slug_of(c["copy"]) == "recipe:aloo-gobi-conflict" and f.ann.draft(c["copy"]) is not None
    assert f.ann.store.versions(c["copy"]) == [], "a conflict copy starts as a draft only"
