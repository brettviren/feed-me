"""Plain server-rendered views of a library, to show the data structures and what search can do (the PWA is the real interface).

The module only routes and renders: what each page contains is decided in :mod:`feed_me.pages` and :mod:`feed_me.search`.
"""

import json
import threading

from flask import Flask, abort, g, redirect, render_template, request, url_for

from .. import pages
from ..library import Library


def create_app(lib: Library) -> Flask:
    app = Flask(__name__)
    app.jinja_env.filters["tojson_pretty"] = lambda o: json.dumps(o, indent=2, sort_keys=True, ensure_ascii=False)

    # The server answers on several threads but the library has one connection: one request at a time.
    gate = threading.Lock()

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

    @app.get("/")
    def home():
        return render_template("home.html", p=pages.home(lib))

    @app.get("/catalog/<cid>")
    def catalog(cid):
        p = pages.catalog(lib, cid)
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
        return redirect(url_for("item", type_=info["type"], ref=lid, v=vid))

    @app.get("/<any(recipe,menu,dish,meal,ingredient,equipment):type_>/<ref>")
    def item(type_, ref):
        p = pages.item(lib, type_, ref, request.args.get("v"))
        if p is None:
            abort(404)
        return render_template("graph.html" if type_ in pages.GRAPH_TYPES else "kind.html", p=p)

    @app.get("/raw/<any(recipe,menu,dish,meal,ingredient,equipment):type_>/<ref>")
    def raw(type_, ref):
        p = pages.item(lib, type_, ref, request.args.get("v"))
        if p is None or "body" not in p:
            abort(404)
        return app.response_class(json.dumps({"id": p["vid"], "body": p["body"]}, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
                                  mimetype="application/json")

    @app.errorhandler(404)
    def not_found(_e):
        return render_template("notfound.html"), 404

    return app
