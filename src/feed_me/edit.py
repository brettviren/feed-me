"""Edits a user interface makes to menus, dishes, meals and external attributes (docs/design/menus-and-editing.md).

Every function takes the library and the *lineage* it changes, plus plain values as a form delivers them: text.  For a text
value, ``None`` means "leave it" and the empty string means "remove it".  A change goes to the lineage's working copy (a
draft; one is started from the current version when there is none), which :func:`publish` turns into a version.  A person's
mistake (a duration that is not one, a menu with nothing to serve) raises :class:`EditError` with the reason in words.

Nothing here knows HTML or HTTP, so the same functions serve the command line and the PWA's protocol later.
"""

import re
from collections.abc import Sequence

from . import derive
from .draft import Draft, DraftError
from .library import Library, LibraryError
from .refs import UUID, VID
from .store import StoreError
from .textcodec import TextError, parse_dur, parse_qty

MENU_FIELDS = ("name", "title", "description", "notes", "course", "tags")
DISH_FIELDS = ("name", "title", "description", "tags")
FIELDS = {"menu": MENU_FIELDS, "meal": DISH_FIELDS, "dish": DISH_FIELDS}
RATING_DIMS = ("ease", "enjoyment", "taste", "repeat")
LINK_KINDS = ("source", "wikipedia", "video", "other")
ATTRS = ("tag", "rating", "note", "link", "tag_rel")


class EditError(LibraryError):
    """A change that cannot be made, with the reason."""


# ---- reading what a form sent -----------------------------------------------------------------------------------------


def _clean(v: str | None) -> str | None:
    return None if v is None else " ".join(v.split())


def _words(text: str) -> list[str]:
    """``"Sunday, kid-friendly"`` to ``["kid-friendly", "sunday"]`` (tags are lowercase words)."""
    out = sorted({re.sub(r"[^a-z0-9_-]+", "-", w.lower()).strip("-") for w in re.split(r"[,\s]+", text) if w.strip()} - {""})
    return out


def _dur(text: str) -> int:
    """A duration: ``90`` is minutes, ``1h30m`` or ``45m`` as written."""
    text = text.strip()
    try:
        return int(text) * 60 if text.isdigit() else parse_dur(text)
    except TextError as e:
        raise EditError(str(e)) from e


def _qty(text: str) -> dict:
    try:
        return parse_qty(text.strip())
    except TextError as e:
        raise EditError(str(e)) from e


def _score(text: str, what: str) -> int:
    if not text.strip().isdigit() or not 1 <= int(text) <= 5:
        raise EditError(f"{what} is a score from 1 to 5, not {text!r}")
    return int(text)


def _when(text: str) -> str:
    """``2026-01-04 16:00`` or ``2026-01-04T16:00`` (UTC) as the schema's time."""
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})(?::(\d{2}))?Z?", text.strip())
    if not m:
        raise EditError(f"a time is like 2026-01-04 16:00 (UTC), not {text!r}")
    return f"{m[1]}T{m[2]}:{m[3] or '00'}Z"


def _scale(text: str) -> str:
    try:
        return parse_qty(f"{text.strip()} x")["v"]
    except TextError as e:
        raise EditError(f"a multiplier is a number like 2 or 0.5, not {text!r}") from e


# ---- the working copy -------------------------------------------------------------------------------------------------


def _working(lib: Library, lid: str, *types: str) -> Draft:
    info = lib.store.lineage(lid)
    if info is None:
        raise EditError(f"no such item {lid}")
    if types and info["type"] not in types:
        raise EditError(f"{info['type']} cannot be edited this way (only {', '.join(types)})")
    if info["author"] != lib.uid:
        raise EditError("this belongs to someone else; make your own copy (fork) to change it")
    try:
        return lib.revise(lid)
    except LibraryError as e:
        raise EditError(str(e)) from e


def _keep(lib: Library, d: Draft) -> None:
    lib.save(d)


