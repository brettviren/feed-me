"""What each page of the browsing views shows, as plain data (no HTML, no Flask).

Each function takes a :class:`feed_me.library.Library` and returns a dict (or ``None`` when the thing does not exist).  The web
module renders these with templates; tests and a later PWA can read the same structures.  Links are expressed as ``{"type", "lid"}``
pairs, never as URLs.
"""

import re
from collections.abc import Mapping

from . import editpages, reconcile, search
from .facts import DIETS, KindReader, facts_of
from .library import Library
from .refs import UUID, VID
from .textcodec import fmt_dur

GRAPH_TYPES = ("recipe", "menu", "dish", "meal")
KIND_TYPES = ("ingredient", "equipment")
ALL_TYPES = GRAPH_TYPES + KIND_TYPES


# ---- small formatters -------------------------------------------------------------------------------------------------


def qty_text(q: dict | None) -> str:
    """``{"v": "2", "u": "cup"}`` as "2 cup"; a bare count as "2"; ``to_taste`` as "to taste"."""
    if not q:
        return ""
    if q["u"] == "to_taste":
        return "to taste"
    if q["u"] == "each":
        return q["v"]
    return f"{q['v']} {q['u']}"


def time_text(seconds: int) -> str:
    return fmt_dur(seconds) if seconds else "none stated"


def segments(snippet: str | None) -> list[tuple[str, bool]]:
    """A search snippet as ``(text, matched)`` pieces, for a template to escape and mark."""
    from .store import Store

    if not snippet:
        return []
    out, bold = [], False
    for piece in re.split(f"([{Store.MARK_OPEN}{Store.MARK_CLOSE}])", snippet):
        if piece == Store.MARK_OPEN:
            bold = True
        elif piece == Store.MARK_CLOSE:
            bold = False
        elif piece:
            out.append((piece, bold))
    return out


def handle_of(lib: Library, uid: str) -> str:
    rec = lib.store.get_record(uid)
    return rec["handle"] if rec and rec.get("handle") else uid[:8]


def resolve_ref(lib: Library, type_: str, ref: str) -> str | None:
    """A lineage ID from a URL part: the UUID itself or a slug in this library.  ``None`` if there is no such lineage of that type."""
    lid = ref if UUID.match(ref) else lib.lid_for_slug(f"{type_}:{ref}")
    info = lid and lib.store.lineage(lid)
    return lid if info and info["type"] == type_ else None


# ---- home and catalogs ------------------------------------------------------------------------------------------------


def home(lib: Library) -> dict:
    store = lib.store
    counts = {t: len(store.head_vids(t)) for t in ALL_TYPES}
    return {
        "handle": handle_of(lib, lib.uid), "uid": lib.uid,
        "catalogs": [catalog_summary(lib, c) for c in lib.catalogs()],
        "counts": {t: n for t, n in counts.items() if n},
        "tags": list(store.tag_counts().items())[:30],
        "courses": search.COURSES, "diets": list(DIETS),
    }


def catalog_summary(lib: Library, cat: dict) -> dict:
    items = [i for i in cat.get("items", []) if not i.get("deleted")]
    return {"id": cat["id"], "slug": lib.catalog_slug(cat), "name": cat["name"], "entries": sum(i["kind"] == "entry" for i in items),
            "folders": sum(i["kind"] == "folder" for i in items)}


def catalog(lib: Library, ref: str, folders: tuple[str, ...] | list[str] = ()) -> dict | None:
    """A catalog (by slug or ID), or a folder of it (by the slugs of the folders from the top), as a tree of folders and entries.
    Each entry names what it points at and whether it follows or pins."""
    cat = lib.catalog_by_ref(ref)
    if cat is None:
        return None
    folder = None
    if folders:
        folder = lib.folder_at(cat["name"], list(folders))
        if folder is None:
            return None

    def count(nodes) -> int:
        return sum(count(n["children"]) if n["kind"] == "folder" else 1 for n in nodes)

    def mark(nodes, path):
        for n in nodes:
            if n["kind"] == "folder":
                n["path"] = [*path, n["slug"]]
                mark(n["children"], n["path"])

    tree = lib.tree(cat["name"])
    mark(tree, [])
    crumbs, here = [], tree
    for i, slug in enumerate(folders):
        node = next(n for n in here if n["kind"] == "folder" and n["slug"] == slug)
        crumbs.append({"name": node["name"], "path": list(folders[:i + 1])})
        here = node["children"]
    return {**catalog_summary(lib, cat), "tree": here, "total": count(here), "path": list(folders), "crumbs": crumbs,
            "folder": {"eid": folder["eid"], "name": folder["name"], "slug": lib.folder_slugs(cat["name"])[folder["eid"]]} if folder else None,
            "all_folders": folder_choices(lib, cat["name"])}


