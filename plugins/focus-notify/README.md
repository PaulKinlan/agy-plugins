# Focus-Aware Desktop Alerts

Global Antigravity CLI (`agy`) plugin that sends desktop notifications via `notify-send` only when the `agy` terminal window is **not** focused on Hyprland.

## How It Works

- **`hooks.json`**:
  - `PreInvocation`: Records `turnStartedAtMs` on `invocationNum == 0`.
  - `Stop`: Ignores `USER_CANCELED`. Triggers when `terminationReason` is `ERROR` or `MAX_INVOCATIONS`, or when the turn elapsed time meets `AGY_NOTIFY_MIN_SECONDS` (default: `15`).
- **Hyprland focus check**: Uses `hyprctl activewindow -j`, walking `/proc/<pid>/stat` ancestors up to 20 levels against the active window PID and falling back to checking terminal window class (`herdr`, `ghostty`, `kitty`, `alacritty`, `foot`, `wezterm`) + title containing `— agy` (handles shared `agy server` daemons).

## Environment Variables

- `AGY_NOTIFY_MIN_SECONDS`: Minimum turn duration before notifying on normal completion (default `15`).
- `AGY_NOTIFY_FORCE=1`: Bypass focus check (useful for testing).
- `AGY_NOTIFY_DRY_RUN=1`: Print notification summary to stderr instead of calling `notify-send`.
