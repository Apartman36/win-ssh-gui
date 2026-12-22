"""Unit tests for cli/win-ssh-gui (v1.4.0 security, concurrency & accuracy hardening)."""
import base64
import importlib.machinery
import importlib.util
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
CLI_PATH = REPO_ROOT / "cli" / "win-ssh-gui"


def load_cli_module():
    loader = importlib.machinery.SourceFileLoader("win_ssh_gui_cli_test", str(CLI_PATH))
    spec = importlib.util.spec_from_loader("win_ssh_gui_cli_test", loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestCliGuardrails(unittest.TestCase):
    def setUp(self):
        self.cli = load_cli_module()

    def test_version_is_1_4_0(self):
        self.assertEqual(self.cli.VERSION, "1.4.0")
        p = subprocess.run(
            [sys.executable, str(CLI_PATH), "--version"],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("1.4.0", p.stdout)

    def _run_cli_with_mock(self, argv, mock_return=None):
        sent = []
        if mock_return is None:
            mock_return = {
                "ok": True,
                "action": "mock",
                "session_id": 1,
                "is_active_console": True,
                "layout_hash": "a1b2c3d4e5f6",
            }

        def fake_send(cfg, payload, retry_autostart=True, timeout=20):
            sent.append(dict(payload))
            if callable(mock_return):
                return mock_return(payload)
            return dict(mock_return)

        buf = io.StringIO()
        with mock.patch.object(self.cli, "send_request", side_effect=fake_send):
            with redirect_stdout(buf):
                rc = self.cli.main(["--config", "/nonexistent/config.json", "--host", "user@127.0.0.1"] + argv)
        return rc, sent, json.loads(buf.getvalue())

    def test_all_mutating_subcommands_forward_guard_flags(self):
        cases = [
            ("click", ["click", "100", "200"], "click"),
            ("click-uia", ["click-uia", "Save", "--role", "Button"], "click_uia"),
            ("drag", ["drag", "10", "20", "300", "400"], "drag"),
            ("scroll", ["scroll", "500", "500", "-120"], "scroll"),
            ("type", ["type", "Hello world"], "type"),
            ("key", ["key", "Ctrl+S"], "key"),
            ("batch", ["batch", '[{"action":"key","combo":"Enter"}]'], "batch"),
        ]
        for label, base_argv, expected_action in cases:
            with self.subTest(cmd=label):
                rc, sent, out = self._run_cli_with_mock(
                    base_argv + ["--expect-layout", "a1b2c3d4e5f6", "--require-active-console"]
                )
                self.assertEqual(rc, 0)
                self.assertTrue(out["ok"])
                self.assertEqual(len(sent), 1)
                self.assertEqual(sent[0]["action"], expected_action)
                self.assertEqual(sent[0]["expected_layout_hash"], "a1b2c3d4e5f6")
                self.assertIs(sent[0]["require_active_console"], True)

    def test_guard_flags_omitted_by_default_for_backward_compat(self):
        cases = [
            ["click", "100", "200"],
            ["click-uia", "Save"],
            ["drag", "10", "20", "300", "400"],
            ["scroll", "500", "500", "-120"],
            ["type", "hello"],
            ["key", "Enter"],
            ["batch", '[{"action":"sleep","ms":10}]'],
        ]
        for argv in cases:
            with self.subTest(cmd=argv[0]):
                rc, sent, _ = self._run_cli_with_mock(argv)
                self.assertEqual(rc, 0)
                self.assertEqual(len(sent), 1)
                self.assertNotIn("expected_layout_hash", sent[0])
                self.assertNotIn("require_active_console", sent[0])

    def test_stale_layout_error_propagation(self):
        stale_resp = {
            "ok": False,
            "action": "click",
            "locked": False,
            "error_code": "stale_layout",
            "error": "Desktop layout changed since screenshot",
            "expected_layout_hash": "111111111111",
            "layout_hash": "222222222222",
            "session_id": 1,
            "is_active_console": True,
        }
        rc, sent, out = self._run_cli_with_mock(
            ["click", "42", "84", "--expect-layout", "111111111111"],
            mock_return=stale_resp,
        )
        self.assertEqual(rc, 1)
        self.assertFalse(out["ok"])
        self.assertEqual(out["error_code"], "stale_layout")
        self.assertEqual(out["expected_layout_hash"], "111111111111")
        self.assertEqual(out["layout_hash"], "222222222222")
        self.assertEqual(out["session_id"], 1)
        self.assertIs(out["is_active_console"], True)
        self.assertEqual(sent[0]["expected_layout_hash"], "111111111111")

    def test_inactive_session_error_propagation(self):
        inactive_resp = {
            "ok": False,
            "action": "type",
            "locked": False,
            "error_code": "inactive_session",
            "error": "Agent session is not the active console",
            "session_id": 2,
            "is_active_console": False,
        }
        rc, sent, out = self._run_cli_with_mock(
            ["type", "secret", "--require-active-console"],
            mock_return=inactive_resp,
        )
        self.assertEqual(rc, 1)
        self.assertFalse(out["ok"])
        self.assertEqual(out["error_code"], "inactive_session")
        self.assertEqual(out["session_id"], 2)
        self.assertIs(out["is_active_console"], False)
        self.assertIs(sent[0]["require_active_console"], True)

    def test_click_uia_legacy_fallback_preserves_guard_fields(self):
        def legacy_agent(payload):
            if payload["action"] == "click_uia":
                return {"ok": False, "error": "Unknown action: click_uia"}
            if payload["action"] == "uia":
                return {
                    "ok": True,
                    "elements": [
                        {"role": "Button", "name": "Save", "id": "btnSave", "center": [310, 420]}
                    ],
                }
            if payload["action"] == "click":
                return {"ok": True, "action": "click", "session_id": 1, "is_active_console": True}
            raise AssertionError(f"Unexpected action: {payload}")

        rc, sent, out = self._run_cli_with_mock(
            ["click-uia", "Save", "--role", "Button", "--expect-layout", "abcdef012345", "--require-active-console"],
            mock_return=legacy_agent,
        )
        self.assertEqual(rc, 0)
        self.assertTrue(out["ok"])
        self.assertEqual([p["action"] for p in sent], ["click_uia", "uia", "click"])
        self.assertEqual(sent[2]["x"], 310)
        self.assertEqual(sent[2]["y"], 420)
        self.assertEqual(sent[2]["expected_layout_hash"], "abcdef012345")
        self.assertIs(sent[2]["require_active_console"], True)

    def test_shot_preserves_session_layout_and_scaling_metadata(self):
        fake_jpg = base64.b64encode(b"\xff\xd8\xff\xd9").decode("ascii")
        shot_resp = {
            "ok": True,
            "action": "shot",
            "locked": False,
            "session_id": 1,
            "is_active_console": True,
            "layout_hash": "deadbeef1234",
            "image": {
                "format": "jpeg",
                "bytes": 4,
                "x": -1920,
                "y": 100,
                "width": 1280,
                "height": 800,
                "orig_width": 2560,
                "orig_height": 1600,
                "scale_x": 2.0,
                "scale_y": 2.0,
                "data_b64": fake_jpg,
            },
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            out_file = Path(tmpdir) / "shot.jpg"
            rc, _, out = self._run_cli_with_mock(["shot", "-o", str(out_file)], mock_return=shot_resp)
            self.assertEqual(rc, 0)
            self.assertTrue(out_file.is_file())
            self.assertEqual(out["layout_hash"], "deadbeef1234")
            self.assertEqual(out["session_id"], 1)
            self.assertIs(out["is_active_console"], True)
            self.assertEqual(out["local_shot"], str(out_file))
            self.assertEqual(out["shot_rect"], [-1920, 100, 1280, 800])
            self.assertEqual(out["orig_width"], 2560)
            self.assertEqual(out["orig_height"], 1600)
            self.assertEqual(out["scale_x"], 2.0)
            self.assertEqual(out["scale_y"], 2.0)

    def test_batch_shot_forwards_want_shot_and_saves_image(self):
        fake_png = base64.b64encode(b"\x89PNG\r\n\x1a\n").decode("ascii")
        batch_resp = {
            "ok": True,
            "action": "batch",
            "steps_done": 1,
            "completed_steps": 1,
            "session_id": 1,
            "is_active_console": True,
            "layout_hash": "123456abcdef",
            "image": {
                "format": "png",
                "bytes": 8,
                "x": 0,
                "y": 0,
                "width": 1280,
                "height": 720,
                "orig_width": 1920,
                "orig_height": 1080,
                "scale_x": 1.5,
                "scale_y": 1.5,
                "data_b64": fake_png,
            },
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            out_file = Path(tmpdir) / "batch.png"
            rc, sent, out = self._run_cli_with_mock(
                [
                    "batch",
                    '[{"action":"sleep","ms":10}]',
                    "--shot",
                    str(out_file),
                    "--png",
                    "--quality",
                    "90",
                    "--max-width",
                    "1280",
                ],
                mock_return=batch_resp,
            )
            self.assertEqual(rc, 0)
            self.assertTrue(out_file.is_file())
            self.assertEqual(sent[0]["action"], "batch")
            self.assertIs(sent[0]["want_shot"], True)
            self.assertEqual(sent[0]["format"], "png")
            self.assertEqual(sent[0]["quality"], 90)
            self.assertEqual(sent[0]["max_width"], 1280)
            self.assertEqual(out["local_shot"], str(out_file))
            self.assertEqual(out["orig_width"], 1920)
            self.assertEqual(out["orig_height"], 1080)
            self.assertEqual(out["scale_x"], 1.5)
            self.assertEqual(out["scale_y"], 1.5)

    def test_batch_without_shot_omits_want_shot(self):
        rc, sent, _ = self._run_cli_with_mock(["batch", '[{"action":"sleep","ms":10}]'])
        self.assertEqual(rc, 0)
        self.assertNotIn("want_shot", sent[0])

    def test_start_remote_listener_raises_on_nonzero_exit(self):
        cfg = self.cli.load_default_config("/nonexistent/config.json")
        failed = subprocess.CompletedProcess(
            args=["ssh"],
            returncode=1,
            stdout=b"",
            stderr=b"ERROR: The system cannot find the file specified.",
        )
        with mock.patch.object(self.cli.subprocess, "run", return_value=failed):
            with self.assertRaises(RuntimeError) as ctx:
                self.cli.start_remote_listener(cfg)
        self.assertIn("WinSshGui", str(ctx.exception))
        self.assertIn("cannot find the file", str(ctx.exception))

        # send_request should surface the start_remote_listener error cleanly
        conn_refused = subprocess.CompletedProcess(
            args=["ssh"],
            returncode=255,
            stdout=b"",
            stderr=b"channel 0: open failed: connect failed: Connection refused",
        )
        with mock.patch.object(self.cli, "fetch_token", return_value="a" * 48):
            with mock.patch.object(self.cli.subprocess, "run", side_effect=[conn_refused, failed]):
                resp = self.cli.send_request(cfg, {"action": "ping"}, retry_autostart=True)
        self.assertFalse(resp["ok"])
        self.assertIn("Failed to start remote listener task", resp["error"])

    def test_cmd_init_interactive_principal_and_stale_token_deletion(self):
        cfg = self.cli.load_default_config("/nonexistent/config.json")
        captured_ps = []

        def fake_run(cmd, *args, **kwargs):
            for arg in cmd:
                if isinstance(arg, str) and "-EncodedCommand " in arg:
                    enc_b64 = arg.split("-EncodedCommand ", 1)[1].strip()
                    captured_ps.append(base64.b64decode(enc_b64).decode("utf-16le"))
            return subprocess.CompletedProcess(args=cmd, returncode=0, stdout=b"INIT_OK SIZE=35000\n", stderr=b"")

        buf = io.StringIO()
        with mock.patch.object(self.cli.subprocess, "run", side_effect=fake_run):
            with mock.patch.object(self.cli, "fetch_token", return_value="b" * 48):
                with mock.patch.object(self.cli, "send_request", return_value={"ok": True, "version": "1.4.0"}):
                    with redirect_stdout(buf):
                        rc = self.cli.cmd_init(cfg, "")
        self.assertEqual(rc, 0)
        self.assertEqual(len(captured_ps), 2)
        install_ps = captured_ps[1]
        self.assertIn(
            "New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited",
            install_ps,
        )
        self.assertIn("-Principal $prn", install_ps)
        rm_tok_pos = install_ps.find("Remove-Item $tok -Force")
        start_task_pos = install_ps.find("Start-ScheduledTask")
        self.assertGreater(rm_tok_pos, 0)
        self.assertGreater(start_task_pos, rm_tok_pos)

    def test_control_socket_path_verifies_permissions_and_falls_back_on_symlink(self):
        if os.name == "nt":
            self.skipTest("POSIX socket dir test")
        with tempfile.TemporaryDirectory() as tmpdir:
            uid = os.getuid()
            # 1. Normal fallback when XDG_RUNTIME_DIR is unset
            with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": ""}, clear=False):
                with mock.patch.object(self.cli.tempfile, "gettempdir", return_value=tmpdir):
                    self.cli._FALLBACK_SOCK_DIR = None
                    sock_path = self.cli.control_socket_path()
            sock_dir = Path(sock_path).parent
            self.assertEqual(sock_dir, Path(tmpdir) / f"wsg-{uid}")
            st = os.lstat(sock_dir)
            self.assertEqual(st.st_uid, uid)
            self.assertEqual(stat.S_IMODE(st.st_mode), 0o700)

            # 2. Unsafe symlink at wsg-<uid> triggers secure mkdtemp fallback
            target_dir = Path(tmpdir) / "other"
            target_dir.mkdir()
            sock_dir.rmdir()
            os.symlink(target_dir, sock_dir)
            with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": ""}, clear=False):
                with mock.patch.object(self.cli.tempfile, "gettempdir", return_value=tmpdir):
                    self.cli._FALLBACK_SOCK_DIR = None
                    safe_path = self.cli.control_socket_path()
            safe_dir = Path(safe_path).parent
            try:
                self.assertNotEqual(safe_dir, sock_dir)
                st_safe = os.lstat(safe_dir)
                self.assertTrue(stat.S_ISDIR(st_safe.st_mode))
                self.assertFalse(stat.S_ISLNK(st_safe.st_mode))
                self.assertEqual(st_safe.st_uid, uid)
                self.assertEqual(stat.S_IMODE(st_safe.st_mode), 0o700)
            finally:
                if safe_dir.exists():
                    safe_dir.rmdir()

    def test_click_uia_legacy_fallback_ranks_matches(self):
        def legacy_agent(payload):
            if payload["action"] == "click_uia":
                return {"ok": False, "error": "Unknown action: click_uia"}
            if payload["action"] == "uia":
                return {
                    "ok": True,
                    "elements": [
                        {"role": "Text", "name": "Save changes before closing", "id": "", "center": [10, 10]},
                        {"role": "Button", "name": "Save As", "id": "btnSaveAs", "center": [20, 20]},
                        {"role": "Text", "name": "Save", "id": "lblSave", "center": [30, 30]},
                        {"role": "Button", "name": "Save", "id": "btnSave", "center": [40, 40]},
                    ],
                }
            if payload["action"] == "click":
                return {"ok": True, "action": "click"}
            raise AssertionError(f"Unexpected action: {payload}")

        rc, sent, out = self._run_cli_with_mock(["click-uia", "Save"], mock_return=legacy_agent)
        self.assertEqual(rc, 0)
        self.assertTrue(out["ok"])
        self.assertEqual(sent[2]["x"], 40)
        self.assertEqual(sent[2]["y"], 40)
        self.assertEqual(out["matched"]["role"], "Button")
        self.assertEqual(out["matched"]["name"], "Save")

    def test_security_validation_rejects_unsafe_args(self):
        p = subprocess.run(
            [sys.executable, str(CLI_PATH), "--host=-oProxyCommand=id", "ping"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(p.returncode, 2)
        self.assertFalse(json.loads(p.stdout)["ok"])

        p2 = subprocess.run(
            [sys.executable, str(CLI_PATH), "--task-name", "bad;calc", "ping"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(p2.returncode, 2)
        self.assertFalse(json.loads(p2.stdout)["ok"])


if __name__ == "__main__":
    unittest.main()
