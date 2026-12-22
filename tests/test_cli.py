"""Unit tests for cli/win-ssh-gui (v1.5.0 local mode, window/region shot, UIA budget & guardrails)."""
import base64
import importlib.machinery
import importlib.util
import io
import json
import os
import socket
import stat
import subprocess
import sys
import tempfile
import threading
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


class MockLocalListener:
    """Minimal loopback TCP NDJSON server mimicking win-ssh-gui.exe."""

    def __init__(self, expected_token: str, handler=None):
        self.expected_token = expected_token
        self.handler = handler
        self.received = []
        self._stop = threading.Event()
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self.port = self._sock.getsockname()[1]
        self._sock.listen(8)
        self._sock.settimeout(0.1)
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self._stop.set()
        try:
            self._sock.close()
        except OSError:
            pass
        self._thread.join(timeout=2.0)

    def _serve(self):
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                conn.settimeout(2.0)
                data = bytearray()
                while True:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    data.extend(chunk)
                    if b"\n" in chunk:
                        break
                line = data.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                req = json.loads(line)
                self.received.append(req)
                if req.get("token") != self.expected_token:
                    resp = {"ok": False, "error": "Unauthorized"}
                elif self.handler is not None:
                    resp = self.handler(req)
                else:
                    resp = {
                        "ok": True,
                        "action": req.get("action"),
                        "version": "1.5.0",
                        "port": self.port,
                        "pid": os.getpid(),
                        "ram_mb": 8.0,
                        "session_id": 1,
                        "is_active_console": True,
                        "layout_hash": "a1b2c3d4e5f6",
                    }
                if isinstance(resp, bytes):
                    conn.sendall(resp)
                else:
                    conn.sendall((json.dumps(resp) + "\n").encode("utf-8"))


