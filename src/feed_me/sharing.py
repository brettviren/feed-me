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

from . import contacts, kitchens, reconcile
from .auth import Auth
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
    """The shared backend's store and its rules.  ``actor`` and ``uid`` arguments are any ``uid`` of the account acting (the protocol
    layer supplies the authenticated account, docs/design/id-auth.md 10.1); an account's other uids are looked up, so a person who
    first used two standalone PWAs is one author here (id-auth 6.3)."""

    def __init__(self, store: Store, env: Env, auth: Auth | None = None):
        self.store, self.env = store, env
        self._auth = auth

    @property
    def auth(self) -> Auth:
        if self._auth is None:
            self._auth = Auth.for_store(self.store, self.env)
        return self._auth

    def uids(self, actor: str) -> frozenset:
        """Every uid of the account ``actor`` belongs to (just ``actor`` when it never enrolled)."""
        return self.auth.uids_of(actor)

    # ---- accounts and ownership -----------------------------------------------------------------------------------

    def handle_of(self, uid: str) -> str | None:
        rec = self.store.get_record(uid)
        return rec["handle"] if rec and rec["type"] == "user" else None

    def uid_of(self, handle: str) -> str | None:
        acct = self.auth.by_handle(handle)
        if acct is not None:
            return acct["uid"]
        return next((r["id"] for r in self.store.list_records("user") if r["handle"] == handle), None)

    def _author(self, vid: str) -> str | None:
        lid = self.store.lineage_of(vid)
        return self.store.lineage(lid)["author"] if lid else None

    # ---- replication: a user's own copies ---------------------------------------------------------------------------

    def replicate(self, lib: Library, actor: str | None = None) -> dict:
        """Copy everything of a user's library to the hub, visible only to them.  Returns a report.

        ``actor`` is the authenticated account (default: the library's own uid).  Drafts follow identity 5.7: if the hub's copy changed
        since this library last saw it and differs, the later stamp wins and the other is kept as a new lineage (a *conflict copy*).
        A draft of an older generation never replaces a newer one.  Records replace the hub's copy unless the hub's is newer, except
        the ones other people write too: kitchens and the lists and sessions bound to them are merged item by item under their access
        rules (docs/design/kitchens.md 7), and contacts take only the edits a device may make.  Grants, publications and advisories are
        made through the hub's own operations and are refused here, as are equivalences for a scope that is not the account's own.
        """
        actor = actor or lib.uid
        uids = self.uids(actor)
        if lib.uid not in uids:
            raise AccessDenied("this library's user is not the account")
        report = {"versions": 0, "blobs": 0, "drafts": 0, "records": 0, "conflicts": [], "rejected": [], "published": 0}
        before = {l["lid"]: set(self.store.versions(l["lid"])) for u in uids for l in self.store.lineages(author=u)}
        for line in lib.store.export_lines():
            kind = line["kind"]
            try:
                if kind == "blob":
                    report["blobs"] += self.store.put_blob(line)
                elif kind == "version":
                    report["versions"] += self.store.put_version(line)
                elif kind == "draft":
                    if line["body"]["author"] in uids:
                        self._replicate_draft(lib, line, report)
                elif kind == "record":
                    self._replicate_line(uids, line, report)
            except StoreError as e:
                report["rejected"].append({"kind": kind, "id": line.get("id") or line.get("lid"), "why": str(e)})
        report["published"] = self._publish_followed(actor, before)
        return report

    def accept(self, actor: str, line: dict, base: str | None = None) -> dict:
        """Take one line a device pushed (docs/design/protocol.md 6.3), on its own merits.  Returns
        ``{"kind", "id", "applied", "refused": [{"reason", "detail"}], "conflict": {...} | None, "wanted": [bid, ...]}``; it never raises for a
        line it will not take, because one refused recipe must not stop the others.

        ``base`` is, for a draft, the stamp of the hub's copy the device last saw.  A version of a lineage the hub has never seen is taken
        only from its author, so nobody can make a lineage that looks like someone else's (what holdings count as a person's own).
        """
        uids = self.uids(actor)
        kind = line.get("kind")
        out: dict = {"kind": kind, "id": line.get("id") or line.get("lid") or line.get("bid"), "applied": False, "refused": [], "conflict": None, "wanted": []}

        def refuse(reason: str, detail: str):
            out["refused"].append({"reason": reason, "detail": detail})
            return out

        try:
            if kind == "blob":
                out["applied"] = bool(self.store.put_blob(line))
            elif kind == "version":
                body = line.get("body") or {}
                if self.store.lineage(body.get("lid")) is None and body.get("author") not in uids:
                    return refuse("not-author", "a new lineage is taken only from its author")
                out["applied"] = bool(self.store.put_version(line))
                out["wanted"] = [b for b in self.store.blobs_of(line["id"]) if self.store.get_blob(b) is None]
            elif kind == "draft":
                return self._accept_draft(uids, line, base, out)
            elif kind == "record":
                return self._accept_record(uids, line, out)
            else:
                return refuse("unknown-kind", f"a line of kind {kind!r}")
        except StoreError as e:
            msg = str(e)
            return refuse("id-mismatch" if "hash" in msg or "ID" in msg and "match" in msg else "invalid", msg)
        return out

    def _accept_draft(self, uids, line: dict, base: str | None, out: dict) -> dict:
        body = line.get("body") or {}
        if body.get("author") not in uids:
            out["refused"].append({"reason": "not-author", "detail": "a draft is kept for its author only"})
            return out
        have = self.store.get_draft(line["lid"])
        if have is not None and have["body"] != body:
            if have["body"]["schema"] > body["schema"]:
                out["refused"].append({"reason": "generation-older", "detail": "the hub has this draft at a newer generation"})
                return out
            if base != have.get("stamp"):  # the hub's copy moved since this device last saw it: a concurrent edit
                loser, winner = sorted((have, line), key=lambda l: l.get("stamp", ""))
                copy_lid = self._conflict_copy(loser)
                out["conflict"] = {"lid": line["lid"], "copy": copy_lid, "kept": "this device" if winner is line else "hub"}
                if winner is have:
                    return out
                line = winner
        if have is not None and have["body"] == body and have.get("stamp") == line.get("stamp"):
            return out  # unchanged
        self.store.put_draft(line)
        out["applied"] = True
        return out

    def _accept_record(self, uids, line: dict, out: dict) -> dict:
        t, owned = line.get("type"), line.get("owner") in uids

        def refuse(reason: str, detail: str) -> dict:
            out["refused"].append({"reason": reason, "detail": detail})
            return out

        if t in kitchens.COLLABORATIVE:
            rep = kitchens.merge(self.store, self.env, uids, line)
            out["applied"] = rep.stored
            out["refused"] += [{"reason": "access-ended" if "ended" in (r.get("why") or "") else "not-allowed", "detail": r.get("why", ""),
                                **({"item": r["eid"]} if r.get("eid") else {})} for r in rep.rejected]
        elif not owned:
            return refuse("not-yours", "a record is taken only from its owner")
        elif t in ("share_grant", "publication", "advisory"):
            return refuse("made-through-hub", f"a {t} is made through its own message, not copied")
        elif t == "contact":
            edited = contacts.accept_edit(self.store, line)
            if edited is None:
                return refuse("not-allowed", "a contact is formed by an invitation or a scan, and a device edits only its own notes about one")
            self.store.put_record(edited)
            out["applied"] = True
        elif t == "equiv" and line["scope"] not in uids:
            return refuse("not-allowed", "a kitchen's equivalences are written through the kitchen")
        elif t == "user" and not self._handle_free(line["id"], line["handle"]):
            return refuse("handle-taken", "that handle belongs to another account")
        else:
            key = line.get("id")
            if key is not None:
                have = self.store.get_record(key)
            else:  # a slug or an equivalence: keyed by its columns
                cols = {"equiv": ("scope", "member"), "slug": ("namespace", "name")}.get(t)
                have = self.store.get_relation(t, *(line[c] for c in cols)) if cols else None
            if have is not None and have["stamp"] >= line["stamp"]:
                return out  # what the hub already has, or newer: nothing to do, and nothing written to the change log
            out["applied"] = self._replicate_record(line)
        return out

    def _replicate_line(self, uids, line: dict, report: dict) -> None:
        t, owned = line["type"], line.get("owner") in uids
        who = {"kind": t, "id": line.get("id")}
        if t in kitchens.COLLABORATIVE:
            rep = kitchens.merge(self.store, self.env, uids, line)
            report["records"] += rep.stored
            report["rejected"] += [{**who, **r} for r in rep.rejected]
        elif not owned:
            return
        elif t in ("share_grant", "publication", "advisory"):
            report["rejected"].append({**who, "why": f"a {t} is made through the hub, not copied from a library"})
        elif t == "contact":
            edited = contacts.accept_edit(self.store, line)
            if edited is None:
                report["rejected"].append({**who, "why": "a contact is formed by an invitation or a scan, and a device edits only its own notes about one"})
            else:
                self.store.put_record(edited)
                report["records"] += 1
        elif t == "equiv" and line["scope"] not in uids:
            report["rejected"].append({**who, "why": "a kitchen's equivalences are written through the kitchen"})
        elif t == "user" and not self._handle_free(line["id"], line["handle"]):
            report["rejected"].append({**who, "why": "that handle belongs to another account"})
        elif self._replicate_record(line):
            report["records"] += 1

    def _need(self, actor: str, capability: str) -> None:
        if not self.auth.can(actor, capability):
            raise AccessDenied(f"this account may not use {capability}")

    def _handle_free(self, uid: str, handle: str) -> bool:
        acct = self.auth.by_handle(handle)
        return acct is None or uid in acct["uids"]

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

    def restore(self, uid: str, kitchen_ids=None) -> list[dict]:
        """Everything a new device of ``uid`` needs: their versions and what they hold, blobs, drafts, their own records and, for each
        kitchen they are an active member of (or just ``kitchen_ids``), that kitchen's records (docs/design/kitchens.md 11)."""
        uids = self.uids(uid)
        kids = [k["id"] for k in kitchens.kitchens_of(self.store, uids, self.env.now())]
        if kitchen_ids is not None:
            kids = [k for k in kids if k in set(kitchen_ids)]
        held = self.holdings(uid) | self._kitchen_versions(uids, kids)
        lines: list[dict] = []
        blobs: set[str] = set()
        for vid in sorted(held):
            lines.append(self.store.get_version(vid))
            blobs.update(self.store.blobs_of(vid))
        lines = [self.store.get_blob(b) for b in sorted(blobs)] + lines
        for u in sorted(uids):
            for li in self.store.lineages(author=u):
                d = self.store.get_draft(li["lid"])
                if d is not None:
                    lines.append(d)
        seen = set()
        for u in sorted(uids):
            for r in self.store.list_records(owner=u):
                if r["type"] != "share_grant" and r["id"] not in seen:
                    seen.add(r["id"])
                    lines.append(r)
            for t in ("slug", "equiv"):
                lines += self.store.list_relations(t, owner=u)
        for kid in kids:
            for r in self._kitchen_records(uids, kid):
                if r["id"] not in seen:
                    seen.add(r["id"])
                    lines.append(r)
            lines += self.store.list_relations("equiv", scope=kid)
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
        uids = self.uids(uid)
        own = [v for u in uids for li in self.store.lineages(author=u) for v in self.store.versions(li["lid"])]
        pins = [i["target"]["vid"] for u in uids for cat in self.store.list_records("catalog", owner=u)
                for i in cat.get("items", []) if i["kind"] == "entry" and not i.get("deleted") and i["target"].get("vid")]
        return self.closure(own + pins)

    def _published(self, owner: str, lid: str) -> set[str]:
        return {p["vid"] for u in self.uids(owner) for p in self.store.list_relations("publication", owner=u, lid=lid) if "withdrawn" not in p}

    def _catalog_items(self, owner: str):
        for u in sorted(self.uids(owner)):
            for cat in self.store.list_records("catalog", owner=u):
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
        mine = self.uids(owner)
        if "lineage" in selector:
            lid = selector["lineage"]
            info = self.store.lineage(lid)
            return [Root(lid, None)] if info and info["author"] in mine else []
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
                    if info and info["author"] in mine:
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
        """Grants that take effect for ``uid``: accepted, not revoked, made by someone else (docs/design/id-auth.md 7.5)."""
        uids = self.uids(uid)
        return [g for g in self.store.list_records("share_grant")
                if "revoked" not in g and "accepted" in g and g["owner"] not in uids and (g["grantee"] in uids or g["grantee"] == "*")]

    def visible(self, uid: str) -> Visible:
        v = Visible()
        for g in self._active_grants(uid):
            v.roots |= self._grant_versions(g)
        v.versions = self.closure(v.roots) | self._kitchen_versions(self.uids(uid))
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
        actor = self.auth.primary_of(actor)
        for vid in vids:
            if not self.store.has_version(vid):
                raise SharingError(f"the hub has no {vid[:19]}…; replicate first")
            if self._author(vid) not in self.uids(actor):
                raise AccessDenied("only the author publishes a version")
            self._need(actor, "publish")
            row = {"kind": "record", "type": "publication", "owner": self.auth.primary_of(actor), "stamp": self.env.stamp(), "vid": vid,
                   "lid": self.store.lineage_of(vid), "at": self.env.now()}
            self.store.put_record(row)
            out.append(row)
        return out

    def withdraw(self, actor: str, vid: str) -> None:
        rows = [r for u in self.uids(actor) for r in self.store.list_relations("publication", owner=u, vid=vid)]
        if not rows:
            raise SharingError("that version is not published")
        self.store.put_record({**rows[0], "withdrawn": self.env.now(), "stamp": self.env.stamp()})

    def published(self, owner: str) -> list[str]:
        return sorted(p["vid"] for u in self.uids(owner) for p in self.store.list_relations("publication", owner=u) if "withdrawn" not in p)

    def grant(self, actor: str, grantee: str, selector: dict, *, follow_new: bool = False, accepted: bool = False) -> dict:
        """Offer ``grantee`` a view of what ``selector`` reaches among ``actor``'s published versions.

        ``grantee`` is a *contact* of ``actor`` (docs/design/id-auth.md 7.2) or ``"*"`` for every account.  The grant is **offered**: it
        takes effect when the grantee accepts (:meth:`accept_grant`), unless it is public, the grantee marked ``actor`` trusted, or
        ``accepted`` says the grantee already agreed (redeeming the invitation that asked for it).
        """
        actor = self.auth.primary_of(actor)
        if grantee == "*":
            self._need(actor, "public_share")
        else:
            if self.store.get_record(grantee) is None:
                raise SharingError("the grantee is not a user of this hub")
            grantee = self.auth.primary_of(grantee)
            if grantee in self.uids(actor):
                raise SharingError("a share goes to someone else")
            if not contacts.are_contacts(self.store, actor, grantee):
                raise SharingError("a share goes to a contact (form one with an introduction code or a scan)")
        if not self.roots(actor, selector):
            raise SharingError("the selector reaches nothing of yours")
        g = {"kind": "record", "type": "share_grant", "id": self.env.uuid(), "owner": actor, "created": self.env.now(),
             "stamp": self.env.stamp(), "grantee": grantee, "selector": selector}
        if follow_new:
            g["follow_new"] = True
        if accepted or grantee == "*" or contacts.is_trusted(self.store, grantee, actor):
            g["accepted"] = self.env.now()
        self.store.put_record(g)
        if "accepted" not in g:
            self.auth.notify(grantee, "grant-offered", subject=g["id"], by=actor)
        return g

    def offers(self, uid: str) -> list[dict]:
        """Grants offered to ``uid`` that wait for their answer."""
        uids = self.uids(uid)
        return [g for g in self.store.list_records("share_grant") if g["grantee"] in uids and "accepted" not in g and "revoked" not in g]

    def accept_grant(self, actor: str, grant_id: str) -> dict:
        g = self._offer(actor, grant_id)
        g = {**g, "accepted": self.env.now(), "stamp": self.env.stamp()}
        self.store.put_record(g)
        self.auth.notify(g["owner"], "grant-accepted", subject=g["id"], by=self.auth.primary_of(actor))
        return g

    def decline_grant(self, actor: str, grant_id: str) -> None:
        """The grantee turns an offer down.  It is recorded as revoked, so it never takes effect."""
        g = self._offer(actor, grant_id)
        self.store.put_record({**g, "revoked": self.env.now(), "stamp": self.env.stamp()})

    def _offer(self, actor: str, grant_id: str) -> dict:
        g = self.store.get_record(grant_id)
        if g is None or g["type"] != "share_grant" or g["grantee"] not in self.uids(actor) or "revoked" in g:
            raise AccessDenied("not an offer to you")
        if "accepted" in g:
            raise SharingError("already accepted")
        return g

    def revoke(self, actor: str, grant_id: str) -> None:
        g = self.store.get_record(grant_id)
        if g is None or g["owner"] not in self.uids(actor):
            raise AccessDenied("not your grant")
        self.store.put_record({**g, "revoked": self.env.now(), "stamp": self.env.stamp()})
        if g["grantee"] != "*":
            self.auth.notify(g["grantee"], "grant-revoked", subject=g["id"], by=g["owner"])

    def grants(self, owner: str | None = None) -> list[dict]:
        if owner is None:
            return self.store.list_records("share_grant")
        return [g for u in sorted(self.uids(owner)) for g in self.store.list_records("share_grant", owner=u)]

    def _publish_followed(self, owner: str, before: dict[str, set[str]]) -> int:
        """Grants with ``follow_new`` publish new versions of the lineages they cover (identity Q3's per-grant toggle)."""
        n = 0
        for g in self.grants(owner):
            if "revoked" in g or "accepted" not in g or not g.get("follow_new"):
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

    # ---- kitchens (docs/design/kitchens.md) ---------------------------------------------------------------------------------

    def kitchens(self, actor: str) -> list[dict]:
        """The kitchens ``actor``'s account is an active member of."""
        return kitchens.kitchens_of(self.store, self.uids(actor), self.env.now())

    def create_kitchen(self, actor: str, name: str, *, cooks: int | None = None) -> dict:
        return kitchens.create(self.store, self.env, self.auth.primary_of(actor), name, cooks=cooks)

    def _member_kitchen(self, actor: str, kid: str) -> tuple[frozenset, dict, str]:
        uids = self.uids(actor)
        k = kitchens.kitchen(self.store, kid)
        role = kitchens.role_of(k, uids, self.env.now()) if k else None
        if role is None:
            raise AccessDenied("not a member of that kitchen")
        return uids, k, role

    def kitchen_members(self, actor: str, kid: str) -> list[dict]:
        """Who is in the kitchen: ``{uid, handle, display_name, role, until}``.  Any active member may ask."""
        _uids, k, _role = self._member_kitchen(actor, kid)
        out = []
        for m in kitchens.members(k, self.env.now()):
            u = self.store.get_record(m["uid"]) or {}
            out.append({"uid": m["uid"], "handle": u.get("handle"), "display_name": u.get("display_name"), "role": m["role"],
                        "until": m.get("until")})
        return out

    def _kitchen_records(self, uids, kid: str) -> list[dict]:
        now = self.env.now()
        k = kitchens.kitchen(self.store, kid)
        if k is None:
            return []
        return [k] + [r for r in kitchens.bound_records(self.store, kid) if kitchens.may_read(self.store, uids, r, now)]

    def _kitchen_versions(self, uids, kids=None) -> set[str]:
        """What membership lets an account read beyond its own and what is shared with it: the versions its kitchens pin, and the recipe
        of a session it takes part in while that session is planned or running (kitchens.md 4, 7.3), with their dependencies."""
        now = self.env.now()
        out: set[str] = set()
        for k in kitchens.kitchens_of(self.store, uids, now):
            if kids is None or k["id"] in kids:
                out |= kitchens.pinned_versions(k)
                for s in self.store.list_records("session"):
                    if s.get("kitchen") == k["id"] and s["state"] in ("planned", "active") and kitchens.may_read(self.store, uids, s, now):
                        if s["of"].get("vid"):
                            out.add(s["of"]["vid"])
        return self.closure(out)

    def kitchen_lines(self, actor: str, kid: str) -> list[dict]:
        """One kitchen's subscription: what a device needs to hold it (blobs, versions, then the records and the kitchen's equivalences)."""
        uids, _k, _role = self._member_kitchen(actor, kid)
        vids = self._kitchen_versions(uids, [kid])
        blobs = sorted({b for v in vids for b in self.store.blobs_of(v)})
        return ([self.store.get_blob(b) for b in blobs] + [self.store.get_version(v) for v in sorted(vids)]
                + self._kitchen_records(uids, kid) + self.store.list_relations("equiv", scope=kid))

    def merge_records(self, actor: str, lines) -> list[dict]:
        """Write collaborative records (kitchens, lists, sessions) item by item under their access rules; one report per record."""
        uids = self.uids(actor)
        out = []
        for line in lines:
            rep = kitchens.merge(self.store, self.env, uids, line)
            out.append({"id": line.get("id"), "created": rep.created, "applied": rep.applied, "rejected": rep.rejected})
        return out

    def set_member(self, actor: str, kid: str, uid: str, **changes) -> dict:
        """An owner changes a member's role or end date.  Adding people is by invitation (:meth:`Auth.create_invite`)."""
        return kitchens.set_member(self.store, self.env, self.uids(actor), kid, uid, **changes)

    def remove_member(self, actor: str, kid: str, uid: str) -> None:
        """An owner removes a member, or a member leaves.  The one removed is told."""
        kitchens.remove_member(self.store, self.env, self.uids(actor), kid, uid)
        self.auth.notify(uid, "access-ended", subject=kid, why="removed" if uid not in self.uids(actor) else "left")

    def end_expired(self) -> int:
        """Tell each account whose membership ended by its ``until`` date, once (the protocol layer calls this when it serves a request
        or on a timer; access itself never waits for it, because ``until`` is checked whenever access is asked for).  Returns the number told."""
        now = self.env.now()
        n = 0
        for k in self.store.list_records("kitchen"):
            for m in k.get("members", []):
                if m.get("deleted") or m.get("until") is None or m["until"] > now:
                    continue
                acct = self.auth.primary_of(m["uid"])
                done = self.auth.db.execute("SELECT 1 FROM notice WHERE account = ? AND kind = 'access-ended' AND subject = ? AND data LIKE ?",
                                            (acct, k["id"], f'%"until": "{m["until"]}"%')).fetchone()
                if not done:
                    self.auth.notify(m["uid"], "access-ended", subject=k["id"], why="expired", until=m["until"])
                    n += 1
        return n

    def kitchen_reconcile(self, actor: str, kid: str, vids=None) -> list[dict]:
        """Give the ingredient and equipment versions of a kitchen (default: what it pins) rows in the kitchen's equivalence table."""
        _uids, k, role = self._member_kitchen(actor, kid)
        if role not in ("owner", "cook"):
            raise AccessDenied("only an owner or a cook writes the kitchen's equivalences")
        vids = kitchens.pinned_versions(k) if vids is None else vids
        missing = [v for v in vids if not self.store.has_version(v)]
        if missing:
            raise SharingError(f"the hub has no {missing[0][:19]}…")
        return reconcile.reconcile_scope(self.store, self.env, kid, self.auth.primary_of(actor), vids)

    def kitchen_equate(self, actor: str, kid: str, a: str, b: str) -> None:
        """Decide that two versions are one thing in this kitchen (``b``'s class wins)."""
        _uids, _k, role = self._member_kitchen(actor, kid)
        if role not in ("owner", "cook"):
            raise AccessDenied("only an owner or a cook writes the kitchen's equivalences")
        try:
            reconcile.merge_scope(self.store, self.env, kid, self.auth.primary_of(actor), a, b)
        except ValueError as e:
            raise SharingError(str(e)) from e

    def resolve_in(self, actor: str, kid: str, vid: str) -> str:
        """The canonical version for ``vid`` in a computation bound to a kitchen: the kitchen's table first, then the actor's own."""
        self._member_kitchen(actor, kid)
        return reconcile.resolve_through(self.store, vid, [kid, *sorted(self.uids(actor))])

    # ---- advisories ---------------------------------------------------------------------------------------------------

    def advise(self, actor: str, vid: str, advice: str, reason: str, by: str | None = None) -> dict:
        if self._author(vid) not in self.uids(actor):
            raise AccessDenied("only the author advises about a version")
        rec = {"kind": "record", "type": "advisory", "id": self.env.uuid(), "owner": self.auth.primary_of(actor), "created": self.env.now(),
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
