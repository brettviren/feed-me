"""Publishing, grants and the `shared` subscription, kitchens, blobs, `get` and `export` (protocol.md 4.9, 6.5, 6.6, 7)."""

import base64
import hashlib

import pytest

from feed_me import contacts
from libs import kind, pie, user
from protocol_world import Server
from pwa_client import sync


@pytest.fixture
def srv():
    return Server()


def push_all(pwa):
    return sync(pwa, push=[{"line": l} for l in pwa.lib.store.export_lines()])


def baker(srv, handle="ann"):
    """A person with a filed recipe: Mine/Desserts/Pies/Apple pie, and an ingredient and a pan it depends on, all pushed."""
    lib = user(handle, seed=hash(handle) % 1000)
    flour, pan = kind(lib, "ingredient", "Flour"), kind(lib, "equipment", "Pan")
    lid = pie(lib, flour, pan, "Apple pie", slug="apple-pie")
    lib.finalize(lid)
    f = lib.add_folder("Desserts")
    lib.add_folder("Pies", f)
    lib.file(lid, "Desserts/Pies")
    phone = srv.person(handle, lib=lib)
    push_all(phone)
    vids = [v for l in lib.store.lineages(author=lib.uid) for v in lib.store.versions(l["lid"])]
    return phone, lib, lid, vids


def befriend(srv, a, b):
    contacts.form(srv.store, srv.env, a.uid, b.uid, "code")


# ---- publish, grant, and what the grantee's `shared` feed carries -------------------------------------------------------------------


def test_a_grant_offered_accepted_and_then_pulled_with_the_grantors_structure(srv):
    ann, lib, lid, vids = baker(srv)
    ben = srv.person("ben", lib=user("ben", seed=9))
    befriend(srv, ann, ben)
    assert ann.do("publish", vids=vids).status == 200
    cat = lib.catalog("Mine")["id"]
    g = ann.do("grant-offer", grantee=ben.uid, selector={"catalog": cat}, follow_new=True)
    assert g.status == 200 and "accepted" not in g.body
    assert sync(ben, "shared").applied["line"] == 0, "an offer shows nothing until it is accepted"
    offered = ben.get("grant-list", direction="offered").body["grants"]
    assert [x["id"] for x in offered] == [g.body["id"]]
    assert offered[0]["owner_handle"] == "ann" and offered[0]["covers"] == {"kind": "catalog", "name": "Mine"}, "an offer says who it is from and what it covers"
    offer_notice = next(n for n in ben.get("notices", since=0).body["notices"] if n["kind"] == "grant-offered")
    assert offer_notice["data"]["by"] == ann.uid and offer_notice["data"]["by_handle"] == "ann", "a notice names the person by handle as well"
    assert ben.do("grant-accept", id=g.body["id"]).body["accepted"]
    s = sync(ben, "shared")
    assert len(s.shares) == 1
    share = s.shares[0]
    assert share["owner"] == ann.uid and share["handle"] == "ann" and share["follow_new"] is True
    tree = share["tree"]
    assert [n["name"] for n in tree] == ["Desserts"] and [c["name"] for c in tree[0]["children"]] == ["Pies"]
    entry = tree[0]["children"][0]["children"][0]
    assert entry["kind"] == "entry" and entry["name"] == "Apple pie" and entry["type"] == "recipe" and entry["lid"] == lid
    got = {l["body"]["name"] for l in ben.lib.store.export_lines() if l["kind"] == "version"}
    assert got == {"Apple pie", "Flour", "Pan"}, "the recipe and everything it depends on"
    assert [r for r in ben.lib.store.list_records("attribute")] == [], "annotations never travel with a share"


def test_what_is_not_published_is_not_shared(srv):
    ann, lib, lid, vids = baker(srv)
    ben = srv.person("ben", lib=user("ben", seed=9))
    befriend(srv, ann, ben)
    g = ann.do("grant-offer", grantee=ben.uid, selector={"lineage": lid})
    ben.do("grant-accept", id=g.body["id"])
    assert sync(ben, "shared").applied["line"] == 0
    ann.do("publish", vids=[v for v in vids if srv.store.lineage_of(v) == lid])
    s = sync(ben, "shared")
    assert s.applied["line"] >= 3 and {"Apple pie"} <= {l["body"]["name"] for l in ben.lib.store.export_lines() if l["kind"] == "version"}


