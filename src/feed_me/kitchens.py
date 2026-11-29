"""Kitchens: membership, who may read and write which records, and the authorized merge (docs/design/kitchens.md).

A kitchen is a context that several users share.  The functions here take the writer as ``uids``, the set of every ``uid`` the
authenticated account owns (docs/design/id-auth.md 6.3), and ``now`` or an :class:`Env`, because membership can end by itself
(``until``) and is decided when access is asked for.

Records involved: ``kitchen`` (members, equipment, supply), and the ``shopping_list`` and ``session`` records that name a kitchen.
They are collaborative, so a writer's copy is never stored over the hub's: :func:`merge` applies it one field group and one item
at a time, refuses what the writer may not change, and reports it.
"""

import copy
from dataclasses import dataclass, field

from . import contacts
from .env import Env
from .store import COLLECTIONS, Store, StoreError

ROLES = ("guest", "cook", "owner")
_RANK = {r: i for i, r in enumerate(ROLES)}
COLLABORATIVE = ("kitchen", "shopping_list", "session")
_SETTLED = ("kind", "id", "type", "owner", "created", "stamp")  # not field groups: never taken from a writer's copy of an existing record


class KitchenError(ValueError):
    """A membership operation that is refused (not an owner, the last owner, unknown kitchen, ...)."""


@dataclass
class MergeReport:
    created: bool = False
    applied: int = 0  # item and field-group changes taken
    rejected: list[dict] = field(default_factory=list)  # {"coll", "eid", "why"}; the rest of the record is still merged

    @property
    def stored(self) -> bool:
        return self.created or self.applied > 0


# ---- membership -------------------------------------------------------------------------------------------------------------


def _live(member: dict, now: str) -> bool:
    return not member.get("deleted") and (member.get("until") is None or member["until"] > now)


def role_of(kitchen: dict, uids, now: str) -> str | None:
    """The best role any of ``uids`` holds in an active membership, or ``None``."""
    best = None
    for m in kitchen.get("members", []):
        if m["uid"] in uids and _live(m, now) and (best is None or _RANK[m["role"]] > _RANK[best]):
            best = m["role"]
    return best


def kitchen(store: Store, kid: str | None) -> dict | None:
    rec = store.get_record(kid) if kid else None
    return rec if rec is not None and rec["type"] == "kitchen" and not rec.get("deleted") else None


def kitchens_of(store: Store, uids, now: str) -> list[dict]:
    """The kitchens an account is an active member of."""
    return [k for k in store.list_records("kitchen") if role_of(k, uids, now) is not None]


def members(kitchen_rec: dict, now: str) -> list[dict]:
    return [m for m in kitchen_rec.get("members", []) if _live(m, now)]


def pinned_versions(kitchen_rec: dict) -> set[str]:
    """The equipment and ingredient versions a kitchen's items pin: what its members may read (kitchens.md 8.1)."""
    out = set()
    for coll, key in (("equipment", "equipment"), ("supply", "ingredient")):
        for item in kitchen_rec.get(coll, []):
            vid = item[key].get("vid")
            if not item.get("deleted") and vid:
                out.add(vid)
    return out


def bound_records(store: Store, kid: str) -> list[dict]:
    """The shopping lists and sessions that name a kitchen."""
    return [r for t in ("shopping_list", "session") for r in store.list_records(t) if r.get("kitchen") == kid]


# ---- who may read and write ---------------------------------------------------------------------------------------------------

_KITCHEN_WRITE = {None: {"owner"}, "members": {"owner"}, "equipment": {"owner", "cook"}, "supply": {"owner", "cook"}}


def may_read(store: Store, uids, rec: dict, now: str) -> bool:
    t = rec["type"]
    if t == "kitchen":
        return role_of(rec, uids, now) is not None
    if rec["owner"] in uids:
        return True  # a creator keeps read access to their own lists and sessions after leaving (kitchens.md 4, K10)
    k = kitchen(store, rec.get("kitchen"))
    if k is None or role_of(k, uids, now) is None:
        return False
    if t == "shopping_list":
        return True
    return t == "session" and bool(set(uids) & set(rec.get("participants", [])))