def problems(lib: Library, lid: str) -> list[str]:
    """What stops the working copy from being finalized (empty when it can be, or when there is no working copy)."""
    d = lib.draft(lid)
    if d is None:
        return []
    plan = lib.plan_finalize(lid)
    return list(plan.problems)


def publish(lib: Library, lid: str) -> str:
    """Finalize the working copy: the new version's ID.  Raises :class:`EditError` listing what is wrong."""
    plan = lib.plan_finalize(lid)
    if not plan.ok:
        raise EditError("; ".join(plan.problems))
    return lib.finalize(lid).vid


def revert(lib: Library, lid: str) -> None:
    """Throw away unfinalized changes.  A lineage that never had a version disappears altogether."""
    lib._own(lid)
    lib.discard(lid)


def delete_item(lib: Library, lid: str) -> str:
    """Remove something of mine from every catalog and drop its working copy.  Finalized versions are immutable and stay (others
    may hold them, and dishes may cite them), so this reports ``"discarded"`` for a lineage that never had a version and
    ``"unfiled"`` otherwise."""
    lib._own(lid)
    for e in lib.entries(lid):
        lib.remove_item(e["eid"], catalog=e["catalog"])
    never = not lib.store.versions(lid)
    lib.discard(lid)
    return "discarded" if never else "unfiled"


def set_fields(lib: Library, lid: str, **fields: str | None) -> None:
    """Change the descriptive fields of a menu, dish or meal: name, title, description, notes, course, tags."""
    d = _working(lib, lid, "menu", "dish", "meal")
    allowed = FIELDS[d.type]
    for k, v in fields.items():
        if k not in allowed:
            raise EditError(f"{d.type} has no {k!r}")
        if v is None:
            continue
        if k in ("course", "tags"):
            vals = _words(v)
            bad = [w for w in vals if k == "course" and w not in derive_courses()]
            if bad:
                raise EditError(f"not a course: {', '.join(bad)} (one of {', '.join(derive_courses())})")
            d.set(**{k: vals or None})
        elif k in ("notes", "description"):
            d.set(**{k: v.strip() or None})
        else:
            v = _clean(v)
            if k == "name" and not v:
                raise EditError("a name is needed")
            d.set(**{k: v or None})
    _keep(lib, d)


def derive_courses() -> tuple[str, ...]:
    from .search import COURSES

    return COURSES


# ---- filing -----------------------------------------------------------------------------------------------------------


def file_in(lib: Library, lid: str, catalog: str | None = None, folder: str | None = None) -> str | None:
    """File an item of mine in a catalog (by slug or ID; default ``Mine``) and folder (by eid).  ``None`` when it is already there."""
    lib._own(lid)
    rec = lib.catalog_by_ref(catalog) if catalog else lib.catalog("Mine")
    if rec is None:
        raise EditError(f"no catalog {catalog!r}")
    here = [e for e in lib.entries(lid) if e["catalog"] == rec["name"] and e.get("parent") == (folder or None) and "vid" not in e["target"]]
    if here:
        return None
    try:
        return lib.add_entry({"lid": lid}, folder or None, catalog=rec["name"])
    except LibraryError as e:
        raise EditError(str(e)) from e


def unfile(lib: Library, eid: str, catalog: str) -> None:
    rec = lib.catalog_by_ref(catalog)
    if rec is None:
        raise EditError(f"no catalog {catalog!r}")
    try:
        lib.remove_item(eid, catalog=rec["name"])
    except LibraryError as e:
        raise EditError(str(e)) from e


def new_folder(lib: Library, catalog: str, name: str, parent: str | None = None) -> str:
    rec = lib.catalog_by_ref(catalog)
    if rec is None:
        raise EditError(f"no catalog {catalog!r}")
    name = _clean(name)
    if not name:
        raise EditError("a folder needs a name")
    try:
        return lib.add_folder(name, parent or None, catalog=rec["name"])
    except LibraryError as e:
        raise EditError(str(e)) from e


