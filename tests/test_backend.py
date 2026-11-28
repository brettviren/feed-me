import json

import pytest

from feed_me import acl, catalog, importer, jobs, sync
from feed_me.cli import main as cli_main

from .conftest import ent


# -- auth ------------------------------------------------------------------------------
def test_claim_requires_valid_single_use_code(app, store):
    store.add_user("ann")
    code = store.make_invite("ann")
    c = app.test_client()
    assert c.post("/api/claim", json={"name": "ann", "code": "0000-0000-0000"}).status_code == 403
    ok = c.post("/api/claim", json={"name": "ann", "code": code})
    assert ok.status_code == 200 and ok.json["token"].startswith("fm_")
    assert c.post("/api/claim", json={"name": "ann", "code": code}).status_code == 403  # one use only


def test_claim_is_rate_limited(app, store):
    store.add_user("ann")
    c = app.test_client()
    codes = [c.post("/api/claim", json={"name": "ann", "code": "1111-1111-1111"}).status_code for _ in range(10)]
    assert 429 in codes


def test_api_requires_token_and_revocation_works(app, store, make_client):
    ann = make_client("ann")
    assert app.test_client().post("/api/sync", json={}).status_code == 401
    assert ann.call("get", "/api/me").json["user"] == "ann"
    dev = ann.call("get", "/api/me").json["device"]
    assert ann.call("delete", f"/api/devices/{dev}").status_code == 200
    assert ann.call("get", "/api/me").status_code == 401


def test_open_registration(app, cfg):
    c = app.test_client()
    assert c.post("/api/register", json={"name": "newbie"}).status_code == 403
    cfg.registration = "open"
    assert c.post("/api/register", json={"name": "newbie"}).status_code == 200
    assert c.post("/api/register", json={"name": "newbie"}).status_code == 400


# -- sync ------------------------------------------------------------------------------------
def test_push_pull_roundtrip_between_devices(app, store, make_client):
    ann = make_client("ann")
    r = ann.sync([ent("r1", name="Soup")])
    assert r["accepted"] == [{"id": "r1", "rev": 1}]
    # a second device of the same user receives it
    ann2 = make_client("ann")
    pulled = ann2.sync()["pull"]
    assert [e["id"] for e in pulled] == ["r1"] and pulled[0]["owner"] == "ann"
    assert ann2.sync()["pull"] == []  # cursor advanced


def test_edit_increments_rev_and_keeps_history(store, make_client):
    ann = make_client("ann")
    ann.sync([ent("r1", name="v1")])
    r = ann.sync([ent("r1", name="v2", base=1, updated="2026-01-02T00:00:00.000Z")])
    assert r["accepted"] == [{"id": "r1", "rev": 2}]
    assert [x["rev"] for x in store.revisions("r1")] == [1, 2]


def test_conflict_last_writer_wins(store, make_client):
    ann = make_client("ann")
    ann.sync([ent("r1", name="base")])
    ann.sync([ent("r1", name="newer", base=1, updated="2026-03-01T00:00:00.000Z")])
    # a stale edit based on rev 1 with an *older* stamp loses
    r = ann.sync([ent("r1", name="old", base=1, updated="2026-02-01T00:00:00.000Z")])
    assert r["conflicts"][0]["status"] == "stale" and r["conflicts"][0]["entity"]["name"] == "newer"
    # a stale edit with a *newer* stamp wins
    r = ann.sync([ent("r1", name="newest", base=1, updated="2026-04-01T00:00:00.000Z")])
    assert r["accepted"] == [{"id": "r1", "rev": 3}]
    assert store.get_entity("r1")["name"] == "newest"


def test_shopping_lists_merge_per_item(store, make_client):
    ann = make_client("ann")
    items = [{"id": "a", "name": "milk", "done": False, "updated": "2026-01-01T00:00:00.000Z"},
             {"id": "b", "name": "eggs", "done": False, "updated": "2026-01-01T00:00:00.000Z"}]
    ann.sync([ent("l1", "shopping_list", items=items)])
    ann.sync([ent("l1", "shopping_list", base=1, updated="2026-01-02T00:00:00.000Z",
                  items=[dict(items[0], done=True, updated="2026-01-02T00:00:00.000Z"), items[1]])])
    r = ann.sync([ent("l1", "shopping_list", base=1, updated="2026-01-03T00:00:00.000Z",
                      items=[items[0], dict(items[1], done=True, updated="2026-01-03T00:00:00.000Z")])])
    merged = r["conflicts"][0]["entity"]["items"]
    assert {i["id"]: i["done"] for i in merged} == {"a": True, "b": True}


