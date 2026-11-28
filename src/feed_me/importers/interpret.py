"""Interpreting a :class:`SourceRecipe` as feed-me recipes, ingredients and equipment.

Recipes in the wild are prose.  The interpretation is deliberately modest (docs/design/importers.md):

* **One step.**  Source directions do not say which ingredient goes into which sentence, and guessing makes a graph that looks
  precise and is wrong.  So a recipe is one step: every ingredient in, the finished dish out, the directions as the step's text.
  The graph is honest, and a person can split the step later.
* **Every reference is satisfied.**  Each ingredient line becomes an ingredient kind (one per normalized name, shared by every
  import) and the directions' tools become equipment kinds, so every recipe finalizes.
* **Nothing is thrown away.**  When an amount was rounded, guessed or absent, or a preparation word was taken off the name, the
  line as written stays in the food's ``description``.
* **No duplicates.**  Lineages are derived from the source (``uuid5``), so importing the same source twice gives the same
  versions, and recipes that differ only in case, spacing or ingredient order are one recipe.

Kinds the importers create are tagged ``imported`` and carry guessed aisles, so a review can find them.
"""

import random
import re
import uuid
from dataclasses import dataclass, field
from fractions import Fraction

from ..draft import Draft
from ..env import Env, slugify, uuid5
from ..library import Library, LibraryError
from ..reconcile import _singular
from ..store import Store, StoreError
from ..versions import make_version, pin_body
from . import lexicon, times
from .amounts import Qty, decimal, split_amount
from .source import SourceIngredient, SourceRecipe

IMPORTER_UID = str(uuid.uuid5(uuid.NAMESPACE_URL, "https://feed-me.example/importer"))
_TIME_WORDS = {"second", "sec", "minute", "min", "hour", "hr", "day"}
TO_TASTE = {"v": "1", "u": "to_taste"}
_KEY_ALPHABET = "abcdefghijklmnopqrstuvwxyz234567"
_NOT_PLURAL = {"molasses", "grits", "oats", "hummus", "couscous", "asparagus", "watercress", "greens", "swiss", "citrus", "brussels",
               "bass", "lemongrass", "cress", "hops"}
COURSES = [  # (course, regex over the source's categories)
    ("breakfast", r"breakfast|brunch"), ("soup", r"\bsoups?\b|\bstews?\b|chowder|bisque"), ("salad", r"\bsalads?\b"),
    ("appetizer", r"appetizer|hors d|\bdips?\b|starter|canape"), ("dessert", r"dessert|\bcakes?\b|cookie|\bpies?\b|pastr|candy|"
     r"sweets?\b|pudding|custard|ice cream|frosting"), ("drink", r"beverage|drink|cocktail|punch|\bteas?\b|smoothie"),
    ("snack", r"snack"), ("side", r"side dish|\bsides?\b"), ("main", r"main dish|\bmains?\b|entree|main course"),
]


@dataclass
class Report:
    recipes: int = 0  # recipes added
    duplicates: int = 0  # recipes already present (same source, or the same recipe seen twice)
    skipped: list[tuple[str, str]] = field(default_factory=list)  # (title, why)
    ingredients: int = 0  # ingredient kinds created
    equipment: int = 0  # equipment kinds created
    lines: int = 0  # ingredient lines read
    unmeasured: int = 0  # ... of which had no amount
    from_directions: int = 0  # ... of which the amount was found in the directions
    untimed: int = 0  # recipes whose directions state no time

    def as_dict(self) -> dict:
        return {**self.__dict__, "skipped": [{"title": t, "why": w} for t, w in self.skipped]}


def display_name(name: str) -> str:
    """The singular lowercase form an ingredient kind is first named in."""
    words = name.split()
    if words and words[-1] not in _NOT_PLURAL and re.fullmatch(r"[a-z]+", words[-1]):
        last = words[-1]
        words[-1] = last[:-3] + "f" if last.endswith(("leaves", "loaves", "halves")) else _singular(last)
    return " ".join(words)


def _group_note(group: str) -> str:
    """``"Filling"`` is "for the filling"; a section that already says what it is ("To Serve") is kept."""
    g = group.lower()
    return g if re.match(r"(for|to|with|on|in|as|before|after)\b", g) else f"for the {g}"


def amount_in_directions(name: str, directions: str) -> Qty | None:
    """Old recipes list ingredients without amounts and give them in the directions ("one tablespoonful of goma oil").  Find the
    amount stated directly before the ingredient's name; ``None`` if the directions never state one."""
    target = lexicon.ingredient_key(name).split()
    if not target or " ".join(target) in _TIME_WORDS:
        return None
    toks = re.sub(r"[,;:()]", " ", directions).split()
    norm = [lexicon.ingredient_key(t) for t in toks]
    n = len(target)
    for p in range(len(toks) - n + 1):
        if norm[p: p + n] != target:
            continue
        for k in range(min(p, 8), 0, -1):  # the longest phrase first: "half a teaspoon of", not "a teaspoon of"
            qty, rest = split_amount(" ".join(toks[p - k: p + n]))
            if qty is not None and qty.u != "to_taste" and lexicon.ingredient_key(rest).split() == target:
                qty.approx = True
                return qty
    return None


