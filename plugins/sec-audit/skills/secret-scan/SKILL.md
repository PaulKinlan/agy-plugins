---
name: secret-scan
description: >-
  Scan the current repository for hardcoded API keys, tokens, private keys, and
  sensitive files, and check dependency security audit tooling. Use when asked
  to audit a repo for leaked secrets or security hygiene.
---

# Secret & Security Scan

1. Run the redacted repository scanner:
   ```bash
   python3 ~/.gemini/config/plugins/sec-audit/scripts/scan-secrets.py repo .
   ```
   (Values are never echoed; only file paths and matched rule names are printed.)
2. Check if dependency audit tools are applicable for the repo:
   - Node: `npm audit --omit=dev` (if `package-lock.json` exists)
   - Rust: `cargo audit` (if installed and `Cargo.lock` exists)
   - Python: `pip-audit` (if installed)
3. Report findings prioritized by severity with remediation steps (rotate keys,
   move secrets to env vars, add to `.gitignore`, clean git history if committed).
