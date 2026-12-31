# side-shell

An `agy` plugin that opens your default shell in a compact floating Ghostty window docked to the right edge of your focused Hyprland monitor, automatically rooted in the active session's project directory.

Because `agy` CLI does not run Antigravity App sidecars or embed custom terminal panes, this plugin combines:
- **Zero-LLM `/shell` interception**: `PreInvocation` detects `/shell` (and `/side-shell:shell`) commands, runs `side_shell.py` immediately, renders a 1-line inline confirmation via `metadata.user_markdown`, and returns `terminationBehavior: "terminate"` so no LLM turn is spent.
- **Passive project-directory tracking**: tracks the active project directory on `PreInvocation` and `PostToolUse` (never opens windows on its own) so a global Hyprland hotkey always knows the right folder.
- **Native Hyprland 0.57+ Lua IPC**: uses `hyprctl eval` with a named `hl.window_rule` + `hl.dsp.exec_cmd(...)` and `hl.dsp.window.*` dispatches with `--class=com.agy.side-shell` so it avoids centered floating terminal rules without editing `~/.config/hypr/`.

## Usage

In `agy`, invoke `/shell` (or `/side-shell:shell`):

- `/shell` — open (or focus) the side shell in the active project directory
- `/shell <dir>` — open in a specific directory
- `/shell new` — always open a new side-shell window
- `/shell replace [dir]` — close existing side shells and open a fresh one
- `/shell toggle` — hide visible side shell to `special:agy-side-shell` (keeping the shell alive) or restore/spawn it
- `/shell close` — close all open side-shell windows
- `/shell status` — show resolved directory, source, geometry, terminal, and open windows
- `/shell config --show` / `/shell config --set KEY=VALUE`
- `/shell -- <cmd>` — launch a specific command instead of your default shell

### Un-namespaced `/shell` autocomplete

Plugin-bundled skills appear in the slash menu as `/side-shell:shell`. To expose plain `/shell` in the slash menu:

```bash
mkdir -p ~/.gemini/config/skills
ln -sfn ~/.gemini/config/plugins/side-shell/skills/shell ~/.gemini/config/skills/shell
```

### Direct shell escape (`!side-shell`)

Link the script onto your `PATH` to invoke it with `agy`'s built-in `!` prefix without touching the chat transcript:

```bash
mkdir -p ~/.local/bin
ln -sfn ~/.gemini/config/plugins/side-shell/scripts/side_shell.py ~/.local/bin/side-shell
```

Then run `!side-shell` or `!side-shell toggle` directly at the `agy` prompt.

## Optional Hyprland Hotkey

No files in `~/.config/hypr/` are modified automatically. To toggle the side shell globally with a hotkey, add a binding in your Hyprland config pointing to:

```ini
bind = SUPER SHIFT, backslash, exec, python3 ~/.gemini/config/plugins/side-shell/scripts/side_shell.py toggle
```

## Directory Resolution Order

1. Explicit `<dir>` / `--dir` argument (files resolve to their parent directory).
2. Current conversation's `session-namer` state (`dir_scores` / `last_dir`).
3. Current conversation's `side-shell` tracker cache.
4. Hotkey mode (no `ANTIGRAVITY_CONVERSATION_ID`): latest `active_project.json`, then newest `session_namer_state.json`.
5. Git root walk-up from `cwd`, else `cwd`, else `$HOME`.

## Configuration

Stored in `$PLUGIN_DATA/config.json` (when installed) or `~/.gemini/antigravity-cli/side-shell-config.json`:

| Key | Default | Description |
| :--- | :--- | :--- |
| `side` | `"right"` | `"right"` or `"left"` edge |
| `width_pct` | `0.38` | Fraction of usable monitor width |
| `height_pct` | `0.90` | Fraction of usable monitor height |
| `min_width` | `520` | Minimum window width (px) |
| `max_width` | `960` | Maximum window width (px) |
| `margin` | `16` | Edge margin (px) |
| `terminal` | `"auto"` | `auto`, `ghostty`, `alacritty`, `foot`, `kitty`, `omarchy`, `xdg-terminal-exec` |
| `window_class` | `"com.agy.side-shell"` | Window class/app-id used to track side shells |
| `special_workspace` | `"agy-side-shell"` | Special workspace used by `toggle` when hiding |

## Install

### Directly from GitHub

```bash
agy plugin install https://github.com/PaulKinlan/agy-plugins/tree/main/plugins/side-shell
```

### From a local clone of `agy-plugins`

```bash
./install.sh --link side-shell
```

In `agy` 1.6.2+, review and approve the `side-shell-tracker` hook in `/plugin` if prompted.
