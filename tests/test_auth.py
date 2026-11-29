"""Accounts, devices, invites, approvals, contacts and notices (docs/design/id-auth.md), with a clock the test moves."""

import stat

import pytest

from feed_me import contacts, kitchens
from feed_me.auth import ACTION_MIN, Auth, AuthError, check_string, credential
from feed_me.store import Store
from libs import clocked
from net import Net


@pytest.fixture
def net():
    return Net()


# ---- the backend and enrollment ---------------------------------------------------------------------------------------------


def test_ping_says_nothing_private_and_the_backend_id_is_stable(net):
    a, b = net.auth.ping(), net.auth.ping()
    assert a["backend_id"] == b["backend_id"] and a["registration"] == "invite" and a["schemes"] == ["Bearer"]
    assert set(a) == {"name", "backend_id", "registration", "schemes", "scopes", "purposes", "ttl", "time"}


def test_the_admins_code_makes_an_account_from_the_devices_own_uid(net):
    ann = net.person("ann")
    acct = net.auth.account(ann.uid)
    assert acct["handle"] == "ann" and acct["uids"] == {ann.uid}
    assert ann.p.account == ann.uid and ann.p.scope == "full" and ann.p.kitchen is None
    user = net.store.get_record(ann.uid)
    assert user["type"] == "user" and user["handle"] == "ann", "the backend has the profile the hub shows"
    assert net.hub.uid_of("ann") == ann.uid


def test_a_code_works_once_and_a_wrong_one_does_not_say_why(net):
    inv = net.auth.admin_invite("ann")
    dev = net.device()
    net.enroll(inv, dev, uid=net.env.uuid())
    with pytest.raises(AuthError) as e:
        net.enroll(inv, net.device(), uid=net.env.uuid())
    assert (e.value.status, e.value.reason) == (403, "bad-code")
    with pytest.raises(AuthError) as e2:
        net.auth.enroll(code="NOPE-NOPE1", handle="ann", uid=net.env.uuid(), device_id=net.env.uuid(), label="x", cred_hash=credential()[1])
    assert (e2.value.status, e2.value.reason, str(e2.value)) == (403, "bad-code", str(e.value)), "a used code and a made-up one look alike"


def test_typed_codes_ignore_case_and_dashes_and_need_the_handle(net):
    inv = net.auth.admin_invite("ann")
    assert len(inv.code) == 11 and inv.code[5] == "-" and not set(inv.code) & set("IO01")
    with pytest.raises(AuthError, match="bad or expired"):
        net.enroll(inv, net.device(), uid=net.env.uuid(), handle="someone-else")
    en = net.auth.enroll(code=inv.code.lower().replace("-", " "), handle="ANN", uid=net.env.uuid(), device_id=net.env.uuid(), label="x",
                         cred_hash=credential()[1])
    assert en.state == "active"


def test_a_code_expires(net):
    inv = net.auth.admin_invite("ann", ttl=3600)
    net.clock.advance(3601)
    with pytest.raises(AuthError, match="expired"):
        net.enroll(inv, net.device(), uid=net.env.uuid())


def test_enrolling_again_after_a_lost_response_gives_the_same_answer(net):
    inv = net.auth.admin_invite("ann")
    dev, uid = net.device(), net.env.uuid()
    first = net.enroll(inv, dev, uid=uid)
    again = net.enroll(inv, dev, uid=uid)
    assert again == first
    other = net.device()
    with pytest.raises(AuthError):
        net.enroll(inv, other, uid=net.env.uuid())  # another device cannot use the spent code
    assert len(net.auth.admin_devices("ann")) == 1


def test_a_uid_must_be_a_version_4_uuid_and_a_handle_must_be_free(net):
    ann = net.person("ann")
    with pytest.raises(AuthError, match="version 4"):
        net.enroll(net.auth.admin_invite("bob"), net.device(), uid="not-a-uuid")
    inv = net.auth.admin_invite("ann2")
    net.store.put_record({**net.store.get_record(ann.uid), "id": ann.uid})  # (no change; the profile exists)
    with pytest.raises(AuthError, match="belongs to an account"):
        net.enroll(inv, net.device(), uid=ann.uid)
    net.auth.admin_invite("carol")
    with pytest.raises(AuthError, match="1 to 32"):
        net.auth.admin_invite("no spaces allowed")