def new_catalog(lib: Library, name: str) -> dict:
    name = _clean(name)
    if not name:
        raise EditError("a catalog needs a name")
    if any(c["name"] == name for c in lib.catalogs()):
        raise EditError(f"there is already a catalog named {name!r}")
    return lib.catalog(name)


# ---- menus ------------------------------------------------------------------------------------------------------------


def _recipe_ref(lib: Library, ref: str) -> str:
    """What a menu member holds for a recipe: my own lineage floats; anything else is pinned to the version I would see."""
    info = lib.store.lineage(ref) if UUID.match(ref) else None
    if info is None and not VID.match(ref):
        raise EditError(f"no such recipe {ref!r}")
    if info is not None and info["type"] != "recipe":
        raise EditError(f"{lib.name_of(ref)!r} is a {info['type']}: only recipes can be members of a menu")
    if info is not None and info["author"] == lib.uid:
        return ref
    try:
        return derive._version_of(lib, ref)
    except LibraryError as e:
        raise EditError(str(e)) from e


def create_menu(lib: Library, name: str, recipes: Sequence[tuple[str, str | None]], *, serve_minutes: int | None = 5,
                description: str | None = None, catalog: str | None = None, folder: str | None = None) -> str:
    """A new menu (a working copy) of recipes, each with an optional portions multiplier.

    With ``serve_minutes`` the menu gets one stitching step, *Serve*, that consumes every final food of every member and makes the
    meal; without it the menu is only valid once you add steps yourself (or when it has just one member).  The menu is filed in
    ``catalog``/``folder`` (default: the catalog ``Mine``)."""
    name = _clean(name)
    if not name:
        raise EditError("a menu needs a name")
    if not recipes:
        raise EditError("a menu needs at least one recipe")
    members = [(_recipe_ref(lib, r), None if s is None or not s.strip() else _scale(s)) for r, s in recipes]
    d = derive.compose_menu(lib, name, members)
    if description and description.strip():
        d.set(description=description.strip())
    if serve_minutes is not None:
        serve = d.add_step("Serve", duration=serve_minutes * 60, active=serve_minutes * 60, outs=[d.add_food(name)])
        for m in d.body["members"]:
            for f in derive.final_foods(lib, m["recipe"] if VID.match(m["recipe"]) else lib.store.heads(m["recipe"])[-1]):
                d.consume_member_food(serve, m["mkey"], f["pkey"])
    _keep(lib, d)
    file_in(lib, d.lid, catalog, folder)
    return d.lid


def add_member(lib: Library, lid: str, recipe: str, scale: str | None = None) -> str:
    """Add a recipe to a menu.  Its final foods are not consumed by anything until a step takes them."""
    d = _working(lib, lid, "menu")
    mkey = d.add_member(_recipe_ref(lib, recipe), _scale(scale) if scale and scale.strip() else None)
    _keep(lib, d)
    return mkey


def set_member_scale(lib: Library, lid: str, mkey: str, scale: str) -> None:
    d = _working(lib, lid, "menu")
    try:
        d.set_member(mkey, _scale(scale) if scale.strip() else None)
    except DraftError as e:
        raise EditError(str(e)) from e
    _keep(lib, d)


def remove_member(lib: Library, lid: str, mkey: str) -> None:
    d = _working(lib, lid, "menu")
    if not any(m["mkey"] == mkey for m in d.body.get("members", [])):
        raise EditError(f"no member {mkey!r}")
    if len(d.body["members"]) == 1:
        raise EditError("a menu keeps at least one recipe; delete the menu instead")
    d.remove_member(mkey)
    _keep(lib, d)


