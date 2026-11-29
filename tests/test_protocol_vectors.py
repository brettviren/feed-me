"""Golden transcripts of the protocol (docs/design/protocol.md 14): each is an ordered list of `{request, response}` that the Python backend
answers byte for byte, and that the PWA's own client replays against a fake backend.  `UPDATE_VECTORS=1` rewrites them after a reviewed change.

Everything that could vary is fixed: IDs and times come from a deterministic environment, device credentials are derived from the device ID.
"""

import json
import os
import re
from pathlib import Path

from feed_me import contacts
from libs import kind, pie, user
from protocol_world import Server
from pwa_client import sync

DIR = Path(__file__).parent / "vectors" / "protocol"


def tiny(handle, seed):
    lib = user(handle, seed=seed)
    flour, pan = kind(lib, "ingredient", "Flour"), kind(lib, "equipment", "Pan")
    lid = pie(lib, flour, pan, "Apple pie", slug="apple-pie")
    lib.finalize(lid)
    lib.add_folder("Pies")
    lib.file(lid, "Pies")
    return lib


def linking():
    srv = Server()
    d = srv.pwa()
    d.link(srv.auth.admin_invite("ann").code, handle="ann")
    d.call("enroll", {"code": "ZZZZZ-ZZZZZ", "handle": "ann", "uid": d.uid, "device_id": "other", "label": "x", "cred_hash": "0" * 64}, auth=False)
    d.me()
    return d.transcript


def errors():
    srv = Server()
    d = srv.person("ann")
    d.transcript.clear()
    d.call("me", auth=False, request=None)
    d.call("nothing-like-this", request=None)
    d.call("me", version=9, request=None)
    d.call("invite-create", {"purpose": "introduction"}, request=None)
    d.call("me", raw=b"[1]", request=None)
    d.call("sync", {"subscription": "own", "cursor": "garbage"}, request=None)
    d.call("device-rename", {"device_id": d.device_id, "label": "main"}, request="k-1")
    d.call("device-rename", {"device_id": d.device_id, "label": "main"}, request="k-1")
    d.call("device-rename", {"device_id": d.device_id, "label": "other"}, request="k-1")
    return d.transcript


def approval():
    srv = Server()
    ann = srv.person("ann")
    code = ann.do("invite-create", purpose="device", kind="typed", confirmation=True).body["code"]
    tab = srv.pwa("tablet")
    tab.link(code, handle="ann")
    tab.call("me", request=None)
    tab.call("enroll-status", {"device_id": tab.device_id}, request=None)
    ap = ann.get("approval-list").body["approvals"]
    ann.do("approval-decide", id=ap[0]["id"], approve=True)
    tab.call("enroll-status", {"device_id": tab.device_id}, request=None)
    return tab.transcript + [{"note": "the other device's side"}] + ann.transcript[-3:]


def own_sync():
    srv = Server()
    lib = tiny("ann", 1)
    phone = srv.person("ann", lib=lib)
    phone.transcript.clear()
    sync(phone, push=[{"line": l} for l in lib.store.export_lines()])
    tablet = srv.device_of(phone)
    tablet.transcript.clear()
    sync(tablet, limit=4)
    lib.tag({"lid": lib.store.lineages(type="recipe")[0]["lid"]}, "weeknight")
    sync(phone, push=[{"line": l} for l in lib.store.export_lines()])
    sync(tablet, limit=4)
    sync(tablet, limit=4)
    return phone.transcript + [{"note": "the second device"}] + tablet.transcript


def available():
    srv = Server()
    alib = tiny("ann", 1)
    ann = srv.person("ann", lib=alib)
    sync(ann, push=[{"line": l} for l in alib.store.export_lines()])
    ann.do("publish", vids=[v for l in alib.store.lineages(author=alib.uid) for v in alib.store.versions(l["lid"])])
    ann.do("grant-offer", grantee="*", selector={"catalog": alib.catalog("Mine")["id"]})
    ben = srv.person("ben", lib=user("ben", seed=9))
    ben.transcript.clear()
    cid = ben.call("catalogs", {"scope": "available"}, request=None).body["catalogs"][0]["id"]
    ben.call("catalog", {"id": cid}, request=None)
    ben.call("catalog", {"id": cid, "path": ["pies"]}, request=None)
    ben.call("search", {"q": "apple pie time<2h", "scope": ["available"], "limit": 10}, request=None)
    entries = ben.call("catalog-entries", {"id": cid}, request=None).body["entries"]
    ben.call("get", {"vids": [e["vid"] for e in entries], "closure": True}, request=None)
    return ben.transcript


SCENARIOS = {"linking": linking, "errors": errors, "approval": approval, "own-sync": own_sync, "available": available}


CODE = re.compile(r"\b[A-HJ-NP-Z2-9]{5}-[A-HJ-NP-Z2-9]{5}\b|fmi_[A-Za-z0-9_-]+")


def build() -> dict:
    """Each scenario as JSON, with the one-time codes (random by design) replaced by a placeholder."""
    return {name: json.loads(CODE.sub("<code>", json.dumps(fn(), sort_keys=True))) for name, fn in SCENARIOS.items()}


def test_the_transcripts_are_what_the_backend_says():
    now = build()
    if os.environ.get("UPDATE_VECTORS"):
        DIR.mkdir(parents=True, exist_ok=True)
        for name, t in now.items():
            (DIR / f"{name}.json").write_text(json.dumps(t, indent=1, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    for name, t in now.items():
        assert t == json.loads((DIR / f"{name}.json").read_text(encoding="utf-8")), f"{name}: review the change, then UPDATE_VECTORS=1 uv run pytest tests/test_protocol_vectors.py"


def test_the_transcripts_are_the_same_every_time():
    assert build() == build()


def test_the_transcripts_cover_the_conversations_that_matter():
    t = {name: json.loads((DIR / f"{name}.json").read_text(encoding="utf-8")) for name in SCENARIOS}
    statuses = {e["response"]["status"] for v in t.values() for e in v if "response" in e}
    assert {200, 400, 401, 403, 409, 410, 426} <= statuses, statuses
    flat = [e for v in t.values() for e in v if "request" in e]
    messages = {e["request"]["path"] for e in flat}
    assert {"/ping", "/v1/enroll", "/v1/me", "/v1/sync", "/v1/search", "/v1/catalog", "/v1/catalog-entries", "/v1/get", "/v1/enroll-status"} <= messages
