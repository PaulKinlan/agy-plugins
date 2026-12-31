#!/usr/bin/env python3
"""Stdio MCP server exposing an interactive PTY shell as an Antigravity MCP App.

Standard library only (pty, termios, fcntl, select, threading, json). Works in
agy --hub, Antigravity Desktop App, Linux, macOS, WSL2, containers, and SSH.
"""

from __future__ import annotations

import atexit
import base64
from concurrent.futures import ThreadPoolExecutor
import errno
import fcntl
import json
import os
import pathlib
import pty
import select
import shlex
import signal
import struct
import subprocess
import sys
import termios
import threading
import time
from typing import Any

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
PLUGIN_ROOT = SCRIPT_DIR.parent
ASSET_HTML_PATH = PLUGIN_ROOT / "assets" / "terminal.html"
UI_RESOURCE_URI = "ui://side-shell/terminal.html"
UI_MIME_TYPE = "text/html;profile=mcp-app"

if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import project_resolver as pr  # noqa: E402

RING_MAX_BYTES = 256 * 1024
INITIAL_COLS = 100
INITIAL_ROWS = 30
MAX_WAIT_MS = 150
MAX_POLL_MS = 2500

# ---------------------------------------------------------------------------
# PTY Session Management
# ---------------------------------------------------------------------------


def _default_shell() -> str:
    env_shell = os.environ.get("SHELL", "").strip()
    if env_shell and os.path.isfile(env_shell) and os.access(env_shell, os.X_OK):
        return env_shell
    for candidate in ("/bin/bash", "/usr/bin/bash", "/bin/zsh", "/usr/bin/zsh", "/bin/sh"):
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return "/bin/sh"


def _set_winsize(fd: int, cols: int, rows: int) -> None:
    cols = max(20, min(400, int(cols)))
    rows = max(5, min(160, int(rows)))
    winsize = struct.pack("HHHH", rows, cols, 0, 0)
    fcntl.ioctl(fd, termios.TIOCSWINSZ, winsize)


def _make_controlling_tty(slave_fd: int) -> Any:
    def _preexec() -> None:
        os.setsid()
        fcntl.ioctl(slave_fd, termios.TIOCSCTTY, 0)

    return _preexec