class TestCliGuardrails(unittest.TestCase):
    def setUp(self):
        self.cli = load_cli_module()

    def test_version_is_1_5_0(self):
        self.assertEqual(self.cli.VERSION, "1.5.0")
        p = subprocess.run(
            [sys.executable, str(CLI_PATH), "--version"],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("1.5.0", p.stdout)

    def _run_cli_with_mock(self, argv, mock_return=None, extra_prefix=None):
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

        prefix = ["--config", "/nonexistent/config.json", "--host", "user@127.0.0.1"]
        if extra_prefix is not None:
            prefix = extra_prefix
        buf = io.StringIO()
        with mock.patch.object(self.cli, "send_request", side_effect=fake_send):
            with redirect_stdout(buf):
                rc = self.cli.main(prefix + argv)
        return rc, sent, json.loads(buf.getvalue())

    def test_all_mutating_subcommands_forward_guard_flags(self):
        cases = [
            ("focus", ["focus", "notepad"], "focus"),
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
            ["focus", "notepad"],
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

    def test_v15_new_action_flags_forwarded(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            out_file = Path(tmpdir) / "shot.jpg"
            rc, sent, _ = self._run_cli_with_mock(["shot", "-o", str(out_file), "--active-window", "--region", "10,20,640,480"])
            self.assertEqual(rc, 0)
            self.assertIs(sent[0]["active_window"], True)
            self.assertEqual(sent[0]["region"], [10, 20, 640, 480])

        rc, sent, _ = self._run_cli_with_mock(["uia", "--timeout-ms", "1500"])
        self.assertEqual(rc, 0)
        self.assertEqual(sent[0]["timeout_ms"], 1500)

        rc, sent, _ = self._run_cli_with_mock(["click-uia", "Save", "--timeout-ms", "1200"])
        self.assertEqual(rc, 0)
        self.assertEqual(sent[0]["timeout_ms"], 1200)

        rc, sent, _ = self._run_cli_with_mock(["type", "hello", "--clear", "--paste", "--press-enter"])
        self.assertEqual(rc, 0)
        self.assertIs(sent[0]["clear"], True)
        self.assertIs(sent[0]["paste"], True)
        self.assertIs(sent[0]["press_enter"], True)

        rc, sent, _ = self._run_cli_with_mock(["focus", "notepad", "--state", "maximize", "--rect", "0,0,1280,720"])
        self.assertEqual(rc, 0)
        self.assertEqual(sent[0]["state"], "maximize")
        self.assertEqual(sent[0]["rect"], [0, 0, 1280, 720])

        # Invalid region/rect rejected with rc=2
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc_bad = self.cli.main(["--config", "/nonexistent/config.json", "shot", "--region", "10,20,0,100"])
        self.assertEqual(rc_bad, 2)
        self.assertFalse(json.loads(buf.getvalue())["ok"])

    def test_local_mode_tcp_ping_and_flag_placement(self):
        tok = "a" * 48
        with tempfile.TemporaryDirectory() as tmpdir:
            tok_path = Path(tmpdir) / "win-ssh-gui.token"
            tok_path.write_text(tok + "\n", encoding="utf-8")
            with MockLocalListener(tok) as srv:
                # 1. --local before subcommand
                buf1 = io.StringIO()
                with mock.patch.object(self.cli.subprocess, "run", side_effect=AssertionError("ssh must not be called in --local mode")):
                    with redirect_stdout(buf1):
                        rc1 = self.cli.main([
                            "--config", "/nonexistent/config.json",
                            "--local", "--gui-port", str(srv.port), "--local-dir", tmpdir,
                            "ping",
                        ])
                self.assertEqual(rc1, 0)
                out1 = json.loads(buf1.getvalue())
                self.assertTrue(out1["ok"])
                self.assertEqual(out1["version"], "1.5.0")

                # 2. --local after subcommand
                buf2 = io.StringIO()
                with redirect_stdout(buf2):
                    rc2 = self.cli.main([
                        "--config", "/nonexistent/config.json",
                        "ping", "--local", "--gui-port", str(srv.port), "--token-file", str(tok_path),
                    ])
                self.assertEqual(rc2, 0)
                self.assertTrue(json.loads(buf2.getvalue())["ok"])
                self.assertEqual(len(srv.received), 2)
                self.assertEqual(srv.received[0]["token"], tok)

    def test_local_mode_unauthorized_symlink_not_initialized_and_oversized_response(self):
        tok = "b" * 48
        with tempfile.TemporaryDirectory() as tmpdir:
            tok_path = Path(tmpdir) / "win-ssh-gui.token"
            tok_path.write_text("c" * 48 + "\n", encoding="utf-8")
            # 1. Unauthorized token
            with MockLocalListener(tok) as srv:
                cfg = self.cli.load_default_config("/nonexistent/config.json", local=True, gui_port=srv.port, token_file=str(tok_path))
                resp = self.cli.send_request(cfg, {"action": "ping"})
                self.assertFalse(resp["ok"])
                self.assertEqual(resp["error"], "Unauthorized")

            # 2. Symlink token rejected
            if os.name != "nt":
                link_tok = Path(tmpdir) / "link.token"
                os.symlink(tok_path, link_tok)
                cfg_sym = self.cli.load_default_config("/nonexistent/config.json", local=True, gui_port=18799, token_file=str(link_tok))
                resp_sym = self.cli.send_request(cfg_sym, {"action": "ping"})
                self.assertFalse(resp_sym["ok"])
                self.assertIn("symlink", resp_sym["error"].lower())

            # 3. Missing token returns not_initialized
            cfg_missing = self.cli.load_default_config(
                "/nonexistent/config.json", local=True, gui_port=18799, local_dir=str(Path(tmpdir) / "empty")
            )
            with mock.patch.object(self.cli.Path, "home", return_value=Path(tmpdir) / "empty_home"):
                resp_missing = self.cli.send_request(cfg_missing, {"action": "ping"})
            self.assertFalse(resp_missing["ok"])
            self.assertEqual(resp_missing.get("error_code"), "not_initialized")

            # 4. Oversized TCP response capped cleanly
            tok_path.write_text(tok + "\n", encoding="utf-8")
            with MockLocalListener(tok, handler=lambda _req: b"X" * 512 + b"\n") as srv_big:
                cfg_big = self.cli.load_default_config("/nonexistent/config.json", local=True, gui_port=srv_big.port, token_file=str(tok_path))
                with mock.patch.object(self.cli, "MAX_RESP_BYTES", 128):
                    resp_big = self.cli.send_request(cfg_big, {"action": "ping"})
                self.assertFalse(resp_big["ok"])
                self.assertIn("exceeds", resp_big["error"].lower())

    def test_local_mode_env_var_skips_ssh_host_validation(self):
        with mock.patch.dict(os.environ, {"WIN_SSH_GUI_LOCAL": "1", "WIN_SSH_GUI_HOST": "-bad-host"}, clear=False):
            cfg = self.cli.load_default_config("/nonexistent/config.json")
        self.assertTrue(cfg["local"])

    def test_doctor_local_and_mcp_config_subcommands(self):
        tok = "d" * 48
        with tempfile.TemporaryDirectory() as tmpdir:
            tok_path = Path(tmpdir) / "win-ssh-gui.token"
            tok_path.write_text(tok + "\n", encoding="utf-8")
            with MockLocalListener(tok) as srv:
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = self.cli.main([
                        "--config", "/nonexistent/config.json",
                        "doctor", "--local", "--gui-port", str(srv.port), "--local-dir", tmpdir,
                    ])
                self.assertEqual(rc, 0)
                doc = json.loads(buf.getvalue())
                self.assertTrue(doc["ok"])
                self.assertEqual(doc["mode"], "local")
                self.assertTrue(doc["ping_ok"])
                self.assertTrue(doc["token_exists"])
                self.assertFalse(doc["token_is_symlink"])

        # mcp-config JSON + client-specific snippets
        for client in ("json", "antigravity", "cursor", "claude", "codex"):
            with self.subTest(client=client):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = self.cli.main(["--config", "/nonexistent/config.json", "mcp-config", "--local", "--client", client])
                self.assertEqual(rc, 0)
                text = buf.getvalue()
                self.assertIn("--local", text)
                if client in ("json", "antigravity", "cursor"):
                    parsed = json.loads(text)
                    self.assertIsInstance(parsed, dict)
                elif client == "claude":
                    self.assertIn("claude mcp add", text)
                elif client == "codex":
                    self.assertIn("[mcp_servers.win-ssh-gui]", text)

    def test_init_local_on_posix_fails_cleanly_and_mocked_windows_builds_directly(self):
        if os.name != "nt":
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = self.cli.main(["--config", "/nonexistent/config.json", "init", "--local"])
            self.assertEqual(rc, 1)
            out = json.loads(buf.getvalue())
            self.assertFalse(out["ok"])
            self.assertIn("Windows", out["error"])

        with tempfile.TemporaryDirectory() as tmpdir:
            fake_csc = Path(tmpdir) / "csc.exe"
            fake_wpf = Path(tmpdir) / "WPF"
            fake_csc.write_text("", encoding="utf-8")
            fake_wpf.mkdir()
            calls = []

            def fake_run(cmd, *args, **kwargs):
                calls.append(cmd)
                # Simulate csc.exe writing output exe
                for a in cmd:
                    if isinstance(a, str) and a.startswith("/out:"):
                        Path(a[5:]).write_bytes(b"MZ" + b"\x00" * 40000)
                return subprocess.CompletedProcess(args=cmd, returncode=0, stdout=b"", stderr=b"")

            cfg = self.cli.load_default_config("/nonexistent/config.json", local=True, gui_port=18801, local_dir=tmpdir)
            buf = io.StringIO()
            with mock.patch.object(self.cli, "_is_windows", return_value=True):
                with mock.patch.object(self.cli, "find_local_csc", return_value=(fake_csc, fake_wpf)):
                    with mock.patch.object(self.cli, "_try_shutdown_existing_local_listener"):
                        with mock.patch.object(self.cli.subprocess, "run", side_effect=fake_run):
                            with mock.patch.object(self.cli, "start_local_listener"):
                                with mock.patch.object(self.cli, "send_request_local", return_value={"ok": True, "version": "1.5.0"}):
                                    with redirect_stdout(buf):
                                        rc = self.cli.cmd_init_local(cfg, "", no_task=True)
            self.assertEqual(rc, 0)
            out = json.loads(buf.getvalue())
            self.assertTrue(out["ok"])
            self.assertEqual(out["mode"], "local")
            self.assertFalse(out["scheduled_task"])
            self.assertEqual(out["exe_bytes"], 40002)
            # First subprocess call must be csc.exe directly with /warn:4 (no ssh/scp)
            self.assertEqual(calls[0][0], str(fake_csc))
            self.assertIn("/warn:4", calls[0])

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
            self.assertEqual(out["shot_rect"], [-1920, 100, 1280, 800])
            self.assertEqual(out["orig_width"], 2560)
            self.assertEqual(out["scale_x"], 2.0)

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
                ["batch", '[{"action":"sleep","ms":10}]', "--shot", str(out_file), "--png", "--quality", "90", "--max-width", "1280"],
                mock_return=batch_resp,
            )
            self.assertEqual(rc, 0)
            self.assertTrue(out_file.is_file())
            self.assertIs(sent[0]["want_shot"], True)
            self.assertEqual(out["orig_width"], 1920)
            self.assertEqual(out["scale_x"], 1.5)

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
            return subprocess.CompletedProcess(args=cmd, returncode=0, stdout=b"INIT_OK SIZE=39000\n", stderr=b"")

        buf = io.StringIO()
        with mock.patch.object(self.cli.subprocess, "run", side_effect=fake_run):
            with mock.patch.object(self.cli, "fetch_token", return_value="b" * 48):
                with mock.patch.object(self.cli, "send_request", return_value={"ok": True, "version": "1.5.0"}):
                    with redirect_stdout(buf):
                        rc = self.cli.cmd_init(cfg, "")
        self.assertEqual(rc, 0)
        self.assertEqual(len(captured_ps), 2)
        install_ps = captured_ps[1]
        self.assertIn(
            "New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited",
            install_ps,
        )
        self.assertGreater(install_ps.find("Start-ScheduledTask"), install_ps.find("Remove-Item $tok -Force"))

    def test_control_socket_path_verifies_permissions_and_falls_back_on_symlink(self):
        if os.name == "nt":
            self.skipTest("POSIX socket dir test")
        with tempfile.TemporaryDirectory() as tmpdir:
            uid = os.getuid()
            with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": ""}, clear=False):
                with mock.patch.object(self.cli.tempfile, "gettempdir", return_value=tmpdir):
                    self.cli._FALLBACK_SOCK_DIR = None
                    sock_path = self.cli.control_socket_path()
            sock_dir = Path(sock_path).parent
            self.assertEqual(sock_dir, Path(tmpdir) / f"wsg-{uid}")
            st = os.lstat(sock_dir)
            self.assertEqual(st.st_uid, uid)
            self.assertEqual(stat.S_IMODE(st.st_mode), 0o700)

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
        self.assertEqual(sent[2]["x"], 40)
        self.assertEqual(out["matched"]["role"], "Button")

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

        p3 = subprocess.run(
            [sys.executable, str(CLI_PATH), "--local", "--local-dir", "/tmp/../etc", "ping"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(p3.returncode, 2)
        self.assertFalse(json.loads(p3.stdout)["ok"])


if __name__ == "__main__":
    unittest.main()
