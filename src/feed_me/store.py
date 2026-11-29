"""sqlite storage for feed-me objects.

The store holds exactly what schema/sql/baseline.sql and the layout migrations describe and enforces the identity rules at the
door: a version is stored only if it validates, its ID is the hash of its body, and it matches its lineage.  Every object comes
back as the same JSON it went in as (docs/design/schema.md section 9).

It also carries the evolution rules of docs/design/evolution.md: objects are validated at the generation they were written at,
objects of a newer generation are stored opaque (not indexed), the table layout is migrated forward after a backup, and the
derived indexes are rebuilt when the software gains a generation.
"""

import base64
import json
import sqlite3
from collections.abc import Iterable
from contextlib import contextmanager
from pathlib import Path

from .canon import bid_of, canonical_bytes
from .generations import DEFAULT, SCHEMA_ROOT, Registry, Status
from .indexing import index_rows, search_text
from .problem import Problem
from .validate import accept_line

PRINCIPAL_TYPES = ("user", "kitchen", "catalog", "store", "shopping_list", "session", "share_grant", "attribute", "contact")
COMMON = ("kind", "id", "type", "owner", "created", "stamp", "deleted")
COLLECTIONS = {
    "kitchen": ("members", "equipment", "supply"),
    "catalog": ("items",),
    "shopping_list": ("sources", "items"),
    "session": ("events", "notes"),
}
AUTH_SQL = (SCHEMA_ROOT / "sql" / "auth.sql").read_text(encoding="utf-8")
TYPED_ELSEWHERE = ("advisory", "publication", "equiv", "slug")  # records with their own tables (and no generation of their own)
DERIVED_TABLES = (
    "version_prev", "version_from", "version_dep", "version_blob", "version_tag", "version_edge",
    "ingredient_use", "equipment_use",
)


class StoreTooNew(RuntimeError):
    """The database has a table layout newer than this software knows.  Update the software (or restore a backup)."""

    def __init__(self, found: int, supported: int):
        super().__init__(f"the database uses layout {found} but this software supports up to layout {supported}")
        self.found, self.supported = found, supported


class MigrationError(RuntimeError):
    """A layout migration failed and was rolled back.  ``backup`` is the file copied before it started, if any."""

    def __init__(self, message: str, backup: Path | None = None):
        super().__init__(message)
        self.backup = backup


class StoreError(ValueError):
    """An object was refused.  ``problems`` lists why, when it failed validation."""

    def __init__(self, message: str, problems: list[Problem] | None = None):
        super().__init__(message)
        self.problems = problems or []


