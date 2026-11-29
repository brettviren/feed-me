"""Contacts: the relationship that lets two users share (docs/design/id-auth.md 7.2 to 7.4).

A contact is a class P record each side holds about the other (``owner`` is this side, ``other`` the other).  It conveys no access
by itself; it says who may be offered a share.  The two records are created together by the backend when an introduction is approved or
an in-person exchange completes, so a user cannot make themselves a contact of someone by writing a record: replication refuses it
(:func:`accept_edit`).  Either side removing the contact ends it for both.
"""

from .env import Env
from .store import Store

EDITABLE = ("petname", "trusted", "removed")  # what a device may change about a contact it holds


def _active(rec: dict | None) -> bool:
    return rec is not None and "removed" not in rec and not rec.get("deleted")


def get(store: Store, owner: str, other: str) -> dict | None:
    """The record ``owner`` holds about ``other`` (even a removed one)."""
    return next((r for r in store.list_records("contact", owner=owner) if r["other"] == other), None)


def contacts(store: Store, owner: str) -> list[dict]:
    """The active contacts of ``owner``, by handle."""
    return sorted((r for r in store.list_records("contact", owner=owner) if _active(r)), key=lambda r: (r.get("handle", ""), r["other"]))


def are_contacts(store: Store, a: str, b: str) -> bool:
    """Both sides hold an active record about the other."""
    return _active(get(store, a, b)) and _active(get(store, b, a))


def is_trusted(store: Store, owner: str, other: str) -> bool:
    """``owner`` marked ``other`` trusted: grants from ``other`` take effect without a separate acceptance."""
    rec = get(store, owner, other)
    return _active(rec) and bool(rec.get("trusted")) and are_contacts(store, owner, other)


def _profile(store: Store, uid: str) -> dict:
    u = store.get_record(uid)
    out = {}
    if u and u["type"] == "user":
        out["handle"] = u["handle"]
        if "display_name" in u:
            out["display_name"] = u["display_name"]
    return out


def form(store: Store, env: Env, a: str, b: str, how: str, *, verified: bool = False) -> tuple[dict, dict]:
    """Make ``a`` and ``b`` contacts of each other (idempotent).  ``how`` is ``code`` or ``scan``; ``verified`` marks that they met."""
    if a == b:
        raise ValueError("a user is not their own contact")
    out = []
    for owner, other in ((a, b), (b, a)):
        have = get(store, owner, other)
        if have is None:
            rec = {"kind": "record", "type": "contact", "id": env.uuid(), "owner": owner, "created": env.now(), "stamp": env.stamp(),
                   "other": other, "how": how, "formed": env.now(), **_profile(store, other)}
        else:
            rec = {k: v for k, v in have.items() if k != "removed"}
            rec["stamp"] = env.stamp()
            if "removed" in have:
                rec.update(how=how, formed=env.now())
            rec.update(_profile(store, other))
        if verified:
            rec["verified"] = True
        store.put_record(rec)
        out.append(rec)
    return out[0], out[1]


def _edit(store: Store, env: Env, owner: str, other: str, **changes) -> dict:
    rec = get(store, owner, other)
    if rec is None or not _active(rec):
        raise ValueError("no such contact")
    rec = {**rec, **{k: v for k, v in changes.items() if v is not None}, "stamp": env.stamp()}
    for k, v in changes.items():
        if v is None:
            rec.pop(k, None)
    store.put_record(rec)
    return rec


def set_petname(store: Store, env: Env, owner: str, other: str, petname: str | None) -> dict:
    """Your own name for a contact (shown beside their self-chosen display name, so impersonation by display name needs more)."""
    return _edit(store, env, owner, other, petname=petname)


def set_trusted(store: Store, env: Env, owner: str, other: str, trusted: bool) -> dict:
    return _edit(store, env, owner, other, trusted=True if trusted else None)


def remove(store: Store, env: Env, owner: str, other: str) -> None:
    """End the contact for both sides.  Grants already accepted stay accepted (what was adopted is not taken back)."""
    for o, t in ((owner, other), (other, owner)):
        rec = get(store, o, t)
        if rec is not None and _active(rec):
            store.put_record({**rec, "removed": env.now(), "stamp": env.stamp()})


def accept_edit(store: Store, incoming: dict) -> dict | None:
    """What a device may send about a contact record it holds: only :data:`EDITABLE` fields change, and only on a record the backend
    already has.  Returns the record to store, or ``None`` when the line is not acceptable (a contact cannot be made by a device)."""
    have = store.get_record(incoming.get("id", ""))
    if have is None or have["type"] != "contact" or have["owner"] != incoming.get("owner") or have["other"] != incoming.get("other"):
        return None
    if have["stamp"] >= incoming.get("stamp", ""):
        return None
    out = {k: v for k, v in have.items() if k not in EDITABLE}
    out["stamp"] = incoming["stamp"]
    for k in EDITABLE:
        if k in incoming:
            out[k] = incoming[k]
    if "removed" in have and "removed" not in incoming:
        out["removed"] = have["removed"]  # a device cannot revive a removed contact; both sides must re-form it
    return out


# ---- in-person exchange (id-auth 7.4) ---------------------------------------------------------------------------------------


def scan(store: Store, env: Env, a: str, b: str, fingerprint: str | None = None, ttl: int = 600) -> bool:
    """``a`` scanned ``b``'s code.  When ``b`` has scanned ``a`` within ``ttl`` seconds the two become verified contacts and this
    returns True; otherwise it waits for the other scan and returns False."""
    if a == b:
        raise ValueError("a user cannot scan themselves")
    db = store.db
    cutoff = env.offset(-ttl)
    with db:
        db.execute("DELETE FROM scan WHERE at < ?", (cutoff,))
        if db.execute("SELECT 1 FROM scan WHERE a = ? AND b = ?", (b, a)).fetchone():
            db.execute("DELETE FROM scan WHERE (a = ? AND b = ?) OR (a = ? AND b = ?)", (a, b, b, a))
            done = True
        else:
            db.execute("INSERT OR REPLACE INTO scan VALUES (?,?,?,?)", (a, b, fingerprint, env.now()))
            done = False
    if done:
        form(store, env, a, b, "scan", verified=True)
    return done
