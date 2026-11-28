"""Sharing graphs, ingredients and equipment between users (docs/design/identity.md 5.7, 10).

Two parts, with no protocol between them yet (they call each other directly):

* :class:`Hub` is the shared backend's store with the rules of who may see what.  Users **replicate** their own objects to it
  (owner-only copies, drafts included), **publish** finalized versions, and **grant** other users views of lineages, folders,
  catalogs, or just the ingredients and equipment inside them.
* The functions at the end are the receiving user's side: look at what is shared, **adopt** it (copy the bytes and their
  dependency closure into the user's own library and pin it in a catalog), follow updates, and pull advisories.

Rules worth knowing (they are decisions, not accidents):

* Only the **author** of a lineage publishes or shares it.  What a share of a recipe carries is the recipe's published versions plus
  everything they depend on (ingredients, equipment, media), because pins must resolve.
* Visibility is computed, not stored: a user sees their own objects, what they hold (their catalog pins and what those depend on),
  and the closure of published versions covered by grants made to them (or to ``*``).
* Revoking a grant removes visibility, **not** what was adopted: adopted versions are copies of immutable bytes.  Advisories are
  the channel for safety news.
* A user's annotations (ratings, notes, tags) never travel with a share.
"""

import copy
from dataclasses import dataclass, field

from .env import Env
from .library import Library, LibraryError
from .store import Store, StoreError


class AccessDenied(PermissionError):
    """The user may not do or see that."""


@dataclass
class Visible:
    roots: set[str] = field(default_factory=set)  # published versions that grants name
    versions: set[str] = field(default_factory=set)  # roots and everything they depend on
    own: set[str] = field(default_factory=set)  # versions the user authored or holds (always visible to them)

    def all(self) -> set[str]:
        return self.versions | self.own


@dataclass
class Root:
    """A lineage a selector reaches: all its published versions (``vids`` None) or only some; ``path`` is the folder path
    (relative to the selected folder or catalog) it was filed under."""

    lid: str
    vids: set[str] | None
    path: tuple[str, ...] = ()


