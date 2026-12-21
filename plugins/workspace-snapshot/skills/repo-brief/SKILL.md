---
name: repo-brief
description: >-
  Generate a crisp orientation brief of the current repository including git
  branch, working tree status, recent commits, stashes, detected runtimes or
  package managers, and key project scripts. Use when entering a repo or when
  asked for a workspace brief.
---

# Repository Orientation Brief

Collect the repository state in a single command (using the active repo path):

```bash
git rev-parse --show-toplevel --abbrev-ref HEAD && \
git status -sb && \
git log -n 8 --oneline --decorate && \
git stash list -n 5 && \
ls -1
```

Then inspect key manifests if present (for example `package.json`, `pyproject.toml`,
`Cargo.toml`, `go.mod`, `Makefile`, or `README.md`) to summarize:

1. **Repo & Branch**: Name, current branch, upstream ahead/behind, dirty/staged/untracked summary.
2. **Recent History**: Latest commits and any active stashes.
3. **Stack & Tooling**: Detected language/runtime, package manager, and test/build/lint commands.
4. **Notable Risks or Next Steps**: Uncommitted work, missing lockfiles/dependencies, or obvious entrypoints.

Keep the brief concise and scannable with clickable `file://` links.
