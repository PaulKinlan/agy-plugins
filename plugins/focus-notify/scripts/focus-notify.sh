#!/usr/bin/env bash
# Focus-aware desktop notifications for Hyprland/Linux.
# Only notifies when agy finishes a long turn or errors while unfocused.
# Always emits {} on stdout and exits 0.

set -u

emit_ok() {
  printf '{}\n'
  exit 0
}

trap 'emit_ok' ERR

MODE="${1:-}"
[ -n "$MODE" ] || emit_ok
command -v jq >/dev/null 2>&1 || emit_ok

PAYLOAD="$(cat 2>/dev/null || true)"
[ -n "$PAYLOAD" ] || emit_ok

CACHE_DIR="${HOME}/.gemini/antigravity-cli/cache/notify"
mkdir -p "$CACHE_DIR" 2>/dev/null || emit_ok

mapfile -t FIELDS < <(
  printf '%s' "$PAYLOAD" | jq -r '
    def clean: tostring | gsub("[\\r\\n\\t]+"; " ");
    ((.conversationId // "default") | clean),
    ((.cwd // "") | clean),
    ((.invocationNum // 0) | tostring),
    ((.terminationReason // "") | clean)
  ' 2>/dev/null || true
)

RAW_CONV="${FIELDS[0]:-default}"
HOOK_CWD="${FIELDS[1]:-}"
INV_NUM="${FIELDS[2]:-0}"; INV_NUM="${INV_NUM%%.*}"
TERM_REASON="${FIELDS[3]:-}"
[[ "$INV_NUM" =~ ^[0-9]+$ ]] || INV_NUM=0

SAFE_CONV="$(printf '%s' "$RAW_CONV" | tr -cd 'A-Za-z0-9_-')"
[ -n "$SAFE_CONV" ] || SAFE_CONV="default"
STATE_FILE="${CACHE_DIR}/${SAFE_CONV}.json"
NOW_MS="$(date +%s%3N 2>/dev/null || echo 0)"

is_agy_focused() {
  [ "${AGY_NOTIFY_FORCE:-0}" = "1" ] && return 1
  command -v hyprctl >/dev/null 2>&1 || return 1

  local win_json
  win_json="$(timeout 1 hyprctl activewindow -j 2>/dev/null || true)"
  [ -n "$win_json" ] || return 1

  mapfile -t WFIELDS < <(
    printf '%s' "$win_json" | jq -r '
      def clean: tostring | gsub("[\\r\\n\\t]+"; " ");
      ((.pid // 0) | tostring),
      ((.class // "") | clean),
      ((.title // "") | clean)
    ' 2>/dev/null || true
  )

  local win_pid="${WFIELDS[0]:-0}"; win_pid="${win_pid%%.*}"
  local win_class="${WFIELDS[1]:-}"
  local win_title="${WFIELDS[2]:-}"

  # Walk parent PIDs from this hook process up to 20 levels.
  if [[ "$win_pid" =~ ^[0-9]+$ ]] && [ "$win_pid" -gt 0 ]; then
    local cur="$$"
    local depth=0
    while [ "$depth" -lt 20 ] && [ "$cur" -gt 1 ]; do
      if [ "$cur" -eq "$win_pid" ]; then
        return 0
      fi
      if [ -r "/proc/${cur}/stat" ]; then
        local ppid
        ppid="$(awk '{print $4}' "/proc/${cur}/stat" 2>/dev/null || echo 0)"
        [[ "$ppid" =~ ^[0-9]+$ ]] || break
        [ "$ppid" -eq "$cur" ] && break
        cur="$ppid"
      else
        break
      fi
      depth=$((depth + 1))
    done
  fi

  # Fallback for shared agy server daemon: terminal class + agy window title.
  local class_lc
  class_lc="$(printf '%s' "$win_class" | tr '[:upper:]' '[:lower:]')"
  case "$class_lc" in
    *herdr*|*ghostty*|*kitty*|*alacritty*|*foot*|*wezterm*)
      if [[ "$win_title" == *"— agy"* ]]; then
        return 0
      fi
      ;;
  esac

  return 1
}

format_dur() {
  local s="${1:-0}"
  [[ "$s" =~ ^[0-9]+$ ]] || s=0
  if [ "$s" -lt 60 ]; then
    printf '%ds' "$s"
  else
    printf '%dm%02ds' "$((s / 60))" "$((s % 60))"
  fi
}

case "$MODE" in
  turn-start)
    if [ "$INV_NUM" -eq 0 ]; then
      JSON="$(jq -n --argjson t "$NOW_MS" --arg cwd "$HOOK_CWD" '{"turnStartedAtMs": $t, "cwd": $cwd}' 2>/dev/null || true)"
      if [ -n "$JSON" ]; then
        TMP="$(mktemp "${CACHE_DIR}/.tmp.${SAFE_CONV}.XXXXXX" 2>/dev/null || true)"
        if [ -n "$TMP" ]; then
          if printf '%s\n' "$JSON" > "$TMP" 2>/dev/null; then
            mv -f "$TMP" "$STATE_FILE" 2>/dev/null || rm -f "$TMP" 2>/dev/null || true
          else
            rm -f "$TMP" 2>/dev/null || true
          fi
        fi
      fi
    fi
    emit_ok
    ;;

  stop)
    [ "$TERM_REASON" = "USER_CANCELED" ] && emit_ok

    START_MS=0
    STATE_CWD=""
    if [ -f "$STATE_FILE" ]; then
      mapfile -t SFIELDS < <(
        jq -r '
          ((.turnStartedAtMs // 0) | tostring),
          ((.cwd // "") | tostring)
        ' "$STATE_FILE" 2>/dev/null || true
      )
      START_MS="${SFIELDS[0]:-0}"; START_MS="${START_MS%%.*}"
      STATE_CWD="${SFIELDS[1]:-}"
    fi
    [[ "$START_MS" =~ ^[0-9]+$ ]] || START_MS=0

    ELAPSED_SEC=0
    if [ "$START_MS" -gt 0 ] && [ "$NOW_MS" -ge "$START_MS" ]; then
      ELAPSED_SEC=$(((NOW_MS - START_MS) / 1000))
    fi

    MIN_SEC="${AGY_NOTIFY_MIN_SECONDS:-15}"
    [[ "$MIN_SEC" =~ ^[0-9]+$ ]] || MIN_SEC=15

    ALERT=0
    URGENCY="normal"
    if [ "$TERM_REASON" = "ERROR" ] || [ "$TERM_REASON" = "MAX_INVOCATIONS" ]; then
      ALERT=1
      URGENCY="critical"
    elif [ "$ELAPSED_SEC" -ge "$MIN_SEC" ]; then
      ALERT=1
    fi

    [ "$ALERT" -eq 1 ] || emit_ok
    is_agy_focused && emit_ok

    DIR_NAME="$(basename "${HOOK_CWD:-${STATE_CWD:-agy}}")"
    [ -n "$DIR_NAME" ] || DIR_NAME="agy"

    if [ "$TERM_REASON" = "ERROR" ]; then
      TITLE="agy error (${DIR_NAME})"
      BODY="Turn stopped with an error ($(format_dur "$ELAPSED_SEC"))"
    elif [ "$TERM_REASON" = "MAX_INVOCATIONS" ]; then
      TITLE="agy paused (${DIR_NAME})"
      BODY="Stopped: ${TERM_REASON} ($(format_dur "$ELAPSED_SEC"))"
    else
      TITLE="agy finished (${DIR_NAME})"
      BODY="Done in $(format_dur "$ELAPSED_SEC")"
    fi

    if [ "${AGY_NOTIFY_DRY_RUN:-0}" = "1" ]; then
      printf '[DRY-RUN] urgency=%s title=%s body=%s\n' "$URGENCY" "$TITLE" "$BODY" >&2
    elif command -v notify-send >/dev/null 2>&1; then
      notify-send -a "Antigravity" -u "$URGENCY" "$TITLE" "$BODY" >/dev/null 2>&1 || true
    fi

    emit_ok
    ;;

  *)
    emit_ok
    ;;
esac