class Hub:
    def __init__(self, store: Store, env: Env):
        self.store, self.env = store, env

    # ---- accounts and ownership -----------------------------------------------------------------------------------

    def handle_of(self, uid: str) -> str | None:
        rec = self.store.get_record(uid)
        return rec["handle"] if rec and rec["type"] == "user" else None

    def uid_of(self, handle: str) -> str | None:
        return next((r["id"] for r in self.store.list_records("user") if r["handle"] == handle), None)

    def _author(self, vid: str) -> str | None:
        lid = self.store.lineage_of(vid)
        return self.store.lineage(lid)["author"] if lid else None

    # ---- replication: a user's own copies ---------------------------------------------------------------------------

    def replicate(self, lib: Library) -> dict:
        """Copy everything of a user's library to the hub, visible only to them.  Returns a report.

        Drafts follow identity 5.7: if the hub's copy changed since this library last saw it and differs, the later stamp wins
        and the other is kept as a new lineage (a *conflict copy*).  A draft of an older generation never replaces a newer one.
        Records replace the hub's copy unless the hub's is newer.
        """
        uid = lib.uid
        report = {"versions": 0, "blobs": 0, "drafts": 0, "records": 0, "conflicts": [], "rejected": [], "published": 0}
        before = {l["lid"]: set(self.store.versions(l["lid"])) for l in self.store.lineages(author=uid)}
        for line in lib.store.export_lines():
            kind = line["kind"]
            try:
                if kind == "blob":
                    report["blobs"] += self.store.put_blob(line)
                elif kind == "version":
                    report["versions"] += self.store.put_version(line)
                elif kind == "draft":
                    if line["body"]["author"] == uid:
                        self._replicate_draft(lib, line, report)
                elif kind == "record" and line.get("owner") == uid:
                    if self._replicate_record(line):
                        report["records"] += 1
            except StoreError as e:
                report["rejected"].append({"kind": kind, "id": line.get("id") or line.get("lid"), "why": str(e)})
        report["published"] = self._publish_followed(uid, before)
        return report

    def _replicate_draft(self, lib: Library, line: dict, report: dict) -> None:
        lid = line["lid"]
        have = self.store.get_draft(lid)
        seen = lib.sync_state.get(lid)
        if have is not None and have["body"] != line["body"]:
            if have["body"]["schema"] > line["body"]["schema"]:
                return  # never replicate down
            if seen != have.get("stamp"):  # the hub's copy moved since this device last saw it: a concurrent edit
                loser, winner = sorted((have, line), key=lambda l: l.get("stamp", ""))
                copy_lid = self._conflict_copy(loser)
                report["conflicts"].append({"lid": lid, "copy": copy_lid, "kept": "this device" if winner is line else "hub"})
                line = winner
                if winner is have:
                    lib.sync_state[lid] = have.get("stamp")
                    report["drafts"] += 0
                    return
        self.store.put_draft(line)
        lib.sync_state[lid] = line.get("stamp")
        report["drafts"] += 1

    def _conflict_copy(self, line: dict) -> str:
        body = copy.deepcopy(line["body"])
        body["lid"] = self.env.uuid()
        body["name"] = f"{body['name']} (conflict)"
        body.pop("from", None)
        self.store.put_draft({"kind": "draft", "lid": body["lid"], "stamp": self.env.stamp(), "body": body})
        return body["lid"]

    def _replicate_record(self, rec: dict) -> bool:
        key = rec.get("id")
        if key is not None:
            have = self.store.get_record(key)
            if have is not None and have["stamp"] > rec["stamp"]:
                return False
        self.store.put_record(rec)
        return True

    def restore(self, uid: str) -> list[dict]:
        """Everything a new device of ``uid`` needs: their versions and what they hold, blobs, drafts and their own records."""
        held = self.holdings(uid)
        lines: list[dict] = []
        blobs: set[str] = set()
        for vid in sorted(held):
            lines.append(self.store.get_version(vid))
            blobs.update(self.store.blobs_of(vid))
        lines = [self.store.get_blob(b) for b in sorted(blobs)] + lines
        for li in self.store.lineages(author=uid):
            d = self.store.get_draft(li["lid"])
            if d is not None:
                lines.append(d)
        lines += [r for r in self.store.list_records(owner=uid) if r["type"] != "share_grant"]
        for t in ("slug", "equiv"):
            lines += self.store.list_relations(t, owner=uid)
        return lines

    # ---- what is held and what is visible ---------------------------------------------------------------------------

    def closure(self, vids) -> set[str]:
        """``vids`` and everything they depend on that the hub has (dependencies, not citations)."""
        out, todo = set(), list(vids)
        while todo:
            v = todo.pop()
            if v in out or not self.store.has_version(v):
                continue
            out.add(v)
            todo.extend(dep for _role, dep in self.store.dependencies(v))
        return out

    def holdings(self, uid: str) -> set[str]:
        """What a user has a right to as their own: their versions and what those depend on, and the closure of their catalog pins
        (adopted versions stay theirs after a share is revoked)."""
        own = [v for li in self.store.lineages(author=uid) for v in self.store.versions(li["lid"])]
        pins = [i["target"]["vid"] for cat in self.store.list_records("catalog", owner=uid)
                for i in cat.get("items", []) if i["kind"] == "entry" and not i.get("deleted") and i["target"].get("vid")]
        return self.closure(own + pins)

    def _published(self, owner: str, lid: str) -> set[str]:
        return {p["vid"] for p in self.store.list_relations("publication", owner=owner, lid=lid) if "withdrawn" not in p}

    def _catalog_items(self, owner: str):
        for cat in self.store.list_records("catalog", owner=owner):
            yield cat, [i for i in cat.get("items", []) if not i.get("deleted")]

    def _entries_under(self, items: list[dict], folder: str | None, path: tuple[str, ...] = ()):
        by_parent: dict = {}
        for i in items:
            by_parent.setdefault(i.get("parent"), []).append(i)
        out = []

        def walk(parent, p):
            for i in sorted(by_parent.get(parent, []), key=lambda i: (i["kind"], i.get("name", ""), i["eid"])):
                if i["kind"] == "folder":
                    walk(i["eid"], p + (i["name"],))
                else:
                    out.append((i, p))

        walk(folder, path)
        return out

    def roots(self, owner: str, selector: dict) -> list[Root]:
        """The lineages (and published versions of them) that a selector of ``owner`` reaches.  Only lineages ``owner`` authored,
        and only their published, un-withdrawn versions, are reachable; ``kinds_of`` reaches dependencies of those."""
        if "lineage" in selector:
            lid = selector["lineage"]
            info = self.store.lineage(lid)
            return [Root(lid, None)] if info and info["author"] == owner else []
        if "folder" in selector or "catalog" in selector:
            out = []
            for cat, items in self._catalog_items(owner):
                if "catalog" in selector:
                    if cat["id"] != selector["catalog"]:
                        continue
                    start = None
                else:
                    f = next((i for i in items if i["eid"] == selector["folder"] and i["kind"] == "folder"), None)
                    if f is None:
                        continue
                    start = f["eid"]
                for entry, path in self._entries_under(items, start):
                    t = entry["target"]
                    info = self.store.lineage(t["lid"])
                    if info and info["author"] == owner:
                        out.append(Root(t["lid"], {t["vid"]} if t.get("vid") else None, path))
            return out
        if "kinds_of" in selector:
            wanted = set(selector["types"])
            out: dict[str, Root] = {}
            for r in self.roots(owner, selector["kinds_of"]):
                vids = r.vids if r.vids is not None else self._published(owner, r.lid)
                for v in sorted(self.closure(vids & self._published(owner, r.lid))):
                    lid = self.store.lineage_of(v)
                    if self.store.lineage(lid)["type"] in wanted:
                        out.setdefault(lid, Root(lid, set(), r.path)).vids.add(v)
            return list(out.values())
        raise SharingError(f"unknown selector {selector!r}")

    def _grant_versions(self, grant: dict) -> set[str]:
        """The versions a grant names directly (before dependency closure)."""
        owner = grant["owner"]
        out: set[str] = set()
        for r in self.roots(owner, grant["selector"]):
            if "kinds_of" in grant["selector"]:
                out |= r.vids or set()
            else:
                pub = self._published(owner, r.lid)
                out |= (pub if r.vids is None else pub & r.vids)
        return out

    def _active_grants(self, uid: str) -> list[dict]:
        return [g for g in self.store.list_records("share_grant")
                if "revoked" not in g and g["owner"] != uid and g["grantee"] in (uid, "*")]

    def visible(self, uid: str) -> Visible:
        v = Visible()
        for g in self._active_grants(uid):
            v.roots |= self._grant_versions(g)
        v.versions = self.closure(v.roots)
        v.own = self.holdings(uid)
        return v

    def can_read(self, uid: str, vid: str) -> bool:
        return vid in self.visible(uid).all()

    def read(self, uid: str, vid: str) -> dict:
        if not self.can_read(uid, vid):
            raise AccessDenied(f"{uid} may not read {vid}")
        return self.store.get_version(vid)

    def bundle(self, uid: str, vids) -> list[dict]:
        """The lines (blobs, then versions) a user needs to hold ``vids`` and everything they depend on.  Every version must be visible."""
        vis = self.visible(uid).all()
        need = self.closure(vids)
        denied = [v for v in vids if v not in vis]
        if denied:
            raise AccessDenied(f"{uid} may not read {denied[0]}")
        if any(v not in vis for v in need):  # a dependency the user could not otherwise see: the closure rule makes it visible
            raise AccessDenied("a dependency is not visible")
        blobs = sorted({b for v in need for b in self.store.blobs_of(v)})
        return [self.store.get_blob(b) for b in blobs] + [self.store.get_version(v) for v in sorted(need)]

    # ---- publication and grants -------------------------------------------------------------------------------------

    def publish(self, actor: str, vids) -> list[dict]:
        """Mark versions of lineages ``actor`` authored as available to the grants that cover them."""
        out = []
        for vid in vids:
            if not self.store.has_version(vid):
                raise SharingError(f"the hub has no {vid[:19]}…; replicate first")
            if self._author(vid) != actor:
                raise AccessDenied("only the author publishes a version")
            row = {"kind": "record", "type": "publication", "owner": actor, "stamp": self.env.stamp(), "vid": vid,
                   "lid": self.store.lineage_of(vid), "at": self.env.now()}
            self.store.put_record(row)
            out.append(row)
        return out

    def withdraw(self, actor: str, vid: str) -> None:
        rows = self.store.list_relations("publication", owner=actor, vid=vid)
        if not rows:
            raise SharingError("that version is not published")
        self.store.put_record({**rows[0], "withdrawn": self.env.now(), "stamp": self.env.stamp()})

    def published(self, owner: str) -> list[str]:
        return sorted(p["vid"] for p in self.store.list_relations("publication", owner=owner) if "withdrawn" not in p)

    def grant(self, actor: str, grantee: str, selector: dict, *, follow_new: bool = False) -> dict:
        """Let ``grantee`` (a user ID, or ``"*"`` for everyone) see what ``selector`` reaches among ``actor``'s published versions."""
        if grantee != "*" and self.store.get_record(grantee) is None:
            raise SharingError("the grantee is not a user of this hub")
        if not self.roots(actor, selector):
            raise SharingError("the selector reaches nothing of yours")
        g = {"kind": "record", "type": "share_grant", "id": self.env.uuid(), "owner": actor, "created": self.env.now(),
             "stamp": self.env.stamp(), "grantee": grantee, "selector": selector}
        if follow_new:
            g["follow_new"] = True
        self.store.put_record(g)
        return g

    def revoke(self, actor: str, grant_id: str) -> None:
        g = self.store.get_record(grant_id)
        if g is None or g["owner"] != actor:
            raise AccessDenied("not your grant")
        self.store.put_record({**g, "revoked": self.env.now(), "stamp": self.env.stamp()})

    def grants(self, owner: str | None = None) -> list[dict]:
        return self.store.list_records("share_grant", owner=owner)

    def _publish_followed(self, owner: str, before: dict[str, set[str]]) -> int:
        """Grants with ``follow_new`` publish new versions of the lineages they cover (identity Q3's per-grant toggle)."""
        n = 0
        for g in self.store.list_records("share_grant", owner=owner):
            if "revoked" in g or not g.get("follow_new"):
                continue
            for r in self.roots(owner, g["selector"]):
                if r.vids is not None or "kinds_of" in g["selector"]:
                    continue
                for v in self.store.versions(r.lid):
                    if v not in before.get(r.lid, set()) and v not in self._published(owner, r.lid):
                        self.publish(owner, [v])
                        n += 1
        return n

    # ---- what a user sees --------------------------------------------------------------------------------------------

    def listing(self, uid: str) -> list[dict]:
        """What is shared with ``uid``, by lineage: ``{owner, handle, lid, type, name, versions, latest}`` (versions newest last)."""
        vis = self.visible(uid)
        by_lid: dict[str, list[str]] = {}
        for v in sorted(vis.roots):
            by_lid.setdefault(self.store.lineage_of(v), []).append(v)
        out = []
        for lid, vids in sorted(by_lid.items()):
            info = self.store.lineage(lid)
            vids = self._topological(vids)
            out.append({"owner": info["author"], "handle": self.handle_of(info["author"]), "lid": lid, "type": info["type"],
                        "name": self.store.get_version(vids[-1])["body"].get("name"), "versions": vids, "latest": vids[-1]})
        return out

    def _topological(self, vids: list[str]) -> list[str]:
        have = set(vids)

        def depth(v):
            return len([a for a in self._ancestors(v) if a in have])

        return sorted(vids, key=lambda v: (depth(v), v))

    def _ancestors(self, vid: str) -> set[str]:
        out, todo = set(), [vid]
        while todo:
            line = self.store.get_version(todo.pop())
            for p in (line["body"].get("prev", []) if line else []):
                if p not in out:
                    out.add(p)
                    todo.append(p)
        return out

    def newer_than(self, uid: str, vid: str) -> list[str]:
        """Versions visible to ``uid`` that descend from ``vid`` (what an adopter of ``vid`` could move to), oldest first."""
        vis = self.visible(uid).all()
        out, todo = [], [vid]
        while todo:
            for c in self.store.successors(todo.pop()):
                if c not in out:
                    out.append(c)
                    todo.append(c)
        return self._topological([v for v in out if v in vis])

    # ---- advisories ---------------------------------------------------------------------------------------------------

    def advise(self, actor: str, vid: str, advice: str, reason: str, by: str | None = None) -> dict:
        if self._author(vid) != actor:
            raise AccessDenied("only the author advises about a version")
        rec = {"kind": "record", "type": "advisory", "id": self.env.uuid(), "owner": actor, "created": self.env.now(),
               "stamp": self.env.stamp(), "target": vid, "advice": advice, "reason": reason}
        if by:
            rec["by"] = by
        self.store.put_record(rec)
        return rec

    def advisories(self, uid: str, vids) -> list[dict]:
        """Advisories about ``vids`` (those ``uid`` holds or may see)."""
        ok = self.visible(uid).all()
        return [a for a in self.store.list_records("advisory") if a["target"] in set(vids) and a["target"] in ok]