def may_write(store: Store, uids, rec: dict, coll: str | None, now: str) -> bool:
    """May the writer change ``coll`` of ``rec`` (``None``: the record's own fields)?  Creators must still be active members."""
    t = rec["type"]
    if t == "kitchen":
        role = role_of(rec, uids, now)
        return role is not None and role in _KITCHEN_WRITE[coll]
    k = kitchen(store, rec.get("kitchen"))
    creator = rec["owner"] in uids
    if t == "shopping_list":
        if k is None:
            return creator  # not tied to a kitchen: private
        role = role_of(k, uids, now)
        if role is None:
            return False
        return True if coll == "items" else (creator or role in ("owner", "cook"))
    if t == "session":
        if k is None or role_of(k, uids, now) is None:
            return False
        if coll in ("events", "notes"):
            return creator or bool(set(uids) & set(rec.get("participants", [])))
        return creator
    return False


# ---- operations that need no writer's copy ----------------------------------------------------------------------------------


def create(store: Store, env: Env, actor: str, name: str, *, cooks: int | None = None) -> dict:
    """A new kitchen of which ``actor`` is the first owner."""
    rec = {"kind": "record", "type": "kitchen", "id": env.uuid(), "owner": actor, "created": env.now(), "stamp": env.stamp(), "name": name,
           "members": [{"eid": env.uuid(), "stamp": env.stamp(), "uid": actor, "role": "owner"}]}
    if cooks:
        rec["cooks"] = cooks
    store.put_record(rec)
    return rec


def _member_item(kitchen_rec: dict, uid: str) -> dict | None:
    return next((m for m in kitchen_rec.get("members", []) if m["uid"] == uid and not m.get("deleted")), None)


def _put_member(store: Store, env: Env, k: dict, item: dict) -> dict:
    items = [m for m in k.get("members", []) if m["eid"] != item["eid"]] + [item]
    rec = {**k, "members": items, "stamp": env.stamp()}
    store.put_record(rec)
    return rec


def add_member(store: Store, env: Env, kid: str, uid: str, role: str, until: str | None = None) -> dict:
    """Make ``uid`` a member (or change their role and end date).  This is the *effect* of an approved invitation; who may ask for it
    is decided by the approval (:mod:`auth`), not here."""
    k = kitchen(store, kid)
    if k is None:
        raise KitchenError("no such kitchen")
    if role not in ROLES:
        raise KitchenError(f"unknown role {role!r}")
    item = _member_item(k, uid)
    new = {"eid": item["eid"] if item else env.uuid(), "stamp": env.stamp(), "uid": uid, "role": role}
    if until:
        new["until"] = until
    return _put_member(store, env, k, new)


def _owners(k: dict, now: str, excluding: str | None = None) -> list[dict]:
    return [m for m in members(k, now) if m["role"] == "owner" and m["uid"] != excluding]


def set_member(store: Store, env: Env, actor_uids, kid: str, uid: str, *, role: str | None = None, until: str | None = ...) -> dict:
    """An owner changes a member's role or end date (``until=None`` removes the end date).  Making someone an owner needs a verified contact."""
    now = env.now()
    k = kitchen(store, kid)
    if k is None or role_of(k, actor_uids, now) != "owner":
        raise KitchenError("only an owner changes members")
    item = _member_item(k, uid)
    if item is None:
        raise KitchenError("not a member")
    new = {**item, "stamp": env.stamp()}
    if role is not None:
        if role not in ROLES:
            raise KitchenError(f"unknown role {role!r}")
        if role == "owner" and item["role"] != "owner" and not verified_for_owner(store, actor_uids, uid):
            raise KitchenError("the owner role needs a contact you verified in person")
        if item["role"] == "owner" and role != "owner" and not _owners(k, now, excluding=uid):
            raise KitchenError("a kitchen keeps at least one owner")
        new["role"] = role
    if until is not ...:
        new.pop("until", None)
        if until:
            new["until"] = until
    return _put_member(store, env, k, new)


