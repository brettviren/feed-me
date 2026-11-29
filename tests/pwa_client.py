"""A fake PWA: a protocol client that does what docs/design/protocol.md says a frontend does, for tests of the backend.

It holds a device's identity (uid, device ID, credential), talks to the backend through Flask's test client (or any callable with the same
shape), generates an `FM-Request` key per logical change, refuses to use a response from another backend, and records every exchange as a
transcript (the golden conversations of protocol.md 14).
"""

import gzip
import hashlib
import json
import secrets
import uuid
from dataclasses import dataclass, field


class WrongBackend(Exception):
    """A response whose `FM-Backend` is not the one this device enrolled with (protocol 10.2)."""


@dataclass
class Reply:
    status: int
    body: dict
    headers: dict

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    @property
    def error(self) -> dict:
        return (self.body or {}).get("error") or {}

    @property
    def reason(self) -> str | None:
        return self.error.get("reason")


@dataclass
class FakePwa:
    client: object
    label: str = "phone"
    uid: str = field(default_factory=lambda: str(uuid.uuid4()))
    device_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    token: str = field(default_factory=lambda: "fm_" + secrets.token_urlsafe(32))
    backend_id: str | None = None
    base: str = ""
    cursors: dict = field(default_factory=dict)
    transcript: list = field(default_factory=list)
    generation: int = 1

    @property
    def cred_hash(self) -> str:
        return hashlib.sha256(self.token.encode()).hexdigest()

    # ---- the wire --------------------------------------------------------------------------------------------------------------

    def _headers(self, auth: bool, idem: str | None, extra: dict | None) -> dict:
        h = {"FM-Client": "fake-pwa/0", "FM-Generation": str(self.generation)}
        if auth:
            h["Authorization"] = f"Bearer {self.token}"
        if idem:
            h["FM-Request"] = idem
        return {**h, **(extra or {})}

    def _record(self, method: str, path: str, body, reply: Reply) -> Reply:
        # a frontend sends its credential only to the backend it enrolled with, and discards what another backend says
        bid = reply.headers.get("FM-Backend")
        if self.backend_id and bid and bid != self.backend_id:
            raise WrongBackend(f"{bid} is not {self.backend_id}")
        self.transcript.append({"request": {"method": method, "path": path, "body": body}, "response": {"status": reply.status, "body": reply.body}})
        return reply

    def ping(self) -> Reply:
        r = self.client.get(f"{self.base}/ping")
        reply = Reply(r.status_code, r.get_json(), dict(r.headers))
        return self._record("GET", "/ping", None, reply)

    def call(self, name: str, body: dict | None = None, *, auth: bool = True, request: str | None = "auto", headers: dict | None = None,
             version: int = 1, gz: bool = False, raw: bytes | None = None, content_type: str = "application/json") -> Reply:
        """Send one message.  `request="auto"` makes a fresh idempotency key; pass one to repeat a logical change; `None` sends none."""
        key = str(uuid.uuid4()) if request == "auto" else request
        data = raw if raw is not None else json.dumps(body or {}).encode()
        h = self._headers(auth, key, headers)
        if gz:
            data = gzip.compress(data)
            h["Content-Encoding"] = "gzip"
        r = self.client.post(f"{self.base}/v{version}/{name}", data=data, headers=h, content_type=content_type)
        reply = Reply(r.status_code, r.get_json(silent=True), dict(r.headers))
        reply.key = key
        return self._record("POST", f"/v{version}/{name}", body, reply)

    # ---- the conversations -----------------------------------------------------------------------------------------------------

    def link(self, code: str, *, handle: str | None = None, uid: str | None = "own") -> Reply:
        """6.1: read `ping`, remember the backend, enroll with a code."""
        ping = self.ping()
        self.backend_id = ping.body["backend_id"]
        body = {"code": code, "uid": self.uid if uid == "own" else uid, "device_id": self.device_id, "label": self.label, "cred_hash": self.cred_hash}
        if handle:
            body["handle"] = handle
        return self.call("enroll", body, auth=False)

    def me(self) -> Reply:
        return self.call("me", request=None)

    def get(self, name: str, **body) -> Reply:
        """A read-only message (no idempotency key)."""
        return self.call(name, body, request=None)

    def do(self, name: str, **body) -> Reply:
        """A state-changing message with a fresh idempotency key."""
        return self.call(name, body)
