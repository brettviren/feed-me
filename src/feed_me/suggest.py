"""Suggesting user recipes, meals and batches for the built-in catalog, and the admin's review of them.

A user suggests an item by giving it a ``suggest`` field (the PWA's "Suggest for the catalog" checkbox, or the
assistant when it creates something).  On every push the server normalises that field to
``{slug, by, via, at}`` (``by`` is the owner and ``via`` is ``user`` or ``llm``, both decided here, not by the
client) and keeps a row in the ``suggestions`` table, the review queue.  Unchecking the box, or deleting the
item, withdraws a suggestion that has not been decided yet.

The admin reviews the queue with ``feed-me catalog review``.  Accepting converts the item into the catalog's
compact source format and writes ``recipes/<slug>.json`` (or ``meals/<slug>.json``); the converted document is
also kept in the database so ``feed-me catalog dump`` can write the files again.
"""

import json
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

from . import catalog
from .store import Store, now_iso

KINDS = {"recipe": "recipes", "meal": "meals", "batch": "meals"}
SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
MAX_SLUG = 60
ISO_RE = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z$")


class SuggestError(Exception):
    pass


# -- slugs ----------------------------------------------------------------------------------------
def slugify(text: str) -> str:
    """``'Miso-glazed Eggplant (easy!)'`` -> ``'miso-glazed-eggplant-easy'``."""
    ascii_ = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_.lower()).strip("-")[:MAX_SLUG].strip("-") or "item"


def valid_slug(slug: str) -> bool:
    return bool(SLUG_RE.match(slug)) and len(slug) <= MAX_SLUG


def slug_conflict(store: Store, typ: str, slug: str, root: Path | None = None, exclude: str | None = None) -> str | None:
    """Why ``slug`` cannot name a new catalog file for an item of type ``typ`` (None when it is free)."""
    folder = KINDS[typ]
    if (Path(root or catalog.HERE) / folder / f"{slug}.json").exists():
        return f"{folder}/{slug}.json is already in the catalog"
    kinds = [t for t, f in KINDS.items() if f == folder]
    row = store.q1(f"SELECT entity FROM suggestions WHERE slug=? AND type IN ({','.join('?' * len(kinds))}) "
                   "AND status<>'dropped' AND entity<>?", slug, *kinds, exclude or "")
    return "another suggestion already uses that slug" if row else None


def unique_slug(store: Store, typ: str, wanted: str, root: Path | None = None, exclude: str | None = None) -> str:
    """The slug for ``wanted`` (washed), with ``-2``, ``-3``... added until nothing else has it."""
    base = slugify(wanted)
    slug, n = base, 1
    while slug_conflict(store, typ, slug, root, exclude):
        n += 1
        tail = f"-{n}"
        slug = base[:MAX_SLUG - len(tail)].rstrip("-") + tail
    return slug


# -- the queue -------------------------------------------------------------------------------------
def stamp(store: Store, ent: dict, owner: str) -> None:
    """Normalise ``ent['suggest']`` in place before it is stored (or remove it when it makes no sense)."""
    sg = ent.get("suggest")
    if ent.get("type") not in KINDS or not isinstance(sg, dict):
        ent.pop("suggest", None)
        return
    row = store.suggestion(ent["id"])
    if row and row["status"] != "pending":
        slug = row["slug"]  # decided: the name is fixed
    else:
        slug = unique_slug(store, ent["type"], str(sg.get("slug") or ent.get("name") or ""), exclude=ent["id"])
    origin = ent.get("origin") or {}
    via = "llm" if origin.get("via") == "directive" and not origin.get("forked_from") else "user"
    ent["suggest"] = {"slug": slug, "by": owner, "via": via, "at": sg["at"] if ISO_RE.match(str(sg.get("at"))) else now_iso()}


def register(store: Store, ent: dict) -> None:
    """Bring the review queue in line with a stored entity (call after :func:`stamp` and storing it)."""
    sg = ent.get("suggest")
    if ent.get("type") in KINDS and isinstance(sg, dict) and not ent.get("deleted"):
        store.put_suggestion(ent["id"], ent["type"], sg["slug"], sg["by"], sg["via"], str(ent.get("name") or "")[:200])
    else:
        store.withdraw_suggestion(ent["id"])