def test_the_admin_can_see_and_approve_enrollments_when_that_is_asked_for():
    net = Net(admin_approval=True)
    inv = net.auth.admin_invite("ann")
    dev, uid = net.device(), net.env.uuid()
    en = net.enroll(inv, dev, uid=uid)
    assert en.state == "pending" and en.check == check_string(dev.id, dev.cred)
    (a,) = net.auth.admin_approvals()
    assert a["id"] == en.approval and a["check"] == en.check
    with pytest.raises(AuthError) as e:
        net.auth.authenticate(dev.token)
    assert (e.value.status, e.value.reason) == (403, "pending-approval")
    assert net.auth.enroll_status(dev.id, dev.token).state == "pending"
    net.auth.decide_admin(a["id"], True)
    assert net.auth.authenticate(dev.token).account == uid


def test_open_registration_is_off_unless_configured_and_refuses_known_uids():
    closed = Net()
    with pytest.raises(AuthError, match="invitation only"):
        closed.auth.register_open(uid=closed.env.uuid(), handle="x", device_id=closed.env.uuid(), label="p", cred_hash=credential()[1])
    net = Net(registration="open")
    uid = net.env.uuid()
    dev = net.device()
    en = net.auth.register_open(uid=uid, handle="zed", device_id=dev.id, label="p", cred_hash=dev.cred)
    assert en.state == "active" and net.auth.authenticate(dev.token).handle == "zed"
    seen = net.env.uuid()  # someone who authored here before (their uid is public in a version) cannot be claimed by a stranger
    net.store.db.execute("INSERT INTO lineage (lid, type, author) VALUES (?,?,?)", (net.env.uuid(), "recipe", seen))
    with pytest.raises(AuthError, match="authored here before"):
        net.auth.register_open(uid=seen, handle="thief", device_id=net.env.uuid(), label="p", cred_hash=credential()[1])


def test_an_admin_vetted_code_may_take_a_uid_that_authored_here_before(net):
    seen = net.env.uuid()
    net.store.db.execute("INSERT INTO lineage (lid, type, author) VALUES (?,?,?)", (net.env.uuid(), "recipe", seen))
    en = net.enroll(net.auth.admin_invite("ann"), net.device(), uid=seen)
    assert en.account == seen


# ---- authentication, expiry and scopes ---------------------------------------------------------------------------------------


def test_a_token_authenticates_until_revoked_and_unknown_tokens_are_401(net):
    ann = net.person("ann")
    assert net.auth.authenticate(ann.dev.token).device == ann.dev.id
    for bad in (None, "", "fm_nope"):
        with pytest.raises(AuthError) as e:
            net.auth.authenticate(bad)
        assert e.value.status == 401
    net.auth.admin_revoke(ann.dev.id)
    with pytest.raises(AuthError) as e:
        net.auth.authenticate(ann.dev.token)
    assert e.value.status == 401


def test_a_token_that_is_not_used_expires_and_use_slides_the_expiry():
    net = Net(token_idle_days=90)
    ann = net.person("ann")
    net.clock.advance(60 * 86400)
    net.auth.authenticate(ann.dev.token)  # used on day 60: good until day 150
    net.clock.advance(60 * 86400)
    net.auth.authenticate(ann.dev.token)
    net.clock.advance(91 * 86400)
    with pytest.raises(AuthError, match="expired"):
        net.auth.authenticate(ann.dev.token)


