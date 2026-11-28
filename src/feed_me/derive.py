"""Deriving new graphs from existing ones: forks, reference updates, menus and dishes (docs/design/identity.md 5.4, 7.2, 10).

Nothing here changes a finalized version.  Each operation creates or edits a *working copy* (a draft), which is finalized
later like any other.
"""

import copy

from .draft import Draft
from .library import Library, LibraryError
from .refs import UUID, VID, ref_slots


def _version_of(lib: Library, source: str) -> str:
    """A version to start from: ``source`` is a version ID, or a lineage (its single head, or the catalog pin for someone else's)."""
    if VID.match(source):
        if not lib.store.has_version(source):
            raise LibraryError(f"this library does not hold {source[:19]}…")
        return source
    info = lib.store.lineage(source)
    if info is None:
        raise LibraryError(f"unknown lineage {source}")
    pins = [e["target"]["vid"] for e in lib.entries(source) if e["target"].get("vid")]
    heads = lib.store.heads(source)
    if info["author"] != lib.uid and pins:
        return pins[-1]
    if len(heads) == 1:
        return heads[0]
    raise LibraryError(f"{source} has {len(heads)} heads; give a version ID")


def fork(lib: Library, source: str, *, name: str | None = None, slug: str | None = None, lid: str | None = None) -> Draft:
    """A new lineage of mine that starts as a copy of a version (mine or someone else's) and cites it in ``from``.

    The original is untouched.  References inside the copy stay pinned to the exact versions the original used.
    """
    vid = _version_of(lib, source)
    view = lib.view(vid)
    if not view.readable:
        raise LibraryError(f"generation {view.source} is newer than this software understands; it cannot be forked")
    body = copy.deepcopy(view.body)
    body.pop("prev", None)
    body.update(lid=lid or lib.env.uuid(), author=lib.uid, **{"from": [vid]})
    if name:
        body["name"] = name
    d = Draft(body, lib.env.key)
    lib.save(d)
    lib.bind_slug(f"{body['type']}:{slug}" if slug else lib.unique_slug(body["type"], body["name"]), body["lid"])
    return d


def update_references(lib: Library, lid: str, *, only: set[str] | None = None) -> list[dict]:
    """Move the pinned references of my working copy to the newest version I hold of what they point at.

    A reference to one of my own lineages becomes floating (it follows my head); one to someone else's is pinned to its newest
    version.  Lineages with several heads are left alone.  Returns what changed: ``{"slot", "from", "to"}``.
    """
    d = lib.revise(lid)
    changes = []
    for container, key, _role in ref_slots(d.body):
        ref = container[key]
        if not isinstance(ref, str) or not VID.match(ref):
            continue
        dep = lib.store.lineage_of(ref)
        if dep is None or (only is not None and dep not in only):
            continue
        heads = lib.store.heads(dep)
        mine = lib.store.lineage(dep)["author"] == lib.uid
        if len(heads) != 1 or (heads[0] == ref and not mine):
            continue
        new = dep if mine else heads[0]
        if new != ref:
            changes.append({"slot": container.get("pkey") or container.get("mkey") or key, "from": ref, "to": new})
            container[key] = new
    if changes:
        lib.save(d)
    return changes


def final_foods(lib: Library, recipe: str) -> list[dict]:
    """The foods a recipe (a lineage or version) ends with: what a menu can consume.  ``{"pkey", "name", "qty"}``."""
    body = lib.view(_version_of(lib, recipe)).body
    consumed = {x for s in body.get("steps", []) for x in s.get("in", [])}
    return [{"pkey": f["pkey"], "name": f.get("name"), "qty": f.get("qty")} for f in body.get("foods", [])
            if f["pkey"] not in consumed and not f.get("virtual") and f["pkey"] in
            {o for s in body.get("steps", []) for o in s.get("out", [])}]


def compose_menu(lib: Library, name: str, members: list[tuple[str, str | None]], *, slug: str | None = None) -> Draft:
    """A menu draft with recipes as members.  Each member is ``(recipe, scale)``: a lineage of mine (kept floating), or a
    version or someone else's lineage (pinned).  Add the menu's own steps with :meth:`Draft.add_step` and
    :meth:`Draft.consume_member_food`; :func:`final_foods` says what each recipe offers."""
    d = lib.create("menu", name, slug=slug)
    for recipe, scale in members:
        info = lib.store.lineage(recipe) if UUID.match(recipe) else None
        ref = recipe if info and info["author"] == lib.uid else _version_of(lib, recipe)
        lib_type = lib.store.lineage(lib.store.lineage_of(ref) if VID.match(ref) else ref)["type"]
        if lib_type != "recipe":
            raise LibraryError("only recipes can be members of a menu")
        d.add_member(ref, scale)
    lib.save(d)
    return d


def new_dish(lib: Library, of: str, *, name: str | None = None, slug: str | None = None, **fields) -> Draft:
    """A dish (of a recipe) or meal (of a menu) draft: the record of cooking it.  Set ``prepare`` and ``product`` on it."""
    vid = _version_of(lib, of)
    lid = lib.store.lineage_of(vid)
    kind = lib.store.lineage(lid)["type"]
    if kind not in ("recipe", "menu"):
        raise LibraryError("a dish is made from a recipe and a meal from a menu")
    type_ = "dish" if kind == "recipe" else "meal"
    # a dish pins the exact version cooked (identity 10.5); naming one of my own lineages leaves it floating until finalize pins it
    ref = lid if UUID.match(of) and lib.store.lineage(lid)["author"] == lib.uid else vid
    name = name or f"{lib.name_of(lid)} (cooked)"
    d = Draft.create(type_, name, lib.uid, lib.env.uuid(), lib.env.key, of=ref, of_lid=lid, **fields)
    lib.save(d)
    lib.bind_slug(f"{type_}:{slug}" if slug else lib.unique_slug(type_, name), d.lid)
    return d


def conflict_copy(lib: Library, lid: str, label: str = "conflict") -> Draft:
    """Keep a copy of a working copy as a new lineage (used when two devices edited one draft; identity 5.7)."""
    d = lib.draft(lid)
    if d is None:
        raise LibraryError("no working copy to copy")
    body = copy.deepcopy(d.body)
    body.update(lid=lib.env.uuid(), name=f"{body['name']} ({label})")
    body.pop("from", None)
    copy_ = Draft(body, lib.env.key)
    lib.save(copy_)
    lib.bind_slug(lib.unique_slug(body["type"], body["name"]), body["lid"])
    return copy_
