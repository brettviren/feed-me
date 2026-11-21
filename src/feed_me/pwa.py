"""Serving the PWA with live build detection.

The PWA directory is re-examined on every request, so editing a file while
``feed-me serve`` runs changes the *build id*.  The service worker is rendered
from a template with that build id and the current file list, so a changed
file makes the browser see a new worker, which the PWA then offers to apply.
"""

import hashlib
import json
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path

PACKAGED = Path(__file__).parent / "pwa"
SKIP_NAMES = {"sw.js"}


def version() -> str:
    try:
        return metadata.version("feed-me")
    except metadata.PackageNotFoundError:
        return "0.0.0"


class PwaDir:
    def __init__(self, root: Path | None = None):
        self.root = Path(root) if root else PACKAGED
        self._sig = None
        self._info = None

    def files(self) -> list[Path]:
        out = []
        for p in sorted(self.root.rglob("*")):
            if not p.is_file() or p.name.startswith(".") or p.name.endswith(("~", ".map")):
                continue
            if p.relative_to(self.root).as_posix() in SKIP_NAMES:
                continue
            out.append(p)
        return out

    def info(self) -> dict:
        files = self.files()
        sig = tuple((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in files)
        if sig != self._sig:
            h = hashlib.sha256()
            for p in files:
                h.update(p.relative_to(self.root).as_posix().encode())
                h.update(p.read_bytes())
            tmpl = self.root / "sw.js"
            if tmpl.exists():
                h.update(tmpl.read_bytes())
            newest = max((p.stat().st_mtime for p in files), default=0)
            self._info = {
                "version": version(),
                "build": h.hexdigest()[:12],
                "built": datetime.fromtimestamp(newest, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "files": ["./"] + [p.relative_to(self.root).as_posix() for p in files] + ["build.json"],
            }
            self._sig = sig
        return self._info

    def build_json(self) -> str:
        i = self.info()
        return json.dumps({k: i[k] for k in ("version", "build", "built")})

    def service_worker(self) -> str:
        i = self.info()
        files = sorted(set(i["files"]))
        tmpl = (self.root / "sw.js").read_text(encoding="utf-8")
        return tmpl.replace("__BUILD__", i["build"]).replace("__FILES__", json.dumps(files))
