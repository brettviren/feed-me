"""The Flask app of the protocol: one route per message under `<base>/v1/`, `GET /ping`, the blob paths, and the PWA shell at `<base>/app/`."""

import gzip
import json
import threading
import zlib

from flask import Flask, Response, g, request

from .. import pwa
from ..auth import AuthError
from .backend import PROTOCOL_VERSIONS, Backend, digest
from .context import Ctx
from .errors import ProtocolError, from_exception
from .registry import MESSAGES

from . import handlers  # noqa: F401  (registers the messages)
from .handlers import data as data_handlers

CORS_HEADERS = "Authorization, Content-Type, FM-Request, FM-Client, FM-Generation"
EXPOSE = "FM-Backend, FM-Time, FM-Replayed, Retry-After"


def gunzip(raw: bytes, limit: int) -> bytes:
    """A gzip body, refused if it is not valid or inflates past the limit (a small body must not become a large one)."""
    d = zlib.decompressobj(wbits=31)
    try:
        out = d.decompress(raw, limit + 1)
        if d.unconsumed_tail or not d.eof:
            if len(out) > limit:
                raise ProtocolError(413, "body", "the body is larger than the server accepts")
            raise ProtocolError(415, "encoding", "the body is not valid gzip")
    except zlib.error as e:
        raise ProtocolError(415, "encoding", "the body is not valid gzip") from e
    return out