class SharingError(ValueError):
    """A sharing operation that makes no sense (nothing to share, version not published, ...)."""


# ---- the receiving user's side ---------------------------------------------------------------------------------------------


@dataclass
class AdoptReport:
    lineages: list[str] = field(default_factory=list)  # the lineages adopted as catalog entries
    versions: int = 0  # versions copied into the library (entries and their dependencies)
    entries: list[str] = field(default_factory=list)  # catalog item IDs created
    aliases: dict[str, str] = field(default_factory=dict)  # lineage -> slug bound in my namespace
    mapped: int = 0  # reconciliation rows written for the new ingredients and equipment


def shared_with_me(lib: Library, hub: Hub) -> list[dict]:
    """:meth:`Hub.listing` with what I already hold marked: ``adopted`` (the latest is in my library) and the version I pin."""
    out = []
    for item in hub.listing(lib.uid):
        pins = [e["target"].get("vid") for e in lib.entries(item["lid"])]
        out.append({**item, "adopted": item["latest"] in pins, "pinned": [p for p in pins if p]})
    return out


def adopt(lib: Library, hub: Hub, selector: dict, *, catalog: str = "Mine", folder: str = "", follow: bool = False,
          entries: bool = True) -> AdoptReport:
    """Copy shared items into my library and pin them in a catalog.

    ``selector`` is a grant selector (``{"lineage": lid}``, ``{"folder": eid}``, ``{"catalog": id}``, ``{"kinds_of": ..., "types":
    [...]}``), reaching only what is visible to me.  Folder and catalog selectors recreate the folders they were filed under,
    below ``folder`` (a path in my catalog).  Dependencies are copied too (they must be), but only the items the selector named get a
    catalog entry.  Each adopted lineage gets a slug alias in my namespace (suffixed if the name is taken).  Nothing is taken back
    if the share is revoked later.
    """
    owner = _owner_of(hub, selector)
    vis = hub.visible(lib.uid)
    report = AdoptReport()
    chosen: list[tuple[str, str, tuple[str, ...]]] = []  # (lid, vid, path)
    for r in hub.roots(owner, selector):
        candidates = hub._published(owner, r.lid) if r.vids is None else r.vids
        pool = candidates & vis.all()
        if not pool:
            continue
        if "kinds_of" in selector:
            chosen += [(r.lid, v, r.path) for v in sorted(pool)]
            continue
        heads = [v for v in pool if not any(c in pool for c in hub.store.successors(v))]
        chosen.append((r.lid, max(heads, key=lambda v: (len(hub._ancestors(v)), v)), r.path))
    if not chosen:
        raise LibraryError("nothing visible to adopt")
    vids = [v for _l, v, _p in chosen]
    new_before = {v for v in hub.closure(vids) if not lib.store.has_version(v)}
    lib.store.import_lines(hub.bundle(lib.uid, vids))
    report.versions = len(new_before)
    for v in sorted(hub.closure(vids)):  # slug aliases for everything copied, so text and pickers can name it
        _alias(lib, hub, lib.store.lineage_of(v), report)
    for lid, vid, path in chosen:
        if not entries:
            continue
        existing = [e for e in lib.entries(lid) if e["target"].get("vid") == vid]
        if existing:
            continue
        where = "/".join(p for p in (folder, *path) if p)
        eid = lib.add_entry({"lid": lid, "vid": vid}, lib.folder(where, catalog=catalog) if where else None, follow=follow, catalog=catalog)
        report.entries.append(eid)
        if lid not in report.lineages:
            report.lineages.append(lid)
    if lib.auto_reconcile:
        report.mapped = len(lib.reconcile())
    return report


