"""Search and catalog browsing of shared and available content (protocol.md 6.4, 6.5)."""

import pytest

from feed_me import contacts
from libs import kind, pie, user
from protocol_world import Server
from pwa_client import sync


@pytest.fixture
def srv():
    return Server()


def publisher(srv, handle, recipes, seed):
    """A person with catalog "Mine/<Folder>/..." holding recipes named in `recipes` ({folder: [names]}), all pushed and published."""
    lib = user(handle, seed=seed)
    flour, pan = kind(lib, "ingredient", "Flour"), kind(lib, "equipment", "Pan")
    for folder, names in recipes.items():
        fid = lib.add_folder(folder)
        for name in names:
            lid = pie(lib, flour, pan, name, slug=name.lower().replace(" ", "-"))
            lib.finalize(lid)
            lib.file(lid, folder)
    dev = srv.person(handle, lib=lib)
    sync(dev, push=[{"line": l} for l in lib.store.export_lines()])
    vids = [v for l in lib.store.lineages(author=lib.uid) for v in lib.store.versions(l["lid"])]
    dev.do("publish", vids=vids)
    return dev, lib


def public(dev, lib, name="Mine"):
    return dev.do("grant-offer", grantee="*", selector={"catalog": lib.catalog(name)["id"]})


@pytest.fixture
def world(srv):
    ann, alib = publisher(srv, "ann", {"Pies": ["Apple pie", "Cherry pie"], "Soups": ["Leek soup"]}, 1)
    public(ann, alib)
    bea, blib = publisher(srv, "bea", {"Breads": ["Rye bread"]}, 2)
    ben = srv.person("ben", lib=user("ben", seed=9))
    return srv, ann, bea, ben


# ---- search ----------------------------------------------------------------------------------------------------------------------------


def test_search_of_available_finds_what_others_made_public_and_says_why(world):
    srv, ann, bea, ben = world
    r = ben.call("search", {"q": "apple", "scope": ["available"]}, request=None)
    assert r.status == 200 and r.body["total"] == 1
    h = r.body["hits"][0]
    assert h["name"] == "Apple pie" and h["source"] == "available" and h["owner"]["handle"] == "ann" and h["type"] == "recipe"
    assert h["why"] and h["facts"]["time"] > 0 and {"text", "mark"} <= set(h["snippet"][0]) if h["snippet"] else True
    assert r.body["query"] == "apple"


def test_search_uses_the_query_language_and_warns_about_mistakes(world):
    srv, ann, bea, ben = world
    r = ben.call("search", {"q": "pie time<2h diet:keto", "scope": ["available"]}, request=None)
    assert r.body["total"] == 2 and r.body["query"] == "pie time<=1h59m59s"
    assert any("diet" in w for w in r.body["warnings"])
    none = ben.call("search", {"q": "pie tag:dessert", "scope": ["available"]}, request=None)
    assert none.body["total"] == 0 and any("course" in w for w in none.body["warnings"])


def test_search_never_returns_what_the_account_may_not_read(world):
    srv, ann, bea, ben = world
    assert ben.call("search", {"q": "rye", "scope": ["available"]}, request=None).body["total"] == 0, "bea shared nothing"
    assert ben.call("search", {"q": "rye", "scope": ["shared"]}, request=None).body["total"] == 0
    # bea offers to ben; until he accepts it is neither shared nor available
    contacts.form(srv.store, srv.env, bea.uid, ben.uid, "code")
    g = bea.do("grant-offer", grantee=ben.uid, selector={"catalog": bea.lib.catalog("Mine")["id"]})
    assert ben.call("search", {"q": "rye"}, request=None).body["total"] == 0
    ben.do("grant-accept", id=g.body["id"])
    r = ben.call("search", {"q": "rye"}, request=None)
    assert r.body["total"] == 1 and r.body["hits"][0]["source"] == "shared"
    assert [h["source"] for h in ben.call("search", {"q": "pie"}, request=None).body["hits"]] == ["available", "available"]


