"""What a handler may use: the authenticated principal, the hub, and facts about the request."""

from dataclasses import dataclass, field

from ..auth import Principal
from .backend import Backend


@dataclass
class Ctx:
    backend: Backend
    principal: Principal | None = None
    address: str = ""
    token: str | None = None
    headers: dict = field(default_factory=dict)

    @property
    def hub(self):
        return self.backend.hub

    @property
    def auth(self):
        return self.backend.auth

    @property
    def store(self):
        return self.backend.store

    @property
    def env(self):
        return self.backend.env

    @property
    def limits(self):
        return self.backend.limits

    @property
    def uid(self) -> str:
        return self.principal.account
