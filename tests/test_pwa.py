"""The PWA shell as served: build identity, the rendered service worker, and that everything the worker precaches can be fetched."""

import json
import re
import shutil
from pathlib import Path

import pytest

from feed_me import pwa
from feed_me.serve import open_library

DATA = Path(__file__).parent / "fodder" / "data"
from feed_me.web import create_app


@pytest.fixture
def shell(tmp_path):
    """A private copy of the shell, so a test may edit files."""
    root = tmp_path / "pwa"
    shutil.copytree(pwa.PACKAGED, root)
    return pwa.Shell(root)


@pytest.fixture(scope="module")
def client():
    return create_app(open_library(jsonl=[DATA / "ann.jsonl"])).test_client()


# ---- build identity -------------------------------------------------------------------------------------------------------


def test_build_is_stable_until_a_shell_file_changes(shell):
    a = shell.build()
    assert shell.build() == a
    (shell.root / "css" / "app.css").write_text("body { color: red; }\n")
    b = shell.build()
    assert b.build != a.build and len(b.build) == 12
    assert b.version == a.version


def test_build_ignores_the_files_that_hold_it(shell):
    """The worker and build.js are rendered from the build id, so they cannot be part of it; the worker's template is."""
    a = shell.build().build
    (shell.root / "js" / "build.js").write_text("export const BUILD = 'something else';\n")
    assert shell.build().build == a
    (shell.root / "sw.js").write_text((shell.root / "sw.js").read_text() + "\n// changed\n")
    assert shell.build().build != a


def test_built_is_the_newest_shell_file_in_utc(shell):
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", shell.build().built)


def test_build_js_states_the_constants(shell):
    b = shell.build()
    js = shell.build_js()
    assert f'export const BUILD = "{b.build}";' in js
    assert f'export const BUILT = "{b.built}";' in js
    assert f'export const APP_VERSION = "{b.version}";' in js


# ---- the worker -----------------------------------------------------------------------------------------------------------


def test_worker_is_rendered_with_the_build_and_every_file(shell):
    b = shell.build()
    sw = shell.service_worker()
    assert "__" not in re.sub(r"__proto__", "", sw)  # no placeholder left
    assert f"'{b.build}'" in sw and f"'{b.version}'" in sw and f"'{b.built}'" in sw
    for f in ("./", "index.html", "js/app.js", "js/build.js", "js/vendor/lit-html.js", "css/app.css", "manifest.webmanifest"):
        assert f'"{f}"' in sw
    assert '"sw.js"' in sw  # a page reads its own address from the cache when the network is gone


def test_worker_never_skips_waiting_on_its_own(shell):
    """An update is applied only when the page asks (pwa.md 15.3): skipWaiting appears once, inside the message handler."""
    sw = shell.root.joinpath("sw.js").read_text()
    calls = [m.start() for m in re.finditer(r"skipWaiting\(\)", sw)]
    assert len(calls) == 1
    assert "'skip-waiting'" in sw[sw.rindex("addEventListener", 0, calls[0]) : calls[0]]


def test_developer_notes_and_hidden_files_are_not_served(shell):
    (shell.root / ".secret").write_text("x")
    names = shell.files()
    assert ".secret" not in names and "js/vendor/README.md" not in names
    assert shell.read("js/vendor/README.md") is None
    assert shell.read("../pwa.py") is None and shell.read("/etc/passwd") is None and shell.read(".secret") is None


# ---- as served ------------------------------------------------------------------------------------------------------------


def test_the_shell_is_served_under_app(client):
    r = client.get("/app/")
    assert r.status_code == 200 and b'type="module" src="js/app.js"' in r.data
    assert r.headers["Cache-Control"] == "no-cache"
    csp = r.headers["Content-Security-Policy"]
    assert "script-src 'self'" in csp and "'unsafe-inline'" not in csp and "'unsafe-eval'" not in csp
    assert r.headers["X-Content-Type-Options"] == "nosniff"


def test_everything_the_worker_precaches_can_be_fetched(client):
    """The worker installs with `cache.addAll`, which fails whole if one file is missing: so no update would ever install."""
    sw = client.get("/app/sw.js")
    assert sw.status_code == 200 and sw.content_type.startswith("text/javascript")
    files = json.loads(re.search(r"const FILES = (\[.*\]);", sw.data.decode()).group(1))
    assert "./" in files and len(files) > 8
    for f in files:
        url = "/app/" if f == "./" else "/app/" + f
        assert client.get(url).status_code == 200, f


def test_the_page_reports_the_same_build_as_the_worker(client):
    sw = client.get("/app/sw.js").data.decode()
    js = client.get("/app/js/build.js").data.decode()
    build = re.search(r"BUILD = '([0-9a-f]{12})'", sw).group(1)
    assert f'export const BUILD = "{build}"' in js


def test_a_path_outside_the_shell_is_not_found(client):
    for url in ("/app/../pwa.py", "/app/..%2Fpwa.py", "/app/.secret", "/app/js/vendor/README.md", "/app/nothing"):
        assert client.get(url).status_code == 404, url
