"""What the editing pages show, as plain data (no HTML, no Flask): the working copy of a menu, dish or meal, the forms' current
values, a person's own annotations, and where an item is filed.  :mod:`feed_me.pages` calls these from ``item``; the writes
themselves are in :mod:`feed_me.edit`.
"""

import copy
from collections.abc import Mapping

from . import edit, search
from .facts import KindReader
from .library import Library
from .refs import VID, ref_slots
from .textcodec import fmt_dur

EDIT_TYPES = ("menu", "dish", "meal")


def _who(lib: Library, lid: str) -> dict:
    info = lib.store.lineage(lid)
    return {"type": info["type"], "lid": lid, "name": lib.name_of(lid), "slug": lib.slug_of(lid)}


# ---- the working copy ------------------------------------------------------------------------------------------------------


def working_copy(lib: Library, lid: str, type_: str, heads: list[str]) -> tuple[dict, dict] | None:
    """``(body, state)`` of the unfinalized working copy of a menu, dish or meal of mine that differs from its current
    version (or has none yet); ``None`` when there is nothing to show but the version.  ``body`` is the working copy itself
    (what it refers to floats: it follows the current version of each recipe); ``state`` is ``{"problems", "new"}``, the
    problems being what stops it from being finalized."""
    if type_ not in EDIT_TYPES or lib.store.lineage(lid)["author"] != lib.uid:
        return None
    d = lib.draft(lid)
    if d is None:
        return None
    body = d.snapshot()
    if heads and len(heads) == 1 and _lineage_form(lib, body) == _lineage_form(lib, lib.view(heads[0]).body):
        return None
    return body, {"problems": list(lib.plan_finalize(lid).problems), "new": not heads}


def _lineage_form(lib: Library, body: dict) -> dict:
    """The body with every reference to a version replaced by its lineage and without history: two bodies that are equal in
    this form differ only in which versions their references pin, which is not an edit."""
    out = copy.deepcopy(body)
    for k in ("prev", "from"):
        out.pop(k, None)
    for container, key, _role in ref_slots(out):
        v = container[key]
        if isinstance(v, str) and VID.match(v):
            container[key] = lib.store.lineage_of(v) or v
    return out


# ---- menus ---------------------------------------------------------------------------------------------------------------


def recipe_choices(lib: Library, q: str = "", limit: int = 30) -> list[dict]:
    """Recipes to pick from: those matching the search words, or the first ones by name."""
    if q.strip():
        hits = search.search(lib, search.with_fields(search.parse_query(q)[0], types=("recipe",)), limit=limit).hits
        return [{"lid": h.lid, "name": h.name, "why": h.why} for h in hits]
    heads = lib.store.head_vids("recipe")
    rows = [{"lid": lib.store.lineage_of(v), "name": lib.store.read_view(v).body["name"], "why": []} for v in heads]
    return sorted(rows, key=lambda r: (r["name"].casefold(), r["lid"]))[:limit]


def menu_editor(lib: Library, lid: str, body: dict, find: str = "") -> dict:
    """The parts of a menu a form edits: members with the foods they offer, the menu's own steps, and recipes to add."""
    taken = {x: s for s in body.get("steps", []) for x in s.get("in", []) if "." in x}
    members = []
    kinds = KindReader(lib.store)
    bodies = kinds.member_bodies(body)
    for m in body.get("members", []):
        mb = bodies.get(m["mkey"])
        ref = m["recipe"]
        info = {"mkey": m["mkey"], "scale": m.get("scale") or "", "pinned": VID.match(ref) is not None, "foods": [], "readable": mb is not None}
        lineage = (lib.store.lineage_of(ref) if VID.match(ref) else ref)
        info.update(_who(lib, lineage) if lineage else {"type": "recipe", "lid": None, "name": "(a recipe this library does not hold)", "slug": None})
        if mb is not None:
            consumed = {x for s in mb.get("steps", []) for x in s.get("in", [])}
            produced = {o for s in mb.get("steps", []) for o in s.get("out", [])}
            for f in mb.get("foods", []):
                if f["pkey"] in produced and f["pkey"] not in consumed and not f.get("virtual"):
                    r = f"{m['mkey']}.{f['pkey']}"
                    by = taken.get(r)
                    info["foods"].append({"ref": r, "name": f.get("name") or "(unnamed)", "taken_by": (by.get("name") or "a step") if by else None,
                                          "step": by["pkey"] if by else None})
        members.append(info)
    names = {f["ref"]: f"{m['name']}: {f['name']}" for m in members for f in m["foods"]}
    steps = []
    for s in sorted(body.get("steps", []), key=lambda s: (s.get("seq", 0), s["pkey"])):
        outs = [{"pkey": o, "name": next((f.get("name") for f in body.get("foods", []) if f["pkey"] == o), None) or "",
                 "qty": _qty_field(next((f.get("qty") for f in body.get("foods", []) if f["pkey"] == o), None))} for o in s.get("out", [])]
        steps.append({"pkey": s["pkey"], "name": s.get("name") or "", "duration": _minutes(s["duration"]), "active": _minutes(s.get("active")),
                      "text": s.get("text") or "", "consumes": [{"ref": r, "name": names.get(r, r)} for r in s.get("in", []) if "." in r],
                      "consumes_refs": [r for r in s.get("in", []) if "." in r], "makes": outs})
    return {"members": members, "steps": steps, "unconsumed": [f for m in members for f in m["foods"] if not f["taken_by"]],
            "find": find, "choices": recipe_choices(lib, find) if find.strip() else [], "courses": search.COURSES}


