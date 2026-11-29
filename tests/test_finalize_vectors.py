"""Golden vectors for finalizing: what Python's plan says about the working copies in the fodder, before and after small edits.

``tests/vectors/finalize.json`` is read by the PWA's JavaScript tests (`tests/js/finalize.test.mjs`), which must make the same plan: the same problems in the same
words, and for each lineage the same action and the same version ID (so the same bytes).  A case names a fodder library and its user, a lineage, and edits to
make to its working copy first (a working copy is started from the current version when there is none).  This test fails when the plan changes without the
file; ``UPDATE_VECTORS=1`` rewrites it.
"""

import json
import os
from pathlib import Path

from feed_me.serve import open_library

HERE = Path(__file__).parent
FILE = HERE / "vectors" / "finalize.json"
LIBS = {"ann": ("ann", [HERE / "fodder" / "data" / "ann.jsonl"]), "ben": ("ben", [HERE / "fodder" / "data" / "ben.jsonl"])}
V = "sha256:" + "a" * 64
EDITS = [
    [], [["set", {"description": "Changed."}]], [["set", {"tags": ["zzz", "aaa"]}]], [["set", {"name": "Renamed"}]],
    [["retarget_first", {"unresolved": "mystery"}]], [["retarget_first", "99999999-9999-4999-8999-999999999999"]], [["retarget_first", V]],
    [["retarget_first", "$recipe"]],
]


def plan_of(lib, lid) -> dict:
    p = lib.plan_finalize(lid)
    return {"ok": p.ok, "problems": list(p.problems),
            "items": [{"lid": i.lid, "type": i.type, "name": i.name, "action": i.action, "vid": i.vid, "reason": i.reason, "own": i.own} for i in p.items]}


def build() -> list[dict]:
    out = []
    for key, (user, files) in LIBS.items():
        for edits in EDITS:
            lib = open_library(jsonl=files, user=user)
            lids = sorted({d["lid"] for d in lib.drafts()} | {li["lid"] for li in lib.own_lineages()})
            for lid in lids:
                if lib.slug_of(lid) is None and lib.draft(lid) is None:
                    continue
                if edits:
                    if lib.store.lineage(lid)["type"] == "dish":
                        continue
                    d = lib.revise(lid) if lib.store.heads(lid) or lib.draft(lid) else None
                    if d is None:
                        continue
                    for kind, arg in edits:
                        if kind == "set":
                            d.set(**arg)
                        else:  # retarget_first: point the first ingredient-bound food somewhere else ($recipe: some recipe lineage)
                            food = next((f for f in d.body.get("foods", []) if "ingredient" in f), None)
                            if food is None:
                                break
                            d.retarget(food["pkey"], next(li["lid"] for li in lib.store.lineages(type="recipe")) if arg == "$recipe" else arg)
                    lib.save(d)
                out.append({"lib": key, "lid": lid, "edits": edits, "plan": plan_of(lib, lid)})
    return out


def test_the_finalize_vectors_match_python():
    built = build()
    assert len(built) > 40
    actions = {i["action"] for c in built for i in c["plan"]["items"]}
    assert {"new", "revise", "unchanged"} <= actions or {"revise", "unchanged"} <= actions, actions
    assert any(c["plan"]["problems"] for c in built)
    if os.environ.get("UPDATE_VECTORS"):
        FILE.write_text(json.dumps(built, indent=1) + "\n")
    assert json.loads(FILE.read_text()) == built, "finalizing changed: run with UPDATE_VECTORS=1 and review the diff"