def folder_choices(lib: Library, catalog_name: str) -> list[dict]:
    """Every folder of a catalog as ``{"eid", "label"}`` (``"Dessert / Cooked"``), for a menu to pick one."""
    out = []

    def walk(nodes, names):
        for n in nodes:
            if n["kind"] == "folder":
                out.append({"eid": n["eid"], "label": " / ".join([*names, n["name"]])})
                walk(n["children"], [*names, n["name"]])

    walk(lib.tree(catalog_name), [])
    return out


# ---- recipes and other graphs -----------------------------------------------------------------------------------------


def _who(lib: Library, lid: str) -> dict:
    info = lib.store.lineage(lid)
    return {"type": info["type"], "lid": lid, "name": lib.name_of(lid), "slug": lib.slug_of(lid)}


def _vid_link(lib: Library, vid: str) -> dict:
    lid = lib.store.lineage_of(vid)
    return {**_who(lib, lid), "vid": vid} if lid else {"type": None, "lid": None, "name": None, "vid": vid}


def item(lib: Library, type_: str, ref: str, vid: str | None = None, *, find: str = "") -> dict | None:
    """The page of one recipe, menu, dish, meal, ingredient or equipment.  ``vid`` selects an older version (default: the current one).

    A menu, dish or meal of mine with changes not yet finalized shows its working copy (``working`` says how it stands).
    ``find`` words search for recipes to add to a menu."""
    lid = resolve_ref(lib, type_, ref)
    if lid is None:
        return None
    store = lib.store
    heads = store.heads(lid)
    if vid is not None and (not VID.match(vid) or store.lineage_of(vid) != lid):
        return None
    shown = vid or (heads[-1] if heads else None)
    working = editpages.working_copy(lib, lid, type_, heads) if vid is None else None
    if shown is None and working is None:
        return {"type": type_, "lid": lid, "name": lib.name_of(lid), "slug": lib.slug_of(lid), "vid": None, "draft_only": True}
    if working is not None:
        body, state = working
        view_vid, line = None, None
    else:
        state = None
        view = lib.view(shown)
        if not view.readable:
            return {"type": type_, "lid": lid, "name": "(newer than this software)", "vid": shown, "unreadable": True}
        body, view_vid, line = view.body, shown, store.get_version(shown)
    page = {
        "type": type_, "lid": lid, "vid": view_vid, "name": body.get("name"), "title": body.get("title"),
        "slug": lib.slug_of(lid), "body": body, "heads": heads, "is_head": shown in heads and working is None, "diverged": len(heads) > 1,
        "author": {"uid": body["author"], "handle": handle_of(lib, body["author"])}, "mine": body["author"] == lib.uid,
        "finalized_at": ((line or {}).get("env") or {}).get("finalized_at"), "working": state,
        "editable": body["author"] == lib.uid and type_ in editpages.EDIT_TYPES and (vid is None or shown in heads),
        "description": body.get("description"), "notes": body.get("notes"), "tags": body.get("tags", []),
        "links": body.get("links", []), "credits": body.get("credits", []),
        "history": [{**h, "current": h["vid"] in heads, "shown": h["vid"] == view_vid} for h in lib.history(lid)],
        "derived_from": [_vid_link(lib, v) for v in lib.origin(lid)],
        "variants": _flatten_variants(lib, lib.variants(lid)),
        "filed": [{"catalog": e["catalog"], "path": _folder_path(lib, e["catalog"], e["eid"]), "pinned": e["target"].get("vid"),
                   "follow": bool(e.get("follow"))} for e in lib.entries(lid)],
        "annotations": lib.attributes_for(view_vid) if view_vid else [],
        "advisories": lib.advisories(view_vid) if view_vid else [],
        "attributes": editpages.attributes(lib, lid, view_vid, body),
        "filing": editpages.filing(lib, lid) if body["author"] == lib.uid else None,
    }
    if type_ in GRAPH_TYPES:
        page.update(_graph_page(lib, body))
        page["cooked"] = editpages.cooked(lib, lid) if type_ in ("recipe", "menu") else []
        if type_ in ("dish", "meal"):
            page["extension"] = editpages.extension(lib, body)
            page["record"] = editpages.record_form(lib, body)
        if type_ == "menu" and page["editable"]:
            page["editor"] = editpages.menu_editor(lib, lid, body, find)
    else:
        page.update(_kind_page(lib, lid, shown, body))
    return page


