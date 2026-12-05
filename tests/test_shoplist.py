"""Shopping lists in the library: sources to items, supply subtracted, refresh, edit, apply (docs/design/derived-plans.md 4)."""

from fractions import Fraction

from feed_me import shoplist
from feed_me.serve import open_library
from feed_me.validate import validate_record
from pathlib import Path

ANN = Path(__file__).parent / "fodder" / "data" / "ann.jsonl"


def lib_and_kitchen(supply=()):
    lib = open_library(jsonl=[ANN], user="ann")
    env = lib.env
    k = {"kind": "record", "type": "kitchen", "id": env.uuid(), "owner": lib.uid, "created": env.now(), "stamp": env.stamp(), "name": "Home",
         "members": [{"eid": env.uuid(), "stamp": env.stamp(), "uid": lib.uid, "role": "owner"}], "supply": []}
    for name, v, u in supply:
        lid = next(li["lid"] for li in lib.store.lineages(type="ingredient") if lib.name_of(li["lid"]) == name)
        k["supply"].append({"eid": env.uuid(), "stamp": env.stamp(), "ingredient": {"lid": lid, "vid": lib.store.heads(lid)[-1]}, "qty": {"v": v, "u": u}})
    lib.store.put_record(k)
    return lib, k


def lid_of(lib, name, type_="recipe"):
    return next(li["lid"] for li in lib.store.lineages(type=type_) if lib.name_of(li["lid"]) == name)


def lines(lib, rec):
    return {(lib.name_of(i["ingredient"]["lid"]), i["qty"]["u"]): i["qty"]["v"] for i in rec.get("items", []) if not i.get("deleted")}


def test_a_list_for_a_recipe_at_a_scale_is_valid_and_scaled():
    lib, k = lib_and_kitchen()
    one = shoplist.make_list(lib, "One", [(lid_of(lib, "Apple pie"), None)])
    two = shoplist.make_list(lib, "Two", [(lid_of(lib, "Apple pie"), "2")])
    assert validate_record(one) == [] and validate_record(two) == []
    a, b = lines(lib, one), lines(lib, two)
    assert a.keys() == b.keys() and a
    for key in a:
        assert Fraction(b[key]) == 2 * Fraction(a[key])


def test_the_supply_is_subtracted_and_a_covered_ingredient_disappears():
    lib, k = lib_and_kitchen([("Flour", "100", "g"), ("Sugar", "10", "kg")])
    plain = shoplist.make_list(lib, "x", [(lid_of(lib, "Apple pie"), None)])
    rec = shoplist.make_list(lib, "Pie", [(lid_of(lib, "Apple pie"), None)], kitchen=k)
    assert rec["kitchen"] == k["id"] and validate_record(rec) == []
    p, r = lines(lib, plain), lines(lib, rec)
    assert ("Sugar", "g") in p and ("Sugar", "g") not in r
    assert Fraction(p[("Flour", "g")]) - Fraction(r[("Flour", "g")]) == 100


def test_a_menu_lists_its_members_ingredients_with_their_multipliers():
    lib, k = lib_and_kitchen()
    menu = shoplist.make_list(lib, "Dinner", [(lid_of(lib, "Dinner", "menu"), None)])
    pie = shoplist.make_list(lib, "Pie", [(lid_of(lib, "Apple pie"), None)])
    assert set(lines(lib, pie)) <= set(lines(lib, menu)) and len(lines(lib, menu)) > len(lines(lib, pie))
    assert Fraction(lines(lib, menu)[("Flour", "g")]) == 2 * Fraction(lines(lib, pie)[("Flour", "g")]), "the menu cooks the pie twice"


def test_refresh_shows_the_difference_and_keeps_checks():
    lib, k = lib_and_kitchen()
    rec = shoplist.make_list(lib, "Pie", [(lid_of(lib, "Apple pie"), None)])
    first = rec["items"][0]
    shoplist.edit_item(lib, rec, first["eid"], checked_by=lib.uid)
    rec = lib.store.get_record(rec["id"])
    assert shoplist.refresh_list(lib, rec, kitchen=k)["add"] == [] and shoplist.refresh_list(lib, rec, kitchen=k)["change"] == []
    rec2 = {**rec, "sources": [{**rec["sources"][0], "scale": "2"}], "stamp": lib.env.stamp()}
    lib.store.put_record(rec2)
    diff = shoplist.refresh_list(lib, rec2, kitchen=k)
    assert len(diff["change"]) == len(rec["items"]) and diff["add"] == []
    shoplist.refresh_list(lib, rec2, kitchen=k, apply=True)
    after = lib.store.get_record(rec["id"])
    mine = next(i for i in after["items"] if i["eid"] == first["eid"])
    assert mine["checked"]["by"] == lib.uid and Fraction(mine["qty"]["v"]) == 2 * Fraction(first["qty"]["v"]) and validate_record(after) == []


def test_editing_makes_an_item_manual_and_removing_keeps_it_removed():
    lib, k = lib_and_kitchen()
    rec = shoplist.make_list(lib, "Pie", [(lid_of(lib, "Apple pie"), "1")])
    a, b = rec["items"][0], rec["items"][1]
    rec = shoplist.edit_item(lib, rec, a["eid"], qty={"v": "9", "u": a["qty"]["u"]})
    rec = shoplist.edit_item(lib, rec, b["eid"], remove=True)
    rec = lib.store.get_record(rec["id"])
    diff = shoplist.refresh_list(lib, rec, kitchen=k, apply=True)
    after = {i["eid"]: i for i in lib.store.get_record(rec["id"])["items"]}
    assert after[a["eid"]]["qty"]["v"] == "9" and after[a["eid"]]["manual"] and after[b["eid"]].get("deleted")
    assert diff["add"] == [] and diff["change"] == [], "neither the edited nor the removed item comes back"


def test_done_shopping_adds_checked_items_to_the_supply():
    lib, k = lib_and_kitchen([("Flour", "100", "g")])
    rec = shoplist.make_list(lib, "Pie", [(lid_of(lib, "Apple pie"), None)], kitchen=k)
    for i in rec["items"]:
        rec = shoplist.edit_item(lib, rec, i["eid"], checked_by=lib.uid)
    rec = lib.store.get_record(rec["id"])
    need = lines(lib, rec)
    k2 = shoplist.apply_list(lib, rec, k)
    assert validate_record(k2) == [] and lib.store.get_record(rec["id"])["applied_at"]
    flour = next(s for s in k2["supply"] if lib.name_of(s["ingredient"]["lid"]) == "Flour")
    assert Fraction(flour["qty"]["v"]) == 100 + Fraction(need[("Flour", "g")])
    assert len(k2["supply"]) > 1, "ingredients the kitchen did not have are new supply items"
    again = shoplist.make_list(lib, "Again", [(lid_of(lib, "Apple pie"), None)], kitchen=k2)
    assert again.get("items") is None, "the kitchen now has everything"


def test_a_source_that_cannot_be_read_is_skipped_and_said():
    lib, k = lib_and_kitchen()
    d, skipped = shoplist.demands(lib, [{"eid": "s1", "target": {"lid": "99999999-9999-4999-8999-999999999999"}}], [lib.uid])
    assert d == [] and skipped == [{"source": "s1", "reason": "not on this device"}]
