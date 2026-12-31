#!/usr/bin/env python3
"""Unit and end-to-end tests for side-shell MCP App (resolver, PTY, stdio MCP)."""

from __future__ import annotations

import base64
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

PLUGIN_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT_DIR = PLUGIN_ROOT / "scripts"
sys.path.insert(0, str(SCRIPT_DIR))

import mcp_terminal_server as mts  # noqa: E402
import project_resolver as pr  # noqa: E402


class TestProjectResolver(unittest.TestCase):
    def test_priority_chain_and_recent_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = pathlib.Path(tmp)
            proj_explicit = base / "explicit-proj"
            proj_sn = base / "sn-proj"
            proj_tr = base / "tr-proj"
            proj_active = base / "active-proj"
            proj_git = base / "git-proj"
            nested_git = proj_git / "a" / "b"
            for p in (proj_explicit, proj_sn, proj_tr, proj_active, nested_git):
                p.mkdir(parents=True)
            (proj_git / ".git").mkdir()
            dummy_file = proj_explicit / "file.txt"
            dummy_file.write_text("hi\n", encoding="utf-8")

            brain_dir = base / "brain"
            cache_dir = base / "cache"
            conv_id = "conv-abc"
            sn_file = brain_dir / conv_id / "scratch" / "session_namer_state.json"
            sn_file.parent.mkdir(parents=True)
            sn_file.write_text(
                json.dumps(
                    {
                        "dir_scores": {str(base): 99.0, str(proj_sn): 5.0},
                        "project_name": "sn-proj",
                    }
                ),
                encoding="utf-8",
            )
            tr_file = cache_dir / "by_conv" / f"{conv_id}.json"
            tr_file.parent.mkdir(parents=True)
            tr_file.write_text(
                json.dumps({"dir": str(proj_tr), "project_name": "tr-proj"}),
                encoding="utf-8",
            )
            active_file = cache_dir / "active_project.json"
            active_file.write_text(
                json.dumps({"dir": str(proj_active), "project_name": "active-proj"}),
                encoding="utf-8",
            )

            with mock.patch.object(pr, "get_brain_dir", return_value=brain_dir), mock.patch.object(
                pr, "get_cache_dir", return_value=cache_dir
            ), mock.patch.object(pr, "is_ignored_path", return_value=False):
                d, src, name = pr.resolve_target_dir(
                    explicit_dir=str(dummy_file), conv_id=conv_id, container_dirs=[str(base)]
                )
                self.assertEqual((d, src, name), (str(proj_explicit), "explicit", "explicit-proj"))

                d, src, name = pr.resolve_target_dir(
                    conv_id=conv_id, cwd=str(nested_git), container_dirs=[str(base)]
                )
                self.assertEqual((d, src, name), (str(proj_sn), "session-namer", "sn-proj"))

                sn_file.unlink()
                d, src, name = pr.resolve_target_dir(
                    conv_id=conv_id, cwd=str(nested_git), container_dirs=[str(base)]
                )
                self.assertEqual((d, src, name), (str(proj_tr), "side-shell-tracker", "tr-proj"))

                d, src, name = pr.resolve_target_dir(
                    conv_id="", cwd=str(nested_git), container_dirs=[str(base)]
                )
                self.assertEqual((d, src, name), (str(proj_active), "active-project", "active-proj"))

                recent = pr.list_recent_project_dirs(limit=10, container_dirs=[str(base)])
                recent_paths = [item["path"] for item in recent]
                self.assertIn(str(proj_active), recent_paths)
                self.assertIn(str(proj_tr), recent_paths)

                active_file.unlink()
                d, src, name = pr.resolve_target_dir(
                    conv_id="", cwd=str(nested_git), container_dirs=[str(base)]
                )
                self.assertEqual((d, src, name), (str(proj_git), "git-root", "git-proj"))

    def test_hook_cli_passive_tracking(self) -> None:
        # Use a temp dir outside /tmp because /tmp is intentionally ignored.
        with tempfile.TemporaryDirectory(dir=str(PLUGIN_ROOT)) as tmp:
            base = pathlib.Path(tmp)
            proj = base / "demo-app"
            proj.mkdir()
            (proj / ".git").mkdir()
            fake_home = base / "home"
            fake_home.mkdir()

            env = os.environ.copy()
            env["HOME"] = str(fake_home)
            script = str(SCRIPT_DIR / "project_resolver.py")

            payload = {
                "hookEventName": "PostToolUse",
                "conversationId": "conv-hook-1",
                "toolCall": {"name": "edit_file", "args": {"Path": str(proj / "src" / "main.ts")}},
                "cwd": str(base),
                "workspacePaths": [str(base)],
            }
            proc = subprocess.run(
                [sys.executable, script, "hook"],
                input=json.dumps(payload),
                text=True,
                capture_output=True,
                env=env,
                check=True,
            )
            self.assertEqual(json.loads(proc.stdout), {})

            cache = fake_home / ".gemini" / "antigravity-cli" / "cache" / "side-shell"
            active = json.loads((cache / "active_project.json").read_text(encoding="utf-8"))
            self.assertEqual(active["dir"], str(proj))