def test_rejects_bad_input(store, make_client):
    ann = make_client("ann")
    r = ann.sync([{"id": "x", "type": "nonsense"}, {"id": "cat:recipe:x", "type": "recipe"}, "junk"])
    assert len(r["rejected"]) == 3 and not r["accepted"]


# -- sharing -----------------------------------------------------------------------------------
def share(ann, grantee, kind, value="", access="read"):
    r = ann.call("put", "/api/grants", json={"grantee": grantee, "kind": kind, "value": value, "access": access})
    assert r.status_code == 200, r.json
    return r.json["id"]


def ids(resp):
    return {e["id"] for e in resp["pull"]}


def test_nothing_is_shared_by_default(make_client):
    ann, bob = make_client("ann"), make_client("bob")
    ann.sync([ent("r1")])
    assert ids(bob.sync()) == set()


def test_share_by_type_tag_and_entity(make_client):
    ann, bob = make_client("ann"), make_client("bob")
    ann.sync([ent("t-veg", "tag", name="veg"), ent("t-sub", "tag", name="indian", tags=["t-veg"]),
              ent("r1", tags=["t-veg"]), ent("r2", tags=["t-sub"]), ent("r3"), ent("m1", "meal", members=["r3"]),
              ent("n1", "note", target="r1")])
    # bob has nothing yet; share the tag: tags of tags count
    share(ann, "bob", "tag", "t-veg")
    # (the sub-tag is itself tagged t-veg, so it comes along too)
    assert ids(bob.sync()) == {"r1", "r2", "t-sub"}
    # share a meal, which carries its members
    share(ann, "bob", "entity", "m1")
    assert ids(bob.sync()) == {"r1", "r2", "t-sub", "m1", "r3"}  # visibility changed: full foreign resend
    # the note about r1 is NOT shared just because r1 is
    assert "n1" not in ids(bob.sync())


def test_taggings_are_private_overlays_like_notes(make_client):
    ann, bob = make_client("ann"), make_client("bob")
    r = ann.sync([ent("t1", "tag", name="weeknight"), ent("r1"), ent("m1", "meal", members=["r1"]),
                  ent("g1", "tagging", target="cat:recipe:miso-soup", applied=["t1"])])
    assert len(r["accepted"]) == 4 and not r["rejected"]
    # a second device of the same user gets it back
    assert "g1" in ids(make_client("ann").sync())
    # sharing a container does not leak the owner's taggings; sharing the tagging itself does
    share(ann, "bob", "entity", "m1")
    assert "g1" not in ids(bob.sync())
    share(ann, "bob", "entity", "g1")
    assert "g1" in ids(bob.sync())
    # `applied` is a list like `tags`
    r = ann.sync([ent("g2", "tagging", target="cat:recipe:edamame", applied="t1")])
    assert r["rejected"] and not r["accepted"]


def test_specific_overrides_broad(make_client):
    ann, bob = make_client("ann"), make_client("bob")
    ann.sync([ent("r1"), ent("r2"), ent("r3", "meal")])
    share(ann, "bob", "all")
    share(ann, "bob", "entity", "r2", "none")
    assert ids(bob.sync()) == {"r1", "r3"}
    share(ann, "bob", "type", "recipe", "none")
    assert ids(bob.sync()) == {"r3"}


def test_revoking_removes_from_visible_ids(make_client):
    ann, bob = make_client("ann"), make_client("bob")
    ann.sync([ent("r1")])
    gid = share(ann, "bob", "type", "recipe")
    first = bob.sync()
    assert "r1" in ids(first) and first["visible_ids"] == ["r1"]
    assert ann.call("delete", f"/api/grants/{gid}").status_code == 200
    second = bob.sync()
    assert second["visible_ids"] == []  # client drops what is no longer listed


def test_recipe_dependencies_travel_with_it(make_client):
    ann, bob = make_client("ann"), make_client("bob")
    ann.sync([ent("i1", "ingredient"), ent("r1", ingredients=[{"ref": "i1", "qty": 1}]), ent("r2")])
    share(ann, "bob", "entity", "r1")
    assert ids(bob.sync()) == {"r1", "i1"}


