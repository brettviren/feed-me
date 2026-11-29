"""Finding and browsing what other people made available: `search`, `catalogs`, `catalog`, `catalog-entries` (protocol.md 6.4, 6.5)."""

from ... import pages
from ... import search as engine
from ...library import Library
from ..context import Ctx
from ..errors import ProtocolError
from ..feed import Feed
from ..registry import message, need
from ..scoped import ScopedStore

SCOPES = ("shared", "available")


def visible_sets(ctx: Ctx, scopes) -> dict[str, set[str]]:
    """For each requested scope, the versions this account may find through it: `shared` is what it accepted, `available` what is public."""
    p, hub = ctx.principal, ctx.hub
    uids = hub.uids(p.account)
    out: dict[str, set[str]] = {}
    grants = hub._active_grants(p.account)
    if "shared" in scopes:
        roots: set[str] = set()
        for g in grants:
            if g["grantee"] != "*":
                roots |= hub._grant_versions(g)
        out["shared"] = set(hub.closure(roots))
    if "available" in scopes:
        roots = set()
        for g in grants:
            if g["grantee"] == "*" and g["owner"] not in uids:
                roots |= hub._grant_versions(g)
        out["available"] = set(hub.closure(roots))
    return out


@message("search", action="read")
def search(ctx: Ctx, body: dict) -> dict:
    q = need(body, "q")
    scopes = body.get("scope") or list(SCOPES)
    if not isinstance(q, str) or not isinstance(scopes, list) or not scopes or any(s not in SCOPES for s in scopes):
        raise ProtocolError(400, "malformed", "q is text and scope is a list of shared and available")
    offset, limit = max(0, int(body.get("offset", 0))), max(1, min(int(body.get("limit", 10)), ctx.limits.search_page))
    sets = visible_sets(ctx, scopes)
    union = set().union(*sets.values()) if sets else set()
    lib = Library(ScopedStore(ctx.store, union), ctx.principal.account, ctx.env)
    result = engine.search(lib, q, limit=offset + limit)
    hits = []
    for h in result.hits[offset:offset + limit]:
        owner = ctx.store.lineage(h.lid)["author"]
        source = "shared" if h.vid in sets.get("shared", ()) else "available"
        f = h.facts
        hits.append({
            "source": source, "owner": {"uid": owner, "handle": ctx.hub.handle_of(owner)}, "type": h.type, "lid": h.lid, "vid": h.vid, "name": h.name,
            "why": h.why,
            "facts": None if f is None else {"time": f.total_time, "diet": f.diet, "dietKnown": f.diet_known, "declared": f.declared, "total": f.total},
            "snippet": [{"text": t, "mark": bool(m)} for t, m in pages.segments(h.snippet)],
        })
    nxt = offset + limit if offset + limit < result.total else None
    return {"query": result.query.to_text(), "warnings": sorted(set(result.warnings)), "total": result.total, "hits": hits,
            **({"next": nxt} if nxt is not None else {})}


# ---- catalogs --------------------------------------------------------------------------------------------------------------------------


def catalog_grants(ctx: Ctx, scope: str) -> list[dict]:
    """The grants through which a scope reaches whole catalogs."""
    if scope not in SCOPES:
        raise ProtocolError(400, "malformed", "scope is shared or available")
    uids = ctx.hub.uids(ctx.principal.account)
    out = []
    for g in ctx.hub._active_grants(ctx.principal.account):
        public = g["grantee"] == "*"
        if (scope == "available") == public and "catalog" in g["selector"] and g["owner"] not in uids:
            out.append(g)
    return out


def size_of(ctx: Ctx, vids) -> int:
    """Bytes of the versions and of the images they use: what *Load all* would fetch."""
    db = ctx.store.db
    vids = list(vids)
    total = 0
    for i in range(0, len(vids), 500):
        chunk = vids[i:i + 500]
        marks = ",".join("?" * len(chunk))
        total += db.execute(f"SELECT COALESCE(SUM(length(body)), 0) FROM version WHERE vid IN ({marks})", chunk).fetchone()[0]
        total += db.execute(f"SELECT COALESCE(SUM(length(b.data) * 3 / 4), 0) FROM blob b WHERE b.bid IN (SELECT bid FROM version_blob WHERE vid IN ({marks}))",
                            chunk).fetchone()[0]
    return total