def test_scopes_limit_what_a_device_may_do(net):
    ann = net.person("ann")
    k = net.hub.create_kitchen(ann.uid, "Home")
    view_dev, _ = net.second_device(ann, scope="view", label="display")
    cook_dev, _ = net.second_device(ann, scope="cook", kitchen=k["id"], label="tablet")
    full, view, cook = ann.p, net.auth.authenticate(view_dev.token), net.auth.authenticate(cook_dev.token)
    assert all(net.auth.allowed(full, a, k["id"]) for a in ACTION_MIN)
    assert [a for a in ACTION_MIN if net.auth.allowed(view, a)] == ["read"]
    assert net.auth.allowed(cook, "kitchen", k["id"]) and not net.auth.allowed(cook, "kitchen", net.env.uuid())
    assert not net.auth.allowed(cook, "kitchen"), "a kitchen action names its kitchen"
    assert net.auth.allowed(cook, "annotate") and not net.auth.allowed(cook, "publish")
    for action in ("invite", "grant", "device-admin", "llm", "replicate", "export"):
        assert not net.auth.allowed(cook, action)
    with pytest.raises(AuthError) as e:
        net.auth.require(cook, "kitchen", net.env.uuid())
    assert (e.value.status, e.value.reason) == (403, "kitchen")
    with pytest.raises(AuthError) as e:
        net.auth.require(view, "invite")
    assert e.value.reason == "scope"


def test_a_cook_device_needs_a_kitchen_the_account_belongs_to(net):
    ann, ben = net.person("ann"), net.person("ben")
    theirs = net.hub.create_kitchen(ben.uid, "Ben's")
    with pytest.raises(AuthError, match="bound to a kitchen"):
        net.auth.admin_invite("ann", scope="cook")
    with pytest.raises(AuthError, match="bound to a kitchen"):
        net.auth.admin_invite("ann", scope="cook", kitchen=theirs["id"])
    with pytest.raises(AuthError, match="only a cook device"):
        net.auth.admin_invite("ann", scope="full", kitchen=net.hub.create_kitchen(ann.uid, "Home")["id"])


def test_capabilities_and_daily_quotas(net):
    ann = net.person("ann")
    assert net.auth.can(ann.uid, "publish") and not net.auth.can(ann.uid, "llm")
    assert net.auth.can(net.env.uuid(), "llm"), "a library that never enrolled has every capability"
    net.auth.set_capability("ann", "llm", True)
    net.auth.set_capability("ann", "publish", False)
    assert net.auth.can(ann.uid, "llm") and not net.auth.can(ann.uid, "publish")
    p = net.auth.authenticate(ann.dev.token)
    assert p.capabilities["llm"] is True
    with pytest.raises(AuthError, match="publish"):
        net.auth.require_capability(p, "publish")
    net.auth.set_quota("ann", "llm", 2)
    assert (net.auth.charge(p, "llm"), net.auth.charge(p, "llm")) == (1, 2)
    with pytest.raises(AuthError) as e:
        net.auth.charge(p, "llm")
    assert e.value.status == 429
    net.clock.advance(86400)
    assert net.auth.charge(p, "llm") == 1, "the count is per day"


# ---- rate limits -------------------------------------------------------------------------------------------------------------


def test_failed_codes_are_limited_per_target_whatever_the_address(net):
    net.auth.admin_invite("ann")
    for i in range(8):
        with pytest.raises(AuthError) as e:
            net.auth.enroll(code="AAAAA-AAAAA", handle="ann", uid=net.env.uuid(), device_id=net.env.uuid(), label="x", cred_hash=credential()[1],
                            address=f"10.0.0.{i}")
        assert e.value.status == 403
    with pytest.raises(AuthError) as e:
        net.auth.enroll(code="AAAAA-AAAAA", handle="ann", uid=net.env.uuid(), device_id=net.env.uuid(), label="x", cred_hash=credential()[1],
                        address="10.9.9.9")
    assert (e.value.status, e.value.retry_after) == (429, 900), "a new address does not reset the target's count"
    net.clock.advance(901)
    inv = net.auth.admin_invite("ann2")
    assert net.enroll(inv, net.device(), uid=net.env.uuid()).state == "active", "the window passes"


def test_failed_codes_are_limited_per_address_too(net):
    for i in range(8):
        with pytest.raises(AuthError):
            net.auth.enroll(code="AAAAA-AAAAA", handle=f"h{i}", uid=net.env.uuid(), device_id=net.env.uuid(), label="x", cred_hash=credential()[1],
                            address="10.0.0.1")
    with pytest.raises(AuthError) as e:
        net.auth.enroll(code="AAAAA-AAAAA", handle="fresh", uid=net.env.uuid(), device_id=net.env.uuid(), label="x", cred_hash=credential()[1],
                        address="10.0.0.1")
    assert e.value.status == 429


