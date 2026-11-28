"""Flask application: the JSON API and the PWA itself."""

import functools
import hashlib
import logging
import time

from flask import Flask, Response, g, jsonify, request, send_from_directory

from . import acl, catalog, pwa, sync
from .config import Config
from .store import NAME_RE, Store, StoreError, now_iso

log = logging.getLogger("feed_me.http")

MAX_BLOB = 12 * 1024 * 1024
BLOB_MIMES = ("image/", "application/pdf")
QUEUE_KINDS = {"url", "text", "photo", "describe", "directive"}
MAX_PENDING = 25


class ApiError(Exception):
    def __init__(self, msg: str, status: int = 400):
        super().__init__(msg)
        self.msg, self.status = msg, status


class RateLimit:
    """Tiny in-memory failure counter for invite-code guessing."""

    def __init__(self, limit=8, window=900):
        self.limit, self.window, self.hits = limit, window, {}

    def check(self, key):
        now = time.time()
        hits = [t for t in self.hits.get(key, []) if now - t < self.window]
        self.hits[key] = hits
        if len(hits) >= self.limit:
            raise ApiError("too many attempts, try later", 429)

    def fail(self, key):
        self.hits.setdefault(key, []).append(time.time())


class BasePath:
    """Serve under a URL prefix that the front-end proxy did not strip (ProxyPass /feed-me/ http://host:port/feed-me/).

    Paths without the prefix still work, so the same server can also be reached directly.
    """

    def __init__(self, app, prefix: str):
        self.app, self.prefix = app, prefix

    def __call__(self, environ, start_response):
        path = environ.get("PATH_INFO", "")
        if path == self.prefix or path.startswith(self.prefix + "/"):
            environ["SCRIPT_NAME"] = environ.get("SCRIPT_NAME", "") + self.prefix
            environ["PATH_INFO"] = path[len(self.prefix):] or "/"
        return self.app(environ, start_response)