def _owner_of(hub: Hub, selector: dict) -> str:
    if "lineage" in selector:
        info = hub.store.lineage(selector["lineage"])
        if info is None:
            raise LibraryError("unknown lineage")
        return info["author"]
    if "kinds_of" in selector:
        return _owner_of(hub, selector["kinds_of"])
    key = selector.get("folder") or selector.get("catalog")
    for cat in hub.store.list_records("catalog"):
        if cat["id"] == key or any(i["eid"] == key for i in cat.get("items", [])):
            return cat["owner"]
    raise LibraryError("unknown folder or catalog")


def _alias(lib: Library, hub: Hub, lid: str, report: AdoptReport) -> None:
    info = lib.store.lineage(lid)
    if info is None or lib.slug_of(lid) is not None:
        return
    owner_slugs = [r["name"] for r in hub.store.list_relations("slug", namespace=info["author"], lid=lid)]
    base = owner_slugs[0].split(":", 1)[1] if owner_slugs else (lib.name_of(lid) or "item")
    name = lib.unique_slug(info["type"], base)
    lib.bind_slug(name, lid)
    report.aliases[lid] = name


def updates(lib: Library, hub: Hub, *, only_followed: bool = True) -> list[dict]:
    """For each adopted (pinned) catalog entry: newer versions I can see.  ``{"catalog", "eid", "lid", "pinned", "newer", "latest"}``."""
    out = []
    for cat in lib.catalogs():
        for i in cat.get("items", []):
            t = i.get("target")
            if i.get("deleted") or i["kind"] != "entry" or not t or not t.get("vid"):
                continue
            if only_followed and not i.get("follow"):
                continue
            if lib.store.lineage(t["lid"])["author"] == lib.uid:
                continue
            newer = hub.newer_than(lib.uid, t["vid"])
            if newer:
                out.append({"catalog": cat["name"], "eid": i["eid"], "lid": t["lid"], "pinned": t["vid"], "newer": newer,
                            "latest": newer[-1]})
    return out


