# Workspace Snapshot

Global Antigravity CLI (`agy`) plugin that provides instant git context at session start and an on-demand `/repo-brief` orientation skill.

## Components

- **`hooks.json`**: Registers the `git-session-snapshot` `SessionStart` hook.
- **`scripts/session-snapshot.sh`**: Emits a compact one-line git snapshot (`repo`, `branch`, `staged/dirty/untracked counts`, `ahead/behind`, and `HEAD` commit) via `injectSteps` when starting inside a git repository; otherwise emits `{}`.
- **`skills/repo-brief/SKILL.md`**: `/repo-brief` skill for producing a structured orientation brief of the current repository.
