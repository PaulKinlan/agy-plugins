#!/usr/bin/env python3
"""Secret and sensitive-file scanner for Antigravity hooks and /secret-scan.

Never echoes matched secret values. Always emits valid JSON and exits 0 in hook modes.
"""

import json
import os
import re
import shutil
import subprocess
import sys

SECRET_PATTERNS = [
    ("private-key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP |ENCRYPTED )?PRIVATE KEY-----")),
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36}\b")),
    ("github-pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{22,}\b")),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z\-_]{35}\b")),
    ("anthropic-key", re.compile(r"\bsk-ant-[A-Za-z0-9\-_]{20,}\b")),
    ("openai-proj-key", re.compile(r"\bsk-proj-[A-Za-z0-9\-_]{20,}\b")),
    ("stripe-live-key", re.compile(r"\bsk_live_[0-9A-Za-z]{24,}\b")),
    ("slack-token", re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b")),
    (
        "credential-assignment",
        re.compile(
            r"""(?i)\b(?:api[_-]?key|secret[_-]?key|auth[_-]?token|access[_-]?token|password|passwd|client[_-]?secret)\b\s*[:=]\s*["']([A-Za-z0-9+/=_\-]{20,})["']"""
        ),
    ),
    (
        "bearer-literal",
        re.compile(r"""(?i)\bAuthorization\s*[:=]\s*["']?Bearer\s+([A-Za-z0-9\-._~+/=]{24,})"""),
    ),
]

PLACEHOLDER_RE = re.compile(
    r"(?i)(example|dummy|sample|placeholder|your[_-]|changeme|replace[_-]?me|test[_-]?key|fake|mock|xxxx|0000|<[^>]+>|\$\{|\bprocess\.env\b|\bos\.environ\b)"
)

EXCLUDED_BASENAMES = {
    ".env.example",
    ".env.sample",
    ".env.template",
    ".env.dist",
    "scan-secrets.py",
}

SENSITIVE_BASENAME_RE = re.compile(
    r"^(\.env(\.(local|production|development|staging|test))?|id_rsa|id_ed25519|id_ecdsa|id_dsa|credentials\.json)$",
    re.IGNORECASE,
)

SENSITIVE_EXT_RE = re.compile(r"\.(pem|key|p12|pfx)$", re.IGNORECASE)

GIT_WRITE_RE = re.compile(r"\bgit\s+(commit|push)\b")


def is_sensitive_filename(path: str) -> bool:
    base = os.path.basename(path)
    if base.lower() in EXCLUDED_BASENAMES:
        return False
    if SENSITIVE_BASENAME_RE.match(base):
        return True
    if SENSITIVE_EXT_RE.search(base):
        return True
    return False


def scan_text(text: str) -> list[str]:
    if not text:
        return []
    hits: set[str] = set()
    for line in text.splitlines():
        if len(line) > 4000:
            continue
        for rule_name, pattern in SECRET_PATTERNS:
            for match in pattern.finditer(line):
                candidate = match.group(1) if match.lastindex else match.group(0)
                if rule_name in ("credential-assignment", "bearer-literal"):
                    if PLACEHOLDER_RE.search(candidate) or PLACEHOLDER_RE.search(line):
                        continue
                else:
                    if PLACEHOLDER_RE.search(candidate):
                        continue
                hits.add(rule_name)
    return sorted(hits)


def emit(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj) + "\n")


def handle_tool_write() -> None:
    payload = json.load(sys.stdin)
    tool_call = payload.get("toolCall") or {}
    args = tool_call.get("args") or {}
    path = str(args.get("Path") or "")
    base = os.path.basename(path)

    if base.lower() in EXCLUDED_BASENAMES:
        emit({})
        return

    chunks: list[str] = []
    if isinstance(args.get("Content"), str):
        chunks.append(args["Content"])
    if isinstance(args.get("Replacement"), str):
        chunks.append(args["Replacement"])
    edits = args.get("Edits")
    if isinstance(edits, list):
        for item in edits:
            if isinstance(item, dict) and isinstance(item.get("Replacement"), str):
                chunks.append(item["Replacement"])

    findings = scan_text("\n".join(chunks))
    if findings:
        rules = ", ".join(findings)
        emit(
            {
                "decision": "force_ask",
                "reason": f"sec-audit detected potential secret(s) in {base or 'file'}: {rules} (values redacted). Confirm before writing.",
            }
        )
    else:
        emit({})


