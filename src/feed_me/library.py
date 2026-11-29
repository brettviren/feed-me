"""One user's library: their lineages, drafts, slugs, catalogs and annotations, over a :class:`feed_me.store.Store`.

This is the layer a user interface sits on.  It knows who the user is (``uid``), where new IDs, keys and times come from
(:class:`feed_me.env.Env`), and the rules of docs/design/identity.md that need more than one object: slugs bind to lineages per
namespace, only the owner appends to a lineage, drafts float and versions pin.

The heavier operations live in sibling modules and are also reachable as methods here: :mod:`feed_me.finalize`,
:mod:`feed_me.derive`, :mod:`feed_me.reconcile`, :mod:`feed_me.sharing`.
"""

from collections import defaultdict

from . import text as textfmt
from .draft import Draft
from .env import Env, slugify
from .generations import Status
from .refs import UUID
from .store import Store

ENTITY_TYPES = ("ingredient", "equipment", "recipe", "menu", "dish", "meal")


class LibraryError(ValueError):
    """An operation the library refuses (with the reason)."""


class _Resolver(textfmt.Resolver):
    """The text format's view of a library's slug namespace."""

    def __init__(self, lib: "Library"):
        self.lib = lib

    def to_ref(self, role, name):
        return self.lib.lid_for_slug(f"{role}:{name}")

    def to_slug(self, role, ref):
        lid = ref if UUID.match(ref) else self.lib.store.lineage_of(ref)
        s = self.lib.slug_of(lid) if lid else None
        return s.split(":", 1)[1] if s and s.startswith(role + ":") else None


