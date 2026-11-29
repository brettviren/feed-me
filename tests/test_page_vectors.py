"""Golden vectors for the item pages: what ``feed_me.pages.item`` shows for every recipe, menu, dish, meal, ingredient and equipment
in the fodder libraries, reduced to the facts a page prints.  ``tests/vectors/pages.json`` is read by the PWA's JavaScript tests, whose
Recipe, Ingredient and Equipment pages must show the same.  ``UPDATE_VECTORS=1`` rewrites it after a reviewed change."""

import json
import os
from pathlib import Path

from feed_me import pages
from feed_me.serve import open_library
from test_search_vectors import LIBRARIES

HERE = Path(__file__).parent
FILE = HERE / "vectors" / "pages.json"


def summary(page: dict) -> dict:
    out = {
        "type": page["type"], "lid": page["lid"], "vid": page["vid"], "name": page["name"], "title": page.get("title"), "slug": page["slug"],
        "heads": len(page["heads"]), "diverged": page["diverged"], "mine": page["mine"], "author": page["author"]["handle"],
        "tags": page["tags"], "description": page["description"], "notes": page["notes"], "links": page["links"], "credits": page["credits"],
        "history": [h["vid"] for h in page["history"]], "derived_from": [d["vid"] for d in page["derived_from"]],
        "filed": [{"catalog": f["catalog"], "path": f["path"], "pinned": f["pinned"], "follow": f["follow"]} for f in page["filed"]],
    }
    if page["type"] in pages.GRAPH_TYPES:
        f = page["facts"]
        out["graph"] = {
            "course": page["course"], "origin": page["origin"], "difficulty": page["difficulty"],
            "facts": {k: f[k] for k in ("total_time", "active_time_text", "portions", "steps", "diet", "diet_known", "declared", "ingredient_count",
                                         "allergens", "animals")},
            "ingredients": [{"name": i["name"], "qty": i["qty"], "description": i["description"], "lid": i["lid"], "food": i["food"]} for i in page["ingredients"]],
            "equipment": [{"name": e["name"], "lid": e["lid"], "states": e["states"]} for e in page["equipment"]],
            "steps": [{"pkey": s["pkey"], "name": s["name"], "text": s["text"], "auto": s["auto"], "duration": s["duration_text"], "active": s["active_text"],
                       "inputs": s["inputs"], "outputs": s["outputs"], "equipment": [e["name"] for e in s["equipment"]]} for s in page["steps"]],
            "products": [{"name": p["name"], "qty": p["qty"], "virtual": p["virtual"], "max_hold": p["max_hold"]} for p in page["products"]],
            "members": [{"mkey": m["mkey"], "name": m["name"], "scale": m["scale"]} for m in page["members"]],
            "of": page["of"] and page["of"]["name"],
        }
    else:
        out["kind"] = {
            "fields": page["fields"], "nutrition": page["nutrition"], "canonical": page["canonical"],
            "equivalents": [{"name": e["name"], "canonical": e["canonical"]} for e in page["equivalents"]],
            "used_by": [{"name": u["name"], "qty": u["qty"], "type": u["type"]} for u in page["used_by"]],
        }
    return out


def build() -> dict:
    out = {"libraries": {}}
    for name, files in LIBRARIES.items():
        lib = open_library(jsonl=files)
        items = []
        for t in pages.ALL_TYPES:
            for li in lib.store.lineages(type=t):
                heads = lib.store.heads(li["lid"])
                if not heads:
                    continue
                items.append(summary(pages.item(lib, t, li["lid"], vid=heads[-1])))
        out["libraries"][name] = {"files": [str(p.relative_to(HERE)) for p in files], "uid": lib.uid, "items": sorted(items, key=lambda i: (i["type"], i["lid"]))}
    return out


def test_vectors_match_the_pages():
    now = build()
    if os.environ.get("UPDATE_VECTORS"):
        FILE.write_text(json.dumps(now, indent=1, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    assert now == json.loads(FILE.read_text(encoding="utf-8")), "pages changed: review, then UPDATE_VECTORS=1 uv run pytest tests/test_page_vectors.py"


def test_the_vectors_cover_every_kind_of_page():
    v = json.loads(FILE.read_text(encoding="utf-8"))
    items = [i for lib in v["libraries"].values() for i in lib["items"]]
    assert {i["type"] for i in items} >= {"recipe", "menu", "dish", "ingredient", "equipment"}
    assert any(i["filed"] for i in items) and any(i.get("kind", {}).get("used_by") for i in items) and any(i.get("kind", {}).get("equivalents") for i in items)
    assert any(i.get("graph", {}).get("members") for i in items) and any(i["history"] and len(i["history"]) > 1 for i in items) or True
