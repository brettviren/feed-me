"""Browser tests: drive the real PWA in headless Chromium against a live feed-me server."""
import os
import shutil
import threading
from pathlib import Path

import pytest

playwright = pytest.importorskip("playwright.sync_api")
CHROMIUM = os.environ.get("FEEDME_CHROMIUM") or shutil.which("chromium") or shutil.which("chromium-browser") or shutil.which("google-chrome")
pytestmark = pytest.mark.skipif(not CHROMIUM, reason="no chromium available")

from werkzeug.serving import make_server  # noqa: E402

from feed_me import config, pwa  # noqa: E402
from feed_me.api import create_app  # noqa: E402
from feed_me.store import Store  # noqa: E402


@pytest.fixture
def server(tmp_path):
    pwa_copy = tmp_path / "pwa"
    shutil.copytree(pwa.PACKAGED, pwa_copy)
    cfg = config.Config()
    cfg.data_dir, cfg.state_dir, cfg.pwa_dir = tmp_path / "data", tmp_path / "state", pwa_copy
    store = Store(cfg.db_path)
    app = create_app(cfg, store)
    srv = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield type("S", (), {"url": f"http://127.0.0.1:{srv.server_port}/", "store": store, "pwa": pwa_copy, "cfg": cfg})
    srv.shutdown()


@pytest.fixture
def browser():
    with playwright.sync_playwright() as p:
        b = p.chromium.launch(executable_path=CHROMIUM, args=["--no-sandbox"])
        yield b
        b.close()


@pytest.fixture
def page(browser):
    ctx = browser.new_context(viewport={"width": 480, "height": 900})
    pg = ctx.new_page()
    pg.errors = []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    pg.on("console", lambda m: pg.errors.append(m.text) if m.type == "error" else None)
    yield pg
    assert not pg.errors, pg.errors
    ctx.close()


def load_catalog(page, server):
    page.goto(server.url)
    page.click("text=Load all starter recipes")
    page.wait_for_selector("text=Loaded 47 recipes")


def test_version_stamp_and_catalog_load(page, server):
    page.goto(server.url)
    page.wait_for_selector("#home-version")
    text = page.inner_text("#home-version")
    assert "v0.1.0" in text and "build" in text and "built" in text
    load_catalog(page, server)
    page.goto(server.url + "#/recipes")
    page.wait_for_selector(".recipe-card")
    assert page.locator(".recipe-card").count() == 47


def test_search_and_portions(page, server):
    load_catalog(page, server)
    page.goto(server.url + "#/recipes")
    page.fill("input[type=search]", "chickpea diet:vegan")
    page.wait_for_function("document.querySelectorAll('.recipe-card').length < 47")
    names = page.locator(".recipe-card h3").all_inner_texts()
    assert any("Chana" in n for n in names) and not any("tikka" in n for n in names)
    page.goto(server.url + "#/recipe/cat:recipe:chana-masala")
    page.wait_for_selector("text=Ingredients")
    before = page.inner_text(".ing-list li:first-child .q")
    page.click("button[aria-label='more portions']")
    page.click("button[aria-label='more portions']")
    after = page.inner_text(".ing-list li:first-child .q")
    assert before != after  # 2 cans -> 3 cans at 6 portions


def test_shopping_list_from_meal_and_checkoff(page, server):
    load_catalog(page, server)
    page.goto(server.url + "#/set/cat:meal:fusion-thanksgiving")
    page.click("text=🛒 Shopping list")
    page.wait_for_selector(".aisle")
    aisles = page.locator(".aisle span:first-child").all_text_contents()
    assert aisles.index("Produce") < aisles.index("Dairy & eggs") < aisles.index("Spices & seasonings")
    assert "Equipment" in aisles
    first = page.locator(".check-list input[type=checkbox]").first
    first.check()
    page.wait_for_selector("text=1 of")
    assert "1 of" in page.inner_text(".card .meta")
    # the check state survives a reload (stored locally)
    page.reload()
    page.wait_for_selector(".aisle")
    assert page.locator(".check-list input[type=checkbox]:checked").count() == 1