def accept_update(lib: Library, hub: Hub, eid: str, vid: str | None = None, *, catalog: str = "Mine") -> str:
    """Move an adopted entry to a newer version (default the latest I can see), copying it and what it needs."""
    entry = next((i for i in lib.catalog(catalog).get("items", []) if i["eid"] == eid and not i.get("deleted")), None)
    if entry is None or not entry.get("target", {}).get("vid"):
        raise LibraryError("not an adopted entry")
    cands = hub.newer_than(lib.uid, entry["target"]["vid"])
    target = vid or (cands[-1] if cands else None)
    if target is None or target not in cands:
        raise LibraryError("no such newer version")
    lib.store.import_lines(hub.bundle(lib.uid, [target]))
    report = AdoptReport()
    for v in hub.closure([target]):
        _alias(lib, hub, lib.store.lineage_of(v), report)
    lib.repin(eid, target, catalog=catalog)
    if lib.auto_reconcile:
        lib.reconcile()
    return target


def pull_advisories(lib: Library, hub: Hub) -> list[dict]:
    """Copy advisories about versions I hold into my library, where :meth:`Library.advisories` finds them."""
    held = {l["id"] for l in lib.store.export_lines() if l["kind"] == "version"}
    got = hub.advisories(lib.uid, held)
    for a in got:
        lib.store.put_record(a)
    return got



