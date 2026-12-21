# Auto Format & Lint

Global Antigravity CLI (`agy`) plugin that runs fast single-file formatting, linting, and syntax validation immediately after `write_file` and `edit_file` calls.

## How It Works

- **`hooks.json`**: Runs `./scripts/format-lint.sh` on `PostToolUse` for `write_file|edit_file`.
- **Config-gated & local-first**: Prefers project-local binaries (`node_modules/.bin/*`, `.venv/bin/*`) before global tools and never runs `npx` downloads inside a hook.
- **Supported checks**:
  - JS/TS/CSS/HTML/MD: `biome check --write` (if `biome.json`/`biome.jsonc`), else `prettier --write` (if Prettier config present), plus `eslint --quiet` for JS/TS (if ESLint config present).
  - JSON: `biome`/`prettier` if configured, always syntax-checked with `jq empty`.
  - Python: `ruff format` + `ruff check` (if installed), else `python3 -m py_compile`.
  - Rust: `rustfmt --quiet` (if installed).
  - Go: `gofmt -w` (if installed).
  - Shell (`.sh`, `.bash`): `bash -n`.
- **Feedback**: Returns `{}` when clean (leaving tool output untouched). On failure, returns `overwriteResult` with a concise excerpt (up to 12 lines / 800 chars).
- **Skill**: `/format-lint` formats and lints all modified files in the current git repo on demand.

## Opting Out

Place an empty `.no-autoformat` file at a repository's root to disable the hook for that repo.