@dataclass
class Food:
    lid: str
    key: str  # the ingredient's normalized name
    qty: dict
    description: str | None


class Importer:
    """Imports :class:`SourceRecipe` objects into a store, as one user's finalized recipes, ingredients and equipment."""

    def __init__(self, store: Store, uid: str = IMPORTER_UID, handle: str = "importer", env: Env | None = None):
        self._rng = random.Random(0)
        base = env or Env.system()
        self.lib = Library(store, uid, base.keyed(self._key))
        self.lib.auto_reconcile = False  # kinds are reconciled once, at the end of a run
        self.lib.ensure_user(handle)
        self._kinds: dict[tuple[str, str], tuple[str, str]] = {}  # (type, key) -> (lineage, version)
        self._new_kinds: list[str] = []
        self._added: dict[str, list[str]] = {}  # catalog name -> recipes added since the last filing
        self.report = Report()

    # ---- identity ------------------------------------------------------------------------------------------------

    def _key(self) -> str:
        return "".join(self._rng.choice(_KEY_ALPHABET) for _ in range(8))

    def _lid(self, kind: str, source_key: str) -> str:
        return uuid5(self.lib.uid, kind, source_key)

    def _slug(self, type_: str, base: str, lid: str) -> str:
        """A slug for ``lid`` that does not collide with a different lineage's."""
        stem = slugify(base)
        taken = self.lib.lid_for_slug(f"{type_}:{stem}")
        if taken in (None, lid):
            return stem
        return self.lib.unique_slug(type_, stem).split(":", 1)[1]

    # ---- kinds ---------------------------------------------------------------------------------------------------

    def _commit(self, d: Draft, slug: str, pins: dict[str, str] | None = None) -> str:
        """Finalize a draft that was never stored: pin it, make its version and bind its slug.  Returns the version.

        This is :func:`finalize.finalize` without the working copy.  Importing makes tens of thousands of versions, and a stored
        draft would be validated and written only to be deleted.  The version is validated when it is stored."""
        body = pin_body(d.snapshot(), pins or {}, [])
        env = {"finalized_at": self.lib.env.now(), "device": self.lib.env.device, "slug": f"{d.type}:{slug}"}
        line = make_version(body, env)
        self.lib.store.put_version(line)
        self.lib.bind_slug(f"{d.type}:{slug}", d.lid)
        return line["id"]

    def _kind(self, type_: str, key: str, name: str, **fields) -> tuple[str, str]:
        if (type_, key) in self._kinds:
            return self._kinds[(type_, key)]
        lid = self._lid(type_, key)
        heads = self.lib.store.heads(lid) if self.lib.store.lineage(lid) is not None else []
        if heads:
            vid = heads[0]
        else:
            d = Draft.create(type_, name, self.lib.uid, lid, self.lib.env.key, **fields)
            vid = self._commit(d, self._slug(type_, name, lid))
            self._new_kinds.append(vid)
            if type_ == "ingredient":
                self.report.ingredients += 1
            else:
                self.report.equipment += 1
        self._kinds[(type_, key)] = (lid, vid)
        return lid, vid

    def ingredient(self, name: str) -> tuple[str, str]:
        """The ingredient kind for ``name`` as ``(lineage, version)``, created on first use."""
        key = lexicon.ingredient_key(name)
        shown = display_name(name)
        fields: dict = {"aisle": lexicon.aisle_of(shown), "tags": ["imported"]}
        if key in lexicon.STAPLES:
            fields["staple"] = True
        return self._kind("ingredient", key, shown, **fields)

    def equipment(self, name: str) -> tuple[str, str]:
        fields: dict = {"tags": ["imported"]}
        if name == "oven":
            fields["states"] = [{"key": "temp_c", "unit": "c", "tolerance": "10"}]
        return self._kind("equipment", name, name, **fields)

    # ---- one recipe ----------------------------------------------------------------------------------------------

    def _food(self, ing: SourceIngredient, directions: str) -> Food | None:
        name, notes = lexicon.split_name(ing.text)
        if not re.search(r"[^\W\d_]", name):  # only an amount and a unit was left: the unit's words are the best name there is
            name, notes = lexicon.split_name(re.sub(r"^[\d\s/.¼½¾⅓⅔-]+", "", ing.raw))
        name = re.sub(r"\s+", " ", name)
        if not re.search(r"[^\W\d_]", name):
            return None  # no words at all: not an ingredient
        qty, why = ing.qty, []
        self.report.lines += 1
        if qty is not None and qty.u == "each" and not qty.approx:
            # "1 heaped tbsp cumin", "3 sprigs parsley": the unit was written in the text, not in its column
            again, rest = split_amount(f"{decimal(qty.v)} {ing.text}")
            if again is not None and again.u != "each" and re.search(r"[^\W\d_]", lexicon.split_name(rest)[0]):
                qty, why = again, ["amount read from the text"]
                ing = SourceIngredient(ing.raw, rest, qty, ing.group)
                name, notes = lexicon.split_name(rest)
        if qty is None:
            found = amount_in_directions(name, directions)
            if found is not None:
                qty = found
                self.report.from_directions += 1
                why.append("amount from the directions")
            else:
                self.report.unmeasured += 1
        elif qty.approx:
            why.append(f"written as: {ing.raw}")
        if qty is not None and qty.v == 0:
            qty = Qty(Fraction(1), "to_taste", True)
        lid = self.ingredient(name)[0]
        key = lexicon.ingredient_key(name)
        notes = ([_group_note(ing.group)] if ing.group else []) + notes
        notes += why
        return Food(lid, key, qty.as_dict() if qty else dict(TO_TASTE), "; ".join(notes) if notes else None)

    def add(self, r: SourceRecipe) -> str:
        """Import one recipe.  Returns ``"added"``, ``"duplicate"`` or ``"skipped"``."""
        lid = self._lid("recipe", r.key)
        if self.lib.store.lineage(lid) is not None:
            self.report.duplicates += 1
            return "duplicate"
        if not r.ingredients:
            self.report.skipped.append((r.title, "no ingredients"))
            return "skipped"
        self._rng = random.Random(r.key)
        foods = [f for ing in r.ingredients if (f := self._food(ing, r.directions)) is not None]
        if not foods:
            self.report.skipped.append((r.title, "no readable ingredients"))
            return "skipped"

        seconds = sum(times.durations(r.directions))
        tags = sorted({"imported", *([] if seconds else ["untimed"]),
                       *(t for c in r.categories if (t := slugify(c)[:40]) != "untitled")})
        fields: dict = {"tags": tags}
        if courses := self._courses(r):
            fields["course"] = courses
        if r.cultures:
            fields["origin"] = {"cultures": sorted({slugify(c) for c in r.cultures})}
        credits = [{"name": p, "role": "person"} for p in r.people]
        if r.source_name:
            credit = {"name": r.source_name, "role": "source"}
            if r.source_url and re.fullmatch(r"https?://[^ ]+", r.source_url):
                credit["url"] = r.source_url
            credits.append(credit)
        if credits:
            fields["credits"] = credits
        notes = [f"Imported from {r.collection or r.origin}.", *r.notes]
        if not seconds:
            notes.append("No time is stated in the directions, so the step has none.")
        fields["notes"] = "\n".join(notes)

        d = Draft.create("recipe", r.title, self.lib.uid, lid, self.lib.env.key, **fields)
        pins: dict[str, str] = {}
        keys = []
        for f in foods:
            extra = {"description": f.description} if f.description else {}
            keys.append(d.add_ingredient(f.lid, f.qty, **extra))
            pins[f.lid] = self._kinds[("ingredient", f.key)][1]
        out = d.add_food(r.title, amount=r.yield_qty.as_dict() if r.yield_qty else None)
        step_extra = {"text": r.directions} if r.directions else {}
        step = d.add_step("Prepare", duration=seconds, ins=keys, outs=[out], **step_extra)
        temp = times.oven_temp_c(r.directions)
        for name in lexicon.equipment_in(r.directions):
            elid, evid = self.equipment(name)
            pins[elid] = evid
            state = {"temp_c": str(temp)} if name == "oven" and temp is not None else None
            d.add_alloc(step, elid, state=state)
        self._commit(d, self._slug("recipe", r.slug or r.title, lid), pins)
        if not seconds:
            self.report.untimed += 1
        self.report.recipes += 1
        self._added.setdefault(r.collection or r.origin, []).append(lid)
        return "added"

    @staticmethod
    def _courses(r: SourceRecipe) -> list[str]:
        text = " ".join(r.categories).lower()
        return sorted({c for c, rx in COURSES if re.search(rx, text)})

    # ---- many ----------------------------------------------------------------------------------------------------

    def run(self, recipes, *, limit: int | None = None) -> Report:
        """Import recipes, up to ``limit`` added, and file the new ones in a catalog "Imported: <collection>" per collection."""
        self._added = {}
        n = 0
        for r in recipes:
            if limit is not None and n >= limit:
                break
            try:
                n += self.add(r) == "added"
            except (LibraryError, StoreError) as e:  # a recipe that cannot be stored is reported, never half-imported
                self.report.skipped.append((r.title, str(e)))
        if self._new_kinds:
            self.lib.reconcile(vids=self._new_kinds)
            self._new_kinds = []
        for name, lids in self._added.items():
            self.lib.file_many(lids, catalog=f"Imported: {name}")
        return self.report
