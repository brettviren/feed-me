"""Reconciliation: treating near-identical ingredients (or equipment) from different authors as one (docs/design/identity.md 8).

Versions never change.  Instead each user has a flat join table (the ``equiv`` rows): every ingredient and equipment version they
hold maps to a canonical version, itself when it is alone.  Shopping, nutrition and search read through :func:`resolve`.

A mapping's ``method`` says who decided: ``ekey`` (an equal equivalence key: the same normalized name, for ingredients also the
same ``animal``), ``manual`` (a person; automatic runs never override it) or ``self`` (the version stands alone).
"""

import hashlib
import re
import unicodedata

from .canon import canonical_bytes

PROFILES = {"ingredient": "ingredient/1", "equipment": "equipment/1"}


def normalize_name(name: str) -> str:
    """Case, accents, punctuation and a plural ``s`` do not make a different thing: ``"Tomatoes."`` is ``"tomato"``."""
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().casefold()
    words = re.sub(r"[^a-z0-9]+", " ", s).split()
    return " ".join(_singular(w) for w in words)


def _singular(w: str) -> str:
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 4 and w.endswith(("oes", "ches", "shes", "xes")):
        return w[:-2]
    if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us")):
        return w[:-1]
    return w


def ekey(body: dict) -> str | None:
    """The equivalence key of an ingredient or equipment body under its profile, or ``None`` for other types."""
    t = body["type"]
    if t not in PROFILES:
        return None
    key = {"profile": PROFILES[t], "name": normalize_name(body["name"])}
    if t == "ingredient" and "animal" in body:
        key["animal"] = body["animal"]
    return "ekey:" + hashlib.sha256(canonical_bytes(key)).hexdigest()


def _rows(lib) -> dict[str, dict]:
    return {r["member"]: r for r in lib.store.list_relations("equiv", scope=lib.uid)}


def _write(lib, member: str, canonical: str, method: str, profile: str) -> dict:
    row = {"kind": "record", "type": "equiv", "owner": lib.uid, "stamp": lib.env.stamp(), "scope": lib.uid, "member": member,
           "canonical": canonical, "method": method, "profile": profile, "decided": lib.env.now()}
    lib.store.put_record(row)
    return row


def _body(lib, vid: str) -> dict:
    return lib.view(vid).body


def resolve(lib, vid: str) -> str:
    """The canonical version for ``vid`` in this user's table (itself if it has no row)."""
    rows = lib.store.list_relations("equiv", scope=lib.uid, member=vid)
    return rows[0]["canonical"] if rows else vid


def reconcile(lib, vids: list[str] | None = None) -> list[dict]:
    """Give every ingredient and equipment version I hold a row.  Existing rows (especially manual ones) are left alone.

    A new version of a lineage that was mapped inherits the mapping if its key is unchanged; if the key changed (the owner
    renamed the thing) it stands alone and shows up in :func:`review`.  Otherwise it joins the class with the same key, if any.
    Returns the rows written.
    """
    rows = _rows(lib)
    if vids is None:
        vids = [v for t in PROFILES for li in lib.store.lineages(type=t) for v in lib.store.versions(li["lid"])]
    keys = {}  # equivalence key -> canonical vid of the class it names
    for member, r in rows.items():
        k = _key_of(lib, member)
        if k:
            keys.setdefault(k, r["canonical"])
    written = []
    for vid in sorted(vids, key=lambda v: _order(lib, v)):
        if vid in rows or not lib.store.has_version(vid):
            continue
        body = _body(lib, vid)
        k = ekey(body)
        if k is None:
            continue
        profile = PROFILES[body["type"]]
        canonical, method = vid, "self"
        followed_predecessor = False
        for p in body.get("prev", []):
            pr = rows.get(p)
            if pr is None:
                continue
            followed_predecessor = True
            if ekey(_body(lib, p)) == k:  # same key as its predecessor: inherit the predecessor's mapping
                canonical = pr["canonical"]
                method = "manual" if pr["method"] == "manual" else ("ekey" if canonical != vid else "self")
            break  # (a changed key stands alone, for review)
        if not followed_predecessor and k in keys:
            canonical, method = keys[k], "ekey"
        row = _write(lib, vid, canonical, method, profile)
        rows[vid] = row
        keys.setdefault(k, canonical)
        written.append(row)
    return written


def _order(lib, vid: str):
    """Process predecessors before successors, and older lineages' versions first."""
    return (len(lib.ancestors(vid)), vid)


def _key_of(lib, vid: str) -> str | None:
    return ekey(_body(lib, vid)) if lib.store.has_version(vid) else None


def classes(lib) -> dict[str, list[str]]:
    """``{canonical: [members...]}`` (a canonical lists itself), members sorted."""
    out: dict[str, list[str]] = {}
    for member, r in _rows(lib).items():
        out.setdefault(r["canonical"], []).append(member)
    return {c: sorted(m) for c, m in sorted(out.items())}


def equivalents(lib, vid: str) -> list[str]:
    return classes(lib).get(resolve(lib, vid), [vid])


def make_canonical(lib, vid: str) -> None:
    """Make ``vid`` the canonical member of its class (a person's choice of which instance the others point at)."""
    rows = _rows(lib)
    old = rows[vid]["canonical"]
    if old == vid:
        return
    for member, r in rows.items():
        if r["canonical"] == old:
            _write(lib, member, vid, "self" if member == vid else (r["method"] if r["method"] != "self" else "ekey"), r["profile"])


def merge(lib, a: str, b: str) -> None:
    """Declare that the class of ``a`` and the class of ``b`` are the same thing, with ``b``'s canonical as the canonical."""
    rows = _rows(lib)
    if resolve(lib, a) == resolve(lib, b):
        return
    target = rows[b]["canonical"]
    for member, r in list(rows.items()):
        if r["canonical"] == rows[a]["canonical"]:
            _write(lib, member, target, "manual", r["profile"])


def separate(lib, vid: str) -> None:
    """Declare that ``vid`` is its own thing (a manual decision that automatic runs keep)."""
    rows = _rows(lib)
    r = rows[vid]
    others = sorted(m for m, x in rows.items() if x["canonical"] == r["canonical"] and m != vid)
    if r["canonical"] == vid and others:  # it was the canonical: promote another member
        new = others[0]
        for m in others:
            x = rows[m]
            _write(lib, m, new, x["method"] if m != new else "self", x["profile"])
    _write(lib, vid, vid, "manual", r["profile"])


def review(lib) -> list[dict]:
    """Versions whose key changed from their predecessor's, so they stopped following its mapping: ``{"member", "was"}``."""
    out = []
    for member, r in _rows(lib).items():
        if r["method"] != "self":
            continue
        body = _body(lib, member)
        for p in body.get("prev", []):
            pr = _rows(lib).get(p)
            if pr and pr["canonical"] != p and ekey(_body(lib, p)) != ekey(body):
                out.append({"member": member, "was": pr["canonical"]})
    return out
