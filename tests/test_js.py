"""The PWA's DOM-free JavaScript, run by Node's built-in test runner (``tests/js/*.test.mjs``).  Skipped where Node is not installed:
Node is a development tool only, and nothing needs it to run or install feed-me (docs/design/pwa.md 4.3)."""

import shutil
import subprocess
from pathlib import Path

import pytest

JS = Path(__file__).parent / "js"


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_node_tests_pass():
    files = sorted(str(p) for p in JS.glob("*.test.mjs"))
    done = subprocess.run(["node", "--test", *files], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-2000:]
