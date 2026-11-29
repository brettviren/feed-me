"""Accounts, devices, invites, approvals and notices: who is asking, and what their device may do (docs/design/id-auth.md).

This is the authenticator the protocol layer calls.  The data rules (who may read a version, who may write a kitchen) stay in
:mod:`sharing` and :mod:`kitchens`; they take an *account's uids* as the actor and do not know about devices or tokens.

The state lives in the backend-only tables of ``schema/sql/auth.sql``.  Time comes from the :class:`Env`, so expiry and rate limits
are testable; codes are hashed with an HMAC under a secret that is kept outside the database (:meth:`Auth.for_store`).

Words used here: an **invite** is a one-time code with a purpose; redeeming it either enrolls a device (``device``, ``register``) or
asks an owner for something (``introduction``, ``kitchen``).  An **approval** is that ask.  A **notice** is a line in an account's
log that its devices poll.  A **principal** is what a valid token authenticates: an account, a device and its scope.
"""

import hashlib
import hmac
import json
import os
import re
import secrets
from dataclasses import dataclass, field
from pathlib import Path

from . import contacts, kitchens
from .env import Env
from .store import Store

TYPED_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no I, O, 0 or 1
TYPED_LEN = 10  # 50 bits
LONG_PREFIX = "fmi_"
SCOPES = ("view", "cook", "full")
_RANK = {s: i for i, s in enumerate(SCOPES)}
PURPOSES = ("device", "introduction", "kitchen", "register")
DEFAULT_CAPABILITIES = {"publish": True, "public_share": True, "invite_user": False, "llm": False}

# the least scope that may do each thing; "kitchen" actions also need a cook device to be bound to that kitchen
ACTION_MIN = {
    "read": "view", "annotate": "cook", "kitchen": "cook",
    "replicate": "full", "publish": "full", "grant": "full", "contact": "full", "invite": "full", "device-admin": "full",
    "approve": "full", "kitchen-admin": "full", "export": "full", "delete-account": "full", "llm": "full", "blob-upload": "full",
}


class AuthError(Exception):
    """Something the protocol answers with an HTTP-style status: 400 bad request, 401 unauthorized, 403 forbidden (``reason`` says why:
    ``scope``, ``kitchen``, ``capability``, ``pending-approval``, ``step-up-required``, ``bad-code``, ``verification``), 404, 409, 429."""

    def __init__(self, status: int, reason: str, message: str = "", retry_after: int | None = None):
        super().__init__(message or reason)
        self.status, self.reason, self.retry_after = status, reason, retry_after


@dataclass
class Policy:
    """The knobs of docs/design/id-auth.md Q10 and Q12 (a configuration file will set them; the defaults are the ratified ones)."""

    registration: str = "invite"  # "open": anyone may register a new account
    typed_ttl: int = 15 * 60  # self-serve typed codes
    long_ttl: int = 24 * 3600
    admin_ttl: int = 7 * 24 * 3600
    token_idle_days: int = 90  # a device that is not used for this long stops working
    approval: bool = True  # a device enrolled with a code an account issued waits for that account to approve it
    admin_approval: bool = False  # ... and with a code the admin issued
    invites_per_user: int = 0  # `register` invites an account may issue (0: only the admin invites newcomers)
    fail_limit: int = 8  # failed redemptions per target, and per address, in the window
    fail_window: int = 900
    scan_ttl: int = 600
    share_ttl: int = 7 * 24 * 3600  # the longest an introduction, kitchen or newcomer invitation may live (the issuer approves each use)


@dataclass(frozen=True)
class Principal:
    account: str  # the primary uid
    handle: str
    uids: frozenset
    device: str
    scope: str
    kitchen: str | None
    capabilities: dict = field(default_factory=dict, compare=False)


@dataclass
class Invite:
    code: str  # shown once; only its hash is kept
    id: str
    purpose: str
    kind: str
    expires: str
    handle: str | None = None


@dataclass
class Enrollment:
    device: str
    state: str  # active | pending
    account: str  # the primary uid
    handle: str
    scope: str
    kitchen: str | None
    uids: list
    approval: str | None = None
    check: str | None = None


