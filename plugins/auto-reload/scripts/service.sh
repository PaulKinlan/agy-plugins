#!/usr/bin/env bash
# Manage the agy-auto-reload systemd user service and pause/resume state.

set -euo pipefail

UNIT_NAME="agy-auto-reload.service"
UNIT_DIR="${HOME}/.config/systemd/user"
UNIT_FILE="${UNIT_DIR}/${UNIT_NAME}"
PLUGIN_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DAEMON_SCRIPT="${PLUGIN_DIR}/scripts/watch-daemon.py"
RELOAD_SCRIPT="${PLUGIN_DIR}/scripts/reload-server.sh"
CACHE_DIR="${HOME}/.gemini/antigravity-cli/cache/auto-reload"
STATE_FILE="${CACHE_DIR}/state.json"
PAUSED_FILE="${CACHE_DIR}/paused"
TRIGGER_FILE="${CACHE_DIR}/trigger"
PID_FILE="${CACHE_DIR}/daemon.pid"

cmd="${1:-status}"
mkdir -p "$CACHE_DIR"

case "$cmd" in
  install)
    mkdir -p "$UNIT_DIR"
    cat > "$UNIT_FILE" <<EOF
[Unit]
Description=Antigravity (agy) auto-reload watcher daemon
After=default.target

[Service]
Type=simple
ExecStart=/usr/bin/env python3 ${DAEMON_SCRIPT}
Environment=PATH=${HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
EOF
    systemctl --user daemon-reload
    systemctl --user enable --now "$UNIT_NAME"
    printf 'Installed and started %s\n' "$UNIT_NAME"
    ;;
  start|stop|restart)
    systemctl --user "$cmd" "$UNIT_NAME"
    ;;
  status)
    systemctl --user status "$UNIT_NAME" --no-pager || true
    echo "---"
    if [ -f "$PAUSED_FILE" ]; then
      echo "Paused: YES (remove with: service.sh resume)"
    else
      echo "Paused: NO"
    fi
    if [ -f "$STATE_FILE" ]; then
      cat "$STATE_FILE"
    else
      echo "(no state.json yet)"
    fi
    ;;
  logs)
    journalctl --user -u "$UNIT_NAME" -n 40 --no-pager
    ;;
  pause)
    touch "$PAUSED_FILE"
    echo "Paused auto-reload watcher."
    ;;
  resume)
    rm -f "$PAUSED_FILE"
    echo "Resumed auto-reload watcher."
    ;;
  queue-reload)
    REASON="${2:-slash:/reload}"
    if [ "${AGY_AUTORELOAD_DRY_RUN:-0}" = "1" ]; then
      echo "[DRY-RUN] would queue reload via watcher or systemd-run (reason: ${REASON})"
      exit 0
    fi
    if systemctl --user is-active --quiet "$UNIT_NAME" && [ -r "$PID_FILE" ]; then
      PID="$(tr -cd '0-9' < "$PID_FILE" 2>/dev/null || true)"
      if [ -n "$PID" ] && kill -0 "$PID" 2>/dev/null; then
        TMP_TRIG="$(mktemp "${CACHE_DIR}/.tmp.trigger.XXXXXX")"
        printf '%s\n' "$REASON" > "$TMP_TRIG"
        mv -f "$TMP_TRIG" "$TRIGGER_FILE"
        kill -USR1 "$PID" 2>/dev/null || true
        echo "Queued reload (${REASON}) — agy-auto-reload.service will restart agy server as soon as active turns finish."
        exit 0
      fi
    fi
    systemd-run --user --collect --unit="agy-reload-$(date +%s)" bash -c 'sleep 2 && exec "$1" "$2"' _ "$RELOAD_SCRIPT" "$REASON" >/dev/null
    echo "Scheduled detached reload (${REASON}) via systemd-run — agy server will restart cleanly once idle."
    ;;
  reload-now)
    shift || true
    exec "$RELOAD_SCRIPT" "${1:-manual}"
    ;;
  uninstall)
    systemctl --user disable --now "$UNIT_NAME" 2>/dev/null || true
    rm -f "$UNIT_FILE"
    systemctl --user daemon-reload
    echo "Uninstalled $UNIT_NAME"
    ;;
  *)
    echo "Usage: $0 {install|start|stop|restart|status|logs|pause|resume|queue-reload|reload-now|uninstall}" >&2
    exit 1
    ;;
esac
