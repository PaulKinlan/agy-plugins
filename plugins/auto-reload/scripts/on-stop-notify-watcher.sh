#!/usr/bin/env bash
# Wake the auto-reload watcher daemon immediately when an agy turn completes.
# Always emits {} on stdout and exits 0.

set -u

emit_ok() {
  printf '{}\n'
  exit 0
}

trap 'emit_ok' ERR

PAYLOAD="$(cat 2>/dev/null || true)"
FULLY_IDLE="true"
if [ -n "$PAYLOAD" ] && command -v jq >/dev/null 2>&1; then
  FULLY_IDLE="$(printf '%s' "$PAYLOAD" | jq -r '(.fullyIdle // true) | tostring' 2>/dev/null || echo "true")"
fi

if [ "$FULLY_IDLE" != "false" ]; then
  PID_FILE="${HOME}/.gemini/antigravity-cli/cache/auto-reload/daemon.pid"
  if [ -r "$PID_FILE" ]; then
    PID="$(tr -cd '0-9' < "$PID_FILE" 2>/dev/null || true)"
    if [ -n "$PID" ] && kill -0 "$PID" 2>/dev/null; then
      kill -USR1 "$PID" 2>/dev/null || true
    fi
  fi
fi

emit_ok