def test_the_limit_survives_a_restart_because_it_is_in_the_database(tmp_path):
    db = tmp_path / "feed.db"
    env, clock = clocked(2)
    first = Auth(Store(db), env, secret=b"k" * 32)
    for _ in range(8):
        with pytest.raises(AuthError):
            first.enroll(code="AAAAA-AAAAA", handle="ann", uid=env.uuid(), device_id=env.uuid(), label="x", cred_hash=credential()[1])
    second = Auth(Store(db), env, secret=b"k" * 32)
    with pytest.raises(AuthError) as e:
        second.enroll(code="AAAAA-AAAAA", handle="ann", uid=env.uuid(), device_id=env.uuid(), label="x", cred_hash=credential()[1])
    assert e.value.status == 429


# ---- adding devices: invites, approval, step-up ------------------------------------------------------------------------------


def test_a_self_serve_device_waits_for_the_issuing_device_to_approve_it(net):
    ann = net.person("ann")
    inv = net.auth.create_invite(ann.p, "device", confirmation=True)
    assert inv.purpose == "device" and inv.kind == "typed"
    dev = net.device("pixel")
    en = net.enroll(inv, dev)
    assert en.state == "pending" and en.account == ann.uid and en.uids == [ann.uid], "a new device adopts the account's uid"
    assert en.check == check_string(dev.id, dev.cred)
    (a,) = net.auth.approvals(ann.p)
    assert (a["subject"], a["check"], a["data"]["label"]) == ("device", en.check, "pixel")
    kinds = [n["kind"] for n in net.auth.notices(ann.p)]
    assert "approval-needed" in kinds and "invite-minted" in kinds
    net.auth.decide(ann.p, a["id"], True)
    assert net.auth.authenticate(dev.token).device == dev.id
    assert net.auth.enroll_status(dev.id, dev.token).state == "active"
    assert "device-approved" in [n["kind"] for n in net.auth.notices(ann.p)]
    with pytest.raises(AuthError, match="already decided"):
        net.auth.decide(ann.p, a["id"], True)


def test_a_denied_device_never_works(net):
    ann = net.person("ann")
    dev = net.device()
    en = net.enroll(net.auth.create_invite(ann.p, "device", confirmation=True), dev)
    net.auth.decide(ann.p, en.approval, False)
    with pytest.raises(AuthError) as e:
        net.auth.authenticate(dev.token)
    assert e.value.status == 401
    with pytest.raises(AuthError):
        net.auth.enroll_status(dev.id, dev.token)


def test_a_device_invite_needs_step_up_and_a_second_device_must_confirm_it(net):
    ann = net.person("ann")
    with pytest.raises(AuthError) as e:
        net.auth.create_invite(ann.p, "device")
    assert e.value.reason == "step-up-required", "even with one device the person must say yes"
    net.auth.create_invite(ann.p, "device", confirmation=True)
    dev, _ = net.second_device(ann)
    second = net.auth.authenticate(dev.token)
    with pytest.raises(AuthError, match="another device"):
        net.auth.create_invite(ann.p, "device", confirmation=True)  # two devices now: a bare yes is not enough
    aid = net.auth.request_step_up(ann.p, "invite-device")
    with pytest.raises(AuthError):
        net.auth.create_invite(ann.p, "device", confirmation=aid)  # not approved yet
    assert [a["id"] for a in net.auth.approvals(second)] == [aid] and net.auth.approvals(ann.p) == [], "only the other device is asked"
    net.auth.decide(second, aid, True)
    net.auth.create_invite(ann.p, "device", confirmation=aid)
    with pytest.raises(AuthError):
        net.auth.create_invite(ann.p, "device", confirmation=aid)  # one confirmation, one use


