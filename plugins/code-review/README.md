# Code Review & Commit Craft

Global Antigravity CLI (`agy`) plugin bundling a read-only `code-reviewer` agent and workflow skills for diff reviews and commit/PR authoring.

## Components

- **`agents/code-reviewer.md`**: Read-only specialist agent (usable via `/agents`, `agy --agent code-reviewer`, or delegated as a subagent). Produces a prioritized findings table with exact `file:line` references, concrete failure scenarios, minimal fixes, and verification gaps.
- **`skills/review-diff/SKILL.md`**: `/review-diff` collects the active git diff and delegates it to `code-reviewer`.
- **`skills/craft-commit/SKILL.md`**: `/craft-commit` drafts a crisp Conventional Commit message or PR description from git changes and confirms before any git/gh write action.
