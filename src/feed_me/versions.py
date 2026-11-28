"""Assembling versions: pinning a draft's references and wrapping a body with its ID.

This is the mechanical part of finalizing (docs/design/identity.md 5.5) without the store-dependent planning: the caller
says which version each lineage reference pins to.
"""

from . import refs
from .canon import normalize, vid_of


def pin_body(draft_body: dict, pins: dict[str, str], prev: list[str] | tuple[str, ...] = ()) -> dict:
    """The final body for a draft: every lineage reference replaced by its pinned version, ``prev`` set, collections sorted.

    ``pins`` maps lineage IDs to version IDs.  References that are already version IDs are kept.  Unresolved references
    and lineages with no pin raise ``KeyError`` (finalize refuses them).
    """

    def pin(role, ref):
        if isinstance(ref, dict):
            raise KeyError(f"unresolved reference {ref['unresolved']!r}")
        if refs.UUID.match(ref):
            return pins[ref]
        return ref

    body = refs.map_refs(draft_body, pin)
    body["prev"] = list(prev)
    return normalize(body)


def make_version(body: dict, env: dict | None = None) -> dict:
    """A version line for a final body.  The body must already be normalized."""
    line = {"kind": "version", "id": vid_of(body), "body": body}
    if env:
        line["env"] = env
    return line
