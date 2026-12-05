"""Shopping lists in the library (docs/design/derived-plans.md 4): expand the sources of a list into demands, derive the items against a kitchen's supply, and keep the
stored ``shopping_list`` record in step with them (refresh, edit, apply to the supply).  The arithmetic is :mod:`feed_me.shopping`; this module reads and writes records.
"""

from decimal import Decimal, localcontext

from . import derive as derive_
from . import shopping
from .library import Library, LibraryError
from .reconcile import resolve_through
from .refs import VID


def _exact(v: str, scale: str) -> str:
    """``v × scale`` as a plain decimal string, exactly (two finite decimals multiply to a finite decimal)."""
    with localcontext() as ctx:
        ctx.prec = 60
        x = Decimal(v) * Decimal(scale)
    text = format(x.normalize(), "f")
    return text if "." not in text else text.rstrip("0").rstrip(".")


def _canonical(lib: Library, vid: str, scopes: list[str]) -> str:
    c = resolve_through(lib.store, vid, scopes)
    return c if lib.store.has_version(c) else vid


def _kind_info(lib: Library, vid: str) -> dict:
    body = lib.view(vid).body
    info = {"ingredient": vid, "lid": lib.store.lineage_of(vid), "name": body.get("name", "?"), "aisle": body.get("aisle", "other")}
    for k in ("staple", "density", "grams_per"):
        if k in body:
            info[k] = body[k]
    return info


def _pin_vid(lib: Library, pin: dict) -> str | None:
    vid = pin.get("vid") or (lib.store.heads(pin["lid"]) or [None])[-1]
    return vid if vid and lib.store.has_version(vid) else None


def demands(lib: Library, sources: list[dict], scopes: list[str]) -> tuple[list[dict], list[dict]]:
    """``(demands, skipped)`` for a list's sources (``{eid, target: pin, scale?}``): each recipe's initial ingredient foods at the source's scale, a menu's members' at
    their multiplier times it, plus the menu's own.  A source that cannot be read is skipped with its reason, never silently."""
    out: list[dict] = []
    skipped: list[dict] = []
    kinds: dict[str, dict] = {}

    def add(body: dict, scale: str, source: str):
        for f in sorted(body.get("foods", []), key=lambda f: (f.get("seq", 0), f["pkey"])):
            if not isinstance(f.get("ingredient"), str) or "qty" not in f or f.get("virtual"):
                continue
            canon = _canonical(lib, f["ingredient"], scopes) if VID.match(f["ingredient"]) else None
            if canon is None or not lib.store.has_version(canon):
                skipped.append({"source": source, "reason": "an ingredient is not on this device"})
                continue
            info = kinds.setdefault(canon, _kind_info(lib, canon))
            out.append({**info, "qty": {"v": _exact(f["qty"]["v"], scale), "u": f["qty"]["u"]}, "source": source})

    for src in sources:
        vid = _pin_vid(lib, src["target"])
        if vid is None:
            skipped.append({"source": src["eid"], "reason": "not on this device"})
            continue
        view = lib.view(vid)
        if not view.readable:
            skipped.append({"source": src["eid"], "reason": "needs a newer version of the app"})
            continue
        scale = src.get("scale", "1")
        body = view.body
        if body["type"] not in ("recipe", "menu"):
            skipped.append({"source": src["eid"], "reason": f"a {body['type']} has nothing to buy"})
            continue
        add(body, scale, src["eid"])
        for m in sorted(body.get("members", []), key=lambda m: m["mkey"]):
            mvid = m["recipe"] if VID.match(m["recipe"]) else (lib.store.heads(m["recipe"]) or [None])[-1]
            if not mvid or not lib.store.has_version(mvid) or not lib.view(mvid).readable:
                skipped.append({"source": src["eid"], "reason": f"member {m['mkey']} is not on this device"})
                continue
            add(lib.view(mvid).body, _exact(m.get("scale", "1"), scale), src["eid"])
    return out, skipped


def supply_of(lib: Library, kitchen: dict | None, scopes: list[str]) -> list[dict]:
    """The kitchen's supply as ``[{eid, ingredient, qty, ...kind data}]`` (the canonical ingredient), or ``[]`` without a kitchen."""
    out = []
    for s in (kitchen or {}).get("supply", []):
        vid = _pin_vid(lib, s["ingredient"])
        if s.get("deleted") or vid is None:
            continue
        canon = _canonical(lib, vid, scopes)
        out.append({**_kind_info(lib, canon), "eid": s["eid"], "qty": s["qty"]})
    return out


def derive_list(lib: Library, sources: list[dict], kitchen: dict | None = None, store: dict | None = None) -> dict:
    """The derivation for a list's sources against a kitchen's supply and a store's aisles: ``shopping.derive``'s result plus ``skipped``."""
    scopes = ([kitchen["id"]] if kitchen else []) + [lib.uid]
    ds, skipped = demands(lib, sources, scopes)
    r = shopping.derive(ds, supply_of(lib, kitchen, scopes), (store or {}).get("aisles"))
    return {**r, "skipped": skipped}


# ---- the stored record ------------------------------------------------------------------------------------------------------------------


def _item(lib: Library, d: dict) -> dict:
    return {"eid": lib.env.uuid(), "stamp": lib.env.stamp(), "ingredient": {"lid": d["lid"], "vid": d["ingredient"]}, "qty": d["qty"], "from": d["from"]}