def test_a_new_device_cannot_revoke_an_older_one_without_step_up(net):
    ann = net.person("ann")
    net.clock.advance(3600)
    dev, _ = net.second_device(ann, label="thief")
    new = net.auth.authenticate(dev.token)
    with pytest.raises(AuthError) as e:
        net.auth.revoke_device(new, ann.dev.id)
    assert e.value.reason == "step-up-required"
    net.auth.revoke_device(ann.p, new.device)  # the older device may revoke the newer
    with pytest.raises(AuthError):
        net.auth.authenticate(dev.token)
    assert "device-revoked" in [n["kind"] for n in net.auth.notices(ann.p)]


def test_a_device_may_revoke_itself_and_rename(net):
    ann = net.person("ann")
    dev, _ = net.second_device(ann, label="old name")
    p2 = net.auth.authenticate(dev.token)
    net.auth.rename_device(ann.p, dev.id, "new name")
    assert {d["label"] for d in net.auth.devices(ann.p)} == {"phone", "new name"}
    net.auth.revoke_device(p2, dev.id)
    with pytest.raises(AuthError):
        net.auth.authenticate(dev.token)
    with pytest.raises(AuthError, match="no such device"):
        net.auth.revoke_device(ann.p, dev.id)


def test_a_device_with_another_uid_adds_it_to_the_account_after_approval(net):
    ann = net.person("ann")
    tablet_uid = net.env.uuid()
    inv = net.auth.create_invite(ann.p, "device", confirmation=True)
    dev = net.device("tablet")
    en = net.enroll(inv, dev, uid=tablet_uid)
    assert net.auth.account(tablet_uid) is None, "not yet: the person approves what the tablet is allowed to claim"
    net.auth.decide(ann.p, en.approval, True)
    assert net.auth.account(tablet_uid)["uid"] == ann.uid and net.auth.uids_of(tablet_uid) == {ann.uid, tablet_uid}
    assert net.auth.authenticate(dev.token).uids == {ann.uid, tablet_uid}
    assert net.auth.primary_of(tablet_uid) == ann.uid


def test_a_uid_that_belongs_to_another_account_cannot_be_claimed(net):
    ann, ben = net.person("ann"), net.person("ben")
    with pytest.raises(AuthError, match="another account"):
        net.second_device(ann, uid=ben.uid)


def test_the_issuer_can_see_and_cancel_its_open_invitations(net):
    ann = net.person("ann")
    inv = net.auth.create_invite(ann.p, "introduction")
    assert [i["id"] for i in net.auth.invites(ann.p)] == [inv.id]
    net.auth.cancel_invite(ann.p, inv.id)
    with pytest.raises(AuthError, match="bad or expired"):
        net.auth.redeem(net.person("ben").p, inv.code, handle="ann")


def test_invite_lifetimes_have_ceilings(net):
    ann = net.person("ann")
    typed = net.auth.create_invite(ann.p, "device", ttl=10**9, confirmation=True)
    assert typed.expires <= net.env.offset(15 * 60 + 5)
    long = net.auth.create_invite(ann.p, "device", kind="long", ttl=10**9, confirmation=True)
    assert long.code.startswith("fmi_") and long.expires <= net.env.offset(86400 + 5)
    share = net.auth.create_invite(ann.p, "introduction", ttl=10**9)
    assert share.expires <= net.env.offset(7 * 86400 + 5)


# ---- recovery ----------------------------------------------------------------------------------------------------------------


def test_a_recovery_code_mints_one_device_invite_and_then_must_be_remade(net):
    ann = net.person("ann")
    code = net.auth.make_recovery_code(ann.p, confirmation=True)
    net.auth.admin_revoke(ann.dev.id)  # every device lost
    inv = net.auth.recover("ann", code)
    assert inv.kind == "long" and inv.purpose == "device"
    dev = net.device("new phone")
    en = net.enroll(inv, dev)
    assert en.state == "active" and en.account == ann.uid, "no other device is left to approve it, and the code is the proof"
    with pytest.raises(AuthError, match="bad or expired"):
        net.auth.recover("ann", code)
    with pytest.raises(AuthError):
        net.auth.recover("ann", "fmi_r_guess")
    assert "recovery-used" in [n["kind"] for n in net.auth.notices(net.auth.authenticate(dev.token))]


