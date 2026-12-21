# Statusline & Command Telemetry

Global Antigravity CLI (`agy`) plugin providing command execution telemetry, a two-line adaptive status bar, a dynamic terminal title script, and a `/telemetry` inspection skill.

## Components

- **`hooks.json`**: Registers the `command-telemetry` lifecycle hook:
  - `SessionStart`: Initializes session telemetry state.
  - `PreToolUse` (`run_command`): Records start time and command preview.
  - `PostToolUse` (`run_command`): Records finish time, duration, status (`ok` / `error`), and appends to a 20-entry rolling history.
- **`scripts/record-cmd.sh`**: Writes atomic JSON state under `~/.gemini/antigravity-cli/cache/telemetry/<conversationId>.json` and updates `latest.json`.
- **`scripts/statusline.sh`**: Renders a two-line status bar with directory, git branch/dirty/ahead-behind, last command telemetry (or live running elapsed time), agent state, model/effort/mode, context usage bar, quota, subagent/task/artifact counts, sandbox indicator, and confirmation badge.
- **`scripts/title.sh`**: Renders a plain-text single-line terminal window title: `[STATE] <dir> (<branch>) — agy`.
- **`skills/telemetry/SKILL.md`**: `/telemetry` skill for querying session command history, slowest commands, and failures.

## Configuration

Configured in `~/.gemini/antigravity-cli/settings.json`:

```json
{
  "statusLine": {
    "type": "command",
    "command": "~/.gemini/config/plugins/statusline-telemetry/scripts/statusline.sh",
    "enabled": true,
    "padding": 0,
    "stack_with_default": false
  },
  "title": {
    "type": "command",
    "command": "~/.gemini/config/plugins/statusline-telemetry/scripts/title.sh",
    "enabled": true
  }
}
```