# -- entity -> catalog source document ----------------------------------------------------------------
def _num(x):
    return round(x, 3) if isinstance(x, float) else x


def _ingredient_row(store: Store, cat: dict, ing: dict):
    ref = ing.get("ref") or ""
    slug = ref.removeprefix("cat:ingredient:") if ref in cat["entities"] and ref.startswith("cat:ingredient:") else None
    extra = {}
    if slug is None:
        name = ing.get("name") or (store.get_entity(ref) or {}).get("name") if ref else ing.get("name")
        if not str(name or "").strip():
            return None
        extra["name"] = str(name).strip()
    if ing.get("optional"):
        extra["optional"] = True
    row = [slug, _num(ing.get("qty")), ing.get("unit") or ""]
    if ing.get("note"):
        row.append(str(ing["note"]))
    if extra:
        row.append(extra)
    return row


def _recipe_doc(store: Store, ent: dict, cat: dict) -> dict:
    ents = cat["entities"]
    eq = lambda refs: [r.removeprefix("cat:equipment:") for r in refs if r in ents and r.startswith("cat:equipment:")]  # noqa: E731
    steps = [s for s in ent.get("steps") or [] if str(s.get("text") or "").strip()]
    number = {s.get("id"): n for n, s in enumerate(steps, 1)}
    rows = []
    for n, st in enumerate(steps, 1):
        opts = {}
        after = [number[a] for a in st.get("after") or [] if number.get(a, n) < n]
        if after != ([n - 1] if n > 1 else []):
            opts["after"] = after
        if st.get("ahead"):
            opts["ahead"] = st["ahead"]
        if eq(st.get("equipment") or []):
            opts["eq"] = eq(st["equipment"])
        rows.append([str(st["text"]).strip(), int(st.get("active") or 0), int(st.get("wait") or 0)] + ([opts] if opts else []))
    doc = {"name": ent["name"], "description": ent.get("description") or "", "ethnicity": list(ent.get("ethnicity") or []),
           "course": ent.get("course") or "main", "style": list(ent.get("style") or []), "portions": int(ent.get("portions") or 4),
           "difficulty": int(ent.get("difficulty") or 2), "equipment": eq([e.get("ref") for e in ent.get("equipment") or []])}
    if (ent.get("origin") or {}).get("url"):
        doc["source_url"] = ent["origin"]["url"]
    doc["ingredients"] = [r for r in (_ingredient_row(store, cat, i) for i in ent.get("ingredients") or []) if r]
    doc["steps"] = rows
    art = ent.get("art")
    if isinstance(art, dict) and all(str(r).startswith("cat:") for r in art.get("items") or []):
        doc["art"] = art
    return doc


def _member_slug(store: Store, cat: dict, ref: str) -> str:
    if ref in cat["entities"]:
        return ref.rsplit(":", 1)[-1]
    row = store.suggestion(ref)
    if row and row["status"] != "dropped":
        return row["slug"]
    # Not in the catalog and not suggested.  Never guess a slug from the name (it could be an unrelated catalog
    # recipe); a marker that can't be a file name makes check_doc refuse it and shows the admin which recipe it is.
    return "?" + str((store.get_entity(ref) or {}).get("name") or ref)


def entity_to_doc(store: Store, row: dict, root: Path | None = None) -> dict:
    """The catalog source document (as it would be written to disk) for a queued suggestion."""
    ent = store.get_entity(row["entity"])
    if not ent or ent.get("deleted"):
        raise SuggestError("the item no longer exists")
    cat = catalog.load(root)
    if ent["type"] == "recipe":
        doc = _recipe_doc(store, ent, cat)
    else:
        doc = {"name": ent["name"], "description": ent.get("description") or ""}
        if ent["type"] == "batch":
            doc["kind"] = "batch"
            doc["period_days"] = int(ent.get("period_days") or 5)
        else:
            doc["meal_type"] = ent.get("meal_type") or "dinner"
        if ent.get("occasion"):
            doc["occasion"] = ent["occasion"]
        doc["recipes"] = [_member_slug(store, cat, m) for m in ent.get("members") or []]
    doc["contributor"] = {"user": row["user"], "via": row["via"], "suggested": row["created"]}
    return doc