class PtySession:
    """Interactive POSIX PTY session with monotonic ring buffer and reader thread."""

    def __init__(
        self,
        session_id: str,
        cwd: str,
        shell: str | None = None,
        cols: int = INITIAL_COLS,
        rows: int = INITIAL_ROWS,
        initial_command: str | None = None,
    ) -> None:
        self.session_id = session_id
        self.cwd = os.path.normpath(cwd) if cwd and os.path.isdir(cwd) else str(pathlib.Path.home())
        self.shell = shell or _default_shell()
        self.cols = max(20, min(400, int(cols)))
        self.rows = max(5, min(160, int(rows)))

        self._cond = threading.Condition()
        self._buf = bytearray()
        self._base_seq = 0
        self._end_seq = 0
        self._alive = True
        self._exit_code: int | None = None
        self._closed = False
        self._write_lock = threading.Lock()

        master_fd, slave_fd = pty.openpty()
        self._master_fd = master_fd
        try:
            _set_winsize(slave_fd, self.cols, self.rows)
        except OSError:
            pass

        env = os.environ.copy()
        env["TERM"] = "xterm-256color"
        env["COLORTERM"] = "truecolor"
        env["COLORFGBG"] = "15;0"
        env.pop("TMUX", None)

        self._proc = subprocess.Popen(
            [self.shell],
            cwd=self.cwd,
            env=env,
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            preexec_fn=_make_controlling_tty(slave_fd),
            close_fds=True,
        )
        os.close(slave_fd)

        self._reader = threading.Thread(
            target=self._reader_loop,
            name=f"pty-reader-{session_id}",
            daemon=True,
        )
        self._reader.start()

        if initial_command:
            cmd = initial_command if initial_command.endswith(("\n", "\r")) else initial_command + "\r"
            self.write_raw(cmd.encode("utf-8", errors="replace"))

    def _reader_loop(self) -> None:
        fd = self._master_fd
        while True:
            try:
                ready, _, _ = select.select([fd], [], [], 0.2)
            except (OSError, ValueError):
                break
            if ready:
                try:
                    chunk = os.read(fd, 16384)
                except OSError as exc:
                    if exc.errno in (errno.EIO, errno.EBADF):
                        break
                    if exc.errno == errno.EINTR:
                        continue
                    break
                if not chunk:
                    break
                with self._cond:
                    self._buf.extend(chunk)
                    self._end_seq += len(chunk)
                    overflow = len(self._buf) - RING_MAX_BYTES
                    if overflow > 0:
                        del self._buf[:overflow]
                        self._base_seq += overflow
                    self._cond.notify_all()
            else:
                if self._proc.poll() is not None:
                    # Drain any remaining bytes once process exits
                    try:
                        while True:
                            r2, _, _ = select.select([fd], [], [], 0.02)
                            if not r2:
                                break
                            tail = os.read(fd, 16384)
                            if not tail:
                                break
                            with self._cond:
                                self._buf.extend(tail)
                                self._end_seq += len(tail)
                                overflow = len(self._buf) - RING_MAX_BYTES
                                if overflow > 0:
                                    del self._buf[:overflow]
                                    self._base_seq += overflow
                                self._cond.notify_all()
                    except OSError:
                        pass
                    break

        exit_code = self._proc.poll()
        with self._cond:
            self._alive = False
            self._exit_code = exit_code
            self._cond.notify_all()

    def live_cwd(self) -> str:
        if self._alive and self._proc.pid:
            proc_cwd = pathlib.Path(f"/proc/{self._proc.pid}/cwd")
            try:
                resolved = os.readlink(str(proc_cwd))
                if resolved and os.path.isdir(resolved):
                    self.cwd = resolved
                    return resolved
            except OSError:
                pass
        return self.cwd

    def _snapshot_after(self, after_seq: int) -> dict[str, Any]:
        with self._cond:
            if after_seq < 0:
                after_seq = self._base_seq
            truncated = after_seq < self._base_seq
            start_seq = max(after_seq, self._base_seq)
            offset = start_seq - self._base_seq
            chunk = bytes(self._buf[offset:]) if offset < len(self._buf) else b""
            seq = self._end_seq
            alive = self._alive
            exit_code = self._exit_code
        return {
            "sessionId": self.session_id,
            "seq": seq,
            "data": base64.b64encode(chunk).decode("ascii"),
            "encoding": "base64",
            "truncated": truncated,
            "alive": alive,
            "exitCode": exit_code,
            "cwd": self.live_cwd(),
            "cols": self.cols,
            "rows": self.rows,
        }

    def write_raw(self, data_bytes: bytes) -> None:
        if not data_bytes or self._closed:
            return
        with self._write_lock:
            view = memoryview(data_bytes)
            written = 0
            while written < len(view):
                try:
                    n = os.write(self._master_fd, view[written:])
                except OSError as exc:
                    if exc.errno == errno.EINTR:
                        continue
                    if exc.errno in (errno.EIO, errno.EBADF):
                        return
                    raise
                if n <= 0:
                    break
                written += n

    def write(self, data_bytes: bytes, wait_ms: int = 40) -> dict[str, Any]:
        with self._cond:
            before_seq = self._end_seq
        self.write_raw(data_bytes)
        wait_s = max(0, min(MAX_WAIT_MS, int(wait_ms))) / 1000.0
        if wait_s > 0:
            deadline = time.monotonic() + wait_s
            with self._cond:
                while self._alive and self._end_seq == before_seq:
                    rem = deadline - time.monotonic()
                    if rem <= 0:
                        break
                    self._cond.wait(timeout=rem)
        return self._snapshot_after(before_seq)

    def poll(self, after_seq: int, timeout_ms: int = 1200) -> dict[str, Any]:
        timeout_s = max(0, min(MAX_POLL_MS, int(timeout_ms))) / 1000.0
        deadline = time.monotonic() + timeout_s
        with self._cond:
            while self._alive and self._end_seq <= after_seq:
                rem = deadline - time.monotonic()
                if rem <= 0:
                    break
                self._cond.wait(timeout=rem)
        return self._snapshot_after(after_seq)

    def resize(self, cols: int, rows: int) -> dict[str, Any]:
        cols = max(20, min(400, int(cols)))
        rows = max(5, min(160, int(rows)))
        self.cols = cols
        self.rows = rows
        if not self._closed:
            try:
                _set_winsize(self._master_fd, cols, rows)
            except OSError:
                pass
        return {"sessionId": self.session_id, "cols": cols, "rows": rows, "ok": True}

    def send_signal(self, sig_name: str) -> dict[str, Any]:
        name = sig_name.strip().upper()
        if name in ("SIGINT", "INT", "CTRL-C"):
            self.write_raw(b"\x03")
            return {"ok": True, "signal": "SIGINT"}
        if name in ("EOF", "CTRL-D"):
            self.write_raw(b"\x04")
            return {"ok": True, "signal": "EOF"}
        if name in ("SIGTERM", "TERM"):
            try:
                if self._proc.poll() is None:
                    os.killpg(os.getpgid(self._proc.pid), signal.SIGTERM)
            except OSError:
                pass
            return {"ok": True, "signal": "SIGTERM"}
        raise ValueError(f"Unsupported signal: {sig_name!r}")

    def cd(self, target_dir: str) -> None:
        norm = os.path.normpath(os.path.expanduser(target_dir))
        if not os.path.isdir(norm):
            raise FileNotFoundError(f"Directory does not exist: {norm}")
        self.cwd = norm
        self.write_raw(f"cd {shlex.quote(norm)}\r".encode("utf-8"))

    @property
    def alive(self) -> bool:
        with self._cond:
            return self._alive

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if self._proc.poll() is None:
                try:
                    os.killpg(os.getpgid(self._proc.pid), signal.SIGHUP)
                except OSError:
                    pass
                try:
                    self._proc.wait(timeout=0.3)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(os.getpgid(self._proc.pid), signal.SIGKILL)
                    except OSError:
                        pass
                    try:
                        self._proc.wait(timeout=0.3)
                    except subprocess.TimeoutExpired:
                        pass
        finally:
            try:
                os.close(self._master_fd)
            except OSError:
                pass
            with self._cond:
                self._alive = False
                self._cond.notify_all()


