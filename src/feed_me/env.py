"""Sources of identifiers, keys, time and stamps, so that everything built on them can be made deterministic in tests."""

import random
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from .textcodec import random_keys

_KEYS = "abcdefghijklmnopqrstuvwxyz234567"


class Env:
    """Where new UUIDs, part keys, timestamps and change stamps come from.

    ``Env.system()`` is for real use.  ``Env.deterministic(seed)`` repeats exactly: the same calls give the same IDs, keys and
    times, which is what lets the test fodder be committed and compared.
    """

    def __init__(self, uuid_fn: Callable[[], str], key_fn: Callable[[], str], now_fn: Callable[[], datetime], device: str):
        self._uuid, self._key, self._now = uuid_fn, key_fn, now_fn
        self.device = device
        self._counter = 0

    @classmethod
    def system(cls, device: str | None = None) -> "Env":
        return cls(lambda: str(uuid.uuid4()), random_keys(), lambda: datetime.now(UTC), device or str(uuid.uuid4()))

    @classmethod
    def deterministic(cls, seed: int | str = 0, start: str = "2026-01-01T00:00:00Z", step_seconds: int = 60,
                      device: str | None = None) -> "Env":
        rng = random.Random(seed)
        t0 = datetime.strptime(start, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        clock = {"n": 0}

        def uuid_fn() -> str:
            return str(uuid.UUID(int=rng.getrandbits(128), version=4))

        def now_fn() -> datetime:
            clock["n"] += 1
            return t0 + timedelta(seconds=step_seconds * clock["n"])

        return cls(uuid_fn, lambda: "".join(rng.choice(_KEYS) for _ in range(8)), now_fn, device or uuid_fn())

    def keyed(self, key_fn: Callable[[], str]) -> "Env":
        """The same environment with another source of part keys (an importer derives them from the source, so that importing the
        same recipe again gives the same versions)."""
        e = Env(self._uuid, key_fn, self._now, self.device)
        e._counter = self._counter
        return e

    def uuid(self) -> str:
        return self._uuid()

    def key(self) -> str:
        return self._key()

    def now(self) -> str:
        """The time as the schema writes it (UTC, to the second)."""
        return self._now().strftime("%Y-%m-%dT%H:%M:%SZ")

    def offset(self, seconds: float) -> str:
        """The time ``seconds`` from now (negative: before), in the schema's form.  Used for expiry and rate-limit windows."""
        return (self._now() + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def stamp(self) -> str:
        """A change stamp: time, a counter that orders changes within one second, and the device.  Later stamps sort later."""
        self._counter += 1
        return f"{self.now()}-{self._counter:04d}-{self.device[:8]}"


def uuid5(namespace_uid: str, kind: str, source_key: str) -> str:
    """A deterministic lineage ID for an imported item (identity Q12): the same source item always gets the same lineage."""
    return str(uuid.uuid5(uuid.UUID(namespace_uid), f"{kind}:{source_key}"))


def slugify(name: str) -> str:
    """A slug name from a title: lowercase words joined by hyphens."""
    import re
    import unicodedata

    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s or "untitled"


