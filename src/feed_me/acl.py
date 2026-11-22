"""Hierarchical sharing rules.

An owner grants another user (or ``*`` for everyone) access to a *selector*.
Selectors, broadest to most specific:

* ``all``            everything the owner has
* ``type:<type>``    every entity of a type (eg ``type:recipe``)
* ``tag:<tag-id>``   every entity carrying that tag, directly or through tags
                     of tags (so a tag can gather a *set* of things)
* ``entity:<id>``    one entity, plus what it contains (a meal's recipes, a
                     recipe's ingredients ...)

The most specific selector matching an entity decides the access.  At equal
specificity ``none`` beats ``write`` beats ``read``.  Because specificity wins,
an owner can share ``all`` but hide one recipe with ``entity:<id> none``.

Ratings, notes and taggings (the user's own tags on something they cannot edit,
such as a catalog recipe) are separate entities owned by their author; they are shared
by the same rules but do *not* inherit from the thing they are about, so
sharing a recipe never leaks the owner's ratings of it.
"""

import hashlib

ACCESS_RANK = {"none": 0, "read": 1, "write": 2}
KINDS = ("all", "type", "tag", "entity")
OWN_ONLY_TYPES = {"settings"}  # never shared, whatever the grants say
SPEC = {"all": 0, "type": 1, "tag": 2, "contained": 3, "entity": 4}


def _members(e: dict) -> list[str]:
    out = []
    for m in e.get("members") or []:
        out.append(m if isinstance(m, str) else m.get("ref"))
    return [m for m in out if m]


def _deps(e: dict) -> list[str]:
    """Things a shared entity needs in order to make sense (read-only closure)."""
    out = []
    for key in ("ingredients", "equipment"):
        for it in e.get(key) or []:
            ref = it if isinstance(it, str) else (it or {}).get("ref")
            if ref:
                out.append(ref)
    out += [r for r in (e.get("refs") or []) if isinstance(r, str)]
    return out


def tag_ancestors(ents: dict, eid: str) -> set[str]:
    """Tags of ``eid``, tags of those tags, and so on."""
    seen, stack = set(), list(ents[eid].get("tags") or [])
    while stack:
        t = stack.pop()
        if t in seen:
            continue
        seen.add(t)
        if t in ents:
            stack.extend(ents[t].get("tags") or [])
    return seen


def containers(ents: dict) -> dict[str, set[str]]:
    """Map entity id -> ids of entities that contain it (transitively)."""
    direct: dict[str, set[str]] = {}
    for e in ents.values():
        for m in _members(e):
            direct.setdefault(m, set()).add(e["id"])
        if e.get("type") == "folder" and e.get("parent"):  # a sub-folder is contained in its parent folder
            direct.setdefault(e["id"], set()).add(e["parent"])
    out = {}
    for eid in ents:
        seen, stack = set(), list(direct.get(eid, ()))
        while stack:
            c = stack.pop()
            if c in seen:
                continue
            seen.add(c)
            stack.extend(direct.get(c, ()))
        out[eid] = seen
    return out


def resolve_owner(ents: dict, grants: list[dict]) -> dict[str, str]:
    """For one owner's entities and the grants made *to one user*, return id -> access."""
    by_sel: dict[tuple[str, str], str] = {}
    for g in grants:
        key = (g["kind"], g["value"])
        prev = by_sel.get(key)
        # same selector granted both directly and via '*': keep the stronger
        # unless one is an explicit 'none' (explicit wins).
        if prev is None or g["access"] == "none" or (prev != "none" and ACCESS_RANK[g["access"]] > ACCESS_RANK[prev]):
            by_sel[key] = g["access"]
    cont = containers(ents)
    result = {}
    for eid, e in ents.items():
        if e["type"] in OWN_ONLY_TYPES:
            continue
        cands: list[tuple[int, str]] = []

        def add(rank, kind, value, cap=None):
            acc = by_sel.get((kind, value))
            if acc is not None:
                cands.append((rank, min(acc, cap, key=ACCESS_RANK.get) if cap else acc))

        add(SPEC["all"], "all", "")
        add(SPEC["type"], "type", e["type"])
        for t in tag_ancestors(ents, eid):
            add(SPEC["tag"], "tag", t)
        add(SPEC["entity"], "entity", eid)
        if e["type"] not in ("rating", "note", "tagging"):
            for c in cont[eid]:
                add(SPEC["contained"], "entity", c)
        if not cands:
            continue
        best = max(r for r, _ in cands)
        accs = [a for r, a in cands if r == best]
        acc = "none" if "none" in accs else max(accs, key=ACCESS_RANK.get)
        if acc != "none":
            result[eid] = acc
    # whatever a readable entity refers to (ingredients, equipment) is readable too
    for eid in list(result):
        for d in _deps(ents[eid]):
            if d in ents and d not in result and by_sel.get(("entity", d)) != "none":
                result[d] = "read"
    return result


def visible(store, user: str) -> dict[str, tuple[str, str]]:
    """Everything ``user`` may see: id -> (owner, access) with access own/read/write."""
    out: dict[str, tuple[str, str]] = {}
    for r in store.q("SELECT id FROM entities WHERE owner=?", user):
        out[r["id"]] = (user, "own")
    grants = store.grants_to(user)
    by_owner: dict[str, list[dict]] = {}
    for g in grants:
        by_owner.setdefault(g["owner"], []).append(g)
    for owner, gs in by_owner.items():
        ents = {e["id"]: e for e in store.entities_of(owner) if not e.get("deleted")}
        for eid, acc in resolve_owner(ents, gs).items():
            out[eid] = (owner, acc)
    return out


def access_to(store, user: str, ent: dict) -> str | None:
    """Access level of ``user`` to one stored entity: own/write/read or None."""
    if ent["owner"] == user:
        return "own"
    if ent["owner"].startswith("@"):
        return "read"
    gs = [g for g in store.grants_to(user) if g["owner"] == ent["owner"]]
    if not gs:
        return None
    ents = {e["id"]: e for e in store.entities_of(ent["owner"]) if not e.get("deleted")}
    if ent["id"] not in ents:
        ents[ent["id"]] = ent
    return resolve_owner(ents, gs).get(ent["id"])


def audience(store, ent: dict) -> set[str]:
    """Users (besides the owner) who can currently see ``ent``."""
    users = set()
    grants = [g for g in store.q("SELECT * FROM grants WHERE owner=?", ent["owner"])]
    grants = [dict(g) for g in grants]
    if not grants:
        return users
    ents = {e["id"]: e for e in store.entities_of(ent["owner"]) if not e.get("deleted")}
    ents.setdefault(ent["id"], ent)
    for grantee in {g["grantee"] for g in grants}:
        if grantee == "*":
            continue
        mine = [g for g in grants if g["grantee"] in (grantee, "*")]
        if ent["id"] in resolve_owner(ents, mine):
            users.add(grantee)
    return users


def fingerprint(ids) -> str:
    h = hashlib.sha1()
    for i in sorted(ids):
        h.update(i.encode())
        h.update(b"\0")
    return h.hexdigest()[:16]
