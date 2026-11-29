"""The catalog of messages (protocol.md 5): each is a function of a context and a JSON body, with how it is authenticated and whether it
changes state.  Handlers register themselves with :func:`message` when their module is imported."""

from dataclasses import dataclass
from typing import Callable

MESSAGES: dict[str, "Message"] = {}


@dataclass(frozen=True)
class Message:
    name: str
    handler: Callable
    auth: str  # "none" | "pending" (the credential of a device not yet approved) | "device"
    action: str | None  # the least-scope action of auth.ACTION_MIN, for "device"
    idem: bool  # changes state: needs an FM-Request key


def message(name: str, *, auth: str = "device", action: str | None = "read", idem: bool = False):
    def register(fn):
        MESSAGES[name] = Message(name, fn, auth, action, idem)
        return fn

    return register


def need(body: dict, *fields: str):
    """The fields of a request that must be present; a missing one is a 400 that names it."""
    from .errors import ProtocolError

    for f in fields:
        if f not in body or body[f] is None:
            raise ProtocolError(400, "missing-field", f"{f} is required")
    return [body[f] for f in fields] if len(fields) > 1 else body[fields[0]]