# ---- notices -----------------------------------------------------------------------------------------------------------------


def test_notices_are_a_log_a_device_polls_with_a_cursor(net):
    ann = net.person("ann")
    first = net.auth.notices(ann.p)
    assert first and [n["n"] for n in first] == sorted(n["n"] for n in first)
    net.auth.create_invite(ann.p, "introduction")
    later = net.auth.notices(ann.p, since=first[-1]["n"])
    assert [n["kind"] for n in later] == ["invite-minted"]
    net.auth.mark_read(ann.p, later[-1]["n"])
    assert all(n["read"] for n in net.auth.notices(ann.p))
    ben = net.person("ben")
    assert all(n["data"].get("purpose") != "introduction" for n in net.auth.notices(ben.p)), "each account has its own log"


# ---- contacts: introduction, approval, scan ---------------------------------------------------------------------------------


def test_an_introduction_forms_a_contact_only_when_the_issuer_approves(net):
    ann, ben = net.person("ann"), net.person("ben")
    inv = net.auth.create_invite(ann.p, "introduction")
    r = net.auth.redeem(ben.p, inv.code, handle="ann")
    assert r["purpose"] == "introduction" and r["check"] == check_string(ben.uid, inv.id)
    assert not contacts.are_contacts(net.store, ann.uid, ben.uid), "redeeming asks; it does not decide"
    (a,) = net.auth.approvals(ann.p)
    assert a["subject"] == "contact" and a["requester"] == ben.uid and a["data"]["handle"] == "ben"
    net.auth.decide(ann.p, a["id"], True)
    assert contacts.are_contacts(net.store, ann.uid, ben.uid)
    mine = contacts.get(net.store, ann.uid, ben.uid)
    assert mine["handle"] == "ben" and mine["how"] == "code" and "verified" not in mine
    assert [c["other"] for c in contacts.contacts(net.store, ben.uid)] == [ann.uid]
    assert "contact-formed" in [n["kind"] for n in net.auth.notices(ben.p)]


def test_a_denied_introduction_leaves_nothing_behind(net):
    ann, ben = net.person("ann"), net.person("ben")
    inv = net.auth.create_invite(ann.p, "introduction")
    net.auth.redeem(ben.p, inv.code, handle="ann")
    (a,) = net.auth.approvals(ann.p)
    net.auth.decide(ann.p, a["id"], False)
    assert contacts.contacts(net.store, ann.uid) == [] and "request-denied" in [n["kind"] for n in net.auth.notices(ben.p)]


def test_you_cannot_redeem_your_own_invitation_and_a_code_is_single_use(net):
    ann, ben, cy = net.person("ann"), net.person("ben"), net.person("cy")
    inv = net.auth.create_invite(ann.p, "introduction")
    with pytest.raises(AuthError, match="your own"):
        net.auth.redeem(ann.p, inv.code, handle="ann")
    net.auth.redeem(ben.p, inv.code, handle="ann")
    with pytest.raises(AuthError, match="bad or expired"):
        net.auth.redeem(cy.p, inv.code, handle="ann")


def test_only_the_issuer_decides_an_introduction(net):
    ann, ben, cy = net.person("ann"), net.person("ben"), net.person("cy")
    net.auth.redeem(ben.p, net.auth.create_invite(ann.p, "introduction").code, handle="ann")
    (a,) = net.auth.approvals(ann.p)
    assert net.auth.approvals(cy.p) == []
    with pytest.raises(AuthError, match="not yours"):
        net.auth.decide(cy.p, a["id"], True)