def remove_member(store: Store, env: Env, actor_uids, kid: str, uid: str) -> dict:
    """An owner removes a member, or a member leaves (``uid`` is theirs).  The last owner cannot go."""
    now = env.now()
    k = kitchen(store, kid)
    if k is None:
        raise KitchenError("no such kitchen")
    item = _member_item(k, uid)
    if item is None:
        raise KitchenError("not a member")
    if not (uid in actor_uids or role_of(k, actor_uids, now) == "owner"):
        raise KitchenError("only an owner removes another member")
    if item["role"] == "owner" and not _owners(k, now, excluding=uid):
        raise KitchenError("a kitchen keeps at least one owner (delete the kitchen instead)")
    return _put_member(store, env, k, {**item, "stamp": env.stamp(), "deleted": True})


def verified_for_owner(store: Store, actor_uids, target: str) -> bool:
    return any((c := contacts.get(store, u, target)) is not None and c.get("verified") and contacts.are_contacts(store, u, target)
               for u in actor_uids)


# ---- the authorized merge -----------------------------------------------------------------------------------------------------


def _newer(item: dict, cur: dict) -> bool:
    if item["stamp"] != cur["stamp"]:
        return item["stamp"] > cur["stamp"]
    return bool(item.get("deleted")) and not cur.get("deleted")


def _fields(rec: dict, colls) -> dict:
    return {k: v for k, v in rec.items() if k not in _SETTLED and k not in colls}


def merge(store: Store, env: Env, uids, incoming: dict) -> MergeReport:
    """Take a writer's copy of a kitchen, shopping list or session into the store.  See the module docstring.

    A record the store does not have is created if the writer may create it.  One it has is merged: field groups by record stamp, items
    by ``eid`` with the later stamp winning and a tombstone beating an older write.  Anything the writer may not change is left as it
    was and listed in the report.
    """
    t = incoming["type"]
    if t not in COLLABORATIVE:
        raise KitchenError(f"{t} is not a collaborative record")
    uids = set(uids)
    now = env.now()
    have = store.get_record(incoming["id"])
    rep = MergeReport()
    if have is None:
        return _create(store, uids, incoming, now, rep)
    if have["type"] != t or have["owner"] != incoming["owner"]:
        rep.rejected.append({"why": "that ID belongs to another record"})
        return rep
    if not may_read(store, uids, have, now):
        rep.rejected.append({"why": "no access"})
        return rep
    colls = COLLECTIONS[t]
    merged = copy.deepcopy(have)

    new_fields = _fields(incoming, colls)
    if new_fields != _fields(have, colls) and incoming["stamp"] > have["stamp"]:
        why = _field_problem(store, uids, have, new_fields, now)
        if why:
            rep.rejected.append({"coll": None, "why": why})
        else:
            for k in [k for k in _fields(have, colls) if k not in new_fields]:
                merged.pop(k)
            merged.update(new_fields)
            rep.applied += 1

    for coll in colls:
        by = {i["eid"]: i for i in merged.get(coll, [])}
        order = [i["eid"] for i in merged.get(coll, [])]
        for item in incoming.get(coll, []):
            cur = by.get(item["eid"])
            if cur is not None and not _newer(item, cur):
                continue
            if cur is not None and {k: v for k, v in item.items() if k != "stamp"} == {k: v for k, v in cur.items() if k != "stamp"}:
                continue
            why = _item_problem(store, uids, have, coll, item, cur, now)
            if why:
                rep.rejected.append({"coll": coll, "eid": item["eid"], "why": why})
                continue
            by[item["eid"]] = item
            if item["eid"] not in order:
                order.append(item["eid"])
            rep.applied += 1
        if order:
            merged[coll] = [by[e] for e in order]
        else:
            merged.pop(coll, None)

    if t == "kitchen" and not _owners(merged, now):
        merged["members"] = have["members"]
        rep.rejected.append({"coll": "members", "why": "a kitchen keeps at least one owner"})
    if rep.applied:
        merged["stamp"] = max(have["stamp"], incoming["stamp"])
        try:
            store.put_record(merged)
        except StoreError as e:
            rep.applied = 0
            rep.rejected.append({"why": f"refused: {e}"})
    return rep