def check_doc(typ: str, slug: str, doc: dict, root: Path | None = None) -> None:
    """Raise :class:`SuggestError` unless ``doc`` would load as a catalog entry called ``slug``."""
    if not valid_slug(slug):
        raise SuggestError(f"bad slug {slug!r}: use lowercase letters, digits and single hyphens (at most {MAX_SLUG} characters)")
    base = Path(root or catalog.HERE)
    cat = catalog.load(root)  # also fills in what expand_recipe needs
    try:
        if typ == "recipe":
            if not str(doc.get("name") or "").strip() or not doc.get("ingredients") or not doc.get("steps"):
                raise ValueError("a recipe needs a name, ingredients and steps")
            known = {i.rsplit(":", 1)[-1] for i, e in cat["entities"].items() if e["type"] == "ingredient"}
            equip = {i.rsplit(":", 1)[-1] for i, e in cat["entities"].items() if e["type"] == "equipment"}
            catalog.expand_recipe(slug, doc, known, equip)
        else:
            if not str(doc.get("name") or "").strip() or not doc.get("recipes"):
                raise ValueError("a meal or batch needs a name and recipes")
            for r in doc["recipes"]:
                if not (base / "recipes" / f"{r}.json").exists():
                    raise ValueError(f"recipe {r!r} is not in the catalog (review and accept the recipe first)")
            if doc.get("kind", "meal") not in ("meal", "batch"):
                raise ValueError("kind must be meal or batch")
    except (ValueError, KeyError, TypeError) as exc:
        raise SuggestError(str(exc)) from exc


def dumps(doc: dict) -> str:
    """JSON laid out like the hand-written catalog files: one key per line, one row per line for tuples."""
    lines = []
    for k, v in doc.items():
        if isinstance(v, list) and v and all(isinstance(x, list) for x in v):
            lines.append(f"{json.dumps(k)}: [\n" + ",\n".join("  " + json.dumps(x, ensure_ascii=False) for x in v) + "\n]")
        else:
            lines.append(f"{json.dumps(k)}: {json.dumps(v, ensure_ascii=False)}")
    return "{\n" + ",\n".join(lines) + "\n}\n"


def path_for(typ: str, slug: str, root: Path | None = None) -> Path:
    return Path(root or catalog.HERE) / KINDS[typ] / f"{slug}.json"


# -- the admin's decisions -------------------------------------------------------------------------------
def accept(store: Store, row: dict, root: Path | None = None, doc: dict | None = None, slug: str | None = None) -> Path:
    """Write the item into the catalog and mark it accepted.  ``doc``/``slug`` carry the admin's edits."""
    root = Path(root or catalog.HERE)
    slug = slug or row["slug"]
    doc = doc or entity_to_doc(store, row, root)
    check_doc(row["type"], slug, doc, root)
    why = slug_conflict(store, row["type"], slug, root, exclude=row["entity"])
    if why:
        raise SuggestError(f"slug {slug!r}: {why}")
    path = path_for(row["type"], slug, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dumps(doc), encoding="utf-8")
    try:
        catalog.load(root)  # the whole catalog must still load
    except (ValueError, KeyError, OSError) as exc:
        path.unlink(missing_ok=True)
        raise SuggestError(f"the catalog would no longer load: {exc}") from exc
    store.decide_suggestion(row["entity"], "accepted", json.dumps(doc), slug)
    return path


def drop(store: Store, row: dict) -> None:
    store.decide_suggestion(row["entity"], "dropped")


def dump_all(store: Store, root: Path | None = None, overwrite: bool = False) -> tuple[list[Path], list[Path]]:
    """Write the file of every accepted suggestion; returns (written, skipped because the file exists)."""
    written, skipped = [], []
    for row in store.suggestions("accepted"):
        path = path_for(row["type"], row["slug"], root)
        if path.exists() and not overwrite:
            skipped.append(path)
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(dumps(json.loads(row["doc"])), encoding="utf-8")
        written.append(path)
    return written, skipped


def age(iso: str) -> str:
    """'3d ago' style text for a stored timestamp."""
    try:
        secs = (datetime.now(timezone.utc) - datetime.fromisoformat(iso.replace("Z", "+00:00"))).total_seconds()
    except ValueError:
        return iso
    return f"{int(secs // 86400)}d ago" if secs >= 86400 else f"{int(secs // 3600)}h ago" if secs >= 3600 else f"{int(secs // 60)}m ago"