class SessionManager:
    """Manages reusable named PTY sessions."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sessions: dict[str, PtySession] = {}

    def open(
        self,
        session_id: str = "default",
        directory: str | None = None,
        command: str | None = None,
        restart: bool = False,
        cols: int = INITIAL_COLS,
        rows: int = INITIAL_ROWS,
    ) -> dict[str, Any]:
        resolved, source, project_name = pr.resolve_target_dir(explicit_dir=directory)
        recent = pr.list_recent_project_dirs()

        with self._lock:
            existing = self._sessions.get(session_id)
            if existing is not None and (restart or not existing.alive):
                existing.close()
                existing = None
                self._sessions.pop(session_id, None)

            if existing is None:
                sess = PtySession(
                    session_id=session_id,
                    cwd=resolved,
                    cols=cols,
                    rows=rows,
                    initial_command=command,
                )
                self._sessions[session_id] = sess
                # Wait briefly so the initial shell prompt is ready on attach
                snap = sess.poll(after_seq=0, timeout_ms=250)
                snap["seq_start"] = 0
                return {
                    **snap,
                    "source": source,
                    "projectName": project_name,
                    "shell": sess.shell,
                    "recentDirs": recent,
                    "created": True,
                }

            # Existing alive session: optionally cd or run command
            if directory and os.path.normpath(resolved) != os.path.normpath(existing.live_cwd()):
                existing.cd(resolved)
            if command:
                cmd = command if command.endswith(("\n", "\r")) else command + "\r"
                existing.write_raw(cmd.encode("utf-8", errors="replace"))
            # Return full ring buffer snapshot so a freshly opened iframe sees recent output
            snap = existing._snapshot_after(0)
            return {
                **snap,
                "source": source,
                "projectName": os.path.basename(snap["cwd"]) or project_name,
                "shell": existing.shell,
                "recentDirs": recent,
                "created": False,
            }

    def get(self, session_id: str = "default") -> PtySession:
        with self._lock:
            sess = self._sessions.get(session_id)
        if sess is None:
            raise KeyError(f"Unknown session: {session_id!r}")
        return sess

    def control(
        self,
        action: str,
        session_id: str = "default",
        directory: str | None = None,
        sig_name: str = "SIGINT",
    ) -> dict[str, Any]:
        act = action.strip().lower()
        if act == "restart":
            return self.open(session_id=session_id, directory=directory, restart=True)
        if act == "cd":
            if not directory:
                raise ValueError("directory is required for action='cd'")
            sess = self.get(session_id)
            resolved, source, name = pr.resolve_target_dir(explicit_dir=directory)
            sess.cd(resolved)
            snap = sess.poll(after_seq=sess._snapshot_after(-1)["seq"], timeout_ms=150)
            return {
                **snap,
                "source": source,
                "projectName": name,
                "recentDirs": pr.list_recent_project_dirs(),
            }
        if act == "signal":
            sess = self.get(session_id)
            return sess.send_signal(sig_name)
        if act == "close":
            with self._lock:
                sess = self._sessions.pop(session_id, None)
            if sess:
                sess.close()
            return {"sessionId": session_id, "closed": sess is not None}
        if act == "list_dirs":
            return {"recentDirs": pr.list_recent_project_dirs()}
        raise ValueError(f"Unknown control action: {action!r}")

    def close_all(self) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for sess in sessions:
            sess.close()


# ---------------------------------------------------------------------------
# MCP Tool & Resource Definitions
# ---------------------------------------------------------------------------

TOOLS: list[dict[str, Any]] = [
    {
        "name": "open_shell",
        "description": (
            "Open (or focus) the interactive Project Shell MCP App in the Antigravity side panel "
            "(agy --hub or Desktop App), automatically rooted in the active session's project directory."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "directory": {
                    "type": "string",
                    "description": "Optional directory to start (or cd) the shell in.",
                },
                "command": {
                    "type": "string",
                    "description": "Optional command to run inside the shell after opening.",
                },
                "restart": {
                    "type": "boolean",
                    "description": "If true, terminate the existing PTY and spawn a fresh shell.",
                },
                "sessionId": {
                    "type": "string",
                    "description": "Optional session identifier (defaults to 'default').",
                },
                "cols": {"type": "integer", "description": "Initial terminal columns."},
                "rows": {"type": "integer", "description": "Initial terminal rows."},
            },
        },
        "_meta": {
            "ui": {"resourceUri": UI_RESOURCE_URI},
            "com.google.antigravity/ui": {
                "entrypoints": [
                    {
                        "type": "aux_pane",
                        "title": "Project Shell",
                        "tabKey": "resourceUri",
                    }
                ]
            },
        },
    },
    {
        "name": "shell_write",
        "description": "Write input bytes (base64 or UTF-8 text) to an active PTY shell session.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "sessionId": {"type": "string"},
                "data": {"type": "string", "description": "UTF-8 input text or base64 bytes."},
                "encoding": {"type": "string", "enum": ["utf-8", "base64"]},
                "waitMs": {"type": "integer"},
            },
            "required": ["data"],
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "shell_poll",
        "description": "Long-poll for new PTY output bytes since afterSeq.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "sessionId": {"type": "string"},
                "afterSeq": {"type": "integer"},
                "timeoutMs": {"type": "integer"},
            },
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "shell_resize",
        "description": "Resize the active PTY window dimensions.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "sessionId": {"type": "string"},
                "cols": {"type": "integer"},
                "rows": {"type": "integer"},
            },
            "required": ["cols", "rows"],
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "shell_control",
        "description": "Control an active PTY shell session (restart, cd, signal, close, list_dirs).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "sessionId": {"type": "string"},
                "action": {
                    "type": "string",
                    "enum": ["restart", "cd", "signal", "close", "list_dirs"],
                },
                "directory": {"type": "string"},
                "signal": {"type": "string"},
            },
            "required": ["action"],
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
]

# ---------------------------------------------------------------------------
# MCP Stdio JSON-RPC 2.0 Server
# ---------------------------------------------------------------------------


class McpServer:
    def __init__(self) -> None:
        self.manager = SessionManager()
        self._stdout_lock = threading.Lock()
        self._executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix="mcp-tool")
        atexit.register(self.shutdown)

    def shutdown(self) -> None:
        self.manager.close_all()
        self._executor.shutdown(wait=False)

    def _send(self, message: dict[str, Any]) -> None:
        line = json.dumps(message, ensure_ascii=False) + "\n"
        with self._stdout_lock:
            sys.stdout.write(line)
            sys.stdout.flush()

    def _reply(self, req_id: Any, result: dict[str, Any]) -> None:
        self._send({"jsonrpc": "2.0", "id": req_id, "result": result})

    def _error(self, req_id: Any, code: int, message: str) -> None:
        self._send(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": code, "message": message},
            }
        )

    def _tool_result(self, text: str, structured: dict[str, Any]) -> dict[str, Any]:
        return {
            "content": [{"type": "text", "text": text}],
            "structuredContent": structured,
        }

    def _tool_error(self, message: str) -> dict[str, Any]:
        return {
            "content": [{"type": "text", "text": message}],
            "isError": True,
        }

    def _handle_tool_call(self, req_id: Any, params: dict[str, Any]) -> None:
        name = str(params.get("name") or "")
        args = params.get("arguments")
        if not isinstance(args, dict):
            args = {}
        session_id = str(args.get("sessionId") or "default")

        try:
            if name == "open_shell":
                data = self.manager.open(
                    session_id=session_id,
                    directory=args.get("directory") or None,
                    command=args.get("command") or None,
                    restart=bool(args.get("restart", False)),
                    cols=int(args.get("cols") or INITIAL_COLS),
                    rows=int(args.get("rows") or INITIAL_ROWS),
                )
                verb = "Opened" if data.get("created") else "Connected to"
                text = (
                    f"{verb} Project Shell ({data.get('shell')}) in {data.get('cwd')} "
                    f"[{data.get('source')}]. Open the Project Shell tab in the side panel "
                    "to interact with it."
                )
                self._reply(req_id, self._tool_result(text, data))
                return

            if name == "shell_write":
                sess = self.manager.get(session_id)
                raw_data = str(args.get("data") or "")
                enc = str(args.get("encoding") or "utf-8").lower()
                if enc == "base64":
                    payload_bytes = base64.b64decode(raw_data)
                else:
                    payload_bytes = raw_data.encode("utf-8", errors="replace")
                wait_ms = int(args.get("waitMs") if args.get("waitMs") is not None else 40)
                snap = sess.write(payload_bytes, wait_ms=wait_ms)
                self._reply(req_id, self._tool_result(f"wrote {len(payload_bytes)} bytes", snap))
                return

            if name == "shell_poll":
                sess = self.manager.get(session_id)
                after_seq = int(args.get("afterSeq") if args.get("afterSeq") is not None else 0)
                timeout_ms = int(
                    args.get("timeoutMs") if args.get("timeoutMs") is not None else 1200
                )
                snap = sess.poll(after_seq=after_seq, timeout_ms=timeout_ms)
                self._reply(req_id, self._tool_result(f"seq={snap['seq']}", snap))
                return

            if name == "shell_resize":
                sess = self.manager.get(session_id)
                cols = int(args.get("cols") or INITIAL_COLS)
                rows = int(args.get("rows") or INITIAL_ROWS)
                res = sess.resize(cols, rows)
                self._reply(req_id, self._tool_result(f"resized to {cols}x{rows}", res))
                return

            if name == "shell_control":
                action = str(args.get("action") or "")
                res = self.manager.control(
                    action=action,
                    session_id=session_id,
                    directory=args.get("directory") or None,
                    sig_name=str(args.get("signal") or "SIGINT"),
                )
                self._reply(req_id, self._tool_result(f"control {action} ok", res))
                return

            self._reply(req_id, self._tool_error(f"Unknown tool: {name}"))
        except Exception as exc:
            self._reply(req_id, self._tool_error(str(exc)))

    def handle_request(self, msg: dict[str, Any]) -> None:
        method = str(msg.get("method") or "")
        req_id = msg.get("id")
        has_id = "id" in msg and req_id is not None
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

        # Notifications (no id) require no response
        if not has_id:
            return

        if method == "initialize":
            proto = str(params.get("protocolVersion") or "2025-03-26")
            self._reply(
                req_id,
                {
                    "protocolVersion": proto,
                    "serverInfo": {"name": "side-shell", "version": "1.0.0"},
                    "capabilities": {
                        "tools": {},
                        "resources": {},
                    },
                },
            )
            return

        if method == "ping":
            self._reply(req_id, {})
            return

        if method == "tools/list":
            self._reply(req_id, {"tools": TOOLS})
            return

        if method == "resources/list":
            self._reply(
                req_id,
                {
                    "resources": [
                        {
                            "uri": UI_RESOURCE_URI,
                            "name": "Project Shell",
                            "description": "Interactive PTY shell UI for the Antigravity side panel.",
                            "mimeType": UI_MIME_TYPE,
                        }
                    ]
                },
            )
            return

        if method == "resources/read":
            uri = str(params.get("uri") or "")
            if uri != UI_RESOURCE_URI:
                self._error(req_id, -32002, f"Resource not found: {uri}")
                return
            try:
                html = ASSET_HTML_PATH.read_text(encoding="utf-8")
            except OSError as exc:
                self._error(req_id, -32603, f"Failed to read UI resource: {exc}")
                return
            self._reply(
                req_id,
                {
                    "contents": [
                        {
                            "uri": UI_RESOURCE_URI,
                            "mimeType": UI_MIME_TYPE,
                            "text": html,
                            "_meta": {"ui": {"prefersBorder": False}},
                        }
                    ]
                },
            )
            return

        if method == "tools/call":
            # Dispatch concurrently so long-polling shell_poll never blocks writes/resizes.
            self._executor.submit(self._handle_tool_call, req_id, params)
            return

        self._error(req_id, -32601, f"Method not found: {method}")

    def run_forever(self) -> int:
        def _handle_term(_signum: int, _frame: Any) -> None:
            self.shutdown()
            sys.exit(0)

        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                signal.signal(sig, _handle_term)
            except (ValueError, OSError):
                pass

        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(msg, dict):
                self.handle_request(msg)
        self.shutdown()
        return 0


def main() -> int:
    return McpServer().run_forever()


if __name__ == "__main__":
    sys.exit(main())
