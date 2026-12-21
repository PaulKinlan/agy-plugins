# Secret & Security Audit

Global Antigravity CLI (`agy`) plugin focused strictly on preventing accidental secret/credential leaks in writes, commits, and pushes.

## How It Works

- **`hooks.json`**:
  - `PreToolUse` (`write_file|edit_file`): Scans proposed content/replacements for high-confidence secret patterns (private keys, AWS/GitHub/Google/Anthropic/OpenAI/Stripe/Slack tokens, and hardcoded credential assignments). On match, emits `decision: "force_ask"` without echoing secret values.
  - `PreToolUse` (`run_command`): Intercepts `git commit` and `git push` to scan staged filenames (`.env*`, `id_rsa`, `id_ed25519`, `*.pem`, `*.key`, `credentials.json`, excluding `.env.example`/`.sample`/`.template`) and staged added lines (uses `gitleaks` when installed, else built-in scanner).
- **Skill**: `/secret-scan` runs a full repo scan and guides dependency audits (`npm audit`, `cargo audit`, `pip-audit`).

## Notes

- Secret values are **never** printed in hook reasons or scan reports.
- Placeholder values (`EXAMPLE`, `DUMMY`, `YOUR_`, `CHANGEME`, `REPLACE_ME`, `<token>`, `${...}`, `process.env`) are ignored.