def _comparable(item: dict) -> dict:
    """A stored item as :func:`feed_me.shopping.refresh` reads it."""
    return {**item, "lid": item["ingredient"]["lid"]}


def make_list(lib: Library, name: str, sources: list[tuple[str, str | None]], *, kitchen: dict | None = None, store: dict | None = None) -> dict:
    """A new shopping list for ``sources`` (``(recipe or menu, scale)``: a lineage or a version), derived and stored."""
    src = []
    for target, scale in sources:
        vid = derive_._version_of(lib, target)
        pin = {"lid": lib.store.lineage_of(vid), "vid": vid} if lib.store.lineage(lib.store.lineage_of(vid))["author"] != lib.uid else {"lid": lib.store.lineage_of(vid)}
        src.append({"eid": lib.env.uuid(), "stamp": lib.env.stamp(), "target": pin, **({"scale": scale} if scale and scale != "1" else {})})
    rec = {"kind": "record", "type": "shopping_list", "id": lib.env.uuid(), "owner": lib.uid, "created": lib.env.now(), "stamp": lib.env.stamp(), "name": name,
           "sources": src, **({"kitchen": kitchen["id"]} if kitchen else {}), **({"store": store["id"]} if store else {})}
    r = derive_list(lib, src, kitchen, store)
    items = [_item(lib, d) for d in r["items"]]
    if items:
        rec["items"] = items
    lib.store.put_record(rec)
    return rec


def refresh_list(lib: Library, rec: dict, *, kitchen: dict | None = None, store: dict | None = None, apply: bool = False) -> dict:
    """What a refresh would change in a stored list (``{add, change, gone, same}``); with ``apply`` it is made: new items added, changed ones rewritten (keeping their
    ``eid`` and ``checked``), gone ones removed (as a tombstone); manual and removed items are left alone."""
    src = [s for s in rec.get("sources", []) if not s.get("deleted")]
    fresh = derive_list(lib, src, kitchen, store)
    stored = [i for i in rec.get("items", [])]
    diff = shopping.refresh([_comparable(i) for i in stored], [{**d, "lid": d["lid"]} for d in fresh["items"]])
    if apply:
        items = [dict(i) for i in stored]
        by_eid = {i["eid"]: i for i in items}
        for c in diff["change"]:
            it = by_eid[c["old"]["eid"]]
            it["qty"], it["from"], it["stamp"] = c["new"]["qty"], c["new"]["from"], lib.env.stamp()
        for g in diff["gone"]:
            by_eid[g["eid"]].update(deleted=True, stamp=lib.env.stamp())
        items += [_item(lib, d) for d in diff["add"]]
        lib.store.put_record({**rec, "items": items, "stamp": lib.env.stamp()})
    return {**diff, "skipped": fresh["skipped"]}


def edit_item(lib: Library, rec: dict, eid: str, *, qty: dict | None = None, note: str | None = None, remove: bool = False, checked_by: str | None = None) -> dict:
    """Change one item of a stored list.  Editing a derived item turns it into a manual one (refresh will not touch it); removing one keeps a tombstone."""
    items = [dict(i) for i in rec.get("items", [])]
    it = next((i for i in items if i["eid"] == eid), None)
    if it is None:
        raise LibraryError("no such item")
    if remove:
        it["deleted"] = True
    if qty is not None:
        it["qty"], it["manual"] = qty, True
    if note is not None:
        it["note"], it["manual"] = note, True
    if checked_by is not None:
        it["checked"] = {"by": checked_by, "at": lib.env.now()} if checked_by else None
        if it["checked"] is None:
            del it["checked"]
    it["stamp"] = lib.env.stamp()
    out = {**rec, "items": items, "stamp": lib.env.stamp()}
    lib.store.put_record(out)
    return out


def apply_list(lib: Library, rec: dict, kitchen: dict, amounts: dict[str, dict] | None = None) -> dict:
    """*Done shopping*: each checked item (its list amount, or ``amounts[eid]``) is added to the kitchen's supply; the list records ``applied_at``.  Returns the kitchen."""
    scopes = [kitchen["id"], lib.uid]
    supply = supply_of(lib, kitchen, scopes)
    checked = []
    for i in rec.get("items", []):
        if i.get("deleted") or not i.get("checked"):
            continue
        vid = _pin_vid(lib, i["ingredient"])
        if vid is None:
            continue
        info = _kind_info(lib, _canonical(lib, vid, scopes))
        checked.append({**info, "qty": (amounts or {}).get(i["eid"], i["qty"])})
    updates = shopping.apply_to_supply(supply, checked)
    items = [dict(s) for s in kitchen.get("supply", [])]
    now = lib.env.now()
    for u in updates:
        if u["eid"] is not None:
            it = next(s for s in items if s["eid"] == u["eid"])
            it["qty"], it["stamp"] = u["qty"], lib.env.stamp()
        else:
            lid = lib.store.lineage_of(u["ingredient"])
            items.append({"eid": lib.env.uuid(), "stamp": lib.env.stamp(), "ingredient": {"lid": lid, "vid": u["ingredient"]}, "qty": u["qty"], "acquired": now})
    k = {**kitchen, "supply": items, "stamp": lib.env.stamp()}
    lib.store.put_record(k)
    lib.store.put_record({**rec, "applied_at": now, "stamp": lib.env.stamp()})
    return k
