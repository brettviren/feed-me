"""The sync protocol between a PWA and the backend.

Entities are JSON documents with a UUID ``id``, an ``owner`` and an integer
``rev`` that the *server* increments.  A client pushes an entity together with
``base`` (the rev it edited from).  If ``base`` equals the server rev the edit
applies cleanly.  Otherwise it is a conflict, resolved per entity:

* ``shopping_list``, ``instance`` and ``folder`` entities are merged item-by-item
  (this is what lets two people tick things off one shared list);
* everything else is last-writer-wins on the client's ``updated`` stamp.

Every accepted revision is kept in ``revisions``, so a losing edit is never
destroyed.
"""

import json
import logging
import re

from . import acl, suggest
from .store import Store, now_iso

log = logging.getLogger("feed_me.sync")

TYPES = {
    "equipment", "ingredient", "recipe", "meal", "batch", "shopping_list",
    "prep_timeline", "constraint", "tag", "tagging", "note", "rating", "instance",
    "inventory", "settings", "folder",
}
MAX_ENTITY_BYTES = 256 * 1024
ISO_RE = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z$")
ID_RE = re.compile(r"^[A-Za-z0-9_.:@+-]{1,120}$")


class Rejected(Exception):
    pass


def validate(ent) -> dict:
    if not isinstance(ent, dict):
        raise Rejected("not an object")
    eid, typ = ent.get("id"), ent.get("type")
    if not isinstance(eid, str) or not ID_RE.match(eid):
        raise Rejected("bad id")
    if eid.startswith(("cat:", "@")):
        raise Rejected("reserved id")
    if typ not in TYPES:
        raise Rejected(f"unknown type {typ!r}")
    if len(json.dumps(ent)) > MAX_ENTITY_BYTES:
        raise Rejected("entity too large")
    for key in ("tags", "members", "refs", "applied"):
        if key in ent and not isinstance(ent[key], list):
            raise Rejected(f"{key} must be a list")
    return ent


def _merge_items(a: list, b: list) -> list:
    """Union of two id-keyed item lists; the later ``updated`` wins per item."""
    out: dict[str, dict] = {}
    order: list[str] = []
    for it in list(a or []) + list(b or []):
        if not isinstance(it, dict) or "id" not in it:
            continue
        cur = out.get(it["id"])
        if cur is None:
            order.append(it["id"])
            out[it["id"]] = it
        elif (it.get("updated") or "") >= (cur.get("updated") or ""):
            out[it["id"]] = it
    return [out[i] for i in order]


def _merge_checks(a: dict, b: dict) -> dict:
    out = dict(a or {})
    for k, v in (b or {}).items():
        cur = out.get(k)
        if cur is None or (isinstance(v, dict) and (v.get("t") or "") >= (cur.get("t") or "")):
            out[k] = v
    return out


def merge(server: dict, client: dict) -> dict:
    """Merge for list-like entities: LWW on scalars, union on ``items``/``checks``."""
    newer, older = (client, server) if (client.get("updated") or "") >= (server.get("updated") or "") else (server, client)
    out = dict(newer)
    if "items" in server or "items" in client:
        out["items"] = _merge_items(server.get("items"), client.get("items"))
    if "entries" in server or "entries" in client:
        out["entries"] = _merge_items(server.get("entries"), client.get("entries"))
    if "checks" in server or "checks" in client:
        out["checks"] = _merge_checks(server.get("checks"), client.get("checks"))
    return out


def _summary(old: dict | None, new: dict) -> str:
    if old is None:
        return "created"
    skip = {"rev", "updated", "base", "owner"}
    changed = sorted(k for k in set(old) | set(new)
                     if not k.startswith("_") and k not in skip and old.get(k) != new.get(k))
    return "changed " + ", ".join(changed[:8]) if changed else "touched"


