#!/usr/bin/env python3
"""Passive project-directory tracker and resolver for side-shell.

Standard library only. The `hook` subcommand never spawns windows or intercepts
turns: it records the active project directory and always emits `{}` on stdout.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import pathlib
import re
import shlex
import sys
import tempfile
from typing import Any

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DEFAULT_CONTAINER_DIRS = ["~", "~/Code", "~/Work", "~/Projects", "~/src", "~/repos"]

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
# Paths & Persistence
# ---------------------------------------------------------------------------


def get_cache_dir() -> pathlib.Path:
    return pathlib.Path.home() / ".gemini" / "antigravity-cli" / "cache" / "side-shell"


def get_brain_dir() -> pathlib.Path:
    return pathlib.Path.home() / ".gemini" / "antigravity-cli" / "brain"


def get_config_path() -> pathlib.Path:
    plugin_data = os.environ.get("PLUGIN_DATA", "").strip()
    if plugin_data:
        return pathlib.Path(plugin_data) / "config.json"
    return pathlib.Path.home() / ".gemini" / "antigravity-cli" / "side-shell-config.json"


def load_container_dirs() -> list[str]:
    path = get_config_path()
    try:
        if path.is_file():
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("container_dirs"), list):
                dirs = [str(x) for x in raw["container_dirs"] if str(x).strip()]
                if dirs:
                    return dirs
    except Exception:
        pass
    return list(DEFAULT_CONTAINER_DIRS)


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


def _safe_conv_id(conv_id: str) -> str:
    return re.sub(r"[^a-zA-Z0-9._-]", "_", conv_id or "default")


# ---------------------------------------------------------------------------
# Path Filtering & Project Root Resolution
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
    containers = _normalize_dir_list(container_dirs or DEFAULT_CONTAINER_DIRS)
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


# ---------------------------------------------------------------------------
# Recording & Hook Handling
# ---------------------------------------------------------------------------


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


def process_hook_event(
    payload: dict[str, Any],
    container_dirs: list[str] | None = None,
) -> dict[str, Any]:
    """Passively record the active project directory. Always returns `{}`."""
    event = str(payload.get("hookEventName") or "")
    conv_id = str(
        payload.get("conversationId") or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or ""
    )
    cwd = str(payload.get("cwd") or "")
    workspace_paths = [str(p) for p in (payload.get("workspacePaths") or []) if p]
    containers = container_dirs if container_dirs is not None else load_container_dirs()
    norm_containers = set(_normalize_dir_list(containers))

    candidates: list[str] = []
    if event == "PostToolUse":
        tool_call = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
        tool_name = str(tool_call.get("name") or "")
        args = tool_call.get("args") if isinstance(tool_call.get("args"), dict) else {}
        candidates.extend(
            extract_paths_from_tool_call(tool_name, args, cwd, workspace_paths, containers)
        )
    elif event == "PreInvocation":
        if payload.get("invocationNum", 0) != 0:
            return {}
        if cwd and not is_ignored_path(cwd):
            candidates.append(cwd)
        for wp in workspace_paths:
            if wp and not is_ignored_path(wp):
                candidates.append(wp)
    else:
        return {}

    for cand in candidates:
        root, name = find_project_root(cand, containers)
        if root and root not in norm_containers and os.path.isdir(root) and not is_ignored_path(root):
            record_active_project(conv_id, root, name)
            break

    return {}


# ---------------------------------------------------------------------------
# Resolution & Recent Project Listing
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
                if (
                    os.path.basename(norm)
                    and name != os.path.basename(norm)
                    and not name.startswith("plugin:")
                ):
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
    container_dirs: list[str] | None = None,
) -> tuple[str, str, str]:
    """Return (resolved_dir, source, project_name)."""
    containers = container_dirs if container_dirs is not None else load_container_dirs()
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
        _, name = find_project_root(norm, containers)
        return norm, "explicit", os.path.basename(norm) or name or norm

    brain_dir = get_brain_dir()
    cache_dir = get_cache_dir()

    # 2. Current conversation's session-namer state
    if effective_conv:
        sn_state = brain_dir / effective_conv / "scratch" / "session_namer_state.json"
        sn_dir, sn_name = _dir_from_session_namer_state(sn_state, containers)
        if sn_dir:
            return sn_dir, "session-namer", sn_name

        # 3. Current conversation's side-shell tracker
        tracker = cache_dir / "by_conv" / f"{_safe_conv_id(effective_conv)}.json"
        tr_dir, tr_name = _dir_from_tracker_file(tracker)
        if tr_dir:
            return tr_dir, "side-shell-tracker", tr_name

    # 4. Latest active_project.json, then newest session_namer_state.json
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
            sn_dir, sn_name = _dir_from_session_namer_state(entry, containers)
            if sn_dir:
                return sn_dir, "latest-session-namer", sn_name

    # 5. Walk up cwd to git root, else cwd itself, else $HOME
    if effective_cwd and os.path.isdir(effective_cwd) and not is_ignored_path(effective_cwd):
        git_root = _walk_up_git_root(effective_cwd)
        if git_root:
            return git_root, "git-root", os.path.basename(git_root) or git_root
        return os.path.normpath(effective_cwd), "cwd", os.path.basename(effective_cwd) or effective_cwd

    home = os.path.normpath(os.path.expanduser("~"))
    return home, "home", "~"


def list_recent_project_dirs(
    limit: int = 12,
    container_dirs: list[str] | None = None,
) -> list[dict[str, str]]:
    """Aggregate unique recent project directories for the UI switcher dropdown."""
    containers = container_dirs if container_dirs is not None else load_container_dirs()
    cache_dir = get_cache_dir()
    brain_dir = get_brain_dir()

    seen: set[str] = set()
    results: list[dict[str, str]] = []

    def add_entry(path_str: str, name: str, source: str) -> None:
        if len(results) >= limit or not path_str:
            return
        norm = os.path.normpath(os.path.expanduser(path_str))
        if norm in seen or not os.path.isdir(norm) or is_ignored_path(norm):
            return
        seen.add(norm)
        results.append(
            {
                "path": norm,
                "name": name or os.path.basename(norm) or norm,
                "source": source,
            }
        )

    # 1. active_project.json
    act_dir, act_name = _dir_from_tracker_file(cache_dir / "active_project.json")
    if act_dir:
        add_entry(act_dir, act_name, "active-project")

    # 2. by_conv/*.json sorted newest first
    by_conv = cache_dir / "by_conv"
    if by_conv.is_dir():
        conv_files: list[tuple[float, pathlib.Path]] = []
        for entry in by_conv.glob("*.json"):
            try:
                conv_files.append((entry.stat().st_mtime, entry))
            except OSError:
                continue
        for _, entry in sorted(conv_files, key=lambda x: x[0], reverse=True):
            tr_dir, tr_name = _dir_from_tracker_file(entry)
            if tr_dir:
                add_entry(tr_dir, tr_name, "side-shell-tracker")
            if len(results) >= limit:
                return results

    # 3. session_namer_state.json sorted newest first
    if brain_dir.is_dir():
        sn_files: list[tuple[float, pathlib.Path]] = []
        for entry in brain_dir.glob("*/scratch/session_namer_state.json"):
            try:
                sn_files.append((entry.stat().st_mtime, entry))
            except OSError:
                continue
        for _, entry in sorted(sn_files, key=lambda x: x[0], reverse=True):
            sn_dir, sn_name = _dir_from_session_namer_state(entry, containers)
            if sn_dir:
                add_entry(sn_dir, sn_name, "session-namer")
            if len(results) >= limit:
                return results

    return results


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def cmd_hook(_args: argparse.Namespace) -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        if isinstance(payload, dict):
            process_hook_event(payload)
    except Exception:
        pass
    sys.stdout.write("{}\n")
    sys.stdout.flush()
    return 0


def cmd_resolve(args: argparse.Namespace) -> int:
    resolved, source, name = resolve_target_dir(explicit_dir=args.dir)
    print(
        json.dumps(
            {
                "dir": resolved,
                "source": source,
                "project_name": name,
                "recent_dirs": list_recent_project_dirs(),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Project directory tracker/resolver for side-shell.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_hook = sub.add_parser("hook", help="Passive project-directory tracker hook.")
    p_hook.set_defaults(func=cmd_hook)

    p_resolve = sub.add_parser("resolve", help="Print resolved project directory and recent dirs.")
    p_resolve.add_argument("dir", nargs="?", default=None)
    p_resolve.set_defaults(func=cmd_resolve)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
