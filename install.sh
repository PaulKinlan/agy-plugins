#!/usr/bin/env bash
# Install or symlink plugins from this repo into ~/.gemini/config/plugins/.

set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PLUGINS_SRC="${REPO_DIR}/plugins"
DEST_DIR="${HOME}/.gemini/config/plugins"
SETTINGS_FILE="${HOME}/.gemini/antigravity-cli/settings.json"

MODE="copy"
SETUP_STATUSLINE=0
SETUP_AUTORELOAD=0
SELECTED=()

while [ "$#" -gt 0 ]; do
  case "$1" in
    --link)        MODE="link" ;;
    --statusline)  SETUP_STATUSLINE=1 ;;
    --auto-reload) SETUP_AUTORELOAD=1 ;;
    -h|--help)
      cat <<EOF
Usage: $0 [--link] [--statusline] [--auto-reload] [plugin-name ...]

Options:
  --link         Symlink plugins into ~/.gemini/config/plugins/ instead of copying
  --statusline   Configure statusLine and title in ~/.gemini/antigravity-cli/settings.json
  --auto-reload  Install and start the agy-auto-reload.service systemd user unit
EOF
      exit 0
      ;;
    -*)
      echo "Unknown option: $1" >&2
      exit 1
      ;;
    *)
      SELECTED+=("$1")
      ;;
  esac
  shift
done

if [ "${#SELECTED[@]}" -eq 0 ]; then
  for d in "${PLUGINS_SRC}"/*; do
    [ -d "$d" ] && SELECTED+=("$(basename "$d")")
  done
fi

mkdir -p "$DEST_DIR"

for name in "${SELECTED[@]}"; do
  src="${PLUGINS_SRC}/${name}"
  dst="${DEST_DIR}/${name}"
  if [ ! -d "$src" ] || [ ! -f "${src}/plugin.json" ]; then
    echo "Error: plugin '${name}' not found in ${PLUGINS_SRC}" >&2
    exit 1
  fi
  rm -rf "$dst"
  if [ "$MODE" = "link" ]; then
    ln -s "$src" "$dst"
    printf 'Linked %s -> %s\n' "$dst" "$src"
  else
    cp -a "$src" "$dst"
    printf 'Installed %s\n' "$dst"
  fi
done

if [ "$SETUP_STATUSLINE" -eq 1 ]; then
  command -v jq >/dev/null 2>&1 || { echo "Error: jq is required for --statusline" >&2; exit 1; }
  mkdir -p "$(dirname "$SETTINGS_FILE")"
  [ -f "$SETTINGS_FILE" ] || printf '{}\n' > "$SETTINGS_FILE"
  tmp="$(mktemp)"
  jq '
    .statusLine = {
      type: "command",
      command: "~/.gemini/config/plugins/statusline-telemetry/scripts/statusline.sh",
      enabled: true,
      padding: 0,
      stack_with_default: false
    } |
    .title = {
      type: "command",
      command: "~/.gemini/config/plugins/statusline-telemetry/scripts/title.sh",
      enabled: true
    }
  ' "$SETTINGS_FILE" > "$tmp"
  mv "$tmp" "$SETTINGS_FILE"
  printf 'Configured statusLine and title in %s\n' "$SETTINGS_FILE"
fi

if [ "$SETUP_AUTORELOAD" -eq 1 ]; then
  "${DEST_DIR}/auto-reload/scripts/service.sh" install
fi
