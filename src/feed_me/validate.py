"""Validation of feed-me documents: level 1 (JSON Schema) and level 2 (canonical form, structure).

Objects are validated against the schema of the generation they were written at (docs/design/evolution.md section 6).  Level 2
structure rules are written for the current shape and run on the upcast copy of an older object.  An object of a newer generation
is accepted if its frozen core is valid (it is opaque to this software).

Levels 3 (finalize) and 4 (publish) need a store and are not here.  See docs/design/schema.md section 10.
"""

import base64
import binascii
import re

from jsonschema import Draft202012Validator
from jsonschema.exceptions import best_match, relevance
from referencing import Registry as RefRegistry
from referencing import Resource

from .canon import CanonError, bid_of, check_canonical, normalize, vid_of
from .generations import DEFAULT, Generation, Registry, Status
from .graph import check_graph
from .problem import Problem, pointer

CORE_BASE = "https://feed-me.example/schema/"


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


def _core_document() -> dict:
    from .generations import SCHEMA_ROOT
    import json

    return json.loads((SCHEMA_ROOT / "core.json").read_text(encoding="utf-8"))


def _validator(registry: Registry, gen: Generation | None, ref: str):
    """A cached validator for ``ref`` (a document name and optional fragment) of one generation, or of the core when ``gen`` is None."""
    key = (gen.n if gen else 0, ref)
    cache = registry._cache.setdefault("validators", {})
    if key not in cache:
        if gen is None:
            docs, base = [_core_document()], CORE_BASE
        else:
            docs, base = list(gen.json_documents.values()), gen.base
        portable = [_portable(d) for d in docs]
        res = RefRegistry().with_resources([(d["$id"], Resource.from_contents(d)) for d in portable]).crawl()
        cache[key] = Draft202012Validator({"$ref": base + ref}, registry=res)
    return cache[key]


def _problems(validator, instance) -> list[Problem]:
    out: list[Problem] = []
    seen = set()
    for e in sorted(validator.iter_errors(instance), key=relevance):
        while e.context:
            e = best_match(e.context) or e
        p = Problem(1, pointer(e.absolute_path), e.message)
        if p not in seen:
            seen.add(p)
            out.append(p)
    # A failing branch of an allOf leaves its properties "unevaluated", which only repeats the real problem.
    real = [p for p in out if not p.message.startswith("Unevaluated properties")]
    return real or out


def level1(instance, ref: str, registry: Registry | None = None, gen: int | None = None) -> list[Problem]:
    """Problems of ``instance`` against the schema ``ref`` of a generation (default: the current one)."""
    reg = registry or DEFAULT
    return _problems(_validator(reg, reg.generation(gen or reg.current), ref), instance)


def level1_core(instance, defn: str, registry: Registry | None = None) -> list[Problem]:
    """Problems of ``instance`` against the frozen core definition ``defn`` (``final_body``, ``version_line``, ...)."""
    return _problems(_validator(registry or DEFAULT, None, f"core.json#/$defs/{defn}"), instance)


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


def _upcast_problem(e: Exception) -> Problem:
    return Problem(2, "", f"cannot upcast to the current generation: {e}")


def check_body(body: dict, mode: str, registry: Registry | None = None) -> list[Problem]:
    """Level 2 problems of a body that already passed level 1 for its own generation.

    Canonical form and sort order are checked on the stored body (with its generation's sort rules).  Structure is checked on
    the body upcast to the current generation, so paths in structural problems refer to the current shape.
    """
    reg = registry or DEFAULT
    out = check_canonical(body)
    if mode == "final" and not out:
        where = _first_difference(body, normalize(body, reg))
        if where is not None:
            out.append(Problem(2, pointer(where), "unordered collection is not sorted (normalize the body before hashing)"))
    try:
        cur = reg.upcast(body) if body["schema"] < reg.current else body
    except Exception as e:  # an upcaster is code written for valid input; report, do not crash a reader
        return out + [_upcast_problem(e)]
    t = cur["type"]
    if t in ("recipe", "menu"):
        out += check_graph(cur, final=(mode == "final"))
    if t == "ingredient":
        units = reg.current_generation.units
        for unit in cur.get("grams_per", {}):
            if units.kind(unit) == "mass":
                out.append(Problem(2, pointer(["grams_per", unit]), f"{unit} is a mass unit and needs no conversion"))
    if t == "equipment":
        keys = [s["key"] for s in cur.get("states", [])]
        for i, k in enumerate(keys):
            if keys.index(k) != i:
                out.append(Problem(2, pointer(["states", i, "key"]), f"state {k} declared twice"))
    return out


def accept_body(body, mode: str = "final", registry: Registry | None = None) -> tuple[Status, list[Problem]]:
    """Levels 1 and 2 for a body of any generation, and how this software sees it.

    Current and old bodies are validated against their own generation's schema, then structurally.  A newer body is accepted
    when its frozen core is valid (it is opaque: stored and relayed, never interpreted).
    """
    reg = registry or DEFAULT
    if not isinstance(body, dict):
        return Status.BAD, [Problem(1, "", f"a body must be an object, not {type(body).__name__}")]
    if "schema" not in body:
        return Status.BAD, [Problem(1, "", "'schema' is a required property")]
    st = reg.classify(body["schema"])
    if st is Status.BAD:
        return st, [Problem(1, "/schema", "schema must be a positive integer")]
    if st is Status.NEWER:
        return st, level1_core(body, "final_body" if mode == "final" else "draft_body", reg)
    ps = level1(body, "final.json" if mode == "final" else "draft.json", reg, body["schema"])
    return st, ps or check_body(body, mode, reg)