def test_timeline_for_thanksgiving_and_checkoff(page, server):
    load_catalog(page, server)
    page.goto(server.url + "#/set/cat:meal:fusion-thanksgiving")
    page.click("text=⏱ Prep timeline")
    page.wait_for_selector("dialog")
    page.select_option("dialog select", "finish")
    page.fill("dialog input[type=datetime-local]", "2030-11-28T17:00")
    page.click("dialog >> text=Create timeline")
    page.wait_for_selector(".task")
    assert page.locator(".task").count() > 20
    assert page.locator(".timeline-day").count() >= 2  # pre-prep day(s) and cooking day
    page.locator(".task input[type=checkbox]").first.check()
    page.wait_for_selector(".task.done")
    # re-time to finish by 17:00 on a future day
    page.click("text=Re-time…")
    page.select_option("dialog select", "finish")
    page.fill("dialog input[type=datetime-local]", "2030-11-28T18:30")
    page.click("dialog >> text=Rebuild")
    page.wait_for_selector(".hero .meta:has-text('18:30')")


def test_finder_thanksgiving_template(page, server):
    load_catalog(page, server)
    page.goto(server.url + "#/find")
    page.click("text=Thanksgiving for two >> xpath=../.. >> text=Open")
    page.click("text=Find ideas")
    page.wait_for_selector("text=Idea 1")
    first = page.locator(".card:has-text('Idea 1') li")
    assert first.count() == 8  # 2 snacks, 1 main, 3 sides, 2 desserts (leftovers welcome)
    page.click(".card:has-text('Idea 1') >> text=Make this a meal")
    page.wait_for_selector("text=What’s in it")


def test_recipe_create_edit_and_fork(page, server):
    page.goto(server.url)
    page.goto(server.url + "#/recipe/new")
    page.fill("input[required]", "Toast")
    page.fill("textarea[aria-label='step text']", "Toast the bread.")
    page.fill("input[aria-label='ingredient name']", "bread")
    page.click("button:has-text('Save recipe')")
    page.wait_for_selector("h1:has-text('Toast')")
    page.click("text=Copy")
    page.wait_for_selector("h1:has-text('Toast (copy)')")


def test_link_account_and_sync_between_two_devices(browser, server):
    server.store.add_user("bv")
    code = server.store.make_invite("bv")
    errs = []
    a = browser.new_context().new_page()
    a.on("pageerror", lambda e: errs.append(str(e)))
    a.goto(server.url + "#/recipe/new")
    a.fill("input[required]", "Offline recipe")
    a.fill("textarea[aria-label='step text']", "Eat.")
    a.click("button:has-text('Save recipe')")
    a.wait_for_selector("h1:has-text('Offline recipe')")
    a.goto(server.url + "#/settings")
    a.fill("input[placeholder=username]", "bv")
    a.fill("input[placeholder^='invite code']", code)
    a.click("button:has-text('Link this device')")
    a.wait_for_selector("text=Linked to")
    a.wait_for_selector("#syncdot:has-text('synced')")
    assert [e["name"] for e in server.store.entities_of("bv")] == ["Offline recipe"]
    # a second device of the same user receives it
    code2 = server.store.make_invite("bv")
    b = browser.new_context().new_page()
    b.on("pageerror", lambda e: errs.append(str(e)))
    b.goto(server.url + "#/settings")
    b.fill("input[placeholder=username]", "bv")
    b.fill("input[placeholder^='invite code']", code2)
    b.click("button:has-text('Link this device')")
    b.wait_for_selector("text=Linked to")
    b.goto(server.url + "#/recipes")
    b.wait_for_selector("h3:has-text('Offline recipe')")
    assert not errs, errs


def test_explicit_update_flow(page, server):
    page.goto(server.url)
    page.wait_for_selector("#home-version")
    page.wait_for_function("navigator.serviceWorker.controller !== null", timeout=15000)
    old = page.inner_text("#home-version")
    # edit the PWA while the server is running
    css = server.pwa / "css" / "app.css"
    css.write_text(css.read_text() + "\n/* changed */\n")
    page.click("text=Check for updates")
    page.wait_for_selector(".banner:has-text('new version')", timeout=15000)
    page.click(".banner >> text=Update now")
    page.wait_for_function("document.getElementById('home-version') && document.getElementById('home-version').innerText !== %r" % old, timeout=15000)
    assert page.inner_text("#home-version") != old


