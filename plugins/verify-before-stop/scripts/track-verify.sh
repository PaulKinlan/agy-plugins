#!/usr/bin/env bash
# Track code edits vs passing verification commands; nudge once on Stop.
# Always emits valid protojson on stdout and exits 0.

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

CACHE_DIR="${HOME}/.gemini/antigravity-cli/cache/verify"
mkdir -p "$CACHE_DIR" 2>/dev/null || emit_ok

mapfile -t FIELDS < <(
  printf '%s' "$PAYLOAD" | jq -r '
    def clean: tostring | gsub("[\\r\\n\\t]+"; " ");
    ((.conversationId // "default") | clean),
    ((.cwd // "") | clean),
    ((.toolCall.args.Path // "") | clean),
    ((.toolCall.args.CommandLine // "") | clean),
    ((.error // "") | clean),
    ((.continuationActive // false) | tostring),
    ((.terminationReason // "") | clean),
    ((.fullyIdle // true) | tostring)
  ' 2>/dev/null || true
)

RAW_CONV="${FIELDS[0]:-default}"
HOOK_CWD="${FIELDS[1]:-}"
FILE_PATH="${FIELDS[2]:-}"
CMD_LINE="${FIELDS[3]:-}"
HOOK_ERR="${FIELDS[4]:-}"
CONT_ACTIVE="${FIELDS[5]:-false}"
TERM_REASON="${FIELDS[6]:-}"
FULLY_IDLE="${FIELDS[7]:-true}"

SAFE_CONV="$(printf '%s' "$RAW_CONV" | tr -cd 'A-Za-z0-9_-')"
[ -n "$SAFE_CONV" ] || SAFE_CONV="default"
STATE_FILE="${CACHE_DIR}/${SAFE_CONV}.json"
NOW_MS="$(date +%s%3N 2>/dev/null || echo 0)"

write_state() {
  local json="$1"
  [ -n "$json" ] || return 0
  local tmp
  tmp="$(mktemp "${CACHE_DIR}/.tmp.${SAFE_CONV}.XXXXXX" 2>/dev/null || true)"
  [ -n "$tmp" ] || return 0
  if printf '%s\n' "$json" > "$tmp" 2>/dev/null; then
    mv -f "$tmp" "$STATE_FILE" 2>/dev/null || rm -f "$tmp" 2>/dev/null || true
  else
    rm -f "$tmp" 2>/dev/null || true
  fi
}

EXISTING='{"lastEditAtMs":0,"lastVerifiedAtMs":0,"cwd":"","editedFiles":[]}'
if [ -f "$STATE_FILE" ] && jq -e 'type == "object"' "$STATE_FILE" >/dev/null 2>&1; then
  EXISTING="$(cat "$STATE_FILE" 2>/dev/null || printf '%s' "$EXISTING")"
fi

case "$MODE" in
  edit)
    [ -z "$HOOK_ERR" ] || emit_ok
    [ -n "$FILE_PATH" ] || emit_ok
    case "$FILE_PATH" in
      */.gemini/*) emit_ok ;;
    esac
    EXT="${FILE_PATH##*.}"
    EXT_LOWER="$(printf '%s' "$EXT" | tr '[:upper:]' '[:lower:]')"
    case "$EXT_LOWER" in
      ts|tsx|js|jsx|mjs|cjs|py|rs|go|c|cc|cpp|h|hpp|java|kt|rb|php|cs|swift|sh|bash|sql|svelte|vue)
        ;;
      *)
        emit_ok
        ;;
    esac
    BASE="$(basename "$FILE_PATH")"
    UPDATED="$(
      printf '%s' "$EXISTING" | jq \
        --argjson now "$NOW_MS" \
        --arg cwd "$HOOK_CWD" \
        --arg base "$BASE" \
        '{
          lastEditAtMs: $now,
          lastVerifiedAtMs: (.lastVerifiedAtMs // 0),
          cwd: (if $cwd != "" then $cwd else (.cwd // "") end),
          editedFiles: (((.editedFiles // []) + [$base]) | unique | if length > 8 then .[-8:] else . end)
        }' 2>/dev/null || true
    )"
    write_state "$UPDATED"
    emit_ok
    ;;

  cmd)
    [ -z "$HOOK_ERR" ] || emit_ok
    [ -n "$CMD_LINE" ] || emit_ok
    VERIFY_RE='(^|[^A-Za-z0-9_])(test|vitest|jest|mocha|pytest|unittest|mypy|pyright|ruff|tsc|eslint|biome|shellcheck)([^A-Za-z0-9_]|$)|cargo[[:space:]]+(test|check|clippy|build)|go[[:space:]]+(test|vet|build)|(npm|pnpm|yarn|bun)[[:space:]]+(test|run[[:space:]]+(test|build|check|lint|typecheck))|make[[:space:]]+(test|check|build)|bash[[:space:]]+-n|agy[[:space:]]+plugin[[:space:]]+validate'
    if printf '%s' "$CMD_LINE" | grep -Eiq "$VERIFY_RE"; then
      UPDATED="$(
        printf '%s' "$EXISTING" | jq \
          --argjson now "$NOW_MS" \
          --arg cwd "$HOOK_CWD" \
          '{
            lastEditAtMs: (.lastEditAtMs // 0),
            lastVerifiedAtMs: $now,
            cwd: (if $cwd != "" then $cwd else (.cwd // "") end),
            editedFiles: []
          }' 2>/dev/null || true
      )"
      write_state "$UPDATED"
    fi
    emit_ok
    ;;

  stop)
    [ "$CONT_ACTIVE" = "true" ] && emit_ok
    [ "$TERM_REASON" = "NO_TOOL_CALL" ] || emit_ok
    [ "$FULLY_IDLE" = "false" ] && emit_ok
    [ -f "$STATE_FILE" ] || emit_ok
    [ -n "$HOOK_CWD" ] && [ -f "${HOOK_CWD}/.no-verify-stop" ] && emit_ok

    mapfile -t SFIELDS < <(
      jq -r '
        ((.lastEditAtMs // 0) | tostring),
        ((.lastVerifiedAtMs // 0) | tostring),
        ((.cwd // "") | tostring),
        ((.editedFiles // []) | join(", "))
      ' "$STATE_FILE" 2>/dev/null || true
    )

    LAST_EDIT="${SFIELDS[0]:-0}"; LAST_EDIT="${LAST_EDIT%%.*}"
    LAST_VER="${SFIELDS[1]:-0}"; LAST_VER="${LAST_VER%%.*}"
    STATE_CWD="${SFIELDS[2]:-}"
    EDITED_LIST="${SFIELDS[3]:-}"

    [[ "$LAST_EDIT" =~ ^[0-9]+$ ]] || LAST_EDIT=0
    [[ "$LAST_VER" =~ ^[0-9]+$ ]] || LAST_VER=0

    [ "$LAST_EDIT" -gt 0 ] || emit_ok
    [ "$LAST_EDIT" -gt "$LAST_VER" ] || emit_ok

    CHECK_DIR="${HOOK_CWD:-$STATE_CWD}"
    [ -n "$CHECK_DIR" ] && [ -f "${CHECK_DIR}/.no-verify-stop" ] && emit_ok

    HINT="relevant test/lint/syntax check"
    if [ -n "$CHECK_DIR" ] && [ -d "$CHECK_DIR" ]; then
      if [ -f "${CHECK_DIR}/package.json" ]; then
        SCRIPTS="$(jq -r '.scripts // {} | keys | map(select(. == "test" or . == "typecheck" or . == "build" or . == "lint" or . == "check")) | join("/")' "${CHECK_DIR}/package.json" 2>/dev/null || true)"
        if [ -n "$SCRIPTS" ]; then
          HINT="package.json scripts (${SCRIPTS})"
        else
          HINT="npm test or typecheck/build"
        fi
      elif [ -f "${CHECK_DIR}/Cargo.toml" ]; then
        HINT="cargo test / cargo check"
      elif [ -f "${CHECK_DIR}/pyproject.toml" ] || [ -f "${CHECK_DIR}/pytest.ini" ]; then
        HINT="pytest (or python3 -m py_compile)"
      elif [ -f "${CHECK_DIR}/go.mod" ]; then
        HINT="go test ./..."
      elif [ -f "${CHECK_DIR}/Makefile" ]; then
        HINT="make test"
      fi
    fi

    FILES_STR=""
    [ -n "$EDITED_LIST" ] && FILES_STR=" (${EDITED_LIST})"
    REASON="Code files were edited${FILES_STR} without a passing verification command afterward. Please run ${HINT} to verify your changes (or explain briefly if verification is intentionally skipped)."
    jq -n --arg reason "$REASON" '{"decision": "continue", "reason": $reason}' 2>/dev/null || emit_ok
    ;;

  *)
    emit_ok
    ;;
esac
