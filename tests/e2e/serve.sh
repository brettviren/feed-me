#!/bin/bash
# Start or stop the throwaway server the browser check talks to (port 8765, the "ann" fodder).
cd "$(dirname "$0")/../.."
LOG="${TMPDIR:-/tmp}/feed-me-e2e-server.log"
case "$1" in
  start) nohup uv run feed-me web --jsonl tests/fodder/data/ann.jsonl --port 8765 >"$LOG" 2>&1 & sleep 2 ;;
  stop) pkill -f "[f]eed-me web --jsonl tests/fodder/data/ann.jsonl --port 8765"; sleep 0.5 ;;
esac
