"""Golden vectors for search: what the Python engine answers for a list of queries over the fodder libraries.

``tests/vectors/search.json`` is read by the PWA's JavaScript tests, which must agree on the understood-as line, the warnings and
the *set* of hits with their derived facts (the order of keyword results may differ: the PWA scores with its own weights, see
docs/design/pwa.md 11).  This test fails when the engine's answers change without the file; ``UPDATE_VECTORS=1`` rewrites it.
"""

import json
import os
from pathlib import Path

import pytest

from feed_me import search
from feed_me.facts import KindReader
from feed_me.serve import open_library

HERE = Path(__file__).parent
FILE = HERE / "vectors" / "search.json"
DATA = HERE / "fodder" / "data"
IMPORT = HERE / "fodder" / "import" / "feed-me.jsonl"

LIBRARIES = {
    "ann": [DATA / "ann.jsonl"],
    "ben": [DATA / "ben.jsonl"],
    "import": [IMPORT],
}

QUERIES = {
    "ann": [
        "", "apple", "apple pie", "pie", '"olive oil"', "butter", "butter pan", "-butter", "apple -butter", "flour sugar",
        "tag:dessert", "-tag:dessert", "course:main", "course:dessert", "culture:american", "ingredient:flour", "ingredient:apple",
        "ingredient:apples", "-ingredient:butter", "ingredient:flour ingredient:butter", "equipment:oven", "-equipment:oven",
        "time<45m", "time<=2h", "time>=1h", "time:90", "time>30", "diet:vegan", "diet:vegetarian", "diet:pescatarian",
        "allergen:milk", "allergen:gluten", "in:Mine", "in:Desserts", "type:ingredient", "type:ingredient butter", "type:equipment",
        "type:equipment pan", "type:menu", "type:recipe type:menu", "apple ingredient:flour time<3h", "ingredient:nosuchthing",
        "diet:keto", "time<banana", "-time<5", "-course:main", "note:fast", "course:brunch", "tag:main", "nosuchword",
        "apple tag:dessert ingredient:flour equipment:oven time<1h diet:vegetarian",
    ],
    "ben": ["", "apple", "apples", "ingredient:apple", "ingredient:apples", "butter", "type:ingredient apple", "diet:vegetarian", "in:Mine"],
    "import": [
        "", "chicken", "soup", "bread", "salt", '"baking powder"', "ingredient:salt", "ingredient:flour -ingredient:egg", "equipment:oven",
        "time<30m", "time>2h", "tag:untimed", "-tag:untimed", "course:dessert", "diet:vegan", "type:ingredient salt", "type:equipment pot",
        "cake ingredient:sugar", "pie crust", "xyzzy", "ingredient:zzz soup",
    ],
}


def hit_row(lib, h):
    f = h.facts
    return {
        "vid": h.vid, "lid": h.lid, "type": h.type, "name": h.name, "why": sorted(h.why),
        "facts": None if f is None else {
            "total_time": f.total_time, "active_time": f.active_time, "steps": f.steps, "diet": f.diet, "declared": f.declared,
            "total": f.total, "animals": sorted(f.animals), "allergens": sorted(f.allergens),
            "ingredients": sorted({i.kind.name for i in f.ingredients}), "equipment": sorted({e.kind.name for e in f.equipment}),
            "portions": None if f.portions is None else str(f.portions),
        },
    }


def build() -> dict:
    out = {"libraries": {}}
    for lib_name, files in LIBRARIES.items():
        lib = open_library(jsonl=files)
        cases = []
        for text in QUERIES[lib_name]:
            q, parse_warnings = search.parse_query(text)
            r = search.search(lib, text, limit=100000)
            cases.append({
                "query": text, "understood": q.to_text(), "describe": q.describe(), "parts": [p for p, _ in q.parts()],
                "warnings": sorted(r.warnings), "total": r.total,
                "hits": sorted((hit_row(lib, h) for h in r.hits), key=lambda x: x["vid"]),
                "relaxed": [list(x) for x in r.relaxed],
            })
        out["libraries"][lib_name] = {"files": [str(p.relative_to(HERE)) for p in files], "uid": lib.uid, "cases": cases}
    return out


def test_vectors_match_the_engine():
    now = build()
    if os.environ.get("UPDATE_VECTORS"):
        FILE.write_text(json.dumps(now, indent=1, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    then = json.loads(FILE.read_text(encoding="utf-8"))
    assert now == then, "search answers changed: review the change, then UPDATE_VECTORS=1 uv run pytest tests/test_search_vectors.py"


def test_the_vectors_are_not_vacuous():
    v = json.loads(FILE.read_text(encoding="utf-8"))
    cases = [c for lib in v["libraries"].values() for c in lib["cases"]]
    assert sum(1 for c in cases if c["total"] > 0) > 25 and sum(1 for c in cases if c["total"] == 0) > 5
    assert any(c["warnings"] for c in cases) and any(c["relaxed"] for c in cases)
    assert any("uses ingredient" in w for c in cases for h in c["hits"] for w in h["why"])