def test_write_access_edits_and_notifies(store, make_client):
    ann, bob = make_client("ann"), make_client("bob")
    ann.sync([ent("l1", "shopping_list", name="groceries", items=[])])
    # read-only share: bob may not edit
    gid = share(ann, "bob", "entity", "l1", "read")
    bob.sync()
    r = bob.sync([ent("l1", "shopping_list", name="hacked", base=1, updated="2026-05-01T00:00:00.000Z")])
    assert r["rejected"] and store.get_entity("l1")["name"] == "groceries"
    # upgrade to write
    share(ann, "bob", "entity", "l1", "write")
    r = bob.sync([ent("l1", "shopping_list", name="groceries", base=1, updated="2026-05-02T00:00:00.000Z",
                      items=[{"id": "a", "name": "milk", "updated": "2026-05-02T00:00:00.000Z"}])])
    assert r["accepted"]
    notes = ann.sync()["notices"]
    assert notes and notes[0]["by"] == "bob" and notes[0]["entity"] == "l1" and "items" in notes[0]["summary"]
    # ack clears it
    assert ann.sync(ack=[notes[0]["id"]])["notices"] == []
    # write access never grants deletion
    r = bob.sync([ent("l1", "shopping_list", base=2, deleted=True, updated="2026-05-03T00:00:00.000Z")])
    assert r["rejected"]


def test_cannot_share_what_you_do_not_own(make_client):
    ann, bob = make_client("ann"), make_client("bob")
    ann.sync([ent("r1")])
    r = bob.call("put", "/api/grants", json={"grantee": "ann", "kind": "entity", "value": "r1", "access": "read"})
    assert r.status_code == 403


def test_settings_never_shared(make_client):
    ann, bob = make_client("ann"), make_client("bob")
    ann.sync([ent("s1", "settings"), ent("r1")])
    share(ann, "bob", "all")
    assert ids(bob.sync()) == {"r1"}


def test_public_grant(make_client):
    ann, bob = make_client("ann"), make_client("bob")
    ann.sync([ent("r1")])
    share(ann, "*", "entity", "r1")
    assert ids(bob.sync()) == {"r1"}


def test_blobs_follow_entity_visibility(make_client):
    ann, bob = make_client("ann"), make_client("bob")
    import hashlib

    data = b"\x89PNG fake"
    sha = hashlib.sha256(data).hexdigest()
    r = ann.call("put", f"/api/blobs/{sha}", data=data, content_type="image/png")
    assert r.status_code == 200
    ann.sync([ent("n1", "note", text="photo", photo=f"sha256:{sha}")])
    assert bob.call("get", f"/api/blobs/{sha}").status_code == 404
    share(ann, "bob", "entity", "n1")
    got = bob.call("get", f"/api/blobs/{sha}")
    assert got.status_code == 200 and got.data == data
    assert ann.call("put", "/api/blobs/" + "0" * 64, data=b"x", content_type="image/png").status_code == 400


# -- catalog ---------------------------------------------------------------------------------------
def test_catalog_loads_and_bundles_dependencies():
    cat = catalog.load()
    assert cat["entities"]["cat:recipe:miso-soup"]["diet"] == "vegan"
    assert cat["entities"]["cat:recipe:salmon-teriyaki"]["diet"] == "pescatarian"
    assert cat["entities"]["cat:recipe:beef-chili"]["diet"] == "beef"
    vegan = catalog.bundle(cat, ["japanese"], "vegan")
    kinds = {e["type"] for e in vegan}
    assert kinds >= {"recipe", "ingredient", "equipment"}
    recipes = [e for e in vegan if e["type"] == "recipe"]
    assert recipes and all(e["diet"] == "vegan" and "japanese" in e["ethnicity"] for e in recipes)
    # every ingredient a bundled recipe uses is present
    have = {e["id"] for e in vegan}
    assert all(i["ref"] in have for r in recipes for i in r["ingredients"])
    # and every ingredient and piece of equipment, since users' own recipes link to them too
    assert have >= {i for i, e in cat["entities"].items() if e["type"] in ("ingredient", "equipment")}


