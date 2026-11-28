"""Access to the schema files shipped with the package: JSON Schema, SQL, text format, units."""

import json
from functools import cache
from importlib import resources

BASE = "https://feed-me.example/schema/1/"


def _dir():
    return resources.files(__package__)


@cache
def json_documents() -> dict[str, dict]:
    """All JSON Schema documents by file name (``body.json``, ...)."""
    out = {}
    for f in (_dir() / "json").iterdir():
        if f.name.endswith(".json"):
            out[f.name] = json.loads(f.read_text(encoding="utf-8"))
    return out


def sql_script() -> str:
    """The SQL schema (sqlite) as one script."""
    return (_dir() / "sql" / "feed-me.sql").read_text(encoding="utf-8")


def text_format_spec() -> str:
    """The text format specification (markdown with an EBNF grammar)."""
    return (_dir() / "text" / "format.md").read_text(encoding="utf-8")


def units_document() -> dict:
    return json.loads((_dir() / "units.json").read_text(encoding="utf-8"))
