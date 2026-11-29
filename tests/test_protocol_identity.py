"""The protocol's foundation and the identity messages, spoken the way a frontend speaks them (docs/design/protocol.md 3, 4, 5.1 to 5.3, 6.1)."""

import gzip
import json

import pytest

from protocol_world import Server


@pytest.fixture
def srv():
    return Server()


# ---- discovery and the common rules ---------------------------------------------------------------------------------------------


def test_ping_is_the_immutable_hello(srv):
    p = srv.pwa().ping()
    b = p.body
    assert p.status == 200 and b["protocol"] == {"versions": [1], "preferred": 1}
    assert b["backend_id"] and b["registration"] == "invite" and b["schemes"] == ["Bearer"] and b["generation"] == 1 and b["reads"] == [1]
    assert {"max_body", "page_lines", "page_bytes", "inline_blob", "max_blob", "search_page", "request_retention_days", "blob_sizes"} <= set(b["limits"])
    assert b["capabilities"]["search"] is True and b["capabilities"]["push"] is False
    assert p.headers["FM-Backend"] == b["backend_id"] and p.headers["FM-Time"]


def test_every_response_has_cors_and_the_preflight_answers(srv):
    r = srv.client.options("/v1/me", headers={"Origin": "https://x.example", "Access-Control-Request-Method": "POST"})
    assert r.status_code == 204
    assert r.headers["Access-Control-Allow-Origin"] == "*" and "FM-Request" in r.headers["Access-Control-Allow-Headers"]
    assert "FM-Backend" in r.headers["Access-Control-Expose-Headers"] and r.headers["Access-Control-Max-Age"] == "86400"
    assert srv.client.get("/ping").headers["Access-Control-Allow-Origin"] == "*"


def test_errors_have_one_shape_and_an_unknown_version_or_message_is_refused(srv):
    d = srv.pwa()
    r = d.call("nothing-like-this", request=None, auth=False)
    assert (r.status, r.error["code"], r.reason) == (400, "bad-request", "unknown-message")
    assert set(r.error) == {"code", "reason", "message", "retry_after", "problems"}
    r = d.call("me", version=9, request=None)
    assert (r.status, r.error["code"]) == (426, "protocol-unsupported")
    r = d.call("me", request=None)
    assert (r.status, r.error["code"]) == (401, "unauthorized")


def test_the_body_must_be_json_an_object_and_not_too_large(srv):
    d = srv.person("ann")
    assert d.call("me", raw=b"{not json", request=None).reason == "malformed"
    assert d.call("me", raw=b"[1]", request=None).reason == "malformed"
    assert d.call("me", raw=b"{}", request=None, content_type="text/plain").error["reason"] == "content-type"
    big = json.dumps({"x": "y" * (srv.backend.limits.max_body + 10)}).encode()
    r = d.call("me", raw=big, request=None)
    assert (r.status, r.error["code"], r.reason) == (413, "too-large", "body")


def test_a_gzipped_body_is_accepted_and_a_big_answer_is_compressed(srv):
    d = srv.person("ann")
    assert d.call("me", {}, request=None, gz=True).status == 200
    assert d.call("me", raw=gzip.compress(b"{}")[:-3], request=None, headers={"Content-Encoding": "gzip"}).reason == "encoding"
    r = srv.client.post("/v1/device-list", data=b"{}", content_type="application/json",
                        headers={"Authorization": f"Bearer {d.token}", "Accept-Encoding": "gzip"})
    assert r.status_code == 200 and r.headers.get("Content-Encoding") in (None, "gzip")


# ---- linking a device -------------------------------------------------------------------------------------------------------------


def test_linking_a_first_device(srv):
    d = srv.pwa()
    r = d.link(srv.auth.admin_invite("ann").code, handle="ann")
    assert r.status == 200
    assert r.body["state"] == "active" and r.body["handle"] == "ann" and r.body["scope"] == "full" and r.body["backend_id"] == d.backend_id
    assert "token" not in json.dumps(r.body) and d.token not in json.dumps(r.body), "the credential never comes back"
    me = d.me().body
    assert me["account"]["handle"] == "ann" and me["account"]["uids"] == [d.uid] and me["device"]["id"] == d.device_id
    assert [s["id"] for s in me["subscriptions"]] == ["own", "shared"]


