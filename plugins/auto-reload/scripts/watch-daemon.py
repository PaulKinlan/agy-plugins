#!/usr/bin/env python3
"""Lightweight inotifywait watcher daemon for auto-reloading agy server.

Watches Antigravity customizations, resolved core AGENTS.md, shell/mise env
files, and CLI install directories. Waits until agy server reports
Active turns: 0 across IDLE_CONFIRM_CHECKS polls, then calls reload-server.sh.
"""

import json
import os
import re
import selectors
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HOME = Path.home()
PLUGIN_DIR = Path(__file__).resolve().parent.parent
RELOAD_SCRIPT = PLUGIN_DIR / "scripts" / "reload-server.sh"
CACHE_DIR = HOME / ".gemini" / "antigravity-cli" / "cache" / "auto-reload"
PID_FILE = CACHE_DIR / "daemon.pid"
STATE_FILE = CACHE_DIR / "state.json"
LOG_FILE = CACHE_DIR / "daemon.log"
PAUSED_FILE = CACHE_DIR / "paused"
TRIGGER_FILE = CACHE_DIR / "trigger"
CONF_FILE = HOME / ".gemini" / "antigravity-cli" / "auto-reload.conf"

# Ensure user-local binaries are visible even under minimal systemd PATH.
local_bin = str(HOME / ".local" / "bin")
if local_bin not in os.environ.get("PATH", "").split(":"):
    os.environ["PATH"] = f"{local_bin}:{os.environ.get('PATH', '/usr/local/bin:/usr/bin:/bin')}"

IGNORE_SUFFIXES = (".tmp", ".swp", ".swx", ".bak", ".part", ".lock", "~")
IGNORE_PREFIXES = (".#", ".tmp.")

HOME_ALLOWLIST = {".bashrc", ".bash_profile", ".profile", ".zshrc", ".zshenv", ".env", "AGENTS.md"}
GEMINI_CFG_ALLOWLIST = {"AGENTS.md", "hooks.json", "mcp_config.json", "config.json"}
AGY_CLI_ALLOWLIST = {"settings.json", "auto-reload.conf"}

stop_requested = False
wake_requested = False


def log(msg: str) -> None:
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    print(line, flush=True)
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass


def load_config() -> dict:
    cfg = {
        "DEBOUNCE_SECONDS": 4,
        "COOLDOWN_SECONDS": 15,
        "IDLE_CONFIRM_CHECKS": 2,
        "EXTRA_WATCH_PATHS": "",
    }
    if not CONF_FILE.is_file():
        return cfg
    try:
        for raw in CONF_FILE.read_text(encoding="utf-8").splitlines():
            line = raw.split("#", 1)[0].strip()
            if not line or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k in ("DEBOUNCE_SECONDS", "COOLDOWN_SECONDS", "IDLE_CONFIRM_CHECKS"):
                try:
                    cfg[k] = max(1, int(v))
                except ValueError:
                    pass
            elif k == "EXTRA_WATCH_PATHS":
                cfg[k] = v
    except Exception:
        pass
    return cfg


def write_state(updates: dict) -> None:
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        data = {}
        if STATE_FILE.is_file():
            try:
                data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    data = {}
            except Exception:
                data = {}
        data.update(updates)
        fd, tmp_name = tempfile.mkstemp(prefix=".tmp.state.", dir=str(CACHE_DIR))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2)
                fh.write("\n")
            os.replace(tmp_name, STATE_FILE)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
    except Exception:
        pass


def discover_mise_bins() -> list[Path]:
    installs_root = HOME / ".local" / "share" / "mise" / "installs"
    bins: list[Path] = []
    if not installs_root.is_dir():
        return bins
    try:
        for entry1 in installs_root.iterdir():
            if not entry1.is_dir():
                continue
            if entry1.name == "bin":
                bins.append(entry1)
                continue
            for entry2 in entry1.iterdir():
                if not entry2.is_dir():
                    continue
                if entry2.name == "bin":
                    bins.append(entry2)
                    continue
                for entry3 in entry2.iterdir():
                    if entry3.is_dir() and entry3.name == "bin":
                        bins.append(entry3)
    except Exception:
        pass
    return sorted(set(bins))


def discover_symlinked_plugins() -> dict[str, str]:
    """Map resolved symlink target directories -> plugin name for inotifywait."""
    mapping: dict[str, str] = {}
    plugins_dir = HOME / ".gemini" / "config" / "plugins"
    if not plugins_dir.is_dir():
        return mapping
    try:
        for entry in plugins_dir.iterdir():
            if entry.is_symlink() and entry.is_dir():
                resolved = str(entry.resolve())
                if not resolved.startswith(str(plugins_dir) + os.sep):
                    mapping[resolved] = entry.name
    except Exception:
        pass
    return mapping