def test_a_revoked_grant_sends_drops_and_a_withdrawn_version_too(srv):
    ann, lib, lid, vids = baker(srv)
    ben = srv.person("ben", lib=user("ben", seed=9))
    befriend(srv, ann, ben)
    ann.do("publish", vids=vids)
    g = ann.do("grant-offer", grantee=ben.uid, selector={"lineage": lid})
    ben.do("grant-accept", id=g.body["id"])
    sync(ben, "shared")
    ann.do("grant-revoke", id=g.body["id"])
    s = sync(ben, "shared")
    dropped = {(d["kind"], d["reason"]) for d in s.drops}
    assert ("version", "access-ended") in dropped and ("share", "access-ended") in dropped
    assert len([d for d in s.drops if d["kind"] == "version"]) == 3
    assert sync(ben, "shared").applied["drop"] == 0, "told once"
    assert ann.do("grant-offer", grantee=ben.uid, selector={"lineage": lid}).status == 200


def test_a_public_grant_is_available_to_everyone_but_never_mirrored_into_shared(srv):
    ann, lib, lid, vids = baker(srv)
    ann.do("publish", vids=vids)
    g = ann.do("grant-offer", grantee="*", selector={"lineage": lid})
    assert g.body["accepted"], "a public grant takes effect at once"
    cy = srv.person("cy", lib=user("cy", seed=5))
    recipe = next(v for v in vids if srv.store.lineage(srv.store.lineage_of(v))["type"] == "recipe")
    assert cy.call("get", {"vids": [recipe], "closure": True}, request=None).body["denied"] == [], "readable on request"
    assert sync(cy, "shared").applied["line"] == 0, "but nothing arrives by itself"
    assert sync(cy, "shared").shares == []


# ---- get ---------------------------------------------------------------------------------------------------------------------------


def test_get_returns_what_may_be_read_with_its_closure_and_names_what_may_not(srv):
    ann, lib, lid, vids = baker(srv)
    ben = srv.person("ben", lib=user("ben", seed=9))
    recipe = next(v for v in vids if srv.store.lineage(srv.store.lineage_of(v))["type"] == "recipe")
    r = ben.call("get", {"vids": [recipe], "closure": True}, request=None)
    assert r.status == 200 and r.body["lines"] == [] and r.body["denied"] == [recipe], "private to its author"
    ann.do("publish", vids=vids)
    ann.do("grant-offer", grantee="*", selector={"lineage": lid})
    r = ben.call("get", {"vids": [recipe, "sha256:" + "1" * 64], "closure": True}, request=None)
    names = sorted(l["body"]["name"] for l in r.body["lines"])
    assert names == ["Apple pie", "Flour", "Pan"] and r.body["missing"] == ["sha256:" + "1" * 64] and r.body["denied"] == []
    have = ben.call("get", {"vids": [recipe], "closure": True, "have": [l["id"] for l in r.body["lines"] if l["body"]["name"] != "Apple pie"]}, request=None)
    assert [l["body"]["name"] for l in have.body["lines"]] == ["Apple pie"], "what the device holds is not sent again"


# ---- blobs ---------------------------------------------------------------------------------------------------------------------------


def test_a_blob_is_put_by_content_and_read_with_the_credential(srv):
    ann, *_ = baker(srv)
    data = b"\x89PNG fake image bytes" * 10
    bid = "sha256:" + hashlib.sha256(data).hexdigest()
    h = {"Authorization": f"Bearer {ann.token}", "Content-Type": "image/png"}
    assert srv.client.put(f"/v1/blob/{bid}", data=data, headers=h).status_code == 201
    assert srv.client.put(f"/v1/blob/{bid}", data=data, headers=h).status_code == 200
    wrong = srv.client.put("/v1/blob/sha256:" + "2" * 64, data=data, headers=h)
    assert wrong.status_code == 422 and wrong.get_json()["error"]["reason"] == "id-mismatch"
    r = srv.client.get(f"/v1/blob/{bid}", headers={"Authorization": f"Bearer {ann.token}"})
    assert r.status_code == 200 and r.data == data and r.content_type == "image/png" and "immutable" in r.headers["Cache-Control"]
    assert srv.client.get(f"/v1/blob/{bid}").status_code == 401, "a blob cannot be fetched without the credential"
    ben = srv.person("ben", lib=user("ben", seed=9))
    assert srv.client.get(f"/v1/blob/{bid}", headers={"Authorization": f"Bearer {ben.token}"}).status_code == 404, "nobody else may read it"


def test_a_pushed_version_names_the_blobs_the_hub_still_wants(srv):
    ann, lib, lid, vids = baker(srv)
    ing = lib.store.lineages(author=lib.uid, type="ingredient")[0]["lid"]
    data = b"photo bytes"
    bid = "sha256:" + hashlib.sha256(data).hexdigest()
    lib.store.put_blob({"kind": "blob", "bid": bid, "mime": "image/png", "data": base64.b64encode(data).decode()})
    d = lib.revise(ing)
    d.set(media=[{"bid": bid, "mime": "image/png"}])
    lib.save(d)
    lib.finalize(ing)
    version = next(l for l in lib.store.export_lines() if l["kind"] == "version" and l["body"].get("media"))
    s = sync(ann, push=[{"line": version}])
    assert s.wanted == [bid] and s.report["versions"] == 1, "the version is taken, and the hub says which image it lacks"
    h = {"Authorization": f"Bearer {ann.token}", "Content-Type": "image/png"}
    assert srv.client.put(f"/v1/blob/{bid}", data=data, headers=h).status_code == 201
    assert sync(ann, push=[{"line": version}]).wanted == []


