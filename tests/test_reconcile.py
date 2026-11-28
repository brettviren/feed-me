"""Reconciliation: one user's join table of equivalent ingredients and equipment."""

import pytest

from feed_me import reconcile
from feed_me.reconcile import ekey, normalize_name
from libs import kind, user


@pytest.mark.parametrize(
    "name, norm",
    [("Tomatoes.", "tomato"), ("All-purpose  Flour", "all purpose flour"), ("Cheese", "cheese"), ("Glass", "glass"), ("Hummus", "hummus"),
     ("Berries", "berry"), ("Peaches", "peach"), ("Potatoes", "potato"), ("Café", "cafe"), ("Pie PAN", "pie pan"), ("  Eggs ", "egg")],
)
def test_names_are_normalized(name, norm):
    assert normalize_name(name) == norm


def body(type_, name, **extra):
    return {"type": type_, "name": name, **extra}


def test_equivalence_keys():
    assert ekey(body("ingredient", "Flour")) == ekey(body("ingredient", "flours")) != ekey(body("ingredient", "Plain flour"))
    assert ekey(body("ingredient", "Milk", animal="dairy")) != ekey(body("ingredient", "Milk", animal="none"))
    assert ekey(body("ingredient", "Flour", density="0.5", aisle="baking")) == ekey(body("ingredient", "Flour", aisle="other"))
    assert ekey(body("equipment", "Oven", capacity=2)) == ekey(body("equipment", "oven"))
    assert ekey(body("ingredient", "Pan")) != ekey(body("equipment", "Pan")), "the profile is part of the key"
    assert ekey(body("recipe", "Pie")) is None


@pytest.fixture
def lib():
    return user("ann")


def table(lib):
    return {r["member"]: r for r in lib.store.list_relations("equiv", scope=lib.uid)}


def test_finalizing_gives_every_kind_a_row_and_equal_keys_share_a_class(lib):
    a, b, c = (kind(lib, "ingredient", n) for n in ("Flour", "flours", "Plain flour"))
    va, vb, vc = (lib.heads(x)[0] for x in (a, b, c))
    rows = table(lib)
    assert set(rows) == {va, vb, vc}
    assert rows[va]["method"] == "self" and rows[va]["canonical"] == va
    assert rows[vb]["method"] == "ekey" and rows[vb]["canonical"] == va, "the first one seen is canonical"
    assert rows[vc]["method"] == "self"
    assert lib.resolve(vb) == va and lib.resolve(vc) == vc and lib.resolve("sha256:" + "0" * 64) == "sha256:" + "0" * 64
    assert lib.classes() == {va: sorted([va, vb]), vc: [vc]}
    assert reconcile.equivalents(lib, vb) == sorted([va, vb])
    assert all(r["scope"] == lib.uid and r["profile"] == "ingredient/1" for r in rows.values())


def test_the_table_is_flat(lib):
    vs = [lib.heads(kind(lib, "ingredient", n))[0] for n in ("Flour", "flours", "FLOUR", "Rye")]
    for row in table(lib).values():
        assert table(lib)[row["canonical"]]["canonical"] == row["canonical"], "a canonical maps to itself"
    assert len(set(lib.resolve(v) for v in vs)) == 2


def test_reconcile_is_idempotent_and_leaves_rows_alone(lib):
    kind(lib, "ingredient", "Flour")
    kind(lib, "ingredient", "flours")
    before = table(lib)
    assert lib.reconcile() == []
    assert table(lib) == before


def test_equipment_has_its_own_classes(lib):
    a, b = kind(lib, "equipment", "Pie pan"), kind(lib, "equipment", "pie Pans")
    assert lib.resolve(lib.heads(b)[0]) == lib.heads(a)[0]
    assert all(r["profile"] == "equipment/1" for r in table(lib).values())


def test_manual_decisions(lib):
    flour, plain, rye = (kind(lib, "ingredient", n) for n in ("Flour", "Plain flour", "Rye"))
    vf, vp, vr = (lib.heads(x)[0] for x in (flour, plain, rye))
    lib.merge_equivalents(vp, vf)
    assert lib.resolve(vp) == vf and table(lib)[vp]["method"] == "manual"
    lib.merge_equivalents(vp, vf)  # again: nothing changes
    lib.separate_equivalent(vp)
    assert lib.resolve(vp) == vp and table(lib)[vp]["method"] == "manual"
    assert lib.reconcile(vids=[vp]) == [], "automatic runs never override a manual row"
    lib.merge_equivalents(vf, vr)
    assert lib.resolve(vf) == lib.resolve(vr) == vr, "merging joins whole classes under the second's canonical"
    lib.make_canonical(vf)
    assert lib.resolve(vr) == vf and table(lib)[vf]["method"] == "self"
    lib.separate_equivalent(vf)
    assert lib.resolve(vr) != vf and lib.resolve(vf) == vf, "separating a canonical promotes another member"
    assert lib.resolve(lib.resolve(vr)) == lib.resolve(vr)


def test_a_revision_inherits_the_mapping_while_its_key_is_unchanged(lib):
    a, b = kind(lib, "ingredient", "Flour"), kind(lib, "ingredient", "flours")
    va = lib.heads(a)[0]
    d = lib.revise(b)
    d.set(description="stone ground")
    lib.save(d)
    v2 = lib.finalize(b).vid
    assert table(lib)[v2]["canonical"] == va and table(lib)[v2]["method"] == "ekey"
    assert lib.reconcile_review() == []


def test_a_manual_mapping_survives_revisions(lib):
    a, b = kind(lib, "ingredient", "Flour"), kind(lib, "ingredient", "Plain flour")
    lib.merge_equivalents(lib.heads(b)[0], lib.heads(a)[0])
    d = lib.revise(b)
    d.set(description="x")
    lib.save(d)
    v2 = lib.finalize(b).vid
    assert table(lib)[v2]["method"] == "manual" and lib.resolve(v2) == lib.heads(a)[0]


def test_renaming_breaks_the_mapping_and_asks_for_review(lib):
    a, b = kind(lib, "ingredient", "Flour"), kind(lib, "ingredient", "flours")
    va = lib.heads(a)[0]
    d = lib.revise(b)
    d.set(name="Cake flour")
    lib.save(d)
    v2 = lib.finalize(b).vid
    assert lib.resolve(v2) == v2 and table(lib)[v2]["method"] == "self"
    assert lib.reconcile_review() == [{"member": v2, "was": va}]


def test_a_changed_animal_is_a_different_thing(lib):
    a = kind(lib, "ingredient", "Butter", animal="dairy")
    b = kind(lib, "ingredient", "butter", animal="none")
    assert lib.resolve(lib.heads(b)[0]) == lib.heads(b)[0] and lib.resolve(lib.heads(a)[0]) == lib.heads(a)[0]
