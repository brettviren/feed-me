"""The claude-code backend, tested with a fake `claude` executable that speaks MCP to our tool server."""
import json
import stat
import sys

import pytest

from feed_me import claude_code, config, jobs
from feed_me.mcp_tools import serve  # noqa: F401  (import check)

FAKE = r'''#!{python}
import json, subprocess, sys
argv = sys.argv[1:]
open({argfile!r}, "w").write(json.dumps({{"argv": argv, "stdin": sys.stdin.read()}}))
if "--fail" in argv or {fail!r}:
    print(json.dumps({{"is_error": True, "result": "Not logged in"}})); sys.exit(1)
mcp = argv[argv.index("--mcp-config") + 1] if "--mcp-config" in argv else None
if mcp is None:  # plain text call
    print(json.dumps({{"result": {text_result!r}, "is_error": False}})); sys.exit(0)
srv = json.load(open(mcp))["mcpServers"]["feedme"]
p = subprocess.Popen([srv["command"], *srv["args"]], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
n = [0]
def rpc(method, params=None):
    n[0] += 1
    p.stdin.write(json.dumps({{"jsonrpc": "2.0", "id": n[0], "method": method, "params": params or {{}}}}) + "\n"); p.stdin.flush()
    return json.loads(p.stdout.readline())["result"]
rpc("initialize", {{"protocolVersion": "2025-06-18", "capabilities": {{}}, "clientInfo": {{"name": "fake", "version": "0"}}}})
p.stdin.write(json.dumps({{"jsonrpc": "2.0", "method": "notifications/initialized"}}) + "\n")
tools = {{t["name"]: t for t in rpc("tools/list")["tools"]}}
found = json.loads(rpc("tools/call", {{"name": "find_recipes", "arguments": {{"cuisine": "greek", "diet": "vegan"}}}})["content"][0]["text"])
ids = [r["id"] for r in found][:2]
res = rpc("tools/call", {{"name": "create_meal", "arguments": {{"name": "Fake Greek", "recipe_ids": ids}}}})
bad = rpc("tools/call", {{"name": "create_meal", "arguments": {{"name": "x", "recipe_ids": ["nope"]}}}})
p.stdin.close(); p.wait()
print(json.dumps({{"result": "made it; tools=" + ",".join(sorted(tools)) + "; bad_is_error=" + str(bad["isError"]), "is_error": False, "num_turns": 4, "total_cost_usd": 0.001,
                  "modelUsage": {{"claude-haiku": {{}}}}}}))
'''


@pytest.fixture
def fake(tmp_path, cfg):
    def make(fail=False, text_result='{"name": "Pasta", "ingredients": [], "steps": []}'):
        script = tmp_path / "fakeclaude"
        argfile = tmp_path / "args.json"
        script.write_text(FAKE.format(python=sys.executable, argfile=str(argfile), fail=fail, text_result=text_result))
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
        cfg.backend, cfg.claude_command = "claude-code", str(script)
        return argfile
    return make


def test_config_backend_validation(tmp_path):
    f = tmp_path / "c.toml"
    f.write_text('[queue]\nbackend = "claude-code"\nclaude_model = "haiku"\n')
    c = config.load(f)
    assert c.backend == "claude-code" and c.claude_model == "haiku"
    f.write_text('[queue]\nbackend = "bogus"\n')
    with pytest.raises(ValueError):
        config.load(f)


def test_directive_runs_through_claude_code_and_mcp(store, cfg, fake):
    argfile = fake()
    store.add_user("ann")
    store.enqueue("ann", "directive", {"text": "a greek vegan meal"})
    done = jobs.run_pending(store, cfg=cfg)
    assert done[0]["status"] == "done", store.queue_items()[0]["error"]
    res = store.queue_items()[0]["result"]
    assert "made it" in res["summary"] and "bad_is_error=True" in res["summary"]
    assert "create_recipe" in res["summary"] and "web_search" not in res["summary"]  # Claude's own WebSearch replaces ours
    assert res["created"][0]["type"] == "meal" and res["tool_calls"] >= 3
    assert store.entities_of("ann", ["meal"])[0]["name"] == "Fake Greek"
    got = json.loads(argfile.read_text())
    argv = got["argv"]
    assert "-p" in argv and argv[argv.index("--model") + 1] == "sonnet"
    assert argv[argv.index("--tools") + 1] == "WebSearch" and "--strict-mcp-config" in argv
    allowed = argv[argv.index("--allowedTools") + 1].split(",")
    assert "WebSearch" in allowed and "mcp__feedme__create_meal" in allowed and not any(a in ("Bash", "Read", "Write", "Edit", "WebFetch") for a in allowed)
    assert argv[argv.index("--permission-mode") + 1] == "dontAsk"
    assert "a greek vegan meal" in got["stdin"]


def test_text_imports_use_claude_code_too(store, cfg, fake):
    fake(text_result='sure {"name": "Pasta", "portions": 2, "ingredients": [{"name": "flour", "qty": 1, "unit": "cup"}], "steps": [{"text": "Mix"}]}')
    store.add_user("ann")
    store.enqueue("ann", "text", {"text": "pasta: mix flour"})
    done = jobs.run_pending(store, cfg=cfg)
    assert done[0]["status"] == "done", store.queue_items()[0]["error"]
    assert store.entities_of("ann", ["recipe"])[0]["name"] == "Pasta"


def test_claude_failures_are_reported_on_the_queue_item(store, cfg, fake):
    fake(fail=True)
    store.add_user("ann")
    store.enqueue("ann", "directive", {"text": "x"})
    jobs.run_pending(store, cfg=cfg)
    item = store.queue_items()[0]
    assert item["status"] == "failed" and "Not logged in" in item["error"]
    cfg.claude_command = "definitely-not-installed-claude"
    store.enqueue("ann", "directive", {"text": "x"})
    jobs.run_pending(store, cfg=cfg)
    assert "cannot find" in store.queue_items()[0]["error"]


def test_mcp_server_handles_protocol_edge_cases(store):
    import io

    from feed_me.agent import Toolbox

    store.add_user("ann")
    out = io.StringIO()
    box = Toolbox(store, "ann", 1)
    lines = [json.dumps(m) for m in [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "rm_rf", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "find_recipes", "arguments": {"bogus": 1}}},
        {"jsonrpc": "2.0", "id": 4, "method": "nonsense"},
    ]] + ["not json"]
    import tempfile, os
    with tempfile.TemporaryDirectory() as d:
        serve(box, os.path.join(d, "o.json"), exclude=("web_search",), stdin=io.StringIO("\n".join(lines) + "\n"), stdout=out)
    replies = [json.loads(x) for x in out.getvalue().splitlines()]
    assert replies[0]["result"]["protocolVersion"] == "2025-03-26"
    assert replies[1]["error"]["code"] == -32602
    assert replies[2]["result"]["isError"] and "bad arguments" in replies[2]["result"]["content"][0]["text"]
    assert replies[3]["error"]["code"] == -32601
