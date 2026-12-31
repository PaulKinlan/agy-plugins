---
name: shell
description: >-
  Open an interactive PTY shell inside the Antigravity side panel (agy --hub or
  Desktop App), automatically rooted in the active session's project directory.
---

# Project Side Shell

Call the `open_shell` MCP tool from the `side-shell` MCP server (`side-shell_open_shell`):

- Pass `directory` if the user specified a folder.
- Pass `command` if the user asked to run a command after opening.
- Pass `restart: true` if the user asked for a fresh shell.
- Otherwise call `open_shell` with `{}` so it opens in the active session's resolved project directory.

Briefly confirm the shell's working directory and remind the user to interact with it in the **Project Shell** side-panel tab.