def validate_body(body, mode: str = "final", registry: Registry | None = None) -> list[Problem]:
    """Levels 1 and 2 for a body this software can interpret (current or older).  A newer body is a problem here;
    use :func:`accept_body` to receive it as opaque."""
    reg = registry or DEFAULT
    st, ps = accept_body(body, mode, reg)
    if st is Status.NEWER and not ps:
        return [Problem(1, "/schema", f"generation {body['schema']} is newer than this software understands (up to {reg.current})")]
    return ps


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


# ---- JSONL lines ----------------------------------------------------------------------------------------------------

_LINE_BRANCH = {"version": 0, "draft": 1, "record": 2, "blob": 3}


def accept_record(rec, registry: Registry | None = None) -> tuple[Status, list[Problem]]:
    """Levels 1 and 2 for a class P record of any generation (a record without ``schema`` is generation 1)."""
    reg = registry or DEFAULT
    if not isinstance(rec, dict):
        return Status.BAD, [Problem(1, "", "a record must be an object")]
    st = reg.classify(rec.get("schema", 1))
    if st is Status.BAD:
        return st, [Problem(1, "/schema", "schema must be a positive integer")]
    if st is Status.NEWER:
        return st, level1_core(rec, "record", reg)
    gen = rec.get("schema", 1)
    ps = level1(rec, "record.json", reg, gen)
    if ps:
        return st, ps
    try:
        cur = reg.upcast(rec, kind="record") if st is Status.OLD else rec
    except Exception as e:
        return st, [_upcast_problem(e)]
    return st, check_record(cur)


def validate_record(rec, registry: Registry | None = None) -> list[Problem]:
    reg = registry or DEFAULT
    st, ps = accept_record(rec, reg)
    if st is Status.NEWER and not ps:
        return [Problem(1, "/schema", f"generation {rec['schema']} is newer than this software understands (up to {reg.current})")]
    return ps


def accept_line(obj, registry: Registry | None = None) -> tuple[Status, list[Problem]]:
    """Levels 1 and 2 for one exported object (a JSONL line) of any generation, and its status."""
    reg = registry or DEFAULT
    kind = obj.get("kind") if isinstance(obj, dict) else None
    if kind not in _LINE_BRANCH:
        return Status.BAD, [Problem(1, "/kind", f"kind must be one of {', '.join(_LINE_BRANCH)}")]
    branch = _LINE_BRANCH[kind]
    if kind == "blob":
        ps = level1(obj, f"line.json#/oneOf/{branch}", reg)
        if ps:
            return Status.CURRENT, ps
        try:
            data = base64.b64decode(obj["data"], validate=True)
        except binascii.Error:
            return Status.CURRENT, [Problem(2, "/data", "not valid base64")]
        return Status.CURRENT, [] if bid_of(data) == obj["bid"] else [Problem(2, "/bid", "bid does not match the hash of the data")]
    if kind == "record":
        return accept_record(obj, reg)
    body = obj.get("body")
    gen = reg.generation_of(body) if isinstance(body, dict) else None
    st = reg.classify(gen) if gen is not None else Status.BAD
    if st is Status.NEWER:
        ps = level1_core(obj, "version_line" if kind == "version" else "draft_line", reg)
        if not ps and kind == "version":  # opaque, but its identity is still checkable: the ID form does not depend on the generation
            try:
                if vid_of(obj["body"]) != obj["id"]:
                    ps = [Problem(2, "/id", "id does not match the hash of the body")]
            except CanonError as e:
                ps = [Problem(2, "/body", f"body has no canonical form: {e}")]
        return st, ps
    if st is Status.BAD:
        # let the current schema report what is wrong with a body whose generation is unusable
        return st, level1(obj, f"line.json#/oneOf/{branch}", reg) or [Problem(1, "/body/schema", "schema must be a positive integer")]
    ps = level1(obj, f"line.json#/oneOf/{branch}", reg, gen)
    if ps:
        return st, ps
    if kind == "version":
        out = check_body(obj["body"], "final", reg)
        if not out and obj["id"] != vid_of(obj["body"]):
            out.append(Problem(2, "/id", "id does not match the hash of the body"))
        return st, out
    out = check_body(obj["body"], "draft", reg)
    if obj["lid"] != obj["body"]["lid"]:
        out.append(Problem(2, "/lid", "lid does not match the body's lid"))
    return st, out


def validate_line(obj, registry: Registry | None = None) -> list[Problem]:
    """Levels 1 and 2 for a line this software can interpret; a line of a newer generation is reported (see :func:`accept_line`)."""
    reg = registry or DEFAULT
    st, ps = accept_line(obj, reg)
    if st is Status.NEWER and not ps:
        gen = obj["body"]["schema"] if "body" in obj else obj.get("schema")
        return [Problem(1, "/schema", f"generation {gen} is newer than this software understands (up to {reg.current})")]
    return ps