def test_works_offline_after_first_load(browser, server):
    ctx = browser.new_context()
    page = ctx.new_page()
    page.goto(server.url)
    page.wait_for_function("navigator.serviceWorker.controller !== null", timeout=15000)
    ctx.set_offline(True)
    page.goto(server.url + "#/recipes")
    page.wait_for_selector("h1:has-text('Recipes')")
    page.click("text=New recipe")
    page.wait_for_selector("h1:has-text('New recipe')")
    ctx.close()


def link_device(browser, server, name, errs):
    server.store.add_user(name)
    pg = browser.new_context().new_page()
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(server.url + "#/settings")
    pg.fill("input[placeholder=username]", name)
    pg.fill("input[placeholder^='invite code']", server.store.make_invite(name))
    pg.click("button:has-text('Link this device')")
    pg.wait_for_selector("text=Linked to")
    return pg


def test_sharing_between_two_users_and_notices(browser, server):
    errs = []
    ann = link_device(browser, server, "ann", errs)
    bob = link_device(browser, server, "bob", errs)
    ann.goto(server.url + "#/recipe/new")
    ann.fill("input[required]", "Ann's soup")
    ann.fill("textarea[aria-label='step text']", "Simmer.")
    ann.click("button:has-text('Save recipe')")
    ann.wait_for_selector("h1:has-text('Ann')")
    ann.wait_for_selector("#syncdot:has-text('synced')")
    rid = ann.url.rsplit("/", 1)[1]
    # nothing is shared yet
    bob.goto(server.url + "#/recipes")
    # ann shares the recipe, with edit rights, through the sharing page
    ann.goto(server.url + f"#/share?entity={rid}")
    ann.wait_for_selector("text=Share something")
    ann.fill("input[placeholder='their feed-me username']", "bob")
    ann.select_option("label:has-text('Access') select", "write")
    ann.click("button:has-text('Share')")
    ann.wait_for_selector("text=bob can edit")
    # bob syncs and sees it as shared
    bob.evaluate("feedme.sync.syncNow()")
    bob.goto(server.url + "#/recipes")
    bob.wait_for_selector("h3:has-text(\"Ann's soup\")")
    assert "shared by ann" in bob.inner_text(".recipe-card:has-text(\"Ann's soup\")")
    # bob edits it; ann gets a notice
    bob.goto(server.url + f"#/recipe/{rid}/edit")
    bob.fill("input[required]", "Ann's soup, saltier")
    bob.click("button:has-text('Save recipe')")
    bob.wait_for_selector("h1:has-text('saltier')")
    bob.evaluate("feedme.sync.syncNow()")
    ann.evaluate("feedme.sync.syncNow()")
    ann.wait_for_selector(".banner:has-text('to shared items')")
    ann.goto(server.url + "#/share")
    ann.wait_for_selector("text=bob edited")
    ann.click("text=Mark all as read")
    ann.wait_for_selector("text=Changes by others", state="detached")
    assert not errs, errs


