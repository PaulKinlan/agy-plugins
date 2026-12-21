---
name: review-diff
description: >-
  Review the current git diff (staged, unstaged, or against main/origin/main)
  using the read-only code-reviewer subagent. Use before committing, opening a
  PR, or when asked to review changes.
---

# Review Git Diff

1. Inspect branch and diff state in the active repository:
   ```bash
   git status -sb && git diff --stat && git diff --cached --stat
   ```
2. Gather the relevant diff:
   - Staged changes: `git diff --cached`
   - Unstaged changes: `git diff`
   - Branch vs base (when clean): `git diff main...HEAD` (or `origin/main...HEAD`)
3. Invoke the `code-reviewer` subagent (via `invoke_subagent` with
   `TypeName: "code-reviewer"`) passing the full diff, list of changed files,
   and a brief note on the intended change.
4. Present the reviewer's prioritized findings and verdict concisely with
   clickable `file://` links. Do not edit files unless the user asks you to fix
   the findings.
