"""Running an importer over files: the part the command line calls."""

import itertools
from collections.abc import Iterator
from pathlib import Path

from ..store import Store
from . import archive, mealmaster
from .interpret import IMPORTER_UID, Importer, Report

FORMATS = {"open-recipe-archive": "Open Recipe Archive collections (recipes.jsonl)", "anymeal": "Meal-Master / AnyMeal text (.mm, .mmf)"}


def archive_files(paths: list[Path]) -> list[Path]:
    """A ``recipes.jsonl`` file, a collection directory, or the archive's ``collections`` directory."""
    out: list[Path] = []
    for p in paths:
        if p.is_dir():
            out += sorted(p.glob("recipes.jsonl")) or sorted(p.glob("*/recipes.jsonl"))
        else:
            out.append(p)
    return out


def recipes(fmt: str, paths: list[Path]) -> Iterator:
    if fmt == "open-recipe-archive":
        for f in archive_files(paths):
            yield from archive.parse_file(f)
    elif fmt == "anymeal":
        for f in paths:
            yield from mealmaster.parse_file(f)
    else:
        raise ValueError(f"unknown format {fmt!r}")


def run(fmt: str, paths: list[Path], *, uid: str = IMPORTER_UID, handle: str = "importer", limit: int | None = None,
        skip: int = 0) -> tuple[list[dict], Report]:
    """Import every recipe of ``paths`` (from the ``skip``-th, at most ``limit`` new ones) and return the JSONL objects of
    everything that was made, with the report."""
    store = Store()
    imp = Importer(store, uid, handle)
    report = imp.run(itertools.islice(recipes(fmt, paths), skip, None), limit=limit)
    return store.export_lines(), report