def create_app(backend: Backend, *, base_path: str = "") -> Flask:
    app = Flask(__name__)
    base = "/" + base_path.strip("/") if base_path.strip("/") else ""
    app.config["BACKEND"] = backend
    shell = pwa.Shell()
    # The hub keeps one SQLite connection, which two threads must not use at once (rows and cursors interleave): messages are served one at a time.
    serial = threading.RLock()

    @app.before_request
    def take_turn():
        if request.path.startswith(f"{base}/v") and request.method != "OPTIONS":
            serial.acquire()
            g.has_turn = True

    @app.teardown_request
    def give_turn(_exc):
        if g.pop("has_turn", False):
            serial.release()

    def respond(status: int, payload, replayed: bool = False) -> Response:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
        resp = Response(body, status=status, content_type="application/json")
        if "gzip" in request.headers.get("Accept-Encoding", "") and len(body) > 1024:
            resp.set_data(gzip.compress(body, 5))
            resp.headers["Content-Encoding"] = "gzip"
        if replayed:
            resp.headers["FM-Replayed"] = "true"
        return resp

    @app.after_request
    def common(resp):
        resp.headers["FM-Backend"] = backend.auth.backend_id()
        resp.headers["FM-Time"] = backend.env.now()
        resp.headers["FM-Server"] = pwa.version()
        resp.headers["Access-Control-Allow-Origin"] = "*"
        resp.headers["Access-Control-Allow-Headers"] = CORS_HEADERS
        resp.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, OPTIONS"
        resp.headers["Access-Control-Expose-Headers"] = EXPOSE
        resp.headers["Access-Control-Max-Age"] = "86400"
        if resp.status_code == 429 or resp.status_code == 503:
            pass
        return resp

    @app.errorhandler(ProtocolError)
    def protocol_error(e):
        r = respond(e.status, e.body())
        if e.retry_after:
            r.headers["Retry-After"] = str(e.retry_after)
        return r

    @app.route(f"{base}/v1/<path:_any>", methods=["OPTIONS"])
    @app.route(f"{base}/ping", methods=["OPTIONS"])
    def preflight(_any=None):
        return Response(status=204)

    @app.get(f"{base}/ping")
    def ping():
        return respond(200, backend.ping())

    def read_body() -> dict:
        raw = request.get_data()
        if request.headers.get("Content-Encoding", "").lower() == "gzip":
            raw = gunzip(raw, backend.limits.max_body)
        elif request.headers.get("Content-Encoding"):
            raise ProtocolError(415, "encoding", "only gzip is understood")
        if len(raw) > backend.limits.max_body:
            raise ProtocolError(413, "body", "the body is larger than the server accepts")
        if not raw.strip():
            return {}
        if "json" not in (request.content_type or "").lower():
            raise ProtocolError(415, "content-type", "send application/json")
        try:
            body = json.loads(raw)
        except ValueError as e:
            raise ProtocolError(400, "malformed", "the body is not JSON") from e
        if not isinstance(body, dict):
            raise ProtocolError(400, "malformed", "the body is a JSON object")
        return body

    @app.post(f"{base}/v<int:version>/<name>")
    def dispatch(version: int, name: str):
        if version not in PROTOCOL_VERSIONS:
            raise ProtocolError(426, "", "this server does not speak that protocol version")
        msg = MESSAGES.get(name)
        if msg is None:
            raise ProtocolError(400, "unknown-message", f"no message {name!r}")
        backend.hub.end_expired()
        ctx = Ctx(backend, address=request.remote_addr or "", headers=dict(request.headers))
        auth = request.headers.get("Authorization", "")
        ctx.token = auth[7:].strip() if auth[:7].lower() == "bearer " else None
        try:
            body = read_body()
            if msg.auth == "device":
                ctx.principal = backend.auth.authenticate(ctx.token)
                if msg.action:
                    backend.auth.require(ctx.principal, msg.action)
            key = request.headers.get("FM-Request")
            if msg.idem:
                if not key:
                    raise ProtocolError(400, "missing-field", "FM-Request is required for this message")
                account = ctx.principal.account if ctx.principal else "-"
                stored = backend.store.db.execute("SELECT digest, status, response FROM request_log WHERE account = ? AND request = ?", (account, key)).fetchone()
                if stored:
                    if stored[0] != digest(body):
                        raise ProtocolError(409, "request-reused", "that request ID was used for a different request")
                    return respond(stored[1], json.loads(stored[2]), replayed=True)
            result = msg.handler(ctx, body)
            if isinstance(result, Response):
                return result
            status, payload = result if isinstance(result, tuple) else (200, result)
            if msg.idem:
                with backend.store.db:
                    backend.store.db.execute("INSERT OR REPLACE INTO request_log (account, request, message, digest, status, response, at) VALUES (?,?,?,?,?,?,?)",
                                             (account, key, name, digest(body), status, json.dumps(payload), backend.env.now()))
            return respond(status, payload)
        except ProtocolError:
            raise
        except Exception as e:  # noqa: BLE001 - every refusal of the hub's modules is mapped, anything else is a 500
            mapped = from_exception(e)
            if mapped.status == 500:
                app.logger.exception("unexpected error in %s", name)
            raise mapped from e

    def authed() -> Ctx:
        ctx = Ctx(backend, address=request.remote_addr or "", headers=dict(request.headers))
        auth = request.headers.get("Authorization", "")
        ctx.token = auth[7:].strip() if auth[:7].lower() == "bearer " else None
        ctx.principal = backend.auth.authenticate(ctx.token)
        return ctx

    @app.get(f"{base}/v<int:version>/blob/<bid>")
    def blob_get(version: int, bid: str):
        if version not in PROTOCOL_VERSIONS:
            raise ProtocolError(426, "", "this server does not speak that protocol version")
        try:
            return data_handlers.get_blob(authed(), bid)
        except ProtocolError:
            raise
        except Exception as e:  # noqa: BLE001
            raise from_exception(e) from e

    @app.put(f"{base}/v<int:version>/blob/<bid>")
    def blob_put(version: int, bid: str):
        if version not in PROTOCOL_VERSIONS:
            raise ProtocolError(426, "", "this server does not speak that protocol version")
        try:
            if request.content_length and request.content_length > backend.limits.max_blob:
                raise ProtocolError(413, "blob", "that image is larger than the server accepts")
            status, payload = data_handlers.put_blob(authed(), bid, request.get_data(), request.content_type or "application/octet-stream")
            return respond(status, payload)
        except ProtocolError:
            raise
        except Exception as e:  # noqa: BLE001
            raise from_exception(e) from e

    # the shell: the same files the HTML-view server offers, here under `<base>/app/` (pwa.md 15.4)
    @app.get(f"{base}/app/")
    @app.get(f"{base}/app/<path:name>")
    def shell_file(name=""):
        got = shell.read(name)
        if got is None:
            raise ProtocolError(404, "", "no such file")
        body, ctype = got
        return Response(body, content_type=ctype, headers={"Cache-Control": "no-cache", "Content-Security-Policy": pwa.csp_header(backend.urls),
                                                           "X-Content-Type-Options": "nosniff"})

    return app