def classify_event(path_str: str, extra_paths: set[str], plugin_links: dict[str, str]) -> str | None:
    p = Path(path_str)
    name = p.name
    if not name:
        return None
    if name.startswith(IGNORE_PREFIXES) or name.endswith(IGNORE_SUFFIXES):
        return None
    # Skip temporary/numeric vim swap artifacts and hidden cache writes.
    if re.fullmatch(r"\d+", name):
        return None

    parent = p.parent
    if parent == HOME:
        return name if name in HOME_ALLOWLIST else None
    if parent == HOME / ".gemini" / "config":
        return f"config/{name}" if name in GEMINI_CFG_ALLOWLIST else None
    if parent == HOME / ".gemini" / "antigravity-cli":
        return f"cli/{name}" if name in AGY_CLI_ALLOWLIST else None
    if parent == HOME / ".config" / "environment.d":
        return f"env.d/{name}" if name.endswith(".conf") else None
    if parent == HOME / ".config" / "mise":
        return "mise/config.toml" if name == "config.toml" else None

    if str(p).startswith(str(HOME / ".agents") + os.sep):
        rel = p.relative_to(HOME / ".agents")
        return str(rel) if rel.parts[0] == "AGENTS.md" else f".agents/{rel.parts[0]}"
    if str(p).startswith(str(HOME / ".gemini" / "config" / "plugins") + os.sep):
        rel = p.relative_to(HOME / ".gemini" / "config" / "plugins")
        # Avoid self-trigger loops on auto-reload cache/log files (outside plugins, but safe guard).
        return f"plugin:{rel.parts[0]}"
    for resolved_root, plugin_name in plugin_links.items():
        if path_str == resolved_root or path_str.startswith(resolved_root + os.sep):
            return f"plugin:{plugin_name}"
    if str(p).startswith(str(HOME / ".gemini" / "config" / "skills") + os.sep):
        rel = p.relative_to(HOME / ".gemini" / "config" / "skills")
        return f"skill:{rel.parts[0]}"

    if str(parent) == "/var/lib/pacman/local":
        return "pacman package"
    if str(parent) == "/usr/local/bin" or str(parent) in {
        str(HOME / ".local" / "bin"),
        str(HOME / ".cargo" / "bin"),
        str(HOME / ".bun" / "bin"),
        str(HOME / ".deno" / "bin"),
        str(HOME / ".local" / "share" / "mise" / "shims"),
    }:
        return f"cli:{name}"
    if "/.local/share/mise/installs/" in str(parent) and parent.name == "bin":
        return f"mise-cli:{name}"
    if str(parent) in extra_paths or any(path_str.startswith(ep.rstrip("/") + "/") for ep in extra_paths):
        return f"extra:{name}"
    return None


def get_server_state() -> tuple[bool, int]:
    """Return (is_running, active_turns)."""
    try:
        res = subprocess.run(
            ["agy", "server", "status"],
            capture_output=True,
            text=True,
            timeout=4,
        )
        out = (res.stdout or "") + "\n" + (res.stderr or "")
        if "Status: running" not in out:
            return (False, 0)
        m = re.search(r"Active turns:\s*(\d+)", out)
        turns = int(m.group(1)) if m else 0
        return (True, turns)
    except Exception:
        return (False, 0)


def spawn_inotify(dirs: list[Path], recursive: bool) -> subprocess.Popen | None:
    existing = [str(d) for d in dirs if d.is_dir()]
    if not existing:
        return None
    cmd = ["inotifywait", "-m", "-q"]
    if recursive:
        cmd.extend(["-r", "--exclude", r"(\.git|node_modules|__pycache__)"])
    cmd.extend([
        "-e", "close_write,moved_to,moved_from,create,delete",
        "--format", "%w%f",
    ])
    cmd.extend(existing)
    return subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )


def handle_sigterm(_signum, _frame) -> None:
    global stop_requested
    stop_requested = True


def handle_sigusr1(_signum, _frame) -> None:
    global wake_requested
    wake_requested = True


