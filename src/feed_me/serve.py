"""Opening a library to browse or search: a database file, or JSONL files loaded into memory (the fodder)."""

from collections.abc import Iterable
from pathlib import Path

from .env import Env
from .jsonl import read_lines
from .library import Library
from .store import Store


class OpenError(ValueError):
    """The library cannot be opened as asked (no such user, several users and none chosen, ...)."""


def open_library(db: Path | None = None, jsonl: Iterable[Path] = (), user: str | None = None) -> Library:
    """A :class:`Library` over a database file or over JSONL files (which are loaded into memory and never written back).

    The library is one user's view: ``user`` is a handle (or user ID).  It may be left out when the store has just one user."""
    if db is not None and jsonl:
        raise OpenError("give a database or JSONL files, not both")
    store = Store(db, shared=True) if db is not None else Store(shared=True)
    for path in jsonl:
        with open(path, encoding="utf-8") as f:
            store.import_lines(read_lines(f))
    users = store.list_records("user")
    if user is not None:
        users = [u for u in users if user in (u["id"], u.get("handle"))]
        if not users:
            raise OpenError(f"no user {user!r}")
    if not users:
        raise OpenError("the store has no user record")
    if len(users) > 1:
        raise OpenError("several users here (" + ", ".join(u.get("handle") or u["id"] for u in users) + "): choose one with --user")
    return Library(store, users[0]["id"], Env.system())
