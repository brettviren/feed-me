"""Seed a hub database for the browser checks: an account `bea` with a public catalog (Pies: two recipes, Soups: one) and a private catalog Gifts
(Sweet: Lemon tart), then print an admin code for a new account `ann`.   uv run python tests/e2e/seed_hub.py FILE.db
   uv run python tests/e2e/seed_hub.py FILE.db offer ann     bea becomes a contact of ann and offers her Gifts
   uv run python tests/e2e/seed_hub.py FILE.db revoke ann    bea takes back what she offered ann"""

import hashlib
import json
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from libs import kind, pie, user  # noqa: E402

from feed_me.api import Backend  # noqa: E402
from feed_me.env import Env  # noqa: E402
from feed_me.store import Store  # noqa: E402


def offer(db: str, handle: str) -> None:
    from feed_me import contacts

    backend = Backend(Store(db, shared=True), Env.system())
    bea, other = backend.auth.by_handle("bea")["uid"], backend.auth.by_handle(handle)["uid"]
    contacts.form(backend.store, backend.env, bea, other, "code")
    gifts = next(c for c in backend.store.list_records("catalog", owner=bea) if c["name"] == "Gifts")
    backend.hub.grant(bea, other, {"catalog": gifts["id"]})
    print(json.dumps({"offered": gifts["name"]}))


def revoke(db: str, handle: str) -> None:
    backend = Backend(Store(db, shared=True), Env.system())
    bea, other = backend.auth.by_handle("bea")["uid"], backend.auth.by_handle(handle)["uid"]
    for g in backend.hub.grants(bea):
        if g["grantee"] == other:
            backend.hub.revoke(bea, g["id"])
    print(json.dumps({"revoked": handle}))


def main(db: str) -> None:
    backend = Backend(Store(db, shared=True), Env.system())
    lib = user("bea", seed=42)
    flour, pan = kind(lib, "ingredient", "Flour"), kind(lib, "equipment", "Pie pan")
    for folder, names in {"Pies": ["Apple pie", "Cherry pie"], "Soups": ["Leek soup"]}.items():
        lib.add_folder(folder)
        for name in names:
            lid = pie(lib, flour, pan, name, slug=name.lower().replace(" ", "-"))
            lib.finalize(lid)
            lib.file(lid, folder)
    gift = pie(lib, flour, pan, "Lemon tart", slug="lemon-tart")      # a private catalog, offered to a person by `offer` below
    lib.finalize(gift)
    lib.add_folder("Sweet", catalog="Gifts")
    lib.file(gift, "Sweet", catalog="Gifts")
    token = "fm_" + uuid.uuid4().hex
    inv = backend.auth.admin_invite("bea")
    backend.auth.enroll(code=inv.code, handle="bea", uid=lib.uid, device_id=str(uuid.uuid4()), label="seed", cred_hash=hashlib.sha256(token.encode()).hexdigest())
    backend.hub.replicate(lib, actor=lib.uid)
    vids = [v for li in lib.store.lineages(author=lib.uid) for v in lib.store.versions(li["lid"])]
    backend.hub.publish(lib.uid, vids)
    backend.hub.grant(lib.uid, "*", {"catalog": lib.catalog("Mine")["id"]})
    print(json.dumps({"code": backend.auth.admin_invite("ann").code}))


if __name__ == "__main__":
    {"offer": offer, "revoke": revoke}[sys.argv[2]](sys.argv[1], sys.argv[3]) if sys.argv[2:3] else main(sys.argv[1])
