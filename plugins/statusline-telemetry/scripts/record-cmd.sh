#!/usr/bin/env bash
# Record shell command lifecycle telemetry for the agy status line.
# Always emits {} on stdout and exits 0 so hooks never block tool calls.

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

CACHE_DIR="${HOME}/.gemini/antigravity-cli/cache/telemetry"
mkdir -p "$CACHE_DIR" 2>/dev/null || emit_ok

# Extract fields in a single jq pass, collapsing newlines so mapfile stays aligned.
mapfile -t FIELDS < <(
  printf '%s' "$PAYLOAD" | jq -r '
    def clean: tostring | gsub("[\\r\\n\\t]+"; " ") | gsub("  +"; " ") | sub("^ "; "") | sub(" $"; "");
    ((.conversationId // "default") | clean),
    ((.cwd // "") | clean),
    ((.toolCall.id // "") | clean),
    ((.toolCall.args.CommandLine // "") | clean | .[0:80]),
    ((.error // "") | clean | .[0:120])
  ' 2>/dev/null || true
)

RAW_CONV_ID="${FIELDS[0]:-default}"
HOOK_CWD="${FIELDS[1]:-}"
TOOL_CALL_ID="${FIELDS[2]:-}"
CMD_PREVIEW="${FIELDS[3]:-}"
HOOK_ERROR="${FIELDS[4]:-}"

SAFE_CONV_ID="$(printf '%s' "$RAW_CONV_ID" | tr -cd 'A-Za-z0-9_-')"
[ -n "$SAFE_CONV_ID" ] || SAFE_CONV_ID="default"

STATE_FILE="${CACHE_DIR}/${SAFE_CONV_ID}.json"
LATEST_FILE="${CACHE_DIR}/latest.json"

NOW_MS="$(date +%s%3N 2>/dev/null || echo 0)"
NOW_LOCAL="$(date +%H:%M:%S 2>/dev/null || echo "00:00:00")"

EXISTING="{}"
if [ -f "$STATE_FILE" ]; then
  if jq -e 'type == "object"' "$STATE_FILE" >/dev/null 2>&1; then
    EXISTING="$(cat "$STATE_FILE" 2>/dev/null || echo "{}")"
  fi
fi

UPDATED=""
case "$MODE" in
  session)
    if [ -f "$STATE_FILE" ] && jq -e 'type == "object"' "$STATE_FILE" >/dev/null 2>&1; then
      UPDATED="$(
        printf '%s' "$EXISTING" | jq \
          --arg conv "$SAFE_CONV_ID" \
          --arg cwd "$HOOK_CWD" \
          --argjson nowMs "$NOW_MS" \
          '{
            conversationId: (.conversationId // $conv),
            sessionStartedAtMs: (.sessionStartedAtMs // $nowMs),
            cwd: (if $cwd != "" then $cwd else (.cwd // "") end),
            commandCount: (.commandCount // 0),
            current: (.current // null),
            last: (.last // null),
            history: (if (.history | type) == "array" then .history else [] end)
          }' 2>/dev/null || true
      )"
    else
      UPDATED="$(
        jq -n \
          --arg conv "$SAFE_CONV_ID" \
          --arg cwd "$HOOK_CWD" \
          --argjson nowMs "$NOW_MS" \
          '{
            conversationId: $conv,
            sessionStartedAtMs: $nowMs,
            cwd: $cwd,
            commandCount: 0,
            current: null,
            last: null,
            history: []
          }' 2>/dev/null || true
      )"
    fi
    ;;

  pre)
    UPDATED="$(
      printf '%s' "$EXISTING" | jq \
        --arg conv "$SAFE_CONV_ID" \
        --arg cwd "$HOOK_CWD" \
        --arg toolId "$TOOL_CALL_ID" \
        --arg cmd "$CMD_PREVIEW" \
        --argjson nowMs "$NOW_MS" \
        --arg nowLocal "$NOW_LOCAL" \
        '{
          conversationId: (.conversationId // $conv),
          sessionStartedAtMs: (.sessionStartedAtMs // $nowMs),
          cwd: (if $cwd != "" then $cwd else (.cwd // "") end),
          commandCount: (.commandCount // 0),
          current: {
            state: "running",
            toolCallId: $toolId,
            command: $cmd,
            cwd: $cwd,
            startedAtMs: $nowMs,
            startedAtLocal: $nowLocal
          },
          last: (.last // null),
          history: (if (.history | type) == "array" then .history else [] end)
        }' 2>/dev/null || true
    )"
    ;;

  post)
    UPDATED="$(
      printf '%s' "$EXISTING" | jq \
        --arg conv "$SAFE_CONV_ID" \
        --arg cwd "$HOOK_CWD" \
        --arg toolId "$TOOL_CALL_ID" \
        --arg cmd "$CMD_PREVIEW" \
        --arg err "$HOOK_ERROR" \
        --argjson nowMs "$NOW_MS" \
        --arg nowLocal "$NOW_LOCAL" \
        '
        (.current // {}) as $cur |
        (if ($cur.startedAtMs | type) == "number" and $cur.startedAtMs > 0 then $cur.startedAtMs else $nowMs end) as $startMs |
        (if ($nowMs - $startMs) >= 0 then ($nowMs - $startMs) else 0 end) as $durMs |
        (if $cmd != "" then $cmd else ($cur.command // "") end) as $effCmd |
        (if $cwd != "" then $cwd else ($cur.cwd // .cwd // "") end) as $effCwd |
        (if $err != "" then "error" else "ok" end) as $status |
        {
          command: $effCmd,
          cwd: $effCwd,
          startedAtMs: $startMs,
          finishedAtMs: $nowMs,
          finishedAtLocal: $nowLocal,
          durationMs: $durMs,
          status: $status,
          error: $err
        } as $lastEntry |
        {
          command: $effCmd,
          finishedAtLocal: $nowLocal,
          durationMs: $durMs,
          status: $status
        } as $histEntry |
        (((if (.history | type) == "array" then .history else [] end) + [$histEntry]) |
          (if length > 20 then .[-20:] else . end)) as $newHist |
        {
          conversationId: (.conversationId // $conv),
          sessionStartedAtMs: (.sessionStartedAtMs // $startMs),
          cwd: $effCwd,
          commandCount: (((.commandCount // 0) | if type == "number" then . else 0 end) + 1),
          current: null,
          last: $lastEntry,
          history: $newHist
        }' 2>/dev/null || true
    )"
    ;;

  *)
    emit_ok
    ;;
esac

if [ -n "$UPDATED" ]; then
  TMP_FILE="$(mktemp "${CACHE_DIR}/.tmp.${SAFE_CONV_ID}.XXXXXX" 2>/dev/null || true)"
  if [ -n "$TMP_FILE" ]; then
    if printf '%s\n' "$UPDATED" > "$TMP_FILE" 2>/dev/null; then
      mv -f "$TMP_FILE" "$STATE_FILE" 2>/dev/null || rm -f "$TMP_FILE" 2>/dev/null || true
    else
      rm -f "$TMP_FILE" 2>/dev/null || true
    fi
  fi

  if [ "$MODE" = "pre" ] || [ "$MODE" = "post" ]; then
    TMP_LATEST="$(mktemp "${CACHE_DIR}/.tmp.latest.XXXXXX" 2>/dev/null || true)"
    if [ -n "$TMP_LATEST" ]; then
      if printf '%s\n' "$UPDATED" > "$TMP_LATEST" 2>/dev/null; then
        mv -f "$TMP_LATEST" "$LATEST_FILE" 2>/dev/null || rm -f "$TMP_LATEST" 2>/dev/null || true
      else
        rm -f "$TMP_LATEST" 2>/dev/null || true
      fi
    fi
  fi
fi

emit_ok
