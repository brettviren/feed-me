"""The shopping-list derivation (docs/design/derived-plans.md 4): units, supply, staples, aisles, refresh and applying, and the golden vectors for the PWA."""

import json
import os
from fractions import Fraction
from pathlib import Path

from feed_me import shopping as sh

VECTORS = Path(__file__).parent / "vectors" / "list.json"


def d(ingredient, v, u, source="s1", name=None, aisle="baking", **extra):
    return {"ingredient": f"sha256:{ingredient:0<64}", "lid": f"lid-{ingredient}", "name": name or ingredient.title(), "aisle": aisle, "qty": {"v": v, "u": u}, "source": source, **extra}


def have(ingredient, v, u, eid="e1"):
    return {"eid": eid, "ingredient": f"sha256:{ingredient:0<64}", "qty": {"v": v, "u": u}}


FLOUR = {"density": "0.53", "grams_per": {"cup": "125"}}

DERIVE = {
    "flour: grams, a cup by grams_per, tablespoons by density, less the supply": (
        [d("flour", "250", "g", "pie", **FLOUR), d("flour", "1", "cup", "tart", **FLOUR), d("flour", "2", "tbsp", "tart", **FLOUR)], [have("flour", "100", "g")], ["produce", "baking"]),
    "the same unit adds up, and sources are listed once": ([d("salt", "1", "tsp", "a"), d("salt", "2", "tsp", "b"), d("salt", "1", "tsp", "a")], [], []),
    "mass converts to mass and volume to volume with no density": ([d("milk", "1", "l", "a", aisle="dairy"), d("milk", "250", "ml", "b", aisle="dairy")], [], []),
    "mass and volume of something with no density are two lines": ([d("oil", "1", "cup", "a"), d("oil", "50", "g", "b")], [], []),
    "a count and a mass meet through grams_per": ([d("egg", "2", "each", "a", grams_per={"each": "50"}), d("egg", "100", "g", "b", grams_per={"each": "50"})], [], []),
    "a count with no weight stays its own line": ([d("egg", "2", "each", "a"), d("egg", "100", "g", "b")], [], []),
    "supply that covers": ([d("sugar", "200", "g")], [have("sugar", "1", "kg")], []),
    "supply in another unit is converted when it can be": ([d("sugar", "2", "cup", **{"density": "0.85"})], [have("sugar", "100", "g")], []),
    "supply in a unit that cannot be compared is noted, not guessed": ([d("egg", "6", "each")], [have("egg", "200", "g")], []),
    "a leftover line is reduced by supply in its own unit": ([d("egg", "6", "each", "a"), d("egg", "100", "g", "b")], [have("egg", "2", "each")], []),
    "a staple is asked for only when the kitchen has none": ([d("salt", "1", "tsp", staple=True), d("pepper", "1", "tsp", staple=True)], [have("salt", "1", "tsp")], []),
    "aisles follow the store, then the vocabulary; names ignore case and accents": (
        [d("apple", "3", "each", aisle="produce", name="apple"), d("eclair", "1", "each", aisle="bakery", name="Éclair"), d("milk", "1", "l", aisle="dairy"),
         d("zucchini", "2", "each", aisle="produce", name="Zucchini"), d("nori", "1", "each", aisle="international"), d("tin", "1", "each", aisle="canned")],
        [], ["dairy", "produce"]),
    "a need is rounded up at three places": ([d("rice", "1", "cup", **{"density": "0.7"}), d("rice", "0.3333333333", "cup")], [], []),
    "a recipe's quantity with many decimals converts exactly": ([d("butter", "1", "oz"), d("butter", "1", "lb")], [], []),
}

REFRESH = {
    "new, changed, gone, unchanged, manual and removed": (
        [{"eid": "1", "lid": "lid-a", "qty": {"v": "1", "u": "g"}, "from": ["s"]}, {"eid": "2", "lid": "lid-b", "qty": {"v": "5", "u": "g"}, "from": ["s"]},
         {"eid": "3", "lid": "lid-c", "qty": {"v": "5", "u": "g"}, "from": ["s"]}, {"eid": "4", "lid": "lid-d", "qty": {"v": "1", "u": "g"}, "manual": True},
         {"eid": "5", "lid": "lid-e", "qty": {"v": "1", "u": "g"}, "from": ["s"], "deleted": True}, {"eid": "6", "lid": "lid-g", "qty": {"v": "9", "u": "g"}, "from": ["s"], "manual": True}],
        [{"lid": "lid-a", "qty": {"v": "1", "u": "g"}, "from": ["s"]}, {"lid": "lid-b", "qty": {"v": "6", "u": "g"}, "from": ["s"]}, {"lid": "lid-f", "qty": {"v": "2", "u": "g"}, "from": ["t"]},
         {"lid": "lid-e", "qty": {"v": "1", "u": "g"}, "from": ["s"]}, {"lid": "lid-g", "qty": {"v": "2", "u": "g"}, "from": ["s"]}]),
}

