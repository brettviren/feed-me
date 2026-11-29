"""Golden vectors for validation: what the Python validator says about bodies taken from the fodder and then damaged in many ways.

``tests/vectors/validate.json`` is read by the PWA's JavaScript tests (`tests/js/validate.test.mjs`).  A case names a body in a fodder file (the nth
version or draft line), the damage to do to it (`delete`, `set` or `append` at a path) and the mode, and says what Python answered: whether it is valid,
which levels the problems are at, and for a level 2 failure every `[path, message]` (the JavaScript must say the same words: they are what the editor's
checker shows).  Level 1 messages are each validator's own and only the verdict is compared.  The test fails when Python's answers change without the file;
``UPDATE_VECTORS=1`` rewrites it.
"""

import copy
import json
import os
from pathlib import Path

from feed_me.validate import validate_body

HERE = Path(__file__).parent
FILE = HERE / "vectors" / "validate.json"
DATA = HERE / "fodder" / "data"
FILES = {"ann": DATA / "ann.jsonl", "ben": DATA / "ben.jsonl", "import": HERE / "fodder" / "import" / "feed-me.jsonl"}


def lines(lib: str, kind: str) -> list[dict]:
    return [r for r in (json.loads(l) for l in FILES[lib].read_text().splitlines() if l) if r.get("kind") == kind]


def walk(node, path=()):
    yield path, node
    if isinstance(node, dict):
        for k, v in node.items():
            yield from walk(v, path + (k,))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from walk(v, path + (i,))


def at(body, path):
    for p in path:
        body = body[p]
    return body


def wrong(v):
    return {str: 123, int: "x", bool: "yes", list: {}, dict: []}[type(v)]


def apply(body: dict, op: list) -> dict:
    b = copy.deepcopy(body)
    kind, path = op[0], op[1]
    if kind == "delete":
        parent = at(b, path[:-1])
        del parent[path[-1]]
    elif kind == "set":
        if path:
            at(b, path[:-1])[path[-1]] = op[2]
        else:
            b = op[2]
    elif kind == "append":
        at(b, path[:-1]).setdefault(path[-1], []).append(op[2])   # a list that is not there yet is made
    return b


def structural_ops(body: dict) -> list[list]:
    """Damage to every top-level field and to the first two parts of each collection."""
    ops = []
    for k, v in body.items():
        ops.append(["delete", [k]])
        if type(v) in (str, int, bool, list, dict):
            ops.append(["set", [k], wrong(v)])
    ops.append(["set", ["extra"], 1])
    for coll in ("foods", "steps", "members"):
        for i, item in enumerate(body.get(coll, [])[:2]):
            for k, v in item.items():
                ops.append(["delete", [coll, i, k]])
                if type(v) in (str, int, bool, list, dict):
                    ops.append(["set", [coll, i, k], wrong(v)])
            ops.append(["set", [coll, i, "extra"], "x"])
    return ops