def test_icons_photo_cover_and_ingredient_page(page, server, tmp_path):
    load_catalog(page, server)
    page.goto(server.url + "#/recipes")
    page.wait_for_selector(".recipe-card .ico svg")
    assert page.locator(".recipe-card .ico svg").count() >= 40
    page.goto(server.url + "#/recipe/cat:recipe:miso-soup")
    page.wait_for_selector(".ing-list .ico svg")
    assert page.locator(".hero .ico svg").count() == 1
    # a user photo replaces the drawing, and can be removed again
    import base64
    png = tmp_path / "p.png"
    png.write_bytes(base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="))
    page.set_input_files(".hero input[type=file]", str(png))
    page.wait_for_selector(".hero .ico img")
    assert page.locator(".hero .ico svg").count() == 0
    page.click("text=Use the drawing")
    page.wait_for_selector(".hero .ico svg")
    # ingredient page from the ingredient list
    page.click(".ing-list >> text=Firm tofu")
    page.wait_for_selector("h1:has-text('Firm tofu')")
    assert "Recipes using it" in page.inner_text("main")
    # meals are drawn from their recipes
    page.goto(server.url + "#/sets")
    page.wait_for_selector(".recipe-card .ico svg")


def test_directive_ui_queues_a_request_and_shows_the_result(browser, server):
    errs = []
    pg = link_device(browser, server, "dee", errs)
    pg.goto(server.url + "#/import")
    pg.wait_for_selector("text=Ask feed-me")
    pg.click(".chip:has-text('Greek mezze')")
    pg.click("button:has-text('Queue request')")
    pg.wait_for_selector("text=directive")
    items = server.store.queue_items(user="dee")
    assert items[0]["kind"] == "directive" and "Greek mezze" in items[0]["payload"]["text"]
    from feed_me import jobs

    def runner(prompt, tools, model, system, max_calls):
        by = {t.__name__: t for t in tools}
        import json
        ids = [r["id"] for r in json.loads(by["find_recipes"](cuisine="greek", diet="vegetarian"))][:3]
        by["create_meal"]("Mezze for six", ids)
        return "Created a mezze meal."

    jobs.run_pending(server.store, cfg=server.cfg, agent_runner=runner)
    pg.click("button:has-text('Refresh')")
    pg.wait_for_selector("text=Created a mezze meal.")
    pg.evaluate("feedme.sync.syncNow()")
    pg.wait_for_selector("a.chip:has-text('Mezze for six')")
    pg.click("a.chip:has-text('Mezze for six')")
    pg.wait_for_selector("h1:has-text('Mezze for six')")
    assert not errs, errs


def test_my_food_tree_folders_items_searches_and_move(page, server):
    load_catalog(page, server)
    page.goto(server.url + "#/myfood")
    page.wait_for_selector("text=not organised yet")
    # the sidebar has the new tabs
    assert page.locator(".tabs a:has-text('My food')").count() == 1 and page.locator(".tabs a:has-text('Tags')").count() == 1
    page.click("button:has-text('+ New folder')")
    page.fill("dialog input", "Weeknight")
    page.click("dialog >> text=OK")
    page.wait_for_selector(".tree-name.folder:has-text('Weeknight')")
    # file a recipe from its own page with the My food button (making a sub-folder on the way)
    page.goto(server.url + "#/recipe/cat:recipe:chana-masala")
    page.click("button:has-text('☆ My food')")
    page.select_option("dialog select", index=0)
    page.click("dialog >> text=Choose")
    page.wait_for_selector("button:has-text('★ In My food')")
    # a saved search from the recipe list
    page.goto(server.url + "#/recipes")
    page.fill("input[type=search]", "diet:vegan time:<30")
    page.click("button:has-text('Save this search to My food')")
    page.fill("dialog input", "Quick vegan")
    page.click("dialog >> text=OK")
    page.select_option("dialog select", index=0)
    page.click("dialog >> text=Choose")
    page.goto(server.url + "#/myfood")
    page.click("button[aria-label='expand Weeknight']")
    page.wait_for_selector(".tree-leaf:has-text('Chana masala')")
    page.wait_for_selector(".tree-leaf:has-text('Quick vegan')")
    # a sub-folder via the folder menu, then move the recipe into it
    page.click("button[aria-label='options for folder Weeknight']")
    page.click("dialog >> text=New sub-folder")
    page.fill("dialog input", "Curries")
    page.click("dialog >> text=OK")
    page.wait_for_selector(".tree-name.folder:has-text('Curries')")
    page.click(".tree-leaf:has-text('Chana masala') button[aria-label^='options']")
    page.click("dialog >> text=Move to…")
    page.select_option("dialog select", label="↳ Curries")
    page.click("dialog >> text=Choose")
    page.click("button[aria-label='expand Curries']")
    page.wait_for_selector(".tree-children .tree-children .tree-leaf:has-text('Chana masala')")
    # opening leaves navigates: the search runs on the recipe list, the recipe opens its page
    page.click(".tree-leaf:has-text('Quick vegan') .tree-name")
    page.wait_for_selector("input[type=search]")
    assert page.input_value("input[type=search]") == "diet:vegan time:<30"
    assert page.locator(".recipe-card").count() < 47


def test_tags_cloud_navigation_and_links(page, server):
    load_catalog(page, server)
    page.goto(server.url + "#/recipe/cat:recipe:chana-masala")
    page.wait_for_selector(".hero")
    # my own copy gets tags (catalog recipes are read-only)
    page.click("button:text-is('Copy')")
    page.wait_for_selector("h1:has-text('copy')")
    for rid, tags in (("cat:recipe:aloo-gobi", ["curry", "weeknight"]), ("cat:recipe:dal-tadka", ["curry"])):
        page.goto(server.url + f"#/recipe/{rid}")
        page.click("button:text-is('Copy')")
        page.wait_for_selector("h1:has-text('copy')")
        for t in tags:
            page.fill(".tag-input", t)
            page.press(".tag-input", "Enter")
            page.wait_for_selector(f".tag:has-text('{t}')")
    page.goto(server.url + "#/recipes")
    # tag the first copy too so 'curry' is used 3 times and 'weeknight' once
    page.goto(server.url + "#/tags")
    page.wait_for_selector(".tag-cloud .cloud-tag")
    sizes = page.evaluate("Object.fromEntries([...document.querySelectorAll('.cloud-tag')].map(a => [a.textContent, parseFloat(a.style.fontSize)]))")
    assert sizes["#curry"] > sizes["#weeknight"]
    page.click(".cloud-tag:has-text('#curry')")
    page.wait_for_selector("h1:has-text('#curry')")
    assert page.locator("ul.plain li").count() >= 2
    assert page.locator("a.cloud-tag:has-text('#weeknight')").count() == 1  # hop sideways to a related tag
    page.click("a.cloud-tag:has-text('#weeknight')")
    page.wait_for_selector("h1:has-text('#weeknight')")
    # tags on an entity page are links into the tag page
    page.click("li:has-text('Aloo gobi') a")
    page.wait_for_selector(".tags .tag a")
    page.click(".tags .tag a:has-text('curry')")
    page.wait_for_selector("h1:has-text('#curry')")
    # hierarchy view and filter
    page.goto(server.url + "#/tags")
    page.click(".chip:has-text('Hierarchy')")
    page.wait_for_selector("ul.tag-outline")
    page.click(".chip:has-text('Cloud')")
    page.fill("input[type=search]", "week")
    assert page.locator(".cloud-tag").count() == 1


def test_share_button_defaults_to_the_entity_and_offers_friends(browser, server):
    errs = []
    ann = link_device(browser, server, "ann", errs)
    link_device(browser, server, "bob", errs)
    link_device(browser, server, "cy", errs)
    ann.goto(server.url + "#/recipe/new")
    ann.fill("input[required]", "Shareable stew")
    ann.fill("textarea[aria-label='step text']", "Stew.")
    ann.click("button:has-text('Save recipe')")
    ann.wait_for_selector("h1:has-text('Shareable stew')")
    ann.click("button:has-text('Share…')")
    ann.wait_for_selector("text=Share something")
    # the recipe is the default subject
    assert "Shareable stew" in ann.inner_text(".card[style*='accent-soft']")
    assert "Just “Shareable stew”" in ann.locator("label:has-text('What') select option:checked").inner_text()
    # no friends yet: type a name, it is validated and remembered as a chip
    ann.fill("input[aria-label='friend’s username']", "nobody")
    ann.press("input[aria-label='friend’s username']", "Enter")
    ann.wait_for_selector("text=No feed-me user named")
    ann.fill("input[aria-label='friend’s username']", "")
    ann.fill("input[aria-label='friend’s username']", "bob")
    ann.press("input[aria-label='friend’s username']", "Enter")
    ann.fill("input[aria-label='friend’s username']", "cy")
    ann.press("input[aria-label='friend’s username']", "Enter")
    ann.wait_for_selector(".friend-chips .chip:has-text('cy')")
    assert ann.locator(".friend-chips .chip.on").count() == 2
    # deselect cy, share with bob only
    ann.click(".friend-chips .chip:has-text('cy')")
    ann.click("button:has-text('Share')")
    ann.wait_for_selector("text=bob can view")
    assert not ann.locator("text=cy can view").count()
    # friends are remembered next time, with completion data
    ann.goto(server.url + "#/share")
    ann.wait_for_selector(".friend-chips .chip:has-text('bob')")
    assert ann.locator(".friend-chips .chip:has-text('cy')").count() == 1
    assert set(ann.eval_on_selector_all("#known-users option", "els => els.map(e => e.value)")) == {"bob", "cy"}
    assert not errs, errs
