# side-shell

A portable Antigravity **MCP App** plugin that opens an interactive PTY shell directly inside the right-hand side panel of **`agy --hub`** and the **Antigravity Desktop App** — automatically rooted in the active session's project directory.

- **Zero OS / WM / terminal dependencies**: Python 3 standard library only (`pty`, `termios`, `fcntl`, `select`, `threading`) + a single offline HTML/CSS/JS terminal UI (`assets/terminal.html`). No Ghostty, Hyprland, tmux, npm, or pip required.
- **Zero external CDNs & SSH-safe**: Communicates exclusively over the MCP Apps `window.postMessage` JSON-RPC 2.0 bridge (`tools/call`). Works on Linux, macOS, WSL2, containers, and `ssh -L`.
- **Automatic project directory resolution**: Integrates with `session-namer` and its own passive `side-shell-tracker` hook so the shell opens in the directory you're actually working in, with a directory switcher dropdown in the toolbar.

## How to Open

### 1-click inside `agy --hub` / Desktop App (zero LLM calls)
Open the right-hand side panel **`+`** menu (or **Overview → Plugins**) and select **Project Shell**. It automatically starts your default `$SHELL` in the active project directory without spending an LLM turn.

### From chat
Invoke `/shell` (or `/side-shell:shell`), or ask the agent to open a shell (optionally in a specific folder or with an initial command). The agent calls the `open_shell` MCP tool, which opens or updates the **Project Shell** tab in place.

## Directory Resolution Order

1. Explicit `directory` argument (or its parent if a file path).
2. Current conversation's `session-namer` state (`dir_scores` / `last_dir`).
3. Current conversation's `side-shell` tracker cache.
4. Latest `active_project.json`, then newest `session_namer_state.json`.
5. Git root walk-up from `cwd`, else `cwd`, else `$HOME`.

## Features

- Full VT100/ANSI terminal grid with 2,000-line scrollback, alternate screen buffer (`vim`, `less`, `htop`), 16/256/24-bit truecolor, and streaming UTF-8 decoding.
- Controlling PTY session with job control, `Ctrl+C`, `Clear`, `Restart`, bracketed paste, and debounced `ResizeObserver` auto-fit.
- Concurrent MCP tool execution (`ThreadPoolExecutor`) so long-polling `shell_poll` never blocks `shell_write` or `shell_resize`.
- Project directory dropdown populated from recent `session-namer` and `side-shell` directories.

## Install

### Directly from GitHub

```bash
agy plugin install https://github.com/PaulKinlan/agy-plugins/tree/main/plugins/side-shell
```

### From a local clone of `agy-plugins`

```bash
./install.sh --link side-shell
```

> **Note**: Non-UI clients (standard terminal `agy` TUI) connect to the MCP server without rendering `ui://` iframes and fall back to plain-text tool output. Open `agy --hub` or the Antigravity Desktop App for the embedded side-panel terminal.
