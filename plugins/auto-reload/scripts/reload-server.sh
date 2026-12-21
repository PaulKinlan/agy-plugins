#!/usr/bin/env bash
# Refresh shell + mise environment and safely restart the shared agy server.
# Set AGY_AUTORELOAD_DRY_RUN=1 to test env resolution without restarting.

set -u

export PATH="${HOME}/.local/bin:${PATH:-/usr/local/bin:/usr/bin:/bin}"

REASON="${1:-manual}"
CACHE_DIR="${HOME}/.gemini/antigravity-cli/cache/auto-reload"
STATE_FILE="${CACHE_DIR}/state.json"
LOG_FILE="${CACHE_DIR}/daemon.log"
CONF_FILE="${HOME}/.gemini/antigravity-cli/auto-reload.conf"
DRY_RUN="${AGY_AUTORELOAD_DRY_RUN:-0}"

mkdir -p "$CACHE_DIR" 2>/dev/null || true

log_msg() {
  local line
  line="[$(date '+%Y-%m-%d %H:%M:%S')] $*"
  printf '%s\n' "$line" >> "$LOG_FILE" 2>/dev/null || true
  printf '%s\n' "$line"
}

# Defaults (can be overridden safely in ~/.gemini/antigravity-cli/auto-reload.conf)
SOURCE_DOT_ENV="false"
NOTIFY="true"

if [ -r "$CONF_FILE" ]; then
  while IFS= read -r raw_line || [ -n "$raw_line" ]; do
    line="${raw_line%%#*}"
    line="$(printf '%s' "$line" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')"
    [ -z "$line" ] && continue
    [[ "$line" == *=* ]] || continue
    key="${line%%=*}"
    val="${line#*=}"
    key="$(printf '%s' "$key" | sed -e 's/[[:space:]]*$//')"
    val="$(printf '%s' "$val" | sed -e 's/^[[:space:]]*//' -e 's/^"//' -e 's/"$//' -e "s/^'//" -e "s/'$//")"
    case "$key" in
      SOURCE_DOT_ENV) SOURCE_DOT_ENV="$val" ;;
      NOTIFY)         NOTIFY="$val" ;;
    esac
  done < "$CONF_FILE"
fi

if [ "$DRY_RUN" != "1" ]; then
  STATUS_OUT="$(timeout 5 agy server status 2>&1 || true)"
  if ! printf '%s' "$STATUS_OUT" | grep -q 'Status: running'; then
    log_msg "skip reload (${REASON}): agy server not running"
    exit 0
  fi
fi

log_msg "reloading agy server (reason=${REASON}, dry_run=${DRY_RUN})"

AUTORELOAD_REASON="$REASON" \
AUTORELOAD_DRY_RUN="$DRY_RUN" \
AUTORELOAD_SOURCE_DOT_ENV="$SOURCE_DOT_ENV" \
bash -lic '
  set -u

  load_env_file() {
    local file="$1"
    [ -r "$file" ] || return 0
    while IFS= read -r raw_line || [ -n "$raw_line" ]; do
      # Skip blank lines and full-line comments
      local trimmed="${raw_line#"${raw_line%%[![:space:]]*}"}"
      [ -z "$trimmed" ] && continue
      [[ "$trimmed" == \#* ]] && continue
      [[ "$trimmed" == export[[:space:]]* ]] && trimmed="${trimmed#export }"
      trimmed="${trimmed#"${trimmed%%[![:space:]]*}"}"
      [[ "$trimmed" == *=* ]] || continue
      local k="${trimmed%%=*}"
      local v="${trimmed#*=}"
      [[ "$k" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue
      # Strip matching surrounding quotes without eval
      if [[ "$v" == \"*\" ]] && [ "${#v}" -ge 2 ]; then
        v="${v:1:${#v}-2}"
      elif [[ "$v" == '\''*'\'' ]] && [ "${#v}" -ge 2 ]; then
        v="${v:1:${#v}-2}"
      fi
      export "${k}=${v}"
    done < "$file"
  }

  # Load systemd environment.d files safely
  if [ -d "${HOME}/.config/environment.d" ]; then
    for cf in "${HOME}/.config/environment.d"/*.conf; do
      [ -r "$cf" ] && load_env_file "$cf"
    done
  fi

  # Opt-in ~/.env loading (never prints values)
  if [ "${AUTORELOAD_SOURCE_DOT_ENV:-false}" = "true" ] && [ -r "${HOME}/.env" ]; then
    load_env_file "${HOME}/.env"
  fi

  # Refresh mise shims and environment so newly installed tools (e.g. cf) are visible
  if command -v mise >/dev/null 2>&1; then
    mise reshim >/dev/null 2>&1 || true
    eval "$(mise env -s bash 2>/dev/null || true)"
  fi

  if [ "${AUTORELOAD_DRY_RUN:-0}" = "1" ]; then
    PATH_COUNT="$(printf "%s" "$PATH" | tr ":" "\n" | wc -l | tr -d " ")"
    printf "[DRY-RUN] reason=%s\n" "${AUTORELOAD_REASON:-manual}"
    printf "[DRY-RUN] agy=%s\n" "$(command -v agy || echo missing)"
    printf "[DRY-RUN] cf=%s\n" "$(command -v cf || echo missing)"
    printf "[DRY-RUN] mise=%s\n" "$(command -v mise || echo missing)"
    printf "[DRY-RUN] PATH_entries=%s\n" "$PATH_COUNT"
    printf "[DRY-RUN] source_dot_env=%s\n" "${AUTORELOAD_SOURCE_DOT_ENV:-false}"
    printf "[DRY-RUN] would run: agy server restart --wait\n"
    exit 0
  fi

  agy server restart --wait
' </dev/null
RC=$?

NOW_ISO="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
if [ "$DRY_RUN" != "1" ]; then
  if command -v jq >/dev/null 2>&1; then
    TMP_STATE="$(mktemp "${CACHE_DIR}/.tmp.state.XXXXXX" 2>/dev/null || true)"
    if [ -n "$TMP_STATE" ]; then
      if jq -n \
        --arg at "$NOW_ISO" \
        --arg reason "$REASON" \
        --argjson rc "$RC" \
        '{lastReloadAt: $at, lastReason: $reason, lastExitCode: $rc, pending: false, pendingReason: ""}' \
        > "$TMP_STATE" 2>/dev/null; then
        mv -f "$TMP_STATE" "$STATE_FILE" 2>/dev/null || rm -f "$TMP_STATE" 2>/dev/null || true
      else
        rm -f "$TMP_STATE" 2>/dev/null || true
      fi
    fi
  fi

  if [ "$RC" -eq 0 ]; then
    log_msg "reload succeeded (reason=${REASON})"
    if [ "$NOTIFY" != "false" ] && command -v notify-send >/dev/null 2>&1; then
      notify-send -a "Antigravity" -u low "agy server reloaded" "Trigger: ${REASON}" >/dev/null 2>&1 || true
    fi
  else
    log_msg "reload failed rc=${RC} (reason=${REASON})"
    if [ "$NOTIFY" != "false" ] && command -v notify-send >/dev/null 2>&1; then
      notify-send -a "Antigravity" -u critical "agy server reload failed" "rc=${RC}, trigger: ${REASON}" >/dev/null 2>&1 || true
    fi
  fi
fi

exit "$RC"
