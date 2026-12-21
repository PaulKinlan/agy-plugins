---
name: auto-reload
description: >-
  Manage the global agy-auto-reload watcher service that monitors
  customizations, core AGENTS.md, shell/mise env files, and CLI tool bins and
  restarts agy server when idle. Use when asked to check reload status, view
  reload logs, pause/resume auto-reloading, or trigger a safe reload.
---

# Auto-Reload Watcher

Control script: `~/.gemini/config/plugins/auto-reload/scripts/service.sh`

- **Check status & recent reload state**:
  ```bash
  ~/.gemini/config/plugins/auto-reload/scripts/service.sh status
  ```
- **View watcher logs**:
  ```bash
  ~/.gemini/config/plugins/auto-reload/scripts/service.sh logs
  ```
- **Pause / resume automatic reloads**:
  ```bash
  ~/.gemini/config/plugins/auto-reload/scripts/service.sh pause
  ~/.gemini/config/plugins/auto-reload/scripts/service.sh resume
  ```
- **Trigger a dry-run environment check**:
  ```bash
  AGY_AUTORELOAD_DRY_RUN=1 ~/.gemini/config/plugins/auto-reload/scripts/service.sh reload-now "check"
  ```
- **Optional config**: `~/.gemini/antigravity-cli/auto-reload.conf`
  (`SOURCE_DOT_ENV`, `NOTIFY`, `DEBOUNCE_SECONDS`, `COOLDOWN_SECONDS`,
  `IDLE_CONFIRM_CHECKS`, `EXTRA_WATCH_PATHS`).

**Safety:** Never run `service.sh reload-now` (without dry-run) or `agy server restart` directly inside an active turn — let the watcher restart once `Active turns: 0`, or let the user run it directly.
