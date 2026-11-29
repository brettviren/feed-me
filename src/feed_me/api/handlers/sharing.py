"""Publishing, grants, advisories, kitchens and the messages that are refused until a capability exists (protocol.md 5.5 to 5.7)."""

from ... import kitchens
from ..context import Ctx
from ..errors import ProtocolError
from ..registry import message, need


@message("publish", action="publish", idem=True)
def publish(ctx: Ctx, body: dict) -> dict:
    vids = need(body, "vids")
    return {"published": ctx.hub.publish(ctx.principal.account, vids)}


@message("withdraw", action="publish", idem=True)
def withdraw(ctx: Ctx, body: dict) -> dict:
    ctx.hub.withdraw(ctx.principal.account, need(body, "vid"))
    return {}


@message("grant-offer", action="grant", idem=True)
def grant_offer(ctx: Ctx, body: dict) -> dict:
    grantee, selector = need(body, "grantee", "selector")
    return ctx.hub.grant(ctx.principal.account, grantee, selector, follow_new=bool(body.get("follow_new")))


def _described(ctx: Ctx, g: dict) -> dict:
    """A grant with what a person needs to read it: who it is from or to, and the name of what it covers."""
    sel = g["selector"]
    if "catalog" in sel:
        rec = ctx.store.get_record(sel["catalog"])
        what = {"kind": "catalog", "name": rec["name"] if rec else None}
    elif "folder" in sel:
        what = {"kind": "folder", "name": next((i["name"] for c in ctx.store.list_records("catalog", owner=g["owner"]) for i in c.get("items", []) if i["eid"] == sel["folder"]), None)}
    elif "lineage" in sel:
        li = ctx.store.lineage(sel["lineage"])
        head = (ctx.store.heads(sel["lineage"]) or [None])[-1]
        what = {"kind": li["type"] if li else "recipe", "name": ctx.store.get_version(head)["body"].get("name") if head else None}
    else:
        what = {"kind": "kinds", "name": None}
    return {**g, "owner_handle": ctx.hub.handle_of(g["owner"]), "grantee_handle": None if g["grantee"] == "*" else ctx.hub.handle_of(g["grantee"]), "covers": what}


@message("grant-list", action="read")
def grant_list(ctx: Ctx, body: dict) -> dict:
    direction = body.get("direction", "made")
    p, hub = ctx.principal, ctx.hub
    if direction == "made":
        rows = hub.grants(p.account)
    elif direction == "offered":
        rows = hub.offers(p.account)
    elif direction == "active":
        rows = hub._active_grants(p.account)
    else:
        raise ProtocolError(400, "malformed", "direction is made, offered or active")
    return {"grants": [_described(ctx, g) for g in rows]}


@message("grant-accept", action="grant", idem=True)
def grant_accept(ctx: Ctx, body: dict) -> dict:
    return ctx.hub.accept_grant(ctx.principal.account, need(body, "id"))


@message("grant-decline", action="grant", idem=True)
def grant_decline(ctx: Ctx, body: dict) -> dict:
    ctx.hub.decline_grant(ctx.principal.account, need(body, "id"))
    return {}


@message("grant-revoke", action="grant", idem=True)
def grant_revoke(ctx: Ctx, body: dict) -> dict:
    ctx.hub.revoke(ctx.principal.account, need(body, "id"))
    return {}


@message("advise", action="publish", idem=True)
def advise(ctx: Ctx, body: dict) -> dict:
    vid, advice, reason = need(body, "vid", "advice", "reason")
    return ctx.hub.advise(ctx.principal.account, vid, advice, reason, body.get("by"))


# ---- kitchens ---------------------------------------------------------------------------------------------------------------------


@message("kitchen-list", action="read")
def kitchen_list(ctx: Ctx, body: dict) -> dict:
    p = ctx.principal
    ks = [k for k in ctx.hub.kitchens(p.account) if p.scope != "cook" or k["id"] == p.kitchen]
    now = ctx.env.now()
    out = []
    for k in ks:
        mine = next((m for m in kitchens.members(k, now) if m["uid"] in p.uids), {})
        out.append({"id": k["id"], "name": k.get("name"), "role": mine.get("role"), "until": mine.get("until"), "members": ctx.hub.kitchen_members(p.account, k["id"])})
    return {"kitchens": out}


@message("kitchen-create", action="kitchen-admin", idem=True)
def kitchen_create(ctx: Ctx, body: dict) -> dict:
    return ctx.hub.create_kitchen(ctx.principal.account, need(body, "name"), cooks=body.get("cooks"))


@message("kitchen-member-set", action="kitchen-admin", idem=True)
def kitchen_member_set(ctx: Ctx, body: dict) -> dict:
    changes = {k: body[k] for k in ("role", "until") if k in body}
    return ctx.hub.set_member(ctx.principal.account, need(body, "kitchen"), need(body, "uid"), **changes)


@message("kitchen-member-remove", action="kitchen-admin", idem=True)
def kitchen_member_remove(ctx: Ctx, body: dict) -> dict:
    ctx.hub.remove_member(ctx.principal.account, need(body, "kitchen"), need(body, "uid"))
    return {}


@message("kitchen-leave", action="kitchen-admin", idem=True)
def kitchen_leave(ctx: Ctx, body: dict) -> dict:
    p = ctx.principal
    ctx.hub.remove_member(p.account, need(body, "kitchen"), p.account)
    return {}


@message("kitchen-reconcile", action="kitchen", idem=True)
def kitchen_reconcile(ctx: Ctx, body: dict) -> dict:
    kid = need(body, "kitchen")
    ctx.auth.require(ctx.principal, "kitchen", kid)
    return {"rows": ctx.hub.kitchen_reconcile(ctx.principal.account, kid, body.get("vids"))}


@message("kitchen-equate", action="kitchen", idem=True)
def kitchen_equate(ctx: Ctx, body: dict) -> dict:
    kid = need(body, "kitchen")
    ctx.auth.require(ctx.principal, "kitchen", kid)
    ctx.hub.kitchen_equate(ctx.principal.account, kid, need(body, "a"), need(body, "b"))
    return {}


# ---- what the backend does not offer yet: the capability is off in `ping`, so these say so ------------------------------------------


def _off(name: str, capability: str):
    @message(name, action="read", idem=False)
    def handler(ctx: Ctx, body: dict):
        raise ProtocolError(403, "capability", f"this backend does not offer {capability}")

    handler.__name__ = name.replace("-", "_")
    return handler


for _name, _cap in (("request", "requests"), ("request-status", "requests"), ("push-subscribe", "Web Push"), ("push-unsubscribe", "Web Push"),
                    ("push-timer", "Web Push"), ("push-cancel", "Web Push"), ("barcode-lookup", "barcode lookup")):
    _off(_name, _cap)
