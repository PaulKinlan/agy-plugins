#!/usr/bin/env python3
"""Dynamic session namer for Google Antigravity (agy) Agent View.

Updates conversation titles via the local ConversationService HTTP+JSON API
with Unicode color status dots, alert tags, resolved project directory, and
evolving multi-turn intent.

Standard library only. Designed to always fail open when invoked as a hook.
"""

from __future__ import annotations

import argparse
import copy
import datetime
import json
import os
import pathlib
import re
import shlex
import sys
import tempfile
import urllib.error
import urllib.request
from typing import Any

# ---------------------------------------------------------------------------
# Constants & Defaults
# ---------------------------------------------------------------------------

DEFAULT_CONFIG: dict[str, Any] = {
    "enabled": True,
    "max_title_len": 58,
    "max_dir_len": 18,
    "show_branch": False,
    "container_dirs": ["~", "~/Code", "~/Work", "~/Projects", "~/src", "~/repos"],
    "colors": {
        "error": "🔴",
        "warning": "🟠",
        "editing": "🟡",
        "passing": "🟢",
        "shipped": "🟣",
        "exploring": "🔵",
    },
    "debug": False,
}

PROJECT_MARKERS = (
    ".git",
    "plugin.json",
    "package.json",
    "Cargo.toml",
    "go.mod",
    "pyproject.toml",
    "wrangler.jsonc",
    "wrangler.toml",
    "CMakeLists.txt",
    "Makefile",
    "deno.json",
    "bunfig.toml",
)

EDIT_TOOLS = {
    "edit_file",
    "write_file",
    "write_to_file",
    "replace_file_content",
    "multi_replace_file_content",
}

SEARCH_LIST_TOOLS = {
    "grep_search",
    "find_by_name",
    "list_dir",
}

READ_TOOLS = {
    "read_file",
    "view_file",
}

PATH_ARG_KEYS = (
    "Path",
    "path",
    "TargetFile",
    "AbsolutePath",
    "SearchPath",
    "SearchDirectory",
    "DirectoryPath",
)

TRANSIENT_ALERT_TAGS = {"question", "canceled", "limit", "error"}
VERIFY_KINDS = {"test", "build", "typecheck", "lint"}

FAILURE_TAG_BY_KIND = {
    "build": "build fail",
    "test": "test fail",
    "typecheck": "type err",
    "lint": "lint fail",
    "deploy": "deploy fail",
    "git_ship": "git fail",
    "git_other": "git fail",
    "other": "cmd err",
}

CLASSIFICATION_PRIORITY = {
    "deploy": 9,
    "test": 8,
    "build": 7,
    "typecheck": 6,
    "lint": 5,
    "git_ship": 4,
    "git_other": 3,
    "probe": 2,
    "other": 1,
}

SHORT_CONFIRMATIONS = {
    "yes",
    "y",
    "yep",
    "yeah",
    "yup",
    "ok",
    "okay",
    "k",
    "sure",
    "proceed",
    "continue",
    "go ahead",
    "go",
    "do it",
    "sounds good",
    "lgtm",
    "looks good",
    "thanks",
    "thank you",
    "thx",
    "ty",
    "try again",
    "retry",
    "fix it",
    "ship it",
    "approved",
    "approve",
    "next",
    "resume",
    "carry on",
    "great",
    "nice",
    "perfect",
    "done",
}

BOOTSTRAP_RE = re.compile(
    r"^\s*(?:git\s+clone|clone|git\s+pull|pull|cd|open|switch\s+to|go\s+to|set\s+(?:the\s+)?dir(?:ectory)?\s+to)\b",
    re.IGNORECASE,
)

BOOTSTRAP_TAIL_ACTION_RE = re.compile(
    r"\b(?:and|then)\s+(?:fix|add|build|create|implement|update|refactor|debug|investigate|write|test|run|check|remove|delete|rename|review|deploy|optimize|design)\b",
    re.IGNORECASE,
)

FILLER_PREFIX_PATTERNS = (
    re.compile(r"^\s*(?:hey|hi|hello)[,!.\s]+", re.IGNORECASE),
    re.compile(r"^\s*(?:actually|also|now|next|btw|fyi|ok(?:ay)?|alright)[,!.\s]+", re.IGNORECASE),
    re.compile(r"^\s*(?:i\s+would\s+like(?:\s+you\s+to|\s+to|\s+a\s+new|\s+an|\s+a)?)\s+", re.IGNORECASE),
    re.compile(r"^\s*(?:i\s+want(?:\s+you\s+to|\s+to|\s+a\s+new|\s+an|\s+a)?)\s+", re.IGNORECASE),
    re.compile(r"^\s*(?:i\s+need(?:\s+you\s+to|\s+to)?)\s+", re.IGNORECASE),
    re.compile(r"^\s*(?:i(?:'|’)d\s+like(?:\s+you\s+to|\s+to|\s+a\s+new|\s+an|\s+a)?)\s+", re.IGNORECASE),
    re.compile(r"^\s*(?:can\s+you(?:\s+please)?)\s+", re.IGNORECASE),
    re.compile(r"^\s*(?:could\s+you(?:\s+please)?)\s+", re.IGNORECASE),
    re.compile(r"^\s*(?:would\s+you(?:\s+please)?)\s+", re.IGNORECASE),
    re.compile(r"^\s*(?:please)\s+", re.IGNORECASE),
    re.compile(r"^\s*(?:help\s+me(?:\s+to)?)\s+", re.IGNORECASE),
    re.compile(r"^\s*(?:let(?:'|’)s)\s+", re.IGNORECASE),
    re.compile(r"^\s*(?:we\s+need\s+to)\s+", re.IGNORECASE),
    re.compile(r"^\s*(?:go\s+ahead\s+and)\s+", re.IGNORECASE),
    re.compile(r"^\s*(?:make\s+sure\s+to)\s+", re.IGNORECASE),
)

USER_REQUEST_RE = re.compile(
    r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>",
    re.DOTALL | re.IGNORECASE,
)

EXIT_CODE_TEXT_RE = re.compile(r"Command exited with code\s+([1-9]\d*)")
EXIT_CODE_ZERO_TEXT_RE = re.compile(r"Command exited with code\s+0\b")

LS_TIMEOUT_SECONDS = 1.5
TRANSCRIPT_TAIL_BYTES = 32 * 1024

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


def get_config_path() -> pathlib.Path:
    plugin_data = os.environ.get("PLUGIN_DATA", "").strip()
    if plugin_data:
        return pathlib.Path(plugin_data) / "config.json"
    return pathlib.Path.home() / ".gemini" / "antigravity-cli" / "session-namer-config.json"


def load_config() -> dict[str, Any]:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    path = get_config_path()
    try:
        if path.is_file():
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for key, val in raw.items():
                    if key == "colors" and isinstance(val, dict):
                        cfg["colors"].update({str(k): str(v) for k, v in val.items()})
                    elif key in cfg:
                        cfg[key] = val
    except Exception:
        pass
    return cfg


def save_config(cfg: dict[str, Any]) -> pathlib.Path:
    path = get_config_path()
    _atomic_write_json(path, cfg)
    return path