def test_search_is_paged_and_bounded(world):
    srv, ann, bea, ben = world
    r1 = ben.call("search", {"q": "pie", "scope": ["available"], "limit": 1}, request=None)
    assert len(r1.body["hits"]) == 1 and r1.body["total"] == 2 and r1.body["next"] == 1
    r2 = ben.call("search", {"q": "pie", "scope": ["available"], "limit": 1, "offset": 1}, request=None)
    assert r2.body["hits"][0]["vid"] != r1.body["hits"][0]["vid"] and "next" not in r2.body
    huge = ben.call("search", {"q": "pie", "scope": ["available"], "limit": 10 ** 6}, request=None)
    assert len(huge.body["hits"]) <= srv.backend.limits.search_page
    assert ben.call("search", {"q": "pie", "scope": ["everything"]}, request=None).reason == "malformed"
    assert ben.call("search", {"scope": ["available"]}, request=None).reason == "missing-field"


def test_ones_own_recipes_are_not_available_to_oneself(world):
    srv, ann, bea, ben = world
    assert ann.call("search", {"q": "apple", "scope": ["available"]}, request=None).body["total"] == 0


# ---- browsing --------------------------------------------------------------------------------------------------------------------------


def test_available_catalogs_are_listed_and_a_level_is_one_request(world):
    srv, ann, bea, ben = world
    cs = ben.call("catalogs", {"scope": "available"}, request=None).body
    assert cs["total"] == 1 and cs["catalogs"][0]["name"] == "Mine" and cs["catalogs"][0]["count"] == 3 and cs["catalogs"][0]["owner"]["handle"] == "ann"
    cid = cs["catalogs"][0]["id"]
    top = ben.call("catalog", {"id": cid}, request=None).body
    assert [(n["kind"], n["name"]) for n in top["nodes"]] == [("folder", "Pies"), ("folder", "Soups")]
    assert top["below"]["entries"] == 3 and top["below"]["folders"] == 2 and top["below"]["bytes"] > 0
    pies = next(n for n in top["nodes"] if n["name"] == "Pies")
    assert pies["below"] == {"entries": 2, "folders": 0} and pies["slug"] == "pies"
    level = ben.call("catalog", {"id": cid, "path": ["pies"]}, request=None).body
    assert [n["name"] for n in level["nodes"]] == ["Apple pie", "Cherry pie"] and level["below"]["entries"] == 2
    assert all(n["kind"] == "entry" and n["type"] == "recipe" and n["vid"].startswith("sha256:") for n in level["nodes"])
    assert ben.call("catalog", {"id": cid, "path": ["nope"]}, request=None).status == 404


def test_a_catalog_that_is_not_public_or_shared_is_not_found(world):
    srv, ann, bea, ben = world
    cid = bea.lib.catalog("Mine")["id"]
    assert ben.call("catalog", {"id": cid}, request=None).status == 404
    assert ben.call("catalogs", {"scope": "shared"}, request=None).body == {"catalogs": [], "total": 0}
    assert ben.call("catalogs", {"scope": "elsewhere"}, request=None).reason == "malformed"


def test_load_all_is_the_entries_at_or_below_a_level_then_get_with_closure(world):
    srv, ann, bea, ben = world
    cid = ben.call("catalogs", {"scope": "available"}, request=None).body["catalogs"][0]["id"]
    below = ben.call("catalog-entries", {"id": cid, "path": ["pies"]}, request=None).body
    assert below["total"] == 2 and below["size"]["entries"] == 2 and below["size"]["bytes"] > 0
    allr = ben.call("catalog-entries", {"id": cid}, request=None).body
    assert allr["total"] == 3
    page = ben.call("catalog-entries", {"id": cid, "limit": 2, "offset": 2}, request=None).body
    assert len(page["entries"]) == 1 and page["total"] == 3
    got = ben.call("get", {"vids": [e["vid"] for e in allr["entries"]], "closure": True}, request=None).body
    assert got["denied"] == [] and got["missing"] == []
    assert sorted({l["body"]["name"] for l in got["lines"] if l["body"]["type"] == "recipe"}) == ["Apple pie", "Cherry pie", "Leek soup"]
    assert {"Flour", "Pan"} <= {l["body"]["name"] for l in got["lines"]}, "the ingredients and equipment come with them"
    again = ben.call("get", {"vids": [e["vid"] for e in allr["entries"]], "closure": True, "have": [l["id"] for l in got["lines"]]}, request=None).body
    assert again["lines"] == [], "a second Load all sends nothing it already sent"
