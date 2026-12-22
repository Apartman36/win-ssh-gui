"""Unit tests for cli/win-ssh-gui (v1.3.0 fail-closed session & layout guardrails)."""
import base64
import importlib.machinery
import importlib.util
import io
import json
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

    def test_version_is_1_3_0(self):
        self.assertEqual(self.cli.VERSION, "1.3.0")
        p = subprocess.run(
            [sys.executable, str(CLI_PATH), "--version"],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("1.3.0", p.stdout)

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

    def test_shot_preserves_session_and_layout_metadata(self):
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
                "x": 0,
                "y": 0,
                "width": 1280,
                "height": 800,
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