def test_catalog_api_is_public(app):
    c = app.test_client()
    idx = c.get("/api/catalog").json
    assert idx["counts"]["recipe"] >= 40 and "vegan" in idx["spectrum"]
    b = c.get("/api/catalog/bundle?ethnicity=greek&diet=vegetarian").json
    assert any(e["id"] == "cat:recipe:greek-salad" for e in b["entities"])
    assert not any(e["id"] == "cat:recipe:chicken-souvlaki" for e in b["entities"])


# -- import / queue ------------------------------------------------------------------------------------
LD_PAGE = """<html><head><script type="application/ld+json">
{"@context":"https://schema.org","@type":"Recipe","name":"Test Pancakes","recipeYield":"4 servings",
 "recipeCuisine":"American","totalTime":"PT20M",
 "recipeIngredient":["1 1/2 cups all-purpose flour","2 eggs","1 cup milk, warmed","a pinch of salt"],
 "recipeInstructions":[{"@type":"HowToStep","text":"Mix."},{"@type":"HowToStep","text":"Fry."}]}
</script></head><body>x</body></html>"""


def test_parse_ingredient_lines():
    p = importer.parse_ingredient_line
    assert p("1 1/2 cups all-purpose flour") == {"name": "all-purpose flour", "qty": 1.5, "unit": "cup", "note": ""}
    assert p("2 eggs")["unit"] == "each" and p("2 eggs")["name"] == "eggs"
    assert p("¼ tsp salt")["qty"] == 0.25
    assert p("1 cup milk, warmed")["note"] == "warmed"
    assert p("salt to taste")["qty"] is None


def test_queue_imports_jsonld_without_llm(store, monkeypatch, make_client):
    monkeypatch.setattr(importer, "fetch", lambda url: LD_PAGE)
    ann = make_client("ann")
    qid = ann.call("post", "/api/queue", json={"kind": "url", "url": "https://example.com/p"}).json["id"]
    called = []
    done = jobs.run_pending(store, llm_call=lambda *a, **k: called.append(1))
    assert not called and done[0]["status"] == "done"
    r = ann.sync()
    rec = next(e for e in r["pull"] if e["type"] == "recipe")
    assert rec["name"] == "Test Pancakes" and rec["portions"] == 4 and rec["origin"]["via"] == "json-ld"
    flour = next(i for i in rec["ingredients"] if "flour" in i["name"])
    assert flour["ref"] == "cat:ingredient:flour" and flour["qty"] == 1.5 and flour["unit"] == "cup"
    assert ann.call("get", "/api/queue").json["items"][0]["status"] == "done"


def test_queue_uses_llm_for_text_and_records_failures(store, make_client):
    ann = make_client("ann")
    ann.call("post", "/api/queue", json={"kind": "text", "text": "toast a bread slice"})
    reply = json.dumps({"name": "Toast", "portions": 1, "ingredients": [{"name": "bread", "qty": 1, "unit": "slice"}],
                        "steps": [{"text": "Toast it", "active": 2, "wait": 0}]})
    done = jobs.run_pending(store, llm_call=lambda prompt, model, att=None: "sure!\n" + reply)
    assert done[0]["status"] == "done"
    assert any(e["name"] == "Toast" for e in ann.sync()["pull"])
    ann.call("post", "/api/queue", json={"kind": "text", "text": "garbage"})
    done = jobs.run_pending(store, llm_call=lambda *a, **k: "no json here")
    assert done[0]["status"] == "failed" and "JSON" in store.queue_items()[0]["error"]


def test_queue_validation(make_client):
    ann = make_client("ann")
    assert ann.call("post", "/api/queue", json={"kind": "bogus"}).status_code == 400
    assert ann.call("post", "/api/queue", json={"kind": "url"}).status_code == 400
    assert ann.call("post", "/api/queue", json={"kind": "photo", "sha": "0" * 64}).status_code == 400


# -- PWA serving ----------------------------------------------------------------------------------------
def test_build_id_changes_when_pwa_file_changes(app, pwa_dir):
    c = app.test_client()
    b1 = c.get("/build.json").json
    sw1 = c.get("/sw.js").data.decode()
    assert b1["build"] in sw1 and '"app.js"' in sw1 and '"build.json"' in sw1
    (pwa_dir / "app.js").write_text("console.log(2)")
    b2 = c.get("/build.json").json
    assert b2["build"] != b1["build"] and b2["build"] in c.get("/sw.js").data.decode()
    assert c.get("/").data == b"<html>hi</html>"
    assert c.get("/sw.js").headers["Cache-Control"] == "no-cache"
    assert c.get("/nope.js").status_code == 404


