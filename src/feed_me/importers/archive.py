"""Reader for Open Recipe Archive collections (``collections/<name>/recipes.jsonl``).

Each line is one recipe: metadata (title, slug, collection, culture, author, source book, URL, year, license, tags) and a Markdown
``body`` with exactly two sections, ``## Ingredients`` (a ``-`` list) and ``## Directions`` (a numbered list)::

    {"title": "Almond Cakes", "slug": "almond-cakes-3", "collection": "japanese-kitchen", "culture": "japan",
     "body": "## Ingredients\\n\\n- two eggs\\n\\n## Directions\\n\\n1. Mix.\\n2. Bake.", ...}

Ingredient lines are free prose ("one and one half cupfuls of powdered sugar"), read by :func:`amounts.split_amount`.
"""

import json
import re
from collections.abc import Iterable, Iterator
from pathlib import Path

from .amounts import split_amount
from .lexicon import clean
from .source import SourceIngredient, SourceRecipe

_SECTION = re.compile(r"^##\s+(.*?)\s*$", re.M)
_SUBHEAD = re.compile(r"^(?:#{3,}\s+|\*\*)(.+?)(?:\*\*)?:?\s*$")


def sections(body: str) -> dict[str, str]:
    """``{"ingredients": "...", "directions": "..."}``: the Markdown ``##`` sections by lowercase name."""
    parts = _SECTION.split(body)
    return {parts[i].lower(): parts[i + 1].strip("\n") for i in range(1, len(parts) - 1, 2)}


def ingredients(block: str) -> list[SourceIngredient]:
    """The list items of an ingredients section; a ``###`` or bold line without a bullet names a group for what follows."""
    out: list[SourceIngredient] = []
    group = None
    for line in block.splitlines():
        line = line.strip()
        if not line:
            continue
        if m := re.match(r"^[-*•]\s+(.*)$", line):
            raw = clean(m.group(1))
            if not raw:
                continue
            qty, text = split_amount(raw)
            out.append(SourceIngredient(raw, text, qty, group))
        elif m := _SUBHEAD.match(line):
            group = clean(m.group(1)).title()
        else:  # an unbulleted line: treat it as an ingredient too, rather than lose it
            qty, text = split_amount(clean(line))
            out.append(SourceIngredient(clean(line), text, qty, group))
    return out


def directions(block: str) -> str:
    """The directions as lines: numbered items stay numbered, wrapped lines join to the item above."""
    out: list[str] = []
    for line in block.splitlines():
        line = line.rstrip()
        if not line.strip():
            if out and out[-1] != "":
                out.append("")
        elif re.match(r"^\s*(?:\d+[.)]|[-*•])\s", line) or not out or out[-1] == "":
            out.append(clean(line))
        else:
            out[-1] = clean(f"{out[-1]} {line}")
    while out and out[-1] == "":
        out.pop()
    return "\n".join(out)


def parse_record(rec: dict) -> SourceRecipe | None:
    """One archive record as a :class:`SourceRecipe`, or ``None`` if it has no title."""
    title = clean(rec.get("title") or "")
    if not title:
        return None
    parts = sections(rec.get("body") or "")
    collection = rec.get("collection") or ""
    year = rec.get("source_year") or ""
    book = clean(rec.get("source_title") or "")
    r = SourceRecipe(
        "open-recipe-archive", f"{collection}/{rec.get('slug') or title}", title,
        ingredients(parts.get("ingredients", "")), directions(parts.get("directions", "")),
        collection=clean(rec.get("collection_name") or collection), categories=[t for t in rec.get("tags", []) if t],
        cultures=[rec["culture"]] if rec.get("culture") else [],
        people=[clean(rec["author"])] if clean(rec.get("author") or "") not in ("", "Unknown", "unknown") else [],
        source_name=f"{book} ({year})" if book and year else (book or None), source_url=rec.get("source_url") or None,
        slug=rec.get("slug") or None)
    if rec.get("license"):
        r.notes.append(f"License: {rec['license']}.")
    return r


def parse(lines: Iterable[str]) -> Iterator[SourceRecipe]:
    for line in lines:
        if line.strip():
            r = parse_record(json.loads(line))
            if r is not None:
                yield r


def parse_file(path: str | Path) -> Iterator[SourceRecipe]:
    with open(path, encoding="utf-8") as f:
        yield from parse(f)