def _parse_config_value(key: str, raw_value: str) -> Any:
    if key == "enabled" or key == "show_branch" or key == "debug":
        lowered = raw_value.strip().lower()
        if lowered in ("true", "1", "yes", "on"):
            return True
        if lowered in ("false", "0", "no", "off"):
            return False
        raise ValueError(f"Expected boolean for {key}, got {raw_value!r}")
    if key in ("max_title_len", "max_dir_len"):
        val = int(raw_value.strip())
        if val < 4:
            raise ValueError(f"{key} must be >= 4")
        return val
    if key == "container_dirs":
        try:
            parsed = json.loads(raw_value)
            if isinstance(parsed, list):
                return [str(x) for x in parsed]
        except json.JSONDecodeError:
            pass
        return [item.strip() for item in raw_value.split(",") if item.strip()]
    return raw_value


# ---------------------------------------------------------------------------
# State Persistence
# ---------------------------------------------------------------------------


def _atomic_write_json(path: pathlib.Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def get_state_path(conversation_id: str, artifact_dir: str = "") -> pathlib.Path:
    if artifact_dir:
        return pathlib.Path(artifact_dir) / "scratch" / "session_namer_state.json"
    safe_id = re.sub(r"[^a-zA-Z0-9._-]", "_", conversation_id or "default")
    plugin_data = os.environ.get("PLUGIN_DATA", "").strip()
    if plugin_data:
        return pathlib.Path(plugin_data) / "state" / f"{safe_id}.json"
    return (
        pathlib.Path.home()
        / ".gemini"
        / "antigravity-cli"
        / "cache"
        / "session-namer"
        / f"{safe_id}.json"
    )


def default_state(conversation_id: str = "") -> dict[str, Any]:
    return {
        "conversation_id": conversation_id,
        "dir_scores": {},
        "last_dir": "",
        "project_name": "",
        "intent": "",
        "intent_is_bootstrap": False,
        "intent_locked": False,
        "title_frozen": False,
        "frozen_title": "",
        "status": "exploring",
        "alert_tag": "",
        "has_edits": False,
        "verified_after_edit": False,
        "last_failed_kind": "",
        "last_sent_title": "",
        "turn_count": 0,
        "recent_files": [],
        "updated_at": "",
    }


def load_state(conversation_id: str, artifact_dir: str = "") -> dict[str, Any]:
    state = default_state(conversation_id)
    path = get_state_path(conversation_id, artifact_dir)
    try:
        if path.is_file():
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                state.update(raw)
                if not isinstance(state.get("dir_scores"), dict):
                    state["dir_scores"] = {}
                if not isinstance(state.get("recent_files"), list):
                    state["recent_files"] = []
    except Exception:
        pass
    if conversation_id and not state.get("conversation_id"):
        state["conversation_id"] = conversation_id
    return state


def save_state(state: dict[str, Any], artifact_dir: str = "") -> None:
    state["updated_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    conv_id = str(state.get("conversation_id") or "")
    path = get_state_path(conv_id, artifact_dir)
    try:
        _atomic_write_json(path, state)
    except Exception:
        pass


def _debug_log(cfg: dict[str, Any], message: str) -> None:
    if not cfg.get("debug"):
        return
    try:
        log_path = get_config_path().parent / "session-namer-debug.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        ts = datetime.datetime.now(datetime.timezone.utc).isoformat()
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(f"[{ts}] {message}\n")
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Directory & Project Resolution
# ---------------------------------------------------------------------------


def _normalize_dir_list(dirs: list[str]) -> list[str]:
    result: list[str] = []
    for d in dirs:
        if not d:
            continue
        expanded = os.path.normpath(os.path.expanduser(d))
        result.append(expanded)
    return result


def _extract_plugin_path_info(norm_path: str) -> tuple[str, str] | None:
    """Detect ~/.gemini/config/plugins/<name>/... and return (root, 'plugin:<name>')."""
    plugins_root = os.path.normpath(os.path.expanduser("~/.gemini/config/plugins"))
    prefix = plugins_root.rstrip(os.sep) + os.sep
    if norm_path.startswith(prefix):
        rest = norm_path[len(prefix) :]
        plugin_name = rest.split(os.sep, 1)[0].strip()
        if plugin_name:
            return os.path.join(plugins_root, plugin_name), f"plugin:{plugin_name}"
    return None


def is_ignored_path(path_str: str, tool_name: str = "") -> bool:
    if not path_str:
        return True
    norm = os.path.normpath(os.path.expanduser(path_str))
    # Special case: plugin authoring under ~/.gemini/config/plugins/<name>
    if _extract_plugin_path_info(norm) is not None and tool_name in EDIT_TOOLS:
        return False
    home = os.path.normpath(os.path.expanduser("~"))
    gemini_dir = os.path.join(home, ".gemini")
    if norm.startswith(gemini_dir + os.sep):
        rel = norm[len(gemini_dir) + 1 :]
        if rel.startswith("antigravity"):
            return True
        if rel.startswith("config" + os.sep):
            return True
    if norm.startswith(os.path.join(home, ".agents") + os.sep) or norm == os.path.join(
        home, ".agents"
    ):
        return True
    for sys_prefix in ("/tmp", "/var", "/usr", "/etc", "/proc", "/sys", "/dev"):
        if norm == sys_prefix or norm.startswith(sys_prefix + os.sep):
            return True
    return False


def _is_under_dir(path: str, parent: str) -> bool:
    parent_clean = parent.rstrip(os.sep)
    if not parent_clean:
        return path.startswith(os.sep)
    return path == parent_clean or path.startswith(parent_clean + os.sep)


def find_project_root(
    path_str: str,
    container_dirs: list[str] | None = None,
) -> tuple[str, str]:
    """Return (project_root_dir, display_name) for a file or directory path."""
    if not path_str:
        return "", ""
    norm = os.path.normpath(os.path.expanduser(path_str))
    plugin_info = _extract_plugin_path_info(norm)
    if plugin_info is not None:
        return plugin_info

    containers = _normalize_dir_list(container_dirs or DEFAULT_CONFIG["container_dirs"])
    container_set = set(containers)
    home = os.path.normpath(os.path.expanduser("~"))

    # Start from directory (if path exists as a file, or looks like a file path)
    if os.path.isdir(norm):
        start_dir = norm
    elif os.path.isfile(norm):
        start_dir = os.path.dirname(norm)
    else:
        base = os.path.basename(norm)
        # Heuristic for non-existent file paths (e.g., unit tests or not-yet-created files)
        if "." in base and not base.startswith(".") and not path_str.endswith(os.sep):
            start_dir = os.path.dirname(norm)
        else:
            start_dir = norm

    # Walk upward looking for project markers, stopping before container dirs or /
    cur = start_dir
    while cur and cur != os.sep and cur not in container_set:
        if any(os.path.exists(os.path.join(cur, marker)) for marker in PROJECT_MARKERS):
            return cur, os.path.basename(cur) or cur
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent

    # Fallback: if inside <container>/<child>/..., use <container>/<child>
    # Prefer the most specific container dir (longest match).
    for container in sorted(containers, key=len, reverse=True):
        c_prefix = container.rstrip(os.sep) + os.sep
        if start_dir.startswith(c_prefix):
            rel = start_dir[len(c_prefix) :]
            first_seg = rel.split(os.sep, 1)[0]
            if first_seg:
                root = os.path.join(container, first_seg)
                return root, first_seg

    if start_dir == home:
        return home, "~"
    return start_dir, os.path.basename(start_dir) or start_dir


def _repo_name_from_url(url: str) -> str:
    cleaned = url.strip().rstrip("/")
    if ":" in cleaned and not cleaned.startswith(("http://", "https://", "ssh://", "file://")):
        # git@github.com:org/repo.git
        cleaned = cleaned.split(":", 1)[1]
    name = cleaned.rsplit("/", 1)[-1]
    if name.endswith(".git"):
        name = name[:-4]
    return name


def _resolve_relative_path(raw: str, base_dir: str) -> str:
    expanded = os.path.expanduser(raw.strip())
    if os.path.isabs(expanded):
        return os.path.normpath(expanded)
    if base_dir:
        return os.path.normpath(os.path.join(os.path.expanduser(base_dir), expanded))
    return os.path.normpath(expanded)


def _split_shell_segments(command: str) -> list[str]:
    """Split a shell command line on &&, ||, ;, and newlines respecting quotes."""
    segments: list[str] = []
    buf: list[str] = []
    in_single = False
    in_double = False
    escape = False
    i = 0
    n = len(command)
    while i < n:
        ch = command[i]
        if escape:
            buf.append(ch)
            escape = False
            i += 1
            continue
        if ch == "\\" and not in_single:
            buf.append(ch)
            escape = True
            i += 1
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            buf.append(ch)
            i += 1
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            buf.append(ch)
            i += 1
            continue
        if not in_single and not in_double:
            if ch in (";", "\n"):
                seg = "".join(buf).strip()
                if seg:
                    segments.append(seg)
                buf = []
                i += 1
                continue
            if ch in ("&", "|") and i + 1 < n and command[i + 1] == ch:
                seg = "".join(buf).strip()
                if seg:
                    segments.append(seg)
                buf = []
                i += 2
                continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        segments.append(tail)
    return segments


def _tokenize_segment(segment: str) -> list[str]:
    try:
        return shlex.split(segment, posix=True)
    except ValueError:
        return segment.split()


def _parse_command_paths(
    command: str,
    cwd: str,
    workspace_paths: list[str],
    container_dirs: list[str],
) -> list[tuple[str, float]]:
    hits: list[tuple[str, float]] = []
    effective_cwd = cwd or (workspace_paths[0] if workspace_paths else "")
    norm_containers = _normalize_dir_list(container_dirs)
    norm_workspaces = _normalize_dir_list(workspace_paths)
    # Exclude bare home from generic absolute-path scanning to avoid noise
    home = os.path.normpath(os.path.expanduser("~"))
    scan_roots = [c for c in norm_containers if c != home] + [
        w for w in norm_workspaces if w != home
    ]

    for segment in _split_shell_segments(command):
        tokens = _tokenize_segment(segment)
        if not tokens:
            continue
        # Strip leading VAR=val assignments
        idx = 0
        while idx < len(tokens) and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tokens[idx]):
            idx += 1
        if idx >= len(tokens):
            continue
        cmd = os.path.basename(tokens[idx])
        rest = tokens[idx + 1 :]

        if cmd == "cd" and rest:
            target = rest[0]
            if target != "-":
                resolved = _resolve_relative_path(target, effective_cwd)
                effective_cwd = resolved
                if not is_ignored_path(resolved):
                    hits.append((resolved, 4.0))
        elif cmd == "git" and rest:
            if "-C" in rest:
                c_pos = rest.index("-C")
                if c_pos + 1 < len(rest):
                    target = _resolve_relative_path(rest[c_pos + 1], effective_cwd)
                    if not is_ignored_path(target):
                        hits.append((target, 4.0))
            if "clone" in rest:
                clone_pos = rest.index("clone")
                clone_args = [t for t in rest[clone_pos + 1 :] if not t.startswith("-")]
                if clone_args:
                    url = clone_args[0]
                    dest = clone_args[1] if len(clone_args) >= 2 else _repo_name_from_url(url)
                    if dest:
                        resolved = _resolve_relative_path(dest, effective_cwd)
                        if not is_ignored_path(resolved):
                            hits.append((resolved, 4.0))
        # Scan absolute paths inside scan_roots (e.g., npm --prefix /home/u/Code/foo/...)
        for tok in tokens:
            if tok.startswith("/") or tok.startswith("~/"):
                expanded = os.path.normpath(os.path.expanduser(tok))
                if is_ignored_path(expanded):
                    continue
                if any(_is_under_dir(expanded, root) and expanded != root for root in scan_roots):
                    hits.append((expanded, 2.0))
    return hits


def extract_paths_from_tool_call(
    tool_name: str,
    args: dict[str, Any],
    cwd: str,
    workspace_paths: list[str],
    container_dirs: list[str],
) -> list[tuple[str, float]]:
    """Extract weighted (path, weight) hits from a tool call."""
    hits: list[tuple[str, float]] = []
    if not isinstance(args, dict):
        return hits

    if tool_name == "run_command":
        cmd = args.get("CommandLine") or args.get("command") or ""
        if isinstance(cmd, str) and cmd.strip():
            hits.extend(_parse_command_paths(cmd, cwd, workspace_paths, container_dirs))
        return hits

    if tool_name in EDIT_TOOLS:
        weight = 5.0
    elif tool_name in SEARCH_LIST_TOOLS:
        weight = 1.5
    elif tool_name in READ_TOOLS:
        weight = 1.0
    else:
        return hits

    for key in PATH_ARG_KEYS:
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            resolved = _resolve_relative_path(val, cwd)
            if not is_ignored_path(resolved, tool_name):
                hits.append((resolved, weight))
    return hits


def _project_display_name(root_dir: str, container_dirs: list[str]) -> str:
    plugin_info = _extract_plugin_path_info(root_dir)
    if plugin_info is not None:
        return plugin_info[1]
    _, name = find_project_root(root_dir, container_dirs)
    return name or os.path.basename(root_dir) or root_dir


def update_dir_focus(
    state: dict[str, Any],
    hits: list[tuple[str, float]],
    cwd: str,
    workspace_paths: list[str],
    container_dirs: list[str],
) -> None:
    scores: dict[str, float] = {}
    for k, v in (state.get("dir_scores") or {}).items():
        try:
            scores[str(k)] = float(v)
        except (TypeError, ValueError):
            continue

    norm_containers = set(_normalize_dir_list(container_dirs))
    last_dir = str(state.get("last_dir") or "")

    for raw_path, weight in hits:
        root, _ = find_project_root(raw_path, container_dirs)
        if not root or root in norm_containers:
            continue
        if weight >= 3.0 and last_dir and root != last_dir:
            for existing_key in list(scores.keys()):
                scores[existing_key] = round(scores[existing_key] * 0.85, 4)
        scores[root] = round(scores.get(root, 0.0) + float(weight), 4)
        if weight >= 3.0:
            last_dir = root

    state["dir_scores"] = scores
    state["last_dir"] = last_dir

    if scores:
        best_dir = max(scores.items(), key=lambda item: (item[1], item[0] == last_dir))[0]
        state["project_name"] = _project_display_name(best_dir, container_dirs)
    elif not state.get("project_name"):
        fallback_source = cwd or (workspace_paths[0] if workspace_paths else "")
        if fallback_source and not is_ignored_path(fallback_source):
            root, name = find_project_root(fallback_source, container_dirs)
            if name and root not in norm_containers:
                state["project_name"] = name
                if root and not state.get("last_dir"):
                    state["last_dir"] = root


def get_best_project_dir(state: dict[str, Any], cwd: str = "", workspace_paths: list[str] | None = None) -> str:
    scores = state.get("dir_scores") or {}
    if scores:
        return max(scores.items(), key=lambda item: float(item[1]))[0]
    if state.get("last_dir"):
        return str(state["last_dir"])
    if cwd:
        return cwd
    if workspace_paths:
        return workspace_paths[0]
    return ""


def get_git_branch(project_dir: str) -> str:
    """Fast branch lookup by reading .git/HEAD directly (no subprocess)."""
    if not project_dir:
        return ""
    git_path = pathlib.Path(project_dir) / ".git"
    try:
        if git_path.is_file():
            # Worktree/submodule gitdir pointer
            text = git_path.read_text(encoding="utf-8").strip()
            if text.startswith("gitdir:"):
                target = text.split(":", 1)[1].strip()
                git_dir = pathlib.Path(target)
                if not git_dir.is_absolute():
                    git_dir = pathlib.Path(project_dir) / git_dir
            else:
                return ""
        elif git_path.is_dir():
            git_dir = git_path
        else:
            return ""
        head_file = git_dir / "HEAD"
        if not head_file.is_file():
            return ""
        head = head_file.read_text(encoding="utf-8").strip()
        if head.startswith("ref: refs/heads/"):
            branch = head[len("ref: refs/heads/") :].strip()
            if branch in ("main", "master"):
                return ""
            return branch
    except Exception:
        return ""
    return ""


# ---------------------------------------------------------------------------
# Command Classification & Failure Detection
# ---------------------------------------------------------------------------


def _classify_single_segment(segment: str) -> str:
    tokens = _tokenize_segment(segment)
    if not tokens:
        return "other"

    idx = 0
    while idx < len(tokens) and (
        re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tokens[idx])
        or tokens[idx] in ("env", "sudo", "time", "nice", "command", "nohup")
    ):
        idx += 1
    if idx >= len(tokens):
        return "other"

    raw_cmd = os.path.basename(tokens[idx])
    rest = tokens[idx + 1 :]
    low_tokens = [t.lower() for t in tokens[idx:]]
    joined = " ".join(low_tokens)

    # Strip package runner prefixes
    if raw_cmd in ("npx", "bunx", "pnpm", "yarn") and rest:
        if raw_cmd == "npx" or raw_cmd == "bunx":
            sub_idx = 0
            while sub_idx < len(rest) and rest[sub_idx].startswith("-"):
                sub_idx += 1
            if sub_idx < len(rest):
                raw_cmd = os.path.basename(rest[sub_idx])
                rest = rest[sub_idx + 1 :]
                low_tokens = [raw_cmd.lower()] + [t.lower() for t in rest]
                joined = " ".join(low_tokens)

    # Deploy commands
    if raw_cmd == "wrangler" and any(t in ("deploy", "publish") for t in low_tokens[1:]):
        return "deploy"
    if raw_cmd == "cf" and "deploy" in low_tokens[1:]:
        return "deploy"
    if raw_cmd in ("vercel", "netlify", "flyctl", "fly") and (
        raw_cmd in ("vercel", "netlify") and "deploy" in low_tokens[1:]
        or raw_cmd in ("flyctl", "fly") and "deploy" in low_tokens[1:]
    ):
        return "deploy"
    if raw_cmd in ("npm", "pnpm", "yarn", "bun", "make", "just") and any(
        t == "deploy" for t in low_tokens[1:4]
    ):
        return "deploy"
    if raw_cmd == "docker" and "push" in low_tokens[1:3]:
        return "deploy"
    if raw_cmd == "kubectl" and "apply" in low_tokens[1:3]:
        return "deploy"

    # Git commands
    if raw_cmd == "git":
        sub = ""
        i = 0
        while i < len(rest):
            if rest[i] == "-C":
                i += 2
                continue
            if rest[i].startswith("-"):
                i += 1
                continue
            sub = rest[i].lower()
            break
        if sub in ("commit", "push", "tag", "release"):
            return "git_ship"
        if sub in ("diff", "status", "log", "show", "branch", "rev-parse", "ls-files", "grep"):
            return "probe"
        return "git_other"

    if raw_cmd == "gh" and len(low_tokens) >= 3 and low_tokens[1] == "pr" and low_tokens[2] in (
        "create",
        "merge",
    ):
        return "git_ship"

    # Test commands
    if raw_cmd in ("pytest", "vitest", "jest", "mocha", "ava", "playwright", "cypress", "phpunit"):
        return "test"
    if raw_cmd in ("cargo", "go", "dotnet", "mix", "deno", "bun", "npm", "pnpm", "yarn", "make", "just"):
        if any(t in ("test", "tests", "unittest", "e2e", "spec") for t in low_tokens[1:4]):
            return "test"
    if raw_cmd in ("python", "python3") and (
        "pytest" in low_tokens or "unittest" in low_tokens
    ):
        return "test"
    if raw_cmd == "node" and "--test" in low_tokens:
        return "test"

    # Typecheck commands
    if raw_cmd in ("tsc", "mypy", "pyright", "pyre", "flow", "vue-tsc", "svelte-check"):
        return "typecheck"
    if raw_cmd in ("npm", "pnpm", "yarn", "bun", "deno", "make", "just"):
        if any(t in ("typecheck", "type-check", "types", "check") for t in low_tokens[1:4]):
            return "typecheck"
    if raw_cmd == "cargo" and len(low_tokens) >= 2 and low_tokens[1] == "check":
        return "typecheck"
    if raw_cmd == "go" and len(low_tokens) >= 2 and low_tokens[1] == "vet":
        return "typecheck"

    # Lint commands
    if raw_cmd in (
        "eslint",
        "ruff",
        "flake8",
        "pylint",
        "biome",
        "prettier",
        "stylelint",
        "shellcheck",
        "golangci-lint",
        "rubocop",
        "clippy",
    ):
        return "lint"
    if raw_cmd == "cargo" and len(low_tokens) >= 2 and low_tokens[1] == "clippy":
        return "lint"
    if raw_cmd in ("npm", "pnpm", "yarn", "bun", "deno", "make", "just"):
        if any(t in ("lint", "lint:fix", "format", "fmt", "format:check") for t in low_tokens[1:4]):
            return "lint"

    # Build commands
    if raw_cmd in ("vite", "webpack", "esbuild", "rollup", "turbo", "tsc", "cmake", "ninja", "gradle", "mvn", "gcc", "g++", "clang", "rustc"):
        return "build"
    if raw_cmd in ("npm", "pnpm", "yarn", "bun", "cargo", "go", "dotnet", "docker", "make", "just", "next", "astro", "nuxt"):
        if any(t in ("build", "compile", "bundle", "pkg", "package") for t in low_tokens[1:4]):
            return "build"
    if raw_cmd == "make" and not rest:
        return "build"
    if re.search(r"\b(npm|pnpm|yarn|bun)\s+(run\s+)?build\b", joined):
        return "build"

    # Benign probes (non-zero exit should not turn the session red)
    if raw_cmd in (
        "grep",
        "egrep",
        "fgrep",
        "rg",
        "ag",
        "which",
        "type",
        "test",
        "[",
        "[[",
        "diff",
        "cmp",
        "ls",
        "find",
        "stat",
        "pgrep",
        "pidof",
        "cat",
        "head",
        "tail",
    ):
        return "probe"
    if raw_cmd == "command" and rest and rest[0] == "-v":
        return "probe"
    if raw_cmd == "cd":
        return "probe"

    return "other"