def _folder_path(lib: Library, catalog: str, eid: str) -> str:
    """``"Dessert/Cooked"``: the folders an entry sits in (empty at the top of the catalog)."""
    def walk(nodes, path):
        for n in nodes:
            if n["kind"] == "folder":
                found = walk(n["children"], [*path, n["name"]])
                if found is not None:
                    return found
            elif n["eid"] == eid:
                return path
        return None

    return "/".join(walk(lib.tree(catalog), []) or [])


def _flatten_variants(lib, nodes, depth=0) -> list[dict]:
    out = []
    for n in nodes:
        out.append({**_who(lib, n["lid"]), "from": n["from"], "depth": depth})
        out += _flatten_variants(lib, n["children"], depth + 1)
    return out


def _graph_page(lib: Library, body: dict) -> dict:
    kinds = KindReader(lib.store)
    f = facts_of(body, kinds)
    foods = {x["pkey"]: x for x in body.get("foods", [])}
    uses = {u.food: u for u in f.ingredients}

    member_names = _member_food_names(lib, body)

    def food_name(ref: str) -> str:
        if "." in ref:  # a menu member's food
            return member_names.get(ref, ref)
        x = foods.get(ref, {})
        if ref in uses:
            return uses[ref].kind.name
        if x.get("name"):
            return x["name"]
        maker = next((s for s in body.get("steps", []) if ref in s.get("out", [])), None)
        if maker is not None and maker.get("auto") and maker.get("in"):
            return f"part of {food_name(maker['in'][0])}"  # one share of a partitioned food
        return f"({maker['name']} output)" if maker is not None and maker.get("name") else ref

    steps = []
    for s in sorted(body.get("steps", []), key=lambda s: (s.get("seq", 0), s["pkey"])):
        gear = [{"type": "equipment", "lid": e.kind.lid, "vid": e.kind.vid, "name": e.kind.name, "count": e.count, "load": e.load,
                 "state": e.state} for e in f.equipment if e.step == s["pkey"]]
        steps.append({"pkey": s["pkey"], "seq": s.get("seq"), "name": s.get("name"), "text": s.get("text"), "auto": bool(s.get("auto")),
                      "duration": s["duration"], "duration_text": fmt_dur(s["duration"]),
                      "active_text": fmt_dur(s["active"]) if s.get("active") else None,
                      "inputs": [food_name(r) for r in s.get("in", [])], "outputs": [food_name(r) for r in s.get("out", [])],
                      "equipment": gear, "loads": s.get("loads", {}), "scaling": s.get("scaling")})
    ingredients = [{"type": "ingredient", "lid": u.kind.lid, "vid": u.kind.vid, "name": u.kind.name, "qty": qty_text(u.qty),
                    "description": u.description, "aisle": u.kind.aisle, "animal": u.kind.animal, "allergens": list(u.kind.allergens),
                    "food": u.food} for u in f.ingredients]
    products = [{"name": x.get("name") or "(unnamed)", "qty": qty_text(x.get("qty")), "virtual": bool(x.get("virtual")),
                 "holds": x.get("holds", []), "max_hold": x.get("max_hold")}
                for x in body.get("foods", []) if "ingredient" not in x and not _is_partition_output(body, x["pkey"])]
    members = [{"mkey": m["mkey"], "scale": m.get("scale"), **(_vid_link(lib, m["recipe"]) if VID.match(m["recipe"]) else _who(lib, m["recipe"]))}
               for m in body.get("members", []) if isinstance(m.get("recipe"), str)]
    of = None
    if "of" in body and isinstance(body["of"], str):
        of = _vid_link(lib, body["of"]) if VID.match(body["of"]) else _who(lib, body["of"])
    equipment = {}
    for e in f.equipment:
        equipment.setdefault(e.kind.lid, {"type": "equipment", "lid": e.kind.lid, "vid": e.kind.vid, "name": e.kind.name,
                                          "states": [e2.state for e2 in f.equipment if e2.kind.lid == e.kind.lid and e2.state]})
    return {
        "course": body.get("course", []), "origin": body.get("origin"), "difficulty": body.get("difficulty"),
        "facts": {"total_time": f.total_time, "total_time_text": time_text(f.total_time),
                  "active_time_text": fmt_dur(f.active_time) if f.active_time else None,
                  "portions": str(f.portions) if f.portions is not None else None, "steps": f.steps, "diet": f.diet,
                  "diet_known": f.diet_known, "declared": f.declared, "ingredient_count": f.total, "allergens": sorted(f.allergens),
                  "animals": sorted(f.animals)},
        "ingredients": ingredients, "products": products, "steps": steps, "equipment": list(equipment.values()),
        "members": members, "of": of,
    }