def _minutes(seconds: int | None) -> str:
    return "" if not seconds else (str(seconds // 60) if seconds % 60 == 0 else fmt_dur(seconds))


def _qty_field(q: dict | None) -> str:
    return f"{q['v']} {q['u']}" if q else ""


# ---- dishes and meals ----------------------------------------------------------------------------------------------------


def record_form(lib: Library, body: dict) -> dict:
    """The values a dish's or meal's form starts with (text, as the form takes them)."""
    p, q = body.get("prepare", {}), body.get("product", {})
    users = {u["id"]: u.get("handle") or u["id"][:8] for u in lib.store.list_records("user")}
    return {"began": p["began"][:16].replace("T", " ") if p.get("began") else "", "duration": fmt_dur(p["duration"]) if p.get("duration") else "",
            "cooks": ", ".join(users.get(c, c) for c in p.get("cooks", [])), "scale": p.get("scale", ""), "notes": p.get("notes", ""),
            "accuracy": p.get("accuracy", ""), "difficulty": p.get("difficulty", ""), "product_name": q.get("name", ""),
            "product_qty": _qty_field(q.get("qty")), "product_notes": q.get("notes", ""), "enjoyment": q.get("enjoyment", "")}


def extension(lib: Library, body: dict) -> dict | None:
    """How a dish or meal extends the graph it was made from: the foods it consumes, the *prepare* step, the product."""
    if "of" not in body:
        return None
    of = body["of"]
    vid = of if VID.match(of) else (lib.store.heads(of) or [None])[-1]
    finals = []
    if vid is not None and lib.store.has_version(vid):
        from . import derive

        finals = [{"name": f["name"] or "(unnamed)", "qty": f["qty"]} for f in derive.final_foods(lib, vid)]
    p = body.get("prepare", {})
    users = {u["id"]: u.get("handle") or u["id"][:8] for u in lib.store.list_records("user")}
    return {"consumes": finals, "began": p.get("began"), "duration": fmt_dur(p["duration"]) if p.get("duration") else None,
            "cooks": [users.get(c, c) for c in p.get("cooks", [])], "scale": p.get("scale"), "notes": p.get("notes"),
            "accuracy": p.get("accuracy"), "difficulty": p.get("difficulty"), "product": body.get("product", {}),
            "actuals": p.get("actuals", [])}


def cooked(lib: Library, lid: str) -> list[dict]:
    """Dishes or meals of mine made from this recipe or menu, newest first."""
    out = []
    for dl in lib.cooked(lid):
        d = lib.draft(dl)
        heads = lib.store.heads(dl)
        body = d.snapshot() if d else lib.view(heads[-1]).body
        out.append({**_who(lib, dl), "began": body.get("prepare", {}).get("began"), "enjoyment": body.get("product", {}).get("enjoyment"),
                    "working": d is not None and (not heads or lib.info(dl).get("dirty", False))})
    return sorted(out, key=lambda r: (r["began"] or "", r["lid"]), reverse=True)


def cook_page(lib: Library, type_: str, ref: str, resolve) -> dict | None:
    lid = resolve(lib, type_, ref)
    if lid is None:
        return None
    return {"type": type_, "lid": lid, "name": lib.name_of(lid), "slug": lib.slug_of(lid), "of_type": "dish" if type_ == "recipe" else "meal",
            "form": record_form(lib, {}), "where": filing_options(lib)}


# ---- filing ------------------------------------------------------------------------------------------------------------


def filing(lib: Library, lid: str) -> dict:
    """Where an item is filed (with what removes it) and the places it could be filed."""
    from .pages import _folder_path

    here = [{"eid": e["eid"], "catalog": e["catalog"], "catalog_slug": lib.catalog_slug(lib.catalog(e["catalog"])),
             "path": _folder_path(lib, e["catalog"], e["eid"]), "pinned": e["target"].get("vid"), "follow": bool(e.get("follow"))}
            for e in lib.entries(lid)]
    return {"here": here, "options": filing_options(lib)}


def filing_options(lib: Library) -> list[dict]:
    """``{"value", "label"}`` for each catalog and each folder of it: the value is ``catalog-slug`` or ``catalog-slug|folder eid``."""
    from .pages import folder_choices

    out = []
    for c in sorted(lib.catalogs(), key=lambda c: c["name"].casefold()):
        slug = lib.catalog_slug(c)
        out.append({"value": slug, "label": c["name"]})
        out += [{"value": f"{slug}|{f['eid']}", "label": f"{c['name']} / {f['label']}"} for f in folder_choices(lib, c["name"])]
    return out


def split_place(value: str) -> tuple[str | None, str | None]:
    """``"catalog|folder"`` from a filing option, as ``(catalog, folder)``."""
    cat, _, folder = (value or "").partition("|")
    return cat or None, folder or None


# ---- external attributes -------------------------------------------------------------------------------------------------


def attributes(lib: Library, lid: str, vid: str | None, body: dict) -> dict:
    """My annotations on an item and the choices for adding one.

    Each row says what it applies to: the item (every version), this version, or a step or food of it."""
    parts = {f["pkey"]: f.get("name") or "a food" for f in body.get("foods", [])}
    parts.update({s["pkey"]: s.get("name") or "a step" for s in body.get("steps", []) if not s.get("auto")})
    rows = []
    for r in lib.store.attributes_targeting(lid=lid, vid=vid, owner=lib.uid):
        for t in r["targets"]:
            if t.get("lid") != lid and (vid is None or t.get("vid") != vid):
                continue
            if "pkey" in t:
                about = f"{'step' if any(s['pkey'] == t['pkey'] for s in body.get('steps', [])) else 'food'} {parts.get(t['pkey'], t['pkey'])}"
                about += " (this version)" if "vid" in t else ""
            else:
                about = "this version" if "vid" in t else "the item"
            rows.append({"id": r["id"], "attr": r["attr"], "value": r["value"], "about": about, "created": r["created"]})
            break
    order = {"tag": 0, "rating": 1, "note": 2, "link": 3}
    rows.sort(key=lambda r: (order.get(r["attr"], 9), r["about"], str(r["value"])))
    own_tags = body.get("tags", [])
    return {"rows": rows, "tags": sorted({r["value"] for r in rows if r["attr"] == "tag" and r["about"] == "the item"} - set(own_tags)),
            "parts": [{"pkey": k, "label": v} for k, v in parts.items()], "dims": edit.RATING_DIMS, "link_kinds": edit.LINK_KINDS,
            "can_version": vid is not None}


# ---- tags ------------------------------------------------------------------------------------------------------------


def tag_page(lib: Library, word: str) -> dict:
    """A tag as the entity it is: what carries it, what it is a kind of, and what is a kind of it (my ``tag_rel`` annotations)."""
    rels = [(r["id"], t["tag"], r["value"]["isa"]) for r in lib.annotations("tag_rel") for t in r["targets"] if "tag" in t]
    vids = lib.tagged_vids(word) | {v for w in lib.tag_closure(word) for v in lib.store.vids_tagged(w)}
    carriers = sorted(({"type": lib.store.lineage(lid)["type"], "lid": lid, "name": lib.name_of(lid)} for lid in {lib.store.lineage_of(v) for v in vids}),
                      key=lambda r: ((r["name"] or "").casefold(), r["lid"]))
    return {"word": word, "parents": [{"id": i, "tag": isa} for i, tag, isa in rels if tag == word],
            "children": [{"id": i, "tag": tag} for i, tag, isa in rels if isa == word],
            "carriers": carriers[:200], "total": len(carriers),
            "closure": sorted(lib.tag_closure(word) - {word})}


def all_tags(lib: Library) -> list[tuple[str, int]]:
    """Every tag word in use (written in a current version, or added by me) with how many items carry it."""
    counts: dict[str, int] = {}
    for t in ("recipe", "menu", "dish", "meal", "ingredient", "equipment"):
        for w, n in lib.store.tag_counts(t).items():
            counts[w] = counts.get(w, 0) + n
    for r in lib.annotations("tag"):
        counts[r["value"]] = counts.get(r["value"], 0) + 1
    for r in lib.annotations("tag_rel"):
        counts.setdefault(r["value"]["isa"], 0)
        for t in r["targets"]:
            counts.setdefault(t.get("tag"), 0)
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))


# ---- creating a menu ------------------------------------------------------------------------------------------------------


def new_menu_page(lib: Library, args: Mapping[str, str]) -> dict:
    find = args.get("find", "")
    return {"form": dict(args), "choices": recipe_choices(lib, find), "find": find, "where": filing_options(lib)}
