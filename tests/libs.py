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


class Clock:
    """A time source a test moves by hand (expiry, rate-limit windows and membership end dates depend on it)."""

    def __init__(self, start: str = "2026-03-01T09:00:00Z"):
        from datetime import UTC, datetime

        self.t = datetime.strptime(start, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)

    def __call__(self):
        return self.t

    def advance(self, seconds: float) -> None:
        from datetime import timedelta

        self.t += timedelta(seconds=seconds)


def clocked(seed: int = 1) -> tuple[Env, Clock]:
    """An Env whose IDs repeat but whose clock stands still until the test advances it (stamps still order within a second)."""
    import random
    import uuid

    rng = random.Random(seed)
    clock = Clock()
    env = Env(lambda: str(uuid.UUID(int=rng.getrandbits(128), version=4)), lambda: "".join(rng.choice("abcdefgh") for _ in range(8)),
              clock, str(uuid.UUID(int=rng.getrandbits(128), version=4)))
    return env, clock
