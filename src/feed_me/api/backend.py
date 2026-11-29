"""The hub as the protocol layer sees it: one store with its accounts, hub rules, limits and configuration."""

import hashlib
import json
from dataclasses import dataclass, field

from .. import pwa
from ..auth import Auth, Policy
from ..env import Env
from ..generations import DEFAULT
from ..sharing import Hub
from ..store import Store

PROTOCOL_VERSIONS = (1,)
SOFTWARE = "feed-me"


@dataclass
class Limits:
    """What `ping` tells a client about sizes and pages (protocol 3.1).  Every one is enforced, whatever the client sends."""

    max_body: int = 4 * 1024 * 1024
    page_lines: int = 200
    push_lines: int = 500
    page_bytes: int = 1024 * 1024
    inline_blob: int = 64 * 1024
    max_blob: int = 8 * 1024 * 1024
    search_page: int = 50
    request_retention_days: int = 7
    blob_sizes: tuple = ()  # the originals only until the backend makes smaller sizes

    def as_dict(self) -> dict:
        return {**self.__dict__, "blob_sizes": list(self.blob_sizes)}


@dataclass
class Backend:
    store: Store
    env: Env = field(default_factory=Env.system)
    policy: Policy | None = None
    limits: Limits = field(default_factory=Limits)
    urls: tuple = ()
    capabilities: dict = field(default_factory=lambda: {"search": True, "catalogs": True, "push": False, "llm": False, "request": []})

    def __post_init__(self):
        self.auth = Auth.for_store(self.store, self.env, self.policy)
        self.hub = Hub(self.store, self.env, self.auth)

    def ping(self) -> dict:
        """The immutable discovery document (protocol 3.1)."""
        base = self.auth.ping()
        return {
            **base,
            "protocol": {"versions": list(PROTOCOL_VERSIONS), "preferred": PROTOCOL_VERSIONS[-1]},
            "software": f"{SOFTWARE} {pwa.version()}", "generation": DEFAULT.current, "reads": list(range(1, DEFAULT.current + 1)),
            "layout": f"sqlite-{self.store.layout}", "capabilities": self.capabilities, "limits": self.limits.as_dict(),
            **({"urls": list(self.urls)} if self.urls else {}),
        }


def digest(body) -> str:
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