def member_foods(lib: Library, lid: str) -> list[dict]:
    """What a menu's steps can consume: each member's final foods, as ``{"ref": "mkey.pkey", "member", "name", "taken_by"}``."""
    d = lib.draft(lid)
    body = d.body if d is not None else lib.view(lib.store.heads(lid)[-1]).body
    taken = {x: s for s in body.get("steps", []) for x in s.get("in", []) if "." in x}
    out = []
    for m in body.get("members", []):
        rv = m["recipe"] if VID.match(m["recipe"]) else (lib.store.heads(m["recipe"]) or [None])[-1]
        if rv is None:
            continue
        rname = lib.view(rv).body["name"]
        for f in derive.final_foods(lib, rv):
            ref = f"{m['mkey']}.{f['pkey']}"
            out.append({"ref": ref, "mkey": m["mkey"], "member": rname, "name": f["name"] or "(unnamed)", "qty": f["qty"],
                        "taken_by": taken.get(ref, {}).get("pkey")})
    return out


def _put(container: dict, key: str, value) -> None:
    """Set ``container[key]``, or remove it when the value is empty."""
    if value:
        container[key] = value
    else:
        container.pop(key, None)


def _apply_step(d: Draft, pkey: str, *, name, duration, active, text, consumes) -> None:
    s = d.step(pkey)
    if name is not None:
        _put(s, "name", _clean(name))
    if duration is not None:
        if not duration.strip():
            raise EditError("a step needs a duration")
        s["duration"] = _dur(duration)
    if active is not None:
        if active.strip():
            s["active"] = _dur(active)
        else:
            s.pop("active", None)
    if text is not None:
        _put(s, "text", text.strip())
    if consumes is not None:
        have = [x for x in s.get("in", []) if "." in x]
        for ref in have:
            if ref not in consumes:
                d.unconsume_member_food(pkey, *ref.split("."))
        for ref in consumes:
            if ref not in have:
                try:
                    d.consume_member_food(pkey, *ref.split("."))
                except DraftError as e:
                    raise EditError(str(e)) from e


def add_step(lib: Library, lid: str, name: str, duration: str, *, active: str | None = None, text: str | None = None,
             consumes: Sequence[str] = (), makes: str | None = None, makes_qty: str | None = None) -> str:
    """A step of the menu's own (it stitches member foods together).  ``consumes`` are ``mkey.pkey`` refs; ``makes`` names the
    food it produces (with an optional quantity such as ``6 portion``)."""
    d = _working(lib, lid, "menu")
    if not _clean(name):
        raise EditError("a step needs a name")
    pkey = d.add_step(_clean(name), duration=_dur(duration or ""))
    _apply_step(d, pkey, name=None, duration=None, active=active, text=text, consumes=list(consumes))
    if makes and makes.strip():
        d.produce(pkey, d.add_food(_clean(makes), amount=_qty(makes_qty) if makes_qty and makes_qty.strip() else None))
    _keep(lib, d)
    return pkey


def update_step(lib: Library, lid: str, pkey: str, *, name=None, duration=None, active=None, text=None,
                consumes: Sequence[str] | None = None) -> None:
    d = _working(lib, lid, "menu")
    try:
        _apply_step(d, pkey, name=name, duration=duration, active=active, text=text,
                    consumes=None if consumes is None else list(consumes))
    except DraftError as e:
        raise EditError(str(e)) from e
    _keep(lib, d)


def remove_step(lib: Library, lid: str, pkey: str) -> None:
    d = _working(lib, lid, "menu")
    try:
        d.remove(pkey)
    except DraftError as e:
        raise EditError(str(e)) from e
    _keep(lib, d)


def update_food(lib: Library, lid: str, pkey: str, *, name: str | None = None, qty: str | None = None) -> None:
    """Name a food a menu step makes, or give its quantity (``6 portion``)."""
    d = _working(lib, lid, "menu")
    try:
        f = d.food(pkey)
    except DraftError as e:
        raise EditError(str(e)) from e
    if name is not None:
        _put(f, "name", _clean(name))
    if qty is not None:
        _put(f, "qty", _qty(qty) if qty.strip() else "")
    _keep(lib, d)