class TestPtySession(unittest.TestCase):
    def test_pty_pwd_resize_sigint_close(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sess = mts.PtySession("test-pty", cwd=tmp, shell="/bin/sh", cols=80, rows=24)
            try:
                # 1. Verify pwd output reflects target cwd
                seq0 = sess.poll(0, timeout_ms=150)["seq"]
                sess.write(b"pwd\r", wait_ms=150)
                collected = b""
                deadline = time.monotonic() + 2.0
                seq = seq0
                while time.monotonic() < deadline:
                    snap = sess.poll(seq, timeout_ms=200)
                    collected += base64.b64decode(snap["data"])
                    seq = snap["seq"]
                    if tmp.encode("utf-8") in collected:
                        break
                self.assertIn(tmp.encode("utf-8"), collected)

                # 2. Verify resize
                rz = sess.resize(120, 40)
                self.assertTrue(rz["ok"])
                self.assertEqual((sess.cols, sess.rows), (120, 40))

                # 3. Verify SIGINT interrupts a sleeping command
                sess.write(b"sleep 30\r", wait_ms=100)
                time.sleep(0.1)
                sig_res = sess.send_signal("SIGINT")
                self.assertTrue(sig_res["ok"])
                time.sleep(0.1)
                seq_after = sess._snapshot_after(-1)["seq"]
                sess.write(b"echo ALIVE_AFTER_INT\r", wait_ms=150)
                out = b""
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline:
                    snap = sess.poll(seq_after, timeout_ms=200)
                    out += base64.b64decode(snap["data"])
                    seq_after = snap["seq"]
                    if b"ALIVE_AFTER_INT" in out:
                        break
                self.assertIn(b"ALIVE_AFTER_INT", out)
            finally:
                sess.close()
            self.assertFalse(sess.alive)


class TestMcpStdioServer(unittest.TestCase):
    def test_mcp_protocol_resources_and_concurrency(self) -> None:
        server_script = str(SCRIPT_DIR / "mcp_terminal_server.py")
        proc = subprocess.Popen(
            [sys.executable, server_script],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        assert proc.stdin is not None and proc.stdout is not None

        responses: dict[int, dict] = {}
        cond = threading.Condition()

        def reader() -> None:
            for line in proc.stdout:  # type: ignore[union-attr]
                line = line.strip()
                if not line:
                    continue
                msg = json.loads(line)
                if "id" in msg:
                    with cond:
                        responses[int(msg["id"])] = msg
                        cond.notify_all()

        t = threading.Thread(target=reader, daemon=True)
        t.start()

        def send(msg: dict) -> None:
            proc.stdin.write(json.dumps(msg) + "\n")  # type: ignore[union-attr]
            proc.stdin.flush()  # type: ignore[union-attr]

        def wait_for(req_id: int, timeout: float = 5.0) -> dict:
            deadline = time.monotonic() + timeout
            with cond:
                while req_id not in responses:
                    rem = deadline - time.monotonic()
                    if rem <= 0:
                        raise AssertionError(f"Timed out waiting for response id={req_id}")
                    cond.wait(timeout=rem)
                return responses.pop(req_id)

        try:
            # 1. initialize
            send(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"protocolVersion": "2025-03-26", "capabilities": {}},
                }
            )
            r1 = wait_for(1)["result"]
            self.assertIn("tools", r1["capabilities"])
            self.assertIn("resources", r1["capabilities"])
            send({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})

            # 2. tools/list metadata checks
            send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
            tools = {t["name"]: t for t in wait_for(2)["result"]["tools"]}
            open_tool = tools["open_shell"]
            self.assertEqual(open_tool["_meta"]["ui"]["resourceUri"], "ui://side-shell/terminal.html")
            ep = open_tool["_meta"]["com.google.antigravity/ui"]["entrypoints"][0]
            self.assertEqual(ep["type"], "aux_pane")
            self.assertEqual(ep["tabKey"], "resourceUri")
            for helper in ("shell_write", "shell_poll", "shell_resize", "shell_control"):
                self.assertEqual(tools[helper]["_meta"]["ui"]["visibility"], ["app"])

            # 3. resources/list & resources/read (offline, no external CDN tags)
            send({"jsonrpc": "2.0", "id": 3, "method": "resources/list", "params": {}})
            res_list = wait_for(3)["result"]["resources"]
            self.assertEqual(res_list[0]["uri"], "ui://side-shell/terminal.html")
            self.assertEqual(res_list[0]["mimeType"], "text/html;profile=mcp-app")

            send(
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "resources/read",
                    "params": {"uri": "ui://side-shell/terminal.html"},
                }
            )
            content = wait_for(4)["result"]["contents"][0]
            self.assertEqual(content["mimeType"], "text/html;profile=mcp-app")
            html = content["text"]
            self.assertIn("ui/initialize", html)
            self.assertIn("ui/notifications/initialized", html)
            self.assertIsNone(re.search(r"<script[^>]+src=[\"']https?://", html, re.I))
            self.assertIsNone(re.search(r"<link[^>]+href=[\"']https?://", html, re.I))

            # 4. open_shell in a temp directory
            with tempfile.TemporaryDirectory() as tmp:
                send(
                    {
                        "jsonrpc": "2.0",
                        "id": 5,
                        "method": "tools/call",
                        "params": {"name": "open_shell", "arguments": {"directory": tmp}},
                    }
                )
                open_res = wait_for(5)["result"]
                self.assertFalse(open_res.get("isError", False))
                sc = open_res["structuredContent"]
                self.assertEqual(sc["cwd"], os.path.normpath(tmp))
                start_seq = sc["seq"]

                # 5. Concurrency check: start a 2000ms long-poll, then immediately send shell_write!
                send(
                    {
                        "jsonrpc": "2.0",
                        "id": 6,
                        "method": "tools/call",
                        "params": {
                            "name": "shell_poll",
                            "arguments": {"afterSeq": start_seq, "timeoutMs": 2000},
                        },
                    }
                )
                t0 = time.monotonic()
                time.sleep(0.08)
                send(
                    {
                        "jsonrpc": "2.0",
                        "id": 7,
                        "method": "tools/call",
                        "params": {
                            "name": "shell_write",
                            "arguments": {"data": "echo CONCURRENT_OK\r", "waitMs": 80},
                        },
                    }
                )
                write_res = wait_for(7, timeout=1.0)["result"]
                elapsed_write = time.monotonic() - t0
                self.assertFalse(write_res.get("isError", False))
                self.assertLess(elapsed_write, 1.0)

                poll_res = wait_for(6, timeout=2.5)["result"]
                poll_bytes = base64.b64decode(poll_res["structuredContent"]["data"])
                write_bytes = base64.b64decode(write_res["structuredContent"]["data"])
                self.assertIn(b"CONCURRENT_OK", poll_bytes + write_bytes)

                # 6. shell_resize & shell_control close
                send(
                    {
                        "jsonrpc": "2.0",
                        "id": 8,
                        "method": "tools/call",
                        "params": {"name": "shell_resize", "arguments": {"cols": 110, "rows": 35}},
                    }
                )
                self.assertTrue(wait_for(8)["result"]["structuredContent"]["ok"])

                send(
                    {
                        "jsonrpc": "2.0",
                        "id": 9,
                        "method": "tools/call",
                        "params": {"name": "shell_control", "arguments": {"action": "close"}},
                    }
                )
                self.assertTrue(wait_for(9)["result"]["structuredContent"]["closed"])
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2.0)


if __name__ == "__main__":
    unittest.main()