class Library:
    def __init__(self, store: Store, uid: str, env: Env):
        self.store, self.uid, self.env = store, uid, env
        self.registry = store.registry
        self.auto_reconcile = True
        self.sync_state: dict[str, str] = {}  # draft lineage -> the stamp of the hub's copy when this device last saw it

    # ---- the user ----------------------------------------------------------------------------------------------

    def ensure_user(self, handle: str, display_name: str | None = None) -> dict:
        rec = self.store.get_record(self.uid)
        if rec is None:
            rec = {"kind": "record", "type": "user", "id": self.uid, "owner": self.uid, "created": self.env.now(),
                   "stamp": self.env.stamp(), "handle": handle}
            if display_name:
                rec["display_name"] = display_name
            self.store.put_record(rec)
        return rec

    @property
    def handle(self) -> str | None:
        rec = self.store.get_record(self.uid)
        return rec["handle"] if rec else None

    # ---- slugs ---------------------------------------------------------------------------------------------------

    def _slug_row(self, name: str, lid: str, deleted: bool = False) -> dict:
        row = {"kind": "record", "type": "slug", "owner": self.uid, "stamp": self.env.stamp(), "namespace": self.uid,
               "name": name, "lid": lid}
        if deleted:
            row["deleted"] = True
        return row

    def slugs(self) -> dict[str, str]:
        """``{"recipe:apple-pie": lid, ...}`` in this user's namespace."""
        return {r["name"]: r["lid"] for r in self.store.list_relations("slug", namespace=self.uid)}

    def lid_for_slug(self, name: str) -> str | None:
        return self.slugs().get(name)

    def slug_of(self, lid: str) -> str | None:
        """The first (alphabetical) slug bound to a lineage."""
        names = sorted(n for n, l in self.slugs().items() if l == lid)
        return names[0] if names else None

    def bind_slug(self, name: str, lid: str) -> None:
        """Bind ``type:name`` to a lineage in this namespace.  Refuses a name that is taken by another lineage."""
        info = self.store.lineage(lid)
        if info is None:
            raise LibraryError(f"unknown lineage {lid}")
        if not name.startswith(info["type"] + ":"):
            raise LibraryError(f"slug {name!r} must start with {info['type']}:")
        have = self.lid_for_slug(name)
        if have is not None and have != lid:
            raise LibraryError(f"slug {name!r} is already bound to another lineage")
        if have is None:
            self.store.put_record(self._slug_row(name, lid))

    def unbind_slug(self, name: str) -> None:
        lid = self.lid_for_slug(name)
        if lid is not None:
            self.store.put_record(self._slug_row(name, lid, deleted=True))

    def unique_slug(self, type_: str, base: str) -> str:
        """``type:base``, or ``type:base-2``... if that is taken."""
        taken = self.slugs()
        stem = slugify(base)
        name, n = f"{type_}:{stem}", 1
        while name in taken:
            n += 1
            name = f"{type_}:{stem}-{n}"
        return name

    def resolver(self) -> textfmt.Resolver:
        return _Resolver(self)

    # ---- lineages and drafts -------------------------------------------------------------------------------------

    def create(self, type_: str, name: str, *, slug: str | None = None, lid: str | None = None, **fields) -> Draft:
        """Start a new lineage with an empty draft.  ``slug`` is the name part (default: from ``name``)."""
        if type_ not in ENTITY_TYPES:
            raise LibraryError(f"unknown entity type {type_!r}")
        lid = lid or self.env.uuid()
        if self.store.lineage(lid) is not None:
            raise LibraryError(f"lineage {lid} already exists")
        d = Draft.create(type_, name, self.uid, lid, self.env.key, **fields)
        sl = f"{type_}:{slug}" if slug else self.unique_slug(type_, name)
        self.save(d)  # the lineage exists from its first stored draft
        self.bind_slug(sl, lid)
        return d

    def used_keys(self, lid: str) -> set[str]:
        """Every part key the lineage has ever used in a finalized version (identity 5.6: never reused)."""
        keys: set[str] = set()
        for line in self.store.version_lines(lid):
            body = line["body"]
            keys.update(f["pkey"] for f in body.get("foods", []))
            for s in body.get("steps", []):
                keys.add(s["pkey"])
                keys.update(a["akey"] for a in s.get("equipment", []))
            keys.update(m["mkey"] for m in body.get("members", []))
        return keys

    def _to_current(self, body: dict) -> dict:
        view = self.registry.view(body)
        if view.status is Status.NEWER:
            raise LibraryError(f"generation {view.source} is newer than this software understands (up to {self.registry.current})")
        return view.body

    def draft(self, lid: str) -> Draft | None:
        """The stored working copy of a lineage, as an editable :class:`Draft` (an older generation is brought forward)."""
        line = self.store.get_draft(lid)
        if line is None:
            return None
        return Draft(self._to_current(line["body"]), self.env.key, self.used_keys(lid), base=line.get("base"))

    def save(self, d: Draft, base: str | None = None) -> None:
        """Store a draft (replacing the previous working copy of its lineage)."""
        if d.body["author"] != self.uid:
            raise LibraryError("only the author can keep a working copy of a lineage")
        if base is not None:
            d.base = base
        line = {"kind": "draft", "lid": d.lid, "stamp": self.env.stamp(), "body": d.snapshot()}
        if d.base:
            line["base"] = d.base
        self.store.put_draft(line)

    def discard(self, lid: str) -> None:
        """Throw the working copy away.  Finalized versions stay; a lineage that never had one disappears with its slugs."""
        self.store.delete_draft(lid)
        if not self.store.versions(lid):
            for name, l in self.slugs().items():
                if l == lid:
                    self.unbind_slug(name)
            self.store.drop_empty_lineage(lid)

    def revise(self, lid: str, *, base: str | None = None) -> Draft:
        """The working copy of one of my lineages; if there is none, start one from a version (the head, or ``base``).

        A lineage with several heads needs ``base`` to say which to continue from (finalize with ``merge=True`` to join them).
        """
        self._own(lid)
        d = self.draft(lid)
        if d is not None and base is None:
            return d
        heads = self.store.heads(lid)
        if base is None:
            if len(heads) > 1:
                raise LibraryError(f"lineage {lid} has {len(heads)} heads; pass base= to choose one")
            if not heads:
                raise LibraryError(f"lineage {lid} has no version to revise")
            base = heads[0]
        if not self.store.has_version(base) or self.store.lineage_of(base) != lid:
            raise LibraryError(f"{base} is not a version of {lid}")
        body = self._to_current(self.store.get_version(base)["body"])
        body.pop("prev", None)
        d = Draft(body, self.env.key, self.used_keys(lid), base=base)
        self.save(d)
        return d

    def _own(self, lid: str) -> dict:
        info = self.store.lineage(lid)
        if info is None:
            raise LibraryError(f"unknown lineage {lid}")
        if info["author"] != self.uid:
            raise LibraryError(f"lineage {lid} belongs to someone else; fork it instead")
        return info

    def drafts(self) -> list[dict]:
        out = []
        for lid in self.store.draft_lids():
            line = self.store.get_draft(lid)
            out.append({"lid": lid, "type": line["body"]["type"], "name": line["body"].get("name"), "base": line.get("base"),
                        "schema": line["body"]["schema"], "slug": self.slug_of(lid)})
        return out

    def own_lineages(self, type_: str | None = None) -> list[dict]:
        return self.store.lineages(author=self.uid, type=type_)

    # ---- reading -------------------------------------------------------------------------------------------------

    def view(self, vid: str):
        v = self.store.read_view(vid)
        if v is None:
            raise LibraryError(f"no version {vid} in this library")
        return v

    def name_of(self, lid: str) -> str | None:
        """A display name for a lineage: the head's (or the draft's) name."""
        d = self.store.get_draft(lid)
        if d is not None:
            return d["body"].get("name")
        heads = self.store.heads(lid)
        return self.store.get_version(heads[-1])["body"].get("name") if heads else None

    def info(self, lid: str) -> dict:
        """What a list or detail screen shows about a lineage."""
        li = self.store.lineage(lid)
        if li is None:
            raise LibraryError(f"unknown lineage {lid}")
        heads = self.store.heads(lid)
        d = self.store.get_draft(lid)
        out = {**li, "name": self.name_of(lid), "slug": self.slug_of(lid), "heads": heads, "versions": len(self.store.versions(lid)),
               "has_draft": d is not None, "mine": li["author"] == self.uid}
        if d is not None and li["author"] == self.uid:
            from . import finalize

            p = finalize.plan(self, lid)
            out["dirty"] = any(i.action != "unchanged" for i in p.items if i.lid == lid)
        return out

    # ---- history -------------------------------------------------------------------------------------------------

    def heads(self, lid: str) -> list[str]:
        return self.store.heads(lid)

    def history(self, lid: str) -> list[dict]:
        """The versions of a lineage, parents before children: ``{"vid", "prev", "schema", "name"}``."""
        lines = {l["id"]: l for l in self.store.version_lines(lid)}
        order, seen = [], set()

        def visit(v):
            if v in seen:
                return
            seen.add(v)
            for p in lines[v]["body"].get("prev", []):
                if p in lines:
                    visit(p)
            order.append(v)

        for v in sorted(lines):
            visit(v)
        return [{"vid": v, "prev": lines[v]["body"].get("prev", []), "schema": lines[v]["body"]["schema"],
                 "name": lines[v]["body"].get("name")} for v in order]

    def ancestors(self, vid: str) -> list[str]:
        out, todo = [], [vid]
        while todo:
            v = todo.pop()
            line = self.store.get_version(v)
            for p in (line["body"].get("prev", []) if line else []):
                if p not in out:
                    out.append(p)
                    todo.append(p)
        return out

    def descendants(self, vid: str) -> list[str]:
        out, todo = [], [vid]
        while todo:
            v = todo.pop()
            for c in self.store.successors(v):
                if c not in out:
                    out.append(c)
                    todo.append(c)
        return out

    def variants(self, lid: str) -> list[dict]:
        """Lineages derived (by ``from``) from any version of ``lid``, and theirs in turn: ``{"lid", "from", "children"}``."""
        seen = {lid}

        def children(l):
            out = []
            for v in self.store.versions(l):
                for c in self.store.cited_by(v):
                    cl = self.store.lineage_of(c)
                    if cl and cl not in seen:
                        seen.add(cl)
                        out.append({"lid": cl, "from": v, "children": children(cl)})
            return out

        return children(lid)

    def origin(self, lid: str) -> list[str]:
        """The versions this lineage was forked or adapted from (the ``from`` of its first versions)."""
        out = []
        for line in self.store.version_lines(lid):
            if not line["body"].get("prev"):
                out += line["body"].get("from", [])
        return out

    def compare(self, old: str, new: str) -> dict:
        """What changed between two versions I hold (see :mod:`feed_me.diff`), each read through its upcast."""
        from . import diff

        return diff.diff(self.view(old).body, self.view(new).body)

    def used_by(self, lid: str) -> list[str]:
        """Lineages whose latest versions depend on some version of ``lid`` (where an ingredient or equipment is used)."""
        deps = set(self.store.versions(lid))
        out = []
        for li in self.store.lineages():
            if li["lid"] == lid:
                continue
            for h in self.store.heads(li["lid"]):
                if deps & {d for _r, d in self.store.dependencies(h)}:
                    out.append(li["lid"])
                    break
        return out

    def add_blob(self, data: bytes, mime: str) -> dict:
        """Keep media bytes and return the ``{"bid", "mime"}`` entry to put in a body's ``media``."""
        import base64

        from .canon import bid_of

        bid = bid_of(data)
        self.store.put_blob({"kind": "blob", "bid": bid, "mime": mime, "data": base64.b64encode(data).decode("ascii")})
        return {"bid": bid, "mime": mime}

    def rename_slug(self, old: str, new: str) -> None:
        lid = self.lid_for_slug(old)
        if lid is None:
            raise LibraryError(f"no slug {old!r}")
        self.bind_slug(new, lid)
        self.unbind_slug(old)

    # ---- catalogs ------------------------------------------------------------------------------------------------

    def catalog(self, name: str = "Mine", *, slug: str | None = None) -> dict:
        """One of this user's catalogs by name (created empty if it does not exist yet, with ``slug`` or one made from the name)."""
        for rec in self.store.list_records("catalog", owner=self.uid):
            if rec["name"] == name:
                return rec
        taken = set(self.catalog_slugs().values())
        if slug is not None and slug in taken:
            raise LibraryError(f"catalog slug {slug!r} is taken")
        rec = {"kind": "record", "type": "catalog", "id": self.env.uuid(), "owner": self.uid, "created": self.env.now(),
               "stamp": self.env.stamp(), "name": name, "slug": slug or _free_slug(taken, name)}
        self.store.put_record(rec)
        return rec

    def catalogs(self) -> list[dict]:
        return self.store.list_records("catalog", owner=self.uid)

    def _edit_catalog(self, name: str, fn) -> dict:
        rec = self.catalog(name)
        items = [dict(i) for i in rec.get("items", [])]
        fn(items)
        rec = {**rec, "items": items, "stamp": self.env.stamp()}
        rec["slug"] = self.catalog_slugs()[rec["id"]]  # a catalog written before slugs existed gets its slug when next changed
        for eid, slug in _folder_slugs(items).items():
            next(i for i in items if i["eid"] == eid)["slug"] = slug
        if not items:
            rec.pop("items")
        self.store.put_record(rec)
        return rec

    # ---- slugs of catalogs and folders -----------------------------------------------------------------------------

    def catalog_slugs(self) -> dict[str, str]:
        """``{catalog id: slug}``: the stored slug, or one made from the name for a catalog that has none yet (the same
        every time, so URLs do not move until the catalog is next changed and the slug is stored)."""
        cats = sorted(self.catalogs(), key=lambda c: (c.get("created", ""), c["id"]))
        out = {c["id"]: c["slug"] for c in cats if c.get("slug")}
        taken = set(out.values())
        for c in cats:
            if c["id"] not in out:
                out[c["id"]] = _free_slug(taken, c["name"])
                taken.add(out[c["id"]])
        return out

    def catalog_slug(self, rec: dict) -> str:
        return self.catalog_slugs()[rec["id"]]

    def catalog_by_ref(self, ref: str) -> dict | None:
        """A catalog of mine from the slug or the ID (as used in a URL)."""
        slugs = self.catalog_slugs()
        return next((c for c in self.catalogs() if ref in (slugs[c["id"]], c["id"])), None)

    def folder_slugs(self, catalog: str) -> dict[str, str]:
        """``{folder eid: slug}`` of a catalog (by name); unique among siblings."""
        return _folder_slugs([dict(i) for i in self._live(self.catalog(catalog).get("items", []))])

    def folder_at(self, catalog: str, slugs: list[str]) -> dict | None:
        """The folder item reached by a path of folder slugs from the top of a catalog, or ``None``."""
        items = self._live(self.catalog(catalog).get("items", []))
        names = _folder_slugs([dict(i) for i in items])
        parent, found = None, None
        for part in slugs:
            found = next((i for i in items if i["kind"] == "folder" and i.get("parent") == parent and names[i["eid"]] == part), None)
            if found is None:
                return None
            parent = found["eid"]
        return found

    def folder_slug_path(self, catalog: str, eid: str) -> list[str]:
        """The slugs from the top of the catalog down to a folder."""
        items = self._live(self.catalog(catalog).get("items", []))
        names = _folder_slugs([dict(i) for i in items])
        by_eid = {i["eid"]: i for i in items}
        out, cur = [], eid
        while cur is not None:
            out.append(names[cur])
            cur = by_eid[cur].get("parent")
        return out[::-1]

    def rename_catalog(self, ref: str, name: str) -> dict:
        """Change a catalog's name.  Its slug stays, so links keep working."""
        rec = self.catalog_by_ref(ref)
        if rec is None:
            raise LibraryError(f"no catalog {ref!r}")
        if any(c["name"] == name and c["id"] != rec["id"] for c in self.catalogs()):
            raise LibraryError(f"there is already a catalog named {name!r}")
        rec = {**rec, "name": name, "slug": self.catalog_slug(rec), "stamp": self.env.stamp()}
        self.store.put_record(rec)
        return rec

    def rename_folder(self, eid: str, name: str, *, catalog: str = "Mine") -> None:
        """Change a folder's name.  Its slug stays."""
        def edit(items):
            item = next((i for i in items if i["eid"] == eid and i["kind"] == "folder" and not i.get("deleted")), None)
            if item is None:
                raise LibraryError("no such folder")
            item["name"] = name
            item["stamp"] = self.env.stamp()

        self._edit_catalog(catalog, edit)

    def set_folder_slug(self, eid: str, slug: str, *, catalog: str = "Mine") -> None:
        def edit(items):
            item = next((i for i in items if i["eid"] == eid and i["kind"] == "folder" and not i.get("deleted")), None)
            if item is None:
                raise LibraryError("no such folder")
            if any(i.get("slug") == slug and i.get("parent") == item.get("parent") and i["eid"] != eid and i["kind"] == "folder"
                   and not i.get("deleted") for i in items):
                raise LibraryError(f"a folder beside it already has the slug {slug!r}")
            item["slug"] = slug
            item["stamp"] = self.env.stamp()

        self._edit_catalog(catalog, edit)

    def _live(self, items):
        return [i for i in items if not i.get("deleted")]

    def add_folder(self, name: str, parent: str | None = None, *, catalog: str = "Mine") -> str:
        eid = self.env.uuid()

        def edit(items):
            if parent is not None and not any(i["eid"] == parent and i["kind"] == "folder" and not i.get("deleted") for i in items):
                raise LibraryError("parent must be a folder of this catalog")
            item = {"eid": eid, "stamp": self.env.stamp(), "kind": "folder", "name": name}
            if parent:
                item["parent"] = parent
            item["slug"] = _free_slug(_sibling_slugs(items, parent), name)
            items.append(item)

        self._edit_catalog(catalog, edit)
        return eid

    def folder(self, path: str, *, catalog: str = "Mine") -> str:
        """The folder at a ``/``-separated path, creating folders as needed."""
        parent = None
        for part in [p for p in path.split("/") if p]:
            items = self._live(self.catalog(catalog).get("items", []))
            found = [i for i in items if i["kind"] == "folder" and i["name"] == part and i.get("parent") == parent]
            parent = found[0]["eid"] if found else self.add_folder(part, parent, catalog=catalog)
        return parent

    def add_entry(self, target: dict, folder: str | None = None, *, follow: bool = False, catalog: str = "Mine") -> str:
        """File something in a catalog.  ``target`` is ``{"lid"}`` (my own lineage, floating) or ``{"lid", "vid"}`` (a pin)."""
        eid = self.env.uuid()

        def edit(items):
            if folder is not None and not any(i["eid"] == folder and i["kind"] == "folder" and not i.get("deleted") for i in items):
                raise LibraryError("folder is not in this catalog")
            item = {"eid": eid, "stamp": self.env.stamp(), "kind": "entry", "target": dict(target)}
            if folder:
                item["parent"] = folder
            if follow:
                item["follow"] = True
            items.append(item)

        self._edit_catalog(catalog, edit)
        return eid

    def file(self, lid: str, path: str = "", *, catalog: str = "Mine") -> str:
        """File one of my lineages (floating) in a folder path of a catalog."""
        self._own(lid)
        return self.add_entry({"lid": lid}, self.folder(path, catalog=catalog) if path else None, catalog=catalog)

    def file_many(self, lids: list[str], path: str = "", *, catalog: str = "Mine") -> list[str]:
        """File several of my lineages (floating) in one catalog edit.  Lineages already filed there are left alone."""
        for lid in lids:
            self._own(lid)
        folder = self.folder(path, catalog=catalog) if path else None
        eids: list[str] = []

        def edit(items):
            have = {i["target"]["lid"] for i in items if i["kind"] == "entry" and not i.get("deleted")
                    and i.get("parent") == folder and "vid" not in i["target"]}
            for lid in lids:
                if lid in have:
                    continue
                have.add(lid)
                item = {"eid": self.env.uuid(), "stamp": self.env.stamp(), "kind": "entry", "target": {"lid": lid}}
                if folder:
                    item["parent"] = folder
                items.append(item)
                eids.append(item["eid"])

        self._edit_catalog(catalog, edit)
        return eids

    def move(self, eid: str, folder: str | None, *, catalog: str = "Mine") -> None:
        def edit(items):
            item = next((i for i in items if i["eid"] == eid and not i.get("deleted")), None)
            if item is None:
                raise LibraryError("no such catalog item")
            if folder is not None and not any(i["eid"] == folder and i["kind"] == "folder" and not i.get("deleted") for i in items):
                raise LibraryError("folder is not in this catalog")
            cur = folder
            while cur is not None:  # a folder may not move into itself
                if cur == eid:
                    raise LibraryError("a folder cannot move into itself")
                cur = next((i.get("parent") for i in items if i["eid"] == cur), None)
            item.pop("parent", None)
            if folder:
                item["parent"] = folder
            item["stamp"] = self.env.stamp()
            if item["kind"] == "folder":  # a new neighbor may already use its slug
                item["slug"] = _free_slug(_sibling_slugs(items, item.get("parent"), skip=eid), item["name"])

        self._edit_catalog(catalog, edit)

    def remove_item(self, eid: str, *, catalog: str = "Mine") -> None:
        """Remove an entry or a folder (with everything inside it) from a catalog.  Versions are never deleted."""
        def edit(items):
            dead = {eid}
            grew = True
            while grew:
                grew = False
                for i in items:
                    if i.get("parent") in dead and i["eid"] not in dead:
                        dead.add(i["eid"])
                        grew = True
            if not any(i["eid"] == eid for i in items):
                raise LibraryError("no such catalog item")
            for i in items:
                if i["eid"] in dead:
                    i["deleted"] = True
                    i["stamp"] = self.env.stamp()

        self._edit_catalog(catalog, edit)

    def set_follow(self, eid: str, follow: bool, *, catalog: str = "Mine") -> None:
        def edit(items):
            item = next(i for i in items if i["eid"] == eid)
            item.pop("follow", None)
            if follow:
                item["follow"] = True
            item["stamp"] = self.env.stamp()

        self._edit_catalog(catalog, edit)

    def repin(self, eid: str, vid: str, *, catalog: str = "Mine") -> None:
        """Move a pinned entry to another version of the same lineage."""
        def edit(items):
            item = next(i for i in items if i["eid"] == eid)
            if self.store.lineage_of(vid) != item["target"]["lid"]:
                raise LibraryError("that version belongs to another lineage")
            item["target"]["vid"] = vid
            item["stamp"] = self.env.stamp()

        self._edit_catalog(catalog, edit)

    def tree(self, catalog: str = "Mine") -> list[dict]:
        """The catalog as nested folders: ``{"eid", "kind", "name", "children"}`` and, for entries, what they point at."""
        items = self._live(self.catalog(catalog).get("items", []))
        slugs = _folder_slugs([dict(i) for i in items])
        by_parent: dict[str | None, list[dict]] = defaultdict(list)
        for i in items:
            by_parent[i.get("parent")].append(i)

        def node(i):
            if i["kind"] == "folder":
                kids = [node(c) for c in by_parent[i["eid"]]]
                return {"eid": i["eid"], "kind": "folder", "name": i["name"], "slug": slugs[i["eid"]],
                        "children": sorted(kids, key=_node_order)}
            t = i["target"]
            li = self.store.lineage(t["lid"])
            return {"eid": i["eid"], "kind": "entry", "lid": t["lid"], "vid": t.get("vid"), "follow": bool(i.get("follow")),
                    "type": li["type"] if li else None, "name": self.name_of(t["lid"]), "slug": self.slug_of(t["lid"]),
                    "state": "mine" if li and li["author"] == self.uid else "adopted"}

        return sorted((node(i) for i in by_parent[None]), key=_node_order)

    def entries(self, lid: str) -> list[dict]:
        """Catalog entries (in any of my catalogs) that point at a lineage."""
        out = []
        for cat in self.catalogs():
            for i in self._live(cat.get("items", [])):
                if i["kind"] == "entry" and i["target"]["lid"] == lid:
                    out.append({"catalog": cat["name"], **i})
        return out

    # ---- annotations (external attributes, owned by the writer) --------------------------------------------------

    def annotate(self, targets: list[dict], attr: str, value, *, visibility: str = "private") -> str:
        rec = {"kind": "record", "type": "attribute", "id": self.env.uuid(), "owner": self.uid, "created": self.env.now(),
               "stamp": self.env.stamp(), "targets": targets, "attr": attr, "value": value, "visibility": visibility}
        self.store.put_record(rec)
        return rec["id"]

    def tag(self, target: dict, word: str) -> str:
        return self.annotate([target], "tag", word)

    def rate(self, target: dict, dim: str, score: int) -> str:
        return self.annotate([target], "rating", {"dim": dim, "score": score})

    def note(self, target: dict, text: str) -> str:
        return self.annotate([target], "note", {"text": text})

    def unannotate(self, attr_id: str) -> None:
        rec = self.store.get_record(attr_id)
        if rec is None or rec["owner"] != self.uid or rec.get("deleted"):
            raise LibraryError("no such annotation of mine")
        self.store.put_record({**rec, "deleted": True, "stamp": self.env.stamp()})

    def attributes_for(self, vid: str) -> list[dict]:
        """My annotations that apply to a version: to it, to its lineage, or to a part of either (identity 7.3)."""
        lid = self.store.lineage_of(vid)
        out = []
        for rec in self.store.attributes_targeting(lid=lid, vid=vid, owner=self.uid):
            scopes = []
            for t in rec["targets"]:
                if t.get("vid") == vid:
                    scopes.append("part-of-version" if "pkey" in t else "version")
                elif t.get("lid") == lid:
                    scopes.append("part-of-lineage" if "pkey" in t else "lineage")
            if scopes:
                out.append({**rec, "scope": scopes[0]})
        return out

    def link(self, target: dict, url: str, title: str | None = None, kind: str | None = None) -> str:
        value = {"url": url, **({"title": title} if title else {}), **({"kind": kind} if kind else {})}
        return self.annotate([target], "link", value)

    def tag_isa(self, word: str, parent: str) -> str:
        """Say that tag ``word`` is a kind of tag ``parent`` (tags are entities that may have tags; the hierarchy may overlap)."""
        return self.annotate([{"tag": word}], "tag_rel", {"isa": parent})

    def update_annotation(self, attr_id: str, value) -> None:
        rec = self.store.get_record(attr_id)
        if rec is None or rec["owner"] != self.uid or rec.get("deleted"):
            raise LibraryError("no such annotation of mine")
        self.store.put_record({**rec, "value": value, "stamp": self.env.stamp()})

    def annotations(self, attr: str | None = None) -> list[dict]:
        """All my live annotations, optionally of one kind (``tag``, ``rating``, ``note``, ``link``, ``cover``, ``tag_rel``)."""
        return [r for r in self.store.list_records("attribute", owner=self.uid) if attr in (None, r["attr"])]

    def tag_closure(self, word: str) -> set[str]:
        """``word`` and every tag that is (through my ``tag_rel`` annotations, to any depth) a kind of it."""
        below: dict[str, set[str]] = defaultdict(set)
        for r in self.annotations("tag_rel"):
            for t in r["targets"]:
                if "tag" in t:
                    below[r["value"]["isa"]].add(t["tag"])
        out, todo = {word}, [word]
        while todo:
            for child in below[todo.pop()]:
                if child not in out:
                    out.add(child)
                    todo.append(child)
        return out

    def external_tags(self, vid: str) -> set[str]:
        """The words I have tagged a version with, or its whole lineage (not a part of it)."""
        lid = self.store.lineage_of(vid)
        return {r["value"] for r in self.store.attributes_targeting(lid=lid, vid=vid, owner=self.uid)
                if r["attr"] == "tag" and any(t.get("lid") == lid or t.get("vid") == vid for t in r["targets"] if "pkey" not in t)}

    def tagged_vids(self, word: str) -> set[str]:
        """Current versions I tagged with ``word`` or a tag below it (an annotation on the lineage reaches its heads)."""
        words = self.tag_closure(word)
        out: set[str] = set()
        for r in self.annotations("tag"):
            if r["value"] not in words:
                continue
            for t in r["targets"]:
                if "pkey" in t:
                    continue
                if "vid" in t:
                    out.add(t["vid"])
                elif "lid" in t:
                    out.update(self.store.heads(t["lid"]))
        return out

    def cooked(self, lid: str) -> list[str]:
        """Dishes or meals of mine made from this recipe or menu (a working copy counts), by lineage."""
        out = []
        for li in self.own_lineages():
            if li["type"] not in ("dish", "meal"):
                continue
            d = self.store.get_draft(li["lid"])
            bodies = [d["body"]] if d else [self.store.get_version(h)["body"] for h in self.store.heads(li["lid"])]
            if any(b.get("of_lid") == lid for b in bodies):
                out.append(li["lid"])
        return out

    def tagged(self, word: str) -> list[dict]:
        """My tag annotations with this word, and what they target."""
        return [r for r in self.store.list_records("attribute", owner=self.uid) if r["attr"] == "tag" and r["value"] == word]

    # ---- text ----------------------------------------------------------------------------------------------------

    def parse_text(self, src: str, *, strict: bool = True) -> Draft:
        """A new lineage from text in the human format.  Slugs resolve in this library; the text's ``slug:`` line (if any)
        becomes the lineage's slug, and a ``lid`` is minted unless the text has one."""
        doc = textfmt.parse(src, resolver=self.resolver(), keygen=self.env.key, author=self.uid, lid=self.env.uuid(), strict=strict)
        body = doc.body
        if self.store.lineage(body["lid"]) is not None:
            raise LibraryError(f"lineage {body['lid']} already exists; use edit_text to change its working copy")
        d = Draft(body, self.env.key)
        self.save(d)
        self.bind_slug(doc.slug or self.unique_slug(body["type"], body["name"]), body["lid"])
        return d

    def edit_text(self, lid: str, src: str, *, strict: bool = True) -> Draft:
        """Replace the working copy of one of my lineages with edited text (``^key`` markers keep the identity of parts)."""
        self._own(lid)
        old = self.draft(lid) or self.revise(lid)
        doc = textfmt.parse(src, resolver=self.resolver(), keygen=self.env.key, author=self.uid, lid=lid, strict=strict)
        if doc.body["lid"] != lid:
            raise LibraryError("the text belongs to a different lineage")
        if doc.body["type"] != old.type:
            raise LibraryError("the type of a lineage cannot change")
        d = Draft(doc.body, self.env.key, self.used_keys(lid), base=old.base)
        self.save(d)
        return d

    def render_text(self, lid: str, *, keys: bool = False) -> str:
        d = self.draft(lid)
        if d is not None:
            body = d.snapshot()
        else:
            heads = self.store.heads(lid)
            if len(heads) != 1:
                raise LibraryError("pass a draft or a lineage with a single head")
            body = self.view(heads[0]).body
        return textfmt.render(body, resolver=self.resolver(), slug=self.slug_of(lid), keys=keys)

    # ---- the heavier operations (see their modules) -------------------------------------------------------------

    def plan_finalize(self, lid: str, **kw):
        from . import finalize

        return finalize.plan(self, lid, **kw)

    def finalize(self, lid: str, **kw):
        from . import finalize

        return finalize.finalize(self, lid, **kw)

    def fork(self, source: str, **kw) -> Draft:
        from . import derive

        return derive.fork(self, source, **kw)

    def update_references(self, lid: str, **kw):
        from . import derive

        return derive.update_references(self, lid, **kw)

    def compose_menu(self, name: str, members, **kw) -> Draft:
        from . import derive

        return derive.compose_menu(self, name, members, **kw)

    def new_dish(self, of: str, **kw) -> Draft:
        from . import derive

        return derive.new_dish(self, of, **kw)

    # ---- sharing (see feed_me.sharing) ---------------------------------------------------------------------------

    def replicate_to(self, hub) -> dict:
        """Push my objects to the hub (visible only to me there)."""
        return hub.replicate(self)

    def restore_from(self, hub) -> int:
        """Pull everything of mine (and what I hold) from the hub into this library, e.g. on a new device."""
        lines = hub.restore(self.uid)
        n = self.store.import_lines(lines)
        for li in self.own_lineages():
            if self.slug_of(li["lid"]) is None:
                self.bind_slug(self.unique_slug(li["type"], self.name_of(li["lid"]) or "untitled"), li["lid"])
            d = self.store.get_draft(li["lid"])
            if d is not None and d.get("stamp"):
                self.sync_state[li["lid"]] = d["stamp"]
        if self.auto_reconcile:
            self.reconcile()
        return n

    def shared_with_me(self, hub) -> list[dict]:
        from . import sharing

        return sharing.shared_with_me(self, hub)

    def adopt(self, hub, selector: dict, **kw):
        from . import sharing

        return sharing.adopt(self, hub, selector, **kw)

    def updates(self, hub, **kw) -> list[dict]:
        from . import sharing

        return sharing.updates(self, hub, **kw)

    def accept_update(self, hub, eid: str, vid: str | None = None, **kw) -> str:
        from . import sharing

        return sharing.accept_update(self, hub, eid, vid, **kw)

    def export_bundle(self, vids) -> list[dict]:
        """Versions and everything they depend on (with their media) as JSONL lines, to hand to another user as a file."""
        from . import sharing

        return sharing.export_bundle(self, vids)

    def import_bundle(self, lines, **kw):
        from . import sharing

        return sharing.import_bundle(self, lines, **kw)

    def pull_advisories(self, hub) -> list[dict]:
        from . import sharing

        return sharing.pull_advisories(self, hub)

    def advisories(self, vid: str) -> list[dict]:
        """Advisories about a version that I have pulled (from its author, through a hub)."""
        return [a for a in self.store.list_records("advisory") if a["target"] == vid]

    def reconcile(self, **kw):
        from . import reconcile

        return reconcile.reconcile(self, **kw)

    def resolve(self, vid: str) -> str:
        """The canonical version this user's reconciliation table gives for an ingredient or equipment version."""
        from . import reconcile

        return reconcile.resolve(self, vid)

    def classes(self) -> dict[str, list[str]]:
        from . import reconcile

        return reconcile.classes(self)

    def merge_equivalents(self, a: str, b: str) -> None:
        from . import reconcile

        reconcile.merge(self, a, b)

    def separate_equivalent(self, vid: str) -> None:
        from . import reconcile

        reconcile.separate(self, vid)

    def make_canonical(self, vid: str) -> None:
        from . import reconcile

        reconcile.make_canonical(self, vid)

    def reconcile_review(self) -> list[dict]:
        from . import reconcile

        return reconcile.review(self)


