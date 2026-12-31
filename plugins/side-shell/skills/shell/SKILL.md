---
name: shell
description: >-
  Open, toggle, replace, close, inspect, or configure a floating right-edge
  side-shell terminal window rooted at the active agy session's project
  directory.
---

# Side Shell

Run [side_shell.py](../../scripts/side_shell.py) to control the floating Ghostty side-shell window docked on the right edge of your focused Hyprland monitor.

## Subcommands

| User intent | Command |
| :--- | :--- |
| `/shell` | `python3 ../../scripts/side_shell.py open` |
| `/shell <dir>` | `python3 ../../scripts/side_shell.py open <dir>` |
| `/shell new` | `python3 ../../scripts/side_shell.py open --new` |
| `/shell replace [dir]` | `python3 ../../scripts/side_shell.py open --replace [dir]` |
| `/shell toggle` | `python3 ../../scripts/side_shell.py toggle` |
| `/shell close` | `python3 ../../scripts/side_shell.py close` |
| `/shell status` | `python3 ../../scripts/side_shell.py status` |
| `/shell config ...` | `python3 ../../scripts/side_shell.py config ...` |
| `/shell -- <cmd>` | `python3 ../../scripts/side_shell.py open --cmd <cmd>` |

Run the single matching command and briefly report the action and resolved directory (without dumping extra output).
