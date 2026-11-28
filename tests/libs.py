"""Small helpers for building libraries quickly in tests (the fodder scenario is for the big story)."""

from feed_me.env import Env
from feed_me.library import Library
from feed_me.sharing import Hub
from feed_me.store import Store


def user(name: str, seed: int = 1, start: str = "2026-01-01T00:00:00Z") -> Library:
    env = Env.deterministic(seed, start=start)
    lib = Library(Store(), env.uuid(), env)
    lib.ensure_user(name)
    return lib


def hub(seed: str = "hub") -> Hub:
    return Hub(Store(), Env.deterministic(seed))


def kind(lib: Library, type_: str, name: str, **fields) -> str:
    """A finalized ingredient or equipment; returns its lineage."""
    if type_ == "ingredient":
        fields.setdefault("aisle", "other")
    d = lib.create(type_, name, **fields)
    lib.finalize(d.lid)
    return d.lid


def pie(lib: Library, flour: str, pan: str, name: str = "Pie", slug: str | None = None) -> str:
    """A tiny recipe: flour and a pan; returns its lineage (a working copy, not yet finalized)."""
    d = lib.create("recipe", name, slug=slug)
    f = d.add_ingredient(flour, "200 g")
    out = d.add_food("Pie", amount="4 portion")
    s = d.add_step("Bake", duration=3600, active=600, ins=[f], outs=[out])
    d.add_alloc(s, pan)
    lib.save(d)
    return d.lid
