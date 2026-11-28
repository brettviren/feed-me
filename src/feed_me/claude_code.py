"""Using Claude Code in headless mode (``claude -p``) as the LLM backend.

This lets the server run on a Claude subscription (eg Pro) instead of an API key: it shells
out to the ``claude`` CLI the user is already logged in with.  Built-in tools are restricted
to web search; feed-me's own tools reach it through the MCP server in :mod:`feed_me.mcp_tools`.
"""

import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

log = logging.getLogger("feed_me.claude")

MCP_PREFIX = "mcp__feedme__"


class ClaudeError(RuntimeError):
    pass


def _find(cfg) -> str:
    cmd = getattr(cfg, "claude_command", "claude") or "claude"
    found = shutil.which(cmd)
    if not found:
        raise ClaudeError(f"cannot find the `{cmd}` command; install Claude Code and log in, or set [queue] claude_command")
    return found


def _run(args: list[str], prompt: str, cwd: str, timeout: float, cfg) -> dict:
    cmd = [_find(cfg), "-p", "--output-format", "json", "--no-session-persistence", "--setting-sources", "", "--disable-slash-commands", *args]
    log.debug("running claude -p (%s)", args[args.index("--model") + 1] if "--model" in args else "default model")
    try:
        proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True, cwd=cwd, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise ClaudeError(f"claude did not finish within {int(timeout)}s")
    out = proc.stdout.strip()
    try:
        data = json.loads(out.splitlines()[-1]) if out else {}
    except ValueError:
        data = {}
    if proc.returncode != 0 or data.get("is_error"):
        detail = data.get("result") or proc.stderr.strip() or out[:300]
        raise ClaudeError(f"claude failed (exit {proc.returncode}): {str(detail)[:400]}")
    log.info("claude: %s turns, $%.4f list cost, model %s", data.get("num_turns", "?"), data.get("total_cost_usd") or 0, ",".join((data.get("modelUsage") or {}).keys()))
    return data


def text_call(prompt: str, model: str | None, attachment: tuple[bytes, str] | None, cfg, system: str | None = None) -> str:
    """One plain completion (recipe text -> JSON, or a photo described to the model)."""
    model = model or getattr(cfg, "claude_model", "sonnet")
    with tempfile.TemporaryDirectory(prefix="feedme-claude-") as tmp:
        args = ["--model", model, "--system-prompt",
                system or "You convert recipes into the JSON the user asks for. Reply with only that JSON."]
        if attachment:
            ext = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/gif": "gif"}.get(attachment[1], "jpg")
            Path(tmp, f"photo.{ext}").write_bytes(attachment[0])
            prompt += f"\n\nThe photo is the file photo.{ext} in the current directory; read it."
            args += ["--tools", "Read", "--allowedTools", "Read", "--permission-mode", "dontAsk"]
        else:
            args += ["--tools", ""]
        return str(_run(args, prompt, tmp, getattr(cfg, "claude_timeout", 300), cfg).get("result", "")).strip()


class ClaudeCodeRunner:
    """Agent runner with the same call signature as ``agent.llm_runner``; collects what the MCP server created."""

    def __init__(self, cfg, store, user: str, qid: int):
        self.cfg, self.store, self.user, self.qid = cfg, store, user, qid
        self.created: list[dict] = []
        self.calls = 0

    def __call__(self, prompt, tools, model, system, max_calls):
        if self.store.path == ":memory:":
            raise ClaudeError("the claude-code backend needs a file-backed database")
        names = [t.__name__ for t in tools if t.__name__ != "web_search"]  # Claude's own WebSearch replaces ours
        with tempfile.TemporaryDirectory(prefix="feedme-claude-") as tmp:
            out = os.path.join(tmp, "created.json")
            cfg_json = json.dumps({"max_tool_calls": max_calls, "max_created": getattr(self.cfg, "max_created", 25),
                                   "search": getattr(self.cfg, "search", "duckduckgo"), "allow_private_fetch": bool(getattr(self.cfg, "allow_private_fetch", False))})
            mcp = {"mcpServers": {"feedme": {"command": sys.executable, "args": [
                "-m", "feed_me.mcp_tools", "--db", str(self.store.path), "--user", self.user, "--qid", str(self.qid), "--out", out,
                "--cfg", cfg_json, "--exclude", "web_search"]}}}
            mcp_file = os.path.join(tmp, "mcp.json")
            Path(mcp_file).write_text(json.dumps(mcp))
            allowed = [MCP_PREFIX + n for n in names] + ["WebSearch"]
            args = ["--model", model or getattr(self.cfg, "claude_model", "sonnet"), "--system-prompt", system,
                    "--strict-mcp-config", "--mcp-config", mcp_file, "--tools", "WebSearch", "--allowedTools", ",".join(allowed),
                    "--permission-mode", "dontAsk"]
            try:
                data = _run(args, prompt + "\n\n(Use the built-in WebSearch tool for web searches.)", tmp, getattr(self.cfg, "claude_timeout", 600), self.cfg)
            finally:
                try:
                    got = json.loads(Path(out).read_text())
                    self.created, self.calls = got["created"], got["calls"]
                except (OSError, ValueError, KeyError):
                    pass
        return str(data.get("result", ""))