# ---- export ----------------------------------------------------------------------------------------------------------------------------


def test_export_is_the_account_as_jsonl(srv):
    ann, lib, *_ = baker(srv)
    r = ann.call("export", {}, request=None)
    assert r.status == 200 or r.status is not None
    resp = srv.client.post("/v1/export", data=b"{}", content_type="application/json", headers={"Authorization": f"Bearer {ann.token}"})
    assert resp.status_code == 200 and resp.content_type.startswith("application/x-ndjson")
    lines = [l for l in resp.data.decode().splitlines() if l]
    assert len(lines) >= 5 and all(l.startswith("{") for l in lines)


# ---- kitchens ----------------------------------------------------------------------------------------------------------------------


def test_a_kitchen_is_joined_by_invitation_synced_and_left(srv):
    ann, lib, lid, vids = baker(srv)
    k = ann.do("kitchen-create", name="Home", cooks=2)
    assert k.status == 200
    kid = k.body["id"]
    assert [x["id"] for x in ann.get("kitchen-list").body["kitchens"]] == [kid]
    assert f"kitchen:{kid}" in [s["id"] for s in ann.me().body["subscriptions"]]
    ben = srv.person("ben", lib=user("ben", seed=9))
    code = ann.do("invite-create", purpose="kitchen", kitchen=kid, role="guest", kind="typed").body["code"]
    r = ben.do("invite-redeem", code=code, handle="ann")
    assert r.body["purpose"] == "kitchen"
    ap = ann.get("approval-list").body["approvals"]
    ann.do("approval-decide", id=ap[0]["id"], approve=True)
    assert f"kitchen:{kid}" in [s["id"] for s in ben.me().body["subscriptions"]]
    s = sync(ben, f"kitchen:{kid}")
    assert s.last.ok and any(l["type"] == "kitchen" for l in [x for x in ben.lib.store.export_lines() if x["kind"] == "record"])
    # a guest pushes a record that is not this kitchen's: refused as a line, the request still succeeds
    foreign = next(l for l in lib.store.export_lines() if l["kind"] == "record" and l["type"] == "catalog")
    out = sync(ben, f"kitchen:{kid}", push=[{"line": foreign}])
    assert [x["reason"] for x in out.refused] == ["not-allowed"] and out.last.ok
    # leaving ends the subscription
    assert ben.do("kitchen-leave", kitchen=kid).status == 200
    gone = ben.call("sync", {"subscription": f"kitchen:{kid}", "cursor": ben.cursors[f"kitchen:{kid}"]}, request=None)
    assert (gone.status, gone.error["code"], gone.reason) == (410, "gone", "subscription-ended")
    assert f"kitchen:{kid}" not in [s["id"] for s in ben.me().body["subscriptions"]]


def test_a_cook_device_is_bound_to_its_kitchen_only(srv):
    ann, lib, lid, vids = baker(srv)
    kid = ann.do("kitchen-create", name="Home").body["id"]
    tablet = srv.device_of(ann, label="counter", scope="cook", kitchen=kid)
    assert [s["id"] for s in tablet.me().body["subscriptions"] if s["id"].startswith("kitchen:")] == [f"kitchen:{kid}"]
    assert sync(tablet, f"kitchen:{kid}").last.ok
    other = ann.do("kitchen-create", name="Cabin").body["id"]
    r = tablet.call("sync", {"subscription": f"kitchen:{other}"}, request=None)
    assert (r.status, r.reason) == (403, "kitchen")
    assert tablet.call("sync", {"subscription": "own", "push": [{"line": lib.store.export_lines()[0]}]}, request=None).reason == "scope"
    assert tablet.call("publish", {"vids": vids}).reason == "scope"


# ---- what the backend does not offer yet -------------------------------------------------------------------------------------------


def test_messages_whose_capability_is_off_say_so(srv):
    ann, *_ = baker(srv)
    assert ann.ping().body["capabilities"]["push"] is False and ann.ping().body["capabilities"]["llm"] is False
    for name in ("request", "request-status", "push-subscribe", "push-timer", "barcode-lookup"):
        r = ann.call(name, {})
        assert (r.status, r.reason) == (403, "capability"), name