def create_app(cfg: Config, store: Store | None = None) -> Flask:
    app = Flask(__name__, static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = MAX_BLOB + 1024 * 1024
    store = store or Store(cfg.db_path)
    app.store, app.cfg = store, cfg
    app.pwa = pwa.PwaDir(cfg.pwa_dir)
    limiter = RateLimit()
    if cfg.base_path:
        app.wsgi_app = BasePath(app.wsgi_app, cfg.base_path)
    if cfg.proxy_hops:
        # client address, scheme, host and path prefix as seen by the outermost proxy (the address
        # matters: the invite-code rate limit is per client)
        from werkzeug.middleware.proxy_fix import ProxyFix

        n = cfg.proxy_hops
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=n, x_proto=n, x_host=n, x_prefix=n)

    # -- plumbing -----------------------------------------------------------
    def auth(fn):
        @functools.wraps(fn)
        def wrapper(*a, **kw):
            hdr = request.headers.get("Authorization", "")
            if not hdr.startswith("Bearer "):
                raise ApiError("authentication required", 401)
            dev = store.find_device(hdr[7:].strip())
            if not dev:
                raise ApiError("invalid or revoked token", 401)
            g.user, g.device = dev["user"], dev
            store.touch_device(dev["id"])
            return fn(*a, **kw)

        return wrapper

    @app.errorhandler(ApiError)
    def _api_error(e):
        return jsonify(error=e.msg), e.status

    @app.errorhandler(sync.Rejected)
    def _rejected(e):
        return jsonify(error=str(e)), 400

    @app.errorhandler(StoreError)
    def _store_error(e):
        return jsonify(error=str(e)), 400

    @app.errorhandler(404)
    def _nf(e):
        return jsonify(error="not found"), 404

    @app.errorhandler(413)
    def _big(e):
        return jsonify(error="request too large"), 413

    @app.before_request
    def _t0():
        g.t0 = time.time()

    @app.after_request
    def _log(resp):
        who = getattr(g, "user", "-")
        ms = (time.time() - g.t0) * 1000
        lvl = logging.INFO if request.path.startswith("/api/") and request.path != "/api/ping" else logging.DEBUG
        log.log(lvl, "%s %s %s -> %d (%.0fms) %s", who, request.method, request.path, resp.status_code, ms,
                request.remote_addr)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        if request.path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store"
            # A device may reach this backend by several URLs (LAN, tailnet, a proxy), so the PWA loaded
            # from one of them calls the others cross-origin.  Auth is a bearer token, never a cookie,
            # so allowing any origin exposes nothing a page could not already get by holding the token.
            resp.headers["Access-Control-Allow-Origin"] = "*"
            resp.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
            resp.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE"
            resp.headers["Access-Control-Max-Age"] = "600"
            if request.headers.get("Access-Control-Request-Private-Network"):
                resp.headers["Access-Control-Allow-Private-Network"] = "true"
        return resp

    def body() -> dict:
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            raise ApiError("JSON object body required")
        return data

    # -- identity -------------------------------------------------------------
    @app.get("/api/ping")
    def ping():
        return jsonify(name="feed-me", version=pwa.version(), registration=cfg.registration, time=now_iso())

    @app.post("/api/claim")
    def claim():
        d = body()
        name, code = str(d.get("name", "")).strip().lower(), str(d.get("code", ""))
        key = (request.remote_addr, name)
        limiter.check(key)
        if not store.user_exists(name) or not store.consume_invite(name, code):
            limiter.fail(key)
            raise ApiError("unknown user or bad/expired code", 403)
        token = store.add_device(name, str(d.get("label", "")))
        log.info("device claimed for %s (%s)", name, d.get("label", ""))
        return jsonify(token=token, user=name)

    @app.post("/api/register")
    def register():
        if cfg.registration != "open":
            raise ApiError("registration is by invitation only", 403)
        d = body()
        name = str(d.get("name", "")).strip().lower()
        if not NAME_RE.match(name):
            raise ApiError("invalid user name")
        store.add_user(name)
        log.info("registered new user %s", name)
        return jsonify(token=store.add_device(name, str(d.get("label", ""))), user=name)

    @app.post("/api/invite")
    @auth
    def invite():
        code = store.make_invite(g.user, cfg.invite_ttl_hours)
        return jsonify(code=code, user=g.user, hours=cfg.invite_ttl_hours)

    @app.get("/api/me")
    @auth
    def me():
        return jsonify(user=g.user, device=g.device["id"], counts=store.counts(g.user),
                       devices=store.devices(g.user))

    @app.delete("/api/devices/<int:dev_id>")
    @auth
    def revoke(dev_id):
        if not store.revoke_device(dev_id, g.user):
            raise ApiError("no such device", 404)
        return jsonify(ok=True)

    @app.get("/api/users/<name>")
    @auth
    def user_lookup(name):
        if not store.user_exists(name.lower()):
            raise ApiError("no such user", 404)
        return jsonify(name=name.lower())

    # -- sync and sharing -------------------------------------------------------
    @app.post("/api/sync")
    @auth
    def do_sync():
        return jsonify(sync.sync(store, g.user, body()))

    @app.get("/api/export")
    @auth
    def export():
        ents = [sync._public(e) for e in store.entities_of(g.user)]
        return jsonify(user=g.user, exported=now_iso(), entities=ents)

    @app.post("/api/import")
    @auth
    def import_():
        res = {"accepted": 0, "rejected": []}
        for e in body().get("entities", []):
            try:
                sync.push_entity(store, g.user, dict(e, base=(store.get_entity(e.get("id")) or {}).get("rev", 0)))
                res["accepted"] += 1
            except sync.Rejected as exc:
                res["rejected"].append({"id": e.get("id") if isinstance(e, dict) else None, "reason": str(exc)})
        return jsonify(res)

    @app.get("/api/grants")
    @auth
    def grants_get():
        return jsonify(by_me=store.grants_by(g.user), to_me=store.grants_to(g.user))

    @app.put("/api/grants")
    @auth
    def grants_put():
        d = body()
        grantee, kind, value, access = (str(d.get(k, "")) for k in ("grantee", "kind", "value", "access"))
        grantee = grantee.strip().lower() if grantee != "*" else grantee
        if grantee != "*" and not store.user_exists(grantee):
            raise ApiError("no such user", 404)
        if grantee == g.user:
            raise ApiError("cannot share with yourself")
        if kind not in acl.KINDS or access not in acl.ACCESS_RANK:
            raise ApiError("bad kind or access")
        if kind == "all":
            value = ""
        elif kind == "type":
            if value not in sync.TYPES:
                raise ApiError("unknown type")
        else:
            ent = store.get_entity(value)
            if not ent or ent["owner"] != g.user:
                raise ApiError("you can only share your own entities", 403)
            if kind == "tag" and ent["type"] != "tag":
                raise ApiError("not a tag")
        gid = store.set_grant(g.user, grantee, kind, value, access)
        log.info("grant #%d: %s -> %s %s %s %s", gid, g.user, grantee, kind, value, access)
        return jsonify(id=gid)

    @app.delete("/api/grants/<int:gid>")
    @auth
    def grants_del(gid):
        if not store.delete_grant(gid, g.user):
            raise ApiError("no such grant", 404)
        return jsonify(ok=True)

    @app.get("/api/entities/<eid>/revisions")
    @auth
    def revisions(eid):
        ent = store.get_entity(eid)
        if not ent or acl.access_to(store, g.user, ent) is None:
            raise ApiError("not found", 404)
        return jsonify(revisions=store.revisions(eid))

    # -- blobs ---------------------------------------------------------------------
    @app.put("/api/blobs/<sha>")
    @auth
    def blob_put(sha):
        data = request.get_data()
        mime = (request.mimetype or "").lower()
        if not mime.startswith(BLOB_MIMES):
            raise ApiError("unsupported media type", 415)
        if hashlib.sha256(data).hexdigest() != sha:
            raise ApiError("sha256 mismatch")
        store.put_blob(g.user, data, mime)
        return jsonify(sha=sha, size=len(data))

    @app.get("/api/blobs/<sha>")
    @auth
    def blob_get(sha):
        b = store.get_blob(sha)
        if not b:
            raise ApiError("not found", 404)
        if b["owner"] != g.user:
            vis = acl.visible(store, g.user)
            if not any(e in vis for e in store.blob_entities(sha)):
                raise ApiError("not found", 404)
        return Response(bytes(b["data"]), mimetype=b["mime"], headers={"Cache-Control": "private, max-age=86400"})

    @app.post("/api/blobs/missing")
    @auth
    def blob_missing():
        shas = [s for s in body().get("shas", []) if isinstance(s, str)]
        have = {r["sha"] for r in store.q(f"SELECT sha FROM blobs WHERE sha IN ({','.join('?' * len(shas))})", *shas)} if shas else set()
        return jsonify(missing=[s for s in shas if s not in have])

    # -- queue -------------------------------------------------------------------------
    @app.post("/api/queue")
    @auth
    def queue_push():
        d = body()
        kind = d.get("kind")
        if kind not in QUEUE_KINDS:
            raise ApiError("bad kind")
        payload = {k: d[k] for k in ("url", "text", "sha") if k in d}
        need = {"url": "url", "text": "text", "photo": "sha", "describe": "text", "directive": "text"}[kind]
        if not isinstance(payload.get(need), str) or not payload[need].strip():
            raise ApiError(f"{need} required")
        if kind == "directive" and not cfg.directives:
            raise ApiError("directives are disabled on this server", 403)
        if kind in ("directive", "describe") and len(payload["text"]) > 4000:
            raise ApiError(f"{kind} too long (4000 characters max)")
        if kind == "photo" and not store.get_blob(payload["sha"]):
            raise ApiError("upload the photo to /api/blobs first")
        if len(store.queue_items("pending", g.user)) >= MAX_PENDING:
            raise ApiError("too many pending requests", 429)
        qid = store.enqueue(g.user, kind, payload)
        log.info("queue push #%d %s from %s", qid, kind, g.user)
        return jsonify(id=qid)

    @app.get("/api/queue")
    @auth
    def queue_list():
        items = store.queue_items(user=g.user, limit=50)
        for i in items:
            i.pop("user", None)
        return jsonify(items=items)

    @app.delete("/api/queue/<int:qid>")
    @auth
    def queue_del(qid):
        n = store.x("DELETE FROM queue WHERE id=? AND user=? AND status<>'running'", qid, g.user).rowcount
        if not n:
            raise ApiError("not found", 404)
        return jsonify(ok=True)

    # -- meal prep scheduling ----------------------------------------------------------------
    @app.post("/api/solve")
    @auth
    def solve_schedule():
        """Place prep tasks with the CP-SAT solver: {tasks, cooks, resources} -> {status, makespan, tasks}."""
        from . import solver

        d = body()
        tasks = d.get("tasks")
        if not isinstance(tasks, list) or not all(isinstance(t, dict) and isinstance(t.get("id"), str) for t in tasks):
            raise ApiError("tasks must be a list of {id, active, wait, deps, eq, env, load}")
        res = d.get("resources")
        if res is None:
            res = solver.resources_from({k: v for k, v in catalog.load()["entities"].items() if v["type"] == "equipment"})
        if not isinstance(res, dict):
            raise ApiError("resources must be an object")
        try:
            out = solver.solve(tasks, int(d.get("cooks") or 1), res, time_limit=min(10.0, float(d.get("time_limit") or 5)))
        except (solver.Unsolvable, TypeError, ValueError, KeyError) as exc:
            raise ApiError(f"cannot schedule: {exc}", 422)
        log.info("solve: %d tasks, %s cooks -> %s %s min in %.2fs", len(tasks), d.get("cooks") or 1, out["status"], out["makespan"], out["wall_time"])
        return jsonify(out)

    # -- catalog (public) --------------------------------------------------------------------
    @app.get("/api/catalog")
    def catalog_index():
        return jsonify(catalog.index(catalog.load()))

    @app.get("/api/catalog/bundle")
    def catalog_bundle():
        def csv(name):
            return [x for x in request.args.get(name, "").split(",") if x]

        cat = catalog.load()
        ents = catalog.bundle(cat, csv("ethnicity"), request.args.get("diet"), csv("course"))
        return jsonify(revision=cat["revision"], entities=ents)

    # -- the PWA -----------------------------------------------------------------------------
    def nocache(resp):
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    @app.get("/build.json")
    def build_json():
        return nocache(Response(app.pwa.build_json(), mimetype="application/json"))

    @app.get("/sw.js")
    def service_worker():
        app.pwa.info()
        return nocache(Response(app.pwa.service_worker(), mimetype="text/javascript"))

    @app.get("/")
    def index():
        return nocache(send_from_directory(app.pwa.root, "index.html"))

    @app.get("/<path:path>")
    def static_files(path):
        if path.startswith("api/"):
            raise ApiError("not found", 404)
        return nocache(send_from_directory(app.pwa.root, path))

    return app