def sha256_hex(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def credential() -> tuple[str, str]:
    """A new device token and its hash.  The device makes both; only the hash goes to the backend (id-auth 5.1)."""
    token = "fm_" + secrets.token_urlsafe(32)
    return token, sha256_hex(token)


def check_string(a: str, b: str) -> str:
    """Four digits both screens can show for a pending approval: from public values, so the new device computes the same one."""
    return f"{int(sha256_hex(f'{a}:{b}')[:8], 16) % 10000:04d}"


def _norm(code: str) -> str:
    code = code.strip()
    return code if code.startswith(LONG_PREFIX) else re.sub(r"[^A-Za-z0-9]", "", code).upper()


def _typed() -> str:
    raw = "".join(secrets.choice(TYPED_ALPHABET) for _ in range(TYPED_LEN))
    return f"{raw[:5]}-{raw[5:]}"


class Auth:
    def __init__(self, store: Store, env: Env, secret: bytes | None = None, policy: Policy | None = None):
        self.store, self.env, self.policy = store, env, policy or Policy()
        self.db = store.db
        self._secret = secret

    @classmethod
    def for_store(cls, store: Store, env: Env, policy: Policy | None = None) -> "Auth":
        """An authenticator whose code-hashing secret is the file ``<database>.secret`` (made on first use, readable only by its
        owner) or, for a database in memory, a secret that lives as long as the process."""
        return cls(store, env, None, policy)

    @property
    def secret(self) -> bytes:
        if self._secret is None:
            path = None if self.store.path is None else Path(str(self.store.path) + ".secret")
            if path is not None and path.exists():
                self._secret = path.read_bytes()
            else:
                self._secret = secrets.token_bytes(32)
                if path is not None:
                    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    with os.fdopen(fd, "wb") as f:
                        f.write(self._secret)
        return self._secret

    def _hash_code(self, code: str) -> str:
        return hmac.new(self.secret, _norm(code).encode(), hashlib.sha256).hexdigest()

    # ---- the backend ---------------------------------------------------------------------------------------------------

    def backend_id(self) -> str:
        """Minted on first use and kept: what a device records at enrollment and checks on every URL it uses (id-auth 5.3)."""
        row = self.db.execute("SELECT value FROM meta WHERE key = 'backend_id'").fetchone()
        if row:
            return row[0]
        bid = self.env.uuid()
        self.store._set_meta("backend_id", bid)
        return bid

    def ping(self) -> dict:
        """What anyone may learn (id-auth 11.1): nothing private."""
        p = self.policy
        return {"name": "feed-me", "backend_id": self.backend_id(), "registration": p.registration, "schemes": ["Bearer"],
                "scopes": list(SCOPES), "purposes": list(PURPOSES),
                "ttl": {"typed": p.typed_ttl, "long": p.long_ttl, "admin": p.admin_ttl}, "time": self.env.now()}

    # ---- accounts -------------------------------------------------------------------------------------------------------

    def account(self, uid: str) -> dict | None:
        """The account that owns ``uid`` (primary or alias), or ``None``."""
        row = self.db.execute(
            "SELECT a.uid, a.handle, a.registered, a.capabilities, a.quota, a.deleted FROM account a JOIN account_uid u ON u.account = a.uid WHERE u.uid = ?",
            (uid,)).fetchone()
        if row is None:
            return None
        return {"uid": row[0], "handle": row[1], "registered": row[2], "capabilities": json.loads(row[3]), "quota": json.loads(row[4]),
                "deleted": bool(row[5]), "uids": self.uids_of(row[0])}

    def by_handle(self, handle: str) -> dict | None:
        row = self.db.execute("SELECT uid FROM account WHERE handle = ? AND deleted = 0", (handle.strip().lower(),)).fetchone()
        return self.account(row[0]) if row else None

    def accounts(self) -> list[dict]:
        return [self.account(r[0]) for r in self.db.execute("SELECT uid FROM account WHERE deleted = 0 ORDER BY handle")]

    def uids_of(self, uid: str) -> frozenset:
        """Every uid the account that owns ``uid`` owns.  A uid with no account is only itself, so libraries that never enrolled work."""
        row = self.db.execute("SELECT account FROM account_uid WHERE uid = ?", (uid,)).fetchone()
        if row is None:
            return frozenset({uid})
        return frozenset(r[0] for r in self.db.execute("SELECT uid FROM account_uid WHERE account = ?", (row[0],)))

    def primary_of(self, uid: str) -> str:
        row = self.db.execute("SELECT account FROM account_uid WHERE uid = ?", (uid,)).fetchone()
        return row[0] if row else uid

    def can(self, uid: str, capability: str) -> bool:
        """An account's capability (publish, llm, invite_user, public_share).  A uid with no account has them all: it is a library that
        never enrolled, and the capabilities are the admin's policy for accounts."""
        acct = self.account(uid)
        if acct is None:
            return True
        return bool({**DEFAULT_CAPABILITIES, **acct["capabilities"]}.get(capability))

    def set_capability(self, handle: str, name: str, value) -> None:
        acct = self._need_account(handle)
        caps = {**acct["capabilities"], name: value}
        with self.db:
            self.db.execute("UPDATE account SET capabilities = ? WHERE uid = ?", (json.dumps(caps), acct["uid"]))

    def set_quota(self, handle: str, name: str, per_day: int) -> None:
        acct = self._need_account(handle)
        with self.db:
            self.db.execute("UPDATE account SET quota = ? WHERE uid = ?", (json.dumps({**acct["quota"], name: per_day}), acct["uid"]))

    def _need_account(self, handle: str) -> dict:
        acct = self.by_handle(handle)
        if acct is None:
            raise AuthError(404, "not-found", f"no account {handle!r}")
        return acct

    def _seen_as_author(self, uid: str) -> bool:
        return bool(self.store.lineages(author=uid))

    def _new_account(self, uid: str, handle: str, *, vetted: bool) -> None:
        """Bind a uid and a handle to a new account.  ``vetted``: the admin issued the code, so a uid that has authored on this backend
        before (never enrolled) may be taken; on open registration it may not (id-auth 6.3)."""
        if not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", uid):
            raise AuthError(400, "bad-request", "a uid is a version 4 UUID")
        if self.account(uid) is not None:
            raise AuthError(409, "conflict", "that uid belongs to an account")
        if self._seen_as_author(uid) and not vetted:
            raise AuthError(409, "conflict", "that uid has authored here before")
        handle = handle.strip().lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,31}", handle):
            raise AuthError(400, "bad-request", "a handle is 1 to 32 letters, digits, '.', '_' or '-'")
        if self.by_handle(handle) is not None:
            raise AuthError(409, "conflict", "that handle is taken")
        now = self.env.now()
        with self.db:
            self.db.execute("INSERT INTO account (uid, handle, registered) VALUES (?,?,?)", (uid, handle, now))
            self.db.execute("INSERT INTO account_uid VALUES (?,?,?)", (uid, uid, now))
        user = self.store.get_record(uid)
        if user is None:
            self.store.put_record({"kind": "record", "type": "user", "id": uid, "owner": uid, "created": now, "stamp": self.env.stamp(),
                                   "handle": handle})
        elif user.get("handle") != handle:
            self.store.put_record({**user, "handle": handle, "stamp": self.env.stamp()})

    def remove_account(self, handle: str) -> None:
        """The admin removes an account: its devices stop working, and its user record becomes a tombstoned principal whose uid
        still resolves (so authorship in existing versions stays valid, `identity.md` 6)."""
        acct = self._need_account(handle)
        with self.db:
            self.db.execute("UPDATE device SET state = 'revoked' WHERE account = ?", (acct["uid"],))
            self.db.execute("UPDATE account SET deleted = 1 WHERE uid = ?", (acct["uid"],))
            self.db.execute("UPDATE invite SET state = 'cancelled' WHERE (issuer = ? OR account = ?) AND state = 'open'",
                            (acct["uid"], acct["uid"]))
        for u in acct["uids"]:
            rec = self.store.get_record(u)
            if rec is not None and rec["type"] == "user":
                self.store.put_record({"kind": "record", "type": "user", "id": u, "owner": u, "created": rec["created"],
                                       "stamp": self.env.stamp(), "handle": f"deleted-{u[:8]}", "retired": True})
        for c in contacts.contacts(self.store, acct["uid"]):
            contacts.remove(self.store, self.env, acct["uid"], c["other"])
        self.notify(acct["uid"], "account-removed")

    # ---- codes and rate limits ------------------------------------------------------------------------------------------

    def _rate_check(self, target: str, address: str) -> None:
        cutoff = self.env.offset(-self.policy.fail_window)
        with self.db:
            self.db.execute("DELETE FROM auth_failure WHERE at < ?", (cutoff,))
        limit = self.policy.fail_limit
        by_target = self.db.execute("SELECT COUNT(*) FROM auth_failure WHERE target = ?", (target,)).fetchone()[0]
        by_address = self.db.execute("SELECT COUNT(*) FROM auth_failure WHERE address = ?", (address,)).fetchone()[0]
        if by_target >= limit or (address and by_address >= limit):
            raise AuthError(429, "rate-limited", "too many attempts, try later", retry_after=self.policy.fail_window)

    def _fail(self, target: str, address: str) -> AuthError:
        with self.db:
            self.db.execute("INSERT INTO auth_failure VALUES (?,?,?)", (target, address, self.env.now()))
        return AuthError(403, "bad-code", "unknown account or bad or expired code")

    def _find_invite(self, code: str, handle: str | None, address: str, purposes) -> dict:
        """The open invite a code names, or a failure that does not say which part was wrong.  Typed codes are redeemed with the
        handle they were issued for, and that handle is the rate-limit target; long codes are not guessable (id-auth 8.5)."""
        norm = _norm(code or "")
        typed = not norm.startswith(LONG_PREFIX)
        target = (handle or "").strip().lower() if typed else "-"
        self._rate_check(target, address)
        row = self.db.execute("SELECT id, purpose, issuer, account, kind, scope, kitchen, role, until, selector, handle, expires, state "
                              "FROM invite WHERE code_hash = ?", (self._hash_code(code),)).fetchone()
        names = ("id", "purpose", "issuer", "account", "kind", "scope", "kitchen", "role", "until", "selector", "handle", "expires", "state")
        inv = dict(zip(names, row, strict=True)) if row else None
        if (inv is None or inv["purpose"] not in purposes or inv["state"] != "open" or inv["expires"] < self.env.now()
                or (typed and inv["handle"] != target)):
            raise self._fail(target, address)
        inv["selector"] = json.loads(inv["selector"]) if inv["selector"] else None
        return inv

    def _make_invite(self, purpose: str, issuer: str | None, kind: str, ttl: int, **cols) -> Invite:
        now_id = self.env.uuid()
        for _ in range(8):
            code = _typed() if kind == "typed" else LONG_PREFIX + secrets.token_urlsafe(16)
            try:
                with self.db:
                    self.db.execute(
                        "INSERT INTO invite (id, purpose, issuer, account, code_hash, kind, scope, kitchen, role, until, selector, handle, created, expires, state) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'open')",
                        (now_id, purpose, issuer, cols.get("account"), self._hash_code(code), kind, cols.get("scope"), cols.get("kitchen"),
                         cols.get("role"), cols.get("until"), json.dumps(cols["selector"]) if cols.get("selector") else None, cols.get("handle"),
                         self.env.now(), self.env.offset(ttl)))
                return Invite(code, now_id, purpose, kind, self.env.offset(ttl), cols.get("handle"))
            except Exception as e:  # a hash collision is astronomically unlikely, but a retry is free
                if "UNIQUE" not in str(e):
                    raise
        raise AuthError(500, "internal", "could not make a code")

    # ---- invites ------------------------------------------------------------------------------------------------------

    def admin_invite(self, handle: str, *, kind: str = "typed", ttl: int | None = None, scope: str = "full", kitchen: str | None = None) -> Invite:
        """The admin's invite (``feed-me user add`` and ``user invite``): to create the account ``handle`` if there is none, else to add a device to it."""
        handle = handle.strip().lower()
        acct = self.by_handle(handle)
        ttl = min(ttl or self.policy.admin_ttl, self.policy.admin_ttl)
        if acct is None:
            if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,31}", handle):
                raise AuthError(400, "bad-request", "a handle is 1 to 32 letters, digits, '.', '_' or '-'")
            return self._make_invite("register", None, kind, ttl, handle=handle, scope=scope, kitchen=kitchen)
        self._check_device_scope(acct["uid"], acct["uids"], scope, kitchen)
        return self._make_invite("device", None, kind, ttl, account=acct["uid"], handle=handle, scope=scope, kitchen=kitchen)

    def _check_device_scope(self, account: str, uids, scope: str, kitchen: str | None) -> None:
        if scope not in SCOPES:
            raise AuthError(400, "bad-request", f"unknown scope {scope!r}")
        if scope == "cook":
            k = kitchens.kitchen(self.store, kitchen)
            if k is None or kitchens.role_of(k, uids, self.env.now()) is None:
                raise AuthError(400, "bad-request", "a cook device is bound to a kitchen the account is a member of")
        elif kitchen is not None:
            raise AuthError(400, "bad-request", "only a cook device is bound to a kitchen")

    def create_invite(self, p: Principal, purpose: str, *, kind: str = "typed", ttl: int | None = None, kitchen: str | None = None,
                      role: str = "guest", until: str | None = None, selector: dict | None = None, scope: str = "full",
                      for_handle: str | None = None, confirmation=None) -> Invite:
        """An account's invite.  ``confirmation`` is the step-up a device invite needs (see :meth:`step_up`)."""
        self.require(p, "invite")
        if purpose not in PURPOSES or kind not in ("typed", "long"):
            raise AuthError(400, "bad-request", "unknown purpose or kind")
        if purpose == "device":
            ceiling = self.policy.typed_ttl if kind == "typed" else self.policy.long_ttl
            ttl = min(ttl or ceiling, ceiling)
        else:
            ttl = min(ttl or self.policy.long_ttl, self.policy.share_ttl)
        cols: dict = {"handle": p.handle}
        if purpose == "device":
            self._check_device_scope(p.account, p.uids, scope, kitchen)
            self._consume_step_up(p, "invite-device", confirmation)
            cols.update(account=p.account, scope=scope, kitchen=kitchen)
        elif purpose == "introduction":
            if selector is not None and not isinstance(selector, dict):
                raise AuthError(400, "bad-request", "a selector is an object")
            cols.update(selector=selector)
        elif purpose == "kitchen":
            k = kitchens.kitchen(self.store, kitchen)
            if k is None or kitchens.role_of(k, p.uids, self.env.now()) != "owner":
                raise AuthError(403, "kitchen", "only an owner of a kitchen invites to it")
            if role not in kitchens.ROLES:
                raise AuthError(400, "bad-request", f"unknown role {role!r}")
            cols.update(kitchen=kitchen, role=role, until=until)
        else:  # register
            if not self.can(p.account, "invite_user") or self.policy.invites_per_user <= 0:
                raise AuthError(403, "capability", "this account may not invite newcomers")
            n = self.db.execute("SELECT COUNT(*) FROM invite WHERE issuer = ? AND purpose = 'register' AND state != 'cancelled'",
                                (p.account,)).fetchone()[0]
            if n >= self.policy.invites_per_user:
                raise AuthError(403, "capability", "this account has used its invitations")
            if not for_handle:
                raise AuthError(400, "bad-request", "a newcomer's invitation names the handle they will use")
            cols.update(handle=for_handle.strip().lower(), scope="full")
        inv = self._make_invite(purpose, p.account, kind, ttl, **cols)
        self.notify(p.account, "invite-minted", subject=inv.id, purpose=purpose)
        return inv

    def invites(self, p: Principal) -> list[dict]:
        self.require(p, "invite")
        rows = self.db.execute("SELECT id, purpose, kind, kitchen, role, until, created, expires, state FROM invite WHERE issuer = ? "
                               "ORDER BY created, id", (p.account,)).fetchall()
        return [dict(zip(("id", "purpose", "kind", "kitchen", "role", "until", "created", "expires", "state"), r, strict=True)) for r in rows]

    def cancel_invite(self, p: Principal, invite_id: str) -> None:
        self.require(p, "invite")
        with self.db:
            n = self.db.execute("UPDATE invite SET state = 'cancelled' WHERE id = ? AND issuer = ? AND state = 'open'",
                                (invite_id, p.account)).rowcount
        if not n:
            raise AuthError(404, "not-found", "no such open invitation of yours")
        self.notify(p.account, "invite-cancelled", subject=invite_id)

    # ---- enrollment -----------------------------------------------------------------------------------------------------

    def enroll(self, *, code: str, uid: str | None, device_id: str, label: str, cred_hash: str, handle: str | None = None,
               device_key: str | None = None, address: str = "") -> Enrollment:
        """Redeem a ``device`` or ``register`` code from a device that has no credential yet (id-auth 5.1, 6.2).

        Idempotent: the same code, device ID and credential hash succeed again (a dropped response must not strand the user).  The
        device is ``active`` or, when its issuer is to approve it, ``pending``.  ``uid`` is the uid the device already uses; a device
        with none adopts the account's primary.
        """
        if not re.fullmatch(r"[0-9a-f]{64}", cred_hash or ""):
            raise AuthError(400, "bad-request", "cred_hash is a SHA-256 in hex")
        have = self._device_row(device_id)
        if have is not None and have["cred_hash"] == cred_hash and have["invite"] and self._invite_hash_matches(have["invite"], code):
            return self._enrollment(have)
        inv = self._find_invite(code, handle, address, ("device", "register"))
        if self.db.execute("SELECT 1 FROM device WHERE id = ? OR cred_hash = ?", (device_id, cred_hash)).fetchone():
            raise AuthError(409, "conflict", "that device ID or credential is already enrolled")
        vetted = inv["issuer"] is None
        if inv["purpose"] == "register":
            if uid is None:
                raise AuthError(400, "bad-request", "a new account needs the uid the device already uses")
            self._new_account(uid, inv["handle"], vetted=vetted)
            account, claim = uid, None
        else:
            account = inv["account"]
            acct = self.account(account)
            if acct is None or acct["deleted"]:
                raise self._fail(inv["handle"] or "-", address)
            claim = None
            if uid is not None and uid not in acct["uids"]:
                other = self.account(uid)
                if other is not None or (self._seen_as_author(uid) and not vetted):
                    raise AuthError(409, "conflict", "that uid belongs to another account")
                claim = uid
        scope, kitchen = inv["scope"] or "full", inv["kitchen"]
        needs_ok = self.policy.admin_approval if vetted else self.policy.approval
        state = "pending" if needs_ok else "active"
        now = self.env.now()
        with self.db:
            self.db.execute("UPDATE invite SET state = 'used' WHERE id = ?", (inv["id"],))
            self.db.execute(
                "INSERT INTO device (id, account, label, scope, kitchen, cred_hash, key, created, last_seen, expires, state, claim_uid, invite) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (device_id, account, (label or "device")[:80], scope, kitchen, cred_hash, device_key, now, now,
                 self.env.offset(self.policy.token_idle_days * 86400), state, claim, inv["id"]))
        approval = check = None
        if state == "active":
            self._apply_claim(account, claim)
            if inv["purpose"] == "register" and inv["issuer"]:
                contacts.form(self.store, self.env, inv["issuer"], account, "code")
            self.notify(account, "device-added", subject=device_id, label=label or "device")
        else:
            check = check_string(device_id, cred_hash)
            approval = self._approval("device", device_id, inv["issuer"] or "", check,
                                      {"device": device_id, "label": label, "register_by": inv["issuer"] if inv["purpose"] == "register" else None})
            if inv["issuer"]:
                self.notify(inv["issuer"], "approval-needed", subject=approval, about="device", label=label or "device", check=check)
        return self._enrollment(self._device_row(device_id), approval, check)

    def register_open(self, *, uid: str, handle: str, device_id: str, label: str, cred_hash: str, device_key: str | None = None) -> Enrollment:
        """A newcomer registers with no code, when the backend is configured for open registration (off by default)."""
        if self.policy.registration != "open":
            raise AuthError(403, "bad-code", "registration is by invitation only")
        self._new_account(uid, handle, vetted=False)
        now = self.env.now()
        with self.db:
            self.db.execute(
                "INSERT INTO device (id, account, label, scope, kitchen, cred_hash, key, created, last_seen, expires, state) "
                "VALUES (?,?,?,?,?,?,?,?,?,?, 'active')",
                (device_id, uid, (label or "device")[:80], "full", None, cred_hash, device_key, now, now,
                 self.env.offset(self.policy.token_idle_days * 86400)))
        return self._enrollment(self._device_row(device_id))

    def _invite_hash_matches(self, invite_id: str, code: str) -> bool:
        row = self.db.execute("SELECT code_hash FROM invite WHERE id = ?", (invite_id,)).fetchone()
        return bool(row) and hmac.compare_digest(row[0], self._hash_code(code))

    def _apply_claim(self, account: str, uid: str | None) -> None:
        if uid:
            with self.db:
                self.db.execute("INSERT OR IGNORE INTO account_uid VALUES (?,?,?)", (uid, account, self.env.now()))

    def _device_row(self, device_id: str) -> dict | None:
        row = self.db.execute("SELECT id, account, label, scope, kitchen, cred_hash, key, created, last_seen, expires, state, claim_uid, invite "
                              "FROM device WHERE id = ?", (device_id,)).fetchone()
        return self._device_dict(row)

    @staticmethod
    def _device_dict(row) -> dict | None:
        names = ("id", "account", "label", "scope", "kitchen", "cred_hash", "key", "created", "last_seen", "expires", "state", "claim_uid", "invite")
        return dict(zip(names, row, strict=True)) if row else None

    def _enrollment(self, dev: dict, approval: str | None = None, check: str | None = None) -> Enrollment:
        acct = self.account(dev["account"])
        if dev["state"] == "pending" and approval is None:
            row = self.db.execute("SELECT id, check_text FROM approval WHERE subject = 'device' AND requester = ? ORDER BY created DESC",
                                  (dev["id"],)).fetchone()
            approval, check = (row[0], row[1]) if row else (None, None)
        return Enrollment(dev["id"], dev["state"], acct["uid"], acct["handle"], dev["scope"], dev["kitchen"], sorted(acct["uids"]), approval, check)

    def enroll_status(self, device_id: str, token: str) -> Enrollment:
        """A device polls for the answer to its enrollment.  The token proves it is the device that asked."""
        dev = self._device_row(device_id)
        if dev is None or not hmac.compare_digest(dev["cred_hash"], sha256_hex(token)):
            raise AuthError(401, "unauthorized", "unknown device or credential")
        if dev["state"] == "revoked":
            raise AuthError(401, "unauthorized", "this device was refused or revoked")
        return self._enrollment(dev)

    # ---- authentication ---------------------------------------------------------------------------------------------------

    def authenticate(self, token: str | None) -> Principal:
        """The principal a token stands for.  A pending device is refused with ``403 pending-approval`` (it may poll
        :meth:`enroll_status`); a revoked, expired or unknown token is ``401``.  A good use slides the expiry forward."""
        if not token:
            raise AuthError(401, "unauthorized", "authentication required")
        row = self.db.execute("SELECT id, account, label, scope, kitchen, cred_hash, key, created, last_seen, expires, state, claim_uid, invite "
                              "FROM device WHERE cred_hash = ?", (sha256_hex(token),)).fetchone()
        dev = self._device_dict(row)
        if dev is None or dev["state"] == "revoked":
            raise AuthError(401, "unauthorized", "invalid or revoked token")
        acct = self.account(dev["account"])
        now = self.env.now()
        if acct is None or acct["deleted"] or (dev["expires"] and dev["expires"] < now):
            raise AuthError(401, "unauthorized", "invalid or expired token")
        if dev["state"] == "pending":
            raise AuthError(403, "pending-approval", "this device is waiting to be approved")
        with self.db:
            self.db.execute("UPDATE device SET last_seen = ?, expires = ? WHERE id = ?",
                            (now, self.env.offset(self.policy.token_idle_days * 86400), dev["id"]))
        return Principal(acct["uid"], acct["handle"], acct["uids"], dev["id"], dev["scope"], dev["kitchen"],
                         {**DEFAULT_CAPABILITIES, **acct["capabilities"]})

    # ---- authorization ----------------------------------------------------------------------------------------------------

    def allowed(self, p: Principal, action: str, kitchen: str | None = None) -> bool:
        """May this device do ``action``?  A cook device may do kitchen actions only in its own kitchen."""
        need = ACTION_MIN.get(action)
        if need is None or _RANK[p.scope] < _RANK[need]:
            return False
        if action == "kitchen" and p.scope == "cook":
            return kitchen is not None and kitchen == p.kitchen
        return True

    def require(self, p: Principal, action: str, kitchen: str | None = None) -> None:
        if ACTION_MIN.get(action) is None:
            raise AuthError(400, "bad-request", f"unknown action {action!r}")
        if not self.allowed(p, action, kitchen):
            reason = "kitchen" if (p.scope == "cook" and action == "kitchen") else "scope"
            raise AuthError(403, reason, f"this device may not {action}" + (" in that kitchen" if reason == "kitchen" else ""))

    def require_capability(self, p: Principal, name: str) -> None:
        if not self.can(p.account, name):
            raise AuthError(403, "capability", f"this account may not use {name}")

    def charge(self, p: Principal, name: str, n: int = 1) -> int:
        """Count ``n`` uses of a costly thing today against the account's quota; 429 when over.  Returns today's total."""
        acct = self.account(p.account)
        limit = acct["quota"].get(name)
        day = self.env.now()[:10]
        row = self.db.execute("SELECT n FROM usage WHERE account = ? AND name = ? AND day = ?", (p.account, name, day)).fetchone()
        used = (row[0] if row else 0) + n
        if limit is not None and used > limit:
            raise AuthError(429, "quota", f"the daily limit for {name} is {limit}", retry_after=86400)
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO usage VALUES (?,?,?,?)", (p.account, name, day, used))
        return used

    # ---- devices --------------------------------------------------------------------------------------------------------

    def devices(self, p: Principal) -> list[dict]:
        self.require(p, "read")
        rows = self.db.execute("SELECT id, account, label, scope, kitchen, cred_hash, key, created, last_seen, expires, state, claim_uid, invite "
                               "FROM device WHERE account = ? ORDER BY created, id", (p.account,)).fetchall()
        return [{k: v for k, v in self._device_dict(r).items() if k not in ("cred_hash", "invite")} for r in rows]

    def rename_device(self, p: Principal, device_id: str, label: str) -> None:
        self.require(p, "device-admin")
        with self.db:
            n = self.db.execute("UPDATE device SET label = ? WHERE id = ? AND account = ? AND state != 'revoked'",
                                (label[:80], device_id, p.account)).rowcount
        if not n:
            raise AuthError(404, "not-found", "no such device")

    def revoke_device(self, p: Principal, device_id: str, confirmation=None) -> None:
        """Revoke one of the account's devices.  Revoking one older than the device asking needs step-up, so a new device cannot lock
        the owner out (id-auth 5.6)."""
        self.require(p, "device-admin")
        dev = self._device_row(device_id)
        if dev is None or dev["account"] != p.account or dev["state"] == "revoked":
            raise AuthError(404, "not-found", "no such device")
        me = self._device_row(p.device)
        if dev["id"] != p.device and dev["created"] <= me["created"]:  # (a tie counts as older: the safe way round)
            self._consume_step_up(p, f"revoke:{device_id}", confirmation)
        with self.db:
            self.db.execute("UPDATE device SET state = 'revoked' WHERE id = ?", (device_id,))
        self.notify(p.account, "device-revoked", subject=device_id, label=dev["label"])

    def admin_revoke(self, device_id: str) -> None:
        dev = self._device_row(device_id)
        if dev is None:
            raise AuthError(404, "not-found", "no such device")
        with self.db:
            self.db.execute("UPDATE device SET state = 'revoked' WHERE id = ?", (device_id,))
        self.notify(dev["account"], "device-revoked", subject=device_id, label=dev["label"])

    def admin_devices(self, handle: str | None = None) -> list[dict]:
        sql = "SELECT id, account, label, scope, kitchen, cred_hash, key, created, last_seen, expires, state, claim_uid, invite FROM device"
        args: tuple = ()
        if handle:
            sql += " WHERE account = ?"
            args = (self._need_account(handle)["uid"],)
        return [{k: v for k, v in self._device_dict(r).items() if k not in ("cred_hash", "invite")}
                for r in self.db.execute(sql + " ORDER BY created, id", args)]

    # ---- approvals and step-up ---------------------------------------------------------------------------------------------

    def _approval(self, subject: str, requester: str, issuer: str, check: str, data: dict) -> str:
        aid = self.env.uuid()
        with self.db:
            self.db.execute("INSERT INTO approval (id, subject, requester, issuer, check_text, state, data, created) VALUES (?,?,?,?,?,'pending',?,?)",
                            (aid, subject, requester, issuer, check, json.dumps(data), self.env.now()))
        return aid

    def _approval_dict(self, row) -> dict:
        names = ("id", "subject", "requester", "issuer", "check", "state", "data", "created", "decided")
        d = dict(zip(names, row, strict=True))
        d["data"] = json.loads(d["data"])
        return d

    _APPROVAL_COLS = "id, subject, requester, issuer, check_text, state, data, created, decided"

    def approvals(self, p: Principal) -> list[dict]:
        """Pending questions for this account: devices and contacts waiting on it, kitchen joins it may decide as an owner, step-ups from
        its other devices."""
        self.require(p, "approve")
        out = []
        for row in self.db.execute(f"SELECT {self._APPROVAL_COLS} FROM approval WHERE state = 'pending' ORDER BY created, id"):
            a = self._approval_dict(row)
            if self._may_decide(p, a):
                out.append(a)
        return out

    def _may_decide(self, p: Principal, a: dict) -> bool:
        if a["subject"] == "step_up":
            return a["issuer"] == p.account and a["requester"] != p.device
        if a["subject"] == "kitchen":
            k = kitchens.kitchen(self.store, a["data"].get("kitchen"))
            return k is not None and kitchens.role_of(k, p.uids, self.env.now()) == "owner"
        return a["issuer"] == p.account and a["issuer"] != ""

    def decide(self, p: Principal, approval_id: str, approve: bool) -> dict:
        """The issuer (or, for a kitchen, an owner) answers.  Approving does what the approval was for."""
        self.require(p, "approve")
        row = self.db.execute(f"SELECT {self._APPROVAL_COLS} FROM approval WHERE id = ?", (approval_id,)).fetchone()
        if row is None:
            raise AuthError(404, "not-found", "no such approval")
        a = self._approval_dict(row)
        if a["state"] != "pending":
            raise AuthError(409, "conflict", "already decided")
        if not self._may_decide(p, a):
            raise AuthError(403, "scope", "this is not yours to decide")
        return self._finish(a, approve, p.uids)

    def decide_admin(self, approval_id: str, approve: bool) -> dict:
        """The admin answers a device enrollment made with a code the admin issued (``feed-me user approve``)."""
        row = self.db.execute(f"SELECT {self._APPROVAL_COLS} FROM approval WHERE id = ?", (approval_id,)).fetchone()
        if row is None:
            raise AuthError(404, "not-found", "no such approval")
        a = self._approval_dict(row)
        if a["issuer"] != "" or a["subject"] != "device":
            raise AuthError(403, "scope", "the admin answers only enrollments made with the admin's codes")
        if a["state"] != "pending":
            raise AuthError(409, "conflict", "already decided")
        return self._finish(a, approve, frozenset())

    def admin_approvals(self) -> list[dict]:
        return [self._approval_dict(r) for r in self.db.execute(
            f"SELECT {self._APPROVAL_COLS} FROM approval WHERE state = 'pending' AND issuer = '' ORDER BY created, id")]

    def _finish(self, a: dict, approve: bool, approver_uids) -> dict:
        now = self.env.now()
        state = "approved" if approve else "denied"
        if approve and a["subject"] != "step_up":
            self._apply(a, approver_uids)
        elif not approve:
            self._refuse(a)
        with self.db:
            self.db.execute("UPDATE approval SET state = ?, decided = ? WHERE id = ?", (state, now, a["id"]))
        return {**a, "state": state, "decided": now}

    def _apply(self, a: dict, approver_uids) -> None:
        d = a["data"]
        if a["subject"] == "device":
            dev = self._device_row(d["device"])
            with self.db:
                self.db.execute("UPDATE device SET state = 'active', claim_uid = NULL WHERE id = ?", (dev["id"],))
            self._apply_claim(dev["account"], dev["claim_uid"])
            if d.get("register_by"):
                contacts.form(self.store, self.env, d["register_by"], dev["account"], "code")
            self.notify(dev["account"], "device-approved", subject=dev["id"], label=dev["label"])
        elif a["subject"] == "contact":
            issuer, other = a["issuer"], a["requester"]
            contacts.form(self.store, self.env, issuer, other, "code")
            if d.get("selector"):
                from .sharing import Hub, SharingError  # (Hub uses this module too, so import it here)

                try:
                    Hub(self.store, self.env, auth=self).grant(issuer, other, d["selector"], accepted=True)
                except SharingError as e:
                    self.notify(issuer, "grant-failed", subject=a["id"], why=str(e))
            self.notify(other, "contact-formed", subject=issuer)
            self.notify(issuer, "contact-formed", subject=other)
        elif a["subject"] == "kitchen":
            kid, role = d["kitchen"], d["role"]
            if role == "owner" and not kitchens.verified_for_owner(self.store, approver_uids, a["requester"]):
                raise AuthError(403, "verification", "the owner role needs a contact you verified in person (scan their code)")
            if not contacts.are_contacts(self.store, a["issuer"], a["requester"]):
                contacts.form(self.store, self.env, a["issuer"], a["requester"], "code")
            kitchens.add_member(self.store, self.env, kid, a["requester"], role, d.get("until"))
            self.notify(a["requester"], "member-added", subject=kid, role=role)
            self.notify(a["issuer"], "member-added", subject=kid, role=role, member=a["requester"])

    def _refuse(self, a: dict) -> None:
        if a["subject"] == "device":
            dev = self._device_row(a["data"]["device"])
            with self.db:
                self.db.execute("UPDATE device SET state = 'revoked' WHERE id = ?", (dev["id"],))
            self.notify(dev["account"], "device-denied", subject=dev["id"], label=dev["label"])
        elif a["subject"] in ("contact", "kitchen"):
            self.notify(a["requester"], "request-denied", subject=a["id"], about=a["subject"])

    # step-up: proof of presence for the actions that would let a thief keep a stolen device (id-auth 10.3)

    def request_step_up(self, p: Principal, action: str) -> str:
        """Ask the account's other devices to confirm ``action``; returns the approval ID to pass as ``confirmation`` once approved."""
        self.require(p, "device-admin")
        check = check_string(p.device, action)
        aid = self._approval("step_up", p.device, p.account, check, {"action": action})
        self.notify(p.account, "approval-needed", subject=aid, about="step_up", action=action, check=check)
        return aid

    def confirm(self, p: Principal, action: str, confirmation) -> None:
        """Check the step-up for ``action`` (a bare yes from a person with one device, or an approval another device gave); it is used up."""
        self._consume_step_up(p, action, confirmation)

    def delete_account(self, p: Principal, confirmation=None) -> None:
        """A person removes their own account (id-auth E10): step-up first, then what :meth:`remove_account` does."""
        self.require(p, "delete-account")
        self._consume_step_up(p, "delete-account", confirmation)
        self.remove_account(p.handle)

    def scan_contact(self, p: Principal, other: str, fingerprint: str | None = None) -> bool:
        """This account scanned another's code.  True once both have scanned each other and the two are verified contacts (id-auth 7.4)."""
        self.require(p, "contact")
        acct = self.account(other)
        if acct is None or acct["deleted"] or acct["uid"] == p.account:
            raise AuthError(404, "not-found", "no such account")
        done = contacts.scan(self.store, self.env, p.account, acct["uid"], fingerprint, ttl=self.policy.scan_ttl)
        if done:
            self.notify(p.account, "contact-formed", subject=acct["uid"], verified=True)
            self.notify(acct["uid"], "contact-formed", subject=p.account, verified=True)
        return done

    def _others(self, p: Principal) -> int:
        return self.db.execute("SELECT COUNT(*) FROM device WHERE account = ? AND state = 'active' AND scope = 'full' AND id != ?",
                               (p.account, p.device)).fetchone()[0]

    def _consume_step_up(self, p: Principal, action: str, confirmation) -> None:
        if confirmation is True:
            if self._others(p):
                raise AuthError(403, "step-up-required", "another device of this account must confirm")
            return  # the only device: the person is present, so this is a speed bump rather than a second factor
        if isinstance(confirmation, str):
            row = self.db.execute(f"SELECT {self._APPROVAL_COLS} FROM approval WHERE id = ? AND subject = 'step_up'", (confirmation,)).fetchone()
            a = self._approval_dict(row) if row else None
            if a and a["state"] == "approved" and a["requester"] == p.device and a["issuer"] == p.account and a["data"].get("action") == action:
                with self.db:
                    self.db.execute("UPDATE approval SET state = 'used' WHERE id = ?", (a["id"],))
                return
        if not self._others(p) and confirmation is None:
            raise AuthError(403, "step-up-required", "confirm this action (it cannot be undone from this device)")
        raise AuthError(403, "step-up-required", "another device of this account must confirm")

    # ---- introduction and kitchen invitations ---------------------------------------------------------------------------

    def redeem(self, p: Principal, code: str, *, handle: str | None = None, address: str = "") -> dict:
        """An authenticated account redeems an ``introduction`` or ``kitchen`` code.  It makes an approval for the issuer; nothing
        takes effect until the issuer (or, for a kitchen, an owner) decides (id-auth 7.3, kitchens.md 9)."""
        self.require(p, "contact")
        inv = self._find_invite(code, handle, address, ("introduction", "kitchen"))
        issuer = inv["issuer"]
        if issuer in p.uids:
            raise AuthError(400, "bad-request", "that is your own invitation")
        if inv["purpose"] == "kitchen":
            k = kitchens.kitchen(self.store, inv["kitchen"])
            if k is None:
                raise self._fail(inv["handle"] or "-", address)
            if kitchens.role_of(k, p.uids, self.env.now()) is not None:
                raise AuthError(409, "conflict", "you are already a member of that kitchen")
        with self.db:
            self.db.execute("UPDATE invite SET state = 'used' WHERE id = ?", (inv["id"],))
        check = check_string(p.account, inv["id"])
        data = {"invite": inv["id"], "handle": p.handle}
        if inv["purpose"] == "kitchen":
            data.update(kitchen=inv["kitchen"], role=inv["role"], until=inv["until"])
        else:
            data["selector"] = inv["selector"]
        aid = self._approval(inv["purpose"] if inv["purpose"] == "kitchen" else "contact", p.account, issuer, check, data)
        self.notify(issuer, "approval-needed", subject=aid, about=inv["purpose"], handle=p.handle, check=check)
        return {"approval": aid, "check": check, "issuer": issuer, "purpose": inv["purpose"]}

    # ---- recovery -------------------------------------------------------------------------------------------------------

    def make_recovery_code(self, p: Principal, confirmation=None) -> str:
        """A long secret to write down.  It mints one device invite when redeemed, and then a new one must be made (id-auth 5.7)."""
        self.require(p, "device-admin")
        self._consume_step_up(p, "recovery-code", confirmation)
        code = LONG_PREFIX + "r_" + secrets.token_urlsafe(24)
        with self.db:
            self.db.execute("UPDATE account SET recovery_hash = ? WHERE uid = ?", (self._hash_code(code), p.account))
        self.notify(p.account, "recovery-code-made")
        return code

    def recover(self, handle: str, code: str, address: str = "") -> Invite:
        """A person with no devices left redeems their recovery code and receives a device invite (a long one)."""
        target = handle.strip().lower()
        self._rate_check(target, address)
        acct = self.by_handle(target)
        row = self.db.execute("SELECT recovery_hash FROM account WHERE uid = ?", (acct["uid"],)).fetchone() if acct else None
        if not row or not row[0] or not hmac.compare_digest(row[0], self._hash_code(code)):
            raise self._fail(target, address)
        with self.db:
            self.db.execute("UPDATE account SET recovery_hash = NULL WHERE uid = ?", (acct["uid"],))
        inv = self._make_invite("device", None, "long", self.policy.long_ttl, account=acct["uid"], handle=target, scope="full")
        self.notify(acct["uid"], "recovery-used")
        return inv

    # ---- notices ----------------------------------------------------------------------------------------------------------

    def notify(self, uid: str, kind: str, subject: str | None = None, **data) -> None:
        """Append a line to an account's log (``uid`` is any uid of it, or a uid that has no account yet, which is ignored)."""
        acct = self.primary_of(uid)
        if self.db.execute("SELECT 1 FROM account WHERE uid = ?", (acct,)).fetchone() is None:
            return
        with self.db:
            self.db.execute("INSERT INTO notice (account, kind, subject, data, at) VALUES (?,?,?,?,?)",
                            (acct, kind, subject, json.dumps(data, sort_keys=True), self.env.now()))

    def notices(self, p: Principal, since: int = 0, limit: int = 200) -> list[dict]:
        """The account's log after the cursor ``since``; each line has its ``n`` (the next cursor is the last one's)."""
        self.require(p, "read")
        return [{"n": n, "kind": k, "subject": s, "data": json.loads(d), "at": at, "read": rd} for n, k, s, d, at, rd in self.db.execute(
            "SELECT n, kind, subject, data, at, read FROM notice WHERE account = ? AND n > ? ORDER BY n LIMIT ?", (p.account, since, limit))]

    def mark_read(self, p: Principal, up_to: int) -> None:
        self.require(p, "read")
        with self.db:
            self.db.execute("UPDATE notice SET read = ? WHERE account = ? AND n <= ? AND read IS NULL", (self.env.now(), p.account, up_to))
