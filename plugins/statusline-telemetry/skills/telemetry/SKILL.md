---
name: telemetry
description: >-
  Inspect shell command execution telemetry captured by the statusline-telemetry
  plugin. Use when asked about recent command timings, slowest commands, failed
  commands in this session, or how the agy status line is configured.
---

# Command Telemetry Inspector

The `statusline-telemetry` plugin stores per-conversation command execution
metrics in `~/.gemini/antigravity-cli/cache/telemetry/`.

## How to inspect

1. Check which telemetry files exist:
   ```bash
   ls -lt ~/.gemini/antigravity-cli/cache/telemetry/
   ```
2. Read the current session file if you know the conversation ID, or fall back to
   `~/.gemini/antigravity-cli/cache/telemetry/latest.json`:
   ```bash
   jq '{
     conversationId,
     cwd,
     commandCount,
     current,
     last,
     slowest: ((.history // []) | sort_by(-(.durationMs // 0)) | .[0:5]),
     failures: ((.history // []) | map(select(.status == "error"))),
     recent: ((.history // []) | reverse | .[0:10])
   }' ~/.gemini/antigravity-cli/cache/telemetry/latest.json
   ```
3. Format durations cleanly (`ms`, `s`, or `m:ss`) and present:
   - Total commands recorded in the session
   - Most recent command (time, duration, status)
   - Slowest commands (top 5)
   - Any failed commands

## Status bar configuration

The status line and terminal title are wired in
`~/.gemini/antigravity-cli/settings.json` to:

- `~/.gemini/config/plugins/statusline-telemetry/scripts/statusline.sh`
- `~/.gemini/config/plugins/statusline-telemetry/scripts/title.sh`

Users can toggle or reset them interactively with `/statusline` and `/title`.
