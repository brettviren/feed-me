"""Where a body refers to other things.

Dependencies (docs/design/identity.md 7.1) must resolve and are pinned at finalize.  Citations may dangle.  Blobs are media.
"""

import copy
import re

VID = re.compile(r"^sha256:[0-9a-f]{64}$")
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def ref_slots(body):
    """Yield ``(container, key, role)`` for every dependency reference slot present in ``body``.

    ``role`` is the entity type the reference must point at: ``ingredient``, ``equipment``, ``recipe``, or ``graph`` for a
    dish's ``of`` (a recipe for a dish, a menu for a meal).
    """
    for f in body.get("foods", []):
        if "ingredient" in f:
            yield f, "ingredient", "ingredient"
    for s in body.get("steps", []):
        for a in s.get("equipment", []):
            yield a, "equipment", "equipment"
    for m in body.get("members", []):
        yield m, "recipe", "recipe"
    if "of" in body:
        yield body, "of", "graph"


def dependencies(body) -> list[tuple[str, str]]:
    """``(role, ref)`` of every dependency that is a string (a lineage or version ID), in document order."""
    return [(role, c[k]) for c, k, role in ref_slots(body) if isinstance(c[k], str)]


def citations(body) -> list[str]:
    """Version IDs and lineage IDs the body cites without depending on them."""
    out = list(body.get("prev", [])) + list(body.get("from", []))
    if "of_lid" in body:
        out.append(body["of_lid"])
    return out


def blobs(body) -> list[str]:
    """Blob IDs of every media entry anywhere in ``body``."""
    found: list[str] = []

    def walk(v):
        if isinstance(v, dict):
            for k, x in v.items():
                if k == "media" and isinstance(x, list):
                    found.extend(m["bid"] for m in x if isinstance(m, dict) and "bid" in m)
                    # media entries have no nested media, but keep walking the siblings below
                else:
                    walk(x)
            if "media" in v and isinstance(v["media"], dict):
                walk(v["media"])
        elif isinstance(v, list):
            for x in v:
                walk(x)

    walk(body)
    return found


def map_refs(body, fn):
    """A copy of ``body`` with each dependency reference ``r`` of role ``role`` replaced by ``fn(role, r)``.

    Used to pin lineage IDs to version IDs when finalizing.  ``fn`` receives strings and ``unresolved`` objects.
    """
    out = copy.deepcopy(body)
    for container, key, role in list(ref_slots(out)):
        container[key] = fn(role, container[key])
    return out