def _field_problem(store: Store, uids, have: dict, new_fields: dict, now: str) -> str | None:
    if not may_write(store, uids, have, None, now):
        return "may not change this record's fields"
    if "kitchen" in have and new_fields.get("kitchen") != have["kitchen"]:
        return "the kitchen cannot change once set"
    if have["type"] == "shopping_list" and "kitchen" not in have and "kitchen" in new_fields:
        k = kitchen(store, new_fields["kitchen"])
        if k is None or role_of(k, uids, now) is None:
            return "not a member of that kitchen"
    if have["type"] == "session":
        k = kitchen(store, have["kitchen"])
        for u in new_fields.get("participants", []):
            m = _member_item(k, u) if k else None
            if m is None or not _live(m, now):
                return "participants must be active members of the kitchen"
    return None


def _item_problem(store: Store, uids, have: dict, coll: str, item: dict, cur: dict | None, now: str) -> str | None:
    t = have["type"]
    if t == "kitchen" and coll == "members":
        return _member_problem(store, uids, have, item, cur, now)
    if not may_write(store, uids, have, coll, now):
        return f"may not change {coll}"
    if t == "session" and item.get("by") is not None and item["by"] not in uids:
        return "an event or note must be written by its author"
    if t == "shopping_list" and coll == "items" and item.get("checked") and (cur is None or cur.get("checked") != item["checked"]):
        if item["checked"]["by"] not in uids:
            return "a tick must be made by the person ticking"
    return None


def _member_problem(store: Store, uids, have: dict, item: dict, cur: dict | None, now: str) -> str | None:
    role = role_of(have, uids, now)
    if role is None:
        return "no access"
    if item["uid"] in uids and item.get("deleted") and cur is not None:
        return None  # leaving is always allowed (the last-owner rule is checked after the merge)
    if role != "owner":
        return "only an owner changes members"
    other = _member_item(have, item["uid"])
    if cur is None or other is None or other["eid"] != item["eid"]:
        return "members are added through an invitation the person redeems"
    if item["uid"] != cur["uid"]:
        return "a member item cannot change person"
    if item.get("role") == "owner" and cur["role"] != "owner" and not verified_for_owner(store, uids, item["uid"]):
        return "the owner role needs a contact you verified in person"
    return None


def _create(store: Store, uids: set, rec: dict, now: str, rep: MergeReport) -> MergeReport:
    t = rec["type"]
    if rec["owner"] not in uids:
        rep.rejected.append({"why": "a record is created by its owner"})
        return rep
    if t == "kitchen":
        ms = rec.get("members", [])
        if len(ms) != 1 or ms[0]["uid"] not in uids or ms[0]["role"] != "owner" or ms[0].get("deleted"):
            rep.rejected.append({"coll": "members", "why": "a new kitchen starts with its creator as the only owner"})
            return rep
    else:
        kid = rec.get("kitchen")
        k = kitchen(store, kid) if kid else None
        if kid and (k is None or role_of(k, uids, now) is None):
            rep.rejected.append({"why": "not a member of that kitchen"})
            return rep
        if t == "session":
            bad = [u for u in rec.get("participants", []) if (m := _member_item(k, u)) is None or not _live(m, now)]
            if bad:
                rep.rejected.append({"why": "participants must be active members of the kitchen"})
                return rep
            if any(i.get("by") not in uids for c in ("events", "notes") for i in rec.get(c, [])):
                rep.rejected.append({"why": "an event or note must be written by its author"})
                return rep
        if t == "shopping_list" and any(i["checked"]["by"] not in uids for i in rec.get("items", []) if i.get("checked")):
            rep.rejected.append({"why": "a tick must be made by the person ticking"})
            return rep
    try:
        store.put_record(rec)
    except StoreError as e:
        rep.rejected.append({"why": f"refused: {e}"})
        return rep
    rep.created = True
    return rep
