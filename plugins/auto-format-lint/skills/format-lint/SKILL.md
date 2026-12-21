---
name: format-lint
description: >-
  Format and lint all modified files in the current git repository using the
  project's detected tooling (biome, prettier, eslint, ruff, rustfmt, gofmt, jq,
  or bash -n). Use when asked to format, clean up, or lint changes.
---

# Format & Lint Modified Files

1. List modified and untracked files in the active repo:
   ```bash
   git status --porcelain
   ```
2. Detect configured tools (`biome.json*`, `.prettierrc*`, `eslint.config.*`,
   `ruff`, `rustfmt`, `gofmt`, `package.json` scripts).
3. Run the repo's local binaries (prefer `node_modules/.bin/` or `.venv/bin/`)
   against only the modified files, falling back to `jq empty` for `.json` and
   `bash -n` for `.sh`/`.bash`.
4. Report which files were formatted and any remaining lint/syntax errors with
   exact `file:line` references.
