"""Facts derived from a recipe version (docs/design/schema.md 11): nothing here is stored in a body.

A recipe's total time, yield, diet and allergens are computed from its graph and the ingredient and equipment versions it pins.
Search filters on them and the views show them.  Diet and allergens come only from what ingredients *declare*; an ingredient that
declares nothing is *unknown*, not "none" (the importers guess neither), so every result carries its coverage.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

ANIMALS = ["none", "honey", "dairy", "egg", "fish", "shellfish", "poultry", "pork", "beef", "lamb"]  # the diet spectrum (schema.md 4)
DIETS = {  # diet -> the declared `animal` values it allows
    "vegan": {"none"},
    "vegetarian": {"none", "honey", "dairy", "egg"},
    "pescatarian": {"none", "honey", "dairy", "egg", "fish", "shellfish"},
}


@dataclass
class Kind:
    """An ingredient or equipment version as a graph sees it."""
    vid: str
    lid: str | None
    name: str
    aisle: str | None = None
    animal: str | None = None
    allergens: tuple[str, ...] = ()
    staple: bool = False


@dataclass
class IngredientUse:
    food: str  # pkey
    kind: Kind
    qty: dict | None
    description: str | None


@dataclass
class EquipmentUse:
    step: str
    akey: str
    kind: Kind
    count: int | None = None
    load: int | None = None
    state: dict = field(default_factory=dict)


@dataclass
class Facts:
    total_time: int  # seconds along the longest chain of steps (the shortest possible time, one cook, nothing else to wait for)
    active_time: int  # seconds of hands-on time, summed over steps
    portions: Decimal | None
    steps: int  # steps a person would see (not the automatic partition steps)
    ingredients: list[IngredientUse]
    equipment: list[EquipmentUse]
    animals: set[str]  # declared `animal` values of the ingredients
    allergens: set[str]
    declared: int  # ingredients that declare an `animal` value ...
    total: int  # ... out of this many

    @property
    def diet(self) -> str:
        """The strictest diet every *declared* ingredient allows: ``vegan``, ``vegetarian``, ``pescatarian`` or ``omnivore``;
        ``unknown`` when no ingredient declares an animal source at all."""
        if self.declared == 0:
            return "unknown"
        for name, allowed in DIETS.items():
            if self.animals <= allowed:
                return name
        return "omnivore"

    @property
    def diet_known(self) -> bool:
        return self.total > 0 and self.declared == self.total


class KindReader:
    """Reads ingredient and equipment versions for :func:`facts_of`, remembering what it has read."""

    def __init__(self, store):
        self.store = store
        self._cache: dict[str, Kind] = {}

    def member_bodies(self, body: dict) -> dict[str, dict]:
        """``{mkey: the member recipe's body}`` of a menu (a working copy's floating member is read at its current head).  A
        member this library cannot read is left out."""
        out = {}
        for m in body.get("members", []):
            vid = m["recipe"] if isinstance(m["recipe"], str) and m["recipe"].startswith("sha256:") else (self.store.heads(m["recipe"]) or [None])[-1]
            view = vid and self.store.read_view(vid)
            if view and view.readable:
                out[m["mkey"]] = view.body
        return out

    def __call__(self, vid: str) -> Kind:
        if vid not in self._cache:
            view = self.store.read_view(vid)
            lid = self.store.lineage_of(vid)
            if view is None or not view.readable:
                self._cache[vid] = Kind(vid, lid, f"(unreadable {vid[7:15]})")
            else:
                b = view.body
                self._cache[vid] = Kind(vid, lid, b.get("name", "?"), b.get("aisle"), b.get("animal"),
                                        tuple(b.get("allergens", ())), bool(b.get("staple")))
        return self._cache[vid]


def _finish_times(body: dict, outer: dict[str, int] | None = None) -> dict[str, int]:
    """When each step of a graph is done: its duration after everything it consumes is ready.  ``outer`` says when a member's
    food (``"mkey.pkey"``) is ready."""
    steps = body.get("steps", [])
    producer = {o: s["pkey"] for s in steps for o in s.get("out", [])}
    by_key = {s["pkey"]: s for s in steps}
    outer = outer or {}
    finish: dict[str, int] = {}

    def done(key: str) -> int:
        if key not in finish:
            s = by_key[key]
            wait = max([done(producer[i]) for i in s.get("in", []) if i in producer] + [outer.get(i, 0) for i in s.get("in", [])], default=0)
            finish[key] = s["duration"] + wait
        return finish[key]

    for k in by_key:
        done(k)
    return finish


def total_time(body: dict, members: dict[str, dict] | None = None) -> int:
    """The longest chain of step durations: a step starts when everything it consumes has been produced.  A menu's members are
    cooked in parallel; a menu step waits for the member foods it consumes."""
    outer: dict[str, int] = {}
    longest = 0
    for mkey, mbody in (members or {}).items():
        done = _finish_times(mbody)
        longest = max(longest, max(done.values(), default=0))
        for s in mbody.get("steps", []):
            for o in s.get("out", []):
                outer[f"{mkey}.{o}"] = done[s["pkey"]]
    return max(longest, max(_finish_times(body, outer).values(), default=0))


def facts_of(body: dict, kinds: KindReader) -> Facts:
    """The derived facts of a recipe (or any graph) body; ``kinds`` maps a pinned ingredient or equipment version to its :class:`Kind`.

    A menu's facts include its members': their ingredients, equipment, diet and allergens, and the time of the whole meal."""
    members = kinds.member_bodies(body)
    own = _facts_of_graph(body, kinds)
    if not members:
        return own
    subs = [_facts_of_graph(b, kinds) for b in members.values()]
    return Facts(total_time(body, members), own.active_time + sum(f.active_time for f in subs), own.portions, own.steps + sum(f.steps for f in subs),
                 [i for f in subs for i in f.ingredients], own.equipment + [e for f in subs for e in f.equipment],
                 own.animals.union(*(f.animals for f in subs)), own.allergens.union(*(f.allergens for f in subs)),
                 own.declared + sum(f.declared for f in subs), own.total + sum(f.total for f in subs))


def _facts_of_graph(body: dict, kinds: KindReader) -> Facts:
    ingredients = [IngredientUse(f["pkey"], kinds(f["ingredient"]), f.get("qty"), f.get("description"))
                   for f in sorted(body.get("foods", []), key=lambda f: (f.get("seq", 0), f["pkey"]))
                   if isinstance(f.get("ingredient"), str)]
    equipment = [EquipmentUse(s["pkey"], a["akey"], kinds(a["equipment"]), a.get("count"), a.get("load"), dict(a.get("state", {})))
                 for s in sorted(body.get("steps", []), key=lambda s: (s.get("seq", 0), s["pkey"]))
                 for a in s.get("equipment", []) if isinstance(a["equipment"], str)]
    animals = {i.kind.animal for i in ingredients if i.kind.animal}
    portion = next((f["qty"]["v"] for f in body.get("foods", []) if f.get("qty", {}).get("u") == "portion" and "ingredient" not in f), None)
    visible = [s for s in body.get("steps", []) if not s.get("auto")]
    return Facts(total_time(body), sum(s.get("active", 0) for s in body.get("steps", [])),
                 Decimal(portion) if portion else None, len(visible), ingredients, equipment, animals,
                 {a for i in ingredients for a in i.kind.allergens}, sum(1 for i in ingredients if i.kind.animal), len(ingredients))


def used_by_kind(body: dict) -> dict[str, list[str]]:
    """``{"ingredient": [vid...], "equipment": [vid...]}`` pinned by a body (duplicates removed, order kept)."""
    out: dict[str, list[str]] = defaultdict(list)
    for f in body.get("foods", []):
        if isinstance(f.get("ingredient"), str) and f["ingredient"] not in out["ingredient"]:
            out["ingredient"].append(f["ingredient"])
    for s in body.get("steps", []):
        for a in s.get("equipment", []):
            if isinstance(a["equipment"], str) and a["equipment"] not in out["equipment"]:
                out["equipment"].append(a["equipment"])
    return out
