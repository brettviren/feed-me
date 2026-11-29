"""Linking devices, the account, its devices, invitations, approvals, contacts and notices (protocol.md 5.1 to 5.3)."""

from dataclasses import asdict

from ... import contacts
from ...auth import check_string
from ..context import Ctx
from ..errors import ProtocolError
from ..registry import message, need


def _enrollment(ctx: Ctx, e) -> dict:
    d = asdict(e)
    d["backend_id"] = ctx.auth.backend_id()
    return {k: v for k, v in d.items() if v is not None or k in ("kitchen",)}


@message("enroll", auth="none", idem=True)
def enroll(ctx: Ctx, body: dict) -> dict:
    code, device_id, cred_hash = need(body, "code", "device_id", "cred_hash")
    e = ctx.auth.enroll(code=code, uid=body.get("uid"), device_id=device_id, label=body.get("label") or "device", cred_hash=cred_hash,
                        handle=body.get("handle"), device_key=body.get("device_key"), address=ctx.address)
    return _enrollment(ctx, e)


@message("register", auth="none", idem=True)
def register(ctx: Ctx, body: dict) -> dict:
    uid, handle, device_id, cred_hash = need(body, "uid", "handle", "device_id", "cred_hash")
    if ctx.auth.policy.registration != "open":
        raise ProtocolError(403, "capability", "this backend does not take open registrations")
    e = ctx.auth.register_open(uid=uid, handle=handle, device_id=device_id, label=body.get("label") or "device", cred_hash=cred_hash,
                               device_key=body.get("device_key"))
    return _enrollment(ctx, e)


@message("enroll-status", auth="pending")
def enroll_status(ctx: Ctx, body: dict) -> dict:
    device_id = need(body, "device_id")
    if not ctx.token:
        raise ProtocolError(401, "", "authentication required")
    return _enrollment(ctx, ctx.auth.enroll_status(device_id, ctx.token))


@message("recover", auth="none", idem=True)
def recover(ctx: Ctx, body: dict) -> dict:
    handle, code = need(body, "handle", "code")
    inv = ctx.auth.recover(handle, code, address=ctx.address)
    return {"code": inv.code, "id": inv.id, "expires": inv.expires}


@message("me")
def me(ctx: Ctx, body: dict) -> dict:
    p, a = ctx.principal, ctx.auth
    acct = a.account(p.account)
    device = next((d for d in a.devices(p) if d["id"] == p.device), {})
    subs = [{"id": "own"}] + [
        {"id": f"kitchen:{k['id']}", "name": k.get("name"), **{x: v for x, v in _role(ctx, k).items()}}
        for k in ctx.hub.kitchens(p.account) if p.scope != "cook" or k["id"] == p.kitchen
    ] + [{"id": "shared"}]
    n, unread = ctx.store.db.execute("SELECT COALESCE(MAX(n), 0), COALESCE(SUM(read IS NULL), 0) FROM notice WHERE account = ?", (p.account,)).fetchone()
    return {
        "account": {"uid": acct["uid"], "handle": acct["handle"], "uids": sorted(acct["uids"]), "primary": acct["uid"],
                    "capabilities": p.capabilities, "quota": acct["quota"]},
        "device": device, "subscriptions": subs, "unread": unread, "notices": n,
    }


def _role(ctx: Ctx, kitchen: dict) -> dict:
    from ... import kitchens

    now = ctx.env.now()
    me_ = next((m for m in kitchens.members(kitchen, now) if m["uid"] in ctx.principal.uids), {})
    return {"role": me_.get("role"), "until": me_.get("until")}


# ---- devices ------------------------------------------------------------------------------------------------------------------


@message("device-list", action="read")
def device_list(ctx: Ctx, body: dict) -> dict:
    return {"devices": ctx.auth.devices(ctx.principal)}


@message("device-rename", action="device-admin", idem=True)
def device_rename(ctx: Ctx, body: dict) -> dict:
    device_id, label = need(body, "device_id", "label")
    ctx.auth.rename_device(ctx.principal, device_id, label)
    return {}


@message("device-revoke", action="device-admin", idem=True)
def device_revoke(ctx: Ctx, body: dict) -> dict:
    ctx.auth.revoke_device(ctx.principal, need(body, "device_id"), body.get("confirmation"))
    return {}


