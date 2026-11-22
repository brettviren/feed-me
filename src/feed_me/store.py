"""SQLite persistence for the feed-me backend."""

import contextlib
import hashlib
import json
import re
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{1,31}$")
BLOB_RE = re.compile(r"sha256:([0-9a-f]{64})")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  name TEXT PRIMARY KEY, created TEXT NOT NULL, is_admin INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS invites (
  code_hash TEXT PRIMARY KEY, user TEXT NOT NULL, created TEXT NOT NULL,
  expires REAL NOT NULL, used INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS devices (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE,
  label TEXT, created TEXT NOT NULL, last_seen TEXT, revoked INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS entities (
  id TEXT PRIMARY KEY, type TEXT NOT NULL, owner TEXT NOT NULL, rev INTEGER NOT NULL,
  seq INTEGER NOT NULL, updated TEXT NOT NULL, modified TEXT NOT NULL,
  deleted INTEGER NOT NULL DEFAULT 0, editor TEXT NOT NULL, body TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS entities_owner ON entities(owner, seq);
CREATE INDEX IF NOT EXISTS entities_seq ON entities(seq);
CREATE TABLE IF NOT EXISTS revisions (
  id TEXT NOT NULL, rev INTEGER NOT NULL, ts TEXT NOT NULL, editor TEXT NOT NULL,
  body TEXT NOT NULL, PRIMARY KEY (id, rev));
CREATE TABLE IF NOT EXISTS grants (
  id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL, grantee TEXT NOT NULL,
  kind TEXT NOT NULL, value TEXT NOT NULL, access TEXT NOT NULL, created TEXT NOT NULL,
  UNIQUE (owner, grantee, kind, value));
CREATE TABLE IF NOT EXISTS notices (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user TEXT NOT NULL, entity TEXT NOT NULL,
  rev INTEGER NOT NULL, by TEXT NOT NULL, ts TEXT NOT NULL, kind TEXT NOT NULL,
  summary TEXT NOT NULL, seen INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS queue (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user TEXT NOT NULL, kind TEXT NOT NULL,
  payload TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', created TEXT NOT NULL,
  started TEXT, finished TEXT, result TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS blobs (
  sha TEXT PRIMARY KEY, owner TEXT NOT NULL, mime TEXT NOT NULL, size INTEGER NOT NULL,
  created TEXT NOT NULL, data BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS entity_blobs (entity TEXT NOT NULL, sha TEXT NOT NULL,
  PRIMARY KEY (entity, sha));
CREATE TABLE IF NOT EXISTS suggestions (
  entity TEXT PRIMARY KEY, type TEXT NOT NULL, slug TEXT NOT NULL, user TEXT NOT NULL, via TEXT NOT NULL,
  name TEXT NOT NULL, created TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', reviewed TEXT, doc TEXT);
CREATE TABLE IF NOT EXISTS findings (
  id INTEGER PRIMARY KEY AUTOINCREMENT, check_name TEXT NOT NULL UNIQUE, created TEXT NOT NULL,
  checked TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', next_n INTEGER NOT NULL DEFAULT 1, items TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{int(time.time() * 1000) % 1000:03d}Z"


def _hash(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def norm_code(code: str) -> str:
    return re.sub(r"[^0-9a-f]", "", code.lower())


class StoreError(Exception):
    pass


class Store:
    """One shared sqlite connection guarded by a re-entrant lock."""

    def __init__(self, path: str | Path):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, check_same_thread=False, timeout=30, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.lock = threading.RLock()
        self.db.executescript(SCHEMA)
        self._depth = 0

    # -- plumbing ---------------------------------------------------------
    @contextlib.contextmanager
    def tx(self):
        """Serialize access and group writes; nests safely."""
        with self.lock:
            if self._depth:
                self._depth += 1
                try:
                    yield self.db
                finally:
                    self._depth -= 1
                return
            self.db.execute("BEGIN IMMEDIATE")
            self._depth = 1
            try:
                yield self.db
            except BaseException:
                self._depth = 0
                self.db.execute("ROLLBACK")
                raise
            else:
                self._depth = 0
                self.db.execute("COMMIT")

    def q(self, sql: str, *args):
        with self.lock:
            return self.db.execute(sql, args).fetchall()

    def q1(self, sql: str, *args):
        with self.lock:
            return self.db.execute(sql, args).fetchone()

    def x(self, sql: str, *args):
        with self.lock:
            return self.db.execute(sql, args)

    def get_setting(self, key: str, default=None):
        r = self.q1("SELECT value FROM settings WHERE key=?", key)
        return json.loads(r["value"]) if r else default

    def set_setting(self, key: str, value) -> None:
        self.x("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               key, json.dumps(value))

    def next_seq(self) -> int:
        with self.tx():
            n = int(self.get_setting("seq", 0)) + 1
            self.set_setting("seq", n)
            return n

    def current_seq(self) -> int:
        return int(self.get_setting("seq", 0))

    # -- users ------------------------------------------------------------
    def add_user(self, name: str, admin: bool = False) -> None:
        if not NAME_RE.match(name):
            raise StoreError("user names are 2-32 chars of a-z 0-9 _ . - and start with a letter or digit")
        with self.tx():
            if self.q1("SELECT 1 FROM users WHERE name=?", name):
                raise StoreError(f"user exists: {name}")
            self.x("INSERT INTO users(name,created,is_admin) VALUES(?,?,?)", name, now_iso(), int(admin))

    def user_exists(self, name: str) -> bool:
        return bool(self.q1("SELECT 1 FROM users WHERE name=?", name))

    def users(self):
        return [dict(r) for r in self.q("SELECT * FROM users ORDER BY name")]

    def remove_user(self, name: str) -> None:
        with self.tx():
            self.x("DELETE FROM devices WHERE user=?", name)
            self.x("DELETE FROM invites WHERE user=?", name)
            self.x("DELETE FROM grants WHERE owner=? OR grantee=?", name, name)
            self.x("DELETE FROM notices WHERE user=?", name)
            self.x("DELETE FROM queue WHERE user=?", name)
            self.x("DELETE FROM users WHERE name=?", name)

    # -- invites and devices ---------------------------------------------
    def make_invite(self, user: str, ttl_hours: float = 168) -> str:
        if not self.user_exists(user):
            raise StoreError(f"no such user: {user}")
        raw = secrets.token_hex(6)
        self.x("INSERT INTO invites(code_hash,user,created,expires) VALUES(?,?,?,?)",
               _hash(raw), user, now_iso(), time.time() + ttl_hours * 3600)
        return "-".join(raw[i:i + 4] for i in (0, 4, 8))

    def consume_invite(self, user: str, code: str) -> bool:
        with self.tx():
            r = self.q1("SELECT * FROM invites WHERE code_hash=? AND user=? AND used=0",
                        _hash(norm_code(code)), user)
            if not r or r["expires"] < time.time():
                return False
            self.x("UPDATE invites SET used=1 WHERE code_hash=?", r["code_hash"])
            return True

    def add_device(self, user: str, label: str = "") -> str:
        token = "fm_" + secrets.token_urlsafe(32)
        self.x("INSERT INTO devices(user,token_hash,label,created,last_seen) VALUES(?,?,?,?,?)",
               user, _hash(token), (label or "")[:80], now_iso(), now_iso())
        return token

    def find_device(self, token: str):
        r = self.q1("SELECT * FROM devices WHERE token_hash=? AND revoked=0", _hash(token))
        return dict(r) if r else None

    def touch_device(self, dev_id: int) -> None:
        self.x("UPDATE devices SET last_seen=? WHERE id=?", now_iso(), dev_id)

    def devices(self, user: str | None = None):
        sql = "SELECT id,user,label,created,last_seen,revoked FROM devices"
        rows = self.q(sql + (" WHERE user=?" if user else "") + " ORDER BY id", *([user] if user else []))
        return [dict(r) for r in rows]

    def revoke_device(self, dev_id: int, user: str | None = None) -> bool:
        sql, args = "UPDATE devices SET revoked=1 WHERE id=?", [dev_id]
        if user:
            sql += " AND user=?"
            args.append(user)
        return self.x(sql, *args).rowcount > 0

    # -- entities -----------------------------------------------------------
    @staticmethod
    def _unpack(r) -> dict:
        body = json.loads(r["body"])
        body.update(id=r["id"], type=r["type"], owner=r["owner"], rev=r["rev"],
                    updated=r["updated"], deleted=bool(r["deleted"]))
        body["_seq"] = r["seq"]
        body["_editor"] = r["editor"]
        return body

    def get_entity(self, eid: str):
        r = self.q1("SELECT * FROM entities WHERE id=?", eid)
        return self._unpack(r) if r else None

    def entities_of(self, owner: str, types=None, since: int = 0):
        rows = self.q("SELECT * FROM entities WHERE owner=? AND seq>? ORDER BY seq", owner, since)
        out = [self._unpack(r) for r in rows]
        return [e for e in out if not types or e["type"] in types]

    def entities_of_type(self, typ: str) -> list[dict]:
        """Every stored entity of a type (deleted ones included), whoever owns it."""
        return [self._unpack(r) for r in self.q("SELECT * FROM entities WHERE type=? ORDER BY seq", typ)]

    def entities_by_ids(self, ids):
        out = []
        ids = list(ids)
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            rows = self.q(f"SELECT * FROM entities WHERE id IN ({','.join('?' * len(chunk))})", *chunk)
            out += [self._unpack(r) for r in rows]
        return out

    def put_entity(self, ent: dict, editor: str) -> dict:
        """Insert/replace an entity body; ``ent`` must carry id/type/owner/rev/updated."""
        clean = {k: v for k, v in ent.items() if not k.startswith("_")}
        eid, typ, owner, rev = clean["id"], clean["type"], clean["owner"], int(clean["rev"])
        body = {k: v for k, v in clean.items() if k not in ("id", "type", "owner", "rev", "updated", "deleted", "base")}
        text = json.dumps(body, separators=(",", ":"))
        with self.tx():
            seq = self.next_seq()
            self.x("""INSERT INTO entities(id,type,owner,rev,seq,updated,modified,deleted,editor,body)
                      VALUES(?,?,?,?,?,?,?,?,?,?)
                      ON CONFLICT(id) DO UPDATE SET rev=excluded.rev, seq=excluded.seq,
                        updated=excluded.updated, modified=excluded.modified,
                        deleted=excluded.deleted, editor=excluded.editor, body=excluded.body""",
                   eid, typ, owner, rev, seq, clean["updated"], now_iso(),
                   int(bool(clean.get("deleted"))), editor, text)
            self.x("INSERT OR REPLACE INTO revisions(id,rev,ts,editor,body) VALUES(?,?,?,?,?)",
                   eid, rev, now_iso(), editor, json.dumps(clean, separators=(",", ":")))
            self.x("DELETE FROM entity_blobs WHERE entity=?", eid)
            for sha in set(BLOB_RE.findall(text)):
                self.x("INSERT OR IGNORE INTO entity_blobs(entity,sha) VALUES(?,?)", eid, sha)
        out = dict(clean)
        out["_seq"] = seq
        return out

    def revisions(self, eid: str):
        return [dict(r) for r in self.q("SELECT id,rev,ts,editor FROM revisions WHERE id=? ORDER BY rev", eid)]

    def first_revision_time(self, eid: str) -> str | None:
        """When the first revision of an entity was stored (its creation time for older entities)."""
        r = self.q1("SELECT ts FROM revisions WHERE id=? ORDER BY rev LIMIT 1", eid)
        return r["ts"] if r else None

    def counts(self, owner: str) -> dict:
        rows = self.q("SELECT type, COUNT(*) n FROM entities WHERE owner=? AND deleted=0 GROUP BY type", owner)
        return {r["type"]: r["n"] for r in rows}

    # -- grants -------------------------------------------------------------
    def set_grant(self, owner: str, grantee: str, kind: str, value: str, access: str) -> int:
        with self.tx():
            self.x("""INSERT INTO grants(owner,grantee,kind,value,access,created) VALUES(?,?,?,?,?,?)
                      ON CONFLICT(owner,grantee,kind,value) DO UPDATE SET access=excluded.access""",
                   owner, grantee, kind, value, access, now_iso())
            r = self.q1("SELECT id FROM grants WHERE owner=? AND grantee=? AND kind=? AND value=?",
                        owner, grantee, kind, value)
            return r["id"]

    def delete_grant(self, gid: int, owner: str) -> bool:
        return self.x("DELETE FROM grants WHERE id=? AND owner=?", gid, owner).rowcount > 0

    def grants_by(self, owner: str):
        return [dict(r) for r in self.q("SELECT * FROM grants WHERE owner=? ORDER BY id", owner)]

    def grants_to(self, user: str):
        return [dict(r) for r in self.q("SELECT * FROM grants WHERE grantee IN (?, '*') AND owner<>? ORDER BY id",
                                        user, user)]

    # -- notices --------------------------------------------------------------
    def add_notice(self, user: str, entity: str, rev: int, by: str, kind: str, summary: str) -> None:
        with self.tx():
            r = self.q1("SELECT id FROM notices WHERE user=? AND entity=? AND by=? AND seen=0 AND kind=?",
                        user, entity, by, kind)
            if r:
                self.x("UPDATE notices SET rev=?, ts=?, summary=? WHERE id=?", rev, now_iso(), summary, r["id"])
            else:
                self.x("INSERT INTO notices(user,entity,rev,by,ts,kind,summary) VALUES(?,?,?,?,?,?,?)",
                       user, entity, rev, by, now_iso(), kind, summary)

    def pending_notices(self, user: str):
        return [dict(r) for r in self.q("SELECT * FROM notices WHERE user=? AND seen=0 ORDER BY id", user)]

    def ack_notices(self, user: str, ids) -> None:
        for i in ids:
            self.x("UPDATE notices SET seen=1 WHERE id=? AND user=?", int(i), user)

    # -- queue -----------------------------------------------------------------
    def enqueue(self, user: str, kind: str, payload: dict) -> int:
        cur = self.x("INSERT INTO queue(user,kind,payload,created) VALUES(?,?,?,?)",
                     user, kind, json.dumps(payload), now_iso())
        return cur.lastrowid

    def queue_items(self, status: str | None = None, user: str | None = None, limit: int = 200):
        where, args = [], []
        if status:
            where.append("status=?")
            args.append(status)
        if user:
            where.append("user=?")
            args.append(user)
        sql = "SELECT * FROM queue" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY id DESC LIMIT ?"
        out = []
        for r in self.q(sql, *args, limit):
            d = dict(r)
            d["payload"] = json.loads(d["payload"])
            d["result"] = json.loads(d["result"]) if d["result"] else None
            out.append(d)
        return out

    def claim_next(self):
        """Pop the oldest pending queue item, marking it running."""
        with self.tx():
            r = self.q1("SELECT * FROM queue WHERE status='pending' ORDER BY id LIMIT 1")
            if not r:
                return None
            self.x("UPDATE queue SET status='running', started=? WHERE id=?", now_iso(), r["id"])
            d = dict(r)
            d["payload"] = json.loads(d["payload"])
            return d

    def finish(self, qid: int, ok: bool, result=None, error: str | None = None) -> None:
        self.x("UPDATE queue SET status=?, finished=?, result=?, error=? WHERE id=?",
               "done" if ok else "failed", now_iso(), json.dumps(result) if result is not None else None, error, qid)

    def retry(self, qid: int | None = None) -> int:
        if qid is None:
            return self.x("UPDATE queue SET status='pending', error=NULL WHERE status IN ('failed','running')").rowcount
        return self.x("UPDATE queue SET status='pending', error=NULL WHERE id=?", qid).rowcount

    def clear_queue(self, done_only: bool = True) -> int:
        sql = "DELETE FROM queue WHERE status IN ('done','failed')" if done_only else "DELETE FROM queue"
        return self.x(sql).rowcount

    # -- catalog suggestions -------------------------------------------------------
    def suggestion(self, entity: str):
        r = self.q1("SELECT * FROM suggestions WHERE entity=?", entity)
        return dict(r) if r else None

    def suggestions(self, status: str | None = "pending"):
        sql = "SELECT * FROM suggestions" + (" WHERE status=?" if status else "") + " ORDER BY created, entity"
        return [dict(r) for r in self.q(sql, *([status] if status else []))]

    def put_suggestion(self, entity: str, typ: str, slug: str, user: str, via: str, name: str) -> None:
        """Queue (or refresh, while still pending) a suggestion; decided ones are left alone."""
        self.x("""INSERT INTO suggestions(entity,type,slug,user,via,name,created) VALUES(?,?,?,?,?,?,?)
                  ON CONFLICT(entity) DO UPDATE SET type=excluded.type, slug=excluded.slug, user=excluded.user,
                    via=excluded.via, name=excluded.name WHERE suggestions.status='pending'""",
               entity, typ, slug, user, via, name, now_iso())

    def withdraw_suggestion(self, entity: str) -> bool:
        return self.x("DELETE FROM suggestions WHERE entity=? AND status='pending'", entity).rowcount > 0

    def decide_suggestion(self, entity: str, status: str, doc: str | None = None, slug: str | None = None) -> None:
        self.x("UPDATE suggestions SET status=?, reviewed=?, doc=COALESCE(?, doc), slug=COALESCE(?, slug) WHERE entity=?",
               status, now_iso(), doc, slug, entity)

    # -- doctor findings ---------------------------------------------------------------
    @staticmethod
    def _finding(r) -> dict:
        d = dict(r)
        d["items"] = json.loads(d["items"])
        return d

    def finding(self, ident: int | str):
        """A finding by its number or by the name of its check."""
        col = "id" if isinstance(ident, int) else "check_name"
        r = self.q1(f"SELECT * FROM findings WHERE {col}=?", ident)
        return self._finding(r) if r else None

    def findings(self, status: str | None = None) -> list[dict]:
        sql = "SELECT * FROM findings" + (" WHERE status=?" if status else "") + " ORDER BY id"
        return [self._finding(r) for r in self.q(sql, *([status] if status else []))]

    def save_finding(self, check: str, items: list[dict], status: str, next_n: int, checked: bool = True) -> int:
        """Create or replace the one finding of a check.  ``checked`` stamps the time the check last ran."""
        with self.tx():
            self.x("""INSERT INTO findings(check_name,created,checked,status,next_n,items) VALUES(?,?,?,?,?,?)
                      ON CONFLICT(check_name) DO UPDATE SET status=excluded.status, next_n=excluded.next_n, items=excluded.items"""
                   + (", checked=excluded.checked" if checked else ""),
                   check, now_iso(), now_iso(), status, next_n, json.dumps(items))
            return self.q1("SELECT id FROM findings WHERE check_name=?", check)["id"]

    # -- blobs ---------------------------------------------------------------------
    def put_blob(self, owner: str, data: bytes, mime: str) -> str:
        sha = hashlib.sha256(data).hexdigest()
        self.x("INSERT OR IGNORE INTO blobs(sha,owner,mime,size,created,data) VALUES(?,?,?,?,?,?)",
               sha, owner, mime, len(data), now_iso(), data)
        return sha

    def get_blob(self, sha: str):
        return self.q1("SELECT * FROM blobs WHERE sha=?", sha)

    def blob_entities(self, sha: str):
        return [r["entity"] for r in self.q("SELECT entity FROM entity_blobs WHERE sha=?", sha)]
