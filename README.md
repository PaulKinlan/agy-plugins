# agy-plugins

Global plugins, lifecycle hooks, skills, custom agents, status line telemetry, and idle-safe auto-reload tooling for [Google Antigravity CLI (`agy`)](https://antigravity.google).

## Plugins

| Plugin | Components | Description |
| --- | --- | --- |
| [`auto-format-lint`](plugins/auto-format-lint/README.md) | 1 hook, 1 skill (`/format-lint`) | Runs detected project-local formatters, linters, and syntax checks after `write_file`/`edit_file`. |
| [`auto-reload`](plugins/auto-reload/README.md) | 1 hook, 2 skills (`/auto-reload`, `/reload`) | `systemd --user` `inotifywait` watcher that refreshes shell/`mise` env and runs `agy server restart --wait` when idle. |
| [`code-review`](plugins/code-review/README.md) | 1 agent (`code-reviewer`), 2 skills (`/review-diff`, `/craft-commit`) | Read-only senior code reviewer subagent plus Conventional Commit / PR drafting workflow. |
| [`focus-notify`](plugins/focus-notify/README.md) | 1 hook | Focus-aware Linux/Hyprland desktop notifications (`notify-send`) when long turns finish or error while unfocused. |
| [`sec-audit`](plugins/sec-audit/README.md) | 1 hook, 1 skill (`/secret-scan`) | Write-time and staged `git commit`/`push` secret & sensitive-file scanner (never echoes secret values). |
| [`session-namer`](plugins/session-namer/README.md) | 1 hook, 1 skill (`/session-name`) | Dynamically names Agent View sessions with live color status dots, alert tags, resolved project directory, and evolving multi-turn intent. |
| [`side-shell`](plugins/side-shell/README.md) | 1 MCP server (MCP App), 1 hook, 1 skill (`/shell`) | Interactive PTY shell MCP App in the Antigravity side panel (`agy --hub` & Desktop App), auto-rooted in the active project directory. |
| [`statusline-telemetry`](plugins/statusline-telemetry/README.md) | 1 hook, 1 skill (`/telemetry`) | Two-line adaptive status bar + window title showing directory, git branch/dirty/ahead-behind, last command timing/status, model, context bar, and quota. |
| [`verify-before-stop`](plugins/verify-before-stop/README.md) | 1 hook, 1 skill (`/verify`) | Tracks code edits vs passing test/lint/typecheck commands and nudges once before stopping if edits are unverified. |
| [`workspace-snapshot`](plugins/workspace-snapshot/README.md) | 1 hook, 1 skill (`/repo-brief`) | Injects a compact one-line git snapshot on `SessionStart` and provides an on-demand repo orientation skill. |

> **Looking for CHAOS Relay?** The multi-client `chaos` plugin (Antigravity, Claude Code, Codex, Pi) now lives in [PaulKinlan/chaos-relay-plugins](https://github.com/PaulKinlan/chaos-relay-plugins/tree/main/plugins/chaos): `agy plugin install https://github.com/PaulKinlan/chaos-relay-plugins/tree/main/plugins/chaos`.

## Install

### Single plugin (directly from GitHub)

```bash
agy plugin install https://github.com/PaulKinlan/agy-plugins/tree/main/plugins/statusline-telemetry
```

### Bulk install from a clone

```bash
git clone https://github.com/PaulKinlan/agy-plugins.git
cd agy-plugins

# Copy all plugins into ~/.gemini/config/plugins/
./install.sh

# Or symlink for live editing against this repo
./install.sh --link

# Optional: configure statusLine & title in ~/.gemini/antigravity-cli/settings.json
# and install the auto-reload systemd --user service
./install.sh --link --statusline --auto-reload

# Or install a subset
./install.sh --link statusline-telemetry code-review
```

## Requirements

- Core: `agy`, `jq`, `git`, `bash`
- `sec-audit`: `python3` (uses `gitleaks` automatically if installed)
- `auto-reload`: `python3`, `inotifywait` (`inotify-tools`), `systemd --user`
- `focus-notify`: `hyprctl`, `notify-send` (`libnotify`)
- `session-namer`: `python3`
- `side-shell`: `python3` (POSIX PTY — works on Linux, macOS, WSL2, containers, and `ssh -L`; UI renders in `agy --hub` and Desktop App)
- `auto-format-lint`: Optional project-local `biome`, `prettier`, `eslint`, `ruff`, `rustfmt`, or `gofmt`

## License

MIT — see [LICENSE](LICENSE).