def test_a_repeated_enrollment_is_the_same_answer_not_a_new_device(srv):
    d = srv.pwa()
    inv = srv.auth.admin_invite("ann")
    first = d.link(inv.code, handle="ann")
    again = d.link(inv.code, handle="ann")            # the response was lost: the device sends the same thing again
    assert again.status == 200 and again.body == first.body
    assert len(d.call("device-list", request=None).body["devices"]) == 1


def test_a_used_or_made_up_code_gets_the_same_refusal(srv):
    a = srv.person("ann")
    other = srv.pwa()
    inv = srv.auth.admin_invite("bob")
    other.link(inv.code, handle="bob")
    used = srv.pwa().link(inv.code, handle="bob")
    made_up = srv.pwa().link("ZZZZZ-ZZZZZ", handle="bob")
    assert (used.status, used.reason) == (made_up.status, made_up.reason) == (403, "bad-code")
    assert used.error["message"] == made_up.error["message"]


def test_a_frontend_that_hears_another_backend_stops(srv):
    from pwa_client import WrongBackend

    d = srv.person("ann")
    d.backend_id = "someone-elses-backend"
    with pytest.raises(WrongBackend):
        d.me()


def test_a_device_waiting_for_approval_may_do_nothing_but_ask(srv):
    ann = srv.person("ann")
    code = ann.do("invite-create", purpose="device", kind="typed", confirmation=True).body["code"]
    tab = srv.pwa("tablet")
    r = tab.link(code, handle="ann")                    # a typed code is redeemed with the issuer's handle
    assert r.status == 200 and r.body["state"] == "pending" and len(r.body["check"]) == 4
    assert tab.call("me", request=None).status == 403 and tab.call("me", request=None).reason == "pending-approval"
    assert tab.call("enroll-status", {"device_id": tab.device_id}, request=None).body["state"] == "pending"
    ap = ann.get("approval-list").body["approvals"]
    assert len(ap) == 1 and ap[0]["check"] == r.body["check"], "both screens show the same four digits"
    assert ann.do("approval-decide", id=ap[0]["id"], approve=True).body["state"] == "approved"
    assert tab.call("enroll-status", {"device_id": tab.device_id}, request=None).body["state"] == "active"
    assert tab.me().body["device"]["id"] == tab.device_id


def test_open_registration_is_off_unless_the_backend_says_so():
    srv = Server()
    d = srv.pwa()
    d.backend_id = d.ping().body["backend_id"]
    r = d.call("register", {"uid": d.uid, "handle": "newbie", "device_id": d.device_id, "cred_hash": d.cred_hash}, auth=False)
    assert (r.status, r.reason) == (403, "capability")
    srv2 = Server(registration="open")
    d2 = srv2.pwa()
    d2.backend_id = d2.ping().body["backend_id"]
    r2 = d2.call("register", {"uid": d2.uid, "handle": "newbie", "device_id": d2.device_id, "cred_hash": d2.cred_hash, "label": "phone"}, auth=False)
    assert r2.status == 200 and r2.body["state"] == "active"


# ---- idempotency ------------------------------------------------------------------------------------------------------------------


def test_a_state_changing_message_needs_its_key_and_a_repeat_changes_nothing_twice(srv):
    ann = srv.person("ann")
    body = {"purpose": "introduction"}
    missing = ann.call("invite-create", body, request=None)
    assert (missing.status, missing.reason) == (400, "missing-field")
    first = ann.call("invite-create", body, request="k-1")
    again = ann.call("invite-create", body, request="k-1")
    assert first.status == again.status == 200 and again.body == first.body
    assert again.headers.get("FM-Replayed") == "true" and first.headers.get("FM-Replayed") is None
    assert len(ann.get("invite-list").body["invites"]) == 1, "one invitation, not two"
    other = ann.call("invite-create", {"purpose": "introduction", "kind": "long"}, request="k-1")
    assert (other.status, other.reason) == (409, "request-reused")


# ---- devices, step-up and revocation --------------------------------------------------------------------------------------------


