#!/usr/bin/env bash
# Emit a compact one-line git workspace snapshot on SessionStart.
# Always emits valid protojson on stdout and exits 0.

set -u

emit_empty() {
  printf '{}\n'
  exit 0
}

trap 'emit_empty' ERR

command -v jq >/dev/null 2>&1 || emit_empty
command -v git >/dev/null 2>&1 || emit_empty

PAYLOAD="$(cat 2>/dev/null || true)"
[ -n "$PAYLOAD" ] || emit_empty

HOOK_CWD="$(printf '%s' "$PAYLOAD" | jq -r '(.cwd // .workspacePaths[0] // "")' 2>/dev/null || true)"
[ -n "$HOOK_CWD" ] && [ -d "$HOOK_CWD" ] || emit_empty

IS_GIT="$(timeout 1 git -C "$HOOK_CWD" rev-parse --is-inside-work-tree 2>/dev/null || true)"
[ "$IS_GIT" = "true" ] || emit_empty

TOPLEVEL="$(timeout 1 git -C "$HOOK_CWD" rev-parse --show-toplevel 2>/dev/null || true)"
[ -n "$TOPLEVEL" ] || emit_empty
REPO_NAME="$(basename "$TOPLEVEL")"

BRANCH="$(timeout 1 git -C "$HOOK_CWD" rev-parse --abbrev-ref HEAD 2>/dev/null || true)"
if [ "$BRANCH" = "HEAD" ]; then
  SHORT_SHA="$(timeout 1 git -C "$HOOK_CWD" rev-parse --short HEAD 2>/dev/null || true)"
  [ -n "$SHORT_SHA" ] && BRANCH="detached@${SHORT_SHA}"
fi
[ -n "$BRANCH" ] || BRANCH="unknown"

PORCELAIN="$(timeout 1 git -C "$HOOK_CWD" status --porcelain --ignore-submodules=dirty 2>/dev/null || true)"
STAGED=0
DIRTY=0
UNTRACKED=0
if [ -n "$PORCELAIN" ]; then
  while IFS= read -r line; do
    [ -z "$line" ] && continue
    X="${line:0:1}"
    Y="${line:1:1}"
    if [ "$X" = "?" ] && [ "$Y" = "?" ]; then
      UNTRACKED=$((UNTRACKED + 1))
    else
      if [ "$X" != " " ]; then
        STAGED=$((STAGED + 1))
      fi
      if [ "$Y" != " " ]; then
        DIRTY=$((DIRTY + 1))
      fi
    fi
  done <<< "$PORCELAIN"
fi

STATUS_STR="clean"
if [ "$STAGED" -gt 0 ] || [ "$DIRTY" -gt 0 ] || [ "$UNTRACKED" -gt 0 ]; then
  PARTS=()
  [ "$STAGED" -gt 0 ] && PARTS+=("${STAGED} staged")
  [ "$DIRTY" -gt 0 ] && PARTS+=("${DIRTY} modified")
  [ "$UNTRACKED" -gt 0 ] && PARTS+=("${UNTRACKED} untracked")
  STATUS_STR="$(IFS=', '; printf '%s' "${PARTS[*]}")"
fi

AB_STR=""
AB_OUT="$(timeout 1 git -C "$HOOK_CWD" rev-list --left-right --count HEAD...@{u} 2>/dev/null || true)"
if [ -n "$AB_OUT" ]; then
  AHEAD="$(printf '%s' "$AB_OUT" | awk '{print $1}')"
  BEHIND="$(printf '%s' "$AB_OUT" | awk '{print $2}')"
  [[ "$AHEAD" =~ ^[0-9]+$ ]] || AHEAD=0
  [[ "$BEHIND" =~ ^[0-9]+$ ]] || BEHIND=0
  if [ "$AHEAD" -gt 0 ] || [ "$BEHIND" -gt 0 ]; then
    AB_PARTS=()
    [ "$AHEAD" -gt 0 ] && AB_PARTS+=("ahead ${AHEAD}")
    [ "$BEHIND" -gt 0 ] && AB_PARTS+=("behind ${BEHIND}")
    AB_STR=", $(IFS='/'; printf '%s' "${AB_PARTS[*]}")"
  fi
fi

HEAD_INFO="$(timeout 1 git -C "$HOOK_CWD" log -1 --pretty='%h %s' 2>/dev/null || true)"
HEAD_INFO="$(printf '%s' "$HEAD_INFO" | tr '\r\n\t' ' ' | cut -c1-60)"

if [ -n "$HEAD_INFO" ]; then
  MSG="Workspace snapshot: ${REPO_NAME} (${BRANCH}${AB_STR}) — ${STATUS_STR} | HEAD: ${HEAD_INFO}"
else
  MSG="Workspace snapshot: ${REPO_NAME} (${BRANCH}${AB_STR}) — ${STATUS_STR}"
fi

jq -n --arg msg "$MSG" '{"injectSteps":[{"systemMessage":{"systemMessage":$msg}}]}' 2>/dev/null || emit_empty
