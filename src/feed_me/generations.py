"""Generations of the schema and the rules for reading across them (docs/design/evolution.md).

A :class:`Registry` knows every generation (one directory each under ``schema/``), the upcasters between them, and the sqlite layout
migrations.  :data:`DEFAULT` is the one the program ships; tests build extended registries to exercise evolution with a contrived
generation.
"""

import copy
import json
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from enum import Enum
from functools import cached_property
from importlib import resources
from pathlib import Path

from . import upcasters
from .units import Units

Upcaster = Callable[[dict], dict]
SCHEMA_ROOT = resources.files("feed_me") / "schema"


class Status(Enum):
    CURRENT = "current"  # written at the registry's current generation
    OLD = "old"  # an older generation: valid, readable through an upcast
    NEWER = "newer"  # a generation this software does not know: opaque
    BAD = "bad"  # no usable generation number


class GenerationError(ValueError):
    pass


@dataclass(frozen=True)
class Generation:
    n: int
    compat: str  # baseline | additive | breaking
    summary: str
    root: object  # a directory (Path or importlib Traversable) holding json/, canon.json, units.json, text/

    @property
    def base(self) -> str:
        return f"https://feed-me.example/schema/{self.n}/"

    @cached_property
    def json_documents(self) -> dict[str, dict]:
        out = {}
        for f in (self.root / "json").iterdir():
            if f.name.endswith(".json"):
                out[f.name] = json.loads(f.read_text(encoding="utf-8"))
        return out

    @cached_property
    def canon_rules(self) -> tuple[frozenset[str], dict[str, str]]:
        d = json.loads((self.root / "canon.json").read_text(encoding="utf-8"))
        return frozenset(d["sorted_string_sets"]), dict(d["sorted_object_sets"])

    @cached_property
    def units(self) -> Units:
        return Units(json.loads((self.root / "units.json").read_text(encoding="utf-8")))

    @property
    def text_spec(self) -> str:
        return (self.root / "text" / "format.md").read_text(encoding="utf-8")


@dataclass(frozen=True)
class Migration:
    layout: int  # the layout this script produces
    name: str
    sql: str


@dataclass(frozen=True)
class View:
    """A stored body as software may use it."""

    body: dict  # upcast to the current generation when readable; the stored body, untouched, when newer
    source: int  # the generation it was stored at
    status: Status

    @property
    def readable(self) -> bool:
        return self.status in (Status.CURRENT, Status.OLD)

    @property
    def editable(self) -> bool:
        return self.readable


@dataclass
class Registry:
    generations: list[Generation]
    upcast_body: dict[int, Upcaster] = field(default_factory=dict)
    upcast_record: dict[int, Upcaster] = field(default_factory=dict)
    migrations: list[Migration] = field(default_factory=list)
    baseline_sql: str = ""

    def __post_init__(self):
        self.generations = sorted(self.generations, key=lambda g: g.n)
        if [g.n for g in self.generations] != list(range(1, len(self.generations) + 1)):
            raise GenerationError("generations must be numbered 1..N without gaps")
        self.migrations = sorted(self.migrations, key=lambda m: m.layout)
        if [m.layout for m in self.migrations] != list(range(2, len(self.migrations) + 2)):
            raise GenerationError("layout migrations must produce layouts 2..L without gaps")
        self._by_n = {g.n: g for g in self.generations}
        self._cache: dict = {}

    # ---- facts
    @property
    def current(self) -> int:
        return self.generations[-1].n

    @property
    def current_generation(self) -> Generation:
        return self.generations[-1]

    @property
    def layout(self) -> int:
        return 1 + len(self.migrations)

    def generation(self, n: int) -> Generation:
        return self._by_n[n]

    def extended(self, generations: Iterable[Generation] = (), upcast_body=None, upcast_record=None, migrations=()) -> "Registry":
        """A new registry with more generations, upcasters and layout migrations (used by tests and by future releases)."""
        return Registry(
            [*self.generations, *generations],
            {**self.upcast_body, **(upcast_body or {})},
            {**self.upcast_record, **(upcast_record or {})},
            [*self.migrations, *migrations],
            self.baseline_sql,
        )

    def sql_script(self) -> str:
        """The whole layout: the baseline followed by every migration (what a new database runs)."""
        return "\n".join([self.baseline_sql, *(f"-- migration {m.layout}: {m.name}\n{m.sql}" for m in self.migrations)])

    # ---- classification
    def classify(self, schema_value) -> Status:
        if isinstance(schema_value, bool) or not isinstance(schema_value, int) or schema_value < 1:
            return Status.BAD
        if schema_value > self.current:
            return Status.NEWER
        return Status.CURRENT if schema_value == self.current else Status.OLD

    def generation_of(self, obj: dict, kind: str = "body") -> int | None:
        """The generation a body or record is stored at (a record without ``schema`` is generation 1)."""
        if not isinstance(obj, dict):
            return None
        v = obj.get("schema", 1 if kind == "record" else None)
        return v if self.classify(v) is not Status.BAD else None

    # ---- upcasting
    def upcast(self, obj: dict, to: int | None = None, kind: str = "body") -> dict:
        """A copy of ``obj`` brought forward to generation ``to`` (default current).  Pure; ``obj`` is not changed."""
        src = self.generation_of(obj, kind)
        target = self.current if to is None else to
        if src is None or src > target or target > self.current:
            raise GenerationError(f"cannot upcast generation {obj.get('schema')!r} to {target}")
        out = copy.deepcopy(obj)
        table = self.upcast_body if kind == "body" else self.upcast_record
        for n in range(src + 1, target + 1):
            fn = table.get(n)
            if fn is not None:
                out = fn(out)
            out["schema"] = n
        return out

    def view(self, body: dict) -> View:
        """How software may use a stored body: upcast if older, untouched and opaque if newer."""
        st = self.classify(body.get("schema") if isinstance(body, dict) else None)
        if st is Status.BAD:
            raise GenerationError("a body needs a positive integer schema")
        if st is Status.NEWER:
            return View(body, body["schema"], st)
        return View(self.upcast(body) if st is Status.OLD else copy.deepcopy(body), body["schema"], st)

    def canon_rules(self, body: dict) -> tuple[frozenset[str], dict[str, str]]:
        """Sort rules for the generation a body is written at (the current generation's for anything unknown)."""
        n = self.generation_of(body)
        g = self._by_n[n] if n in self._by_n else self.current_generation
        return g.canon_rules


def _load_default() -> Registry:
    manifest = json.loads((SCHEMA_ROOT / "generations.json").read_text(encoding="utf-8"))
    gens = [Generation(g["n"], g["compat"], g["summary"], SCHEMA_ROOT / f"g{g['n']}") for g in manifest["generations"]]
    migrations = []
    for f in sorted((SCHEMA_ROOT / "sql" / "migrations").iterdir(), key=lambda f: f.name):
        m = re.match(r"^(\d{4})-(.+)\.sql$", f.name)
        if m:
            migrations.append(Migration(int(m.group(1)), m.group(2), f.read_text(encoding="utf-8")))
    baseline = (SCHEMA_ROOT / "sql" / "baseline.sql").read_text(encoding="utf-8")
    return Registry(gens, dict(upcasters.BODY), dict(upcasters.RECORD), migrations, baseline)


DEFAULT = _load_default()


def generation_from_directory(n: int, compat: str, summary: str, root: Path) -> Generation:
    """A generation whose files live outside the package (tests; a development tree)."""
    return Generation(n, compat, summary, Path(root))
