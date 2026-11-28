"""Canonical form of hashed bodies and the identifiers computed from it.

Implements docs/design/identity.md section 5.3: RFC 8785 (JSON Canonicalization Scheme) restricted to the value
types feed-me allows, so there are no floats, no ``null`` and the bytes are the same in every implementation.

Only :func:`canonical_bytes` and :func:`normalize` define identity.  Everything else here is a convenience.
"""

import copy
import hashlib
import json
import unicodedata

from .problem import Problem, pointer

SAFE_INT = 2**53 - 1

# Field names whose list value is an unordered set of strings, sorted in a hashed body.
SORTED_STRING_SETS = {"prev", "from", "tags", "course", "cultures", "allergens", "in", "out", "holds"}
# Field names whose list value is an unordered set of objects, and the key to sort them by.
SORTED_OBJECT_SETS = {"foods": "pkey", "steps": "pkey", "members": "mkey", "equipment": "akey", "states": "key"}


class CanonError(ValueError):
    """The body cannot be given a canonical form."""


def check_text(s: str) -> str | None:
    """Why a string is not canonical text, or None."""
    if not unicodedata.is_normalized("NFC", s):
        return "not Unicode NFC"
    if "\r" in s:
        return "contains a carriage return"
    if s.endswith("\n"):
        return "ends with a newline"
    if any(line != line.rstrip(" \t") for line in s.split("\n")):
        return "has trailing whitespace on a line"
    return None


def check_canonical(body) -> list[Problem]:
    """Level 2 problems that stop ``body`` from having a canonical form (floats, null, non-NFC text, unsafe integers)."""
    out: list[Problem] = []

    def walk(v, path):
        if v is None:
            out.append(Problem(2, pointer(path), "null is not allowed in a hashed body (omit the field)"))
        elif isinstance(v, bool):
            pass
        elif isinstance(v, float):
            out.append(Problem(2, pointer(path), "binary floating point is not allowed (use a decimal string or integer)"))
        elif isinstance(v, int):
            if abs(v) > SAFE_INT:
                out.append(Problem(2, pointer(path), "integer outside the safe range"))
        elif isinstance(v, str):
            why = check_text(v)
            if why:
                out.append(Problem(2, pointer(path), f"text {why}"))
        elif isinstance(v, list):
            for i, x in enumerate(v):
                walk(x, path + [i])
        elif isinstance(v, dict):
            for k, x in v.items():
                if not isinstance(k, str):
                    out.append(Problem(2, pointer(path), f"non-string key {k!r}"))
                    continue
                why = check_text(k)
                if why:
                    out.append(Problem(2, pointer(path + [k]), f"key {why}"))
                walk(x, path + [k])
        else:
            out.append(Problem(2, pointer(path), f"unsupported value type {type(v).__name__}"))

    walk(body, [])
    return out


def _utf16_key(s: str) -> bytes:
    return s.encode("utf-16-be", "surrogatepass")


def _encode(v, out: list[str]) -> None:
    if v is True:
        out.append("true")
    elif v is False:
        out.append("false")
    elif isinstance(v, int):
        out.append(str(v))
    elif isinstance(v, str):
        out.append(json.dumps(v, ensure_ascii=False))
    elif isinstance(v, list):
        out.append("[")
        for i, x in enumerate(v):
            if i:
                out.append(",")
            _encode(x, out)
        out.append("]")
    elif isinstance(v, dict):
        out.append("{")
        for i, k in enumerate(sorted(v, key=_utf16_key)):
            if i:
                out.append(",")
            out.append(json.dumps(k, ensure_ascii=False))
            out.append(":")
            _encode(v[k], out)
        out.append("}")
    else:  # pragma: no cover - check_canonical rejects these first
        raise CanonError(f"unsupported value {v!r}")


def canonical_bytes(body) -> bytes:
    """The canonical UTF-8 bytes of ``body``.  Raises :class:`CanonError` if it has no canonical form."""
    problems = check_canonical(body)
    if problems:
        raise CanonError("; ".join(str(p) for p in problems))
    out: list[str] = []
    _encode(body, out)
    return "".join(out).encode("utf-8")


def vid_of(body) -> str:
    """The version ID of a body."""
    return "sha256:" + hashlib.sha256(canonical_bytes(body)).hexdigest()


def bid_of(data: bytes) -> str:
    """The blob ID of media bytes."""
    return "sha256:" + hashlib.sha256(data).hexdigest()


def normalize(body):
    """A copy of ``body`` with every unordered collection sorted, as a finalized body must be.

    Order that carries meaning (``seq`` on nodes, media, links, credits, ``cooks``) is left alone.
    """

    def walk(v):
        if isinstance(v, dict):
            out = {}
            for k, x in v.items():
                x = walk(x)
                if isinstance(x, list):
                    if k in SORTED_STRING_SETS and all(isinstance(e, str) for e in x):
                        x = sorted(x, key=_utf16_key)
                    elif k in SORTED_OBJECT_SETS and all(isinstance(e, dict) for e in x):
                        sk = SORTED_OBJECT_SETS[k]
                        x = sorted(x, key=lambda e: _utf16_key(str(e.get(sk, ""))))
                out[k] = x
            return out
        if isinstance(v, list):
            return [walk(x) for x in v]
        return copy.copy(v)

    return walk(body)