# ---- sharing without a hub: a file of lines -------------------------------------------------------------------------------


def export_bundle(lib: Library, vids) -> list[dict]:
    """The versions, their dependency closure and their media as lines (blobs first), for another user to import."""
    need: set[str] = set()
    todo = list(vids)
    while todo:
        v = todo.pop()
        if v in need:
            continue
        if not lib.store.has_version(v):
            raise LibraryError(f"this library does not hold {v[:19]}…")
        need.add(v)
        todo.extend(dep for _role, dep in lib.store.dependencies(v))
    blobs = sorted({b for v in need for b in lib.store.blobs_of(v)})
    return [lib.store.get_blob(b) for b in blobs] + [lib.store.get_version(v) for v in sorted(need)]


def import_bundle(lib: Library, lines, *, catalog: str = "Mine", folder: str = "", follow: bool = False) -> AdoptReport:
    """Take a file of lines made by :func:`export_bundle` (validated, as always, by the store) and adopt its top-level versions:
    those no other version in the file depends on get a pinned catalog entry; everything gets a slug alias."""
    lines = list(lines)
    versions = [l for l in lines if l.get("kind") == "version"]
    if not versions:
        raise LibraryError("the file has no versions")
    new = [l["id"] for l in versions if not lib.store.has_version(l["id"])]
    lib.store.import_lines(lines)
    in_bundle = {l["id"] for l in versions}
    depended = {dep for v in in_bundle for _r, dep in lib.store.dependencies(v)}
    report = AdoptReport(versions=len(new))
    for v in sorted(in_bundle):
        _alias_local(lib, lib.store.lineage_of(v), report)
    for v in sorted(in_bundle - depended):
        lid = lib.store.lineage_of(v)
        if not [e for e in lib.entries(lid) if e["target"].get("vid") == v] and lib.store.lineage(lid)["author"] != lib.uid:
            report.entries.append(lib.add_entry({"lid": lid, "vid": v}, lib.folder(folder, catalog=catalog) if folder else None,
                                                follow=follow, catalog=catalog))
            report.lineages.append(lid)
    if lib.auto_reconcile:
        report.mapped = len(lib.reconcile())
    return report


def _alias_local(lib: Library, lid: str, report: AdoptReport) -> None:
    info = lib.store.lineage(lid)
    if info is None or lib.slug_of(lid) is not None:
        return
    name = lib.unique_slug(info["type"], lib.name_of(lid) or "item")
    lib.bind_slug(name, lid)
    report.aliases[lid] = name
