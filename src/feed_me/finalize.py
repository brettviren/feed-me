"""Finalizing: turning working copies into immutable versions (docs/design/identity.md 5.5).

``plan`` works out, without changing anything, which lineages would gain a version, in dependency order, with the version IDs they
would get.  ``finalize`` runs that plan.  Finalizing is a snapshot: the working copy stays, floating on its references, and
its ``base`` moves to the new version.  It is idempotent: finalizing an unchanged working copy makes nothing.

References from a draft are floating lineage IDs; a version pins version IDs.  For each dependency of a working copy:

* one of my lineages with changes (or never finalized): finalize it too, or, if the caller chose ``"head"``, pin its last version;
* one of my lineages without changes: pin its head;
* someone else's lineage: pin the version my catalog pinned, else the newest I hold;
* an unresolved reference, or a version I do not hold: the plan has a problem and nothing can be finalized.
"""

from dataclasses import dataclass, field

from .canon import vid_of
from .refs import UUID, VID, ref_slots
from .validate import validate_body
from .versions import make_version, pin_body

ROLE_TYPES = {"ingredient": ("ingredient",), "equipment": ("equipment",), "recipe": ("recipe",), "graph": ("recipe", "menu")}


@dataclass
class PlanItem:
    lid: str
    type: str
    name: str | None
    action: str  # "new" (first version), "revise" (another version), "unchanged"
    vid: str | None  # the version this lineage will have (or has, if unchanged)
    base: str | None = None
    prev: list[str] = field(default_factory=list)
    reason: str = ""
    body: dict | None = None  # the final body, when a version will be made
    own: bool = True


@dataclass
class Plan:
    root: str
    items: list[PlanItem] = field(default_factory=list)  # dependencies first, the root last
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems

    @property
    def creates(self) -> list[PlanItem]:
        """The versions that finalizing will make, in order."""
        return [i for i in self.items if i.action != "unchanged"]

    def item(self, lid: str) -> PlanItem:
        return next(i for i in self.items if i.lid == lid)

    @property
    def vid(self) -> str | None:
        return self.item(self.root).vid if self.items else None


@dataclass
class Result:
    plan: Plan
    versions: list[str]  # the version IDs made, dependencies first

    @property
    def vid(self) -> str | None:
        return self.plan.vid


