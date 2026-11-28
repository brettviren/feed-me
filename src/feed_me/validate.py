"""Validation of feed-me documents: level 1 (JSON Schema) and level 2 (canonical form, structure).

Levels 3 (finalize) and 4 (publish) need a store and are not here.  See docs/design/schema.md section 10.
"""

import base64
import binascii
import re
from functools import cache

from jsonschema import Draft202012Validator
from jsonschema.exceptions import best_match, relevance
from referencing import Registry, Resource

from . import schema
from .canon import bid_of, check_canonical, normalize, vid_of
from .graph import check_graph
from .problem import Problem, pointer
from .units import UNITS


def _ecma(pattern: str) -> str:
    """ECMA-262 ``$`` matches only at the very end; Python's also matches before a final newline.  ``(?![\\s\\S])`` means
    "end of input" in both, so the schema files can keep the portable ``$`` and Python reads them in this form."""
    return re.sub(r"(?<!\\)\$", lambda m: "(?![\\s\\S])", pattern)


def _portable(node):
    """A copy of a schema document with every ``pattern`` made strict about the end of input."""
    if isinstance(node, dict):
        return {k: (_ecma(v) if k == "pattern" and isinstance(v, str) else _portable(v)) for k, v in node.items()}
    if isinstance(node, list):
        return [_portable(v) for v in node]
    return node


@cache
def _registry() -> Registry:
    docs = [_portable(d) for d in schema.json_documents().values()]
    return Registry().with_resources([(d["$id"], Resource.from_contents(d)) for d in docs])


@cache
def _validator(ref: str):
    return Draft202012Validator({"$ref": schema.BASE + ref}, registry=_registry())


def level1(instance, ref: str) -> list[Problem]:
    """Problems of ``instance`` against the schema ``ref`` (``final.json``, ``draft.json``, ``record.json``, ``line.json#/oneOf/0``)."""
    out: list[Problem] = []
    seen = set()
    for e in sorted(_validator(ref).iter_errors(instance), key=relevance):
        while e.context:
            e = best_match(e.context) or e
        p = Problem(1, pointer(e.absolute_path), e.message)
        if p not in seen:
            seen.add(p)
            out.append(p)
    # A failing branch of an allOf leaves its properties "unevaluated", which only repeats the real problem.
    real = [p for p in out if not p.message.startswith("Unevaluated properties")]
    return real or out


# ---- bodies ---------------------------------------------------------------------------------------------------------


