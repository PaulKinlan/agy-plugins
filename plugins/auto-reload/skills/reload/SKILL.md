---
name: reload
description: >-
  Queue a safe, env-refreshed `agy server restart --wait` via the auto-reload
  watcher as soon as this turn finishes (or run `/reload status`, `/reload logs`,
  `/reload pause`, `/reload resume`, or `/reload dry-run`).
---

# `/reload` — Safe Server & Environment Reload

Control script: `~/.gemini/config/plugins/auto-reload/scripts/service.sh`

Inspect any argument passed after `/reload`:

- **No argument** (or a free-text reason, e.g. `/reload installed cf`):
  1. Run:
     ```bash
     ~/.gemini/config/plugins/auto-reload/scripts/service.sh queue-reload "slash:/reload"
     ```
     (If the user gave a short reason, pass `"slash:/reload: <reason>"` instead.)
  2. Immediately reply in 1–2 sentences confirming the env-refreshed reload is queued and end the turn right away so `Active turns` drops to `0` and `agy server` restarts promptly.
- **`status`**: Run `~/.gemini/config/plugins/auto-reload/scripts/service.sh status` and summarize.
- **`logs`**: Run `~/.gemini/config/plugins/auto-reload/scripts/service.sh logs` and summarize.
- **`pause`**: Run `~/.gemini/config/plugins/auto-reload/scripts/service.sh pause`.
- **`resume`**: Run `~/.gemini/config/plugins/auto-reload/scripts/service.sh resume`.
- **`dry-run`**: Run `AGY_AUTORELOAD_DRY_RUN=1 ~/.gemini/config/plugins/auto-reload/scripts/service.sh reload-now "slash:/reload dry-run"` and report resolved `agy`, `cf`, `mise`, and `PATH` count.

**Safety:** Never call `service.sh reload-now` (without `AGY_AUTORELOAD_DRY_RUN=1`) or `agy server restart` directly inside an active turn. Always use `service.sh queue-reload`.
