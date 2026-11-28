"""sqlite storage for feed-me objects.

The store holds exactly what schema/sql/feed-me.sql describes and enforces the identity rules at the door: a version is
stored only if it validates, its ID is the hash of its body, and it matches its lineage.  Every object comes back as the
same JSON it went in as (docs/design/schema.md section 9).
"""

import base64
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from . import schema
from .canon import bid_of, canonical_bytes
from .indexing import index_rows, search_text
from .problem import Problem
from .validate import validate_line

PRINCIPAL_TYPES = ("user", "kitchen", "catalog", "store", "shopping_list", "session", "share_grant", "attribute")
COMMON = ("kind", "id", "type", "owner", "created", "stamp", "deleted")
COLLECTIONS = {
    "kitchen": ("members", "equipment", "supply"),
    "catalog": ("items",),
    "shopping_list": ("sources", "items"),
    "session": ("events", "notes"),
}
DERIVED_TABLES = (
    "version_prev", "version_from", "version_dep", "version_blob", "version_tag", "version_edge",
    "ingredient_use", "equipment_use",
)


class StoreError(ValueError):
    """An object was refused.  ``problems`` lists why, when it failed validation."""

    def __init__(self, message: str, problems: list[Problem] | None = None):
        super().__init__(message)
        self.problems = problems or []


def _dumps(v) -> str:
    return json.dumps(v, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class Store:
    def __init__(self, path: str | Path = ":memory:"):
        self.db = sqlite3.connect(str(path))
        self.db.execute("PRAGMA foreign_keys = ON")
        have = self.db.execute("SELECT 1 FROM sqlite_master WHERE name = 'meta'").fetchone()
        if not have:
            self.db.executescript(schema.sql_script())
            self.db.commit()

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

    def _check(self, obj: dict, kind: str) -> None:
        if not isinstance(obj, dict) or obj.get("kind") != kind:
            raise StoreError(f"expected an object of kind {kind}")
        problems = validate_line(obj)
        if problems:
            raise StoreError("; ".join(str(p) for p in problems), problems)

    # ---- versions --------------------------------------------------------------------------------------------

    def put_version(self, line: dict) -> bool:
        """Store a version line.  Returns False if it was already stored (storing is idempotent)."""
        self._check(line, "version")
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
        self._check(rec, "record")
        t = rec["type"]
        with self._tx():
            if t in PRINCIPAL_TYPES:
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
                self._index(vid, json.loads(bytes(body)))
