---
name: session-name
description: >-
  Manage dynamic Agent View session names created by the session-namer plugin.
  Use when the user asks to rename/lock/freeze a session title, explain why a
  session has its current name or directory, revert to auto-naming, backfill
  existing Agent View conversations, or configure session-namer settings.
---

# Session Name Manager

Use [session_namer.py](../../scripts/session_namer.py) to inspect, customize, backfill, or configure session names.

Run commands from the plugin directory or with the full path to `scripts/session_namer.py`:

## Commands

- **Explain current session name, directory scores, and status**:
  ```bash
  python3 ../../scripts/session_namer.py explain
  ```
  Pass `--conversation-id <id>` to inspect a different session.

- **Set a locked custom intent** (keeps live color status dot, directory, and alert tags):
  ```bash
  python3 ../../scripts/session_namer.py set "Refactor auth middleware"
  ```

- **Freeze an exact raw title** (disables dots, directory prefix, and auto-updates):
  ```bash
  python3 ../../scripts/session_namer.py set "Release v2.0 triage" --freeze
  ```

- **Revert to automatic naming**:
  ```bash
  python3 ../../scripts/session_namer.py auto
  ```

- **Preview improved titles for existing Agent View sessions**:
  ```bash
  python3 ../../scripts/session_namer.py backfill
  ```

- **Apply improved titles to existing sessions** (`--force` overwrites already-dotted titles):
  ```bash
  python3 ../../scripts/session_namer.py backfill --apply
  ```

- **Inspect or update configuration**:
  ```bash
  python3 ../../scripts/session_namer.py config --show
  python3 ../../scripts/session_namer.py config --set show_branch=true --set max_title_len=64
  ```
