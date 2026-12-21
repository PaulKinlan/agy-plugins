# Verify Before Stop

Global Antigravity CLI (`agy`) plugin that prevents forgetting to run tests, typechecks, or syntax validation after editing source files.

## How It Works

- **`hooks.json`**:
  - `PostToolUse` (`write_file|edit_file`): Records `lastEditAtMs` and edited file basenames (code extensions only; skips `.gemini/`).
  - `PostToolUse` (`run_command`): When a verification command succeeds (e.g., `npm test`, `vitest`, `pytest`, `tsc`, `eslint`, `biome`, `cargo test/check`, `go test/vet`, `bash -n`, `agy plugin validate`), updates `lastVerifiedAtMs` and clears pending edits.
  - `Stop`: If code edits occurred after the last passing verification command, emits `{"decision": "continue", "reason": "..."}` once to prompt verification.
- **Loop guard**: Always allows stopping when `continuationActive == true`, `terminationReason != "NO_TOOL_CALL"`, or `fullyIdle == false`.
- **State cache**: `~/.gemini/antigravity-cli/cache/verify/<conversationId>.json`.
- **Skill**: `/verify` runs the project's full verification suite and reports results.

## Opting Out

Place an empty `.no-verify-stop` file at a repository's root to disable the stop nudge for that repo.