def push_entity(store: Store, user: str, ent: dict) -> dict:
    """Apply one pushed entity.  Returns a result dict with ``status``."""
    validate(ent)
    eid = ent["id"]
    updated = ent.get("updated") if ISO_RE.match(str(ent.get("updated"))) else now_iso()
    base = int(ent.get("base") or 0)
    existing = store.get_entity(eid)
    incoming = {k: v for k, v in ent.items() if not k.startswith("_") and k != "base"}
    incoming["updated"] = updated
    incoming["deleted"] = bool(ent.get("deleted"))

    if existing is None:
        incoming.update(owner=user, rev=1)
        if not ISO_RE.match(str(incoming.get("created"))):
            incoming["created"] = now_iso()
        with store.tx():
            suggest.stamp(store, incoming, user)
            store.put_entity(incoming, user)
            suggest.register(store, incoming)
        return {"id": eid, "status": "accepted", "rev": 1}

    level = acl.access_to(store, user, existing)
    if level not in ("own", "write"):
        raise Rejected("forbidden")
    if existing["type"] != incoming["type"]:
        raise Rejected("type cannot change")
    if level == "write" and incoming["deleted"] and not existing.get("deleted"):
        raise Rejected("only the owner may delete")
    incoming["owner"] = existing["owner"]

    status = "accepted"
    if base == existing["rev"]:
        final = incoming
    else:
        if existing["type"] in ("shopping_list", "instance", "folder"):
            final, status = merge(existing, incoming), "merged"
        elif updated >= existing["updated"]:
            final, status = incoming, "overwrote"
        else:
            # server copy is newer: keep it, tell the client to adopt it
            return {"id": eid, "status": "stale", "rev": existing["rev"], "entity": _public(existing)}
    final["id"], final["type"], final["owner"] = eid, existing["type"], existing["owner"]
    final["rev"] = existing["rev"] + 1
    final["updated"] = final.get("updated") or updated
    final.setdefault("deleted", False)
    created = existing.get("created") or store.first_revision_time(eid)
    if created:
        final["created"] = created  # when it was added never changes
    with store.tx():
        suggest.stamp(store, final, final["owner"])
        store.put_entity(final, user)
        suggest.register(store, final)
    notify(store, user, existing, final)
    res = {"id": eid, "status": status, "rev": final["rev"]}
    if status == "merged":
        res["entity"] = _public(store.get_entity(eid))
    return res


def notify(store: Store, editor: str, old: dict, new: dict) -> None:
    """Tell the owner and everyone sharing an entity that it changed."""
    recipients = acl.audience(store, new) | {new["owner"]}
    recipients.discard(editor)
    if not recipients:
        return
    summary = _summary(old, new)
    kind = "edited" if editor != new["owner"] else "owner-edited"
    for u in recipients:
        if store.user_exists(u):
            store.add_notice(u, new["id"], new["rev"], editor, kind, summary)


def _public(ent: dict) -> dict:
    return {k: v for k, v in ent.items() if not k.startswith("_")}


def sync(store: Store, user: str, req: dict) -> dict:
    """Handle one ``/api/sync`` exchange."""
    since = int(req.get("since") or 0)
    client_vis = req.get("vis")
    push = req.get("push") or []
    if not isinstance(push, list):
        raise Rejected("push must be a list")
    out = {"accepted": [], "conflicts": [], "rejected": []}
    skip_pull: set[str] = set()
    with store.tx():
        store.ack_notices(user, req.get("ack") or [])
        for ent in push:
            try:
                res = push_entity(store, user, ent)
            except Rejected as exc:
                out["rejected"].append({"id": ent.get("id") if isinstance(ent, dict) else None, "reason": str(exc)})
                continue
            if res["status"] in ("accepted", "overwrote"):
                out["accepted"].append({"id": res["id"], "rev": res["rev"]})
                skip_pull.add(res["id"])
            else:  # merged or stale: client must adopt the server's entity
                out["conflicts"].append(res)
                skip_pull.add(res["id"])
        vis = acl.visible(store, user)
        fp = acl.fingerprint(vis)
        changed = fp != client_vis
        rows = _pull_rows(store, user, vis, since, changed)
        out["pull"] = [_public(e) | {"_access": vis[e["id"]][1]} for e in rows if e["id"] not in skip_pull]
        out["vis"] = fp
        if changed:
            out["visible_ids"] = sorted(i for i, (o, _) in vis.items() if o != user)
        out["cursor"] = store.current_seq()
        out["notices"] = store.pending_notices(user)
        out["now"] = now_iso()
    if out["accepted"] or out["conflicts"] or out["rejected"]:
        log.info("sync %s: pushed=%d accepted=%d conflicts=%d rejected=%d pulled=%d",
                 user, len(push), len(out["accepted"]), len(out["conflicts"]), len(out["rejected"]), len(out["pull"]))
    else:
        log.debug("sync %s: pulled=%d", user, len(out["pull"]))
    return out


def _pull_rows(store: Store, user: str, vis: dict, since: int, full_foreign: bool) -> list[dict]:
    own = store.entities_of(user, since=since)
    foreign_ids = [i for i, (o, _) in vis.items() if o != user]
    if full_foreign:
        rows = store.entities_by_ids(foreign_ids)
    else:
        rows = [e for e in store.entities_by_ids(foreign_ids) if e["_seq"] > since]
    return sorted(own + rows, key=lambda e: e["_seq"])
