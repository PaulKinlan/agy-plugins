#!/usr/bin/env python3
"""Unit and integration tests for session_namer.py (mock ConversationService only)."""

from __future__ import annotations

import copy
import http.server
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import unittest

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPT_DIR))

import session_namer as sn  # noqa: E402


class _MockLSHandler(http.server.BaseHTTPRequestHandler):
    server_version = "MockLS/1.0"

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body_raw = self.rfile.read(length).decode("utf-8") if length else "{}"
        body = json.loads(body_raw)
        rec = {
            "path": self.path,
            "headers": {k.lower(): v for k, v in self.headers.items()},
            "body": body,
        }
        self.server.requests.append(rec)  # type: ignore[attr-defined]

        response: dict = {}
        if self.path.endswith("/GetConversation"):
            conv_id = body.get("conversationId", "")
            response = self.server.conversations.get(conv_id, {})  # type: ignore[attr-defined]
        elif self.path.endswith("/UpdateConversation"):
            conv_id = body.get("conversationId", "")
            ann = body.get("annotations", {})
            conv = self.server.conversations.setdefault(conv_id, {"id": conv_id, "annotations": {}})  # type: ignore[attr-defined]
            conv.setdefault("annotations", {}).update(ann)
            response = conv
        elif self.path.endswith("/ListConversations"):
            response = {"conversations": list(self.server.conversations.values())}  # type: ignore[attr-defined]

        encoded = json.dumps(response).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)


class _MockLSServer:
    def __init__(self) -> None:
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockLSHandler)
        self.httpd.requests = []  # type: ignore[attr-defined]
        self.httpd.conversations = {}  # type: ignore[attr-defined]
        self.port = self.httpd.server_address[1]
        self.addr = f"127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def requests(self) -> list[dict]:
        return self.httpd.requests  # type: ignore[attr-defined]

    @property
    def conversations(self) -> dict:
        return self.httpd.conversations  # type: ignore[attr-defined]

    def __enter__(self) -> "_MockLSServer":
        self.thread.start()
        return self

    def __exit__(self, *args) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


