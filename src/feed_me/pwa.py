"""The PWA shell as files: what a running copy is called, and the service worker that keeps it offline.

The shell is the static directory ``feed_me/pwa/``.  Two of its files are rendered per request instead of read:

``sw.js``
    from a template, with the build id and the list of files to precache, so a changed file gives the browser a different
    worker (``docs/design/pwa.md`` 15.3);
``js/build.js``
    the constants the running code reports about itself (``APP_VERSION``, ``BUILD``, ``BUILT``), so the label is what the
    code is, even offline and even while a newer copy waits.

The directory is re-examined on every request (a stat per file), so editing a file while the server runs changes the build.
The build id hashes every other shell file and the worker template; it does not hash the two rendered files, which hold it.
"""

import hashlib
import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path

PACKAGED = Path(__file__).parent / "pwa"
SCHEMA = Path(__file__).parent / "schema"
# The schema documents the editor validates against are the backend's own files, served under `schema/` (one copy, so the two cannot drift).
SCHEMA_SERVED = ["g1/json/body.json", "g1/json/defs.json", "g1/json/draft.json", "g1/json/final.json", "g1/json/graph.json", "g1/canon.json", "g1/units.json"]
RENDERED = {"sw.js", "js/build.js"}
NOT_SHELL = {"js/vendor/README.md"}  # notes for developers, not served
SCOPE_FILES = ["./"]  # the page itself, so a start offline finds it

# What the shell may do: its own scripts, styles and images, and talk to its own origin.  No inline script or style, no other origin.
# The backend sends it as a header; index.html repeats it (minus `frame-ancestors`, which a <meta> cannot carry) so that a static host
# that cannot set headers, such as GitHub Pages, gets the same protection (docs/design/pwa.md 15.5).
CSP_DIRECTIVES = (
    "default-src 'self'", "script-src 'self'", "style-src 'self'", "img-src 'self' data: blob:", "connect-src 'self'",
    "manifest-src 'self'", "worker-src 'self'", "base-uri 'none'", "form-action 'none'",
)
CSP_HEADER = "; ".join(CSP_DIRECTIVES + ("frame-ancestors 'none'",))


def csp_header(urls=()) -> str:
    """The policy a backend sends with the shell: the page may reach its own origin and the other base URLs the backend lists in `ping`
    (protocol.md 10.5), so a device's URL list can fail over from a backend-served page."""
    extra = " ".join(u.rstrip("/") for u in urls)
    directives = [f"connect-src 'self' {extra}" if d == "connect-src 'self'" and extra else d for d in CSP_DIRECTIVES]
    return "; ".join(directives + ["frame-ancestors 'none'"])
CSP_META = "; ".join(CSP_DIRECTIVES)


def version() -> str:
    try:
        return metadata.version("feed-me")
    except metadata.PackageNotFoundError:
        return "0.0.0"


@dataclass(frozen=True)
class Build:
    version: str
    build: str  # 12 hex digits
    built: str  # UTC, ``YYYY-MM-DDThh:mm:ssZ``: the newest shell file
    files: tuple[str, ...]  # what the worker precaches, relative to the shell


class Shell:
    """The shell directory, with its build identity kept current."""

    def __init__(self, root: Path | None = None):
        self.root = Path(root) if root else PACKAGED
        self.schema = [f"schema/{f}" for f in SCHEMA_SERVED] if root is None else []   # a shell in another folder (a test's) is just its folder
        self._sig = None
        self._build = None

    def files(self) -> list[str]:
        """The files served, as posix paths relative to the shell (rendered ones included)."""
        out = []
        for p in sorted(self.root.rglob("*")):
            rel = p.relative_to(self.root).as_posix()
            if not p.is_file() or any(part.startswith(".") for part in p.relative_to(self.root).parts):
                continue
            if rel.endswith(("~", ".map", ".pyc")) or rel in NOT_SHELL or "__pycache__" in rel:
                continue
            out.append(rel)
        return out + self.schema

    def _path(self, rel: str) -> Path:
        return SCHEMA / rel[len("schema/"):] if rel.startswith("schema/") else self.root / rel

    def build(self) -> Build:
        files = [f for f in self.files() if f not in RENDERED]
        stats = [(f, self._path(f).stat()) for f in files]
        template = self.root / "sw.js"
        if template.exists():
            stats.append(("sw.js", template.stat()))
        sig = tuple((f, s.st_mtime_ns, s.st_size) for f, s in stats)
        if sig != self._sig:
            h = hashlib.sha256()
            for f, _ in stats:
                h.update(f.encode() + b"\0")
                h.update(self._path(f).read_bytes())
            newest = max((s.st_mtime for _, s in stats), default=0)
            if os.environ.get("SOURCE_DATE_EPOCH", "").isdigit():  # a reproducible build (a checkout's file times are the checkout's)
                newest = int(os.environ["SOURCE_DATE_EPOCH"])
            self._build = Build(
                version=version(),
                build=h.hexdigest()[:12],
                built=datetime.fromtimestamp(newest, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                files=tuple(SCOPE_FILES + sorted(set(self.files()) | RENDERED)),
            )
            self._sig = sig
        return self._build

    def service_worker(self) -> str:
        b = self.build()
        text = (self.root / "sw.js").read_text(encoding="utf-8")
        return (
            text.replace("__VERSION__", b.version)
            .replace("__BUILD__", b.build)
            .replace("__BUILT__", b.built)
            .replace("__FILES__", json.dumps(list(b.files)))
        )

    def build_js(self) -> str:
        b = self.build()
        return (
            "// Generated for each request from the shell's files: see feed_me/pwa.py.\n"
            f"export const APP_VERSION = {json.dumps(b.version)};\n"
            f"export const BUILD = {json.dumps(b.build)};\n"
            f"export const BUILT = {json.dumps(b.built)};\n"
        )

    def export(self, dest: Path) -> Build:
        """Write the shell as a static site: every file, the worker and ``build.js`` rendered, and ``.nojekyll`` (so GitHub Pages serves it as is).

        The same files the backend serves under ``/app/``: every address in them is relative, so they work from any folder of any host.
        """
        dest = Path(dest)
        for name in sorted(set(self.files()) | RENDERED):
            body, _ = self.read(name)
            target = dest / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(body)
        (dest / ".nojekyll").write_bytes(b"")
        return self.build()

    def read(self, name: str) -> tuple[bytes, str] | None:
        """The bytes and the media type of one served file, or ``None`` (never a path outside the shell)."""
        if name in ("", "/"):
            name = "index.html"
        if name not in set(self.files()) | RENDERED:
            return None
        if name == "sw.js":
            return self.service_worker().encode(), "text/javascript; charset=utf-8"
        if name == "js/build.js":
            return self.build_js().encode(), "text/javascript; charset=utf-8"
        return self._path(name).read_bytes(), media_type(name)


MEDIA = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json",
    ".webmanifest": "application/manifest+json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".md": "text/markdown; charset=utf-8",
    ".LICENSE": "text/plain; charset=utf-8",
}


def media_type(name: str) -> str:
    return MEDIA.get(Path(name).suffix, "application/octet-stream")