def _dumps(v) -> str:
    return json.dumps(v, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class Store:
    """A feed-me database.

    ``registry`` says which generations and layouts this software knows (default: the program's own).  Opening a file whose layout is
    older migrates it (after copying the file to ``<name>.bak-layout<N>`` unless ``backup`` is false); one that is newer raises
    :class:`StoreTooNew`.  ``last_backup`` is the copy made by this open, if any.
    """

    def __init__(self, path: str | Path = ":memory:", registry: Registry | None = None, backup: bool = True,
                 shared: bool = False):
        self.registry = registry or DEFAULT
        self.path = None if str(path) == ":memory:" else Path(path)
        self.last_backup: Path | None = None
        self.db = sqlite3.connect(str(path), check_same_thread=not shared)
        self.db.execute("PRAGMA foreign_keys = ON")
        if not self.db.execute("SELECT 1 FROM sqlite_master WHERE name = 'meta'").fetchone():
            self.db.executescript(self.registry.baseline_sql)
            for m in self.registry.migrations:
                self._apply(m)
            self._set_meta("indexed_generation", self.registry.current)
        else:
            layout = self.layout
            if layout > self.registry.layout:
                self.db.close()
                raise StoreTooNew(layout, self.registry.layout)
            if layout < self.registry.layout:
                if backup and self.path is not None:
                    self.last_backup = self._backup(layout)
                for m in self.registry.migrations:
                    if m.layout > layout:
                        self._apply(m)
            if self.indexed_generation < self.registry.current:
                self.rebuild_indexes()
                self._set_meta("indexed_generation", self.registry.current)
        self.db.executescript(AUTH_SQL)  # backend-only account state: idempotent and outside the layouts (schema/sql/auth.sql)

    # ---- layout --------------------------------------------------------------------------------------------

    def _meta(self, key: str) -> str:
        return self.db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()[0]

    def _set_meta(self, key: str, value) -> None:
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, str(value)))

    @property
    def layout(self) -> int:
        return int(self._meta("layout"))

    @property
    def indexed_generation(self) -> int:
        return int(self._meta("indexed_generation"))

    def _backup(self, layout: int) -> Path:
        dest = self.path.with_name(f"{self.path.name}.bak-layout{layout}")
        copy = sqlite3.connect(str(dest))
        try:
            self.db.backup(copy)
        finally:
            copy.close()
        return dest

    def _apply(self, m) -> None:
        """Run one layout migration atomically and record the new layout."""
        script = f"BEGIN;\n{m.sql}\nUPDATE meta SET value = '{m.layout}' WHERE key = 'layout';\nCOMMIT;"
        try:
            self.db.executescript(script)
        except sqlite3.Error as e:
            if self.db.in_transaction:
                self.db.rollback()
            raise MigrationError(f"layout migration {m.layout} ({m.name}) failed: {e}", self.last_backup) from e

    def close(self) -> None:
        self.db.close()

    @contextmanager
    def _tx(self):
        """A transaction that turns the database's refusals (constraints, triggers) into :class:`StoreError`."""
        try:
            with self.db:
                yield
        except sqlite3.IntegrityError as e:
            raise StoreError(str(e)) from e

    def _check(self, obj: dict, kind: str) -> Status:
        """Validate a line at its own generation; returns its status.  A newer generation passes if its core is valid."""
        if not isinstance(obj, dict) or obj.get("kind") != kind:
            raise StoreError(f"expected an object of kind {kind}")
        status, problems = accept_line(obj, self.registry)
        if problems:
            raise StoreError("; ".join(str(p) for p in problems), problems)
        return status

    # ---- versions --------------------------------------------------------------------------------------------

    def put_version(self, line: dict) -> bool:
        """Store a version line.  Returns False if it was already stored (storing is idempotent)."""
        status = self._check(line, "version")
        body, vid = line["body"], line["id"]
        if self.db.execute("SELECT 1 FROM version WHERE vid = ?", (vid,)).fetchone():
            return False
        with self._tx():
            self._ensure_lineage(body)
            self.db.execute(
                "INSERT INTO version (vid, lid, type, author, schema_gen, body, env) VALUES (?,?,?,?,?,?,?)",
                (vid, body["lid"], body["type"], body["author"], body["schema"], canonical_bytes(body),
                 _dumps(line["env"]) if "env" in line else None),
            )
            if status is not Status.NEWER:  # a newer generation is opaque: its dependencies and text are unknown to us
                self._index(vid, body)
        return True

    def _ensure_lineage(self, body: dict) -> None:
        row = self.db.execute("SELECT type, author FROM lineage WHERE lid = ?", (body["lid"],)).fetchone()
        if row is None:
            self.db.execute("INSERT INTO lineage (lid, type, author) VALUES (?,?,?)", (body["lid"], body["type"], body["author"]))
        elif row != (body["type"], body["author"]):
            raise StoreError(f"lineage claim conflict for {body['lid']}: type or author differs from the first claim")

    def _index(self, vid: str, body: dict) -> None:
        for table, rows in index_rows(body).items():
            if not rows:
                continue
            width = len(rows[0]) + 1
            self.db.executemany(f"INSERT OR IGNORE INTO {table} VALUES ({','.join('?' * width)})", [(vid, *r) for r in rows])
        self.db.execute("INSERT INTO version_fts (vid, name, title, description, text) VALUES (?,?,?,?,?)", (vid, *search_text(body)))

    def get_version(self, vid: str) -> dict | None:
        row = self.db.execute("SELECT body, env FROM version WHERE vid = ?", (vid,)).fetchone()
        if row is None:
            return None
        line = {"kind": "version", "id": vid, "body": json.loads(row[0])}
        if row[1] is not None:
            line["env"] = json.loads(row[1])
        return line

    def version_bytes(self, vid: str) -> bytes | None:
        row = self.db.execute("SELECT body FROM version WHERE vid = ?", (vid,)).fetchone()
        return None if row is None else bytes(row[0])

    def versions(self, lid: str) -> list[str]:
        return [r[0] for r in self.db.execute("SELECT vid FROM version WHERE lid = ? ORDER BY vid", (lid,))]

    def heads(self, lid: str) -> list[str]:
        return [r[0] for r in self.db.execute("SELECT vid FROM lineage_head WHERE lid = ? ORDER BY vid", (lid,))]

    def check_integrity(self) -> list[str]:
        """Rehash every stored body.  Returns the vids whose bytes no longer match."""
        return [vid for vid, body in self.db.execute("SELECT vid, body FROM version") if bid_of(bytes(body)) != vid]

    # ---- drafts ----------------------------------------------------------------------------------------------

    def put_draft(self, line: dict) -> None:
        """Store (replace) the working copy of a lineage."""
        self._check(line, "draft")
        body = line["body"]
        have = self.db.execute("SELECT body FROM draft WHERE lid = ?", (line["lid"],)).fetchone()
        if have and json.loads(have[0])["schema"] > body["schema"]:
            raise StoreError(f"refusing to replace a generation {json.loads(have[0])['schema']} draft with a generation {body['schema']} one")
        with self._tx():
            self._ensure_lineage(body)
            self.db.execute(
                "INSERT OR REPLACE INTO draft (lid, base, body, stamp) VALUES (?,?,?,?)",
                (line["lid"], line.get("base"), canonical_bytes(body).decode("utf-8"), line.get("stamp", "")),
            )

    def get_draft(self, lid: str) -> dict | None:
        row = self.db.execute("SELECT base, body, stamp FROM draft WHERE lid = ?", (lid,)).fetchone()
        if row is None:
            return None
        line = {"kind": "draft", "lid": lid, "body": json.loads(row[1])}
        if row[0] is not None:
            line["base"] = row[0]
        if row[2]:
            line["stamp"] = row[2]
        return line

    # ---- blobs -----------------------------------------------------------------------------------------------

    def put_blob(self, line: dict) -> bool:
        self._check(line, "blob")
        if self.db.execute("SELECT 1 FROM blob WHERE bid = ?", (line["bid"],)).fetchone():
            return False
        with self._tx():
            self.db.execute("INSERT INTO blob VALUES (?,?,?)", (line["bid"], line["mime"], base64.b64decode(line["data"])))
        return True

    def get_blob(self, bid: str) -> dict | None:
        row = self.db.execute("SELECT mime, data FROM blob WHERE bid = ?", (bid,)).fetchone()
        if row is None:
            return None
        return {"kind": "blob", "bid": bid, "mime": row[0], "data": base64.b64encode(bytes(row[1])).decode("ascii")}

    # ---- class P records -------------------------------------------------------------------------------------

    def put_record(self, rec: dict) -> None:
        """Store (replace) a class P record, with all its collection items."""
        status = self._check(rec, "record")
        t = rec["type"]
        if t in TYPED_ELSEWHERE and "schema" in rec:
            raise StoreError(f"{t} rows have no generation of their own; a newer {t} needs a newer layout, not just a newer schema")
        have = self.db.execute("SELECT doc FROM record WHERE id = ?", (rec.get("id"),)).fetchone() if "id" in rec else None
        if have and json.loads(have[0]).get("schema", 1) > rec.get("schema", 1):
            raise StoreError(f"refusing to replace a generation {json.loads(have[0]).get('schema', 1)} record with an older one")
        with self._tx():
            if t in PRINCIPAL_TYPES or (status is Status.NEWER and t not in TYPED_ELSEWHERE and "id" in rec):
                self._put_principal(rec)
            elif t == "advisory":
                self.db.execute(
                    "INSERT OR REPLACE INTO advisory VALUES (?,?,?,?,?,?,?,?,?)",
                    (rec["id"], rec["owner"], rec["created"], rec["stamp"], int(rec.get("deleted", False)),
                     rec["target"], rec["advice"], rec.get("by"), rec["reason"]),
                )
            elif t == "publication":
                self.db.execute(
                    "INSERT OR REPLACE INTO publication VALUES (?,?,?,?,?,?,?)",
                    (rec["owner"], rec["vid"], rec["lid"], rec["at"], rec.get("withdrawn"), rec["stamp"], int(rec.get("deleted", False))),
                )
            elif t == "equiv":
                self.db.execute(
                    "INSERT OR REPLACE INTO equiv VALUES (?,?,?,?,?,?,?,?,?)",
                    (rec["owner"], rec["scope"], rec["member"], rec["canonical"], rec["method"], rec["profile"],
                     rec["decided"], rec["stamp"], int(rec.get("deleted", False))),
                )
            elif t == "slug":
                self.db.execute(
                    "INSERT OR REPLACE INTO slug VALUES (?,?,?,?,?,?)",
                    (rec["owner"], rec["namespace"], rec["name"], rec["lid"], rec["stamp"], int(rec.get("deleted", False))),
                )

    def _put_principal(self, rec: dict) -> None:
        colls = COLLECTIONS.get(rec["type"], ())
        doc = {k: v for k, v in rec.items() if k not in COMMON and k not in colls}
        self.db.execute("DELETE FROM record WHERE id = ?", (rec["id"],))  # cascades to its items and attribute targets
        self.db.execute(
            "INSERT INTO record VALUES (?,?,?,?,?,?,?)",
            (rec["id"], rec["type"], rec["owner"], rec["created"], rec["stamp"], int(rec.get("deleted", False)), _dumps(doc)),
        )
        for coll in colls:
            for pos, item in enumerate(rec.get(coll, [])):
                idoc = {k: v for k, v in item.items() if k not in ("eid", "stamp", "deleted")}
                self.db.execute(
                    "INSERT INTO item VALUES (?,?,?,?,?,?,?)",
                    (rec["id"], coll, item["eid"], pos, item["stamp"], int(item.get("deleted", False)), _dumps(idoc)),
                )
        if rec["type"] == "attribute":
            for t in rec["targets"]:
                self.db.execute(
                    "INSERT INTO attribute_target VALUES (?,?,?,?,?)",
                    (rec["id"], t.get("lid"), t.get("vid"), t.get("pkey"), t.get("tag")),
                )

    def get_record(self, id: str) -> dict | None:
        """A principal or advisory by ID."""
        row = self.db.execute("SELECT type, owner, created, stamp, deleted, doc FROM record WHERE id = ?", (id,)).fetchone()
        if row is not None:
            rec = {"kind": "record", "id": id, "type": row[0], "owner": row[1], "created": row[2], "stamp": row[3], **json.loads(row[5])}
            if row[4]:
                rec["deleted"] = True
            for coll in COLLECTIONS.get(row[0], ()):
                items = []
                for eid, stamp, deleted, doc in self.db.execute(
                    "SELECT eid, stamp, deleted, doc FROM item WHERE record_id = ? AND coll = ? ORDER BY pos", (id, coll)
                ):
                    item = {"eid": eid, "stamp": stamp, **json.loads(doc)}
                    if deleted:
                        item["deleted"] = True
                    items.append(item)
                if items:
                    rec[coll] = items
            return rec
        row = self.db.execute("SELECT owner, created, stamp, deleted, target, advice, by, reason FROM advisory WHERE id = ?", (id,)).fetchone()
        if row is None:
            return None
        rec = {"kind": "record", "id": id, "type": "advisory", "owner": row[0], "created": row[1], "stamp": row[2],
               "target": row[4], "advice": row[5], "reason": row[7]}
        if row[6] is not None:
            rec["by"] = row[6]
        if row[3]:
            rec["deleted"] = True
        return rec

    def get_relation(self, type: str, *key: str) -> dict | None:
        """A publication ``(owner, vid)``, equiv ``(scope, member)`` or slug ``(namespace, name)``."""
        sql = {
            "publication": "SELECT owner, vid, lid, at, withdrawn, stamp, deleted FROM publication WHERE owner = ? AND vid = ?",
            "equiv": "SELECT owner, scope, member, canonical, method, profile, decided, stamp, deleted FROM equiv WHERE scope = ? AND member = ?",
            "slug": "SELECT owner, namespace, name, lid, stamp, deleted FROM slug WHERE namespace = ? AND name = ?",
        }[type]
        row = self.db.execute(sql, key).fetchone()
        if row is None:
            return None
        names = {
            "publication": ("owner", "vid", "lid", "at", "withdrawn", "stamp", "deleted"),
            "equiv": ("owner", "scope", "member", "canonical", "method", "profile", "decided", "stamp", "deleted"),
            "slug": ("owner", "namespace", "name", "lid", "stamp", "deleted"),
        }[type]
        rec = {"kind": "record", "type": type}
        for n, v in zip(names, row, strict=True):
            if n == "deleted":
                if v:
                    rec[n] = True
            elif v is not None:
                rec[n] = v
        return rec

    # ---- whole-store export and import -----------------------------------------------------------------------

    def export_lines(self) -> list[dict]:
        """Every object in the store as JSONL lines: blobs, versions, drafts, then records."""
        out: list[dict] = []
        out += [self.get_blob(r[0]) for r in self.db.execute("SELECT bid FROM blob ORDER BY bid")]
        out += [self.get_version(r[0]) for r in self.db.execute("SELECT vid FROM version ORDER BY vid")]
        out += [self.get_draft(r[0]) for r in self.db.execute("SELECT lid FROM draft ORDER BY lid")]
        out += [self.get_record(r[0]) for r in self.db.execute("SELECT id FROM record ORDER BY id")]
        out += [self.get_record(r[0]) for r in self.db.execute("SELECT id FROM advisory ORDER BY id")]
        for t, q in (
            ("publication", "SELECT owner, vid FROM publication ORDER BY 1, 2"),
            ("equiv", "SELECT scope, member FROM equiv ORDER BY 1, 2"),
            ("slug", "SELECT namespace, name FROM slug ORDER BY 1, 2"),
        ):
            out += [self.get_relation(t, *r) for r in self.db.execute(q)]
        return out

    def import_lines(self, lines) -> int:
        """Store every object of an iterable of JSONL lines.  Returns how many were new or replaced."""
        n = 0
        for obj in lines:
            kind = obj.get("kind") if isinstance(obj, dict) else None
            if kind == "version":
                n += self.put_version(obj)
            elif kind == "draft":
                self.put_draft(obj)
                n += 1
            elif kind == "blob":
                n += self.put_blob(obj)
            elif kind == "record":
                self.put_record(obj)
                n += 1
            else:
                raise StoreError(f"unknown kind {kind!r}")
        return n

    # ---- derived data ----------------------------------------------------------------------------------------

    def index_snapshot(self) -> dict[str, list[tuple]]:
        """All derived rows, sorted, for comparing before and after a rebuild."""
        out = {t: sorted(self.db.execute(f"SELECT * FROM {t}").fetchall()) for t in DERIVED_TABLES}
        out["version_fts"] = sorted(self.db.execute("SELECT vid, name, title, description, text FROM version_fts").fetchall())
        return out

    def rebuild_indexes(self) -> None:
        """Drop every derived row and recompute it from the stored canonical bytes."""
        with self._tx():
            for t in DERIVED_TABLES:
                self.db.execute(f"DELETE FROM {t}")
            self.db.execute("DELETE FROM version_fts")
            for vid, body in self.db.execute("SELECT vid, body FROM version").fetchall():
                body = json.loads(bytes(body))
                if body["schema"] <= self.registry.current:
                    self._index(vid, body)

    # ---- evolution ---------------------------------------------------------------------------------------------

    def opaque_versions(self) -> list[str]:
        """Versions stored at a generation newer than this software understands (stored and relayed, not indexed)."""
        return [r[0] for r in self.db.execute("SELECT vid FROM version WHERE schema_gen > ? ORDER BY vid", (self.registry.current,))]

    def read_view(self, vid: str):
        """A stored version as this software may use it: upcast if older, opaque if newer (see :class:`feed_me.generations.View`)."""
        line = self.get_version(vid)
        return None if line is None else self.registry.view(line["body"])

    def migrate_drafts(self, to: int | None = None) -> int:
        """Rewrite every draft older than ``to`` (default current) at that generation.  Not an edit: stamps are kept.
        The caller decides when it is safe (docs/design/evolution.md section 9).  Returns how many were migrated."""
        target = self.registry.current if to is None else to
        n = 0
        with self._tx():
            for lid, body in self.db.execute("SELECT lid, body FROM draft").fetchall():
                body = json.loads(body)
                if body["schema"] < target:
                    up = self.registry.upcast(body, to=target)
                    self.db.execute("UPDATE draft SET body = ? WHERE lid = ?", (canonical_bytes(up).decode("utf-8"), lid))
                    n += 1
        return n

    def migrate_records(self, to: int | None = None) -> int:
        """Rewrite every principal record older than ``to`` (default current) at that generation, keeping stamps.  Returns the count."""
        target = self.registry.current if to is None else to
        n = 0
        with self._tx():
            for rid in [r[0] for r in self.db.execute("SELECT id FROM record")]:
                rec = self.get_record(rid)
                if rec.get("schema", 1) < target:
                    self._put_principal(self.registry.upcast(rec, to=target, kind="record"))
                    n += 1
        return n

    def generation_report(self) -> dict:
        """What the database holds, for people and for the UI's "Data and versions" page."""
        count = lambda sql, *a: self.db.execute(sql, a).fetchone()[0]  # noqa: E731
        cur = self.registry.current
        records_by_gen: dict[int, int] = {}
        for (doc,) in self.db.execute("SELECT doc FROM record"):
            g = json.loads(doc).get("schema", 1)
            records_by_gen[g] = records_by_gen.get(g, 0) + 1
        drafts_by_gen: dict[int, int] = {}
        for (body,) in self.db.execute("SELECT body FROM draft"):
            g = json.loads(body)["schema"]
            drafts_by_gen[g] = drafts_by_gen.get(g, 0) + 1
        return {
            "layout": self.layout,
            "software_layout": self.registry.layout,
            "indexed_generation": self.indexed_generation,
            "current_generation": cur,
            "versions": dict(self.db.execute("SELECT schema_gen, count(*) FROM version GROUP BY 1 ORDER BY 1").fetchall()),
            "held": count("SELECT count(*) FROM version WHERE schema_gen > ?", cur),
            "drafts": dict(sorted(drafts_by_gen.items())),
            "drafts_to_migrate": sum(n for g, n in drafts_by_gen.items() if g < cur),
            "records": dict(sorted(records_by_gen.items())),
            "records_to_migrate": sum(n for g, n in records_by_gen.items() if g < cur),
        }

    # ---- queries used by the library and the hub ---------------------------------------------------------------

    def lineage(self, lid: str) -> dict | None:
        row = self.db.execute("SELECT type, author FROM lineage WHERE lid = ?", (lid,)).fetchone()
        return None if row is None else {"lid": lid, "type": row[0], "author": row[1]}

    def lineages(self, author: str | None = None, type: str | None = None) -> list[dict]:
        sql, args = "SELECT lid, type, author FROM lineage WHERE 1 = 1", []
        for col, v in (("author", author), ("type", type)):
            if v is not None:
                sql += f" AND {col} = ?"
                args.append(v)
        return [{"lid": r[0], "type": r[1], "author": r[2]} for r in self.db.execute(sql + " ORDER BY lid", args)]

    def has_version(self, vid: str) -> bool:
        return self.db.execute("SELECT 1 FROM version WHERE vid = ?", (vid,)).fetchone() is not None

    def version_lines(self, lid: str) -> list[dict]:
        return [self.get_version(v) for v in self.versions(lid)]

    def lineage_of(self, vid: str) -> str | None:
        row = self.db.execute("SELECT lid FROM version WHERE vid = ?", (vid,)).fetchone()
        return row[0] if row else None

    def draft_lids(self) -> list[str]:
        return [r[0] for r in self.db.execute("SELECT lid FROM draft ORDER BY lid")]

    def delete_draft(self, lid: str) -> bool:
        with self._tx():
            return self.db.execute("DELETE FROM draft WHERE lid = ?", (lid,)).rowcount > 0

    def successors(self, vid: str) -> list[str]:
        """Versions that list ``vid`` in ``prev``."""
        return [r[0] for r in self.db.execute("SELECT vid FROM version_prev WHERE prev = ? ORDER BY vid", (vid,))]

    def cited_by(self, vid: str) -> list[str]:
        """Versions that list ``vid`` in ``from`` (forks and adaptations)."""
        return [r[0] for r in self.db.execute("SELECT vid FROM version_from WHERE cite = ? ORDER BY vid", (vid,))]

    def dependencies(self, vid: str) -> list[tuple[str, str]]:
        """``(role, dep)`` rows of a version (empty for an opaque one)."""
        return [(r[0], r[1]) for r in self.db.execute("SELECT role, dep FROM version_dep WHERE vid = ? ORDER BY role, dep", (vid,))]

    def dependents(self, vid: str) -> list[str]:
        return [r[0] for r in self.db.execute("SELECT DISTINCT vid FROM version_dep WHERE dep = ? ORDER BY vid", (vid,))]

    def blobs_of(self, vid: str) -> list[str]:
        return [r[0] for r in self.db.execute("SELECT bid FROM version_blob WHERE vid = ? ORDER BY bid", (vid,))]

    def list_records(self, type: str | None = None, owner: str | None = None, include_deleted: bool = False) -> list[dict]:
        """Principal records (and advisories) in ID order."""
        out = []
        for table in ("record", "advisory"):
            sql, args = f"SELECT id FROM {table} WHERE 1 = 1", []
            if type is not None:
                if table == "record":
                    sql += " AND type = ?"
                    args.append(type)
                elif type != "advisory":
                    continue
            if owner is not None:
                sql += " AND owner = ?"
                args.append(owner)
            if not include_deleted:
                sql += " AND deleted = 0"
            out += [self.get_record(r[0]) for r in self.db.execute(sql + " ORDER BY id", args)]
        return out

    def list_relations(self, type: str, include_deleted: bool = False, **where) -> list[dict]:
        """Rows of ``publication``, ``equiv`` or ``slug`` matching the given column values."""
        cols = {
            "publication": ("owner", "vid", "lid", "at", "withdrawn", "stamp", "deleted"),
            "equiv": ("owner", "scope", "member", "canonical", "method", "profile", "decided", "stamp", "deleted"),
            "slug": ("owner", "namespace", "name", "lid", "stamp", "deleted"),
        }[type]
        bad = set(where) - set(cols)
        if bad:
            raise ValueError(f"{type} has no column {sorted(bad)}")
        sql = f"SELECT {', '.join(cols)} FROM {type} WHERE 1 = 1"
        args = []
        for k, v in where.items():
            sql += f" AND {k} = ?"
            args.append(v)
        if not include_deleted:
            sql += " AND deleted = 0"
        out = []
        for row in self.db.execute(sql + " ORDER BY 1, 2, 3", args):
            rec = {"kind": "record", "type": type}
            for n, v in zip(cols, row, strict=True):
                if n == "deleted":
                    if v:
                        rec[n] = True
                elif v is not None:
                    rec[n] = v
            out.append(rec)
        return out

    def attributes_targeting(self, lid: str | None = None, vid: str | None = None, tag: str | None = None,
                             owner: str | None = None) -> list[dict]:
        """Attribute records with a target naming the lineage, the version (any part) or the tag."""
        sql = ("SELECT DISTINCT r.id FROM record r JOIN attribute_target t ON t.attribute_id = r.id "
               "WHERE r.deleted = 0 AND (1 = 0")
        args: list = []
        for col, v in (("lid", lid), ("vid", vid), ("tag", tag)):
            if v is not None:
                sql += f" OR t.{col} = ?"
                args.append(v)
        sql += ")"
        if owner is not None:
            sql += " AND r.owner = ?"
            args.append(owner)
        return [self.get_record(r[0]) for r in self.db.execute(sql + " ORDER BY r.id", args)]

    # ---- search support (over the derived indexes) ------------------------------------------------------------------

    MARK_OPEN, MARK_CLOSE = "\x02", "\x03"  # around the matched words of a snippet; callers escape the text and turn them into markup

    def head_vids(self, type: str | None = None) -> list[str]:
        """The current version of every lineage (several for a diverged lineage), optionally of one type."""
        sql, args = "SELECT h.vid FROM lineage_head h JOIN lineage l ON l.lid = h.lid", []
        if type is not None:
            sql += " WHERE l.type = ?"
            args.append(type)
        return [r[0] for r in self.db.execute(sql + " ORDER BY h.vid", args)]

    def fts(self, match: str, *, types: Iterable[str] | None = None, limit: int = 500) -> list[dict]:
        """Keyword search of the current versions: ``{"vid", "lid", "type", "score", "snippet"}``, best first.

        ``match`` is FTS5 syntax (the caller builds it from user input; see :mod:`feed_me.search`).  Name counts most, then title,
        description and text.  ``score`` is higher for a better match.  Raises ``StoreError`` for a query FTS5 refuses."""
        sql = ("SELECT f.vid, h.lid, l.type, -bm25(version_fts, 0, 10, 5, 2, 1), snippet(version_fts, -1, ?, ?, '…', 14) "
               "FROM version_fts f JOIN lineage_head h ON h.vid = f.vid JOIN lineage l ON l.lid = h.lid WHERE version_fts MATCH ?")
        args: list = [self.MARK_OPEN, self.MARK_CLOSE, match]
        if types is not None:
            types = list(types)
            sql += f" AND l.type IN ({','.join('?' * len(types))})"
            args += types
        sql += " ORDER BY 4 DESC, f.vid LIMIT ?"
        try:
            rows = self.db.execute(sql, [*args, limit]).fetchall()
        except sqlite3.OperationalError as e:
            raise StoreError(f"bad search expression {match!r}: {e}") from e
        return [{"vid": r[0], "lid": r[1], "type": r[2], "score": r[3], "snippet": r[4]} for r in rows]

    def vids_using(self, role: str, targets: Iterable[str]) -> set[str]:
        """Versions of graphs that use any of the given ingredient (``role="ingredient"``) or equipment versions."""
        table, col = {"ingredient": ("ingredient_use", "ingredient"), "equipment": ("equipment_use", "equipment")}[role]
        out: set[str] = set()
        targets = list(targets)
        for i in range(0, len(targets), 500):
            chunk = targets[i: i + 500]
            out |= {r[0] for r in self.db.execute(
                f"SELECT DISTINCT vid FROM {table} WHERE {col} IN ({','.join('?' * len(chunk))})", chunk)}
        return out

    def ingredient_qtys(self, graph_vid: str, targets: Iterable[str]) -> list[dict]:
        """The amounts a graph version uses of any of the given ingredient versions: ``{"v", "u"}`` each."""
        targets = list(targets)
        if not targets:
            return []
        rows = self.db.execute(f"SELECT qty_v, qty_u FROM ingredient_use WHERE vid = ? AND ingredient IN ({','.join('?' * len(targets))})"
                               " ORDER BY food", [graph_vid, *targets])
        return [{"v": v, "u": u} for v, u in rows if v is not None]

    def vids_tagged(self, tag: str) -> set[str]:
        return {r[0] for r in self.db.execute("SELECT vid FROM version_tag WHERE tag = ?", (tag,))}

    def tag_counts(self, type: str = "recipe") -> dict[str, int]:
        """How many current versions of ``type`` carry each internal tag."""
        rows = self.db.execute("SELECT t.tag, count(*) FROM version_tag t JOIN lineage_head h ON h.vid = t.vid "
                               "JOIN lineage l ON l.lid = h.lid WHERE l.type = ? GROUP BY t.tag ORDER BY 2 DESC, 1", (type,))
        return dict(rows.fetchall())

    def drop_empty_lineage(self, lid: str) -> bool:
        """Forget a lineage that has no version and no draft (a draft that was never finalized and was discarded)."""
        with self._tx():
            if self.db.execute("SELECT 1 FROM version WHERE lid = ? UNION SELECT 1 FROM draft WHERE lid = ?", (lid, lid)).fetchone():
                return False
            return self.db.execute("DELETE FROM lineage WHERE lid = ?", (lid,)).rowcount > 0