def semantic_ops(body: dict) -> list[list]:
    ops = [
        ["set", ["name"], "é"], ["set", ["name"], "trailing "], ["set", ["name"], None], ["set", ["description"], 1.5], ["set", ["schema"], 2],
        ["set", ["schema"], "1"], ["set", ["type"], "pie"], ["set", ["lid"], "not-a-uuid"], ["set", ["tags"], ["b", "a"]], ["set", ["tags"], ["Bad Tag"]],
        ["set", ["course"], ["zzz"]], ["set", ["prev"], ["b", "a"]],
    ]
    foods, steps = body.get("foods", []), body.get("steps", [])
    if len(foods) > 1:
        ops += [["set", ["foods", 1, "pkey"], foods[0]["pkey"]], ["set", ["foods", 0, "pkey"], "UPPER"], ["set", ["foods"], list(reversed(foods))]]
    if foods:
        ops += [["set", ["foods", 0, "virtual"], True], ["set", ["foods", 0, "qty"], {"v": "1", "u": "portion"}], ["set", ["foods", 0, "qty"], {"v": "-1", "u": "g"}],
                ["set", ["foods", 0, "nutrition"], {"kcal": "1"}], ["set", ["foods", 0, "holds"], ["zzzzzzzz"]], ["delete", ["foods", 0, "pkey"]]]
    if steps:
        s0 = steps[0]
        ops += [
            ["append", ["steps", 0, "in"], "zzzzzzzz"], ["append", ["steps", 0, "in"], s0["pkey"]], ["append", ["steps", 0, "out"], s0["pkey"]],
            ["append", ["steps", 0, "in"], "abcdefgh.ijklmnop"], ["set", ["steps", 0, "active"], s0["duration"] + 1], ["set", ["steps", 0, "duration"], -1],
            ["set", ["steps", 0, "loads"], {"zzzzzzzz": 1}], ["set", ["steps"], []], ["delete", ["steps"]], ["set", ["steps"], list(reversed(steps))],
            ["append", ["steps", 0, "equipment"], {"akey": "qqqqqqqq", "equipment": "11111111-1111-4111-8111-111111111111"}],
        ]
        if s0.get("out"):
            ops += [["append", ["steps", 0, "in"], s0["out"][0]]]                       # a step that eats what it makes: a cycle
            if len(steps) > 1:
                ops += [["append", ["steps", 1, "out"], s0["out"][0]], ["append", ["steps", 1, "in"], s0["out"][0]]]  # two producers, two consumers
        if s0.get("equipment"):
            ops += [["set", ["steps", 0, "equipment", 0, "akey"], steps[-1]["pkey"]]]
    if body["type"] == "ingredient":
        ops += [["set", ["grams_per"], {"g": "1"}], ["set", ["grams_per"], {"cup": "120"}], ["set", ["animal"], "fish"]]
    if body["type"] == "equipment":
        ops += [["set", ["states"], [{"key": "temp_c", "unit": "c"}, {"key": "temp_c", "unit": "c"}]]]
    if body["type"] == "menu":
        ops += [["set", ["members"], []], ["append", ["steps", 0, "out"], "abcdefgh.ijklmnop"]]
    return ops


def cases() -> list[dict]:
    out = []
    for lib in FILES:
        for kind, mode in (("version", "final"), ("draft", "draft")):
            seen = set()
            for n, line in enumerate(lines(lib, kind)):
                body = line["body"]
                sig = (body["type"], len(body.get("steps", [])) > 2)
                if sig in seen and not (lib == "ann"):
                    continue
                seen.add(sig)
                out.append({"lib": lib, "kind": kind, "n": n, "mode": mode, "ops": []})
                if lib != "ann" and kind == "draft":
                    continue
                for op in structural_ops(body) + semantic_ops(body):
                    out.append({"lib": lib, "kind": kind, "n": n, "mode": mode, "ops": [op]})
    # a final-mode check of a draft's body shape and a draft-mode check of a final body
    for lib in ("ann",):
        for n, line in enumerate(lines(lib, "version")[:8]):
            out.append({"lib": lib, "kind": "version", "n": n, "mode": "draft", "ops": []})
        for n, line in enumerate(lines(lib, "draft")[:8]):
            out.append({"lib": lib, "kind": "draft", "n": n, "mode": "final", "ops": []})
    return out


def answer(case: dict) -> dict:
    body = lines(case["lib"], case["kind"])[case["n"]]["body"]
    for op in case["ops"]:
        body = apply(body, op)
    problems = validate_body(body, case["mode"])
    levels = sorted({p.level for p in problems})
    res = {"ok": not problems, "levels": levels}
    if levels == [2]:
        res["level2"] = [[p.path, p.message] for p in problems]
    return res


def build() -> list[dict]:
    return [{**c, "expect": answer(c)} for c in cases()]


def test_the_validation_vectors_match_python():
    built = build()
    assert len(built) > 400
    assert any(c["expect"]["ok"] for c in built) and any(c["expect"]["levels"] == [1] for c in built) and any(c["expect"]["levels"] == [2] for c in built)
    if os.environ.get("UPDATE_VECTORS"):
        FILE.write_text(json.dumps(built, indent=0, separators=(",", ":")) + "\n")
    assert json.loads(FILE.read_text()) == built, "validation changed: run with UPDATE_VECTORS=1 and review the diff"
