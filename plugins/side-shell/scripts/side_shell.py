#!/usr/bin/env python3
"""Open a floating right-edge side shell in the active agy project directory.

Designed for Hyprland + Ghostty (with fallbacks to Alacritty, Foot, Kitty,
omarchy-launch-terminal, and xdg-terminal-exec). Standard library only.
The hook subcommand is strictly passive (never opens windows) and fails open.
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
import shutil
import subprocess
import sys
import tempfile
from typing import Any

# ---------------------------------------------------------------------------
# Constants & Defaults
# ---------------------------------------------------------------------------

DEFAULT_CONFIG: dict[str, Any] = {
    "side": "right",
    "width_pct": 0.38,
    "height_pct": 0.90,
    "min_width": 520,
    "max_width": 960,
    "margin": 16,
    "terminal": "auto",
    "window_class": "com.agy.side-shell",
    "special_workspace": "agy-side-shell",
    "container_dirs": ["~", "~/Code", "~/Work", "~/Projects", "~/src", "~/repos"],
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

PATH_ARG_KEYS = (
    "Path",
    "path",
    "TargetFile",
    "AbsolutePath",
    "SearchPath",
    "SearchDirectory",
    "DirectoryPath",
)

# ---------------------------------------------------------------------------
# Paths & Configuration
# ---------------------------------------------------------------------------


def get_config_path() -> pathlib.Path:
    plugin_data = os.environ.get("PLUGIN_DATA", "").strip()
    if plugin_data:
        return pathlib.Path(plugin_data) / "config.json"
    return pathlib.Path.home() / ".gemini" / "antigravity-cli" / "side-shell-config.json"


def get_cache_dir() -> pathlib.Path:
    return pathlib.Path.home() / ".gemini" / "antigravity-cli" / "cache" / "side-shell"


def get_brain_dir() -> pathlib.Path:
    return pathlib.Path.home() / ".gemini" / "antigravity-cli" / "brain"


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


def load_config() -> dict[str, Any]:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    path = get_config_path()
    try:
        if path.is_file():
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for key, val in raw.items():
                    if key in cfg:
                        cfg[key] = val
    except Exception:
        pass
    return cfg


def save_config(cfg: dict[str, Any]) -> pathlib.Path:
    path = get_config_path()
    _atomic_write_json(path, cfg)
    return path


def _parse_config_value(key: str, raw_value: str) -> Any:
    val = raw_value.strip()
    if key == "side":
        lowered = val.lower()
        if lowered not in ("right", "left"):
            raise ValueError(f"Expected 'right' or 'left' for {key}, got {raw_value!r}")
        return lowered
    if key in ("width_pct", "height_pct"):
        num = float(val)
        if not (0.15 <= num <= 1.0):
            raise ValueError(f"{key} must be between 0.15 and 1.0")
        return num
    if key in ("min_width", "max_width", "margin"):
        num = int(val)
        if num < 0:
            raise ValueError(f"{key} must be >= 0")
        return num
    if key == "terminal":
        lowered = val.lower()
        allowed = ("auto", "ghostty", "alacritty", "foot", "kitty", "omarchy", "xdg-terminal-exec")
        if lowered not in allowed:
            raise ValueError(f"terminal must be one of {', '.join(allowed)}")
        return lowered
    if key == "container_dirs":
        try:
            parsed = json.loads(val)
            if isinstance(parsed, list):
                return [str(x) for x in parsed]
        except json.JSONDecodeError:
            pass
        return [item.strip() for item in val.split(",") if item.strip()]
    return val


# ---------------------------------------------------------------------------
# Project Directory Detection & Passive Tracking
# ---------------------------------------------------------------------------


def _normalize_dir_list(dirs: list[str]) -> list[str]:
    return [os.path.normpath(os.path.expanduser(d)) for d in dirs if d]


def _is_under_dir(path: str, parent: str) -> bool:
    parent_clean = parent.rstrip(os.sep)
    if not parent_clean:
        return path.startswith(os.sep)
    return path == parent_clean or path.startswith(parent_clean + os.sep)


def is_ignored_path(path_str: str) -> bool:
    if not path_str:
        return True
    norm = os.path.normpath(os.path.expanduser(path_str))
    home = os.path.normpath(os.path.expanduser("~"))
    gemini_dir = os.path.join(home, ".gemini")
    if norm.startswith(gemini_dir + os.sep):
        rel = norm[len(gemini_dir) + 1 :]
        if rel.startswith("antigravity"):
            return True
    if norm == os.path.join(home, ".agents") or norm.startswith(
        os.path.join(home, ".agents") + os.sep
    ):
        return True
    for sys_prefix in ("/tmp", "/var", "/usr", "/etc", "/proc", "/sys", "/dev"):
        if norm == sys_prefix or norm.startswith(sys_prefix + os.sep):
            return True
    return False


def find_project_root(
    path_str: str,
    container_dirs: list[str] | None = None,
) -> tuple[str, str]:
    """Return (project_root_dir, display_name) for a file or directory path."""
    if not path_str:
        return "", ""
    norm = os.path.normpath(os.path.expanduser(path_str))
    containers = _normalize_dir_list(container_dirs or DEFAULT_CONFIG["container_dirs"])
    container_set = set(containers)
    home = os.path.normpath(os.path.expanduser("~"))

    if os.path.isdir(norm):
        start_dir = norm
    elif os.path.isfile(norm):
        start_dir = os.path.dirname(norm)
    else:
        base = os.path.basename(norm)
        if "." in base and not base.startswith(".") and not path_str.endswith(os.sep):
            start_dir = os.path.dirname(norm)
        else:
            start_dir = norm

    cur = start_dir
    while cur and cur != os.sep and cur not in container_set:
        if any(os.path.exists(os.path.join(cur, marker)) for marker in PROJECT_MARKERS):
            return cur, os.path.basename(cur) or cur
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent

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


def extract_paths_from_tool_call(
    tool_name: str,
    args: dict[str, Any],
    cwd: str,
    workspace_paths: list[str],
    container_dirs: list[str],
) -> list[str]:
    paths: list[str] = []
    if not isinstance(args, dict):
        return paths

    if tool_name == "run_command":
        cmd = str(args.get("CommandLine") or args.get("command") or "")
        if not cmd.strip():
            return paths
        effective_cwd = cwd or (workspace_paths[0] if workspace_paths else "")
        norm_containers = _normalize_dir_list(container_dirs)
        norm_workspaces = _normalize_dir_list(workspace_paths)
        home = os.path.normpath(os.path.expanduser("~"))
        scan_roots = [c for c in norm_containers if c != home] + [
            w for w in norm_workspaces if w != home
        ]

        for segment in _split_shell_segments(cmd):
            tokens = _tokenize_segment(segment)
            if not tokens:
                continue
            idx = 0
            while idx < len(tokens) and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tokens[idx]):
                idx += 1
            if idx >= len(tokens):
                continue
            exe = os.path.basename(tokens[idx])
            rest = tokens[idx + 1 :]
            if exe == "cd" and rest and rest[0] != "-":
                resolved = _resolve_relative_path(rest[0], effective_cwd)
                effective_cwd = resolved
                if not is_ignored_path(resolved):
                    paths.append(resolved)
            elif exe == "git" and rest:
                if "-C" in rest:
                    c_pos = rest.index("-C")
                    if c_pos + 1 < len(rest):
                        resolved = _resolve_relative_path(rest[c_pos + 1], effective_cwd)
                        if not is_ignored_path(resolved):
                            paths.append(resolved)
                if "clone" in rest:
                    clone_pos = rest.index("clone")
                    clone_args = [t for t in rest[clone_pos + 1 :] if not t.startswith("-")]
                    if clone_args:
                        dest = (
                            clone_args[1]
                            if len(clone_args) >= 2
                            else _repo_name_from_url(clone_args[0])
                        )
                        if dest:
                            resolved = _resolve_relative_path(dest, effective_cwd)
                            if not is_ignored_path(resolved):
                                paths.append(resolved)
            for tok in tokens:
                if tok.startswith("/") or tok.startswith("~/"):
                    expanded = os.path.normpath(os.path.expanduser(tok))
                    if is_ignored_path(expanded):
                        continue
                    if any(
                        _is_under_dir(expanded, root) and expanded != root for root in scan_roots
                    ):
                        paths.append(expanded)
        return paths

    for key in PATH_ARG_KEYS:
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            resolved = _resolve_relative_path(val, cwd)
            if not is_ignored_path(resolved):
                paths.append(resolved)
    return paths


def _safe_conv_id(conv_id: str) -> str:
    return re.sub(r"[^a-zA-Z0-9._-]", "_", conv_id or "default")


def record_active_project(conv_id: str, project_dir: str, project_name: str) -> None:
    if not project_dir or not os.path.isdir(project_dir):
        return
    cache_dir = get_cache_dir()
    record = {
        "conversation_id": conv_id,
        "dir": os.path.normpath(project_dir),
        "project_name": project_name or os.path.basename(project_dir) or project_dir,
        "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }
    try:
        if conv_id:
            _atomic_write_json(cache_dir / "by_conv" / f"{_safe_conv_id(conv_id)}.json", record)
        _atomic_write_json(cache_dir / "active_project.json", record)
    except Exception:
        pass


USER_REQUEST_RE = re.compile(
    r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>",
    re.DOTALL | re.IGNORECASE,
)

SLASH_SHELL_RE = re.compile(
    r"^/(?:side-shell:)?shell(?:\s+(.*))?$",
    re.IGNORECASE,
)


def parse_shell_slash_command(raw_input: str) -> list[str] | None:
    """Parse a single-line /shell or /side-shell:shell command into tokens."""
    if not raw_input or not isinstance(raw_input, str):
        return None
    match = USER_REQUEST_RE.search(raw_input)
    text = (match.group(1) if match else raw_input).strip()
    if not text or "\n" in text:
        return None
    cmd_match = SLASH_SHELL_RE.match(text)
    if not cmd_match:
        return None
    rest = (cmd_match.group(1) or "").strip()
    if not rest:
        return []
    try:
        return shlex.split(rest, posix=True)
    except ValueError:
        return rest.split()


def _record_last_action(tokens: list[str], msg: str, is_error: bool) -> None:
    try:
        _atomic_write_json(
            get_cache_dir() / "last_action.json",
            {
                "tokens": tokens,
                "message": msg,
                "is_error": is_error,
                "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            },
        )
    except Exception:
        pass


def execute_slash_command(
    tokens: list[str],
    conv_id: str,
    cwd: str,
    cfg: dict[str, Any],
) -> tuple[str, bool]:
    """Run a /shell command directly without invoking the LLM.

    Returns (markdown_message, is_error).
    """
    try:
        if not tokens:
            resolved, _, name = resolve_target_dir(conv_id=conv_id, cwd=cwd, config=cfg)
            res = open_shell(resolved, name, cfg)
            return _format_action_markdown(res), bool(res.get("error"))

        first = tokens[0].lower()
        rest = tokens[1:]

        if first in ("help", "-h", "--help"):
            return (
                "Usage: `/shell [open|toggle|new|replace|close|status|config|help|<dir>|-- <cmd>]`",
                False,
            )
        if first == "--":
            resolved, _, name = resolve_target_dir(conv_id=conv_id, cwd=cwd, config=cfg)
            res = open_shell(resolved, name, cfg, extra_cmd=rest or None)
            return _format_action_markdown(res), bool(res.get("error"))
        if first == "toggle":
            explicit = rest[0] if rest else None
            resolved, _, name = resolve_target_dir(
                explicit_dir=explicit, conv_id=conv_id, cwd=cwd, config=cfg
            )
            res = toggle_shell(resolved, name, cfg)
            return _format_action_markdown(res), bool(res.get("error"))
        if first == "close":
            res = close_shell(cfg)
            count = int(res.get("count") or 0)
            noun = "window" if count == 1 else "windows"
            if res.get("error"):
                return f"Side shell error: {res['error']}", True
            return f"Closed {count} side shell {noun}.", False
        if first == "new":
            explicit = rest[0] if rest else None
            resolved, _, name = resolve_target_dir(
                explicit_dir=explicit, conv_id=conv_id, cwd=cwd, config=cfg
            )
            res = open_shell(resolved, name, cfg, new_window=True)
            return _format_action_markdown(res), bool(res.get("error"))
        if first == "replace":
            explicit = rest[0] if rest else None
            resolved, _, name = resolve_target_dir(
                explicit_dir=explicit, conv_id=conv_id, cwd=cwd, config=cfg
            )
            res = open_shell(resolved, name, cfg, replace=True)
            return _format_action_markdown(res), bool(res.get("error"))
        if first == "status":
            resolved, source, name = resolve_target_dir(
                explicit_dir=rest[0] if rest else None, conv_id=conv_id, cwd=cwd, config=cfg
            )
            st = get_status(resolved, cfg)
            win_count = len(st.get("open_windows") or [])
            geom = st.get("geometry") or {}
            size = f"{geom.get('width')}×{geom.get('height')}" if geom else "n/a"
            return (
                f"Side shell status: `{resolved}` (`{source}`, `{name}`), "
                f"{st.get('terminal')} {size}, {win_count} open window(s).",
                False,
            )
        if first == "config":
            if "--set" in rest:
                idx = 0
                while idx < len(rest):
                    if rest[idx] == "--set" and idx + 1 < len(rest):
                        item = rest[idx + 1]
                        if "=" not in item:
                            return (
                                f"Side shell error: invalid `--set` value `{item}` (expected `KEY=VALUE`).",
                                True,
                            )
                        key, val = item.split("=", 1)
                        key = key.strip()
                        if key not in DEFAULT_CONFIG:
                            return f"Side shell error: unknown config key `{key}`.", True
                        cfg[key] = _parse_config_value(key, val)
                        idx += 2
                        continue
                    idx += 1
                save_config(cfg)
                return f"Updated side-shell config at `{get_config_path()}`.", False
            return (
                f"Side-shell config (`{get_config_path()}`): `side={cfg.get('side')}`, "
                f"`width_pct={cfg.get('width_pct')}`, `height_pct={cfg.get('height_pct')}`, "
                f"`terminal={cfg.get('terminal')}`.",
                False,
            )
        if first == "open":
            explicit = rest[0] if rest else None
            resolved, _, name = resolve_target_dir(
                explicit_dir=explicit, conv_id=conv_id, cwd=cwd, config=cfg
            )
            res = open_shell(resolved, name, cfg)
            return _format_action_markdown(res), bool(res.get("error"))

        # Check if first arg is an existing path; otherwise give a friendly error
        candidate = os.path.expanduser(tokens[0].strip())
        if not os.path.isabs(candidate) and cwd:
            candidate = os.path.join(cwd, candidate)
        if not os.path.exists(candidate):
            return (
                f"Side shell error: unknown subcommand or missing directory `{tokens[0]}`. Try `/shell help`.",
                True,
            )
        resolved, _, name = resolve_target_dir(
            explicit_dir=tokens[0], conv_id=conv_id, cwd=cwd, config=cfg
        )
        res = open_shell(resolved, name, cfg)
        return _format_action_markdown(res), bool(res.get("error"))
    except Exception as exc:
        return f"Side shell error: {exc}", True


def _format_action_markdown(res: dict[str, Any]) -> str:
    if res.get("error"):
        return f"Side shell error: {res['error']}"
    action = str(res.get("action") or "")
    title = str(res.get("title") or "")
    target_dir = str(res.get("dir") or "")
    if action == "spawned":
        geom = res.get("geometry") or {}
        if geom:
            return f"Opened side shell (`{title}`) in `{target_dir}` (`{geom.get('width')}×{geom.get('height')}` on `{geom.get('monitor')}`)."
        return f"Opened side shell (`{title}`) in `{target_dir}`."
    if action == "focused":
        return f"Focused side shell (`{title}`) in `{target_dir}`."
    if action == "hidden":
        return f"Hid side shell to `{res.get('special_workspace')}`."
    if action == "restored":
        return f"Restored side shell (`{title}`) to workspace `{res.get('workspace')}`."
    return f"Side shell action: `{action}`."


def process_hook_event(
    payload: dict[str, Any],
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Intercept /shell with zero LLM calls, or passively track the active project dir."""
    cfg = config if config is not None else load_config()
    event = str(payload.get("hookEventName") or "")
    conv_id = str(payload.get("conversationId") or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "")
    cwd = str(payload.get("cwd") or "")
    workspace_paths = [str(p) for p in (payload.get("workspacePaths") or []) if p]
    container_dirs = list(cfg.get("container_dirs") or DEFAULT_CONFIG["container_dirs"])
    norm_containers = set(_normalize_dir_list(container_dirs))

    candidates: list[str] = []
    if event == "PostToolUse":
        tool_call = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
        tool_name = str(tool_call.get("name") or "")
        args = tool_call.get("args") if isinstance(tool_call.get("args"), dict) else {}
        candidates.extend(
            extract_paths_from_tool_call(tool_name, args, cwd, workspace_paths, container_dirs)
        )
    elif event == "PreInvocation":
        if payload.get("invocationNum", 0) != 0:
            return {}
        tokens = parse_shell_slash_command(str(payload.get("lastUserInput") or ""))
        if tokens is not None:
            msg, is_error = execute_slash_command(tokens, conv_id, cwd, cfg)
            _record_last_action(tokens, msg, is_error)
            if is_error:
                return {
                    "injectSteps": [{"errorMessage": {"userMessage": msg}}],
                    "terminationBehavior": "terminate",
                }
            return {
                "injectSteps": [
                    {
                        "systemMessage": {
                            "systemMessage": msg,
                            "metadata": {"user_markdown": msg},
                        }
                    }
                ],
                "terminationBehavior": "terminate",
            }
        if cwd and not is_ignored_path(cwd):
            candidates.append(cwd)
        for wp in workspace_paths:
            if wp and not is_ignored_path(wp):
                candidates.append(wp)
    else:
        return {}

    for cand in candidates:
        root, name = find_project_root(cand, container_dirs)
        if root and root not in norm_containers and os.path.isdir(root) and not is_ignored_path(root):
            record_active_project(conv_id, root, name)
            break

    return {}