APPLY = {
    "adds to what is there, converting, and makes new ones": (
        [have("flour", "500", "g", "e1"), have("milk", "1", "l", "e2")],
        [d("flour", "1", "cup", **FLOUR), d("flour", "100", "g", **FLOUR), d("milk", "250", "ml"), d("yeast", "7", "g"), d("yeast", "3", "g")]),
    "a unit that cannot be added becomes its own supply item": ([have("egg", "6", "each", "e1")], [d("egg", "100", "g")]),
}


def build():
    return {
        "derive": [{"name": n, "demands": a, "supply": b, "aisles": c, "result": sh.derive(a, b, c)} for n, (a, b, c) in DERIVE.items()],
        "refresh": [{"name": n, "stored": a, "derived": b, "result": sh.refresh(a, b)} for n, (a, b) in REFRESH.items()],
        "apply": [{"name": n, "supply": a, "checked": b, "result": sh.apply_to_supply(a, b)} for n, (a, b) in APPLY.items()],
    }


def test_the_flour_example_of_the_design():
    r = sh.derive(*DERIVE["flour: grams, a cup by grams_per, tablespoons by density, less the supply"])
    assert [(i["qty"], i["from"]) for i in r["items"]] == [({"v": "290.674", "u": "g"}, ["pie", "tart"])]


def test_conversion_is_exact():
    ing = {"density": "0.5", "grams_per": {"each": "60"}}
    assert sh.convert(Fraction(2), "cup", "ml", ing) == Fraction("473.176473")
    assert sh.convert(Fraction(1), "lb", "oz", ing) == Fraction("453.59237") / Fraction("28.349523125")
    assert sh.convert(Fraction(1), "each", "g", ing) == 60 and sh.convert(Fraction(1), "each", "g", {}) is None
    assert sh.convert(Fraction(120), "g", "each", ing) == 2 and sh.convert(Fraction(1), "cup", "g", {}) is None


def test_decimal_rounding():
    assert sh.decimal(Fraction(1, 3), 3, up=True) == "0.334" and sh.decimal(Fraction(2), 3, up=True) == "2" and sh.decimal(Fraction(5, 2), 3, up=True) == "2.5"
    assert sh.decimal(Fraction(1, 3), 6, up=False) == "0.333333" and sh.decimal(Fraction(5, 10**7), 6, up=False) == "0.000001" and sh.decimal(Fraction(0), 6, up=False) == "0"


def test_the_properties():
    for name, (demands, supply, aisles) in DERIVE.items():
        r = sh.derive(demands, supply, aisles)
        for item in r["items"]:
            assert Fraction(item["qty"]["v"]) > 0 and item["from"] == sorted(set(item["from"]))
        assert sh.derive(list(demands), list(supply), list(aisles)) == r


def test_refresh_keeps_manual_and_removed_items_out_of_it():
    r = sh.refresh(*REFRESH["new, changed, gone, unchanged, manual and removed"])
    assert [i["lid"] for i in r["add"]] == ["lid-f"] and [c["new"]["lid"] for c in r["change"]] == ["lid-b"]
    assert [i["eid"] for i in r["gone"]] == ["3"] and [i["eid"] for i in r["same"]] == ["1"]


def test_applying_to_the_supply():
    r = sh.apply_to_supply(*APPLY["adds to what is there, converting, and makes new ones"])
    assert r == [{"eid": "e1", "ingredient": "sha256:" + "flour".ljust(64, "0"), "qty": {"v": "725", "u": "g"}}, {"eid": "e2", "ingredient": "sha256:" + "milk".ljust(64, "0"), "qty": {"v": "1.25", "u": "l"}},
                 {"eid": None, "ingredient": "sha256:" + "yeast".ljust(64, "0"), "qty": {"v": "10", "u": "g"}}]


def test_the_list_vectors_match_python():
    built = build()
    assert any(v["result"]["notes"] for v in built["derive"]) and any(v["result"]["covered"] for v in built["derive"])
    if os.environ.get("UPDATE_VECTORS"):
        VECTORS.write_text(json.dumps(built, indent=1) + "\n")
    assert json.loads(VECTORS.read_text()) == built, "the list derivation changed: run with UPDATE_VECTORS=1 and review the diff"