# -- CLI -----------------------------------------------------------------------------------------------------
def run(cfg, *args):
    from click.testing import CliRunner

    cfgfile = cfg.data_dir.parent / "config.toml"
    cfgfile.write_text(f'[paths]\ndata="{cfg.data_dir}"\nstate="{cfg.state_dir}"\n')
    return CliRunner().invoke(cli_main, ["-c", str(cfgfile), "-L", "stdout", *args])


def test_cli_user_queue_export_import(cfg, tmp_path):
    r = run(cfg, "user", "add", "Cleo")
    assert "invite code:" in r.output
    assert run(cfg, "queue", "add", "zed", "url", "http://x").exit_code != 0
    run(cfg, "queue", "add", "cleo", "url", "http://example.invalid/x")
    out = run(cfg, "queue", "show").output
    assert "pending" in out and "auto-processing: off" in out
    assert "auto-processing on" in run(cfg, "queue", "start").output
    assert "auto-processing: on" in run(cfg, "queue", "show").output
    f = tmp_path / "in.json"
    f.write_text(json.dumps([{"type": "recipe", "name": "Imported", "tags": []}]))
    assert "imported 1" in run(cfg, "import", "cleo", str(f)).output
    exp = json.loads(run(cfg, "export", "cleo", "-t", "recipe").output)
    assert [e["name"] for e in exp["entities"]] == ["Imported"]


def test_cli_serve_kill_without_daemon(cfg):
    r = run(cfg, "serve", "-k")
    assert r.exit_code != 0 and "no running" in r.output


def test_folders_merge_per_entry_and_share_with_their_contents(store, make_client):
    ann, bob = make_client("ann"), make_client("bob")
    t0 = "2026-01-01T00:00:00.000Z"
    e1 = {"id": "e1", "kind": "entity", "ref": "r1", "updated": t0}
    ann.sync([ent("r1"), ent("r2"), ent("f-root", "folder", name="Weeknight", entries=[e1], members=["r1"], parent=None),
              ent("f-sub", "folder", name="Soups", parent="f-root", entries=[{"id": "e2", "kind": "entity", "ref": "r2", "updated": t0}], members=["r2"])])
    # two devices add different entries to the same folder: both survive
    ann.sync([ent("f-root", "folder", name="Weeknight", base=1, updated="2026-01-02T00:00:00.000Z", entries=[e1, {"id": "e3", "kind": "search", "name": "quick", "query": "time:<20", "updated": "2026-01-02T00:00:00.000Z"}], members=["r1"])])
    r = ann.sync([ent("f-root", "folder", name="Weeknight", base=1, updated="2026-01-03T00:00:00.000Z", entries=[e1, {"id": "e4", "kind": "constraint", "ref": "c1", "updated": "2026-01-03T00:00:00.000Z"}], members=["r1"])])
    merged = {x["id"] for x in r["conflicts"][0]["entity"]["entries"]}
    assert merged == {"e1", "e3", "e4"}
    # sharing the root folder shares its recipes and its sub-folder with theirs
    share(ann, "bob", "entity", "f-root")
    assert ids(bob.sync()) == {"f-root", "f-sub", "r1", "r2"}


# -- several addresses, reverse proxies ---------------------------------------------------------------------
def test_parse_bind():
    from feed_me.config import parse_bind

    assert parse_bind("10.0.0.2:9000", 8765) == ("10.0.0.2", 9000)
    assert parse_bind("10.0.0.2", 8765) == ("10.0.0.2", 8765)
    assert parse_bind(":9000", 8765) == ("0.0.0.0", 9000)
    assert parse_bind("[::1]:9000", 8765) == ("::1", 9000)
    assert parse_bind("[::1]", 8765) == ("::1", 8765)
    for bad in ("::1", "host:notaport", "host:99999", "[::1]x"):
        with pytest.raises(ValueError):
            parse_bind(bad, 8765)


