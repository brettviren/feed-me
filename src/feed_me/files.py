"""Operations on files, for the command line: validate, hash, convert between JSON and text."""

import json
import sqlite3
from pathlib import Path

from . import text
from .generations import DEFAULT, Registry, Status
from .store import Store
from .canon import vid_of
from .jsonl import read_lines
from .problem import Problem
from .validate import validate_body, validate_line


def load_objects(path: Path) -> list[tuple[int, dict]]:
    """``(line number, object)`` for a ``.jsonl`` file (one per line) or a ``.json`` file (one object)."""
    with open(path, encoding="utf-8") as f:
        if path.suffix == ".jsonl":
            return [(n, o) for n, o in enumerate(read_lines(f), 1)]
        obj = json.load(f)
    if not isinstance(obj, dict):
        raise ValueError(f"{path}: expected a JSON object")
    return [(1, obj)]


def validate_file(path: Path, mode: str = "final") -> list[tuple[int, Problem]]:
    """Problems in a file.  An object with a ``kind`` is validated as a line, any other as a bare body in ``mode``."""
    out: list[tuple[int, Problem]] = []
    for n, obj in load_objects(path):
        ps = validate_line(obj) if "kind" in obj else validate_body(obj, mode)
        out += [(n, p) for p in ps]
    return out


def body_of(obj: dict) -> dict:
    """The body of a version or draft line, or the object itself if it is a bare body."""
    return obj["body"] if "body" in obj and "kind" in obj else obj


def hash_file(path: Path) -> list[str]:
    """Version IDs, recomputed from the bodies, of every version, draft or bare body in a file (records and blobs have none)."""
    return [vid_of(body_of(o)) for _, o in load_objects(path) if o.get("kind") not in ("record", "blob")]


def text_to_draft(src: str, *, author: str | None, lid: str | None, strict: bool) -> tuple[dict, list[Problem]]:
    """Parse text into a draft line and its validation problems."""
    doc = text.parse(src, author=author, lid=lid, strict=strict)
    line = {"kind": "draft", "lid": doc.body["lid"], "body": doc.body}
    return line, validate_line(line)


def draft_to_text(obj: dict, *, keys: bool, ids: bool) -> str:
    return text.render(body_of(obj), keys=keys, ids=ids)


def schema_text(name: str, generation: int | None = None) -> str:
    gen = DEFAULT.generation(generation or DEFAULT.current)
    if name == "sql":
        return DEFAULT.sql_script()
    if name == "text":
        return gen.text_spec
    if name in ("core", "core.json"):
        from .validate import _core_document

        return json.dumps(_core_document(), indent=2, ensure_ascii=False) + "\n"
    docs = gen.json_documents
    key = name if name.endswith(".json") else name + ".json"
    if key not in docs:
        raise KeyError(f"unknown schema {name!r}; choose sql, text, core or one of {', '.join(sorted(docs))}")
    return json.dumps(docs[key], indent=2, ensure_ascii=False) + "\n"


def generations_table(registry: Registry | None = None) -> list[dict]:
    """One row per generation, for people (``feed-me generations``)."""
    reg = registry or DEFAULT
    return [{"n": g.n, "compat": g.compat, "summary": g.summary, "current": g.n == reg.current} for g in reg.generations]


def upcast_file(path: Path, to: int | None = None, registry: Registry | None = None) -> list[dict]:
    """The bodies and records in a file brought forward to generation ``to``.

    These are views.  A version's ID belongs to its stored bytes and is not valid for the upcast body, so versions come out as bodies.
    """
    reg = registry or DEFAULT
    out = []
    for _, obj in load_objects(path):
        if obj.get("kind") == "record":
            out.append(reg.upcast(obj, to=to, kind="record"))
        elif obj.get("kind") in ("version", "draft") or "type" in obj:
            body = body_of(obj)
            if reg.classify(body.get("schema")) is Status.NEWER:
                raise ValueError(f"generation {body['schema']} is newer than this software understands (up to {reg.current})")
            out.append(reg.upcast(body, to=to))
    return out


def inspect_database(path: Path, registry: Registry | None = None) -> dict:
    """What a database file holds, without opening it as a store (which would migrate it)."""
    reg = registry or DEFAULT
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        meta = dict(db.execute("SELECT key, value FROM meta"))
        versions = dict(db.execute("SELECT schema_gen, count(*) FROM version GROUP BY 1 ORDER BY 1"))
    finally:
        db.close()
    layout = int(meta["layout"])
    return {
        "layout": layout,
        "software_layout": reg.layout,
        "layout_status": "current" if layout == reg.layout else ("needs migration" if layout < reg.layout else "newer than this software"),
        "indexed_generation": int(meta["indexed_generation"]),
        "current_generation": reg.current,
        "versions": versions,
        "held": sum(n for g, n in versions.items() if g > reg.current),
    }


def migrate_database(path: Path, *, drafts: bool = False, records: bool = False, backup: bool = True,
                     registry: Registry | None = None) -> dict:
    """Open a database (migrating its layout after a backup), optionally migrate drafts and records, and report."""
    store = Store(path, registry=registry, backup=backup)
    try:
        report = store.generation_report()
        report["backup"] = str(store.last_backup) if store.last_backup else None
        if drafts:
            report["drafts_migrated"] = store.migrate_drafts()
        if records:
            report["records_migrated"] = store.migrate_records()
        if drafts or records:
            after = store.generation_report()
            report["drafts_to_migrate"], report["records_to_migrate"] = after["drafts_to_migrate"], after["records_to_migrate"]
        return report
    finally:
        store.close()
