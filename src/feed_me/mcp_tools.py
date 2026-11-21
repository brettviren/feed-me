"""A tiny MCP (Model Context Protocol) server over stdio exposing the safe directive tools.

``claude -p`` (Claude Code in headless mode) is pointed at this with ``--mcp-config``; each
run starts its own copy, bound to one user and one queue item, so the same budgets and
guards as :class:`feed_me.agent.Toolbox` apply.  Created items are recorded in ``--out``.

Usage (done for you by the claude-code backend)::

    python -m feed_me.mcp_tools --db FILE --user NAME --qid N --out FILE [--cfg JSON] [--exclude TOOL]...
"""

import argparse
import json
import sys
from types import SimpleNamespace

PROTOCOL = "2025-06-18"


def tool_specs(box, exclude=()):
    import llm

    specs = {}
    for fn in box.tools():
        if fn.__name__ in exclude:
            continue
        t = llm.Tool.function(fn)
        specs[t.name] = (fn, {"name": t.name, "description": (t.description or "").strip(), "inputSchema": t.input_schema})
    return specs


def serve(box, out_path, exclude=(), stdin=sys.stdin, stdout=sys.stdout):
    specs = tool_specs(box, exclude)

    def reply(mid, result=None, error=None):
        msg = {"jsonrpc": "2.0", "id": mid}
        msg.update({"error": error} if error else {"result": result})
        stdout.write(json.dumps(msg) + "\n")
        stdout.flush()

    def save():
        with open(out_path, "w") as fh:
            json.dump({"created": box.created, "calls": box.calls}, fh)

    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        mid, method = msg.get("id"), msg.get("method")
        if mid is None:
            continue  # notifications need no reply
        if method == "initialize":
            reply(mid, {"protocolVersion": (msg.get("params") or {}).get("protocolVersion", PROTOCOL), "capabilities": {"tools": {}},
                        "serverInfo": {"name": "feedme", "version": "0.1"}})
        elif method == "tools/list":
            reply(mid, {"tools": [s for _, s in specs.values()]})
        elif method == "tools/call":
            p = msg.get("params") or {}
            spec = specs.get(p.get("name"))
            if not spec:
                reply(mid, error={"code": -32602, "message": f"unknown tool {p.get('name')}"})
                continue
            try:
                text = spec[0](**(p.get("arguments") or {}))
            except TypeError as exc:
                text = f"ERROR: bad arguments: {exc}"
            save()
            reply(mid, {"content": [{"type": "text", "text": text}], "isError": text.startswith("ERROR")})
        elif method == "ping":
            reply(mid, {})
        else:
            reply(mid, error={"code": -32601, "message": f"method not found: {method}"})
    save()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--user", required=True)
    ap.add_argument("--qid", type=int, required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--cfg", default="{}")
    ap.add_argument("--exclude", action="append", default=[])
    a = ap.parse_args(argv)
    from .agent import Toolbox
    from .store import Store

    cfg = SimpleNamespace(**{"max_tool_calls": 30, "max_created": 25, "search": "duckduckgo", "allow_private_fetch": False, **json.loads(a.cfg)})
    serve(Toolbox(Store(a.db), a.user, a.qid, cfg), a.out, a.exclude)


if __name__ == "__main__":
    main()