class _Planner:
    def __init__(self, lib, choices, merge_root):
        self.lib, self.choices, self.merge_root = lib, choices or {}, merge_root
        self.plan = Plan(root="")
        self.done: dict[str, PlanItem | None] = {}
        self.stack: list[str] = []

    def problem(self, msg: str) -> None:
        self.plan.problems.append(msg)

    def pin_for_other(self, lid: str, name: str) -> str | None:
        """The version of someone else's lineage that a draft of mine should pin."""
        pins = [e["target"]["vid"] for e in self.lib.entries(lid) if e["target"].get("vid")]
        if pins:
            return pins[-1]
        heads = self.lib.store.heads(lid)
        if len(heads) == 1:
            return heads[0]
        self.problem(f"{name}: no version of {lid} to pin" if not heads else f"{name}: {lid} has several heads and no catalog pin")
        return None

    def visit(self, lid: str, as_dep: bool = False) -> PlanItem | None:
        if lid in self.done:
            return self.done[lid]
        lib = self.lib
        if lid in self.stack:
            self.problem(f"dependency cycle through {lid}")
            return None
        info = lib.store.lineage(lid)
        if info is None:
            self.problem(f"unknown lineage {lid}")
            self.done[lid] = None
            return None
        name = lib.name_of(lid)
        if info["author"] != lib.uid:
            vid = self.pin_for_other(lid, name or lid)
            item = PlanItem(lid, info["type"], name, "unchanged", vid, reason="someone else's lineage", own=False)
            self.done[lid] = item if vid else None
            if vid:
                self.plan.items.append(item)
            return self.done[lid]
        self.stack.append(lid)
        try:
            item = self._own(lid, info, name, as_dep)
        finally:
            self.stack.pop()
        self.done[lid] = item
        if item is not None:
            self.plan.items.append(item)
        return item

    def _own(self, lid, info, name, as_dep) -> PlanItem | None:
        lib = self.lib
        heads = lib.store.heads(lid)
        d = lib.draft(lid)
        if d is None or (as_dep and self.choices.get(lid) == "head"):
            if len(heads) == 1:
                return PlanItem(lid, info["type"], name, "unchanged", heads[0], reason="no changes" if d is None else "pinned to its last version")
            self.problem(f"{name or lid}: " + ("has diverged heads; merge them first" if heads else "has never been finalized"))
            return None
        body = d.snapshot()
        if not lib.slug_of(lid):
            self.problem(f"{name or lid}: needs a slug before it can be finalized")
        pins: dict[str, str] = {}
        for container, key, role in ref_slots(body):
            ref = container[key]
            where = f"{name or lid}: {key} of {container.get('pkey') or container.get('mkey') or 'the body'}"
            if isinstance(ref, dict):
                self.problem(f"{where} is unresolved ({ref['unresolved']!r})")
            elif VID.match(ref):
                dep_lid = lib.store.lineage_of(ref)
                if dep_lid is None:
                    self.problem(f"{where} pins {ref[:19]}…, a version this library does not hold")
                else:
                    self._check_type(where, dep_lid, role)
            elif UUID.match(ref):
                child = self.visit(ref, as_dep=True)
                if child is not None:
                    self._check_type(where, ref, role)
                    pins[ref] = child.vid
            else:
                self.problem(f"{where} is not a reference")
        if info["type"] in ("dish", "meal") and "of" in body:
            of_lid = body["of"] if UUID.match(body["of"]) else lib.store.lineage_of(body["of"])
            if of_lid and of_lid != body.get("of_lid"):
                self.problem(f"{name or lid}: of_lid does not match the lineage of 'of'")
        base = d.base if d.base and lib.store.has_version(d.base) else None
        prev = sorted(heads) if (self.merge_root and lid == self.plan.root) else ([base] if base else [])
        if self.plan.problems:
            return PlanItem(lid, info["type"], name, "unchanged", None, base, prev, "blocked by problems")
        try:
            if base:  # unchanged means: the same content as the version it grew from, with that version's own prev
                same = pin_body(body, pins, lib.store.get_version(base)["body"].get("prev", []))
                if vid_of(same) == base and len(prev) <= 1:
                    return PlanItem(lid, info["type"], name, "unchanged", base, base, [], "no changes")
            final = pin_body(body, pins, prev)
        except KeyError as e:
            self.problem(f"{name or lid}: {e.args[0]}")
            return None
        for p in validate_body(final, "final", lib.registry):
            self.problem(f"{name or lid}: {p}")
        vid = vid_of(final)
        if lib.store.has_version(vid):
            return PlanItem(lid, info["type"], name, "unchanged", vid, base, prev, "this content is already a version")
        action = "revise" if base or heads else "new"
        why = ("first version" if action == "new" else "changed") + (" (merging heads)" if len(prev) > 1 else "")
        if as_dep:
            why += "; finalized because something that depends on it is being finalized"
        return PlanItem(lid, info["type"], name, action, vid, base, prev, why, final)

    def _check_type(self, where: str, dep_lid: str, role: str) -> None:
        t = self.lib.store.lineage(dep_lid)
        if t and t["type"] not in ROLE_TYPES[role]:
            self.problem(f"{where} must be a {' or '.join(ROLE_TYPES[role])}, not a {t['type']}")


def plan(lib, lid: str, *, choices: dict[str, str] | None = None, merge: bool = False) -> Plan:
    """What finalizing ``lid`` would do.  ``choices`` maps a dependency's lineage to ``"head"`` to pin its last version instead of
    finalizing its changes.  ``merge=True`` makes the new version list every current head of ``lid`` in ``prev``."""
    p = _Planner(lib, choices, merge)
    p.plan.root = lid
    p.visit(lid)
    return p.plan


def finalize(lib, lid: str, *, choices: dict[str, str] | None = None, merge: bool = False, plan_: Plan | None = None) -> Result:
    """Finalize ``lid`` and whatever it depends on that has changes.  Raises ``LibraryError`` listing the problems if the plan has any."""
    from .library import LibraryError

    pl = plan_ or plan(lib, lid, choices=choices, merge=merge)
    if not pl.ok:
        raise LibraryError("cannot finalize: " + "; ".join(pl.problems))
    made = []
    for item in pl.creates:
        env = {"finalized_at": lib.env.now(), "device": lib.env.device}
        slug = lib.slug_of(item.lid)
        if slug:
            env["slug"] = slug
        line = make_version(item.body, env)
        assert line["id"] == item.vid, "the plan and the finalized version disagree"
        lib.store.put_version(line)
        made.append(item.vid)
    for item in pl.items:  # a working copy whose content is now a version grew from that version
        if item.own and item.vid and (item.body is not None or item.reason == "this content is already a version"):
            d = lib.draft(item.lid)
            if d is not None and d.base != item.vid:
                lib.save(d, base=item.vid)
    if made and lib.auto_reconcile:
        lib.reconcile(vids=made)
    return Result(pl, made)