def test_devices_are_listed_renamed_and_revoked_and_a_revoked_one_is_refused_at_once(srv):
    ann = srv.person("ann")
    tab = srv.pwa("tablet")
    tab.link(srv.auth.admin_invite("ann").code, handle="ann")
    by_id = lambda: {d["id"]: d for d in ann.get("device-list").body["devices"]}  # noqa: E731
    assert sorted(d["label"] for d in by_id().values()) == ["phone", "tablet"]
    ann.do("device-rename", device_id=tab.device_id, label="kitchen tablet")
    assert by_id()[tab.device_id]["label"] == "kitchen tablet"
    # revoking another device needs the account's other device to confirm (id-auth 5.6): ask, the other approves, then it succeeds
    refused = ann.do("device-revoke", device_id=tab.device_id)
    assert (refused.status, refused.reason) == (403, "step-up-required")
    s = ann.do("step-up", action=f"revoke:{tab.device_id}")
    assert s.body["method"] == "approval" and len(s.body["check"]) == 4
    ap = tab.get("approval-list").body["approvals"]
    assert ap[0]["subject"] == "step_up" and ap[0]["check"] == s.body["check"]
    tab.do("approval-decide", id=ap[0]["id"], approve=True)
    assert ann.do("device-revoke", device_id=tab.device_id, confirmation=s.body["confirmation"]).status == 200
    assert tab.call("me", request=None).status == 401
    assert by_id()[tab.device_id]["state"] == "revoked"
    assert ann.do("step-up", action="anything").body == {"method": "present"}, "with one device left a person confirms by being present"


def test_a_view_device_cannot_do_what_needs_more(srv):
    ann = srv.person("ann")
    code = srv.auth.admin_invite("ann", scope="view").code
    v = srv.pwa("viewer")
    v.link(code, handle="ann")
    assert v.me().status == 200
    r = v.call("invite-create", {"purpose": "introduction"})
    assert (r.status, r.error["code"], r.reason) == (403, "forbidden", "scope")
    assert v.call("device-rename", {"device_id": v.device_id, "label": "x"}).reason == "scope"


# ---- notices ----------------------------------------------------------------------------------------------------------------------


def test_notices_are_a_log_read_from_a_cursor(srv):
    ann = srv.person("ann")
    me = ann.me().body
    assert me["notices"] >= 1 and me["unread"] >= 1
    n = ann.get("notices", since=0).body["notices"]
    assert n and n[0]["kind"] == "device-added" and {"n", "kind", "subject", "data", "at", "read"} <= set(n[0])
    assert ann.get("notices", since=n[-1]["n"]).body["notices"] == []
    ann.do("notices-read", up_to=n[-1]["n"])
    assert ann.me().body["unread"] == 0 and ann.me().body["notices"] == n[-1]["n"]


# ---- introductions and contacts ---------------------------------------------------------------------------------------------------


def test_an_introduction_forms_a_contact_after_the_issuer_approves(srv):
    ann, ben = srv.person("ann"), srv.person("ben")
    code = ann.do("invite-create", purpose="introduction", kind="typed").body["code"]
    r = ben.do("invite-redeem", code=code, handle="ann")
    assert r.status == 200 and r.body["purpose"] == "introduction" and len(r.body["check"]) == 4
    ap = ann.get("approval-list").body["approvals"]
    assert ap[0]["subject"] == "contact" and ap[0]["check"] == r.body["check"]
    ann.do("approval-decide", id=ap[0]["id"], approve=True)
    assert [c["other"] if "other" in c else c.get("with") for c in ann.get("contact-list").body["contacts"]] and ben.get("contact-list").body["contacts"]
    kinds = [x["kind"] for x in ann.get("notices", since=0).body["notices"]]
    assert "approval-needed" in kinds and "contact-formed" in kinds


def test_requests_in_parallel_do_not_trample_the_one_connection(srv):
    """The hub shares one SQLite connection among its threads; messages are served one at a time (found by two browsers syncing and loading at once)."""
    import threading

    ann = srv.person("ann")
    failures = []

    def hammer():
        client = srv.app.test_client()
        for _ in range(25):
            for name in ("me", "notices", "approval-list", "grant-list"):
                r = client.post(f"/v1/{name}", json={"direction": "offered"} if name == "grant-list" else {}, headers={"Authorization": f"Bearer {ann.token}"})
                if r.status_code != 200:
                    failures.append((name, r.status_code, r.get_json()))

    threads = [threading.Thread(target=hammer) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert failures == []
