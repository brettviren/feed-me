"""A small, fully valid set of feed-me objects built from the example texts, for tests to use and to break.

Everything is deterministic: lineage IDs are UUIDv5 of the slug, part keys come from :class:`SeqKeys`, so version IDs are
stable from run to run.
"""

import copy
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from feed_me import text
from feed_me.text import DictResolver, SeqKeys
from feed_me.validate import validate_body
from feed_me.versions import make_version, pin_body

EXAMPLES = Path(__file__).parent / "examples"
NS = uuid.UUID("0b3b1c3c-6a64-4c63-a9b6-0d7e0d9a1f00")
AUTHOR = "3b1f0c2e-9d4a-4e6b-8f7a-5c2d1e0b9a84"
OTHER_USER = "8d2a6f10-5b7c-4d3e-9a1b-2c4e6f8a0b13"
STAMP = "2026-11-28T12:00:00Z-0001-dev"
T0 = "2026-11-28T12:00:00Z"
ROLE = {"ingredient": "ingredient", "equipment": "equipment", "recipe": "recipe"}


def lid_for(kind: str, slug: str) -> str:
    return str(uuid.uuid5(NS, f"{kind}:{slug}"))


def split_documents(src: str) -> list[str]:
    docs, cur = [], []
    for line in src.split("\n"):
        if line.startswith("----"):
            docs.append("\n".join(cur))
            cur = []
        else:
            cur.append(line)
    docs.append("\n".join(cur))
    return [d for d in docs if d.strip()]


def kind_and_slug(src: str) -> tuple[str, str]:
    kind, slug = None, None
    for line in src.split("\n"):
        if kind is None and line and not line.startswith("#"):
            kind = line.split(":")[0]
        if line.startswith("slug: "):
            slug = line[6:]
    return kind, slug


@dataclass
class World:
    resolver: DictResolver
    texts: dict[str, str]  # "kind:slug" -> source text
    drafts: dict[str, dict] = field(default_factory=dict)  # "kind:slug" -> draft body
    versions: dict[str, dict] = field(default_factory=dict)  # "kind:slug" -> version line

    def vid(self, name: str) -> str:
        return self.versions[name]["id"]

    def lid(self, name: str) -> str:
        return self.versions[name]["body"]["lid"]

    def body(self, name: str) -> dict:
        return copy.deepcopy(self.versions[name]["body"])

    def draft(self, name: str) -> dict:
        return copy.deepcopy(self.drafts[name])

    def lines(self) -> list[dict]:
        return [copy.deepcopy(v) for v in self.versions.values()]


def load_texts() -> dict[str, str]:
    texts: dict[str, str] = {}
    for doc in split_documents((EXAMPLES / "text" / "catalog.txt").read_text()):
        k, s = kind_and_slug(doc)
        texts[f"{k}:{s}"] = doc + "\n"
    for p in sorted((EXAMPLES / "text").glob("*.txt")):
        if p.name == "catalog.txt":
            continue
        doc = p.read_text()
        k, s = kind_and_slug(doc)
        texts[f"{k}:{s}"] = doc
    return texts


def build() -> World:
    texts = load_texts()
    slugs = {(kind, slug): lid_for(kind, slug) for kind, slug in (n.split(":") for n in texts)}
    resolver = DictResolver(slugs)
    w = World(resolver, texts)
    order = sorted(texts, key=lambda n: {"ingredient": 0, "equipment": 0, "recipe": 1, "menu": 2}[n.split(":")[0]])
    for name in order:
        kind, slug = name.split(":")
        doc = text.parse(texts[name], resolver=resolver, keygen=SeqKeys(), author=AUTHOR, lid=lid_for(kind, slug))
        assert not validate_body(doc.body, "draft"), (name, validate_body(doc.body, "draft"))
        w.drafts[name] = doc.body
        pins = {lid: v["id"] for v in w.versions.values() for lid in [v["body"]["lid"]]}
        final = pin_body(doc.body, pins)
        problems = validate_body(final, "final")
        assert not problems, (name, problems)
        w.versions[name] = make_version(final, {"slug": name})
    return w


def build_menu(w: World) -> None:
    """Add the menu (and its draft) that serves the curry and the pie."""
    aloo, pie = w.body("recipe:aloo-gobi"), w.body("recipe:apple-pie")
    final = lambda b: next(f["pkey"] for f in b["foods"] if f.get("name") in ("Aloo gobi", "Apple pie"))  # noqa: E731
    src = f"""\
menu: Dinner
slug: dinner
course: main dessert

member: m1
  recipe: aloo-gobi
  scale: 2

member: m2
  recipe: apple-pie

food: Dinner
  qty: 8 portion

step: Serve both
  time: 5m active 5m
  in: m1.{final(aloo)}, m2.{final(pie)}
  out: Dinner
"""
    w.texts["menu:dinner"] = src
    doc = text.parse(src, resolver=w.resolver, keygen=SeqKeys(), author=AUTHOR, lid=lid_for("menu", "dinner"))
    w.drafts["menu:dinner"] = doc.body
    pins = {v["body"]["lid"]: v["id"] for v in w.versions.values()}
    final_body = pin_body(doc.body, pins)
    assert not validate_body(final_body, "final"), validate_body(final_body, "final")
    w.versions["menu:dinner"] = make_version(final_body, {"slug": "menu:dinner"})