def test_an_introduction_that_carries_a_selector_makes_an_active_grant_when_approved(net):
    from libs import kind, pie

    ann, ben = net.person("ann"), net.person("ben")
    lib2 = _library_for(net, ann)
    flour, pan = kind(lib2, "ingredient", "Flour"), kind(lib2, "equipment", "Pan")
    recipe = pie(lib2, flour, pan)
    v = lib2.finalize(recipe).vid
    net.hub.replicate(lib2, actor=ann.uid)
    net.hub.publish(ann.uid, [v])
    inv = net.auth.create_invite(ann.p, "introduction", selector={"lineage": recipe})
    net.auth.redeem(ben.p, inv.code, handle="ann")
    assert net.hub.visible(ben.uid).all() == set()
    net.auth.decide(ann.p, net.auth.approvals(ann.p)[0]["id"], True)
    assert v in net.hub.visible(ben.uid).roots, "redeeming was the consent, so the grant is accepted at once"
    (g,) = net.hub.grants(ann.uid)
    assert "accepted" in g and g["grantee"] == ben.uid


def _library_for(net, who):
    """A library whose user is the account's uid (what a device of the account holds)."""
    from feed_me.library import Library

    env, _ = clocked(int(who.uid[:4], 16))
    lib = Library(Store(), who.uid, env)
    lib.ensure_user(who.handle)
    return lib


def test_scanning_each_others_codes_makes_verified_contacts(net):
    ann, ben = net.person("ann"), net.person("ben")
    assert contacts.scan(net.store, net.env, ann.uid, ben.uid, "fp") is False
    assert not contacts.are_contacts(net.store, ann.uid, ben.uid), "one scan is a request"
    assert contacts.scan(net.store, net.env, ben.uid, ann.uid, "fp2") is True
    c = contacts.get(net.store, ann.uid, ben.uid)
    assert c["verified"] is True and c["how"] == "scan" and contacts.get(net.store, ben.uid, ann.uid)["verified"]


def test_a_scan_waits_only_so_long():
    net = Net(scan_ttl=600)
    ann, ben = net.person("ann"), net.person("ben")
    contacts.scan(net.store, net.env, ann.uid, ben.uid, ttl=600)
    net.clock.advance(601)
    assert contacts.scan(net.store, net.env, ben.uid, ann.uid, ttl=600) is False, "the first scan expired"


def test_contacts_are_mutual_and_removable_by_either_side(net):
    ann, ben = net.person("ann"), net.person("ben")
    contacts.form(net.store, net.env, ann.uid, ben.uid, "code")
    contacts.set_petname(net.store, net.env, ann.uid, ben.uid, "Benny")
    contacts.set_trusted(net.store, net.env, ann.uid, ben.uid, True)
    assert contacts.get(net.store, ann.uid, ben.uid)["petname"] == "Benny"
    assert contacts.is_trusted(net.store, ann.uid, ben.uid) and not contacts.is_trusted(net.store, ben.uid, ann.uid)
    contacts.remove(net.store, net.env, ben.uid, ann.uid)
    assert not contacts.are_contacts(net.store, ann.uid, ben.uid) and not contacts.is_trusted(net.store, ann.uid, ben.uid)
    contacts.form(net.store, net.env, ann.uid, ben.uid, "scan", verified=True)
    again = contacts.get(net.store, ann.uid, ben.uid)
    assert contacts.are_contacts(net.store, ann.uid, ben.uid) and again["how"] == "scan" and again["verified"] and "removed" not in again


# ---- newcomers invited by users --------------------------------------------------------------------------------------------


def test_a_user_may_invite_a_newcomer_only_when_policy_and_capability_allow():
    net = Net(invites_per_user=1)
    ann = net.person("ann")
    with pytest.raises(AuthError, match="may not invite"):
        net.auth.create_invite(ann.p, "register", for_handle="newbie")
    net.auth.set_capability("ann", "invite_user", True)
    ann_p = net.auth.authenticate(ann.dev.token)
    with pytest.raises(AuthError, match="names the handle"):
        net.auth.create_invite(ann_p, "register")
    inv = net.auth.create_invite(ann_p, "register", for_handle="newbie")
    with pytest.raises(AuthError, match="used its invitations"):
        net.auth.create_invite(ann_p, "register", for_handle="another")
    dev, uid = net.device(), net.env.uuid()
    en = net.enroll(inv, dev, uid=uid)
    assert en.state == "pending", "the inviter vouches for the newcomer's first device"
    assert not contacts.are_contacts(net.store, ann.uid, uid)
    net.auth.decide(ann_p, en.approval, True)
    assert contacts.are_contacts(net.store, ann.uid, uid), "the newcomer starts inside the inviter's circle"
    assert net.auth.authenticate(dev.token).handle == "newbie"


