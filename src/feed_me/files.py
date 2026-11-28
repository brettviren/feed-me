"""Operations on files, for the command line: validate, hash, convert between JSON and text."""

import json
from pathlib import Path

from . import schema, text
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


def schema_text(name: str) -> str:
    if name == "sql":
        return schema.sql_script()
    if name == "text":
        return schema.text_format_spec()
    docs = schema.json_documents()
    key = name if name.endswith(".json") else name + ".json"
    if key not in docs:
        raise KeyError(f"unknown schema {name!r}; choose sql, text or one of {', '.join(sorted(docs))}")
    return json.dumps(docs[key], indent=2, ensure_ascii=False) + "\n"
