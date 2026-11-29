"""The protocol's error model (protocol.md 4.3): a status, a `code`, a machine-readable `reason`, and a message for people."""

from ..auth import AuthError
from ..kitchens import KitchenError
from ..library import LibraryError
from ..sharing import AccessDenied, SharingError
from ..store import StoreError

CODES = {400: "bad-request", 401: "unauthorized", 403: "forbidden", 404: "not-found", 409: "conflict", 410: "gone", 413: "too-large",
         415: "unsupported", 422: "invalid", 426: "protocol-unsupported", 429: "rate-limited", 500: "server", 503: "unavailable"}


class ProtocolError(Exception):
    def __init__(self, status: int, reason: str = "", message: str = "", *, retry_after: int | None = None, problems: list | None = None):
        super().__init__(message or reason or CODES.get(status, "error"))
        self.status, self.reason, self.retry_after, self.problems = status, reason, retry_after, problems

    @property
    def code(self) -> str:
        return CODES.get(self.status, "error")

    def body(self) -> dict:
        return {"error": {"code": self.code, "reason": self.reason or None, "message": str(self), "retry_after": self.retry_after, "problems": self.problems}}


def from_exception(e: Exception) -> ProtocolError:
    """Map what the hub's modules raise onto the wire.  Anything unexpected is a 500 that says nothing about the inside."""
    if isinstance(e, ProtocolError):
        return e
    if isinstance(e, AuthError):
        return ProtocolError(e.status, e.reason, str(e), retry_after=e.retry_after)
    if isinstance(e, AccessDenied):
        return ProtocolError(403, "no-grant", str(e))
    if isinstance(e, (SharingError, KitchenError, LibraryError)):
        return ProtocolError(409, "state", str(e))
    if isinstance(e, StoreError):
        return ProtocolError(422, "schema", str(e), problems=[str(p) for p in getattr(e, "problems", None) or []])
    return ProtocolError(500, "server", "something went wrong on the server")
