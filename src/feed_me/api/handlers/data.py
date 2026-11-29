"""Moving the data: `sync`, `get`, blobs and `export` (protocol.md 5.4, 6.2 to 6.5, 4.9)."""

import base64
import hashlib
import json

from flask import Response

from ... import kitchens
from ..context import Ctx
from ..errors import ProtocolError
from ..feed import Feed
from ..registry import message, need

REPORT = {"version": "versions", "blob": "blobs", "draft": "drafts", "record": "records"}


def kitchen_of(sub: str) -> str | None:
    return sub.split(":", 1)[1] if sub.startswith("kitchen:") else None


def bound_to(kid: str, line: dict) -> bool:
    """May this line travel in a kitchen's subscription?  Only records of that kitchen: itself, what is bound to it, its equivalences."""
    if line.get("kind") != "record":
        return False
    return line.get("id") == kid or line.get("kitchen") == kid or (line.get("type") == "equiv" and line.get("scope") == kid)


@message("sync", action="read")
def sync(ctx: Ctx, body: dict) -> dict:
    sub = need(body, "subscription")
    cursor, push = body.get("cursor"), body.get("push") or []
    limit = int(body.get("limit", ctx.limits.page_lines))
    p, hub = ctx.principal, ctx.hub
    kid = kitchen_of(sub)
    if sub not in ("own", "shared") and kid is None:
        raise ProtocolError(400, "malformed", f"no subscription {sub!r}")
    if kid:
        ctx.auth.require(p, "kitchen", kid)
    refused, wanted = [], set()
    report = {"versions": 0, "blobs": 0, "drafts": 0, "records": 0, "conflicts": [], "published": 0}
    if push:
        if sub == "shared":
            raise ProtocolError(403, "scope", "the shared subscription is read-only")
        if not isinstance(push, list):
            raise ProtocolError(400, "malformed", "push is a list")
        if len(push) > ctx.limits.push_lines:
            raise ProtocolError(413, "page", f"push at most {ctx.limits.push_lines} lines at a time")
        if sub == "own":
            ctx.auth.require(p, "replicate")
        before = {li["lid"]: set(ctx.store.versions(li["lid"])) for u in hub.uids(p.account) for li in ctx.store.lineages(author=u)}
        for entry in push:
            line = entry.get("line") if isinstance(entry, dict) and "line" in entry else entry
            if not isinstance(line, dict):
                refused.append({"kind": None, "id": None, "reason": "invalid", "detail": "a pushed item is an object"})
                continue
            if kid and not bound_to(kid, line):
                refused.append({"kind": line.get("kind"), "id": line.get("id") or line.get("lid"), "reason": "not-allowed",
                                "detail": "a kitchen's subscription takes only that kitchen's records"})
                continue
            out = hub.accept(p.account, line, entry.get("base") if isinstance(entry, dict) else None)
            for r in out["refused"]:
                refused.append({"kind": out["kind"], "id": out["id"], **r})
            if out["applied"]:
                report[REPORT.get(out["kind"], "records")] += 1
            if out["conflict"]:
                report["conflicts"].append(out["conflict"])
            wanted |= set(out["wanted"])
        if sub == "own":
            report["published"] = hub._publish_followed(p.account, before)
    feed = Feed(ctx.backend)
    page = {"items": [], "more": False, "cursor": cursor}
    if limit > 0:
        page = feed.pull(p, sub, cursor, limit)
    n = ctx.store.db.execute("SELECT COALESCE(MAX(n), 0) FROM notice WHERE account = ?", (p.account,)).fetchone()[0]
    return {"cursor": page["cursor"], "more": page["more"], "pull": page["items"], "refused": refused, "report": report,
            "wanted": {"blobs": sorted(wanted)}, "notices": n}


@message("get", action="read")
def get(ctx: Ctx, body: dict) -> dict:
    vids = need(body, "vids")
    if not isinstance(vids, list) or len(vids) > ctx.limits.page_lines:
        raise ProtocolError(413, "page", f"ask for at most {ctx.limits.page_lines} versions at a time")
    have = set(body.get("have") or [])
    vis = ctx.hub.visible(ctx.principal.account).all()
    lines, stubs, missing, denied = [], [], [], []
    want: list[str] = []
    for v in vids:
        if not ctx.store.has_version(v):
            missing.append(v)
        elif v not in vis:
            denied.append(v)
        else:
            want.append(v)
    todo = ctx.hub.closure(want) if body.get("closure") else set(want)
    for v in sorted(todo):
        if v not in vis:
            denied.append(v)
        elif v not in have:
            lines.append(ctx.store.get_version(v))
    blobs = sorted({b for v in todo if v in vis for b in ctx.store.blobs_of(v)})
    feed = Feed(ctx.backend)
    out = []
    for b in blobs:
        it = feed.item("blob", b, ctx.principal)
        if it:
            (out if "line" in it else stubs).append(it["line"] if "line" in it else it["blob"])
    return {"lines": out + lines, "blobs": stubs, "missing": missing, "denied": sorted(set(denied))}


@message("export", action="export")
def export(ctx: Ctx, body: dict) -> Response:
    lines = ctx.hub.restore(ctx.principal.account)
    return Response("".join(json.dumps(l, ensure_ascii=False, separators=(",", ":")) + "\n" for l in lines), content_type="application/x-ndjson")


# ---- blobs: not JSON messages, registered on the app (app.py) ----------------------------------------------------------------------------


def blob_readable(ctx: Ctx, bid: str) -> bool:
    if ctx.store.db.execute("SELECT 1 FROM blob_owner WHERE bid = ? AND account = ?", (bid, ctx.principal.account)).fetchone():
        return True
    vis = ctx.hub.visible(ctx.principal.account).all()
    return any(r[0] in vis for r in ctx.store.db.execute("SELECT vid FROM version_blob WHERE bid = ?", (bid,)))


def get_blob(ctx: Ctx, bid: str) -> Response:
    ctx.auth.require(ctx.principal, "read")
    line = ctx.store.get_blob(bid)
    if line is None or not blob_readable(ctx, bid):
        raise ProtocolError(404, "", "no such image")
    return Response(base64.b64decode(line["data"]), content_type=line.get("mime") or "application/octet-stream",
                    headers={"Cache-Control": "public, max-age=31536000, immutable"})


def put_blob(ctx: Ctx, bid: str, data: bytes, mime: str) -> tuple:
    ctx.auth.require(ctx.principal, "blob-upload")
    if len(data) > ctx.limits.max_blob:
        raise ProtocolError(413, "blob", "that image is larger than the server accepts")
    if "sha256:" + hashlib.sha256(data).hexdigest() != bid:
        raise ProtocolError(422, "id-mismatch", "the ID is not the hash of the bytes")
    existed = ctx.store.get_blob(bid) is not None
    ctx.store.put_blob({"kind": "blob", "bid": bid, "mime": mime, "data": base64.b64encode(data).decode()})
    with ctx.store.db:
        ctx.store.db.execute("INSERT OR IGNORE INTO blob_owner (bid, account, at) VALUES (?,?,?)", (bid, ctx.principal.account, ctx.env.now()))
    return (200 if existed else 201), {}
