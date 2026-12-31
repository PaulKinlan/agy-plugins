# agy-session-namer

An `agy` plugin that dynamically names sessions in **Agent View** using live Unicode color status indicators, concise failure/activity alert tags, the resolved project directory, and evolving multi-turn intent.

## Title Format

Because `agy` strips raw ANSI escape sequences from conversation titles, `session-namer` uses Unicode color status dots and compact bracketed alert tags positioned immediately after the directory name so narrow Agent View sidebars never truncate critical alerts:

```text
<dot> <dir> [<alert>] · <intent>
```

Examples:

- `🔵 chores · Add recurring task reminders`
- `🟡 wasm-vs-js · Optimize SIMD loop`
- `🔴 wasm-vs-js [build fail] · Optimize SIMD loop`
- `🟢 chores · Add recurring task reminders`
- `🟣 spec-runtime [PR] · Add schema validator`
- `🟠 isocan [question] · Choose storage format`

## Color Dots & Alert Tags

| Indicator | Meaning |
| :--- | :--- |
| `🔴` | Active failure or error (`[build fail]`, `[test fail]`, `[type err]`, `[lint fail]`, `[deploy fail]`, `[git fail]`, `[cmd err]`, `[error]`) |
| `🟠` | Attention / interrupted (`[question]`, `[canceled]`, `[limit]`) |
| `🟡` | Actively editing files (`[plan]` when exiting plan mode) |
| `🟢` | Verification passed (`build`, `test`, `typecheck`, or `lint` exited `0`) |
| `🟣` | Shipped (`git commit`/`push`, `[PR]` on `gh pr create`, `[deployed]` on deploy) |
| `🔵` | Exploring / idle |

## How Directory & Intent Are Resolved

- **Project Directory**: Tracks weighted path hits from file edits (`5.0`), `cd` / `git -C` / `git clone` (`4.0`), absolute paths in commands (`2.0`), search/list tools (`1.5`), and file reads (`1.0`). Walks up to project markers (`.git`, `package.json`, `Cargo.toml`, `go.mod`, `pyproject.toml`, `plugin.json`, etc.) or the first directory under container folders (`~/Code`, `~/Work`, `~/Projects`, `~/src`, `~/repos`). Decays prior scores (`×0.85`) when you switch projects mid-session.
- **Noise Filtering**: Ignores `~/.gemini/antigravity*`, `~/.agents/`, `/tmp/`, `/var/`, `/usr/`, `/etc/`, `/proc/`, `/sys/`, and `/dev/`. Authoring plugins under `~/.gemini/config/plugins/<name>/` resolves to `plugin:<name>`.
- **Multi-Turn Intent**: Strips conversational filler and redundant project names, ignores short confirmations (`yes`, `ok`, `proceed`, `try again`), and replaces pure repo-setup prompts (`clone ...`, `git pull ...`) once a substantive task or edit occurs.
- **Manual Renames**: If you rename a conversation manually in Agent View or the CLI (without a leading status dot), `session-namer` detects and locks your text as the intent while keeping live color indicators.
- **Benign Probes**: Non-zero exit codes from `grep`, `rg`, `which`, `diff`, `ls`, `find`, `stat`, `git status`, `git diff`, etc. do not mark the session red.

## Skill & CLI Commands

Use `/session-name` in chat or run `scripts/session_namer.py` directly:

```bash
python3 scripts/session_namer.py explain [--conversation-id ID]
python3 scripts/session_namer.py set "Custom intent" [--freeze] [--conversation-id ID]
python3 scripts/session_namer.py auto [--conversation-id ID]
python3 scripts/session_namer.py backfill [--apply] [--force] [--limit N]
python3 scripts/session_namer.py config [--show] [--set KEY=VALUE]
```

## Configuration

Stored in `$PLUGIN_DATA/config.json` (when installed) or `~/.gemini/antigravity-cli/session-namer-config.json`:

| Key | Default | Description |
| :--- | :--- | :--- |
| `enabled` | `true` | Enable or disable automatic renaming |
| `max_title_len` | `58` | Maximum title length (dot, dir, and alert tag are never truncated) |
| `max_dir_len` | `18` | Maximum displayed directory label length |
| `show_branch` | `false` | Append `@branch` for non-`main`/`master` branches |
| `container_dirs` | `["~", "~/Code", "~/Work", "~/Projects", "~/src", "~/repos"]` | Workspace container directories |
| `colors` | `{error, warning, editing, passing, shipped, exploring}` | Status dot mapping |
| `debug` | `false` | Write debug logs alongside config |

## Install

### Directly from GitHub

```bash
agy plugin install https://github.com/PaulKinlan/agy-plugins/tree/main/plugins/session-namer
```

### From a local clone of `agy-plugins`

```bash
./install.sh --link session-namer
```

In `agy` 1.6.2+, review and approve the plugin's hooks in `/plugin` if prompted before hooks start firing.
