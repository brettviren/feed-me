"""The feeds behind `sync` (docs/design/protocol.md 6.2, 6.3, 7): what a subscription holds now, and what changed after a cursor.

A subscription is `own`, `kitchen:<id>` or `shared`.  Each is described by a **scope**: the keys of what the account may see through it
right now, computed with the hub's rules (:meth:`Hub.holdings`, :meth:`Hub.visible` and the kitchen functions).  A pull is then either

* a **snapshot** (null cursor): the whole scope, paged by key, ending with a cursor that continues as a delta; or
* a **delta**: the keys the change log (`change`, filled by triggers) lists after the cursor, kept if they are in the scope now, plus what
  the changes made visible without writing it (a new grant, a new pin, a new publication), plus `drop`s for what stopped being visible.

Cursors are opaque to clients: a prefix, and base64 of a small JSON object.  A cursor that does not parse or names another subscription is
`410 cursor-expired`, which only costs the device a null-cursor resync.
"""

import base64
import json
import re

from .. import kitchens
from ..auth import Principal
from ..sharing import AccessDenied
from .errors import ProtocolError

VID = re.compile(r"sha256:[0-9a-f]{64}")
PHASE = {"share": 0, "blob": 1, "version": 2, "draft": 3, "record": 4, "relation": 5}
TYPE_RANK = {"ingredient": 0, "equipment": 0, "recipe": 1, "menu": 2, "dish": 3, "meal": 3}
PREFIX = "fm1."


def encode(c: dict) -> str:
    return PREFIX + base64.urlsafe_b64encode(json.dumps(c, separators=(",", ":")).encode()).decode().rstrip("=")


def decode(text: str, sub: str) -> dict:
    try:
        if not text.startswith(PREFIX):
            raise ValueError
        raw = text[len(PREFIX):]
        c = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
        if c.get("u") != sub or c.get("k") not in ("s", "d") or not isinstance(c.get("q"), int):
            raise ValueError
        return c
    except (ValueError, TypeError, KeyError) as e:
        raise ProtocolError(410, "cursor-expired", "that cursor cannot be continued: start again with a null cursor") from e


class Scope:
    """What one subscription holds for one account, now, as keys."""

    def __init__(self):
        self.versions: set[str] = set()
        self.blobs: set[str] = set()
        self.drafts: set[str] = set()
        self.records: set[str] = set()
        self.relations: set[tuple[str, str]] = set()
        self.shares: dict[str, dict] = {}  # grant id -> the grant record