def dish_body(w: World, of: str = "recipe:apple-pie", scale: str = "1") -> dict:
    return {
        "type": "dish", "schema": 1, "lid": lid_for("dish", f"{of}-1"), "author": AUTHOR, "prev": [],
        "name": "Thursday pie",
        "of": w.vid(of), "of_lid": w.lid(of),
        "prepare": {
            "began": "2026-11-27T16:00:00Z", "duration": 6300, "cooks": [AUTHOR, "Guest"], "scale": scale,
            "notes": "Used Granny Smith apples.", "accuracy": 4, "difficulty": 3,
            "actuals": [{"step": "22222224", "began": "2026-11-27T16:00:00Z", "ended": "2026-11-27T16:15:00Z"}],
        },
        "product": {"name": "Pie", "qty": {"v": "8", "u": "portion"}, "enjoyment": 5},
    }


def full_world() -> World:
    w = build()
    build_menu(w)
    d = dish_body(w)
    w.versions["dish:pie-1"] = make_version(d, {"slug": "dish:pie-1"})
    return w


# ---- class P records -----------------------------------------------------------------------------------------------


def U(n: int) -> str:
    """A fixed valid UUID (version 4, variant 8) numbered n."""
    return f"00000000-0000-4000-8000-{n:012d}"


def records(w: World) -> dict[str, dict]:
    oven = {"lid": w.lid("equipment:oven"), "vid": w.vid("equipment:oven")}
    potato = {"lid": w.lid("ingredient:potato"), "vid": w.vid("ingredient:potato")}
    pie = {"lid": w.lid("recipe:apple-pie"), "vid": w.vid("recipe:apple-pie")}
    base = {"kind": "record", "stamp": STAMP}
    pr = {**base, "owner": AUTHOR, "created": T0}
    return {
        "user": {**base, "type": "user", "id": AUTHOR, "owner": AUTHOR, "created": T0, "handle": "bv", "display_name": "Brett", "units": "us"},
        "kitchen": {**pr, "type": "kitchen", "id": U(1), "name": "Home", "cooks": 2,
                    "members": [{"eid": U(10), "stamp": STAMP, "uid": AUTHOR, "role": "owner"}],
                    "equipment": [{"eid": U(11), "stamp": STAMP, "equipment": oven, "count": 1},
                                  {"eid": U(12), "stamp": STAMP, "equipment": oven, "capacity": 4, "note": "garage oven", "deleted": True}],
                    "supply": [{"eid": U(13), "stamp": STAMP, "ingredient": potato, "qty": {"v": "2", "u": "kg"}, "where": U(11), "acquired": T0}]},
        "catalog": {**pr, "type": "catalog", "id": U(2), "name": "Mine",
                    "items": [{"eid": U(20), "stamp": STAMP, "kind": "folder", "name": "Desserts"},
                              {"eid": U(21), "stamp": STAMP, "kind": "entry", "parent": U(20), "target": pie, "follow": True}]},
        "store": {**pr, "type": "store", "id": U(3), "name": "Corner Market", "aisles": ["produce", "dairy", "baking"], "labels": {"produce": "Fruit and veg"}},
        "shopping_list": {**pr, "type": "shopping_list", "id": U(4), "name": "Weekend", "store": U(3),
                          "sources": [{"eid": U(40), "stamp": STAMP, "target": pie, "scale": "2"}],
                          "items": [{"eid": U(41), "stamp": STAMP, "ingredient": potato, "qty": {"v": "3", "u": "each"}, "from": [U(40)],
                                     "checked": {"by": AUTHOR, "at": T0}},
                                    {"eid": U(42), "stamp": STAMP, "ingredient": potato, "qty": {"v": "1", "u": "kg"}, "manual": True, "note": "for chips"}]},
        "session": {**pr, "type": "session", "id": U(5), "of": pie, "kitchen": U(1), "scale": "1", "state": "active",
                    "plan": [{"step": "22222224", "start": 0, "duration": 900}],
                    "events": [{"eid": U(50), "stamp": STAMP, "step": "22222224", "kind": "start", "at": T0, "by": AUTHOR}],
                    "notes": [{"eid": U(51), "stamp": STAMP, "text": "Oven runs hot.", "at": T0, "by": AUTHOR}]},
        "share_grant": {**pr, "type": "share_grant", "id": U(6), "grantee": OTHER_USER, "selector": {"kinds_of": {"lineage": pie["lid"]}, "types": ["ingredient"]}, "follow_new": True},
        "publication": {**base, "type": "publication", "owner": AUTHOR, "vid": pie["vid"], "lid": pie["lid"], "at": T0},
        "attribute": {**pr, "type": "attribute", "id": U(7), "targets": [{"lid": pie["lid"]}, {"vid": pie["vid"], "pkey": "22222224"}],
                      "attr": "rating", "value": {"dim": "enjoyment", "score": 5}, "visibility": "private"},
        "advisory": {**pr, "type": "advisory", "id": U(8), "target": pie["vid"], "advice": "unsafe", "reason": "Undercooked at the stated time."},
        "equiv": {**base, "type": "equiv", "owner": AUTHOR, "scope": AUTHOR, "member": potato["vid"], "canonical": potato["vid"], "method": "self", "profile": "ingredient/1", "decided": T0},
        "slug": {**base, "type": "slug", "owner": AUTHOR, "namespace": AUTHOR, "name": "recipe:apple-pie", "lid": pie["lid"]},
    }


def blob_line(data: bytes = b"\x89PNG fake image bytes") -> dict:
    import base64
    from feed_me.canon import bid_of

    return {"kind": "blob", "bid": bid_of(data), "mime": "image/png", "data": base64.b64encode(data).decode()}