def classify_command(command: str) -> str:
    """Classify a possibly compound shell command by its highest-priority segment."""
    if not command or not command.strip():
        return "other"
    best = "other"
    best_prio = 0
    for segment in _split_shell_segments(command):
        seg_kind = _classify_single_segment(segment)
        prio = CLASSIFICATION_PRIORITY.get(seg_kind, 0)
        if prio > best_prio:
            best = seg_kind
            best_prio = prio
    return best


def _command_is_pr_create(command: str) -> bool:
    return bool(re.search(r"\bgh\s+pr\s+create\b", command))


def detect_command_failure_from_transcript(
    transcript_path: str,
    step_idx: int | None = None,
) -> bool:
    """Inspect tail of transcript.jsonl to determine if a run_command exited non-zero."""
    if not transcript_path:
        return False
    p = pathlib.Path(transcript_path)
    if not p.is_file():
        return False
    try:
        size = p.stat().st_size
        with p.open("rb") as fh:
            if size > TRANSCRIPT_TAIL_BYTES:
                fh.seek(size - TRANSCRIPT_TAIL_BYTES)
                chunk = fh.read()
                # Drop partial first line
                nl = chunk.find(b"\n")
                if nl != -1:
                    chunk = chunk[nl + 1 :]
            else:
                chunk = fh.read()
        lines = chunk.decode("utf-8", errors="replace").splitlines()
    except Exception:
        return False

    fallback_result: bool | None = None
    for line in reversed(lines):
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue

        row_step = obj.get("step_index")
        if row_step is None:
            row_step = obj.get("stepIdx")

        exit_code = obj.get("exit_code")
        content = obj.get("content") if isinstance(obj.get("content"), str) else ""

        detected: bool | None = None
        if isinstance(exit_code, int):
            detected = exit_code != 0
        elif EXIT_CODE_TEXT_RE.search(content):
            detected = True
        elif EXIT_CODE_ZERO_TEXT_RE.search(content):
            detected = False

        if step_idx is not None and row_step == step_idx and detected is not None:
            return detected
        if fallback_result is None and detected is not None:
            fallback_result = detected

    return bool(fallback_result) if fallback_result is not None else False