def test_config_bind_list_and_proxy_keys(tmp_path):
    from feed_me import config

    f = tmp_path / "c.toml"
    f.write_text('[server]\nport = 7000\nbind = ["127.0.0.1", "[::1]:7001"]\nproxy_hops = 1\nbase_path = "feed-me/"\n')
    c = config.load(f)
    assert c.binds == [("127.0.0.1", 7000), ("::1", 7001)]
    assert (c.proxy_hops, c.base_path) == (1, "/feed-me")
    f.write_text('[server]\nbind = "nonsense:x"\n')
    with pytest.raises(ValueError):
        config.load(f)
    assert config.Config().binds == [("127.0.0.1", 8765)]


def test_serve_listens_on_every_bind_address(cfg, tmp_path):
    import socket
    import subprocess
    import sys
    import time
    import urllib.request

    def free():
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]

    p1, p2 = free(), free()
    cfgfile = tmp_path / "serve.toml"
    cfgfile.write_text(f'[paths]\ndata="{cfg.data_dir}"\nstate="{cfg.state_dir}"\n')
    proc = subprocess.Popen([sys.executable, "-c", "from feed_me import main; main()", "-c", str(cfgfile), "serve",
                             "-b", f"127.0.0.1:{p1}", "-b", f"127.0.0.1:{p2}"],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        for port in (p1, p2):
            for _ in range(100):
                try:
                    got = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping"))
                    break
                except OSError:
                    time.sleep(0.1)
            else:
                raise AssertionError(f"nothing answered on {port}")
            assert got["name"] == "feed-me"
    finally:
        proc.terminate()
        out = proc.communicate(timeout=10)[0].decode()
    assert proc.returncode == 0, out


def test_api_allows_cross_origin_calls_with_a_bearer_token(app):
    c = app.test_client()
    r = c.options("/api/sync", headers={"Origin": "http://elsewhere", "Access-Control-Request-Method": "POST",
                                        "Access-Control-Request-Headers": "authorization,content-type",
                                        "Access-Control-Request-Private-Network": "true"})
    assert r.status_code == 200
    assert r.headers["Access-Control-Allow-Origin"] == "*"
    assert "Authorization" in r.headers["Access-Control-Allow-Headers"]
    assert r.headers["Access-Control-Allow-Private-Network"] == "true"
    assert c.get("/api/ping", headers={"Origin": "http://elsewhere"}).headers["Access-Control-Allow-Origin"] == "*"
    # errors too, or the PWA could not read why it was refused
    assert c.post("/api/claim", json={}).headers["Access-Control-Allow-Origin"] == "*"
    assert "Access-Control-Allow-Origin" not in c.get("/").headers


def test_base_path_prefix_is_optional_and_tolerated(cfg, store):
    from feed_me.api import create_app

    cfg.base_path = "/feed-me"
    c = create_app(cfg, store).test_client()
    for path in ("/api/ping", "/feed-me/api/ping"):
        assert c.get(path).json["name"] == "feed-me"
    assert c.get("/feed-me/").data == b"<html>hi</html>"
    assert c.get("/feed-me").data == b"<html>hi</html>"
    assert c.get("/feed-me/app.js").data == b"console.log(1)"
    assert c.get("/feed-me/sw.js").status_code == 200
    assert c.get("/feed-me/build.json").json["build"]
    assert c.get("/feed-me/api/nope").status_code == 404


def test_proxy_headers_give_the_real_client_for_rate_limiting(cfg, store):
    from feed_me.api import create_app

    store.add_user("rita")

    def hammer(app, ip):
        c = app.test_client()
        return [c.post("/api/claim", json={"name": "rita", "code": "x"}, environ_overrides={"REMOTE_ADDR": "10.0.0.1"},
                       headers={"X-Forwarded-For": ip}).status_code for _ in range(9)]

    # not trusted: every request looks like it came from the proxy, so spoofing the header buys nothing
    assert hammer(create_app(cfg, store), "1.1.1.1")[-1] == 429
    cfg.proxy_hops = 1
    app = create_app(cfg, store)
    # trusted: clients are told apart, so one guesser does not lock out the rest
    assert hammer(app, "2.2.2.2")[-1] == 429
    assert app.test_client().post("/api/claim", json={"name": "rita", "code": "x"},
                                  environ_overrides={"REMOTE_ADDR": "10.0.0.1"},
                                  headers={"X-Forwarded-For": "3.3.3.3"}).status_code == 403