class TestDirectoryResolution(unittest.TestCase):
    def setUp(self) -> None:
        self.home = str(pathlib.Path.home())
        self.containers = ["~", "~/Code", "~/Work", "~/Projects", "~/src", "~/repos"]

    def test_container_dir_resolution(self) -> None:
        path = f"{self.home}/Code/chores/src/db.ts"
        root, name = sn.find_project_root(path, self.containers)
        self.assertEqual(root, f"{self.home}/Code/chores")
        self.assertEqual(name, "chores")

    def test_git_marker_walk_up(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = pathlib.Path(tmp) / "my-repo"
            nested = repo / "packages" / "web" / "src"
            nested.mkdir(parents=True)
            (repo / ".git").mkdir()
            target = nested / "index.ts"
            target.write_text("export {}\n", encoding="utf-8")

            root, name = sn.find_project_root(str(target), [tmp])
            self.assertEqual(root, str(repo))
            self.assertEqual(name, "my-repo")

    def test_ignored_noise_paths(self) -> None:
        self.assertTrue(sn.is_ignored_path(f"{self.home}/.gemini/antigravity-cli/settings.json"))
        self.assertTrue(sn.is_ignored_path(f"{self.home}/.gemini/antigravity/brain/abc/x.md"))
        self.assertTrue(sn.is_ignored_path(f"{self.home}/.agents/skills/foo/SKILL.md"))
        self.assertTrue(sn.is_ignored_path("/tmp/scratch.txt"))
        self.assertTrue(sn.is_ignored_path("/var/log/syslog"))
        self.assertTrue(sn.is_ignored_path("/usr/bin/python3"))

    def test_plugin_authoring_path(self) -> None:
        plugin_file = f"{self.home}/.gemini/config/plugins/my-cool-plugin/hooks.json"
        self.assertTrue(sn.is_ignored_path(plugin_file, "read_file"))
        self.assertFalse(sn.is_ignored_path(plugin_file, "edit_file"))
        root, name = sn.find_project_root(plugin_file, self.containers)
        self.assertEqual(name, "plugin:my-cool-plugin")
        self.assertTrue(root.endswith("plugins/my-cool-plugin"))

    def test_run_command_cd_git_c_and_clone(self) -> None:
        cmd1 = f"cd {self.home}/Code/chores && git -C {self.home}/Code/wasm-vs-js status"
        hits1 = sn.extract_paths_from_tool_call(
            "run_command",
            {"CommandLine": cmd1},
            f"{self.home}/Code",
            [f"{self.home}/Code"],
            self.containers,
        )
        names1 = [sn.find_project_root(p, self.containers)[1] for p, _ in hits1]
        self.assertIn("chores", names1)
        self.assertIn("wasm-vs-js", names1)

        hits2 = sn.extract_paths_from_tool_call(
            "run_command",
            {"CommandLine": "git clone https://github.com/org/spec-runtime.git"},
            f"{self.home}/Code",
            [f"{self.home}/Code"],
            self.containers,
        )
        names2 = [sn.find_project_root(p, self.containers)[1] for p, _ in hits2]
        self.assertIn("spec-runtime", names2)

    def test_switching_projects_mid_session_decays_scores(self) -> None:
        state = sn.default_state("c1")
        sn.update_dir_focus(
            state,
            [(f"{self.home}/Code/alpha/a.ts", 5.0)],
            f"{self.home}/Code",
            [f"{self.home}/Code"],
            self.containers,
        )
        self.assertEqual(state["project_name"], "alpha")

        # Switch to beta with two high-weight edits
        sn.update_dir_focus(
            state,
            [(f"{self.home}/Code/beta/b.ts", 5.0)],
            f"{self.home}/Code",
            [f"{self.home}/Code"],
            self.containers,
        )
        # alpha decayed to 4.25, beta is 5.0 -> beta wins immediately
        self.assertEqual(state["project_name"], "beta")
        self.assertAlmostEqual(state["dir_scores"][f"{self.home}/Code/alpha"], 4.25, places=3)

    def test_git_branch_lookup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            git_dir = pathlib.Path(tmp) / ".git"
            git_dir.mkdir()
            (git_dir / "HEAD").write_text("ref: refs/heads/feat/simd-opt\n", encoding="utf-8")
            self.assertEqual(sn.get_git_branch(tmp), "feat/simd-opt")
            (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
            self.assertEqual(sn.get_git_branch(tmp), "")


class TestIntentEvolution(unittest.TestCase):
    def test_unwrap_user_request_and_metadata(self) -> None:
        raw = (
            "<USER_REQUEST>\nI would like you to fix the flaky login test\n</USER_REQUEST>\n"
            "<ADDITIONAL_METADATA>time: 2026</ADDITIONAL_METADATA>"
        )
        cleaned = sn.clean_user_input(raw)
        self.assertEqual(cleaned, "I would like you to fix the flaky login test")
        self.assertEqual(sn.distill_intent(cleaned, "auth"), "Fix the flaky login test")

    def test_bootstrap_replaced_by_substantive_turn_and_confirmations_ignored(self) -> None:
        state = sn.default_state("c2")
        state["project_name"] = "chores"

        sn._maybe_update_intent_from_user_input(state, "Clone chores repo")
        self.assertTrue(state["intent_is_bootstrap"])
        self.assertEqual(state["intent"], "Clone chores repo")

        sn._maybe_update_intent_from_user_input(state, "Add recurring tasks in chores")
        self.assertFalse(state["intent_is_bootstrap"])
        self.assertEqual(state["intent"], "Add recurring tasks in chores")

        sn._maybe_update_intent_from_user_input(state, "yes")
        self.assertEqual(state["intent"], "Add recurring tasks in chores")
        sn._maybe_update_intent_from_user_input(state, "proceed")
        self.assertEqual(state["intent"], "Add recurring tasks in chores")
        sn._maybe_update_intent_from_user_input(state, "try again")
        self.assertEqual(state["intent"], "Add recurring tasks in chores")

    def test_redundant_project_prefix_stripped(self) -> None:
        self.assertEqual(sn.distill_intent("in chores, add dark mode", "chores"), "Add dark mode")
        self.assertEqual(sn.distill_intent("for chores: wire up cron", "chores"), "Wire up cron")

    def test_activity_fallback_after_bootstrap_edit(self) -> None:
        state = sn.default_state("c3")
        state["project_name"] = "chores"
        state["intent"] = "Clone chores repo"
        state["intent_is_bootstrap"] = True
        state["has_edits"] = True
        state["recent_files"] = ["/home/u/Code/chores/auth.ts"]
        cfg = copy.deepcopy(sn.DEFAULT_CONFIG)
        title = sn.format_title(state, cfg)
        self.assertEqual(title, "🔵 chores · Edit auth.ts")


class TestCommandClassificationAndStatus(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = copy.deepcopy(sn.DEFAULT_CONFIG)

    def _run_cmd_event(self, state: dict, cmd: str, error: str = "", transcript_path: str = "", step_idx: int = 1) -> None:
        payload = {
            "hookEventName": "PostToolUse",
            "conversationId": state["conversation_id"],
            "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
            "stepIdx": step_idx,
            "error": error,
            "transcriptPath": transcript_path,
            "cwd": "/tmp",
            "workspacePaths": [],
        }
        sn._apply_post_tool_use(state, payload, self.cfg)

    def test_failure_and_recovery_lifecycle(self) -> None:
        state = sn.default_state("c4")
        state["project_name"] = "wasm-vs-js"
        state["intent"] = "Optimize SIMD"

        # build fail
        self._run_cmd_event(state, "npm run build", error="exit status 1")
        self.assertEqual(state["status"], "error")
        self.assertEqual(state["alert_tag"], "build fail")
        self.assertIn("🔴 wasm-vs-js [build fail]", sn.format_title(state, self.cfg))

        # test fail
        self._run_cmd_event(state, "pytest -q", error="exit status 1")
        self.assertEqual(state["alert_tag"], "test fail")

        # type err
        self._run_cmd_event(state, "tsc --noEmit", error="exit status 2")
        self.assertEqual(state["alert_tag"], "type err")

        # lint fail
        self._run_cmd_event(state, "eslint src/", error="exit status 1")
        self.assertEqual(state["alert_tag"], "lint fail")

        # passing test clears error to green
        self._run_cmd_event(state, "pytest -q", error="")
        self.assertEqual(state["status"], "passing")
        self.assertEqual(state["alert_tag"], "")
        self.assertTrue(sn.format_title(state, self.cfg).startswith("🟢 wasm-vs-js"))

        # edit_file transitions green -> yellow
        sn._apply_post_tool_use(
            state,
            {
                "hookEventName": "PostToolUse",
                "conversationId": "c4",
                "toolCall": {"name": "edit_file", "args": {"Path": "/tmp/a.py"}},
                "cwd": "/tmp",
                "workspacePaths": [],
            },
            self.cfg,
        )
        self.assertEqual(state["status"], "editing")
        self.assertTrue(sn.format_title(state, self.cfg).startswith("🟡 wasm-vs-js"))

        # git push -> purple
        self._run_cmd_event(state, "git push origin HEAD", error="")
        self.assertEqual(state["status"], "shipped")
        self.assertEqual(state["alert_tag"], "")
        self.assertTrue(sn.format_title(state, self.cfg).startswith("🟣 wasm-vs-js"))

        # gh pr create -> purple [PR]
        self._run_cmd_event(state, "gh pr create --fill", error="")
        self.assertEqual(state["status"], "shipped")
        self.assertEqual(state["alert_tag"], "PR")
        self.assertTrue(sn.format_title(state, self.cfg).startswith("🟣 wasm-vs-js [PR]"))

    def test_benign_probe_exit_1_does_not_turn_red(self) -> None:
        state = sn.default_state("c5")
        state["status"] = "editing"
        state["has_edits"] = True
        self._run_cmd_event(state, "grep -rn 'missing' src/", error="exit status 1")
        self.assertEqual(state["status"], "editing")
        self.assertEqual(state["alert_tag"], "")

    def test_transcript_tail_exit_code_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tpath = pathlib.Path(tmp) / "transcript.jsonl"
            lines = [
                json.dumps({"step_index": 5, "type": "GENERIC", "exit_code": 0, "content": "ok"}),
                json.dumps({"step_index": 6, "type": "GENERIC", "exit_code": 2, "content": "Command exited with code 2"}),
            ]
            tpath.write_text("\n".join(lines) + "\n", encoding="utf-8")
            self.assertTrue(sn.detect_command_failure_from_transcript(str(tpath), 6))
            self.assertFalse(sn.detect_command_failure_from_transcript(str(tpath), 5))

            state = sn.default_state("c6")
            self._run_cmd_event(state, "npm run build", error="", transcript_path=str(tpath), step_idx=6)
            self.assertEqual(state["status"], "error")
            self.assertEqual(state["alert_tag"], "build fail")

    def test_stop_reasons(self) -> None:
        state = sn.default_state("c7")
        sn._apply_stop(state, {"terminationReason": "ERROR"})
        self.assertEqual((state["status"], state["alert_tag"]), ("error", "error"))

        sn._apply_stop(state, {"terminationReason": "USER_CANCELED"})
        self.assertEqual((state["status"], state["alert_tag"]), ("warning", "canceled"))

        sn._apply_stop(state, {"terminationReason": "MAX_INVOCATIONS"})
        self.assertEqual((state["status"], state["alert_tag"]), ("warning", "limit"))

        state["has_edits"] = True
        state["status"] = "editing"
        state["alert_tag"] = "plan"
        sn._apply_stop(state, {"terminationReason": "NO_TOOL_CALL"})
        self.assertEqual((state["status"], state["alert_tag"]), ("editing", ""))


class TestFormattingAndFreeze(unittest.TestCase):
    def test_alert_tag_never_truncated(self) -> None:
        cfg = copy.deepcopy(sn.DEFAULT_CONFIG)
        cfg["max_title_len"] = 45
        cfg["max_dir_len"] = 16
        state = sn.default_state("c8")
        state["project_name"] = "super-long-repository-name-here"
        state["status"] = "error"
        state["alert_tag"] = "build fail"
        state["intent"] = "Implement a very long streaming optimization pipeline"

        title = sn.format_title(state, cfg)
        self.assertIn("[build fail]", title)
        self.assertLessEqual(len(title), 45)
        self.assertTrue(title.startswith("🔴 "))

    def test_freeze_returns_exact_title(self) -> None:
        cfg = copy.deepcopy(sn.DEFAULT_CONFIG)
        state = sn.default_state("c9")
        state["title_frozen"] = True
        state["frozen_title"] = "My Exact Frozen Name"
        state["status"] = "error"
        state["alert_tag"] = "build fail"
        self.assertEqual(sn.format_title(state, cfg), "My Exact Frozen Name")


class TestIntegrationWithMockLS(unittest.TestCase):
    def test_hook_cli_end_to_end_and_manual_rename(self) -> None:
        with _MockLSServer() as mock_ls, tempfile.TemporaryDirectory() as tmp:
            artifact_dir = pathlib.Path(tmp) / "artifacts"
            plugin_data = pathlib.Path(tmp) / "plugin_data"
            home = str(pathlib.Path.home())
            conv_id = "test-conv-123"
            mock_ls.conversations[conv_id] = {"id": conv_id, "annotations": {"title": ""}}

            env = os.environ.copy()
            env["ANTIGRAVITY_LS_ADDRESS"] = mock_ls.addr
            env["ANTIGRAVITY_CSRF_TOKEN"] = "mock-csrf-token"
            env["ANTIGRAVITY_CONVERSATION_ID"] = conv_id
            env["PLUGIN_DATA"] = str(plugin_data)

            script = str(SCRIPT_DIR / "session_namer.py")

            def run_hook(payload: dict) -> dict:
                proc = subprocess.run(
                    [sys.executable, script, "hook"],
                    input=json.dumps(payload),
                    text=True,
                    capture_output=True,
                    env=env,
                    check=True,
                )
                return json.loads(proc.stdout)

            # 1. PreInvocation
            out1 = run_hook(
                {
                    "hookEventName": "PreInvocation",
                    "conversationId": conv_id,
                    "artifactDirectoryPath": str(artifact_dir),
                    "invocationNum": 0,
                    "lastUserInput": "Please add dark mode to settings",
                    "cwd": f"{home}/Code/chores",
                    "workspacePaths": [f"{home}/Code/chores"],
                }
            )
            self.assertEqual(out1, {})
            title1 = mock_ls.conversations[conv_id]["annotations"]["title"]
            self.assertEqual(title1, "🔵 chores · Add dark mode to settings")

            # Verify Connect headers and path
            update_reqs = [r for r in mock_ls.requests if r["path"].endswith("/UpdateConversation")]
            self.assertGreaterEqual(len(update_reqs), 1)
            self.assertEqual(update_reqs[0]["headers"]["connect-protocol-version"], "1")
            self.assertEqual(update_reqs[0]["headers"]["x-antigravity-csrf-token"], "mock-csrf-token")
            self.assertEqual(update_reqs[0]["path"], "/product.v1.ConversationService/UpdateConversation")

            # 2. Manual rename in UI (without dot) -> preserved as locked intent
            mock_ls.conversations[conv_id]["annotations"]["title"] = "Custom UI Name"
            out2 = run_hook(
                {
                    "hookEventName": "PreInvocation",
                    "conversationId": conv_id,
                    "artifactDirectoryPath": str(artifact_dir),
                    "invocationNum": 0,
                    "lastUserInput": "Something else completely",
                    "cwd": f"{home}/Code/chores",
                    "workspacePaths": [f"{home}/Code/chores"],
                }
            )
            self.assertEqual(out2, {})
            self.assertEqual(
                mock_ls.conversations[conv_id]["annotations"]["title"],
                "🔵 chores · Custom UI Name",
            )

            # 3. PostToolUse build failure
            out3 = run_hook(
                {
                    "hookEventName": "PostToolUse",
                    "conversationId": conv_id,
                    "artifactDirectoryPath": str(artifact_dir),
                    "toolCall": {"name": "run_command", "args": {"CommandLine": "npm run build"}},
                    "error": "exit status 1",
                    "cwd": f"{home}/Code/chores",
                    "workspacePaths": [f"{home}/Code/chores"],
                }
            )
            self.assertEqual(out3, {})
            self.assertEqual(
                mock_ls.conversations[conv_id]["annotations"]["title"],
                "🔴 chores [build fail] · Custom UI Name",
            )

            # 4. Stop returns {"decision": "allow"}
            out4 = run_hook(
                {
                    "hookEventName": "Stop",
                    "conversationId": conv_id,
                    "artifactDirectoryPath": str(artifact_dir),
                    "terminationReason": "NO_TOOL_CALL",
                }
            )
            self.assertEqual(out4, {"decision": "allow"})

    def test_backfill_replay_transcript(self) -> None:
        cfg = copy.deepcopy(sn.DEFAULT_CONFIG)
        home = str(pathlib.Path.home())
        with tempfile.TemporaryDirectory() as tmp:
            tpath = pathlib.Path(tmp) / "transcript.jsonl"
            rows = [
                {
                    "step_index": 0,
                    "type": "USER_INPUT",
                    "content": "<USER_REQUEST>Clone chores repo</USER_REQUEST>",
                },
                {
                    "step_index": 1,
                    "type": "PLANNER_RESPONSE",
                    "tool_calls": [
                        {
                            "name": "run_command",
                            "args": {"CommandLine": f'"cd {home}/Code/chores && npm test"'},
                        }
                    ],
                },
                {
                    "step_index": 2,
                    "type": "GENERIC",
                    "exit_code": 1,
                    "content": "Command exited with code 1",
                },
                {
                    "step_index": 3,
                    "type": "USER_INPUT",
                    "content": "<USER_REQUEST>Fix failing recurring task test</USER_REQUEST>",
                },
                {
                    "step_index": 4,
                    "type": "PLANNER_RESPONSE",
                    "tool_calls": [
                        {
                            "name": "edit_file",
                            "args": {"Path": f"{home}/Code/chores/src/tasks.test.ts"},
                        }
                    ],
                },
                {
                    "step_index": 5,
                    "type": "PLANNER_RESPONSE",
                    "tool_calls": [
                        {
                            "name": "run_command",
                            "args": {"CommandLine": "npm test"},
                        }
                    ],
                },
                {
                    "step_index": 6,
                    "type": "GENERIC",
                    "exit_code": 0,
                    "content": "Command exited with code 0",
                },
            ]
            tpath.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

            replayed = sn.replay_transcript(tpath, "backfill-1", cfg)
            title = sn.format_title(replayed, cfg)
            self.assertEqual(title, "🟢 chores · Fix failing recurring task test")


if __name__ == "__main__":
    unittest.main()
