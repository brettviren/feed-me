#!/bin/bash
# Start or stop the throwaway hub the network browser checks talk to (port 8767).  `start` seeds it and prints the first admin code for "ann".
cd "$(dirname "$0")/../.."
DB="${TMPDIR:-/tmp}/feed-me-e2e-hub.db"
case "$1" in
  start) rm -f "$DB" "$DB.secret" "$DB-wal" "$DB-shm"; uv run python tests/e2e/seed_hub.py "$DB" > "$DB.code" || exit 1
         nohup uv run feed-me hub --db "$DB" --port 8767 > "${TMPDIR:-/tmp}/feed-me-e2e-hub.log" 2>&1 & sleep 3; cat "$DB.code" ;;
  invite) uv run feed-me user invite "$2" --db "$DB" 2>&1 | grep -oE "[A-Z0-9]{5}-[A-Z0-9]{5}" | head -1 ;;
  offer|revoke) uv run python tests/e2e/seed_hub.py "$DB" "$1" "$2" ;;
  stop) pkill -f "[f]eed-me hub --db" ; sleep 0.5 ;;
esac
