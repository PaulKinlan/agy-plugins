#!/usr/bin/env bash
# Single-line plain-text terminal window title for Antigravity CLI (agy).
# Output: [STATE] <dir> (<branch>) — agy

set -u

PAYLOAD="$(cat 2>/dev/null || true)"
[ -n "$PAYLOAD" ] || PAYLOAD='{}'

mapfile -t FIELDS < <(
  printf '%s' "$PAYLOAD" | jq -r '
    def clean: tostring | gsub("[\\r\\n\\t]+"; " ");
    ((.agent_state // "idle") | clean),
    ((.workspace.current_dir // .cwd // "") | clean),
    ((.vcs.branch // "") | clean),
    ((.tool_confirmation_pending // false) | clean)
  ' 2>/dev/null || printf 'idle\n\n\nfalse\n'
)

STATE="${FIELDS[0]:-idle}"
DIR="${FIELDS[1]:-}"
BRANCH="${FIELDS[2]:-}"
CONFIRM="${FIELDS[3]:-false}"

if [ "$CONFIRM" = "true" ]; then
  LABEL="CONFIRM"
else
  case "$STATE" in
    idle)           LABEL="READY" ;;
    working)        LABEL="WORKING" ;;
    tool_use)       LABEL="TOOL" ;;
    thinking)       LABEL="THINKING" ;;
    reviewing)      LABEL="REVIEW" ;;
    authenticating) LABEL="AUTH" ;;
    initializing)   LABEL="INIT" ;;
    error)          LABEL="ERROR" ;;
    *)              LABEL="$(printf '%s' "$STATE" | tr '[:lower:]' '[:upper:]')" ;;
  esac
fi

if [ -n "$HOME" ] && [ "$DIR" = "$HOME" ]; then
  DIR_NAME="~"
elif [ -n "$DIR" ]; then
  DIR_NAME="$(basename "$DIR")"
else
  DIR_NAME="agy"
fi

if [ -z "$BRANCH" ] && [ -n "$DIR" ] && [ -d "$DIR" ] && command -v git >/dev/null 2>&1; then
  BRANCH="$(timeout 0.4 git -C "$DIR" rev-parse --abbrev-ref HEAD 2>/dev/null || true)"
  if [ "$BRANCH" = "HEAD" ]; then
    SHORT_SHA="$(timeout 0.4 git -C "$DIR" rev-parse --short HEAD 2>/dev/null || true)"
    [ -n "$SHORT_SHA" ] && BRANCH="@${SHORT_SHA}"
  fi
fi

if [ -n "$BRANCH" ]; then
  printf '[%s] %s (%s) — agy\n' "$LABEL" "$DIR_NAME" "$BRANCH"
else
  printf '[%s] %s — agy\n' "$LABEL" "$DIR_NAME"
fi
