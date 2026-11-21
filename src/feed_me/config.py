"""Configuration for the feed-me backend.

The config file is TOML.  Every key is optional; see ``DEFAULT_TOML`` below
for the full set.  The default location is ``$XDG_CONFIG_HOME/feed-me/config.toml``.
"""

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

APP = "feed-me"


def _xdg(var: str, fallback: str) -> Path:
    return Path(os.environ.get(var) or (Path.home() / fallback))


def default_config_path() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config") / APP / "config.toml"


DEFAULT_TOML = """\
# feed-me backend configuration (all keys optional)

[server]
host = "127.0.0.1"
port = 8765
# tls_cert = "/path/to/fullchain.pem"   # PWAs need https (or localhost)
# tls_key  = "/path/to/privkey.pem"

[paths]
# data  = "~/.local/share/feed-me"      # sqlite database lives here
# state = "~/.local/state/feed-me"      # pid file and daemon log
# pwa   = "/path/to/pwa"                # serve the PWA from here (default: packaged)

[auth]
# "invite": users must be created by the admin (`feed-me user add`) and claim
#           the invite code from the PWA.  "open": anyone may register a name.
registration = "invite"
invite_ttl_hours = 168

[queue]
# Process the queue automatically while `feed-me serve` runs.  The runtime
# switch (`feed-me queue start|stop`) overrides this.
auto = false
poll_seconds = 5
# Model for simonw's `llm` package, eg "gpt-4o-mini" or "claude-sonnet-4-5".
# Unset uses llm's own default model.
# model = "gpt-4o-mini"
# Natural-language directives ("find me three easy vegan Greek dinners") run an LLM agent
# that may search the web and use a few safe feed-me tools (create recipes, meals, batches,
# tags, notes in the requester's own data).  Model must support tool calls.
directives = true
# Which LLM backend: "llm" (the `llm` package; needs an API key via `llm keys set …`) or
# "claude-code" (the logged-in `claude` CLI, so a Claude subscription works; no API key needed).
backend = "llm"
# claude_model = "haiku"        # alias or full model name, for backend = "claude-code"
# claude_command = "claude"
# claude_timeout = 600          # seconds per request
max_tool_calls = 30
max_created = 25
search = "duckduckgo"            # or "searxng:https://search.example.org"
allow_private_fetch = false      # let the server fetch localhost/LAN addresses (trusted setups only)
"""


@dataclass
class Config:
    host: str = "127.0.0.1"
    port: int = 8765
    tls_cert: str | None = None
    tls_key: str | None = None
    data_dir: Path = field(default_factory=lambda: _xdg("XDG_DATA_HOME", ".local/share") / APP)
    state_dir: Path = field(default_factory=lambda: _xdg("XDG_STATE_HOME", ".local/state") / APP)
    pwa_dir: Path | None = None
    registration: str = "invite"
    invite_ttl_hours: int = 168
    queue_auto: bool = False
    queue_poll: float = 5.0
    llm_model: str | None = None
    directives: bool = True
    backend: str = "llm"
    claude_model: str = "haiku"
    claude_command: str = "claude"
    claude_timeout: float = 600.0
    max_tool_calls: int = 30
    max_created: int = 25
    search: str = "duckduckgo"
    allow_private_fetch: bool = False
    source: Path | None = None

    @property
    def db_path(self) -> Path:
        return self.data_dir / "feed-me.sqlite"

    @property
    def pid_path(self) -> Path:
        return self.state_dir / "serve.pid"

    @property
    def log_path(self) -> Path:
        return self.state_dir / "serve.log"


def load(path: str | os.PathLike | None = None) -> Config:
    """Load config.  An explicit ``path`` must exist; the default may be absent."""
    explicit = path is not None
    p = Path(path).expanduser() if explicit else default_config_path()
    cfg = Config()
    if not p.exists():
        if explicit:
            raise FileNotFoundError(f"config file not found: {p}")
        return cfg
    with p.open("rb") as fh:
        raw = tomllib.load(fh)
    cfg.source = p
    srv = raw.get("server", {})
    cfg.host = srv.get("host", cfg.host)
    cfg.port = int(srv.get("port", cfg.port))
    cfg.tls_cert = srv.get("tls_cert")
    cfg.tls_key = srv.get("tls_key")
    paths = raw.get("paths", {})
    if "data" in paths:
        cfg.data_dir = Path(paths["data"]).expanduser()
    if "state" in paths:
        cfg.state_dir = Path(paths["state"]).expanduser()
    if "pwa" in paths:
        cfg.pwa_dir = Path(paths["pwa"]).expanduser()
    auth = raw.get("auth", {})
    cfg.registration = auth.get("registration", cfg.registration)
    cfg.invite_ttl_hours = int(auth.get("invite_ttl_hours", cfg.invite_ttl_hours))
    q = raw.get("queue", {})
    cfg.queue_auto = bool(q.get("auto", cfg.queue_auto))
    cfg.queue_poll = float(q.get("poll_seconds", cfg.queue_poll))
    cfg.llm_model = q.get("model")
    cfg.directives = bool(q.get("directives", cfg.directives))
    cfg.backend = str(q.get("backend", cfg.backend))
    if cfg.backend not in ("llm", "claude-code"):
        raise ValueError(f"[queue] backend must be 'llm' or 'claude-code', not {cfg.backend!r}")
    cfg.claude_model = str(q.get("claude_model", cfg.claude_model))
    cfg.claude_command = str(q.get("claude_command", cfg.claude_command))
    cfg.claude_timeout = float(q.get("claude_timeout", cfg.claude_timeout))
    cfg.max_tool_calls = int(q.get("max_tool_calls", cfg.max_tool_calls))
    cfg.max_created = int(q.get("max_created", cfg.max_created))
    cfg.search = str(q.get("search", cfg.search))
    cfg.allow_private_fetch = bool(q.get("allow_private_fetch", cfg.allow_private_fetch))
    return cfg