# ---------------------------------------------------------------------------
# Intent Extraction & Evolution
# ---------------------------------------------------------------------------


def clean_user_input(raw: str) -> str:
    if not raw or not isinstance(raw, str):
        return ""
    match = USER_REQUEST_RE.search(raw)
    text = match.group(1) if match else raw
    # Strip metadata blocks if present without USER_REQUEST wrapper
    text = re.sub(r"<ADDITIONAL_METADATA>.*?</ADDITIONAL_METADATA>", " ", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<USER_SETTINGS_CHANGE>.*?</USER_SETTINGS_CHANGE>", " ", text, flags=re.DOTALL | re.IGNORECASE)
    # Strip fenced code blocks
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    # Strip URLs
    text = re.sub(r"https?://\S+", " ", text)
    # Strip inline backticks keeping inner text
    text = re.sub(r"`([^`]+)`", r"\1", text)
    # Collapse whitespace
    text = re.sub(r"\s+", " ", text).strip()
    return text


def is_confirmation(text: str) -> bool:
    if not text:
        return True
    normalized = re.sub(r"[^\w\s]", "", text.lower()).strip()
    if not normalized:
        return True
    if normalized in SHORT_CONFIRMATIONS:
        return True
    words = normalized.split()
    if len(words) <= 2 and words[0] in ("yes", "ok", "okay", "sure", "yep", "yeah", "lgtm", "proceed", "continue"):
        return True
    return False


def is_bootstrap(text: str) -> bool:
    if not text:
        return False
    if not BOOTSTRAP_RE.search(text):
        return False
    # If the prompt also includes a substantive follow-up task, it's not pure bootstrap.
    if BOOTSTRAP_TAIL_ACTION_RE.search(text):
        return False
    # Keep pure short setup prompts classified as bootstrap
    return len(text.split()) <= 14


def _sentence_case(text: str) -> str:
    if not text:
        return ""
    return text[0].upper() + text[1:]


def _truncate_words(text: str, limit: int) -> str:
    text = text.strip()
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    if limit == 1:
        return "…"
    cut = text[: limit - 1]
    space = cut.rfind(" ")
    if space >= max(4, (limit - 1) // 2):
        cut = cut[:space]
    cut = cut.rstrip(" ,;:-·.")
    return cut + "…"


def distill_intent(text: str, project_name: str = "") -> str:
    if not text:
        return ""
    s = text.strip()

    # Slash command normalization: /review-diff -> Review diff
    slash_match = re.match(r"^/([a-zA-Z0-9_-]+)(?:\s+(.*))?$", s)
    if slash_match:
        cmd_name = slash_match.group(1).replace("-", " ").replace("_", " ")
        rest = (slash_match.group(2) or "").strip()
        s = f"{cmd_name} {rest}".strip() if rest else cmd_name

    # Repeatedly strip leading conversational filler
    for _ in range(4):
        changed = False
        for pat in FILLER_PREFIX_PATTERNS:
            new_s = pat.sub("", s).strip()
            if new_s != s:
                s = new_s
                changed = True
                break
        if not changed:
            break

    # Take first substantive clause
    clause_split = re.split(r"(?<=[.!?])\s+|\s+-\s+|\s+—\s+", s, maxsplit=1)
    if clause_split and clause_split[0].strip():
        s = clause_split[0].strip()

    # Strip trailing punctuation
    s = s.rstrip(" .!?,;:")

    # Strip redundant leading reference to project_name (e.g., "in chores, " / "for chores ")
    if project_name and project_name not in ("~", "."):
        clean_proj = project_name.removeprefix("plugin:")
        proj_esc = re.escape(clean_proj)
        s = re.sub(
            rf"^(?:in|for|on|inside|from)\s+(?:the\s+)?{proj_esc}(?:\s+repo|\s+project|\s+dir)?[,:\s]+",
            "",
            s,
            flags=re.IGNORECASE,
        ).strip()
        # Also remove leading "project_name:" prefix
        s = re.sub(rf"^{proj_esc}[:\s-]+", "", s, flags=re.IGNORECASE).strip()

    # Remove trailing polite filler
    s = re.sub(r"\s+(?:please|thanks|thank\s+you)\s*$", "", s, flags=re.IGNORECASE).strip()
    s = s.rstrip(" .!?,;:")

    if not s:
        return ""
    s = _sentence_case(s)
    return _truncate_words(s, 36)


def infer_activity_intent(state: dict[str, Any]) -> str:
    recent = state.get("recent_files") or []
    if not recent:
        return ""
    basename = os.path.basename(str(recent[-1]))
    if not basename:
        return ""
    if state.get("last_failed_kind") == "test":
        return _truncate_words(f"Fix {basename} tests", 36)
    if state.get("has_edits"):
        return _truncate_words(f"Edit {basename}", 36)
    return _truncate_words(f"Inspect {basename}", 36)


def _record_recent_file(state: dict[str, Any], path_str: str) -> None:
    if not path_str or is_ignored_path(path_str):
        return
    recent = list(state.get("recent_files") or [])
    norm = os.path.normpath(os.path.expanduser(path_str))
    if norm in recent:
        recent.remove(norm)
    recent.append(norm)
    state["recent_files"] = recent[-8:]


# ---------------------------------------------------------------------------
# Title Formatting
# ---------------------------------------------------------------------------


def _all_known_dots(config: dict[str, Any]) -> set[str]:
    dots = set(DEFAULT_CONFIG["colors"].values())
    for val in (config.get("colors") or {}).values():
        if isinstance(val, str) and val:
            dots.add(val)
    return dots


def format_title(state: dict[str, Any], config: dict[str, Any]) -> str:
    if state.get("title_frozen") and state.get("frozen_title"):
        return str(state["frozen_title"])

    colors = config.get("colors") or DEFAULT_CONFIG["colors"]
    status = str(state.get("status") or "exploring")
    dot = str(colors.get(status) or colors.get("exploring") or "🔵")

    max_title_len = int(config.get("max_title_len", 58))
    max_dir_len = int(config.get("max_dir_len", 18))

    raw_dir = str(state.get("project_name") or "").strip() or "session"
    dir_label = _truncate_words(raw_dir, max_dir_len)

    if config.get("show_branch"):
        best_dir = get_best_project_dir(state)
        branch = get_git_branch(best_dir)
        if branch:
            short_branch = _truncate_words(branch, 12)
            dir_label = f"{dir_label}@{short_branch}"

    alert_tag = str(state.get("alert_tag") or "").strip()
    if alert_tag:
        prefix = f"{dot} {dir_label} [{alert_tag}]"
    else:
        prefix = f"{dot} {dir_label}"

    intent = str(state.get("intent") or "").strip()
    if not intent or (state.get("intent_is_bootstrap") and state.get("has_edits")):
        activity = infer_activity_intent(state)
        if activity:
            intent = activity

    if not intent:
        return prefix

    sep = " · "
    remaining = max_title_len - len(prefix) - len(sep)
    if remaining < 6:
        # Never truncate dot, dir_label, or [alert_tag]
        return prefix

    short_intent = _truncate_words(intent, remaining)
    return f"{prefix}{sep}{short_intent}"


# ---------------------------------------------------------------------------
# ConversationService HTTP+JSON Client
# ---------------------------------------------------------------------------


def ls_request(
    method: str,
    body: dict[str, Any],
    timeout: float = LS_TIMEOUT_SECONDS,
) -> dict[str, Any] | None:
    addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    token = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    if not addr or not token:
        return None
    url = f"http://{addr}/product.v1.ConversationService/{method}"
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": token,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            if not raw.strip():
                return {}
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError, json.JSONDecodeError):
        return None


def get_conversation(conversation_id: str) -> dict[str, Any] | None:
    if not conversation_id:
        return None
    return ls_request("GetConversation", {"conversationId": conversation_id})


def update_conversation_title(conversation_id: str, title: str) -> bool:
    if not conversation_id or not title:
        return False
    res = ls_request(
        "UpdateConversation",
        {
            "conversationId": conversation_id,
            "annotations": {"title": title},
        },
    )
    return res is not None


def list_conversations(page_size: int = 50, include_archived: bool = False) -> list[dict[str, Any]]:
    conversations: list[dict[str, Any]] = []
    page_token = ""
    while True:
        payload: dict[str, Any] = {
            "pageSize": min(max(page_size, 1), 100),
            "includeArchived": include_archived,
        }
        if page_token:
            payload["pageToken"] = page_token
        res = ls_request("ListConversations", payload, timeout=5.0)
        if not res:
            break
        batch = res.get("conversations") or []
        if isinstance(batch, list):
            conversations.extend(c for c in batch if isinstance(c, dict))
        page_token = str(res.get("nextPageToken") or "")
        if not page_token or len(conversations) >= page_size:
            break
    return conversations[:page_size]


# ---------------------------------------------------------------------------
# Event Processing
# ---------------------------------------------------------------------------


def _maybe_update_intent_from_user_input(state: dict[str, Any], raw_input: str) -> None:
    if state.get("intent_locked") or state.get("title_frozen"):
        return
    cleaned = clean_user_input(raw_input)
    if not cleaned or is_confirmation(cleaned):
        return
    bootstrap = is_bootstrap(cleaned)
    distilled = distill_intent(cleaned, str(state.get("project_name") or ""))
    if not distilled:
        return
    if bootstrap and state.get("intent") and not state.get("intent_is_bootstrap"):
        return
    state["intent"] = distilled
    state["intent_is_bootstrap"] = bootstrap


def _sync_manual_rename(state: dict[str, Any], config: dict[str, Any]) -> None:
    conv_id = str(state.get("conversation_id") or "")
    last_sent = str(state.get("last_sent_title") or "")
    if not conv_id or not last_sent or state.get("title_frozen"):
        return
    conv = get_conversation(conv_id)
    if not conv:
        return
    annotations = conv.get("annotations") if isinstance(conv.get("annotations"), dict) else {}
    live_title = str(annotations.get("title") or "").strip()
    if not live_title or live_title == last_sent:
        return
    dots = _all_known_dots(config)
    if any(live_title.startswith(dot) for dot in dots):
        return
    # User manually renamed the conversation in UI/CLI: keep their wording as locked intent
    state["intent"] = live_title
    state["intent_is_bootstrap"] = False
    state["intent_locked"] = True


def _apply_post_tool_use(
    state: dict[str, Any],
    payload: dict[str, Any],
    config: dict[str, Any],
) -> None:
    tool_call = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
    tool_name = str(tool_call.get("name") or "")
    args = tool_call.get("args") if isinstance(tool_call.get("args"), dict) else {}
    cwd = str(payload.get("cwd") or "")
    workspace_paths = [str(p) for p in (payload.get("workspacePaths") or []) if p]
    container_dirs = list(config.get("container_dirs") or DEFAULT_CONFIG["container_dirs"])

    # Update directory focus from tool call paths
    hits = extract_paths_from_tool_call(tool_name, args, cwd, workspace_paths, container_dirs)
    update_dir_focus(state, hits, cwd, workspace_paths, container_dirs)

    if tool_name in EDIT_TOOLS or tool_name in READ_TOOLS:
        for key in PATH_ARG_KEYS:
            val = args.get(key)
            if isinstance(val, str) and val.strip():
                _record_recent_file(state, _resolve_relative_path(val, cwd))
                break

    # Tool-specific status transitions
    if tool_name in EDIT_TOOLS:
        state["has_edits"] = True
        state["verified_after_edit"] = False
        if state.get("status") != "error":
            state["status"] = "editing"
            state["alert_tag"] = ""
    elif tool_name == "exit_plan_mode":
        if state.get("status") != "error":
            state["status"] = "editing"
            state["alert_tag"] = "plan"
    elif tool_name == "ask_question":
        state["status"] = "warning"
        state["alert_tag"] = "question"
    elif tool_name == "run_command":
        cmd = str(args.get("CommandLine") or args.get("command") or "")
        kind = classify_command(cmd)
        step_idx = payload.get("stepIdx")
        step_idx_int = step_idx if isinstance(step_idx, int) else None
        failed = bool(str(payload.get("error") or "").strip())
        if not failed:
            transcript_path = str(payload.get("transcriptPath") or "")
            failed = detect_command_failure_from_transcript(transcript_path, step_idx_int)

        if failed:
            if kind == "probe":
                return
            state["status"] = "error"
            state["alert_tag"] = FAILURE_TAG_BY_KIND.get(kind, "cmd err")
            state["last_failed_kind"] = kind
        else:
            if kind == "deploy":
                state["status"] = "shipped"
                state["alert_tag"] = "deployed"
                state["last_failed_kind"] = ""
            elif kind == "git_ship":
                state["status"] = "shipped"
                state["alert_tag"] = "PR" if _command_is_pr_create(cmd) else ""
                state["last_failed_kind"] = ""
            elif kind in VERIFY_KINDS:
                state["status"] = "passing"
                state["alert_tag"] = ""
                state["verified_after_edit"] = True
                state["last_failed_kind"] = ""


def _apply_stop(state: dict[str, Any], payload: dict[str, Any]) -> None:
    reason = str(payload.get("terminationReason") or "").upper()
    if reason == "ERROR":
        state["status"] = "error"
        state["alert_tag"] = "error"
    elif reason == "USER_CANCELED":
        state["status"] = "warning"
        state["alert_tag"] = "canceled"
    elif reason in ("MAX_INVOCATIONS", "MAX_TOKEN_BUDGET_EXCEEDED", "MAX_FORCED_INVOCATIONS"):
        state["status"] = "warning"
        state["alert_tag"] = "limit"
    elif reason == "NO_TOOL_CALL":
        status = str(state.get("status") or "exploring")
        if status == "error":
            return
        if status in ("shipped", "passing"):
            if state.get("alert_tag") == "plan":
                state["alert_tag"] = ""
            return
        if state.get("alert_tag") == "plan":
            state["alert_tag"] = ""
        state["status"] = "editing" if state.get("has_edits") else "exploring"


def process_hook_event(
    payload: dict[str, Any],
    config: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Process a single hook event payload and return (hook_output, updated_state)."""
    cfg = config if config is not None else load_config()
    event = str(payload.get("hookEventName") or "")
    hook_output: dict[str, Any] = {"decision": "allow"} if event == "Stop" else {}

    if not cfg.get("enabled", True):
        return hook_output, default_state()

    conv_id = str(payload.get("conversationId") or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "")
    artifact_dir = str(payload.get("artifactDirectoryPath") or "")
    cwd = str(payload.get("cwd") or "")
    workspace_paths = [str(p) for p in (payload.get("workspacePaths") or []) if p]
    container_dirs = list(cfg.get("container_dirs") or DEFAULT_CONFIG["container_dirs"])

    state = load_state(conv_id, artifact_dir)

    if event == "SessionStart":
        update_dir_focus(state, [], cwd, workspace_paths, container_dirs)
        if not state.get("status"):
            state["status"] = "exploring"
    elif event == "PreInvocation":
        inv_num = payload.get("invocationNum", 0)
        if inv_num == 0:
            state["turn_count"] = int(state.get("turn_count") or 0) + 1
            _sync_manual_rename(state, cfg)
            update_dir_focus(state, [], cwd, workspace_paths, container_dirs)
            # Clear transient stop/prompt tags while preserving build/test/type/lint failures
            if state.get("alert_tag") in TRANSIENT_ALERT_TAGS:
                state["alert_tag"] = ""
                if state.get("has_edits"):
                    state["status"] = "editing"
                else:
                    state["status"] = "exploring"
            _maybe_update_intent_from_user_input(state, str(payload.get("lastUserInput") or ""))
    elif event == "PostToolUse":
        _apply_post_tool_use(state, payload, cfg)
    elif event == "Stop":
        _apply_stop(state, payload)

    new_title = format_title(state, cfg)
    if conv_id and new_title and new_title != state.get("last_sent_title"):
        if update_conversation_title(conv_id, new_title):
            state["last_sent_title"] = new_title
            _debug_log(cfg, f"{event} {conv_id} -> {new_title}")

    save_state(state, artifact_dir)
    return hook_output, state


# ---------------------------------------------------------------------------
# Transcript Replay (for backfill)
# ---------------------------------------------------------------------------


def replay_transcript(
    transcript_path: pathlib.Path,
    conversation_id: str,
    config: dict[str, Any],
) -> dict[str, Any]:
    """Replay a saved transcript.jsonl to compute an improved title without touching live state."""
    state = default_state(conversation_id)
    container_dirs = list(config.get("container_dirs") or DEFAULT_CONFIG["container_dirs"])
    try:
        raw_lines = transcript_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:
        return state

    for line in raw_lines:
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(row, dict):
            continue

        row_type = str(row.get("type") or "")
        if row_type == "USER_INPUT":
            content = str(row.get("content") or "")
            _maybe_update_intent_from_user_input(state, content)
            state["turn_count"] = int(state.get("turn_count") or 0) + 1
            if state.get("alert_tag") in TRANSIENT_ALERT_TAGS:
                state["alert_tag"] = ""
            continue

        tool_calls = row.get("tool_calls")
        if isinstance(tool_calls, list):
            for tc in tool_calls:
                if not isinstance(tc, dict):
                    continue
                tool_name = str(tc.get("name") or "")
                raw_args = tc.get("args") or {}
                args: dict[str, Any] = {}
                if isinstance(raw_args, dict):
                    for k, v in raw_args.items():
                        # Handle double-quoted JSON strings occasionally stored in transcript.jsonl
                        if isinstance(v, str) and len(v) >= 2 and v[0] == '"' and v[-1] == '"':
                            try:
                                args[k] = json.loads(v)
                                continue
                            except json.JSONDecodeError:
                                pass
                        args[k] = v
                hits = extract_paths_from_tool_call(tool_name, args, "", [], container_dirs)
                update_dir_focus(state, hits, "", [], container_dirs)
                if tool_name in EDIT_TOOLS:
                    state["has_edits"] = True
                    state["verified_after_edit"] = False
                    if state.get("status") != "error":
                        state["status"] = "editing"
                        state["alert_tag"] = ""
                    for key in PATH_ARG_KEYS:
                        val = args.get(key)
                        if isinstance(val, str) and val.strip():
                            _record_recent_file(state, val)
                            break
                elif tool_name in READ_TOOLS:
                    for key in PATH_ARG_KEYS:
                        val = args.get(key)
                        if isinstance(val, str) and val.strip():
                            _record_recent_file(state, val)
                            break
                elif tool_name == "run_command":
                    cmd = str(args.get("CommandLine") or args.get("command") or "")
                    state["_last_cmd"] = cmd
            continue

        # Tool result step for run_command
        exit_code = row.get("exit_code")
        content = str(row.get("content") or "")
        last_cmd = str(state.pop("_last_cmd", "") or "")
        if last_cmd and (isinstance(exit_code, int) or "Command exited with code" in content):
            kind = classify_command(last_cmd)
            failed = (isinstance(exit_code, int) and exit_code != 0) or bool(
                EXIT_CODE_TEXT_RE.search(content)
            )
            if failed:
                if kind != "probe":
                    state["status"] = "error"
                    state["alert_tag"] = FAILURE_TAG_BY_KIND.get(kind, "cmd err")
                    state["last_failed_kind"] = kind
            else:
                if kind == "deploy":
                    state["status"] = "shipped"
                    state["alert_tag"] = "deployed"
                    state["last_failed_kind"] = ""
                elif kind == "git_ship":
                    state["status"] = "shipped"
                    state["alert_tag"] = "PR" if _command_is_pr_create(last_cmd) else ""
                    state["last_failed_kind"] = ""
                elif kind in VERIFY_KINDS:
                    state["status"] = "passing"
                    state["alert_tag"] = ""
                    state["verified_after_edit"] = True
                    state["last_failed_kind"] = ""

    state.pop("_last_cmd", None)
    return state


def find_transcript_path(conversation_id: str) -> pathlib.Path | None:
    if not conversation_id:
        return None
    base = pathlib.Path.home() / ".gemini" / "antigravity-cli" / "brain" / conversation_id
    candidate = base / ".system_generated" / "logs" / "transcript.jsonl"
    if candidate.is_file():
        return candidate
    return None


def find_artifact_dir(conversation_id: str) -> str:
    if not conversation_id:
        return ""
    base = pathlib.Path.home() / ".gemini" / "antigravity-cli" / "brain" / conversation_id
    if base.is_dir():
        return str(base)
    return ""


# ---------------------------------------------------------------------------
# CLI Commands
# ---------------------------------------------------------------------------


def _resolve_conv_id(explicit_id: str | None) -> str:
    conv_id = (explicit_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    if not conv_id:
        raise SystemExit("No conversation ID specified (pass --conversation-id or set ANTIGRAVITY_CONVERSATION_ID).")
    return conv_id


def cmd_hook(_args: argparse.Namespace) -> int:
    hook_event = ""
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            payload = {}
        hook_event = str(payload.get("hookEventName") or "")
        output, _ = process_hook_event(payload)
    except Exception:
        output = {"decision": "allow"} if hook_event == "Stop" else {}
    sys.stdout.write(json.dumps(output, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0


def cmd_explain(args: argparse.Namespace) -> int:
    cfg = load_config()
    conv_id = _resolve_conv_id(args.conversation_id)
    artifact_dir = find_artifact_dir(conv_id)
    state = load_state(conv_id, artifact_dir)
    title = format_title(state, cfg)
    info = {
        "conversation_id": conv_id,
        "formatted_title": title,
        "project_name": state.get("project_name"),
        "last_dir": state.get("last_dir"),
        "dir_scores": state.get("dir_scores"),
        "intent": state.get("intent"),
        "intent_is_bootstrap": state.get("intent_is_bootstrap"),
        "intent_locked": state.get("intent_locked"),
        "title_frozen": state.get("title_frozen"),
        "frozen_title": state.get("frozen_title"),
        "status": state.get("status"),
        "alert_tag": state.get("alert_tag"),
        "has_edits": state.get("has_edits"),
        "verified_after_edit": state.get("verified_after_edit"),
        "last_sent_title": state.get("last_sent_title"),
        "turn_count": state.get("turn_count"),
        "state_path": str(get_state_path(conv_id, artifact_dir)),
    }
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0


def cmd_set(args: argparse.Namespace) -> int:
    cfg = load_config()
    conv_id = _resolve_conv_id(args.conversation_id)
    artifact_dir = find_artifact_dir(conv_id)
    state = load_state(conv_id, artifact_dir)
    text = args.text.strip()
    if args.freeze:
        state["title_frozen"] = True
        state["frozen_title"] = text
        state["intent_locked"] = True
    else:
        state["title_frozen"] = False
        state["frozen_title"] = ""
        state["intent"] = text
        state["intent_is_bootstrap"] = False
        state["intent_locked"] = True
    new_title = format_title(state, cfg)
    updated = update_conversation_title(conv_id, new_title)
    if updated:
        state["last_sent_title"] = new_title
    save_state(state, artifact_dir)
    print(
        json.dumps(
            {
                "conversation_id": conv_id,
                "title": new_title,
                "frozen": bool(args.freeze),
                "updated_live": updated,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_auto(args: argparse.Namespace) -> int:
    cfg = load_config()
    conv_id = _resolve_conv_id(args.conversation_id)
    artifact_dir = find_artifact_dir(conv_id)
    state = load_state(conv_id, artifact_dir)
    state["title_frozen"] = False
    state["frozen_title"] = ""
    state["intent_locked"] = False
    new_title = format_title(state, cfg)
    updated = update_conversation_title(conv_id, new_title)
    if updated:
        state["last_sent_title"] = new_title
    save_state(state, artifact_dir)
    print(
        json.dumps(
            {
                "conversation_id": conv_id,
                "title": new_title,
                "updated_live": updated,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_backfill(args: argparse.Namespace) -> int:
    cfg = load_config()
    conversations = list_conversations(page_size=args.limit, include_archived=False)
    if not conversations:
        print("No conversations returned from ConversationService (check ANTIGRAVITY_LS_ADDRESS / ANTIGRAVITY_CSRF_TOKEN).")
        return 1

    dots = _all_known_dots(cfg)
    rows: list[tuple[str, str, str, bool]] = []
    for conv in conversations:
        conv_id = str(conv.get("id") or "")
        if not conv_id:
            continue
        annotations = conv.get("annotations") if isinstance(conv.get("annotations"), dict) else {}
        state_obj = conv.get("state") if isinstance(conv.get("state"), dict) else {}
        current = str(annotations.get("title") or state_obj.get("summary") or "").strip()

        if not args.force and any(current.startswith(dot) for dot in dots):
            rows.append((conv_id[:8], current, current, False))
            continue

        transcript = find_transcript_path(conv_id)
        if not transcript:
            rows.append((conv_id[:8], current, "(no transcript)", False))
            continue

        replayed = replay_transcript(transcript, conv_id, cfg)
        new_title = format_title(replayed, cfg)
        if not new_title or new_title == current:
            rows.append((conv_id[:8], current, new_title or current, False))
            continue

        applied = False
        if args.apply:
            if update_conversation_title(conv_id, new_title):
                replayed["last_sent_title"] = new_title
                save_state(replayed, find_artifact_dir(conv_id))
                applied = True
        rows.append((conv_id[:8], current, new_title, applied))

    mode = "APPLIED" if args.apply else "DRY RUN"
    print(f"Backfill ({mode}): {len(rows)} conversation(s)")
    for short_id, old_title, new_title, applied in rows:
        marker = "✓" if applied else ("·" if old_title == new_title else "→")
        print(f"  {short_id}  {old_title!r}  {marker}  {new_title!r}")
    return 0


def cmd_config(args: argparse.Namespace) -> int:
    cfg = load_config()
    if args.set:
        for item in args.set:
            if "=" not in item:
                raise SystemExit(f"Invalid --set format (expected KEY=VALUE): {item!r}")
            key, val = item.split("=", 1)
            key = key.strip()
            if key.startswith("colors."):
                color_key = key.split(".", 1)[1].strip()
                cfg.setdefault("colors", {})[color_key] = val.strip()
            elif key in DEFAULT_CONFIG:
                cfg[key] = _parse_config_value(key, val)
            else:
                raise SystemExit(f"Unknown config key: {key!r}")
        save_config(cfg)
    print(json.dumps({"path": str(get_config_path()), "config": cfg}, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Dynamic agy session namer for Agent View.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_hook = sub.add_parser("hook", help="Handle an agy lifecycle hook event from stdin JSON.")
    p_hook.set_defaults(func=cmd_hook)

    p_explain = sub.add_parser("explain", help="Show current session-namer state and computed title.")
    p_explain.add_argument("--conversation-id", dest="conversation_id", default=None)
    p_explain.set_defaults(func=cmd_explain)

    p_set = sub.add_parser("set", help="Lock custom intent (or freeze exact title with --freeze).")
    p_set.add_argument("text", help="Custom intent or exact frozen title.")
    p_set.add_argument("--freeze", action="store_true", help="Freeze exact title string without dots/prefix.")
    p_set.add_argument("--conversation-id", dest="conversation_id", default=None)
    p_set.set_defaults(func=cmd_set)

    p_auto = sub.add_parser("auto", help="Clear manual lock/freeze and recompute title.")
    p_auto.add_argument("--conversation-id", dest="conversation_id", default=None)
    p_auto.set_defaults(func=cmd_auto)

    p_backfill = sub.add_parser("backfill", help="Replay transcripts and preview/apply titles for existing sessions.")
    p_backfill.add_argument("--apply", action="store_true", help="Apply computed titles via ConversationService.")
    p_backfill.add_argument("--force", action="store_true", help="Re-name sessions that already have a status dot.")
    p_backfill.add_argument("--limit", type=int, default=50, help="Maximum conversations to scan (default 50).")
    p_backfill.set_defaults(func=cmd_backfill)

    p_cfg = sub.add_parser("config", help="View or update session-namer configuration.")
    p_cfg.add_argument("--show", action="store_true", help="Show current configuration.")
    p_cfg.add_argument("--set", action="append", metavar="KEY=VALUE", help="Set a config key (repeatable).")
    p_cfg.set_defaults(func=cmd_config)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
