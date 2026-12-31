#!/usr/bin/env python3
"""Unit and integration tests for side_shell.py (never spawns real GUI windows)."""

from __future__ import annotations

import copy
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPT_DIR))

import side_shell as ss  # noqa: E402


class TestDockedGeometry(unittest.TestCase):
    def test_hidpi_primary_monitor_right_docked(self) -> None:
        cfg = copy.deepcopy(ss.DEFAULT_CONFIG)
        monitors = [
            {
                "name": "DP-1",
                "width": 3840,
                "height": 2160,
                "x": 0,
                "y": 0,
                "scale": 2,
                "reserved": [0, 26, 0, 0],
                "transform": 0,
                "focused": True,
            }
        ]
        geom = ss.compute_docked_geometry(monitors, cfg)
        # Logical: 1920x1080, usable: 1920x1054
        # win_w: int(1920 * 0.38) = 729; win_h: int(1054 * 0.90) = 948
        # x: 0 + 1920 - 729 - 16 = 1175; y: 26 + (1054 - 948) // 2 = 79
        self.assertEqual(geom["monitor"], "DP-1")
        self.assertEqual(geom["width"], 729)
        self.assertEqual(geom["height"], 948)
        self.assertEqual(geom["x"], 1175)
        self.assertEqual(geom["y"], 79)

    def test_secondary_fractional_monitor_is_monitor_relative(self) -> None:
        cfg = copy.deepcopy(ss.DEFAULT_CONFIG)
        monitors = [
            {
                "name": "DP-1",
                "width": 3840,
                "height": 2160,
                "x": 0,
                "y": 0,
                "scale": 2,
                "reserved": [0, 26, 0, 0],
                "focused": False,
            },
            {
                "name": "DP-2",
                "width": 2560,
                "height": 1440,
                "x": 1920,
                "y": 0,
                "scale": 1.6,
                "reserved": [0, 26, 0, 0],
                "focused": True,
            },
        ]
        geom = ss.compute_docked_geometry(monitors, cfg)
        # Logical: 1600x900, usable: 1600x874
        # win_w: int(1600 * 0.38) = 608; win_h: int(874 * 0.90) = 786
        # Must NOT add monitor x=1920 -> 0 + 1600 - 608 - 16 = 976
        self.assertEqual(geom["monitor"], "DP-2")
        self.assertEqual(geom["width"], 608)
        self.assertEqual(geom["height"], 786)
        self.assertEqual(geom["x"], 976)
        self.assertLess(geom["x"], 1600)

    def test_rotated_monitor_swaps_dimensions(self) -> None:
        cfg = copy.deepcopy(ss.DEFAULT_CONFIG)
        monitors = [
            {
                "name": "DP-3",
                "width": 1920,
                "height": 1080,
                "x": 0,
                "y": 0,
                "scale": 1,
                "reserved": [0, 0, 0, 0],
                "transform": 1,
                "focused": True,
            }
        ]
        geom = ss.compute_docked_geometry(monitors, cfg)
        # Swapped logical: 1080x1920
        self.assertEqual(geom["width"], 520)  # min_width clamp (int(1080*0.38)=410)
        self.assertEqual(geom["height"], int(1920 * 0.90))
        self.assertEqual(geom["x"], 1080 - 520 - 16)

    def test_left_edge_docking(self) -> None:
        cfg = copy.deepcopy(ss.DEFAULT_CONFIG)
        cfg["side"] = "left"
        monitors = [
            {
                "name": "DP-1",
                "width": 1920,
                "height": 1080,
                "scale": 1,
                "reserved": [10, 20, 0, 0],
                "focused": True,
            }
        ]
        geom = ss.compute_docked_geometry(monitors, cfg)
        self.assertEqual(geom["x"], 10 + 16)


class TestDirectoryResolution(unittest.TestCase):
    def test_priority_chain(self) -> None:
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

            cfg = copy.deepcopy(ss.DEFAULT_CONFIG)
            cfg["container_dirs"] = [str(base)]

            with mock.patch.object(ss, "get_brain_dir", return_value=brain_dir), mock.patch.object(
                ss, "get_cache_dir", return_value=cache_dir
            ), mock.patch.object(ss, "is_ignored_path", return_value=False):
                # 1. Explicit file resolves to parent dir
                d, src, name = ss.resolve_target_dir(explicit_dir=str(dummy_file), conv_id=conv_id, config=cfg)
                self.assertEqual((d, src, name), (str(proj_explicit), "explicit", "explicit-proj"))

                # 2. session-namer wins (skipping container dir even with score 99)
                d, src, name = ss.resolve_target_dir(conv_id=conv_id, cwd=str(nested_git), config=cfg)
                self.assertEqual((d, src, name), (str(proj_sn), "session-namer", "sn-proj"))

                # 3. Tracker wins when session-namer state missing
                sn_file.unlink()
                d, src, name = ss.resolve_target_dir(conv_id=conv_id, cwd=str(nested_git), config=cfg)
                self.assertEqual((d, src, name), (str(proj_tr), "side-shell-tracker", "tr-proj"))

                # 4. Hotkey mode (no conv_id) reads active_project.json
                d, src, name = ss.resolve_target_dir(conv_id="", cwd=str(nested_git), config=cfg)
                self.assertEqual((d, src, name), (str(proj_active), "active-project", "active-proj"))

                # 5. Git root walk-up when no tracker/state matches
                active_file.unlink()
                d, src, name = ss.resolve_target_dir(conv_id="", cwd=str(nested_git), config=cfg)
                self.assertEqual((d, src, name), (str(proj_git), "git-root", "git-proj"))