# ---- dishes and meals -------------------------------------------------------------------------------------------------


def cook(lib: Library, of: str, *, name: str | None = None, catalog: str | None = None, folder: str | None = None,
         **record: str | None) -> str:
    """Record that a recipe (a dish) or a menu (a meal) was cooked: a new working copy, filed.  ``record`` takes the fields of
    :func:`set_record`."""
    try:
        d = derive.new_dish(lib, of, name=_clean(name) or None)
    except LibraryError as e:
        raise EditError(str(e)) from e
    file_in(lib, d.lid, catalog, folder)
    if record:
        set_record(lib, d.lid, **record)
    return d.lid


def set_record(lib: Library, lid: str, *, began=None, duration=None, cooks=None, scale=None, notes=None, accuracy=None,
               difficulty=None, product_name=None, product_qty=None, product_notes=None, enjoyment=None) -> None:
    """What the cook recorded.  ``began`` is a UTC time (``2026-01-04 16:00``); ``duration`` ``1h45m`` (or minutes);
    ``cooks`` a comma list of handles of people here, or names; ``accuracy`` and ``difficulty`` and ``enjoyment`` 1 to 5."""
    d = _working(lib, lid, "dish", "meal")
    prepare, product = dict(d.body.get("prepare", {})), dict(d.body.get("product", {}))

    def put(target: dict, key: str, value: str | None, parse=lambda v: v.strip()):
        if value is None:
            return
        if not value.strip():
            target.pop(key, None)
        else:
            target[key] = parse(value)

    put(prepare, "began", began, _when)
    put(prepare, "duration", duration, _dur)
    put(prepare, "cooks", cooks, lambda v: [_cook(lib, c) for c in v.split(",") if c.strip()])
    put(prepare, "scale", scale, _scale)
    put(prepare, "notes", notes)
    put(prepare, "accuracy", accuracy, lambda v: _score(v, "accuracy"))
    put(prepare, "difficulty", difficulty, lambda v: _score(v, "difficulty"))
    put(product, "name", product_name, _clean)
    put(product, "qty", product_qty, _qty)
    put(product, "notes", product_notes)
    put(product, "enjoyment", enjoyment, lambda v: _score(v, "enjoyment"))
    d.set(prepare=prepare or None, product=product or None)
    _keep(lib, d)


def _cook(lib: Library, who: str) -> str:
    """A person here by handle, else the name as written."""
    who = who.strip()
    for u in lib.store.list_records("user"):
        if who in (u["id"], u.get("handle")):
            return u["id"]
    return who


# ---- external attributes ----------------------------------------------------------------------------------------------


def target(lib: Library, lid: str, *, scope: str = "item", vid: str | None = None, pkey: str | None = None) -> dict:
    """What an annotation is about: the whole item (``item``: its lineage, so it follows new versions), this exact version
    (``version``), or one food or step (``part``, of the lineage; with ``vid`` of that version)."""
    if lib.store.lineage(lid) is None:
        raise EditError(f"no such item {lid}")
    if scope == "item":
        return {"lid": lid}
    if scope == "version":
        if not vid or lib.store.lineage_of(vid) != lid:
            raise EditError("that version is not of this item")
        return {"vid": vid}
    if scope == "part":
        if not pkey:
            raise EditError("say which step or food")
        return {"vid": vid, "pkey": pkey} if vid else {"lid": lid, "pkey": pkey}
    raise EditError(f"unknown scope {scope!r}")