# ---------------------------------------------------------------------------
# Target Directory Resolution
# ---------------------------------------------------------------------------


def _dir_from_session_namer_state(
    state_path: pathlib.Path,
    container_dirs: list[str],
) -> tuple[str, str]:
    if not state_path.is_file():
        return "", ""
    norm_containers = set(_normalize_dir_list(container_dirs))
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
    except Exception:
        return "", ""
    if not isinstance(data, dict):
        return "", ""

    scores = data.get("dir_scores")
    if isinstance(scores, dict) and scores:
        ordered = sorted(
            scores.items(),
            key=lambda item: float(item[1]) if isinstance(item[1], (int, float)) else 0.0,
            reverse=True,
        )
        for raw_dir, _ in ordered:
            norm = os.path.normpath(os.path.expanduser(str(raw_dir)))
            if norm not in norm_containers and os.path.isdir(norm) and not is_ignored_path(norm):
                name = str(data.get("project_name") or os.path.basename(norm) or norm)
                if os.path.basename(norm) and name != os.path.basename(norm) and not name.startswith("plugin:"):
                    name = os.path.basename(norm)
                return norm, name

    last_dir = str(data.get("last_dir") or "").strip()
    if last_dir:
        norm = os.path.normpath(os.path.expanduser(last_dir))
        if norm not in norm_containers and os.path.isdir(norm) and not is_ignored_path(norm):
            name = str(data.get("project_name") or os.path.basename(norm) or norm)
            return norm, name
    return "", ""


