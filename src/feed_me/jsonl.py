"""feed-me JSONL: one object per line, each valid against ``line.json`` (docs/design/schema.md section 8)."""

import json
from collections.abc import Iterable, Iterator
from typing import TextIO

from .problem import Problem
from .validate import validate_line


class JsonlError(ValueError):
    def __init__(self, line_no: int, message: str):
        super().__init__(f"line {line_no}: {message}")
        self.line_no = line_no


def dumps_line(obj: dict) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def write_lines(objs: Iterable[dict], out: TextIO) -> int:
    n = 0
    for obj in objs:
        out.write(dumps_line(obj) + "\n")
        n += 1
    return n


def read_lines(src: TextIO) -> Iterator[dict]:
    """Parse lines (blank lines skipped).  Raises :class:`JsonlError` on malformed JSON; validity is checked separately."""
    for n, raw in enumerate(src, 1):
        if not raw.strip():
            continue
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError as e:
            raise JsonlError(n, f"not JSON: {e.msg}") from e
        if not isinstance(obj, dict):
            raise JsonlError(n, "a line must be a JSON object")
        yield obj


def validate_lines(src: TextIO) -> list[tuple[int, Problem]]:
    """``(line number, problem)`` for every invalid line of a JSONL stream."""
    out: list[tuple[int, Problem]] = []
    for n, raw in enumerate(src, 1):
        if not raw.strip():
            continue
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError as e:
            out.append((n, Problem(1, "", f"not JSON: {e.msg}")))
            continue
        out += [(n, p) for p in validate_line(obj)]
    return out