def add_attribute(lib: Library, kind: str, targets: list[dict], **values: str | None) -> str:
    """Add an external attribute of mine.  ``kind`` and its values:

    * ``tag``: ``word``; ``rating``: ``dim`` (ease, enjoyment, taste, repeat) and ``score`` (1 to 5; rating the same thing again
      replaces the earlier score); ``note``: ``text``; ``link``: ``url``, ``title``, ``link_kind``;
    * ``tag_rel`` (about a tag, ``targets=[{"tag": word}]``): ``isa``, the broader tag.
    """
    if kind not in ATTRS:
        raise EditError(f"unknown kind of attribute {kind!r}")
    v = {k: (x or "").strip() for k, x in values.items()}
    if kind == "tag":
        words = _words(v.get("word", ""))
        if not words:
            raise EditError("a tag is a word")
        ids = []
        for w in words:
            dup = [r for r in lib.annotations("tag") if r["value"] == w and r["targets"] == targets]
            ids.append(dup[0]["id"] if dup else _write(lib, targets, "tag", w))
        return ids[0]
    if kind == "rating":
        dim = v.get("dim", "")
        if dim not in RATING_DIMS:
            raise EditError(f"rate one of: {', '.join(RATING_DIMS)}")
        value = {"dim": dim, "score": _score(v.get("score", ""), "a rating")}
        same = [r for r in lib.annotations("rating") if r["targets"] == targets and r["value"]["dim"] == dim]
        if same:
            lib.update_annotation(same[0]["id"], value)
            return same[0]["id"]
        return _write(lib, targets, "rating", value)
    if kind == "note":
        if not v.get("text"):
            raise EditError("a note needs some text")
        return _write(lib, targets, "note", {"text": values["text"].strip()})
    if kind == "link":
        if v.get("link_kind") and v["link_kind"] not in LINK_KINDS:
            raise EditError(f"a link is one of: {', '.join(LINK_KINDS)}")
        value = {"url": v.get("url", ""), **({"title": v["title"]} if v.get("title") else {}),
                 **({"kind": v["link_kind"]} if v.get("link_kind") else {})}
        return _write(lib, targets, "link", value)
    word, isa = (_words(v.get("tag", "")) or [""])[0], (_words(v.get("isa", "")) or [""])[0]
    if not word or not isa:
        raise EditError("say which tag, and the broader tag it is a kind of")
    if isa in lib.tag_closure(word):  # includes word == isa
        raise EditError(f"{isa!r} is already {'the same tag' if isa == word else f'a kind of {word!r}'}: that would go in a circle")
    return _write(lib, [{"tag": word}], "tag_rel", {"isa": isa})


def _write(lib: Library, targets: list[dict], kind: str, value) -> str:
    try:
        return lib.annotate(targets, kind, value)
    except StoreError as e:
        raise EditError("; ".join(str(p) for p in e.problems) or str(e)) from e


def update_attribute(lib: Library, attr_id: str, **values: str | None) -> None:
    """Change a note's text, a rating's score, or a link's url/title (what makes sense for the kind)."""
    rec = lib.store.get_record(attr_id)
    if rec is None or rec["owner"] != lib.uid or rec.get("deleted") or rec["type"] != "attribute":
        raise EditError("no such annotation of mine")
    val = rec["value"]
    if rec["attr"] == "note":
        text = (values.get("text") or "").strip()
        if not text:
            raise EditError("a note needs some text")
        val = {**val, "text": text}
    elif rec["attr"] == "rating":
        val = {**val, "score": _score(values.get("score") or "", "a rating")}
    elif rec["attr"] == "link":
        val = dict(val)
        if values.get("url"):
            val["url"] = values["url"].strip()
        if values.get("title") is not None:
            _put(val, "title", values["title"].strip())
    else:
        raise EditError(f"a {rec['attr']} cannot be changed; remove it and add another")
    try:
        lib.update_annotation(attr_id, val)
    except StoreError as e:
        raise EditError("; ".join(str(p) for p in e.problems) or str(e)) from e


def remove_attribute(lib: Library, attr_id: str) -> None:
    try:
        lib.unannotate(attr_id)
    except LibraryError as e:
        raise EditError(str(e)) from e