class Feed:
    def __init__(self, backend):
        self.b, self.hub, self.store = backend, backend.hub, backend.store

    # ---- the clock ---------------------------------------------------------------------------------------------------------

    def head(self) -> int:
        return self.store.db.execute("SELECT COALESCE(MAX(seq), 0) FROM change").fetchone()[0]

    def floor(self) -> int:
        row = self.store.db.execute("SELECT value FROM meta WHERE key = 'change_floor'").fetchone()
        return int(row[0]) if row else 0

    # ---- scopes ------------------------------------------------------------------------------------------------------------

    def scope(self, p: Principal, sub: str) -> Scope:
        if sub == "own":
            return self._own(p)
        if sub == "shared":
            return self._shared(p)
        if sub.startswith("kitchen:"):
            return self._kitchen(p, sub.split(":", 1)[1])
        raise ProtocolError(400, "malformed", f"no subscription {sub!r}")

    @staticmethod
    def _rel_key(type_: str, row: dict) -> str:
        return {"equiv": f"{row.get('scope')}/{row.get('member')}", "slug": f"{row.get('namespace')}/{row.get('name')}",
                "publication": f"{row.get('owner')}/{row.get('vid')}"}[type_]

    def _own(self, p: Principal) -> Scope:
        s, uids = Scope(), self.hub.uids(p.account)
        s.versions = set(self.hub.holdings(p.account))
        s.blobs = {b for v in s.versions for b in self.store.blobs_of(v)}
        for u in uids:
            for li in self.store.lineages(author=u):
                if self.store.get_draft(li["lid"]) is not None:
                    s.drafts.add(li["lid"])
            for r in self.store.list_records(owner=u, include_deleted=True):
                if r["type"] != "share_grant":
                    s.records.add(r["id"])
            for t in ("slug", "equiv"):
                for row in self.store.list_relations(t, owner=u, include_deleted=True):
                    s.relations.add((t, self._rel_key(t, row)))
        return s

    def _kitchen(self, p: Principal, kid: str) -> Scope:
        try:
            uids, _k, _role = self.hub._member_kitchen(p.account, kid)
        except AccessDenied as e:
            raise ProtocolError(410, "subscription-ended", "you are not a member of that kitchen (any more)") from e
        s = Scope()
        s.versions = set(self.hub._kitchen_versions(uids, [kid]))
        s.blobs = {b for v in s.versions for b in self.store.blobs_of(v)}
        s.records = {r["id"] for r in self.hub._kitchen_records(uids, kid)}
        s.relations = {("equiv", self._rel_key("equiv", row)) for row in self.store.list_relations("equiv", scope=kid, include_deleted=True)}
        return s

    def _shared(self, p: Principal) -> Scope:
        s = Scope()
        roots: set[str] = set()
        for g in self.hub._active_grants(p.account):
            if g["grantee"] == "*":
                continue  # a public grant is *available*, found by search and browsing, never mirrored by default (protocol 6.5)
            s.shares[g["id"]] = g
            roots |= self.hub._grant_versions(g)
        s.versions = set(self.hub.closure(roots))
        s.blobs = {b for v in s.versions for b in self.store.blobs_of(v)}
        return s

    # ---- items -------------------------------------------------------------------------------------------------------------

    def key_of(self, kind: str, key) -> tuple:
        """The sort key of a scope entry: its phase, then something stable within the phase."""
        if kind == "version":
            li = self.store.lineage(self.store.lineage_of(key))
            return (PHASE["version"], f"{TYPE_RANK.get((li or {}).get('type'), 4)}:{key}")
        if kind == "relation":
            return (PHASE["relation"], f"{key[0]}:{key[1]}")
        return (PHASE[kind], str(key))

    def item(self, kind: str, key, p: Principal) -> dict | None:
        lim = self.b.limits.inline_blob
        if kind == "version":
            line = self.store.get_version(key)
        elif kind == "blob":
            line = self.store.get_blob(key)
            if line is not None and len(line.get("data", "")) * 3 // 4 > lim:
                return {"blob": {"bid": key, "size": len(line["data"]) * 3 // 4, "mime": line.get("mime")}}
        elif kind == "draft":
            line = self.store.get_draft(key)
        elif kind == "record":
            line = self.store.get_record(key)
        elif kind == "relation":
            line = self.store.get_relation(key[0], *key[1].split("/", 1))
            if line is not None:
                line = {"kind": "record", "type": key[0], **{k: v for k, v in line.items() if k not in ("kind", "type")}}
        elif kind == "share":
            return {"share": self.share_item(key)}
        else:
            return None
        return {"line": line} if line is not None else None

    def share_item(self, g: dict) -> dict:
        """A grant in effect, with the shared selection as the grantor structured it (protocol 7.1)."""
        owner = g["owner"]
        return {"id": g["id"], "owner": owner, "handle": self.hub.handle_of(owner), "selector": g["selector"], "accepted": g.get("accepted"),
                "follow_new": bool(g.get("follow_new")), "tree": self.tree(owner, g)}

    def tree(self, owner: str, g: dict) -> list[dict]:
        """Nested folders and entries, from the roots the selector reaches and the folder paths they were filed under."""
        top: list[dict] = []
        folders: dict[tuple, dict] = {}

        def level(path: tuple) -> list[dict]:
            if not path:
                return top
            if path not in folders:
                node = {"kind": "folder", "name": path[-1], "slug": re.sub(r"[^a-z0-9]+", "-", path[-1].lower()).strip("-"), "children": []}
                folders[path] = node
                level(path[:-1]).append(node)
            return folders[path]["children"]

        for r in self.hub.roots(owner, g["selector"]):
            pub = self.hub._published(owner, r.lid)
            vids = sorted(pub if r.vids is None else (pub & r.vids))
            if not vids:
                continue
            info = self.store.lineage(r.lid)
            head = self.store.get_version(self.hub._topological(vids)[-1])
            level(tuple(r.path)).append({"kind": "entry", "lid": r.lid, "vids": vids, "name": head["body"].get("name"), "type": info["type"]})
        return top

    # ---- pulling -----------------------------------------------------------------------------------------------------------

    def pull(self, p: Principal, sub: str, cursor: str | None, limit: int) -> dict:
        """One page of a subscription: `{items, cursor, more}`."""
        limit = max(1, min(limit or self.b.limits.page_lines, self.b.limits.page_lines))
        scope = self.scope(p, sub)
        head = self.head()
        if cursor is None:
            c = {"u": sub, "k": "s", "q": head, "h": None, "a": None}
            keys = self.snapshot_keys(scope)
        else:
            c = decode(cursor, sub)
            if c["q"] < self.floor() or c["q"] > head:
                raise ProtocolError(410, "cursor-expired", "that cursor is no longer held: start again with a null cursor")
            keys = self.snapshot_keys(scope) if c["k"] == "s" else None
            if c["k"] == "d":
                hd = c["h"] or head
                c["h"] = hd
                keys = self.delta_keys(p, sub, scope, c["q"], hd)
        items, more, last = [], False, c.get("a")
        after = tuple(last) if last else None
        budget = self.b.limits.page_bytes
        size = 0
        for order, kind, key in keys:
            if after is not None and order <= after:
                continue
            if isinstance(kind, str) and kind == "drop":
                it = {"drop": key}
            else:
                it = self.item(kind, key, p)
                if it is None:
                    continue
            n = len(json.dumps(it, separators=(",", ":")))
            if items and (len(items) >= limit or size + n > budget):
                more = True
                break
            items.append(it)
            size += n
            last = list(order)
        if more:
            return {"items": items, "more": True, "cursor": encode({**c, "a": last})}
        done_q = c["h"] if c["k"] == "d" and c["h"] else (c["q"] if c["k"] == "s" else head)
        return {"items": items, "more": False, "cursor": encode({"u": sub, "k": "d", "q": done_q, "h": None, "a": None})}

    def snapshot_keys(self, s: Scope) -> list[tuple]:
        out = [((PHASE["share"], g["id"]), "share", g) for g in s.shares.values()]
        out += [(self.key_of("blob", b), "blob", b) for b in s.blobs]
        out += [(self.key_of("version", v), "version", v) for v in s.versions]
        out += [(self.key_of("draft", d), "draft", d) for d in s.drafts]
        out += [(self.key_of("record", r), "record", r) for r in s.records]
        out += [(self.key_of("relation", r), "relation", r) for r in s.relations]
        return sorted(out, key=lambda x: x[0])

    # ---- deltas ------------------------------------------------------------------------------------------------------------

    def changes(self, since: int, upto: int) -> list[tuple[str, str]]:
        rows = self.store.db.execute("SELECT DISTINCT kind, key FROM change WHERE seq > ? AND seq <= ? ORDER BY seq", (since, upto)).fetchall()
        return [(k, v) for k, v in rows]

    def delta_keys(self, p: Principal, sub: str, s: Scope, since: int, upto: int) -> list[tuple]:
        ch = self.changes(since, upto)
        changed = {"version": set(), "blob": set(), "draft": set(), "record": set(), "relation": set(), "publication": set()}
        for kind, key in ch:
            if kind in ("equiv", "slug"):
                changed["relation"].add((kind, key))
            elif kind == "advisory":
                changed["record"].add(key)
            else:
                changed[kind].add(key)
        want: set[tuple] = set()
        want |= {("version", v) for v in changed["version"] & s.versions}
        want |= {("blob", b) for b in changed["blob"] & s.blobs}
        want |= {("draft", d) for d in changed["draft"] & s.drafts}
        want |= {("record", r) for r in changed["record"] & s.records}
        want |= {("relation", r) for r in changed["relation"] & s.relations}
        drops: list[dict] = []
        if sub == "own":
            for rid in changed["record"] & s.records:  # a catalog that changed may pin versions that are new to the device
                rec = self.store.get_record(rid)
                if rec and rec["type"] == "catalog":
                    pins = {i["target"]["vid"] for i in rec.get("items", []) if i.get("kind") == "entry" and i["target"].get("vid")}
                    want |= {("version", v) for v in self.hub.closure(pins) if v in s.versions}
                    want |= {("blob", b) for v in self.hub.closure(pins) for b in self.store.blobs_of(v) if b in s.blobs}
        elif sub.startswith("kitchen:"):
            for rid in changed["record"] & s.records:  # a list or session that changed may pin versions new to the device
                mentioned = set(VID.findall(json.dumps(self.store.get_record(rid) or {})))
                for v in self.hub.closure(mentioned & s.versions):
                    want.add(("version", v))
                    want |= {("blob", b) for b in self.store.blobs_of(v)}
        elif sub == "shared":
            want, drops = self._shared_delta(p, s, changed, want)
        out = [((PHASE["share"], key), "share", s.shares[key]) if kind == "share" else (self.key_of(kind, key), kind, key) for kind, key in want]
        out += [((9, d["kind"] + ":" + d["id"]), "drop", d) for d in drops]
        return sorted(out, key=lambda x: x[0])

    def _shared_delta(self, p: Principal, s: Scope, changed: dict, want: set) -> tuple[set, list]:
        touched_owners: set[str] = set()
        for rid in changed["record"]:
            rec = self.store.get_record(rid)
            if rec and rec["type"] in ("share_grant", "catalog"):
                touched_owners.add(rec["owner"])
        for key in changed["publication"]:
            touched_owners.add(key.split("/", 1)[0])
        drops: list[dict] = []
        for g in s.shares.values():
            if g["owner"] in touched_owners or g["id"] in changed["record"]:
                want.add(("share", g["id"]))
                for v in self.hub.closure(self.hub._grant_versions(g)):
                    want.add(("version", v))
                    want |= {("blob", b) for b in self.store.blobs_of(v)}
        uids = self.hub.uids(p.account)
        for rid in changed["record"]:  # a grant that is no longer in effect for this account takes its versions with it
            g = self.store.get_record(rid)
            if g and g["type"] == "share_grant" and g["id"] not in s.shares and (g["grantee"] in uids or g["grantee"] == "*"):
                gone = self.hub.closure(self.hub._grant_versions(g)) - s.versions
                drops += [{"kind": "version", "id": v, "reason": "access-ended"} for v in sorted(gone)]
                drops.append({"kind": "share", "id": g["id"], "reason": "access-ended"})
        for key in changed["publication"]:
            owner, vid = key.split("/", 1)
            row = self.store.get_relation("publication", owner, vid)
            if row and row.get("withdrawn") and vid not in s.versions:
                drops.append({"kind": "version", "id": vid, "reason": "withdrawn"})
        return want, drops