@message("step-up", action="device-admin", idem=True)
def step_up(ctx: Ctx, body: dict) -> dict:
    """How to confirm a dangerous action: a person with one device just says so; otherwise another device of the account approves."""
    action = need(body, "action")
    if not ctx.auth._others(ctx.principal):
        return {"method": "present"}
    aid = ctx.auth.request_step_up(ctx.principal, action)
    return {"method": "approval", "confirmation": aid, "check": check_string(ctx.principal.device, action)}


@message("account-delete", action="delete-account", idem=True)
def account_delete(ctx: Ctx, body: dict) -> dict:
    ctx.auth.delete_account(ctx.principal, body.get("confirmation"))
    return {}


# ---- invitations and approvals ----------------------------------------------------------------------------------------------


@message("invite-create", action="invite", idem=True)
def invite_create(ctx: Ctx, body: dict) -> dict:
    purpose = need(body, "purpose")
    inv = ctx.auth.create_invite(
        ctx.principal, purpose, kind=body.get("kind", "typed"), ttl=body.get("ttl"), kitchen=body.get("kitchen"), role=body.get("role", "guest"),
        until=body.get("until"), selector=body.get("selector"), scope=body.get("scope", "full"), for_handle=body.get("for_handle"),
        confirmation=body.get("confirmation"))
    return {"code": inv.code, "id": inv.id, "purpose": inv.purpose, "kind": inv.kind, "expires": inv.expires}


@message("invite-redeem", action="contact", idem=True)
def invite_redeem(ctx: Ctx, body: dict) -> dict:
    return ctx.auth.redeem(ctx.principal, need(body, "code"), handle=body.get("handle"), address=ctx.address)


@message("invite-list", action="invite")
def invite_list(ctx: Ctx, body: dict) -> dict:
    return {"invites": ctx.auth.invites(ctx.principal)}


@message("invite-cancel", action="invite", idem=True)
def invite_cancel(ctx: Ctx, body: dict) -> dict:
    ctx.auth.cancel_invite(ctx.principal, need(body, "id"))
    return {}


@message("approval-list", action="approve")
def approval_list(ctx: Ctx, body: dict) -> dict:
    return {"approvals": ctx.auth.approvals(ctx.principal)}


@message("approval-decide", action="approve", idem=True)
def approval_decide(ctx: Ctx, body: dict) -> dict:
    return ctx.auth.decide(ctx.principal, need(body, "id"), bool(need(body, "approve")))


# ---- contacts -----------------------------------------------------------------------------------------------------------------


@message("contact-list", action="contact")
def contact_list(ctx: Ctx, body: dict) -> dict:
    return {"contacts": contacts.contacts(ctx.store, ctx.principal.account)}


@message("contact-remove", action="contact", idem=True)
def contact_remove(ctx: Ctx, body: dict) -> dict:
    contacts.remove(ctx.store, ctx.env, ctx.principal.account, need(body, "uid"))
    return {}


@message("contact-set-petname", action="contact", idem=True)
def contact_set_petname(ctx: Ctx, body: dict) -> dict:
    contacts.set_petname(ctx.store, ctx.env, ctx.principal.account, need(body, "uid"), body.get("petname"))
    return {}


@message("contact-scan", action="contact", idem=True)
def contact_scan(ctx: Ctx, body: dict) -> dict:
    return {"verified": ctx.auth.scan_contact(ctx.principal, need(body, "uid"), body.get("fingerprint"))}


# ---- notices ------------------------------------------------------------------------------------------------------------------


@message("notices", action="read")
def notices(ctx: Ctx, body: dict) -> dict:
    rows = ctx.auth.notices(ctx.principal, int(body.get("since", 0)), min(int(body.get("limit", 200)), ctx.limits.page_lines))
    for n in rows:                      # a person is named by handle, so the page can say who without knowing every uid
        for key in ("by", "member"):
            if isinstance(n["data"].get(key), str) and (handle := ctx.hub.handle_of(n["data"][key])):
                n["data"][f"{key}_handle"] = handle
    return {"notices": rows}


@message("notices-read", action="read", idem=True)
def notices_read(ctx: Ctx, body: dict) -> dict:
    ctx.auth.mark_read(ctx.principal, int(need(body, "up_to")))
    return {}