class TestHookTrackerCLI(unittest.TestCase):
    def test_hook_updates_cache_and_outputs_empty_json(self) -> None:
        # Use a temp dir outside /tmp because /tmp is intentionally ignored by is_ignored_path().
        with tempfile.TemporaryDirectory(dir=str(SCRIPT_DIR.parent)) as tmp:
            base = pathlib.Path(tmp)
            proj = base / "demo-app"
            proj.mkdir()
            (proj / ".git").mkdir()
            fake_home = base / "home"
            fake_home.mkdir()

            env = os.environ.copy()
            env["HOME"] = str(fake_home)
            script = str(SCRIPT_DIR / "side_shell.py")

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
            by_conv = json.loads((cache / "by_conv" / "conv-hook-1.json").read_text(encoding="utf-8"))
            self.assertEqual(active["dir"], str(proj))
            self.assertEqual(by_conv["dir"], str(proj))
            self.assertEqual(by_conv["project_name"], "demo-app")


class TestHyprlandActions(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = copy.deepcopy(ss.DEFAULT_CONFIG)
        self.cfg["terminal"] = "ghostty"
        self.monitors = [
            {
                "name": "DP-1",
                "width": 3840,
                "height": 2160,
                "x": 0,
                "y": 0,
                "scale": 2,
                "reserved": [0, 26, 0, 0],
                "focused": True,
            }
        ]

    def _make_hypr_mock(self, clients: list[dict], ws_id: int = 1, ws_name: str = "1"):
        calls: list[list[str]] = []

        def fake_hyprctl(args: list[str], timeout: float = 3.0):
            calls.append(list(args))
            if args == ["monitors", "-j"]:
                return 0, json.dumps(self.monitors), ""
            if args == ["clients", "-j"]:
                return 0, json.dumps(clients), ""
            if args == ["activeworkspace", "-j"]:
                return 0, json.dumps({"id": ws_id, "name": ws_name}), ""
            return 0, "ok", ""

        return fake_hyprctl, calls

    def test_open_spawns_right_docked_ghostty(self) -> None:
        fake, calls = self._make_hypr_mock([])
        with mock.patch.object(ss, "run_hyprctl", side_effect=fake):
            res = ss.open_shell("/home/u/Code/chores", "chores", self.cfg)
        self.assertEqual(res["action"], "spawned")
        self.assertEqual(res["backend"], "hyprland")
        eval_calls = [c for c in calls if c[0] == "eval"]
        self.assertEqual(len(eval_calls), 1)
        lua_code = eval_calls[0][1]
        self.assertIn("hl.window_rule", lua_code)
        self.assertIn('name = "agy-side-shell"', lua_code)
        self.assertIn("float = true", lua_code)
        self.assertIn("size = { 729, 948 }", lua_code)
        self.assertIn("move = { 1175, 79 }", lua_code)
        self.assertIn("hl.dsp.exec_cmd", lua_code)
        self.assertIn("ghostty", lua_code)
        self.assertIn("--gtk-single-instance=false", lua_code)
        self.assertIn("--class=com.agy.side-shell", lua_code)
        self.assertIn("--working-directory=/home/u/Code/chores", lua_code)
        self.assertNotIn("\\u00b7", lua_code)
        self.assertIn("Shell · chores", lua_code)

    def test_open_replace_closes_existing_then_spawns(self) -> None:
        clients = [
            {
                "address": "0xabc",
                "class": "com.agy.side-shell",
                "title": "Shell · old",
                "workspace": {"id": 1, "name": "1"},
            }
        ]
        fake, calls = self._make_hypr_mock(clients)
        with mock.patch.object(ss, "run_hyprctl", side_effect=fake):
            res = ss.open_shell("/home/u/Code/new", "new", self.cfg, replace=True)
        self.assertEqual(res["action"], "spawned")
        self.assertIn(["dispatch", 'hl.dsp.window.close({ window = "address:0xabc" })'], calls)
        self.assertTrue(any(c[0] == "eval" for c in calls))

    def test_toggle_spawn_hide_restore(self) -> None:
        # 1. Spawn when none exists
        fake1, calls1 = self._make_hypr_mock([])
        with mock.patch.object(ss, "run_hyprctl", side_effect=fake1):
            r1 = ss.toggle_shell("/home/u/Code/chores", "chores", self.cfg)
        self.assertEqual(r1["action"], "spawned")
        self.assertTrue(any(c[0] == "eval" for c in calls1))

        # 2. Hide when visible on active workspace
        visible_clients = [
            {
                "address": "0x123",
                "class": "com.agy.side-shell",
                "title": "Shell · chores",
                "workspace": {"id": 1, "name": "1"},
            }
        ]
        fake2, calls2 = self._make_hypr_mock(visible_clients, ws_id=1, ws_name="1")
        with mock.patch.object(ss, "run_hyprctl", side_effect=fake2):
            r2 = ss.toggle_shell("/home/u/Code/chores", "chores", self.cfg)
        self.assertEqual(r2["action"], "hidden")
        self.assertIn(
            [
                "dispatch",
                'hl.dsp.window.move({ workspace = "special:agy-side-shell", follow = false, window = "address:0x123" })',
            ],
            calls2,
        )

        # 3. Restore when hidden in special workspace
        hidden_clients = [
            {
                "address": "0x123",
                "class": "com.agy.side-shell",
                "title": "Shell · chores",
                "workspace": {"id": -99, "name": "special:agy-side-shell"},
            }
        ]
        fake3, calls3 = self._make_hypr_mock(hidden_clients, ws_id=2, ws_name="2")
        with mock.patch.object(ss, "run_hyprctl", side_effect=fake3):
            r3 = ss.toggle_shell("/home/u/Code/chores", "chores", self.cfg)
        self.assertEqual(r3["action"], "restored")
        eval3 = [c[1] for c in calls3 if c[0] == "eval"]
        self.assertEqual(len(eval3), 1)
        self.assertIn(
            'hl.dispatch(hl.dsp.window.move({ workspace = "2", follow = true, window = "address:0x123" }))',
            eval3[0],
        )
        self.assertIn('hl.dispatch(hl.dsp.focus({ window = "address:0x123" }))', eval3[0])
        self.assertIn(
            'hl.dispatch(hl.dsp.window.alter_zorder({ mode = "top", window = "address:0x123" }))',
            eval3[0],
        )

    def test_close_all_matching(self) -> None:
        clients = [
            {"address": "0x1", "class": "com.agy.side-shell", "title": "Shell · a"},
            {"address": "0x2", "class": "com.mitchellh.ghostty", "title": "Main"},
            {"address": "0x3", "class": "com.agy.side-shell", "title": "Shell · b"},
        ]
        fake, calls = self._make_hypr_mock(clients)
        with mock.patch.object(ss, "run_hyprctl", side_effect=fake):
            res = ss.close_shell(self.cfg)
        self.assertEqual(res["count"], 2)
        self.assertIn(["dispatch", 'hl.dsp.window.close({ window = "address:0x1" })'], calls)
        self.assertIn(["dispatch", 'hl.dsp.window.close({ window = "address:0x3" })'], calls)
        self.assertNotIn(["dispatch", 'hl.dsp.window.close({ window = "address:0x2" })'], calls)


class TestConfigCLI(unittest.TestCase):
    def test_config_set_and_show(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = os.environ.copy()
            env["PLUGIN_DATA"] = tmp
            script = str(SCRIPT_DIR / "side_shell.py")

            p1 = subprocess.run(
                [sys.executable, script, "config", "--set", "side=left", "--set", "width_pct=0.42"],
                text=True,
                capture_output=True,
                env=env,
                check=True,
            )
            data1 = json.loads(p1.stdout)
            self.assertEqual(data1["config"]["side"], "left")
            self.assertAlmostEqual(data1["config"]["width_pct"], 0.42)

            p2 = subprocess.run(
                [sys.executable, script, "config", "--show"],
                text=True,
                capture_output=True,
                env=env,
                check=True,
            )
            data2 = json.loads(p2.stdout)
            self.assertEqual(data2["config"]["side"], "left")


class TestSlashCommandIntercept(unittest.TestCase):
    def test_parse_shell_slash_command(self) -> None:
        self.assertEqual(ss.parse_shell_slash_command("/shell"), [])
        self.assertEqual(ss.parse_shell_slash_command("/side-shell:shell"), [])
        self.assertEqual(ss.parse_shell_slash_command("/shell toggle"), ["toggle"])
        self.assertEqual(ss.parse_shell_slash_command("/shell close"), ["close"])
        self.assertEqual(ss.parse_shell_slash_command("/shell /some/dir"), ["/some/dir"])
        self.assertEqual(
            ss.parse_shell_slash_command("/shell -- git status"),
            ["--", "git", "status"],
        )
        self.assertEqual(
            ss.parse_shell_slash_command("<USER_REQUEST>\n/shell toggle\n</USER_REQUEST>"),
            ["toggle"],
        )
        self.assertIsNone(ss.parse_shell_slash_command("can you run /shell later?"))
        self.assertIsNone(ss.parse_shell_slash_command("/shell\nsecond line"))
        self.assertIsNone(ss.parse_shell_slash_command("/other-command"))

    def test_preinvocation_terminates_without_llm(self) -> None:
        cfg = copy.deepcopy(ss.DEFAULT_CONFIG)
        cfg["terminal"] = "ghostty"
        monitors = [
            {
                "name": "DP-1",
                "width": 3840,
                "height": 2160,
                "scale": 2,
                "reserved": [0, 26, 0, 0],
                "focused": True,
            }
        ]
        calls: list[list[str]] = []

        def fake_hyprctl(args: list[str], timeout: float = 3.0):
            calls.append(list(args))
            if args == ["monitors", "-j"]:
                return 0, json.dumps(monitors), ""
            if args == ["clients", "-j"]:
                return 0, "[]", ""
            if args == ["activeworkspace", "-j"]:
                return 0, json.dumps({"id": 1, "name": "1"}), ""
            return 0, "ok", ""

        with mock.patch.object(ss, "run_hyprctl", side_effect=fake_hyprctl), mock.patch.object(
            ss, "resolve_target_dir", return_value=("/home/u/Code/chores", "session-namer", "chores")
        ):
            out = ss.process_hook_event(
                {
                    "hookEventName": "PreInvocation",
                    "invocationNum": 0,
                    "conversationId": "c1",
                    "lastUserInput": "/shell",
                    "cwd": "/home/u/Code/chores",
                },
                config=cfg,
            )
        self.assertEqual(out.get("terminationBehavior"), "terminate")
        step = out["injectSteps"][0]["systemMessage"]
        self.assertIn("Opened side shell", step["systemMessage"])
        self.assertEqual(step["systemMessage"], step["metadata"]["user_markdown"])
        self.assertTrue(any(c[0] == "eval" for c in calls))

        # /shell configurre -> errorMessage with help hint
        err_out = ss.process_hook_event(
            {
                "hookEventName": "PreInvocation",
                "invocationNum": 0,
                "conversationId": "c1",
                "lastUserInput": "/shell configurre",
                "cwd": "/home/u/Code/chores",
            },
            config=cfg,
        )
        self.assertEqual(err_out.get("terminationBehavior"), "terminate")
        err_msg = err_out["injectSteps"][0]["errorMessage"]["userMessage"]
        self.assertIn("Try `/shell help`", err_msg)

        # /shell help -> usage text
        help_out = ss.process_hook_event(
            {
                "hookEventName": "PreInvocation",
                "invocationNum": 0,
                "conversationId": "c1",
                "lastUserInput": "/shell help",
                "cwd": "/home/u/Code/chores",
            },
            config=cfg,
        )
        self.assertEqual(help_out.get("terminationBehavior"), "terminate")
        self.assertIn("Usage: `/shell", help_out["injectSteps"][0]["systemMessage"]["systemMessage"])

        # /side-shell:shell toggle
        calls.clear()
        with mock.patch.object(ss, "run_hyprctl", side_effect=fake_hyprctl), mock.patch.object(
            ss, "resolve_target_dir", return_value=("/home/u/Code/chores", "session-namer", "chores")
        ):
            out2 = ss.process_hook_event(
                {
                    "hookEventName": "PreInvocation",
                    "invocationNum": 0,
                    "conversationId": "c1",
                    "lastUserInput": "/side-shell:shell toggle",
                    "cwd": "/home/u/Code/chores",
                },
                config=cfg,
            )
        self.assertEqual(out2.get("terminationBehavior"), "terminate")
        self.assertTrue(any(c[0] == "eval" for c in calls))

        # invocationNum == 1 must NOT re-trigger
        calls.clear()
        out3 = ss.process_hook_event(
            {
                "hookEventName": "PreInvocation",
                "invocationNum": 1,
                "conversationId": "c1",
                "lastUserInput": "/shell",
                "cwd": "/home/u/Code/chores",
            },
            config=cfg,
        )
        self.assertEqual(out3, {})
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