def count_below(nodes: list[dict]) -> tuple[int, int, list[str]]:
    entries = folders = 0
    vids: list[str] = []
    for n in nodes:
        if n["kind"] == "folder":
            e, f, v = count_below(n["children"])
            entries, folders, vids = entries + e, folders + 1 + f, vids + v
        else:
            entries += 1
            vids.append(n["vids"][-1])
    return entries, folders, vids


@message("catalogs", action="read")
def catalogs(ctx: Ctx, body: dict) -> dict:
    scope = need(body, "scope")
    offset, limit = max(0, int(body.get("offset", 0))), max(1, min(int(body.get("limit", 20)), ctx.limits.search_page))
    rows = []
    feed = Feed(ctx.backend)
    for g in catalog_grants(ctx, scope):
        cat = ctx.store.get_record(g["selector"]["catalog"])
        if cat is None:
            continue
        entries = count_below(feed.tree(g["owner"], g))[0]
        rows.append({"id": cat["id"], "name": cat["name"], "owner": {"uid": g["owner"], "handle": ctx.hub.handle_of(g["owner"])}, "count": entries,
                     "published": g.get("accepted") or g["created"]})
    rows.sort(key=lambda r: (r["name"].lower(), r["id"]))
    return {"catalogs": rows[offset:offset + limit], "total": len(rows)}


def find_level(tree: list[dict], path: list[str]) -> list[dict]:
    here = tree
    for slug in path:
        node = next((n for n in here if n["kind"] == "folder" and n["slug"] == slug), None)
        if node is None:
            raise ProtocolError(404, "", "no such folder")
        here = node["children"]
    return here


def open_catalog(ctx: Ctx, body: dict) -> tuple[dict, list[dict]]:
    cid = need(body, "id")
    path = body.get("path") or []
    if not isinstance(path, list):
        raise ProtocolError(400, "malformed", "path is a list of folder slugs")
    feed = Feed(ctx.backend)
    for scope in SCOPES:
        for g in catalog_grants(ctx, scope):
            if g["selector"]["catalog"] == cid:
                cat = ctx.store.get_record(cid)
                return {"id": cid, "name": cat["name"], "owner": g["owner"]}, find_level(feed.tree(g["owner"], g), path)
    raise ProtocolError(404, "", "no such catalog")


@message("catalog", action="read")
def catalog(ctx: Ctx, body: dict) -> dict:
    offset, limit = max(0, int(body.get("offset", 0))), max(1, min(int(body.get("limit", 20)), ctx.limits.search_page))
    cat, level = open_catalog(ctx, body)
    entries, folders, vids = count_below(level)
    ordered = sorted(level, key=lambda n: (n["kind"] != "folder", (n.get("name") or "").lower()))
    nodes = []
    for n in ordered[offset:offset + limit]:
        if n["kind"] == "folder":
            e, f, _ = count_below(n["children"])
            nodes.append({"kind": "folder", "name": n["name"], "slug": n["slug"], "below": {"entries": e, "folders": f}})
        else:
            nodes.append({"kind": "entry", "type": n["type"], "lid": n["lid"], "vid": n["vids"][-1], "name": n["name"]})
    return {"catalog": {"id": cat["id"], "name": cat["name"]}, "path": body.get("path") or [], "nodes": nodes, "total": len(level),
            "below": {"entries": entries, "folders": folders, "bytes": size_of(ctx, vids)}}


@message("catalog-entries", action="read")
def catalog_entries(ctx: Ctx, body: dict) -> dict:
    offset, limit = max(0, int(body.get("offset", 0))), max(1, min(int(body.get("limit", ctx.limits.page_lines)), ctx.limits.page_lines))
    _cat, level = open_catalog(ctx, body)
    flat: list[dict] = []

    def walk(nodes):
        for n in sorted(nodes, key=lambda x: (x["kind"] != "folder", (x.get("name") or "").lower())):
            if n["kind"] == "folder":
                walk(n["children"])
            else:
                flat.append({"type": n["type"], "lid": n["lid"], "vid": n["vids"][-1]})

    walk(level)
    return {"entries": flat[offset:offset + limit], "total": len(flat), "size": {"entries": len(flat), "bytes": size_of(ctx, [e["vid"] for e in flat])}}
