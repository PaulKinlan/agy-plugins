# Auto-Reload Server & Environment

Global Antigravity CLI (`agy`) plugin backed by a lightweight `systemd --user` `inotifywait` watcher (`agy-auto-reload.service`). It monitors customizations, core `AGENTS.md`, shell/mise environment files, and CLI install directories, waits until `agy server` has zero active turns, refreshes the interactive login + `mise` environment, and runs `agy server restart --wait`.

## Watched Paths

- **Recursive** (excluding `.git`, `node_modules`, `__pycache__`):
  - `~/.agents` (includes core `AGENTS.md` and shared skills)
  - `~/.gemini/config/plugins`
  - `~/.gemini/config/skills`
- **Non-recursive (strict filename allowlist where needed)**:
  - `~` (`.bashrc`, `.bash_profile`, `.profile`, `.zshrc`, `.zshenv`, `.env`, `AGENTS.md`)
  - `~/.gemini/config` (`AGENTS.md`, `hooks.json`, `mcp_config.json`, `config.json`)
  - `~/.gemini/antigravity-cli` (`settings.json`, `auto-reload.conf`)
  - `~/.config/environment.d` (`*.conf`)
  - `~/.config/mise` (`config.toml`)
- **Non-recursive CLI & package directories**:
  - `~/.local/bin`, `~/.cargo/bin`, `~/.bun/bin`, `~/.deno/bin`, `~/.local/share/mise/shims`, `/usr/local/bin`, `/var/lib/pacman/local`
  - Every `bin` directory under `~/.local/share/mise/installs` (depth ≤ 3)
  - Any colon-separated `EXTRA_WATCH_PATHS` in `~/.gemini/antigravity-cli/auto-reload.conf`

## How Environment Refresh Works

`reload-server.sh` runs inside `bash -lic ... </dev/null` (so `~/.bashrc`'s interactive guard doesn't skip exports), safely parses `KEY=VALUE` lines from `~/.config/environment.d/*.conf` (and `~/.env` only when `SOURCE_DOT_ENV=true`), refreshes `mise reshim` + `mise env -s bash`, and restarts `agy server restart --wait` — so newly installed CLIs (like `cf`) and updated environment variables are inherited cleanly.

## Idle-Safe Reload

- **Stop hook** (`on-stop-notify-watcher.sh`): Sends `SIGUSR1` to the watcher when a turn finishes (`fullyIdle != false`) so pending reloads run promptly at the best moment.
- **Debounce & cooldown**: Defaults to `DEBOUNCE_SECONDS=4`, `COOLDOWN_SECONDS=15`, `IDLE_CONFIRM_CHECKS=2` (confirms `Active turns: 0` twice before restarting).
- **Pause/resume**: Create/remove `~/.gemini/antigravity-cli/cache/auto-reload/paused` via `service.sh pause` / `service.sh resume`.

## Optional Configuration (`~/.gemini/antigravity-cli/auto-reload.conf`)

```ini
SOURCE_DOT_ENV=false
NOTIFY=true
DEBOUNCE_SECONDS=4
COOLDOWN_SECONDS=15
IDLE_CONFIRM_CHECKS=2
EXTRA_WATCH_PATHS=
```

## Slash Command (`/reload`)

- `/reload` (or `/reload <reason>`): Queues an immediate env-refreshed `agy server restart --wait` via `service.sh queue-reload` (bypasses pause/cooldown and runs right after the turn finishes). Falls back to a detached `systemd-run --user` job if the watcher service isn't running.
- `/reload status`, `/reload logs`, `/reload pause`, `/reload resume`, `/reload dry-run`: Inspect or control the watcher from chat.

## Service Management

```bash
~/.gemini/config/plugins/auto-reload/scripts/service.sh install|start|stop|restart|status|logs|pause|resume|queue-reload|reload-now|uninstall
```