def _free_slug(taken: set[str], name: str) -> str:
    """A slug made from ``name`` that is not in ``taken`` (``-2``, ``-3``... are added until it is free)."""
    stem = slugify(name)
    slug, n = stem, 1
    while slug in taken:
        n += 1
        slug = f"{stem}-{n}"
    return slug


def _folder_slugs(items: list[dict]) -> dict[str, str]:
    """``{eid: slug}`` for the folders among ``items``: the stored slug, or one made from the name (unique among siblings)."""
    folders = [i for i in items if i["kind"] == "folder"]
    out = {i["eid"]: i["slug"] for i in folders if i.get("slug")}
    taken: dict[str | None, set[str]] = defaultdict(set)
    for i in folders:
        if i.get("slug"):
            taken[i.get("parent")].add(i["slug"])
    for i in folders:
        if not i.get("slug"):
            out[i["eid"]] = _free_slug(taken[i.get("parent")], i["name"])
            taken[i.get("parent")].add(out[i["eid"]])
    return out


def _sibling_slugs(items: list[dict], parent: str | None, skip: str | None = None) -> set[str]:
    """The slugs the folders directly under ``parent`` use (except the folder ``skip``)."""
    names = _folder_slugs([i for i in items if i["eid"] != skip])
    return {names[i["eid"]] for i in items if i["kind"] == "folder" and i.get("parent") == parent and i["eid"] != skip
            and not i.get("deleted")}


def _node_order(n: dict):
    """Folders first, then by name."""
    return (n["kind"] != "folder", (n.get("name") or "").lower(), n["eid"])