def main() -> int:
    global wake_requested

    if not shutil.which("inotifywait"):
        log("error: inotifywait not found in PATH")
        return 1

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    PID_FILE.write_text(f"{os.getpid()}\n", encoding="utf-8")

    signal.signal(signal.SIGTERM, handle_sigterm)
    signal.signal(signal.SIGINT, handle_sigterm)
    signal.signal(signal.SIGUSR1, handle_sigusr1)

    cfg = load_config()
    debounce_s = cfg["DEBOUNCE_SECONDS"]
    cooldown_s = cfg["COOLDOWN_SECONDS"]
    idle_confirm_target = cfg["IDLE_CONFIRM_CHECKS"]

    extra_list = [p.strip() for p in cfg["EXTRA_WATCH_PATHS"].split(":") if p.strip()]
    extra_set = set(extra_list)

    plugin_links = discover_symlinked_plugins()
    recursive_dirs = [
        HOME / ".agents",
        HOME / ".gemini" / "config" / "plugins",
        HOME / ".gemini" / "config" / "skills",
        *[Path(p) for p in sorted(plugin_links.keys())],
    ]
    non_recursive_dirs = [
        HOME,
        HOME / ".gemini" / "config",
        HOME / ".gemini" / "antigravity-cli",
        HOME / ".config" / "environment.d",
        HOME / ".config" / "mise",
        HOME / ".local" / "bin",
        HOME / ".cargo" / "bin",
        HOME / ".bun" / "bin",
        HOME / ".deno" / "bin",
        HOME / ".local" / "share" / "mise" / "shims",
        Path("/usr/local/bin"),
        Path("/var/lib/pacman/local"),
        *discover_mise_bins(),
        *[Path(p) for p in extra_list],
    ]
    # Deduplicate preserving order.
    seen: set[str] = set()
    uniq_non_rec: list[Path] = []
    for d in non_recursive_dirs:
        s = str(d)
        if s not in seen and d.is_dir():
            seen.add(s)
            uniq_non_rec.append(d)

    rec_existing = [d for d in recursive_dirs if d.is_dir()]
    procs: list[subprocess.Popen] = []
    sel = selectors.DefaultSelector()

    p_rec = spawn_inotify(rec_existing, recursive=True)
    if p_rec and p_rec.stdout:
        procs.append(p_rec)
        sel.register(p_rec.stdout, selectors.EVENT_READ, data=("rec", p_rec))
    p_flat = spawn_inotify(uniq_non_rec, recursive=False)
    if p_flat and p_flat.stdout:
        procs.append(p_flat)
        sel.register(p_flat.stdout, selectors.EVENT_READ, data=("flat", p_flat))

    if not procs:
        log("error: no watchable directories found")
        return 1

    log(
        f"started pid={os.getpid()} recursive={len(rec_existing)} non_recursive={len(uniq_non_rec)} "
        f"debounce={debounce_s}s cooldown={cooldown_s}s idle_checks={idle_confirm_target}"
    )
    write_state({"watching": True, "pending": False, "pendingReason": "", "pid": os.getpid()})

    pending_reason = ""
    debounce_until = 0.0
    cooldown_until = 0.0
    idle_streak = 0
    last_poll = 0.0
    force_bypass_pause = False

    try:
        while not stop_requested:
            events = sel.select(timeout=1.0)
            now = time.monotonic()

            for key, _mask in events:
                _tag, proc = key.data
                line = proc.stdout.readline()
                if not line:
                    sel.unregister(key.fileobj)
                    continue
                path_str = line.rstrip("\n")
                reason = classify_event(path_str, extra_set, plugin_links)
                if not reason:
                    continue
                if PAUSED_FILE.exists():
                    continue
                if now < cooldown_until:
                    continue
                if reason != pending_reason:
                    log(f"queued reload trigger: {reason}")
                pending_reason = reason
                debounce_until = now + debounce_s
                idle_streak = 0
                write_state({"pending": True, "pendingReason": pending_reason})

            # Exit if all inotifywait children died unexpectedly.
            if not any(p.poll() is None for p in procs):
                log("error: all inotifywait processes exited")
                return 1

            if TRIGGER_FILE.exists():
                try:
                    trig_reason = TRIGGER_FILE.read_text(encoding="utf-8").strip() or "slash:/reload"
                except Exception:
                    trig_reason = "slash:/reload"
                try:
                    TRIGGER_FILE.unlink(missing_ok=True)
                except Exception:
                    pass
                pending_reason = trig_reason
                debounce_until = 0.0
                cooldown_until = 0.0
                force_bypass_pause = True
                idle_streak = 0
                last_poll = 0.0
                log(f"explicit reload trigger received: {pending_reason}")
                write_state({"pending": True, "pendingReason": pending_reason})

            if PAUSED_FILE.exists() and not force_bypass_pause:
                continue

            if wake_requested:
                wake_requested = False
                if pending_reason:
                    last_poll = 0.0

            if pending_reason and now >= debounce_until and (now - last_poll) >= 1.5:
                last_poll = now
                running, turns = get_server_state()
                if not running:
                    log(f"agy server not running; clearing pending reload ({pending_reason})")
                    pending_reason = ""
                    force_bypass_pause = False
                    idle_streak = 0
                    write_state({"pending": False, "pendingReason": ""})
                    continue

                if turns == 0:
                    idle_streak += 1
                    if idle_streak >= idle_confirm_target:
                        reason_to_run = pending_reason
                        log(f"server idle confirmed ({idle_streak}/{idle_confirm_target}); running reload ({reason_to_run})")
                        try:
                            subprocess.run(
                                [str(RELOAD_SCRIPT), reason_to_run],
                                timeout=60,
                            )
                        except Exception as exc:
                            log(f"reload invocation error: {exc}")
                        pending_reason = ""
                        force_bypass_pause = False
                        idle_streak = 0
                        cooldown_until = time.monotonic() + cooldown_s
                        write_state({"pending": False, "pendingReason": ""})
                else:
                    if idle_streak > 0:
                        log(f"active turns={turns}; waiting for idle before reload ({pending_reason})")
                    idle_streak = 0
    finally:
        sel.close()
        for p in procs:
            if p.poll() is None:
                p.terminate()
        for p in procs:
            try:
                p.wait(timeout=3)
            except Exception:
                p.kill()
        try:
            PID_FILE.unlink(missing_ok=True)
        except Exception:
            pass
        write_state({"watching": False})
        log("stopped")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
