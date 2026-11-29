"""Plain server-rendered views of a library, to show the data structures and what search and editing can do (the PWA is the real interface).

The module only routes and renders: what each page contains is decided in :mod:`feed_me.pages` and :mod:`feed_me.editpages`, and
every change goes through :mod:`feed_me.edit`.  A change is a POST that redirects to the page it changed (a message says what
happened or why not), so there is no script and no state in the page.
"""

import json
import os
import threading

from flask import Flask, Response, abort, flash, g, redirect, render_template, request, url_for

from .. import edit, editpages, pages, pwa
from ..draft import DraftError
from ..library import Library, LibraryError
from ..store import StoreError
from . import guard

# What the PWA shell may do: its own scripts, styles and images, and talk to this server.  No inline script or style, no other origin.
PWA_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; connect-src 'self'; "
    "manifest-src 'self'; worker-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
ITEM_TYPES = "recipe,menu,dish,meal,ingredient,equipment"
MINE_TYPES = "menu,dish,meal"


def create_app(lib: Library, hosts: set[str] | None = None) -> Flask:
    """The views of one library.  ``hosts`` are the ``Host`` values served (default: any loopback name); see :mod:`guard`."""
    app = Flask(__name__)
    app.secret_key = os.urandom(16)  # only signs the one-request messages
    app.jinja_env.filters["tojson_pretty"] = lambda o: json.dumps(o, indent=2, sort_keys=True, ensure_ascii=False)

    # The server answers on several threads but the library has one connection: one request at a time.
    gate = threading.Lock()

    @app.before_request
    def guarded():
        why = guard.refusal(request.method, request.headers, hosts)
        if why:
            abort(403, why)

    @app.before_request
    def enter():
        gate.acquire()
        g.gated = True

    @app.teardown_request
    def leave(_exc):
        if g.pop("gated", False):
            gate.release()

    @app.context_processor
    def common():
        return {"viewer": pages.handle_of(lib, lib.uid), "q": request.args.get("q", "")}

    def lineage(type_: str, ref: str) -> str:
        lid = pages.resolve_ref(lib, type_, ref)
        if lid is None:
            abort(404)
        return lid

    def go(type_: str, lid: str, **args):
        return redirect(url_for("item", type_=type_, ref=lid, **args))

    def attempt(fn, *args, ok: str | None = None, **kw) -> bool:
        """Make a change; say what happened.  A refused change is a message, not an error page."""
        try:
            fn(*args, **kw)
        except (LibraryError, DraftError, StoreError) as e:
            flash(str(e), "error")
            return False
        if ok:
            flash(ok)
        return True

    # ---- browsing ---------------------------------------------------------------------------------------------------------

    @app.get("/")
    def home():
        return render_template("home.html", p=pages.home(lib))

    @app.get("/catalog/<cref>")
    @app.get("/catalog/<cref>/<path:folders>")
    def catalog(cref, folders=""):
        p = pages.catalog(lib, cref, [f for f in folders.split("/") if f])
        if p is None:
            abort(404)
        return render_template("catalog.html", p=p)

    @app.get("/search")
    def search():
        return render_template("search.html", p=pages.search_page(lib, request.args))

    @app.get("/version/<vid>")
    def version(vid):
        lid = lib.store.lineage_of(vid)
        info = lid and lib.store.lineage(lid)
        if not info:
            abort(404)
        return go(info["type"], lid, v=vid)

    @app.get(f"/<any({ITEM_TYPES}):type_>/<ref>")
    def item(type_, ref):
        p = pages.item(lib, type_, ref, request.args.get("v"), find=request.args.get("find", ""))
        if p is None:
            abort(404)
        return render_template("graph.html" if type_ in pages.GRAPH_TYPES else "kind.html", p=p)

    @app.get(f"/raw/<any({ITEM_TYPES}):type_>/<ref>")
    def raw(type_, ref):
        p = pages.item(lib, type_, ref, request.args.get("v"))
        if p is None or "body" not in p:
            abort(404)
        return app.response_class(json.dumps({"id": p["vid"], "body": p["body"]}, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
                                  mimetype="application/json")

    @app.get("/tags")
    def tags():
        return render_template("tags.html", tags=editpages.all_tags(lib))

    @app.get("/tag/<word>")
    def tag(word):
        return render_template("tag.html", p=editpages.tag_page(lib, word))

    # ---- catalogs and folders -----------------------------------------------------------------------------------------------

    @app.post("/catalog/new")
    def catalog_new():
        try:
            rec = edit.new_catalog(lib, request.form.get("name", ""))
        except LibraryError as e:
            flash(str(e), "error")
            return redirect(url_for("home"))
        return redirect(url_for("catalog", cref=lib.catalog_slug(rec)))

    def back_to_catalog(cref: str, path: str = ""):
        return redirect(url_for("catalog", cref=cref, folders=path) if path else url_for("catalog", cref=cref))

    @app.post("/catalog/<cref>/folder")
    def folder_new(cref):
        attempt(edit.new_folder, lib, cref, request.form.get("name", ""), request.form.get("parent") or None, ok="Folder made.")
        return back_to_catalog(cref, request.form.get("here", ""))

    @app.post("/catalog/<cref>/rename")
    def rename(cref):
        rec = lib.catalog_by_ref(cref) or abort(404)
        eid, name = request.form.get("eid"), request.form.get("name", "").strip()
        if not name:
            flash("A name is needed.", "error")
        elif eid:
            attempt(lib.rename_folder, eid, name, catalog=rec["name"], ok="Renamed.  The link stays as it was.")
        else:
            attempt(lib.rename_catalog, cref, name, ok="Renamed.  The link stays as it was.")
        return back_to_catalog(lib.catalog_slug(lib.catalog_by_ref(cref)), request.form.get("here", ""))

    @app.post("/catalog/<cref>/remove/<eid>")
    def unfile(cref, eid):
        attempt(edit.unfile, lib, eid, cref, ok="Removed from the catalog (the recipe or menu itself is untouched).")
        return back_to_catalog(cref, request.form.get("here", ""))

    # ---- menus ------------------------------------------------------------------------------------------------------------

    @app.get("/menus/new")
    def menu_new():
        return render_template("new_menu.html", p=editpages.new_menu_page(lib, request.args))

    @app.post("/menus/new")
    def menu_create():
        f = request.form
        cat, folder = editpages.split_place(f.get("where", ""))
        recipes = [(r, f.get("scale") or None) for r in f.getlist("recipe")]
        try:
            lid = edit.create_menu(lib, f.get("name", ""), recipes, serve_minutes=_minutes(f.get("serve", "5")),
                                   description=f.get("description"), catalog=cat, folder=folder)
        except LibraryError as e:
            flash(str(e), "error")
            return redirect(url_for("menu_new", **{k: v for k, v in f.items() if k in ("name", "description", "find", "serve")}))
        flash("Menu started.  It is a working copy until you finalize it.")
        return go("menu", lid)

    @app.post("/menu/<ref>/member/add")
    def member_add(ref):
        lid = lineage("menu", ref)
        recipe = request.form.get("recipe")
        if not recipe:
            flash("Pick a recipe to add.", "error")
        else:
            attempt(edit.add_member, lib, lid, recipe, request.form.get("scale"), ok="Recipe added.  Give a step the foods it makes to serve them.")
        return go("menu", lid)

    @app.post("/menu/<ref>/member/<mkey>/scale")
    def member_scale(ref, mkey):
        lid = lineage("menu", ref)
        attempt(edit.set_member_scale, lib, lid, mkey, request.form.get("scale", ""), ok="Scale set.")
        return go("menu", lid)

    @app.post("/menu/<ref>/member/<mkey>/remove")
    def member_remove(ref, mkey):
        lid = lineage("menu", ref)
        attempt(edit.remove_member, lib, lid, mkey, ok="Recipe removed.")
        return go("menu", lid)

    @app.post("/menu/<ref>/step/add")
    def step_add(ref):
        lid, f = lineage("menu", ref), request.form
        attempt(edit.add_step, lib, lid, f.get("name", ""), f.get("duration", ""), active=f.get("active"), text=f.get("text"),
                consumes=f.getlist("consumes"), makes=f.get("makes"), makes_qty=f.get("makes_qty"), ok="Step added.")
        return go("menu", lid)

    @app.post("/menu/<ref>/step/<pkey>/update")
    def step_update(ref, pkey):
        lid, f = lineage("menu", ref), request.form
        if attempt(edit.update_step, lib, lid, pkey, name=f.get("name"), duration=f.get("duration"), active=f.get("active"),
                   text=f.get("text"), consumes=f.getlist("consumes"), ok="Step changed."):
            for out in f.getlist("food"):
                attempt(edit.update_food, lib, lid, out, name=f.get(f"food_name_{out}"), qty=f.get(f"food_qty_{out}"))
        return go("menu", lid)

    @app.post("/menu/<ref>/step/<pkey>/remove")
    def step_remove(ref, pkey):
        lid = lineage("menu", ref)
        attempt(edit.remove_step, lib, lid, pkey, ok="Step removed.")
        return go("menu", lid)

    # ---- dishes and meals ---------------------------------------------------------------------------------------------------

    @app.get("/<any(recipe,menu):type_>/<ref>/cook")
    def cook_form(type_, ref):
        p = editpages.cook_page(lib, type_, ref, pages.resolve_ref)
        if p is None:
            abort(404)
        return render_template("cook.html", p=p)

    @app.post("/<any(recipe,menu):type_>/<ref>/cook")
    def cook(type_, ref):
        lid, f = lineage(type_, ref), request.form
        cat, folder = editpages.split_place(f.get("where", ""))
        try:
            dish = edit.cook(lib, lid, name=f.get("name") or None, catalog=cat, folder=folder, **_record(f))
        except LibraryError as e:
            flash(str(e), "error")
            return redirect(url_for("cook_form", type_=type_, ref=ref))
        flash("Recorded.  It is a working copy until you finalize it.")
        return go("dish" if type_ == "recipe" else "meal", dish)

    @app.post("/<any(dish,meal):type_>/<ref>/record")
    def record(type_, ref):
        lid = lineage(type_, ref)
        attempt(edit.set_record, lib, lid, **_record(request.form), ok="Saved.")
        return go(type_, lid)

    # ---- changes to any menu, dish or meal ------------------------------------------------------------------------------------

    @app.post(f"/<any({MINE_TYPES}):type_>/<ref>/fields")
    def fields(type_, ref):
        lid, f = lineage(type_, ref), request.form
        allowed = edit.FIELDS[type_]
        attempt(edit.set_fields, lib, lid, **{k: f[k] for k in allowed if k in f}, ok="Saved.")
        return go(type_, lid)

    @app.post(f"/<any({MINE_TYPES}):type_>/<ref>/publish")
    def publish(type_, ref):
        lid = lineage(type_, ref)
        try:
            edit.publish(lib, lid)
        except LibraryError as e:
            flash(f"Not finalized: {e}", "error")
        else:
            flash("Finalized: this version can no longer change; a later edit makes a new version.")
        return go(type_, lid)

    @app.post(f"/<any({MINE_TYPES}):type_>/<ref>/revert")
    def revert(type_, ref):
        lid = lineage(type_, ref)
        attempt(edit.revert, lib, lid, ok="Changes thrown away.")
        return go(type_, lid) if lib.store.lineage(lid) else redirect(url_for("home"))

    @app.post(f"/<any({MINE_TYPES}):type_>/<ref>/delete")
    def delete(type_, ref):
        lid = lineage(type_, ref)
        try:
            what = edit.delete_item(lib, lid)
        except LibraryError as e:
            flash(str(e), "error")
            return go(type_, lid)
        flash("Deleted." if what == "discarded" else "Taken out of every catalog.  Its finalized versions stay (others may have used them).")
        return redirect(url_for("home"))

    # ---- filing, for anything of mine -----------------------------------------------------------------------------------------

    @app.post(f"/<any({ITEM_TYPES}):type_>/<ref>/file")
    def file_item(type_, ref):
        lid = lineage(type_, ref)
        cat, folder = editpages.split_place(request.form.get("where", ""))
        attempt(edit.file_in, lib, lid, cat, folder, ok="Filed.")
        return go(type_, lid)

    @app.post(f"/<any({ITEM_TYPES}):type_>/<ref>/unfile/<eid>")
    def unfile_item(type_, ref, eid):
        lid = lineage(type_, ref)
        entry = next((e for e in lib.entries(lid) if e["eid"] == eid), None)
        if entry is None:
            abort(404)
        attempt(edit.unfile, lib, eid, lib.catalog_slug(lib.catalog(entry["catalog"])), ok="Taken out of that catalog.")
        return go(type_, lid)

    # ---- external attributes -----------------------------------------------------------------------------------------------------

    @app.post(f"/<any({ITEM_TYPES}):type_>/<ref>/attr")
    def attr_add(type_, ref):
        lid, f = lineage(type_, ref), request.form
        try:
            scope, _, pkey = f.get("about", "item").partition(":")
            tgt = edit.target(lib, lid, scope=scope, vid=f.get("vid") or None, pkey=pkey or None)
            edit.add_attribute(lib, f.get("kind", ""), [tgt], word=f.get("word"), dim=f.get("dim"), score=f.get("score"), text=f.get("text"),
                               url=f.get("url"), title=f.get("title"), link_kind=f.get("link_kind"))
        except (LibraryError, StoreError) as e:
            flash(str(e), "error")
        else:
            flash("Added.  Only you see this; it never changes the recipe itself.")
        return go(type_, lid, v=f.get("v") or None)

    @app.post("/attr/<attr_id>/update")
    def attr_update(attr_id):
        f = request.form
        attempt(edit.update_attribute, lib, attr_id, text=f.get("text"), score=f.get("score"), url=f.get("url"), title=f.get("title"), ok="Saved.")
        return redirect(f.get("next") or url_for("home"))

    @app.post("/attr/<attr_id>/remove")
    def attr_remove(attr_id):
        attempt(edit.remove_attribute, lib, attr_id, ok="Removed.")
        return redirect(request.form.get("next") or url_for("home"))

    @app.post("/tag/<word>/isa")
    def tag_isa(word):
        attempt(edit.add_attribute, lib, "tag_rel", [], tag=word, isa=request.form.get("isa"), ok="Noted.")
        return redirect(url_for("tag", word=word))

    # ---- the PWA shell (docs/design/pwa.md 15.3): static files, with the worker and the build constants rendered ------------

    shell = pwa.Shell()

    @app.get("/app/")
    @app.get("/app/<path:name>")
    def pwa_file(name=""):
        got = shell.read(name)
        if got is None:
            abort(404)
        body, ctype = got
        return Response(
            body,
            content_type=ctype,
            headers={"Cache-Control": "no-cache", "Content-Security-Policy": PWA_CSP, "X-Content-Type-Options": "nosniff"},
        )

    @app.errorhandler(404)
    def not_found(_e):
        return render_template("notfound.html"), 404

    return app


def _minutes(text: str) -> int | None:
    text = (text or "").strip()
    return int(text) if text.isdigit() else None


def _record(f) -> dict:
    """The fields of a dish or meal form (see :func:`feed_me.edit.set_record`)."""
    names = ("began", "duration", "cooks", "scale", "notes", "accuracy", "difficulty", "product_name", "product_qty", "product_notes", "enjoyment")
    return {k: f[k] for k in names if k in f}