def _first_difference(a, b, path=()):
    if type(a) is not type(b):
        return list(path)
    if isinstance(a, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b:
                return list(path) + [k]
            d = _first_difference(a[k], b[k], path + (k,))
            if d is not None:
                return d
        return None
    if isinstance(a, list):
        if len(a) != len(b):
            return list(path)
        for i, (x, y) in enumerate(zip(a, b, strict=True)):
            d = _first_difference(x, y, path + (i,))
            if d is not None:
                return d
        return None
    return None if a == b else list(path)


def check_body(body: dict, mode: str) -> list[Problem]:
    """Level 2 problems of a body that already passed level 1."""
    out = check_canonical(body)
    if mode == "final" and not out:
        where = _first_difference(body, normalize(body))
        if where is not None:
            out.append(Problem(2, pointer(where), "unordered collection is not sorted (normalize the body before hashing)"))
    t = body["type"]
    if t in ("recipe", "menu"):
        out += check_graph(body, final=(mode == "final"))
    if t == "ingredient":
        for unit in body.get("grams_per", {}):
            if UNITS.kind(unit) == "mass":
                out.append(Problem(2, pointer(["grams_per", unit]), f"{unit} is a mass unit and needs no conversion"))
    if t == "equipment":
        keys = [s["key"] for s in body.get("states", [])]
        for i, k in enumerate(keys):
            if keys.index(k) != i:
                out.append(Problem(2, pointer(["states", i, "key"]), f"state {k} declared twice"))
    return out


def validate_body(body, mode: str = "final") -> list[Problem]:
    """Levels 1 and 2 for a body.  ``mode`` is ``final`` or ``draft``."""
    ps = level1(body, "final.json" if mode == "final" else "draft.json")
    return ps or check_body(body, mode)


# ---- class P records ------------------------------------------------------------------------------------------------


def check_record(rec: dict) -> list[Problem]:
    """Level 2 problems of a class P record that already passed level 1."""
    out: list[Problem] = []
    t = rec["type"]
    if t == "user" and rec["id"] != rec["owner"]:
        out.append(Problem(2, "/owner", "a user owns itself (owner must equal id)"))
    for coll in ("members", "equipment", "supply", "items", "sources", "events", "notes"):
        seen: set[str] = set()
        for i, item in enumerate(rec.get(coll, [])):
            if item["eid"] in seen:
                out.append(Problem(2, pointer([coll, i, "eid"]), f"duplicate eid {item['eid']}"))
            seen.add(item["eid"])
    if t == "kitchen":
        equip = {i["eid"] for i in rec.get("equipment", [])}
        for i, item in enumerate(rec.get("supply", [])):
            if "where" in item and item["where"] not in equip:
                out.append(Problem(2, pointer(["supply", i, "where"]), "where must name an equipment item of this kitchen"))
    if t == "catalog":
        items = {i["eid"]: i for i in rec.get("items", [])}
        for i, item in enumerate(rec.get("items", [])):
            parent = item.get("parent")
            if parent is None:
                continue
            if parent not in items or items[parent]["kind"] != "folder":
                out.append(Problem(2, pointer(["items", i, "parent"]), "parent must be a folder of this catalog"))
                continue
            seen, cur = {item["eid"]}, parent
            while cur is not None:
                if cur in seen:
                    out.append(Problem(2, pointer(["items", i, "parent"]), "folders form a cycle"))
                    break
                seen.add(cur)
                cur = items[cur].get("parent") if cur in items else None
    if t == "shopping_list":
        sources = {s["eid"] for s in rec.get("sources", [])}
        for i, item in enumerate(rec.get("items", [])):
            for j, eid in enumerate(item.get("from", [])):
                if eid not in sources:
                    out.append(Problem(2, pointer(["items", i, "from", j]), "from must name a source of this list"))
    if t == "advisory" and rec["advice"] == "superseded" and "by" not in rec:
        out.append(Problem(2, "/by", "a superseded advisory names its successor"))
    if t == "equiv":
        if rec["method"] == "self" and rec["member"] != rec["canonical"]:
            out.append(Problem(2, "/canonical", "a self mapping has canonical equal to member"))
    return out


def validate_record(rec) -> list[Problem]:
    ps = level1(rec, "record.json")
    return ps or check_record(rec)


# ---- JSONL lines ----------------------------------------------------------------------------------------------------

_LINE_BRANCH = {"version": 0, "draft": 1, "record": 2, "blob": 3}


def validate_line(obj) -> list[Problem]:
    """Levels 1 and 2 for one exported object (a JSONL line)."""
    kind = obj.get("kind") if isinstance(obj, dict) else None
    if kind not in _LINE_BRANCH:
        return [Problem(1, "/kind", f"kind must be one of {', '.join(_LINE_BRANCH)}")]
    ps = level1(obj, f"line.json#/oneOf/{_LINE_BRANCH[kind]}")
    if ps:
        return ps
    if kind == "version":
        out = check_body(obj["body"], "final")
        if not out and obj["id"] != vid_of(obj["body"]):
            out.append(Problem(2, "/id", "id does not match the hash of the body"))
        return out
    if kind == "draft":
        out = check_body(obj["body"], "draft")
        if obj["lid"] != obj["body"]["lid"]:
            out.append(Problem(2, "/lid", "lid does not match the body's lid"))
        return out
    if kind == "record":
        return check_record(obj)
    try:
        data = base64.b64decode(obj["data"], validate=True)
    except binascii.Error:
        return [Problem(2, "/data", "not valid base64")]
    return [] if bid_of(data) == obj["bid"] else [Problem(2, "/bid", "bid does not match the hash of the data")]
