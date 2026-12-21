---
name: verify
description: >-
  Run the repository's full verification suite (typecheck, lint, tests, build)
  and report results concisely. Use before finishing non-trivial code changes
  or when asked to verify the repo.
---

# Repository Verification Suite

1. Identify the repo root and inspect available checks (`package.json`,
   `Cargo.toml`, `pyproject.toml`, `go.mod`, `Makefile`, CI workflows).
2. Run the appropriate checks in order of speed:
   - Syntax / typecheck (e.g., `tsc --noEmit`, `cargo check`, `py_compile`, `bash -n`)
   - Lint (e.g., `eslint`, `biome check`, `ruff check`, `go vet`)
   - Unit/integration tests (e.g., `npm test`, `cargo test`, `pytest`, `go test ./...`)
   - Build (if applicable)
3. Summarize each check as pass/fail with duration and exact errors for any
   failure. Do not claim verification passed if any check was skipped or failed.
