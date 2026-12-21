---
name: craft-commit
description: >-
  Draft a crisp Conventional Commit message or GitHub PR title, summary, and
  test plan from the current git diff. Use when asked to write a commit message,
  prepare a commit, or draft a pull request description.
---

# Craft Commit / PR Description

1. Inspect the changes and recent commit style:
   ```bash
   git status -sb && git log -n 8 --oneline && git diff --cached --stat && git diff --stat
   ```
   Read the staged diff (`git diff --cached`) or unstaged diff (`git diff`) if
   nothing is staged yet.
2. Draft:
   - **Commit message**: Conventional Commits format (`type(scope): imperative summary`
     <= 72 chars), plus a short body explaining *why* (not repeating the diff)
     when the change isn't trivial.
   - **If drafting a PR**: Title, concise Summary bullets, notable Risks /
     Breaking Changes, and a realistic Test Plan listing what actually ran.
3. Ask for confirmation before running `git commit`, `git push`, or
   `gh pr create`.
