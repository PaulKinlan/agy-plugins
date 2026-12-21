#!/usr/bin/env bash
# Fast single-file formatter, linter, and syntax checker for PostToolUse.
# Emits {} on clean/skipped runs, or {"overwriteResult": "..."} on failure.

set -u

emit_ok() {
  printf '{}\n'
  exit 0
}

trap 'emit_ok' ERR

command -v jq >/dev/null 2>&1 || emit_ok

PAYLOAD="$(cat 2>/dev/null || true)"
[ -n "$PAYLOAD" ] || emit_ok

mapfile -t FIELDS < <(
  printf '%s' "$PAYLOAD" | jq -r '
    def clean: tostring | gsub("[\\r\\n\\t]+"; " ");
    ((.toolCall.args.Path // "") | clean),
    ((.error // "") | clean)
  ' 2>/dev/null || true
)

FILE="${FIELDS[0]:-}"
HOOK_ERR="${FIELDS[1]:-}"

[ -z "$HOOK_ERR" ] || emit_ok
[ -n "$FILE" ] && [ -f "$FILE" ] || emit_ok

case "$FILE" in
  */.git/*|*/node_modules/*|*/dist/*|*/build/*|*/.gemini/antigravity-cli/brain/*)
    emit_ok
    ;;
esac

FILE_DIR="$(dirname "$FILE")"
REPO_ROOT="$(git -C "$FILE_DIR" rev-parse --show-toplevel 2>/dev/null || printf '%s' "$FILE_DIR")"
[ -f "${REPO_ROOT}/.no-autoformat" ] && emit_ok

find_bin() {
  local name="$1"
  if [ -x "${REPO_ROOT}/node_modules/.bin/${name}" ]; then
    printf '%s' "${REPO_ROOT}/node_modules/.bin/${name}"
    return 0
  fi
  if [ -x "${REPO_ROOT}/.venv/bin/${name}" ]; then
    printf '%s' "${REPO_ROOT}/.venv/bin/${name}"
    return 0
  fi
  if [ -x "${REPO_ROOT}/venv/bin/${name}" ]; then
    printf '%s' "${REPO_ROOT}/venv/bin/${name}"
    return 0
  fi
  command -v "$name" 2>/dev/null || return 1
}

has_prettier_config() {
  for f in .prettierrc .prettierrc.json .prettierrc.yml .prettierrc.yaml .prettierrc.js .prettierrc.cjs .prettierrc.mjs .prettierrc.toml prettier.config.js prettier.config.cjs prettier.config.mjs; do
    [ -f "${REPO_ROOT}/${f}" ] && return 0
  done
  if [ -f "${REPO_ROOT}/package.json" ] && jq -e 'has("prettier")' "${REPO_ROOT}/package.json" >/dev/null 2>&1; then
    return 0
  fi
  return 1
}

has_biome_config() {
  [ -f "${REPO_ROOT}/biome.json" ] || [ -f "${REPO_ROOT}/biome.jsonc" ]
}

has_eslint_config() {
  for f in eslint.config.js eslint.config.mjs eslint.config.cjs eslint.config.ts .eslintrc .eslintrc.js .eslintrc.cjs .eslintrc.json .eslintrc.yml .eslintrc.yaml; do
    [ -f "${REPO_ROOT}/${f}" ] && return 0
  done
  if [ -f "${REPO_ROOT}/package.json" ] && jq -e 'has("eslintConfig")' "${REPO_ROOT}/package.json" >/dev/null 2>&1; then
    return 0
  fi
  return 1
}

ERRORS=""
FAILED=0

run_check() {
  local label="$1"
  shift
  local out
  if ! out="$("$@" 2>&1)"; then
    FAILED=1
    if [ -n "$out" ]; then
      ERRORS="${ERRORS}[${label}] ${out}"$'\n'
    else
      ERRORS="${ERRORS}[${label}] failed"$'\n'
    fi
  fi
}

EXT="${FILE##*.}"
EXT_LOWER="$(printf '%s' "$EXT" | tr '[:upper:]' '[:lower:]')"
BASE="$(basename "$FILE")"

case "$EXT_LOWER" in
  js|jsx|ts|tsx|mjs|cjs|css|scss|html|md)
    if has_biome_config && BIOME_BIN="$(find_bin biome)"; then
      run_check "biome" "$BIOME_BIN" check --write "$FILE"
    elif has_prettier_config && PRETTIER_BIN="$(find_bin prettier)"; then
      run_check "prettier" "$PRETTIER_BIN" --write --log-level warn "$FILE"
    fi
    case "$EXT_LOWER" in
      js|jsx|ts|tsx|mjs|cjs)
        if has_eslint_config && ESLINT_BIN="$(find_bin eslint)"; then
          run_check "eslint" "$ESLINT_BIN" --quiet "$FILE"
        fi
        ;;
    esac
    ;;
  json)
    if has_biome_config && BIOME_BIN="$(find_bin biome)"; then
      run_check "biome" "$BIOME_BIN" format --write "$FILE"
    elif has_prettier_config && PRETTIER_BIN="$(find_bin prettier)"; then
      run_check "prettier" "$PRETTIER_BIN" --write --log-level warn "$FILE"
    fi
    run_check "jq" jq empty "$FILE"
    ;;
  py)
    if RUFF_BIN="$(find_bin ruff)"; then
      run_check "ruff-format" "$RUFF_BIN" format --quiet "$FILE"
      run_check "ruff-check" "$RUFF_BIN" check --output-format=concise "$FILE"
    elif command -v python3 >/dev/null 2>&1; then
      run_check "py_compile" python3 -m py_compile "$FILE"
    fi
    ;;
  rs)
    if command -v rustfmt >/dev/null 2>&1; then
      run_check "rustfmt" rustfmt --quiet "$FILE"
    fi
    ;;
  go)
    if command -v gofmt >/dev/null 2>&1; then
      run_check "gofmt" gofmt -w "$FILE"
    fi
    ;;
  sh|bash)
    run_check "bash -n" bash -n "$FILE"
    ;;
esac

if [ "$FAILED" -eq 0 ]; then
  emit_ok
fi

TRIMMED="$(printf '%s' "$ERRORS" | head -n 12 | cut -c1-800)"
MSG="auto-format-lint reported issue(s) in ${BASE}:
${TRIMMED}"

jq -n --arg msg "$MSG" '{"overwriteResult": $msg}' 2>/dev/null || emit_ok
