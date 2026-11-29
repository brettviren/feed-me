"""Editing a draft: the primitive operations a user interface (or a script) applies to a working copy.

A :class:`Draft` wraps a draft body (docs/design/schema.md) and keeps it structurally consistent as parts are added, connected and
removed: edges stay on steps, removed parts leave no dangling references, new keys never collide with keys the lineage has used,
and a food used by several steps is split by an automatic partition step (schema.md 3.5) that callers never have to think about.

Nothing here touches storage; :class:`feed_me.library.Library` loads and saves drafts.
"""

import copy
from collections.abc import Callable, Iterable

from .canon import normalize
from .generations import DEFAULT
from .problem import Problem
from .textcodec import TextError, parse_qty
from .validate import validate_body


class DraftError(ValueError):
    """An edit that cannot be applied."""


def qty(text: str) -> dict:
    """``"250 g"`` to ``{"v": "250", "u": "g"}``."""
    try:
        return parse_qty(text)
    except TextError as e:
        raise DraftError(str(e)) from e


class Draft:
    def __init__(self, body: dict, keygen: Callable[[], str], used_keys: Iterable[str] = (), base: str | None = None):
        self.body = body
        self.base = base  # the version this working copy grew from (the next version's `prev`)
        self._keygen = keygen
        self._used = set(used_keys)

    # ---- creation ------------------------------------------------------------------------------------------------

    @classmethod
    def create(cls, type_: str, name: str, author: str, lid: str, keygen: Callable[[], str], used_keys: Iterable[str] = (),
               **fields) -> "Draft":
        body = {"type": type_, "schema": DEFAULT.current, "lid": lid, "author": author, "name": name}
        d = cls(body, keygen, used_keys)
        d.set(**fields)
        return d

    @property
    def lid(self) -> str:
        return self.body["lid"]

    @property
    def type(self) -> str:
        return self.body["type"]

    def snapshot(self) -> dict:
        """A normalized (sorted) copy of the body, the form that is stored."""
        body = copy.deepcopy(self.body)
        for k in [k for k, v in body.items() if v == [] and k in ("foods", "steps", "members", "tags", "links", "credits", "media", "course")]:
            del body[k]  # an emptied list is no list (the schema wants at least one item)
        return normalize(body)

    def problems(self, mode: str = "draft") -> list[Problem]:
        """Validation problems of the current state as a draft, or as it would be if it were final (``final`` adds ``prev``)."""
        b = self.snapshot()
        if mode == "final":
            b["prev"] = []
        return validate_body(b, mode)

    # ---- keys ----------------------------------------------------------------------------------------------------

    def keys_in_use(self) -> set[str]:
        out = set(self._used)
        for f in self.body.get("foods", []):
            out.add(f["pkey"])
        for s in self.body.get("steps", []):
            out.add(s["pkey"])
            out.update(a["akey"] for a in s.get("equipment", []))
        out.update(m["mkey"] for m in self.body.get("members", []))
        return out

    def new_key(self) -> str:
        used = self.keys_in_use()
        while True:
            k = self._keygen()
            if k not in used:
                self._used.add(k)
                return k

    # ---- lookups -------------------------------------------------------------------------------------------------

    def _list(self, name: str) -> list[dict]:
        return self.body.setdefault(name, [])

    def food(self, ref: str) -> dict:
        """A food by key or by name."""
        found = [f for f in self.body.get("foods", []) if ref in (f["pkey"], f.get("name"))]
        if len(found) != 1:
            raise DraftError(f"{len(found)} foods match {ref!r}")
        return found[0]

    def step(self, ref: str) -> dict:
        found = [s for s in self.body.get("steps", []) if ref in (s["pkey"], s.get("name"))]
        if len(found) != 1:
            raise DraftError(f"{len(found)} steps match {ref!r}")
        return found[0]

    def producer(self, pkey: str) -> dict | None:
        return next((s for s in self.body.get("steps", []) if pkey in s.get("out", [])), None)

    def consumer(self, pkey: str) -> dict | None:
        return next((s for s in self.body.get("steps", []) if pkey in s.get("in", [])), None)

    # ---- descriptive fields --------------------------------------------------------------------------------------

    def set(self, **fields) -> "Draft":
        """Set top-level fields (name, description, tags, notes, course, ...).  ``None`` removes a field."""
        for k, v in fields.items():
            if k in ("type", "lid", "author", "schema", "prev"):
                raise DraftError(f"{k} cannot be edited")
            if v is None:
                self.body.pop(k, None)
            else:
                self.body[k] = v
        return self

    # ---- foods ---------------------------------------------------------------------------------------------------

    def _next_seq(self, items: list[dict]) -> int:
        return max((i.get("seq", 0) for i in items), default=0) + 1

    def add_ingredient(self, ref, amount: str | dict, **extra) -> str:
        """An initial food: ``ref`` is the ingredient's lineage ID, a version ID or an unresolved reference."""
        foods = self._list("foods")
        initial = [f for f in foods if self.producer(f["pkey"]) is None]
        f = {"pkey": self.new_key(), "ingredient": ref, "qty": qty(amount) if isinstance(amount, str) else amount,
             "seq": self._next_seq(initial), **extra}
        foods.append(f)
        return f["pkey"]

    def add_food(self, name: str | None = None, *, virtual: bool = False, amount: str | dict | None = None,
                 holds: Iterable[str] = (), max_hold: int | None = None, **extra) -> str:
        """A produced (or virtual) food.  Connect it as a step's output."""
        f: dict = {"pkey": self.new_key(), **extra}
        if name:
            f["name"] = name
        if virtual:
            f["virtual"] = True
        if amount is not None:
            f["qty"] = qty(amount) if isinstance(amount, str) else amount
        if holds:
            f["holds"] = list(holds)
        if max_hold is not None:
            f["max_hold"] = max_hold
        self._list("foods").append(f)
        return f["pkey"]

    # ---- steps ---------------------------------------------------------------------------------------------------

    def add_step(self, name: str | None = None, *, duration: int, active: int | None = None, ins: Iterable[str] = (),
                 outs: Iterable[str] = (), text: str | None = None, **extra) -> str:
        """A step.  ``ins`` and ``outs`` are food keys or names; a food that is already consumed elsewhere is partitioned."""
        steps = self._list("steps")
        s: dict = {"pkey": self.new_key(), "duration": duration, "seq": self._next_seq(steps), **extra}
        if name:
            s["name"] = name
        if active is not None:
            s["active"] = active
        if text:
            s["text"] = text
        steps.append(s)
        for f in outs:
            self.produce(s["pkey"], f)
        for f in ins:
            self.consume(s["pkey"], f)
        return s["pkey"]

    def add_alloc(self, step: str, equipment, *, count: int | None = None, load: int | None = None,
                  state: dict | None = None) -> str:
        """Allocate equipment in a step.  Returns the allocation's key."""
        a: dict = {"akey": self.new_key(), "equipment": equipment}
        if count is not None:
            a["count"] = count
        if load is not None:
            a["load"] = load
        if state:
            a["state"] = dict(state)
        self.step(step).setdefault("equipment", []).append(a)
        return a["akey"]

    def hold(self, food: str, akey: str) -> None:
        """Let a food carry an allocation forward (retention, schema.md 3.4)."""
        f = self.food(food)
        if akey not in f.setdefault("holds", []):
            f["holds"].append(akey)

    def load(self, step: str, akey: str, n: int) -> None:
        self.step(step).setdefault("loads", {})[akey] = n

    def produce(self, step: str, food: str) -> None:
        s, f = self.step(step), self.food(food)
        if (p := self.producer(f["pkey"])) is not None and p is not s:
            raise DraftError(f"{food!r} is already produced by another step")
        if f["pkey"] not in s.setdefault("out", []):
            s["out"].append(f["pkey"])

    def consume(self, step: str, food: str) -> None:
        """Make ``step`` consume ``food``.  If another step already does, a partition step is inserted (or extended) so
        that every food keeps at most one consumer."""
        s, f = self.step(step), self.food(food)
        pk = f["pkey"]
        if self._direct_input(s, pk) is not None:
            return
        current = self.consumer(pk)
        if current is None:
            s.setdefault("in", []).append(pk)
            return
        if current.get("auto"):  # already partitioned: another output
            g = self.add_food()
            current["out"].append(g)
            s.setdefault("in", []).append(g)
            return
        p = {"pkey": self.new_key(), "duration": 0, "auto": True, "in": [pk], "out": [],
             "seq": min(current.get("seq", 1), s.get("seq", 1))}  # just before whichever consumer comes first
        for st in self.body["steps"]:  # make room just before the first consumer
            if st.get("seq", 0) >= p["seq"]:
                st["seq"] += 1
        self.body["steps"].append(p)
        for consumer in (current, s):
            g = self.add_food()
            p["out"].append(g)
            if consumer is current:
                consumer["in"] = [g if x == pk else x for x in consumer["in"]]
            else:
                consumer.setdefault("in", []).append(g)

    def unconsume(self, step: str, food: str) -> None:
        """Stop ``step`` consuming ``food`` (the food itself stays).  A partition left with one output disappears."""
        s, f = self.step(step), self.food(food)
        pk = self._direct_input(s, f["pkey"])
        if pk is None:
            raise DraftError(f"{step!r} does not consume {food!r}")
        s["in"].remove(pk)
        if not s["in"]:
            del s["in"]
        p = self.producer(pk)
        if p is not None and p.get("auto") and not self._has_extras(p, pk):
            self._remove_food(pk)
            p["out"].remove(pk)
            if len(p["out"]) == 1:
                self._collapse_partition(p)

    def _direct_input(self, s: dict, pk: str) -> str | None:
        """The food ``s`` actually reads for ``pk``: ``pk`` itself, or the output of a partition of ``pk`` that ``s`` reads."""
        if pk in s.get("in", []):
            return pk
        for g in s.get("in", []):
            p = self.producer(g) if "." not in g else None
            if p is not None and p.get("auto") and p.get("in") == [pk]:
                return g
        return None

    def _has_extras(self, p: dict, pk: str) -> bool:
        return bool(set(self.food(pk)) - {"pkey"})

    def _collapse_partition(self, p: dict) -> None:
        (g,) = p["out"]
        (src,) = p["in"]
        consumer = self.consumer(g)
        if consumer is not None:
            consumer["in"] = [src if x == g else x for x in consumer["in"]]
        self._remove_food(g)
        self.body["steps"].remove(p)

    def _remove_food(self, pk: str) -> None:
        self.body["foods"] = [f for f in self.body["foods"] if f["pkey"] != pk]

    # ---- removal -------------------------------------------------------------------------------------------------

    def remove(self, ref: str) -> None:
        """Remove a food or a step, together with every edge, hold and load that mentions it."""
        steps = self.body.get("steps", [])
        foods = self.body.get("foods", [])
        step = next((s for s in steps if ref in (s["pkey"], s.get("name"))), None)
        food = next((f for f in foods if ref in (f["pkey"], f.get("name"))), None)
        if (step is None) == (food is None):
            raise DraftError(f"{ref!r} names {'both a step and a food' if step else 'nothing'}")
        if food is not None:
            consumer = self.consumer(food["pkey"])
            if consumer is not None and consumer.get("auto"):
                self.remove(consumer["pkey"])  # a partition of a food that is going away goes with it
            elif consumer is not None:
                self.unconsume(consumer["pkey"], food["pkey"])
            for s in steps:
                if food["pkey"] in s.get("out", []):
                    s["out"].remove(food["pkey"])
                    if not s["out"]:
                        del s["out"]
            self._remove_food(food["pkey"])
            return
        dead_keys = {a["akey"] for a in step.get("equipment", [])}
        for pk in list(step.get("in", [])):
            if "." not in pk and not step.get("auto"):
                self.unconsume(step["pkey"], pk)
        steps.remove(step)
        for pk in step.get("out", []):  # anonymous outputs go with their producer; named ones stay as loose foods
            f = next((x for x in foods if x["pkey"] == pk), None)
            if f is not None and set(f) <= {"pkey"}:
                consumer = self.consumer(pk)
                if consumer is not None:
                    consumer["in"].remove(pk)
                    if not consumer["in"]:
                        del consumer["in"]
                self._remove_food(pk)
        for f in self.body["foods"]:
            if "holds" in f:
                f["holds"] = [k for k in f["holds"] if k not in dead_keys]
                if not f["holds"]:
                    del f["holds"]
        for s in steps:
            if "loads" in s:
                s["loads"] = {k: v for k, v in s["loads"].items() if k not in dead_keys}
                if not s["loads"]:
                    del s["loads"]

    def remove_alloc(self, step: str, akey: str) -> None:
        s = self.step(step)
        s["equipment"] = [a for a in s.get("equipment", []) if a["akey"] != akey]
        if not s["equipment"]:
            del s["equipment"]
        for f in self.body.get("foods", []):
            if akey in f.get("holds", []):
                f["holds"].remove(akey)
                if not f["holds"]:
                    del f["holds"]
        for st in self.body.get("steps", []):
            st.get("loads", {}).pop(akey, None)
            if "loads" in st and not st["loads"]:
                del st["loads"]

    def retarget(self, pkey: str, ref) -> None:
        """Point an ingredient-bound food (or, for a step, nothing) at a different ingredient reference."""
        f = self.food(pkey)
        if "ingredient" not in f:
            raise DraftError(f"{pkey!r} is not bound to an ingredient")
        f["ingredient"] = ref

    # ---- order ---------------------------------------------------------------------------------------------------

    def renumber(self) -> None:
        """Make ``seq`` contiguous (1..n) in the present order, for steps and for initial foods."""
        steps = sorted(self.body.get("steps", []), key=lambda s: (s.get("seq", 10**9), s["pkey"]))
        for i, s in enumerate(steps, 1):
            s["seq"] = i
        initial = [f for f in self.body.get("foods", []) if self.producer(f["pkey"]) is None]
        for i, f in enumerate(sorted(initial, key=lambda f: (f.get("seq", 10**9), f["pkey"])), 1):
            f["seq"] = i

    def move_step(self, step: str, to: int) -> None:
        """Move a step to position ``to`` (1-based) in the display order."""
        steps = sorted(self.body["steps"], key=lambda s: (s.get("seq", 10**9), s["pkey"]))
        s = self.step(step)
        steps.remove(s)
        steps.insert(max(0, min(to - 1, len(steps))), s)
        for i, st in enumerate(steps, 1):
            st["seq"] = i

    # ---- menus ---------------------------------------------------------------------------------------------------

    def add_member(self, recipe, scale: str | None = None) -> str:
        m: dict = {"mkey": self.new_key(), "recipe": recipe}
        if scale is not None:
            m["scale"] = scale
        self._list("members").append(m)
        return m["mkey"]

    def remove_member(self, mkey: str) -> None:
        self.body["members"] = [m for m in self.body.get("members", []) if m["mkey"] != mkey]
        if not self.body["members"]:
            del self.body["members"]
        for s in self.body.get("steps", []):
            if "in" in s:
                s["in"] = [x for x in s["in"] if not x.startswith(mkey + ".")]
                if not s["in"]:
                    del s["in"]

    def consume_member_food(self, step: str, mkey: str, pkey: str) -> None:
        """Make a menu step consume a final food of a member recipe (``mkey.pkey``)."""
        s = self.step(step)
        ref = f"{mkey}.{pkey}"
        if any(ref in st.get("in", []) for st in self.body["steps"]):
            raise DraftError(f"{ref} is already consumed")
        s.setdefault("in", []).append(ref)

    def set_member(self, mkey: str, scale: str | None) -> None:
        """Change a member's portions multiplier (``None`` removes it: the default of 1)."""
        m = next((m for m in self.body.get("members", []) if m["mkey"] == mkey), None)
        if m is None:
            raise DraftError(f"no member {mkey!r}")
        if scale is None:
            m.pop("scale", None)
        else:
            m["scale"] = scale

    def unconsume_member_food(self, step: str, mkey: str, pkey: str) -> None:
        s = self.step(step)
        ref = f"{mkey}.{pkey}"
        if ref not in s.get("in", []):
            raise DraftError(f"{step!r} does not consume {ref}")
        s["in"].remove(ref)
        if not s["in"]:
            del s["in"]