# ---- removing an account ---------------------------------------------------------------------------------------------------


def test_removing_an_account_stops_its_devices_and_retires_its_profile_but_keeps_its_uid(net):
    ann, ben = net.person("ann"), net.person("ben")
    contacts.form(net.store, net.env, ann.uid, ben.uid, "code")
    net.auth.remove_account("ann")
    with pytest.raises(AuthError):
        net.auth.authenticate(ann.dev.token)
    user = net.store.get_record(ann.uid)
    assert user["retired"] is True and user["handle"].startswith("deleted-")
    assert net.auth.by_handle("ann") is None and net.auth.uids_of(ann.uid) == {ann.uid}
    assert not contacts.are_contacts(net.store, ann.uid, ben.uid)
    net.enroll(net.auth.admin_invite("ann"), net.device(), uid=net.env.uuid())  # the handle is free again


# ---- the secret --------------------------------------------------------------------------------------------------------------


def test_the_code_secret_lives_beside_the_database_readable_by_its_owner_only(tmp_path):
    db = tmp_path / "feed.db"
    env, _ = clocked(3)
    a = Auth.for_store(Store(db), env)
    inv = a.admin_invite("ann")
    path = tmp_path / "feed.db.secret"
    assert path.exists() and stat.S_IMODE(path.stat().st_mode) == 0o600
    b = Auth.for_store(Store(db), env)  # a restart: the same secret, so the code still works
    dev, uid = credential(), env.uuid()
    assert b.enroll(code=inv.code, handle="ann", uid=uid, device_id=env.uuid(), label="p", cred_hash=dev[1]).state == "active"
    assert b"ann" not in path.read_bytes()


def test_a_database_leak_does_not_reveal_codes_or_tokens(tmp_path):
    db = tmp_path / "feed.db"
    env, _ = clocked(4)
    a = Auth.for_store(Store(db), env)
    inv = a.admin_invite("ann")
    dev = credential()
    a.enroll(code=inv.code, handle="ann", uid=env.uuid(), device_id=env.uuid(), label="p", cred_hash=dev[1])
    dump = b"".join(bytes(s, "utf-8") for s in a.db.iterdump())
    assert inv.code.replace("-", "").encode() not in dump and dev[0].encode() not in dump


def test_the_kitchens_module_and_auth_agree_on_what_a_member_is(net):
    ann = net.person("ann")
    k = net.hub.create_kitchen(ann.uid, "Home")
    assert kitchens.role_of(k, ann.p.uids, net.env.now()) == "owner"


def test_scanning_through_the_authenticated_api(net):
    ann, ben = net.person("ann"), net.person("ben")
    assert net.auth.scan_contact(ann.p, ben.uid, "fp") is False
    assert net.auth.scan_contact(ben.p, ann.uid, "fp") is True
    assert contacts.get(net.store, ann.uid, ben.uid)["verified"] is True
    assert "contact-formed" in [n["kind"] for n in net.auth.notices(ann.p)]
    with pytest.raises(AuthError, match="no such account"):
        net.auth.scan_contact(ann.p, net.env.uuid())
    with pytest.raises(AuthError, match="no such account"):
        net.auth.scan_contact(ann.p, ann.uid)


def test_a_person_deletes_their_own_account_after_confirming(net):
    ann = net.person("ann")
    with pytest.raises(AuthError, match="confirm"):
        net.auth.delete_account(ann.p)
    net.auth.delete_account(ann.p, confirmation=True)
    with pytest.raises(AuthError):
        net.auth.authenticate(ann.dev.token)
    cook = net.person("cy")
    k = net.hub.create_kitchen(cook.uid, "Home")
    dev, _ = net.second_device(cook, scope="cook", kitchen=k["id"])
    with pytest.raises(AuthError) as e:
        net.auth.delete_account(net.auth.authenticate(dev.token), confirmation=True)
    assert e.value.reason == "scope", "a kitchen tablet cannot delete the account"