def handle_tool_cmd() -> None:
    payload = json.load(sys.stdin)
    tool_call = payload.get("toolCall") or {}
    args = tool_call.get("args") or {}
    cmd = str(args.get("CommandLine") or "")
    cwd = str(payload.get("cwd") or ".")

    if not GIT_WRITE_RE.search(cmd):
        emit({})
        return

    if not os.path.isdir(cwd):
        cwd = "."

    # Prefer gitleaks if installed for staged commit scans.
    summary: list[str] = []
    gitleaks = shutil.which("gitleaks")
    if gitleaks:
        res = subprocess.run(
            [gitleaks, "protect", "--staged", "--no-banner", "--redact"],
            cwd=cwd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        if res.returncode != 0:
            summary.append("gitleaks flagged staged changes")

    # Always check sensitive staged filenames.
    try:
        names_res = subprocess.run(
            ["git", "-C", cwd, "diff", "--cached", "--name-only"],
            capture_output=True,
            text=True,
            timeout=3,
        )
        if names_res.returncode == 0:
            sens_files = [
                f for f in names_res.stdout.splitlines() if f and is_sensitive_filename(f)
            ]
            if sens_files:
                shown = ", ".join(sens_files[:5])
                summary.append(f"sensitive file(s): {shown}")
    except Exception:
        pass

    # Built-in regex scan on staged added lines only.
    try:
        diff_res = subprocess.run(
            ["git", "-C", cwd, "diff", "--cached", "-U0", "--no-color"],
            capture_output=True,
            text=True,
            timeout=4,
        )
        if diff_res.returncode == 0:
            added_lines: list[str] = []
            for line in diff_res.stdout.splitlines():
                if line.startswith("+") and not line.startswith("+++"):
                    added_lines.append(line[1:])
            hits = scan_text("\n".join(added_lines))
            if hits:
                summary.append(f"patterns: {', '.join(hits)}")
    except Exception:
        pass

    if summary:
        joined = "; ".join(summary)
        emit(
            {
                "decision": "force_ask",
                "reason": f"sec-audit detected potential secrets/sensitive files in staged changes ({joined}; values redacted). Review before committing/pushing.",
            }
        )
    else:
        emit({})


def handle_repo(target_dir: str) -> int:
    root = os.path.abspath(target_dir)
    files: list[str] = []

    res = subprocess.run(
        ["git", "-C", root, "ls-files", "-co", "--exclude-standard"],
        capture_output=True,
        text=True,
        timeout=10,
    )
    if res.returncode == 0:
        files = [os.path.join(root, f) for f in res.stdout.splitlines() if f]
    else:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [
                d for d in dirnames if d not in {".git", "node_modules", "dist", "build", ".venv", "target"}
            ]
            for fn in filenames:
                files.append(os.path.join(dirpath, fn))

    findings: list[dict] = []
    for fpath in files:
        rel = os.path.relpath(fpath, root)
        if is_sensitive_filename(rel):
            findings.append({"file": rel, "type": "sensitive-file", "rules": ["sensitive-filename"]})
        if os.path.basename(rel).lower() in EXCLUDED_BASENAMES:
            continue
        try:
            if not os.path.isfile(fpath) or os.path.getsize(fpath) > 512_000:
                continue
            with open(fpath, "rb") as fh:
                raw = fh.read()
            if b"\x00" in raw:
                continue
            text = raw.decode("utf-8", errors="ignore")
        except Exception:
            continue
        hits = scan_text(text)
        if hits:
            findings.append({"file": rel, "type": "secret-pattern", "rules": hits})

    emit({"root": root, "scannedFiles": len(files), "findings": findings})
    return 0


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "repo"
    if mode == "tool-write":
        try:
            handle_tool_write()
        except Exception:
            emit({})
        return 0
    if mode == "tool-cmd":
        try:
            handle_tool_cmd()
        except Exception:
            emit({})
        return 0
    if mode == "repo":
        target = sys.argv[2] if len(sys.argv) > 2 else "."
        return handle_repo(target)
    emit({})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