def _dir_from_tracker_file(tracker_path: pathlib.Path) -> tuple[str, str]:
    if not tracker_path.is_file():
        return "", ""
    try:
        data = json.loads(tracker_path.read_text(encoding="utf-8"))
    except Exception:
        return "", ""
    if not isinstance(data, dict):
        return "", ""
    raw_dir = str(data.get("dir") or "").strip()
    if not raw_dir:
        return "", ""
    norm = os.path.normpath(os.path.expanduser(raw_dir))
    if os.path.isdir(norm) and not is_ignored_path(norm):
        return norm, str(data.get("project_name") or os.path.basename(norm) or norm)
    return "", ""


def _walk_up_git_root(path_str: str) -> str:
    cur = os.path.normpath(os.path.expanduser(path_str))
    while cur and cur != os.sep:
        if os.path.exists(os.path.join(cur, ".git")):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return ""


def resolve_target_dir(
    explicit_dir: str | None = None,
    conv_id: str | None = None,
    cwd: str | None = None,
    config: dict[str, Any] | None = None,
) -> tuple[str, str, str]:
    """Return (resolved_dir, source, project_name)."""
    cfg = config if config is not None else load_config()
    container_dirs = list(cfg.get("container_dirs") or DEFAULT_CONFIG["container_dirs"])
    effective_cwd = cwd if cwd is not None else os.getcwd()
    effective_conv = (
        conv_id if conv_id is not None else os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "")
    ).strip()

    # 1. Explicit directory argument
    if explicit_dir:
        expanded = os.path.expanduser(explicit_dir.strip())
        if not os.path.isabs(expanded):
            expanded = os.path.join(effective_cwd, expanded)
        norm = os.path.normpath(expanded)
        if os.path.isfile(norm):
            norm = os.path.dirname(norm)
        if not os.path.isdir(norm):
            raise FileNotFoundError(f"Directory does not exist: {norm}")
        _, name = find_project_root(norm, container_dirs)
        return norm, "explicit", os.path.basename(norm) or name or norm

    brain_dir = get_brain_dir()
    cache_dir = get_cache_dir()

    # 2. Current conversation's session-namer state
    if effective_conv:
        sn_state = brain_dir / effective_conv / "scratch" / "session_namer_state.json"
        sn_dir, sn_name = _dir_from_session_namer_state(sn_state, container_dirs)
        if sn_dir:
            return sn_dir, "session-namer", sn_name

        # 3. Current conversation's side-shell tracker
        tracker = cache_dir / "by_conv" / f"{_safe_conv_id(effective_conv)}.json"
        tr_dir, tr_name = _dir_from_tracker_file(tracker)
        if tr_dir:
            return tr_dir, "side-shell-tracker", tr_name
    else:
        # 4. Hotkey mode (no ANTIGRAVITY_CONVERSATION_ID)
        active_file = cache_dir / "active_project.json"
        act_dir, act_name = _dir_from_tracker_file(active_file)
        if act_dir:
            return act_dir, "active-project", act_name

        if brain_dir.is_dir():
            candidates: list[tuple[float, pathlib.Path]] = []
            for entry in brain_dir.glob("*/scratch/session_namer_state.json"):
                try:
                    candidates.append((entry.stat().st_mtime, entry))
                except OSError:
                    continue
            for _, entry in sorted(candidates, key=lambda x: x[0], reverse=True):
                sn_dir, sn_name = _dir_from_session_namer_state(entry, container_dirs)
                if sn_dir:
                    return sn_dir, "latest-session-namer", sn_name

    # 5. Walk up cwd to git root, or cwd itself, or $HOME
    if effective_cwd and os.path.isdir(effective_cwd) and not is_ignored_path(effective_cwd):
        git_root = _walk_up_git_root(effective_cwd)
        if git_root:
            return git_root, "git-root", os.path.basename(git_root) or git_root
        return os.path.normpath(effective_cwd), "cwd", os.path.basename(effective_cwd) or effective_cwd

    home = os.path.normpath(os.path.expanduser("~"))
    return home, "home", "~"