def _member_food_names(lib: Library, body: dict) -> dict[str, str]:
    """``{"mkey.pkey": "Pie: Apple pie"}`` for the member foods a menu's steps mention."""
    out = {}
    for mkey, mb in KindReader(lib.store).member_bodies(body).items():
        for f in mb.get("foods", []):
            out[f"{mkey}.{f['pkey']}"] = f"{mb['name']}: {f.get('name') or '(unnamed)'}"
    return out


def _is_partition_output(body: dict, pkey: str) -> bool:
    """A food made by an automatic partition step is plumbing, not a product worth listing."""
    return any(s.get("auto") and pkey in s.get("out", []) for s in body.get("steps", []))


# ---- ingredients and equipment ----------------------------------------------------------------------------------------


def _kind_page(lib: Library, lid: str, vid: str, body: dict) -> dict:
    store = lib.store
    members = set(store.versions(lid))
    canon = lib.resolve(vid)
    classes = reconcile.classes(lib)
    same = [m for m in classes.get(canon, []) if store.lineage_of(m) != lid]
    role = body["type"]
    heads = set(store.head_vids())
    using = []
    for u in sorted(store.vids_using(role, members | set(same)) & heads):
        using.append({**_vid_link(lib, u), "qty": _qty_of(store, u, members | set(same))})
    using.sort(key=lambda r: (r["name"] or "").casefold())
    return {
        "fields": {k: body[k] for k in ("aisle", "animal", "allergens", "staple", "density", "grams_per", "capacity", "states",
                                        "volume") if k in body},
        "nutrition": body.get("nutrition"),
        "equivalents": [{**_vid_link(lib, m), "canonical": m == canon} for m in same],
        "canonical": canon if canon != vid else None,
        "used_by": using,
    }


def _qty_of(store, graph_vid: str, targets: set[str]) -> str:
    return ", ".join(qty_text(q) for q in store.ingredient_qtys(graph_vid, targets))


# ---- search -----------------------------------------------------------------------------------------------------------


def search_page(lib: Library, args: Mapping[str, str]) -> dict:
    """Run the search a form or link describes.  ``q`` is the one-line query; the other fields extend it, so a link can be as
    short as ``?q=pie`` and a form can offer menus for the common constraints."""
    q, warnings = search.parse_query(args.get("q", ""))
    minutes = args.get("max_minutes", "").strip()
    extra: dict = {
        "courses": tuple(v for v in [args.get("course", "")] if v),
        "cultures": tuple(v for v in [args.get("culture", "").lower()] if v),
        "tags": tuple(v for v in [args.get("tag", "").lower()] if v),
        "ingredients": tuple(v for v in re.split(r"\s*,\s*", args.get("ingredient", "")) if v),
        "not_ingredients": tuple(v for v in re.split(r"\s*,\s*", args.get("exclude", "")) if v),
        "equipment": tuple(v for v in [args.get("equipment", "")] if v),
        "diet": args.get("diet") or None, "where": args.get("where") or None,
    }
    if args.get("type") in search.TYPES:
        extra["types"] = (args["type"],)
    if minutes:
        if minutes.isdigit():
            extra["max_time"] = int(minutes) * 60
        else:
            warnings.append(f"maximum minutes {minutes!r} is not a number")
    if extra.get("diet") and extra["diet"] not in DIETS:
        warnings.append(f"diet {extra['diet']!r} is not one of {', '.join(DIETS)}")
        extra["diet"] = None
    q = search.with_fields(q, **extra)
    searching = bool(q.text or q.constrained or args.get("go"))
    result = search.search(lib, q, limit=int(args.get("limit", 50)) if args.get("limit", "50").isdigit() else 50) if searching else None
    rows = []
    for h in (result.hits if result else []):
        f = h.facts
        rows.append({"type": h.type, "lid": h.lid, "vid": h.vid, "name": h.name, "score": round(h.score, 2), "why": h.why,
                     "snippet": segments(h.snippet), "time": time_text(f.total_time) if f else None,
                     "diet": f.diet if f else None, "diet_known": f.diet_known if f else None})
    return {"q": q.to_text(), "query": q, "described": q.describe(), "searched": searching,
            "warnings": warnings + (result.warnings if result else []), "hits": rows, "total": result.total if result else 0,
            "relaxed": result.relaxed if result else [],
            "form": dict(args), "courses": search.COURSES, "diets": list(DIETS), "types": search.TYPES}