# ---------------------------------------------------------------------------
# Hyprland Helpers & Geometry
# ---------------------------------------------------------------------------


def get_hypr_env() -> dict[str, str]:
    env = os.environ.copy()
    if env.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return env
    runtime_dir = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    hypr_dir = pathlib.Path(runtime_dir) / "hypr"
    try:
        if hypr_dir.is_dir():
            subdirs = [p for p in hypr_dir.iterdir() if p.is_dir()]
            if subdirs:
                newest = max(subdirs, key=lambda p: p.stat().st_mtime)
                env["HYPRLAND_INSTANCE_SIGNATURE"] = newest.name
    except OSError:
        pass
    return env


def run_hyprctl(args: list[str], timeout: float = 3.0) -> tuple[int, str, str]:
    hyprctl = shutil.which("hyprctl")
    if not hyprctl:
        return 127, "", "hyprctl not found"
    try:
        proc = subprocess.run(
            [hyprctl, *args],
            env=get_hypr_env(),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except Exception as exc:
        return 1, "", str(exc)


def _hypr_json(args: list[str]) -> Any:
    rc, out, _ = run_hyprctl(args)
    if rc != 0 or not out.strip():
        return None
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        return None


def compute_docked_geometry(monitors: list[dict[str, Any]], config: dict[str, Any]) -> dict[str, Any]:
    """Compute monitor-relative floating geometry docked to the right or left edge."""
    if not monitors:
        return {"width": 720, "height": 900, "x": 1180, "y": 60, "monitor": ""}

    mon = next((m for m in monitors if m.get("focused")), monitors[0])
    scale = float(mon.get("scale") or 1.0)
    if scale <= 0:
        scale = 1.0

    raw_w = int(mon.get("width") or 1920)
    raw_h = int(mon.get("height") or 1080)
    log_w = round(raw_w / scale)
    log_h = round(raw_h / scale)

    if int(mon.get("transform") or 0) in (1, 3, 5, 7):
        log_w, log_h = log_h, log_w

    reserved = mon.get("reserved") or [0, 0, 0, 0]
    res_left = int(reserved[0]) if len(reserved) > 0 else 0
    res_top = int(reserved[1]) if len(reserved) > 1 else 0
    res_right = int(reserved[2]) if len(reserved) > 2 else 0
    res_bottom = int(reserved[3]) if len(reserved) > 3 else 0

    usable_w = max(400, log_w - res_left - res_right)
    usable_h = max(300, log_h - res_top - res_bottom)

    margin = int(config.get("margin", 16))
    width_pct = float(config.get("width_pct", 0.38))
    height_pct = float(config.get("height_pct", 0.90))
    min_width = int(config.get("min_width", 520))
    max_width = int(config.get("max_width", 960))
    side = str(config.get("side", "right")).lower()

    win_w = max(min_width, min(max_width, int(usable_w * width_pct)))
    win_w = min(win_w, max(320, usable_w - 2 * margin))
    win_h = max(400, min(usable_h - 2 * margin, int(usable_h * height_pct)))

    if side == "left":
        win_x = res_left + margin
    else:
        win_x = res_left + usable_w - win_w - margin
    win_y = res_top + (usable_h - win_h) // 2

    return {
        "width": win_w,
        "height": win_h,
        "x": win_x,
        "y": win_y,
        "monitor": str(mon.get("name") or ""),
    }


# ---------------------------------------------------------------------------
# Terminal Command Builder & Window Management
# ---------------------------------------------------------------------------


def resolve_terminal(config: dict[str, Any]) -> str:
    pref = str(config.get("terminal") or "auto").lower()
    if pref != "auto":
        return "omarchy-launch-terminal" if pref == "omarchy" else pref
    for candidate in ("ghostty", "alacritty", "foot", "kitty", "omarchy-launch-terminal", "xdg-terminal-exec"):
        if shutil.which(candidate):
            return candidate
    return "ghostty"


def build_terminal_command(
    target_dir: str,
    title: str,
    config: dict[str, Any],
    extra_cmd: list[str] | None = None,
) -> list[str]:
    term = resolve_terminal(config)
    win_class = str(config.get("window_class") or "com.agy.side-shell")
    extra = list(extra_cmd or [])

    if term == "ghostty":
        cmd = [
            "ghostty",
            "--gtk-single-instance=false",
            f"--class={win_class}",
            f"--title={title}",
            f"--working-directory={target_dir}",
        ]
        if extra:
            cmd.extend(["-e", *extra])
        return cmd

    if term == "alacritty":
        cmd = [
            "alacritty",
            "--class",
            win_class,
            "--title",
            title,
            "--working-directory",
            target_dir,
        ]
        if extra:
            cmd.extend(["-e", *extra])
        return cmd

    if term == "foot":
        cmd = [
            "foot",
            f"--app-id={win_class}",
            f"--title={title}",
            f"--working-directory={target_dir}",
        ]
        if extra:
            cmd.extend(extra)
        return cmd

    if term == "kitty":
        cmd = [
            "kitty",
            "--class",
            win_class,
            "--title",
            title,
            "--directory",
            target_dir,
        ]
        if extra:
            cmd.extend(extra)
        return cmd

    if term == "omarchy-launch-terminal":
        cmd = [
            "omarchy-launch-terminal",
            f"--app-id={win_class}",
            f"--dir={target_dir}",
        ]
        if extra:
            cmd.extend(["-e", *extra])
        return cmd

    cmd = ["xdg-terminal-exec", f"--dir={target_dir}"]
    if extra:
        cmd.extend(["-e", *extra])
    return cmd


def _matching_clients(window_class: str) -> list[dict[str, Any]]:
    clients = _hypr_json(["clients", "-j"])
    if not isinstance(clients, list):
        return []
    return [c for c in clients if isinstance(c, dict) and c.get("class") == window_class]


def _active_workspace() -> tuple[str, int | None]:
    ws = _hypr_json(["activeworkspace", "-j"])
    if not isinstance(ws, dict):
        return "", None
    ws_id = ws.get("id")
    return str(ws.get("name") or ""), ws_id if isinstance(ws_id, int) else None


def _lua_str(text: str) -> str:
    # Keep UTF-8 literal so Lua does not reject JSON's \uXXXX escape syntax.
    return json.dumps(text, ensure_ascii=False)


def _escape_hypr_class_regex(win_class: str) -> str:
    escaped = re.sub(r"([\\.^$*+?()\[\]{}|])", r"\\\1", win_class)
    return f"^{escaped}$"


def _hypr_dispatch_lua(lua_expr: str) -> tuple[int, str, str]:
    return run_hyprctl(["dispatch", lua_expr])


def _hypr_eval(lua_code: str) -> tuple[int, str, str]:
    return run_hyprctl(["eval", lua_code])


def _spawn_window(
    target_dir: str,
    title: str,
    config: dict[str, Any],
    extra_cmd: list[str] | None = None,
) -> dict[str, Any]:
    term_cmd = build_terminal_command(target_dir, title, config, extra_cmd=extra_cmd)
    win_class = str(config.get("window_class") or "com.agy.side-shell")
    monitors = _hypr_json(["monitors", "-j"])
    if isinstance(monitors, list) and monitors:
        geom = compute_docked_geometry(monitors, config)
        class_re = _escape_hypr_class_regex(win_class)
        cmd_lua = _lua_str(shlex.join(term_cmd))
        lua_code = (
            "hl.window_rule({\n"
            f'  name = "agy-side-shell",\n'
            "  enabled = true,\n"
            f"  match = {{ class = {_lua_str(class_re)} }},\n"
            "  float = true,\n"
            f"  size = {{ {geom['width']}, {geom['height']} }},\n"
            f"  move = {{ {geom['x']}, {geom['y']} }},\n"
            "})\n"
            f"return hl.dispatch(hl.dsp.exec_cmd({cmd_lua}))"
        )
        rc, out, err = _hypr_eval(lua_code)
        if rc == 0:
            return {
                "action": "spawned",
                "backend": "hyprland",
                "dir": target_dir,
                "title": title,
                "geometry": geom,
                "command": term_cmd,
            }
        # Fall through to detached launch if hyprctl eval failed
        fallback_reason = (err or out).strip()
    else:
        geom = None
        fallback_reason = "hyprctl monitors unavailable"

    subprocess.Popen(
        term_cmd,
        cwd=target_dir if os.path.isdir(target_dir) else None,
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return {
        "action": "spawned",
        "backend": "detached",
        "fallback_reason": fallback_reason,
        "dir": target_dir,
        "title": title,
        "geometry": geom,
        "command": term_cmd,
    }


def _focus_and_raise(
    addr: str,
    ws_id: int | None,
    current_ws_id: int | None = None,
) -> tuple[bool, str]:
    target = _lua_str(f"address:{addr}")
    lines: list[str] = []
    if ws_id is not None and ws_id != current_ws_id:
        lines.append(
            f"hl.dispatch(hl.dsp.window.move({{ workspace = {_lua_str(str(ws_id))}, follow = true, window = {target} }}))"
        )
    lines.append(f"hl.dispatch(hl.dsp.focus({{ window = {target} }}))")
    lines.append(
        f'hl.dispatch(hl.dsp.window.alter_zorder({{ mode = "top", window = {target} }}))'
    )
    rc, out, err = _hypr_eval("\n".join(lines))
    return rc == 0, (err or out).strip()


def open_shell(
    target_dir: str,
    project_name: str,
    config: dict[str, Any],
    new_window: bool = False,
    replace: bool = False,
    extra_cmd: list[str] | None = None,
) -> dict[str, Any]:
    win_class = str(config.get("window_class") or "com.agy.side-shell")
    title = f"Shell · {project_name}"
    existing = _matching_clients(win_class)

    if replace and existing:
        for win in existing:
            addr = str(win.get("address") or "")
            if addr:
                _hypr_dispatch_lua(
                    f"hl.dsp.window.close({{ window = {_lua_str(f'address:{addr}')} }})"
                )
        return _spawn_window(target_dir, title, config, extra_cmd=extra_cmd)

    if not new_window and not extra_cmd and existing:
        same = next((w for w in existing if w.get("title") == title), None)
        if same and same.get("address"):
            addr = str(same["address"])
            _, ws_id = _active_workspace()
            cur_ws = (same.get("workspace") or {}).get("id")
            cur_ws_id = cur_ws if isinstance(cur_ws, int) else None
            ok, err_msg = _focus_and_raise(addr, ws_id, cur_ws_id)
            res: dict[str, Any] = {
                "action": "focused",
                "backend": "hyprland",
                "address": addr,
                "dir": target_dir,
                "title": title,
            }
            if not ok and err_msg:
                res["error"] = err_msg
            return res

    return _spawn_window(target_dir, title, config, extra_cmd=extra_cmd)


def toggle_shell(
    target_dir: str,
    project_name: str,
    config: dict[str, Any],
) -> dict[str, Any]:
    win_class = str(config.get("window_class") or "com.agy.side-shell")
    special = str(config.get("special_workspace") or "agy-side-shell")
    title = f"Shell · {project_name}"
    existing = _matching_clients(win_class)
    ws_name, ws_id = _active_workspace()

    if existing:
        visible = [
            w
            for w in existing
            if isinstance(w.get("workspace"), dict)
            and (
                (ws_id is not None and w["workspace"].get("id") == ws_id)
                or (ws_name and str(w["workspace"].get("name") or "") == ws_name)
            )
        ]
        if visible:
            hidden_addrs: list[str] = []
            errors: list[str] = []
            for win in visible:
                addr = str(win.get("address") or "")
                if addr:
                    rc, out, err = _hypr_dispatch_lua(
                        f"hl.dsp.window.move({{ workspace = {_lua_str(f'special:{special}')}, follow = false, window = {_lua_str(f'address:{addr}')} }})"
                    )
                    if rc == 0:
                        hidden_addrs.append(addr)
                    else:
                        errors.append((err or out).strip())
            res: dict[str, Any] = {
                "action": "hidden",
                "special_workspace": f"special:{special}",
                "addresses": hidden_addrs,
            }
            if errors:
                res["error"] = "; ".join(e for e in errors if e)
            return res

        target = next((w for w in existing if w.get("title") == title), existing[0])
        addr = str(target.get("address") or "")
        if addr:
            cur_ws = (target.get("workspace") or {}).get("id")
            cur_ws_id = cur_ws if isinstance(cur_ws, int) else None
            ok, err_msg = _focus_and_raise(addr, ws_id, cur_ws_id)
            res = {
                "action": "restored",
                "address": addr,
                "workspace": ws_id,
                "title": str(target.get("title") or title),
            }
            if not ok and err_msg:
                res["error"] = err_msg
            return res

    return _spawn_window(target_dir, title, config)


def close_shell(config: dict[str, Any]) -> dict[str, Any]:
    win_class = str(config.get("window_class") or "com.agy.side-shell")
    existing = _matching_clients(win_class)
    closed: list[str] = []
    for win in existing:
        addr = str(win.get("address") or "")
        if addr:
            _hypr_dispatch_lua(
                f"hl.dsp.window.close({{ window = {_lua_str(f'address:{addr}')} }})"
            )
            closed.append(addr)
    return {"action": "closed", "count": len(closed), "addresses": closed}


def get_status(explicit_dir: str | None, config: dict[str, Any]) -> dict[str, Any]:
    resolved, source, name = resolve_target_dir(explicit_dir=explicit_dir, config=config)
    monitors = _hypr_json(["monitors", "-j"])
    geom = compute_docked_geometry(monitors, config) if isinstance(monitors, list) and monitors else None
    win_class = str(config.get("window_class") or "com.agy.side-shell")
    windows = [
        {
            "address": w.get("address"),
            "title": w.get("title"),
            "workspace": (w.get("workspace") or {}).get("name"),
            "size": w.get("size"),
            "at": w.get("at"),
            "floating": w.get("floating"),
        }
        for w in _matching_clients(win_class)
    ]
    return {
        "resolved_dir": resolved,
        "source": source,
        "project_name": name,
        "terminal": resolve_terminal(config),
        "window_class": win_class,
        "geometry": geom,
        "open_windows": windows,
    }


# ---------------------------------------------------------------------------
# CLI Commands
# ---------------------------------------------------------------------------


def cmd_hook(_args: argparse.Namespace) -> int:
    output: dict[str, Any] = {}
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        if isinstance(payload, dict):
            output = process_hook_event(payload)
    except Exception:
        output = {}
    sys.stdout.write(json.dumps(output, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0


def cmd_open(args: argparse.Namespace) -> int:
    cfg = load_config()
    explicit = args.dir_flag or args.dir
    resolved, source, name = resolve_target_dir(explicit_dir=explicit, config=cfg)
    extra = list(args.cmd) if args.cmd else None
    if extra and extra[0] == "--":
        extra = extra[1:]
    result = open_shell(
        resolved,
        name,
        cfg,
        new_window=bool(args.new),
        replace=bool(args.replace),
        extra_cmd=extra or None,
    )
    result["source"] = source
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def cmd_toggle(args: argparse.Namespace) -> int:
    cfg = load_config()
    explicit = args.dir_flag or args.dir
    resolved, source, name = resolve_target_dir(explicit_dir=explicit, config=cfg)
    result = toggle_shell(resolved, name, cfg)
    result["source"] = source
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def cmd_close(_args: argparse.Namespace) -> int:
    cfg = load_config()
    print(json.dumps(close_shell(cfg), ensure_ascii=False, indent=2))
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    cfg = load_config()
    print(json.dumps(get_status(args.dir_flag or args.dir, cfg), ensure_ascii=False, indent=2))
    return 0


def cmd_config(args: argparse.Namespace) -> int:
    cfg = load_config()
    if args.set:
        for item in args.set:
            if "=" not in item:
                raise SystemExit(f"Invalid --set format (expected KEY=VALUE): {item!r}")
            key, val = item.split("=", 1)
            key = key.strip()
            if key not in DEFAULT_CONFIG:
                raise SystemExit(f"Unknown config key: {key!r}")
            cfg[key] = _parse_config_value(key, val)
        save_config(cfg)
    print(json.dumps({"path": str(get_config_path()), "config": cfg}, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Open a floating right-edge side shell in the active agy project directory."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_hook = sub.add_parser("hook", help="Passive project-directory tracker hook.")
    p_hook.set_defaults(func=cmd_hook)

    p_open = sub.add_parser("open", help="Open or focus the floating side shell.")
    p_open.add_argument("dir", nargs="?", default=None, help="Optional target directory.")
    p_open.add_argument("--dir", dest="dir_flag", default=None, help="Optional target directory.")
    p_open.add_argument("--new", action="store_true", help="Always spawn a new window.")
    p_open.add_argument("--replace", action="store_true", help="Close existing side shells first.")
    p_open.add_argument("--cmd", nargs=argparse.REMAINDER, help="Optional command to run instead of default shell.")
    p_open.set_defaults(func=cmd_open)

    p_toggle = sub.add_parser("toggle", help="Show, hide (preserve shell), or spawn the side shell.")
    p_toggle.add_argument("dir", nargs="?", default=None, help="Optional target directory.")
    p_toggle.add_argument("--dir", dest="dir_flag", default=None, help="Optional target directory.")
    p_toggle.set_defaults(func=cmd_toggle)

    p_close = sub.add_parser("close", help="Close all open side-shell windows.")
    p_close.set_defaults(func=cmd_close)

    p_status = sub.add_parser("status", help="Show resolved directory, geometry, and open windows.")
    p_status.add_argument("dir", nargs="?", default=None, help="Optional target directory.")
    p_status.add_argument("--dir", dest="dir_flag", default=None, help="Optional target directory.")
    p_status.set_defaults(func=cmd_status)

    p_cfg = sub.add_parser("config", help="View or update side-shell configuration.")
    p_cfg.add_argument("--show", action="store_true", help="Show current configuration.")
    p_cfg.add_argument("--set", action="append", metavar="KEY=VALUE", help="Set a config key.")
    p_cfg.set_defaults(func=cmd_config)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
