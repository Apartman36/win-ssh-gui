"""Unit tests for cli/win-ssh-gui (v4.0.0 keep-alive, mutual HMAC auth, req_id dedup, global target guards, window selectors, batch key alias & zero-WPF modular build)."""
import base64
import hashlib
import hmac
import importlib.machinery
import importlib.util
import io
import json
import os
import secrets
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


def _hmac_hex(secret: str, msg: str) -> str:
    return hmac.new(secret.encode("utf-8"), msg.encode("utf-8"), hashlib.sha256).hexdigest()


class MockLocalListener:
    """Loopback TCP NDJSON server mimicking win-ssh-gui.exe v2.0.0 (keep-alive + HMAC auth)."""

    def __init__(self, expected_token: str, handler=None, rogue_proof: bool = False, legacy_v1: bool = False, max_reqs_per_conn: int = 0, dedup: bool = False, require_v2: bool = False):
        self.expected_token = expected_token
        self.handler = handler
        self.rogue_proof = rogue_proof
        self.legacy_v1 = legacy_v1
        self.max_reqs_per_conn = max_reqs_per_conn
        self.dedup = dedup
        self.require_v2 = require_v2
        self._dedup_cache = {}
        self.received = []
        self.raw_messages = []
        self.accept_count = 0
        self._lock = threading.Lock()
        self._client_threads = []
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
        with self._lock:
            threads = list(self._client_threads)
        for t in threads:
            t.join(timeout=2.0)

    def _serve(self):
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            t = threading.Thread(target=self._handle_conn, args=(conn,), daemon=True)
            with self._lock:
                self.accept_count += 1
                self._client_threads = [th for th in self._client_threads if th.is_alive()]
                self._client_threads.append(t)
            t.start()

    def _handle_conn(self, conn: socket.socket):
        with conn:
            conn.settimeout(1.5)
            buf = bytearray()
            authed = False
            keep_alive = False
            pending_nonce = None
            reqs_on_conn = 0

            while not self._stop.is_set():
                while b"\n" not in buf:
                    try:
                        chunk = conn.recv(4096)
                    except (socket.timeout, OSError):
                        return
                    if not chunk:
                        return
                    buf.extend(chunk)
                nl = buf.find(b"\n")
                line = bytes(buf[:nl]).decode("utf-8", errors="replace").strip()
                del buf[:nl + 1]
                if not line:
                    continue
                req = json.loads(line)
                with self._lock:
                    self.raw_messages.append(req)
                action = req.get("action", "")
                if req.get("keep_alive"):
                    keep_alive = True

                if action == "auth_challenge" and not self.legacy_v1:
                    c_nonce = str(req.get("nonce", ""))
                    pending_nonce = secrets.token_hex(16)
                    proof = ("0" * 64) if self.rogue_proof else _hmac_hex(self.expected_token, "wsg-srv:" + c_nonce)
                    resp = {"ok": True, "action": "auth_challenge", "protocol": 2, "proof": proof, "server_nonce": pending_nonce}
                    conn.sendall((json.dumps(resp) + "\n").encode("utf-8"))
                    continue

                if action == "auth" and not self.legacy_v1:
                    expected_cli = _hmac_hex(self.expected_token, "wsg-cli:" + str(pending_nonce or ""))
                    pending_nonce = None
                    if hmac.compare_digest(str(req.get("proof", "")).lower(), expected_cli):
                        authed = True
                        keep_alive = True
                        resp = {"ok": True, "action": "auth", "authenticated": True, "protocol": 2, "version": "4.0.0"}
                        conn.sendall((json.dumps(resp) + "\n").encode("utf-8"))
                        continue
                    conn.sendall((json.dumps({"ok": False, "error_code": "unauthorized", "error": "Unauthorized"}) + "\n").encode("utf-8"))
                    return

                if not authed and self.require_v2:
                    resp = {"ok": False, "error_code": "unauthorized", "error": "v2 mutual HMAC authentication required"}
                    conn.sendall((json.dumps(resp) + "\n").encode("utf-8"))
                    return

                if not authed and req.get("token") != self.expected_token:
                    resp = {"ok": False, "error_code": "unauthorized", "error": "Unauthorized"}
                    conn.sendall((json.dumps(resp) + "\n").encode("utf-8"))
                    return

                req_id = str(req.get("req_id") or "").strip()
                if self.dedup and action != "shutdown" and req_id:
                    with self._lock:
                        cached_raw = self._dedup_cache.get(req_id)
                    if cached_raw is not None:
                        cached = dict(cached_raw)
                        cached["deduplicated"] = True
                        conn.sendall((json.dumps(cached) + "\n").encode("utf-8"))
                        reqs_on_conn += 1
                        if not keep_alive or (self.max_reqs_per_conn and reqs_on_conn >= self.max_reqs_per_conn):
                            return
                        continue

                with self._lock:
                    self.received.append(req)
                if self.handler is not None:
                    resp = self.handler(req)
                else:
                    resp = {
                        "ok": True,
                        "action": action,
                        "version": "4.0.0",
                        "port": self.port,
                        "pid": os.getpid(),
                        "ram_mb": 8.0,
                        "session_id": 1,
                        "is_active_console": True,
                        "layout_hash": "a1b2c3d4e5f6",
                    }
                if isinstance(resp, dict) and self.dedup and action != "shutdown" and req_id:
                    resp = dict(resp)
                    resp["req_id"] = req_id
                    with self._lock:
                        self._dedup_cache[req_id] = dict(resp)
                try:
                    if isinstance(resp, bytes):
                        conn.sendall(resp)
                    else:
                        conn.sendall((json.dumps(resp) + "\n").encode("utf-8"))
                except OSError:
                    return
                reqs_on_conn += 1
                if not keep_alive or action == "shutdown" or (self.max_reqs_per_conn and reqs_on_conn >= self.max_reqs_per_conn):
                    return


class TestCliV20(unittest.TestCase):
    def setUp(self):
        self.cli = load_cli_module()

    def tearDown(self):
        self.cli.close_persistent_connection()

    def test_version_is_3_1_0(self):
        self.assertEqual(self.cli.VERSION, "4.0.0")
        p = subprocess.run(
            [sys.executable, str(CLI_PATH), "--version"],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("4.0.0", p.stdout)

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

    def test_all_mutating_subcommands_including_clipboard_forward_guard_flags(self):
        cases = [
            ("focus", ["focus", "notepad"], "focus"),
            ("click", ["click", "100", "200"], "click"),
            ("click-uia", ["click-uia", "Save", "--role", "Button"], "click_uia"),
            ("drag", ["drag", "10", "20", "300", "400"], "drag"),
            ("scroll", ["scroll", "500", "500", "-120"], "scroll"),
            ("type", ["type", "Hello world"], "type"),
            ("key", ["key", "Ctrl+S"], "key"),
            ("clipboard", ["clipboard", "set", "abc"], "clipboard"),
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
            ["clipboard", "get"],
            ["batch", '[{"action":"sleep","ms":10}]'],
        ]
        for argv in cases:
            with self.subTest(cmd=argv[0]):
                rc, sent, _ = self._run_cli_with_mock(argv)
                self.assertEqual(rc, 0)
                self.assertEqual(len(sent), 1)
                self.assertNotIn("expected_layout_hash", sent[0])
                self.assertNotIn("require_active_console", sent[0])

    def test_v20_new_action_flags_and_wait_for_forwarded(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            out_file = Path(tmpdir) / "shot.jpg"
            rc, sent, _ = self._run_cli_with_mock([
                "shot", "-o", str(out_file),
                "--active-window", "--region", "10,20,640,480",
                "--annotate", "--annotate-max", "40", "--if-changed-from", "0123456789abcdef",
            ])
            self.assertEqual(rc, 0)
            self.assertIs(sent[0]["active_window"], True)
            self.assertEqual(sent[0]["region"], [10, 20, 640, 480])
            self.assertIs(sent[0]["annotate"], True)
            self.assertEqual(sent[0]["annotate_max"], 40)
            self.assertEqual(sent[0]["if_changed_from"], "0123456789abcdef")

        rc, sent, _ = self._run_cli_with_mock([
            "wait-for", "--window-title", "Notepad", "--uia-text", "Save", "--role", "Button",
            "--frame-change", "--timeout-ms", "4000", "--poll-ms", "150",
        ])
        self.assertEqual(rc, 0)
        self.assertEqual(sent[0]["action"], "wait_for")
        self.assertEqual(sent[0]["window_title"], "Notepad")
        self.assertEqual(sent[0]["uia_text"], "Save")
        self.assertEqual(sent[0]["role"], "Button")
        self.assertIs(sent[0]["frame_change"], True)
        self.assertEqual(sent[0]["timeout_ms"], 4000)
        self.assertEqual(sent[0]["poll_ms"], 150)

        rc, sent, _ = self._run_cli_with_mock(["click", "--uia-index", "5", "--annotation-id", "abcd1234"])
        self.assertEqual(rc, 0)
        self.assertEqual(sent[0]["uia_index"], 5)
        self.assertEqual(sent[0]["annotation_id"], "abcd1234")
        self.assertNotIn("x", sent[0])

        rc, sent, _ = self._run_cli_with_mock(["type", "hello", "--uia-index", "3", "--clear", "--paste", "--paste-delay-ms", "200", "--press-enter"])
        self.assertEqual(rc, 0)
        self.assertEqual(sent[0]["uia_index"], 3)
        self.assertIs(sent[0]["clear"], True)
        self.assertIs(sent[0]["paste"], True)
        self.assertEqual(sent[0]["paste_delay_ms"], 200)
        self.assertIs(sent[0]["press_enter"], True)

        rc, sent, _ = self._run_cli_with_mock(["focus", "notepad", "--state", "maximize", "--rect", "0,0,1280,720", "--shot", "/tmp/f.jpg", "--max-width", "1280"])
        self.assertEqual(rc, 0)
        self.assertEqual(sent[0]["state"], "maximize")
        self.assertEqual(sent[0]["rect"], [0, 0, 1280, 720])
        self.assertIs(sent[0]["want_shot"], True)
        self.assertEqual(sent[0]["max_width"], 1280)

    def test_persistent_keep_alive_tcp_and_mutual_hmac_auth(self):
        tok = "a" * 48
        with tempfile.TemporaryDirectory() as tmpdir:
            tok_path = Path(tmpdir) / "win-ssh-gui.token"
            tok_path.write_text(tok + "\n", encoding="utf-8")
            with MockLocalListener(tok) as srv:
                cfg = self.cli.load_default_config("/nonexistent/config.json", local=True, gui_port=srv.port, token_file=str(tok_path))
                r1 = self.cli.send_request(cfg, {"action": "ping"})
                r2 = self.cli.send_request(cfg, {"action": "status"})
                r3 = self.cli.send_request(cfg, {"action": "ping"})
                self.assertTrue(r1["ok"] and r2["ok"] and r3["ok"])
                # Single persistent TCP connection reused for all 3 requests!
                self.assertEqual(srv.accept_count, 1)
                self.assertEqual(len(srv.received), 3)
                # Raw token NEVER sent over the wire under v2 mutual HMAC auth!
                for msg in srv.raw_messages:
                    self.assertNotIn("token", msg)

    def test_rogue_listener_rejected_without_leaking_token(self):
        tok = "f" * 48
        with tempfile.TemporaryDirectory() as tmpdir:
            tok_path = Path(tmpdir) / "win-ssh-gui.token"
            tok_path.write_text(tok + "\n", encoding="utf-8")
            with MockLocalListener(tok, rogue_proof=True) as rogue_srv:
                cfg = self.cli.load_default_config("/nonexistent/config.json", local=True, gui_port=rogue_srv.port, token_file=str(tok_path))
                resp = self.cli.send_request(cfg, {"action": "ping"})
                self.assertFalse(resp["ok"])
                self.assertEqual(resp.get("error_code"), "untrusted_listener")
                # Verify secret token never appeared in any message received by rogue listener
                for msg in rogue_srv.raw_messages:
                    self.assertNotIn(tok, json.dumps(msg))

    def test_local_legacy_downgrade_blocked_unless_explicitly_enabled(self):
        tok = "e" * 48
        with tempfile.TemporaryDirectory() as tmpdir:
            tok_path = Path(tmpdir) / "win-ssh-gui.token"
            tok_path.write_text(tok + "\n", encoding="utf-8")
            with MockLocalListener(tok, legacy_v1=True) as old_srv:
                cfg = self.cli.load_default_config("/nonexistent/config.json", local=True, gui_port=old_srv.port, token_file=str(tok_path))
                resp = self.cli.send_request(cfg, {"action": "ping"})
                self.assertFalse(resp["ok"])
                self.assertEqual(resp.get("error_code"), "untrusted_listener")
                # Opt-in legacy auth succeeds
                with mock.patch.dict(os.environ, {"WIN_SSH_GUI_LEGACY_AUTH": "1"}, clear=False):
                    resp_ok = self.cli.send_request(cfg, {"action": "ping"})
                self.assertTrue(resp_ok["ok"])

    def test_local_mode_symlink_not_initialized_and_oversized_response(self):
        tok = "b" * 48
        with tempfile.TemporaryDirectory() as tmpdir:
            tok_path = Path(tmpdir) / "win-ssh-gui.token"
            tok_path.write_text("c" * 48 + "\n", encoding="utf-8")
            # 1. Wrong token fails mutual auth cleanly (never sends token)
            with MockLocalListener(tok) as srv:
                cfg = self.cli.load_default_config("/nonexistent/config.json", local=True, gui_port=srv.port, token_file=str(tok_path))
                resp = self.cli.send_request(cfg, {"action": "ping"})
                self.assertFalse(resp["ok"])
                self.assertEqual(resp.get("error_code"), "untrusted_listener")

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
                with mock.patch.object(self.cli, "MAX_RESP_BYTES", 256):
                    resp_big = self.cli.send_request(cfg_big, {"action": "ping"})
                self.assertFalse(resp_big["ok"])
                self.assertIn("exceeds", resp_big["error"].lower())

    def test_host_keyed_ssh_token_cache(self):
        cfg_a = self.cli.load_default_config("/nonexistent/config.json", host="user@host-a", ssh_port="22")
        cfg_b = self.cli.load_default_config("/nonexistent/config.json", host="user@host-b", ssh_port="22")
        cfg_a2 = self.cli.load_default_config("/nonexistent/config.json", host="user@host-a", ssh_port="2222")
        self.assertNotEqual(cfg_a["token_cache"], cfg_b["token_cache"])
        self.assertNotEqual(cfg_a["token_cache"], cfg_a2["token_cache"])
        self.assertIn("tokens", cfg_a["token_cache"])

    def test_mcp_config_quotes_paths_with_spaces_and_validates_quotes(self):
        cfg = self.cli.load_default_config("/nonexistent/config.json", local=True, local_dir=r"C:\Users\Jane Doe\AppData\Local\wsg")
        data = self.cli.build_mcp_config_data(cfg)
        self.assertIn('"C:\\Users\\Jane Doe\\AppData\\Local\\wsg"', data["clients"]["claude"]["cli_command"])

        with self.assertRaises(ValueError):
            self.cli.load_default_config("/nonexistent/config.json", local=True, local_dir='C:\\bad"dir')

    def test_shot_rect_is_strictly_physical_and_preserves_frame_hash(self):
        fake_jpg = base64.b64encode(b"\xff\xd8\xff\xd9").decode("ascii")
        shot_resp = {
            "ok": True,
            "action": "shot",
            "locked": False,
            "session_id": 1,
            "is_active_console": True,
            "layout_hash": "deadbeef1234",
            "frame_hash": "0123456789abcdef",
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
                "frame_hash": "0123456789abcdef",
                "data_b64": fake_jpg,
            },
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            out_file = Path(tmpdir) / "shot.jpg"
            rc, _, out = self._run_cli_with_mock(["shot", "-o", str(out_file)], mock_return=shot_resp)
            self.assertEqual(rc, 0)
            self.assertTrue(out_file.is_file())
            self.assertEqual(out["layout_hash"], "deadbeef1234")
            self.assertEqual(out["shot_rect"], [-1920, 100, 2560, 1600])
            self.assertEqual(out["shot_size"], [1280, 800])
            self.assertEqual(out["orig_width"], 2560)
            self.assertEqual(out["scale_x"], 2.0)
            self.assertEqual(out["frame_hash"], "0123456789abcdef")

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

    def test_cmd_init_interactive_principal_warn4_and_stale_token_deletion(self):
        cfg = self.cli.load_default_config("/nonexistent/config.json")
        captured_ps = []

        def fake_run(cmd, *args, **kwargs):
            for arg in cmd:
                if isinstance(arg, str) and "-EncodedCommand " in arg:
                    enc_b64 = arg.split("-EncodedCommand ", 1)[1].strip()
                    captured_ps.append(base64.b64decode(enc_b64).decode("utf-16le"))
            return subprocess.CompletedProcess(args=cmd, returncode=0, stdout=b"INIT_OK SIZE=55000\n", stderr=b"")

        buf = io.StringIO()
        with mock.patch.object(self.cli.subprocess, "run", side_effect=fake_run):
            with mock.patch.object(self.cli, "fetch_token", return_value="b" * 48):
                with mock.patch.object(self.cli, "send_request", return_value={"ok": True, "version": "4.0.0"}):
                    with redirect_stdout(buf):
                        rc = self.cli.cmd_init(cfg, "")
        self.assertEqual(rc, 0)
        self.assertEqual(len(captured_ps), 2)
        install_ps = captured_ps[1]
        self.assertIn("/warn:4", install_ps)
        self.assertIn(
            "New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited",
            install_ps,
        )
        self.assertGreater(install_ps.find("Start-ScheduledTask"), install_ps.find("Remove-Item $tok -Force"))
        # Opus P1 #14: remote init compiles to .new BEFORE stopping existing listener
        self.assertLess(install_ps.find("/out:$exeNew"), install_ps.find("Stop-Process"))
        self.assertIn("Move-Item -Path $exeNew -Destination $exe -Force", install_ps)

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

        # Dot / dotdot names rejected
        for flag, bad in (("--exe-name", "."), ("--token-name", ".."), ("--task-name", "a..b")):
            with self.subTest(flag=flag, bad=bad):
                p4 = subprocess.run([sys.executable, str(CLI_PATH), flag, bad, "ping"], capture_output=True, text=True)
                self.assertEqual(p4.returncode, 2)

    def test_config_non_dict_ssh_port_int_bom_token_and_remote_posix_path(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            bad_cfg = Path(tmpdir) / "bad.json"
            bad_cfg.write_text('["not", "a", "dict"]', encoding="utf-8")
            with self.assertRaises(ValueError):
                self.cli.load_default_config(str(bad_cfg))

            cfg = self.cli.load_default_config("/nonexistent/config.json", host="user@127.0.0.1", ssh_port="2222", remote_dir=r".ssh\sub")
            self.assertIsInstance(cfg["ssh_port"], int)
            self.assertEqual(cfg["ssh_port"], 2222)

            # UTF-8 BOM token file read cleanly
            bom_tok = Path(tmpdir) / "bom.token"
            bom_tok.write_bytes(b"\xef\xbb\xbf" + b"a" * 48 + b"\r\n")
            self.assertEqual(self.cli._read_regular_token_file(bom_tok), "a" * 48)

            # cmd_init normalizes backslash in remote_cs for OpenSSH 9+ SFTP mode
            scp_cmds = []

            def fake_run(cmd, *args, **kwargs):
                if cmd and cmd[0] == "scp":
                    scp_cmds.append(cmd)
                return subprocess.CompletedProcess(args=cmd, returncode=0, stdout=b"INIT_OK\n", stderr=b"")

            buf = io.StringIO()
            with mock.patch.object(self.cli.subprocess, "run", side_effect=fake_run):
                with mock.patch.object(self.cli, "fetch_token", return_value="a" * 48):
                    with mock.patch.object(self.cli, "send_request", return_value={"ok": True}):
                        with redirect_stdout(buf):
                            rc = self.cli.cmd_init(cfg, "")
            self.assertEqual(rc, 0)
            self.assertEqual(scp_cmds[0][-1], "user@127.0.0.1:.ssh/sub/win-ssh-gui-src/")
            cs_uploaded = [Path(arg).name for arg in scp_cmds[0] if isinstance(arg, str) and arg.endswith(".cs")]
            self.assertEqual(len(cs_uploaded), 6)
            self.assertIn("Program.cs", cs_uploaded)

    def test_dynamic_timeouts_and_empty_click_uia_query_rejected(self):
        # estimate_batch_timeout clamps wait_ms to 15000 and includes uia/click_uia timeout_ms
        t_huge = self.cli.estimate_batch_timeout([{"action": "drag", "steps": 100, "step_ms": 200, "wait_ms": 999999}])
        self.assertEqual(t_huge, 50)
        t_uia = self.cli.estimate_batch_timeout([{"action": "click_uia", "query": "OK", "timeout_ms": 10000, "wait_ms": 5000}])
        self.assertGreaterEqual(t_uia, 30)

        # Empty query rejected cleanly with consistent action='click_uia'
        cfg = self.cli.load_default_config("/nonexistent/config.json")
        r_empty = self.cli.execute_click_uia(cfg, query="   ")
        self.assertFalse(r_empty["ok"])
        self.assertEqual(r_empty["action"], "click_uia")
        self.assertEqual(r_empty["error_code"], "invalid_argument")

    def test_cmd_init_local_compile_failure_preserves_existing_listener(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            fake_csc = Path(tmpdir) / "csc.exe"
            fake_csc.write_text("", encoding="utf-8")
            existing_exe = Path(tmpdir) / "win-ssh-gui.exe"
            existing_exe.write_bytes(b"OLD_EXE")

            cfg = self.cli.load_default_config("/nonexistent/config.json", local=True, gui_port=18809, local_dir=tmpdir)
            buf = io.StringIO()
            captured_cmds = []

            def fake_run(cmd, *args, **kwargs):
                captured_cmds.append(list(cmd))
                return subprocess.CompletedProcess(args=cmd, returncode=1, stdout=b"", stderr=b"CS1002")

            with mock.patch.object(self.cli, "_is_windows", return_value=True):
                with mock.patch.object(self.cli, "find_local_csc", return_value=fake_csc):
                    with mock.patch.object(self.cli, "_try_shutdown_existing_local_listener") as mock_stop:
                        with mock.patch.object(self.cli.subprocess, "run", side_effect=fake_run):
                            with redirect_stdout(buf):
                                rc = self.cli.cmd_init_local(cfg, "", no_task=True)
            self.assertEqual(rc, 1)
            mock_stop.assert_not_called()
            self.assertEqual(existing_exe.read_bytes(), b"OLD_EXE")
            self.assertTrue(captured_cmds)
            joined_cmd = " ".join(captured_cmds[0])
            for wpf_dll in ("UIAutomationClient.dll", "UIAutomationTypes.dll", "WindowsBase.dll"):
                self.assertNotIn(wpf_dll, joined_cmd)

    def test_doctor_local_reports_ssh_token_fallback(self):
        tok = "d" * 48
        with tempfile.TemporaryDirectory() as tmpdir:
            fake_home = Path(tmpdir) / "home"
            (fake_home / ".ssh").mkdir(parents=True)
            fb_tok = fake_home / ".ssh" / "win-ssh-gui.token"
            fb_tok.write_text(tok + "\n", encoding="utf-8")
            empty_local = Path(tmpdir) / "empty_local"
            empty_local.mkdir()
            with MockLocalListener(tok) as srv:
                buf = io.StringIO()
                with mock.patch.object(self.cli.Path, "home", return_value=fake_home):
                    with redirect_stdout(buf):
                        rc = self.cli.main([
                            "--config", "/nonexistent/config.json",
                            "doctor", "--local", "--gui-port", str(srv.port), "--local-dir", str(empty_local),
                        ])
                self.assertEqual(rc, 0)
                doc = json.loads(buf.getvalue())
                self.assertTrue(doc["ok"])
                self.assertTrue(doc["token_exists"])
                self.assertTrue(doc.get("token_fallback"))
                self.assertEqual(doc["token_path"], str(fb_tok))

    def test_persistent_client_reconnects_after_server_idle_close(self):
        tok = "a" * 48
        with tempfile.TemporaryDirectory() as tmpdir:
            tok_path = Path(tmpdir) / "win-ssh-gui.token"
            tok_path.write_text(tok + "\n", encoding="utf-8")
            with MockLocalListener(tok, max_reqs_per_conn=1) as srv:
                cfg = self.cli.load_default_config("/nonexistent/config.json", local=True, gui_port=srv.port, token_file=str(tok_path))
                r1 = self.cli.send_request(cfg, {"action": "ping"})
                r2 = self.cli.send_request(cfg, {"action": "status"})
                self.assertTrue(r1["ok"] and r2["ok"])
                self.assertEqual(srv.accept_count, 2)
                self.assertEqual(len(srv.received), 2)

    def test_persistent_client_switches_endpoints_cleanly(self):
        tok_a, tok_b = "a" * 48, "b" * 48
        with tempfile.TemporaryDirectory() as tmpdir:
            p_a = Path(tmpdir) / "a.token"
            p_b = Path(tmpdir) / "b.token"
            p_a.write_text(tok_a + "\n", encoding="utf-8")
            p_b.write_text(tok_b + "\n", encoding="utf-8")
            with MockLocalListener(tok_a) as srv_a, MockLocalListener(tok_b) as srv_b:
                cfg_a = self.cli.load_default_config("/nonexistent/config.json", local=True, gui_port=srv_a.port, token_file=str(p_a))
                cfg_b = self.cli.load_default_config("/nonexistent/config.json", local=True, gui_port=srv_b.port, token_file=str(p_b))
                self.assertTrue(self.cli.send_request(cfg_a, {"action": "ping"})["ok"])
                self.assertTrue(self.cli.send_request(cfg_b, {"action": "ping"})["ok"])
                self.assertEqual(srv_a.accept_count, 1)
                self.assertEqual(srv_b.accept_count, 1)

    def test_persistent_client_shutdown_closes_connection(self):
        tok = "c" * 48
        with tempfile.TemporaryDirectory() as tmpdir:
            tok_path = Path(tmpdir) / "win-ssh-gui.token"
            tok_path.write_text(tok + "\n", encoding="utf-8")
            with MockLocalListener(tok) as srv:
                cfg = self.cli.load_default_config("/nonexistent/config.json", local=True, gui_port=srv.port, token_file=str(tok_path))
                self.assertTrue(self.cli.send_request(cfg, {"action": "shutdown"})["ok"])
                self.assertIsNone(self.cli._PERSISTENT_CLIENT._sock)
                self.assertTrue(self.cli.send_request(cfg, {"action": "ping"})["ok"])
                self.assertEqual(srv.accept_count, 2)

    def test_wait_for_all_four_modes_and_invalid_region(self):
        rc, sent, _ = self._run_cli_with_mock([
            "wait-for",
            "--window-title", "Oracle",
            "--active-window", "Oracle",
            "--uia-text", "Submit",
            "--role", "Button",
            "--frame-change",
            "--from-frame-hash", "0123456789abcdef",
            "--capture-active-window",
            "--region", "10,20,300,200",
            "--timeout-ms", "6000",
            "--poll-ms", "100",
            "--shot", "/tmp/w.jpg",
        ])
        self.assertEqual(rc, 0)
        p = sent[0]
        self.assertEqual(p["action"], "wait_for")
        self.assertEqual(p["window_title"], "Oracle")
        self.assertEqual(p["active_window"], "Oracle")
        self.assertEqual(p["uia_text"], "Submit")
        self.assertEqual(p["role"], "Button")
        self.assertIs(p["frame_change"], True)
        self.assertEqual(p["from_frame_hash"], "0123456789abcdef")
        self.assertIs(p["capture_active_window"], True)
        self.assertEqual(p["region"], [10, 20, 300, 200])
        self.assertIs(p["want_shot"], True)

        rc_bad, sent_bad, out_bad = self._run_cli_with_mock(["wait-for", "--frame-change", "--region", "10,20,0,100"])
        self.assertEqual(rc_bad, 2)
        self.assertEqual(sent_bad, [])
        self.assertFalse(out_bad["ok"])

    def test_wait_for_timeout_scales_request_timeout_and_propagates_wait_timeout(self):
        timeouts = []

        def fake_send(cfg, payload, retry_autostart=True, timeout=20):
            timeouts.append(timeout)
            return {"ok": False, "action": "wait_for", "error_code": "wait_timeout", "matched": False, "elapsed_ms": 500}

        buf = io.StringIO()
        with mock.patch.object(self.cli, "send_request", side_effect=fake_send):
            with redirect_stdout(buf):
                rc = self.cli.main(["--config", "/nonexistent/config.json", "wait-for", "--window-title", "Nope", "--timeout-ms", "30000"])
        self.assertEqual(rc, 1)
        self.assertGreaterEqual(timeouts[0], 45)
        self.assertEqual(json.loads(buf.getvalue())["error_code"], "wait_timeout")

    def test_shot_if_changed_from_unchanged_skips_file_write(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            out_file = Path(tmpdir) / "unchanged.jpg"
            rc, _, out = self._run_cli_with_mock(
                ["shot", "-o", str(out_file), "--if-changed-from", "0123456789abcdef"],
                mock_return={"ok": True, "action": "shot", "unchanged": True, "frame_hash": "0123456789abcdef"},
            )
            self.assertEqual(rc, 0)
            self.assertIs(out["unchanged"], True)
            self.assertFalse(out_file.exists())

    def test_click_missing_coords_and_zero_uia_index_returns_rc2(self):
        rc, sent, out = self._run_cli_with_mock(["click"])
        self.assertEqual(rc, 2)
        self.assertEqual(sent, [])
        self.assertFalse(out["ok"])

    def test_batch_invalid_json_and_non_array_return_rc2(self):
        for bad in ("{not-json", '{"action":"ping"}'):
            with self.subTest(bad=bad):
                rc, sent, out = self._run_cli_with_mock(["batch", bad])
                self.assertEqual(rc, 2)
                self.assertEqual(sent, [])
                self.assertFalse(out["ok"])

    def test_parse_rect_arg_formats_and_errors(self):
        self.assertEqual(self.cli.parse_rect_arg("1, 2, 300, 400"), [1, 2, 300, 400])
        self.assertEqual(self.cli.parse_rect_arg("[-10, 0, 500, 600]"), [-10, 0, 500, 600])
        self.assertEqual(self.cli.parse_rect_arg(""), [])
        for bad in ("1,2,3", "1,2,0,10", "1,2,10,-5", "[1,2,3]"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    self.cli.parse_rect_arg(bad)

    def test_load_config_precedence_cli_over_env_over_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_p = Path(tmpdir) / "cfg.json"
            cfg_p.write_text(json.dumps({
                "local": False,
                "host": "file@host",
                "ssh_port": "2201",
                "gui_port": 18801,
                "task_name": "FileTask",
            }), encoding="utf-8")
            env_patch = {
                "WIN_SSH_GUI_HOST": "env@host",
                "WIN_SSH_GUI_PORT": "18802",
                "WIN_SSH_GUI_LOCAL": "1",
            }
            with mock.patch.dict(os.environ, env_patch, clear=False):
                cfg_env = self.cli.load_default_config(str(cfg_p))
                self.assertTrue(cfg_env["local"])
                self.assertEqual(cfg_env["gui_port"], 18802)
                self.assertEqual(cfg_env["task_name"], "FileTask")

                cfg_cli = self.cli.load_default_config(str(cfg_p), local=False, host="cli@host", gui_port=18803)
                self.assertFalse(cfg_cli["local"])
                self.assertEqual(cfg_cli["host"], "cli@host")
                self.assertEqual(cfg_cli["gui_port"], 18803)
                self.assertEqual(cfg_cli["ssh_port"], 2201)

    def test_validate_config_port_bounds_and_remote_dir_traversal(self):
        for bad_port in (0, -1, 65536):
            with self.subTest(gui_port=bad_port):
                with self.assertRaises(ValueError):
                    self.cli.load_default_config("/nonexistent/config.json", local=True, gui_port=bad_port)
            with self.subTest(ssh_port=bad_port):
                with self.assertRaises(ValueError):
                    self.cli.load_default_config("/nonexistent/config.json", ssh_port=str(bad_port))
        for bad_dir in ("../ssh", "/etc", r"\windows", ".ssh;calc"):
            with self.subTest(remote_dir=bad_dir):
                with self.assertRaises(ValueError):
                    self.cli.load_default_config("/nonexistent/config.json", remote_dir=bad_dir)

    def test_mcp_config_all_clients_local_and_ssh(self):
        cfg_local = self.cli.load_default_config("/nonexistent/config.json", local=True, gui_port=18803, local_dir=r"C:\My Tools\wsg")
        for client in ("antigravity", "cursor", "claude", "codex", "json"):
            with self.subTest(mode="local", client=client):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = self.cli.cmd_mcp_config(cfg_local, client)
                self.assertEqual(rc, 0)
                out = buf.getvalue()
                self.assertIn("--local", out)
                self.assertIn("18803", out)
                if client in ("antigravity", "cursor", "json"):
                    json.loads(out)

        cfg_ssh = self.cli.load_default_config("/nonexistent/config.json", local=False, gui_port=18799)
        buf_ssh = io.StringIO()
        with redirect_stdout(buf_ssh):
            rc_ssh = self.cli.cmd_mcp_config(cfg_ssh, "codex")
        self.assertEqual(rc_ssh, 0)
        self.assertIn("[mcp_servers.win-ssh-gui]", buf_ssh.getvalue())
        self.assertNotIn("--local", buf_ssh.getvalue())

    def test_click_uia_legacy_fallback_prefers_exact_non_text_over_text(self):
        cfg = self.cli.load_default_config("/nonexistent/config.json")
        calls = []

        def fake_send(_cfg, payload, retry_autostart=True, timeout=20):
            calls.append(dict(payload))
            if payload["action"] == "click_uia":
                return {"ok": False, "error": "Unknown action: click_uia"}
            if payload["action"] == "uia":
                return {
                    "ok": True,
                    "elements": [
                        {"role": "Text", "name": "Save", "id": "lblSave", "center": [10, 10]},
                        {"role": "Button", "name": "Save", "id": "btnSave", "center": [200, 300]},
                    ],
                }
            return {"ok": True, "action": "click"}

        with mock.patch.object(self.cli, "send_request", side_effect=fake_send):
            resp = self.cli.execute_click_uia(cfg, query="Save")
        self.assertTrue(resp["ok"])
        self.assertEqual(resp["action"], "click_uia")
        self.assertEqual(resp["matched"]["role"], "Button")
        self.assertEqual(calls[-1]["x"], 200)
        self.assertEqual(calls[-1]["y"], 300)

    def test_persistent_client_closes_socket_on_reconnect_timeout_and_blank_line(self):
        tok = "a" * 48
        with tempfile.TemporaryDirectory() as tmpdir:
            tok_path = Path(tmpdir) / "win-ssh-gui.token"
            tok_path.write_text(tok + "\n", encoding="utf-8")

            # Blank-line response must fail cleanly without IndexError and close socket
            with MockLocalListener(tok, handler=lambda _req: b"   \n") as srv_blank:
                cfg = self.cli.load_default_config("/nonexistent/config.json", local=True, gui_port=srv_blank.port, token_file=str(tok_path))
                resp = self.cli.send_request(cfg, {"action": "ping"})
                self.assertFalse(resp["ok"])
                self.assertIsNone(self.cli._PERSISTENT_CLIENT._sock)

            # Reconnect failure must also close socket so next request does not desync
            call_num = [0]

            def flaky_handler(req):
                call_num[0] += 1
                if call_num[0] == 2:
                    return b"   \n"
                return {"ok": True, "action": req["action"], "seq": call_num[0]}

            with MockLocalListener(tok, handler=flaky_handler, max_reqs_per_conn=1) as srv_reconn:
                cfg2 = self.cli.load_default_config("/nonexistent/config.json", local=True, gui_port=srv_reconn.port, token_file=str(tok_path))
                r1 = self.cli.send_request(cfg2, {"action": "ping"})
                self.assertTrue(r1["ok"])
                r2 = self.cli.send_request(cfg2, {"action": "status"})
                self.assertFalse(r2["ok"])
                self.assertIsNone(self.cli._PERSISTENT_CLIENT._sock)
                r3 = self.cli.send_request(cfg2, {"action": "ping"})
                self.assertTrue(r3["ok"])
                self.assertEqual(r3["seq"], 3)

    def test_collect_ssh_stderr_terminates_live_proc_without_hanging(self):
        client = self.cli.PersistentClient()
        proc = subprocess.Popen(
            [sys.executable, "-c", "import sys, time; sys.stderr.write('ssh-err\\n'); sys.stderr.flush(); time.sleep(30)"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            client._proc = proc
            err = client._collect_ssh_stderr()
            self.assertIn("ssh-err", err)
            self.assertIsNotNone(proc.poll())
        finally:
            client.close()

    def test_p0_timeout_does_not_retry_mutating_request(self):
        """Opus P0 #1: TimeoutError (subclass of OSError) must never replay a click/type/batch."""
        tok = "a" * 48
        seen_actions = []
        actions_lock = threading.Lock()

        def slow_on_click(req):
            with actions_lock:
                seen_actions.append(req.get("action"))
            if req.get("action") == "click":
                import time as _t
                _t.sleep(0.45)
            return {"ok": True, "action": req.get("action")}

        with tempfile.TemporaryDirectory() as tmpdir:
            tok_path = Path(tmpdir) / "win-ssh-gui.token"
            tok_path.write_text(tok + "\n", encoding="utf-8")
            with MockLocalListener(tok, handler=slow_on_click) as srv:
                cfg = self.cli.load_default_config("/nonexistent/config.json", local=True, gui_port=srv.port, token_file=str(tok_path))
                # Warm persistent connection with ping first (reused=True for next request!)
                r_ping = self.cli.send_request(cfg, {"action": "ping"}, timeout=2)
                self.assertTrue(r_ping["ok"])
                # Now send a slow click with tight timeout -> must fail with timeout and NOT replay!
                with self.assertRaises(TimeoutError):
                    self.cli._PERSISTENT_CLIENT.send(cfg, {"action": "click", "x": 10, "y": 20}, token=tok, timeout=0.15)
                self.assertIsNone(self.cli._PERSISTENT_CLIENT._sock)
                with actions_lock:
                    self.assertEqual(seen_actions.count("click"), 1, f"Click replayed on timeout! seen={seen_actions}")

    def test_p0_ssh_mode_blocks_silent_v1_downgrade_without_opt_in(self):
        """Opus P0 #2: SSH mode must refuse silent v1 plaintext fallback on Unauthorized."""
        cfg = self.cli.load_default_config("/nonexistent/config.json", local=False, host="user@127.0.0.1")
        client = self.cli.PersistentClient()
        client._mode = "ssh"
        sent = []
        with mock.patch.object(client, "_write_raw", side_effect=lambda b: sent.append(b.decode("utf-8"))):
            with mock.patch.object(client, "_read_line", return_value=b'{"ok":false,"error":"Unauthorized"}\n'):
                with mock.patch.dict(os.environ, {"WIN_SSH_GUI_LEGACY_AUTH": ""}, clear=False):
                    with self.assertRaises(self.cli.UntrustedListenerError):
                        client._authenticate(cfg, "secret_tok_0123456789abcdef", timeout=5.0)
        for msg in sent:
            self.assertNotIn("secret_tok", msg)

    def test_p0_local_shutdown_uses_v2_hmac_and_never_sends_plaintext_token(self):
        """Opus P0 #3: _try_shutdown_existing_local_listener must use v2 HMAC and never reveal raw token."""
        tok = "b" * 48
        with tempfile.TemporaryDirectory() as tmpdir:
            tok_path = Path(tmpdir) / "win-ssh-gui.token"
            tok_path.write_text(tok + "\n", encoding="utf-8")
            with MockLocalListener(tok) as srv:
                ok = self.cli._send_local_v2_shutdown(srv.port, tok, timeout=2.0)
                self.assertTrue(ok)
                self.assertTrue(any(m.get("action") == "shutdown" for m in srv.received))
                for raw_msg in srv.raw_messages:
                    self.assertNotIn("token", raw_msg)
                    self.assertNotIn(tok, json.dumps(raw_msg))

    def test_v21_cli_flags_window_middle_and_delta_x(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            out_file = Path(tmpdir) / "bg.jpg"
            rc, sent, _ = self._run_cli_with_mock(["shot", "-o", str(out_file), "--window", "Notepad"])
            self.assertEqual(rc, 0)
            self.assertEqual(sent[0]["window"], "Notepad")

        rc, sent, _ = self._run_cli_with_mock(["click", "100", "200", "--middle"])
        self.assertEqual(rc, 0)
        self.assertIs(sent[0]["middle"], True)

        rc, sent, _ = self._run_cli_with_mock(["click-uia", "Tab 1", "--middle"])
        self.assertEqual(rc, 0)
        self.assertIs(sent[0]["middle"], True)

        rc, sent, _ = self._run_cli_with_mock(["scroll", "400", "300", "--delta-x", "240"])
        self.assertEqual(rc, 0)
        self.assertEqual(sent[0]["delta"], 0)
        self.assertEqual(sent[0]["delta_x"], 240)

    def test_v250_req_id_uuid4_auto_generated_and_dedup_replayed(self):
        tok = "a" * 48
        clicks = [0]

        def click_handler(req):
            if req.get("action") == "click":
                clicks[0] += 1
            return {"ok": True, "action": req.get("action"), "clicks": clicks[0]}

        with tempfile.TemporaryDirectory() as tmpdir:
            tok_path = Path(tmpdir) / "win-ssh-gui.token"
            tok_path.write_text(tok + "\n", encoding="utf-8")
            with MockLocalListener(tok, handler=click_handler, dedup=True, require_v2=True) as srv:
                cfg = self.cli.load_default_config("/nonexistent/config.json", local=True, gui_port=srv.port, token_file=str(tok_path))
                r_auto = self.cli.send_request(cfg, {"action": "ping"})
                self.assertTrue(r_auto["ok"])
                auto_id = r_auto.get("req_id", "")
                self.assertEqual(len(auto_id), 32)
                int(auto_id, 16)

                fixed_id = "11223344556677889900aabbccddeeff"
                r1 = self.cli.send_request(cfg, {"action": "click", "x": 10, "y": 20, "req_id": fixed_id})
                r2 = self.cli.send_request(cfg, {"action": "click", "x": 10, "y": 20, "req_id": fixed_id})
                self.assertTrue(r1["ok"] and r2["ok"])
                self.assertEqual(r1["clicks"], 1)
                self.assertEqual(r2["clicks"], 1)
                self.assertIs(r2.get("deduplicated"), True)
                self.assertEqual(clicks[0], 1)

    def test_v250_timeout_returns_read_timeout_error_code_without_retry(self):
        tok = "a" * 48
        calls = [0]
        calls_lock = threading.Lock()

        def slow_click(req):
            if req.get("action") == "click":
                with calls_lock:
                    calls[0] += 1
                import time as _t
                _t.sleep(0.45)
            return {"ok": True, "action": req.get("action")}

        with tempfile.TemporaryDirectory() as tmpdir:
            tok_path = Path(tmpdir) / "win-ssh-gui.token"
            tok_path.write_text(tok + "\n", encoding="utf-8")
            with MockLocalListener(tok, handler=slow_click, require_v2=True) as srv:
                cfg = self.cli.load_default_config("/nonexistent/config.json", local=True, gui_port=srv.port, token_file=str(tok_path))
                self.assertTrue(self.cli.send_request(cfg, {"action": "ping"}, timeout=2)["ok"])
                r_to = self.cli.send_request(cfg, {"action": "click", "x": 5, "y": 5}, timeout=0.15)
                self.assertFalse(r_to["ok"])
                self.assertEqual(r_to.get("error_code"), "read_timeout")
                with calls_lock:
                    self.assertEqual(calls[0], 1)

    def test_v250_allow_v1_fallback_flag_and_env_default_off(self):
        tok = "e" * 48
        with tempfile.TemporaryDirectory() as tmpdir:
            tok_path = Path(tmpdir) / "win-ssh-gui.token"
            tok_path.write_text(tok + "\n", encoding="utf-8")
            with MockLocalListener(tok, legacy_v1=True) as old_srv:
                cfg_default = self.cli.load_default_config("/nonexistent/config.json", local=True, gui_port=old_srv.port, token_file=str(tok_path))
                self.assertFalse(cfg_default["allow_v1_fallback"])
                resp_blocked = self.cli.send_request(cfg_default, {"action": "ping"})
                self.assertFalse(resp_blocked["ok"])
                self.assertEqual(resp_blocked.get("error_code"), "untrusted_listener")

                # Opt-in via --allow-v1-fallback CLI flag
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = self.cli.main([
                        "--config", "/nonexistent/config.json",
                        "ping", "--local", "--allow-v1-fallback",
                        "--gui-port", str(old_srv.port), "--token-file", str(tok_path),
                    ])
                self.assertEqual(rc, 0)
                self.assertTrue(json.loads(buf.getvalue())["ok"])

                # Opt-in via WIN_SSH_GUI_ALLOW_V1_FALLBACK=1
                with mock.patch.dict(os.environ, {"WIN_SSH_GUI_ALLOW_V1_FALLBACK": "1"}, clear=False):
                    cfg_env = self.cli.load_default_config("/nonexistent/config.json", local=True, gui_port=old_srv.port, token_file=str(tok_path))
                    self.assertTrue(cfg_env["allow_v1_fallback"])
                    self.assertTrue(self.cli.send_request(cfg_env, {"action": "ping"})["ok"])

    def test_v250_text_file_and_stdin_for_type_and_clipboard(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            secret_file = Path(tmpdir) / "secret.txt"
            secret_file.write_text("S3cr3t! Привет 🚀\nline2", encoding="utf-8")

            rc1, sent1, _ = self._run_cli_with_mock(["type", "--text-file", str(secret_file), "--paste"])
            self.assertEqual(rc1, 0)
            self.assertEqual(sent1[0]["text"], "S3cr3t! Привет 🚀\nline2")
            self.assertIs(sent1[0]["paste"], True)

            rc2, sent2, _ = self._run_cli_with_mock(["clipboard", "set", "--text-file", str(secret_file)])
            self.assertEqual(rc2, 0)
            self.assertEqual(sent2[0]["mode"], "set")
            self.assertEqual(sent2[0]["text"], "S3cr3t! Привет 🚀\nline2")

            with mock.patch.object(sys, "stdin", io.StringIO("stdin-secret-42")):
                rc3, sent3, _ = self._run_cli_with_mock(["type", "--text-file", "-"])
            self.assertEqual(rc3, 0)
            self.assertEqual(sent3[0]["text"], "stdin-secret-42")

            with mock.patch.object(sys, "stdin", io.StringIO("stdin-clip-99")):
                rc4, sent4, _ = self._run_cli_with_mock(["clipboard", "set", "--text-file", "-"])
            self.assertEqual(rc4, 0)
            self.assertEqual(sent4[0]["text"], "stdin-clip-99")

            # Validation error cases
            for bad_argv in (
                ["type"],
                ["type", "abc", "--text-file", str(secret_file)],
                ["type", "--text-file", str(Path(tmpdir) / "missing.txt")],
                ["clipboard", "get", "--text-file", str(secret_file)],
                ["clipboard", "set", "abc", "--text-file", str(secret_file)],
            ):
                with self.subTest(bad_argv=bad_argv):
                    rc_b, sent_b, out_b = self._run_cli_with_mock(bad_argv)
                    self.assertEqual(rc_b, 2)
                    self.assertEqual(sent_b, [])
                    self.assertEqual(out_b.get("error_code"), "invalid_argument")

    def test_v250_expect_process_forwarded_on_click_and_click_uia(self):
        rc1, sent1, _ = self._run_cli_with_mock(["click", "120", "240", "--expect-process", "notepad"])
        self.assertEqual(rc1, 0)
        self.assertEqual(sent1[0]["expect_process"], "notepad")

        rc2, sent2, _ = self._run_cli_with_mock(["click", "--uia-index", "3", "--expect-process", "OracleApp.exe"])
        self.assertEqual(rc2, 0)
        self.assertEqual(sent2[0]["expect_process"], "OracleApp.exe")

        rc3, sent3, _ = self._run_cli_with_mock(["click-uia", "Save", "--expect-process", "notepad"])
        self.assertEqual(rc3, 0)
        self.assertEqual(sent3[0]["expect_process"], "notepad")

    def test_v260_global_expect_target_flags_on_all_input_cmds_and_batch(self):
        cases = [
            (["click", "10", "20"], "click"),
            (["click-uia", "OK"], "click_uia"),
            (["drag", "10", "20", "30", "40"], "drag"),
            (["scroll", "100", "200", "-120"], "scroll"),
            (["type", "hello"], "type"),
            (["key", "Ctrl+S"], "key"),
            (["batch", '[{"action":"key","combo":"Enter"}]'], "batch"),
        ]
        for base_argv, expected_act in cases:
            with self.subTest(cmd=expected_act):
                rc, sent, _ = self._run_cli_with_mock(
                    base_argv + ["--expect-process", "AnyLogic", "--expect-pid", "4242", "--expect-hwnd", "65536"]
                )
                self.assertEqual(rc, 0)
                self.assertEqual(sent[0]["action"], expected_act)
                self.assertEqual(sent[0]["expect_process"], "AnyLogic")
                self.assertEqual(sent[0]["expect_pid"], 4242)
                self.assertEqual(sent[0]["expect_hwnd"], 65536)

        for bad_argv in (
            ["type", "hi", "--expect-pid", "-1"],
            ["key", "Enter", "--expect-hwnd", "-5"],
            ["batch", '[{"action":"sleep","ms":10}]', "--expect-pid", "-2"],
        ):
            with self.subTest(bad=bad_argv):
                rc_b, sent_b, out_b = self._run_cli_with_mock(bad_argv)
                self.assertEqual(rc_b, 2)
                self.assertEqual(sent_b, [])
                self.assertEqual(out_b.get("error_code"), "invalid_argument")

    def test_v260_structured_window_selectors_on_focus_shot_and_wait_for(self):
        rc_f, sent_f, _ = self._run_cli_with_mock([
            "focus", "--process", "AnyLogic", "--title-regex", "^AnyLogic.*8\\.9", "--exclude-title", "Errors", "--hwnd", "12345"
        ])
        self.assertEqual(rc_f, 0)
        self.assertNotIn("query", sent_f[0])
        self.assertEqual(sent_f[0]["process"], "AnyLogic")
        self.assertEqual(sent_f[0]["title_regex"], r"^AnyLogic.*8\.9")
        self.assertEqual(sent_f[0]["exclude_title"], "Errors")
        self.assertEqual(sent_f[0]["hwnd"], 12345)

        rc_f_empty, sent_f_empty, out_f_empty = self._run_cli_with_mock(["focus"])
        self.assertEqual(rc_f_empty, 2)
        self.assertEqual(sent_f_empty, [])
        self.assertEqual(out_f_empty.get("error_code"), "invalid_argument")

        with tempfile.TemporaryDirectory() as tmpdir:
            out_file = Path(tmpdir) / "sel.jpg"
            rc_s, sent_s, _ = self._run_cli_with_mock([
                "shot", "-o", str(out_file), "--process", "AnyLogic", "--exclude-title", "Open model"
            ])
            self.assertEqual(rc_s, 0)
            self.assertEqual(sent_s[0]["process"], "AnyLogic")
            self.assertEqual(sent_s[0]["exclude_title"], "Open model")

            rc_s_bad, sent_s_bad, out_s_bad = self._run_cli_with_mock([
                "shot", "-o", str(out_file), "--exclude-title", "Errors"
            ])
            self.assertEqual(rc_s_bad, 2)
            self.assertEqual(sent_s_bad, [])
            self.assertEqual(out_s_bad.get("error_code"), "invalid_argument")

        rc_w, sent_w, _ = self._run_cli_with_mock([
            "wait-for", "--process", "explorer", "--title-regex", "^Run$", "--exclude-title", "Error", "--hwnd", "777"
        ])
        self.assertEqual(rc_w, 0)
        self.assertEqual(sent_w[0]["process"], "explorer")
        self.assertEqual(sent_w[0]["title_regex"], "^Run$")
        self.assertEqual(sent_w[0]["exclude_title"], "Error")
        self.assertEqual(sent_w[0]["hwnd"], 777)

    def test_v260_estimate_batch_timeout_clamps_wait_for_and_total_budget(self):
        # Single wait_for clamped to 15000 ms (+500 ms overhead + 15s buffer = 30s)
        t_one = self.cli.estimate_batch_timeout([{"action": "wait_for", "window_title": "Run", "timeout_ms": 99999}])
        self.assertEqual(t_one, 30)
        # 10 x 15000ms wait_for steps capped at 60000ms total wait budget (+ 10*500ms + 15s = 80s)
        t_many = self.cli.estimate_batch_timeout([{"action": "wait_for", "window_title": "Run", "timeout_ms": 15000} for _ in range(10)])
        self.assertEqual(t_many, 80)

    def test_v300_no_wpf_refs_pypi_mcp_config_and_auto_init_config(self):
        cli_src = CLI_PATH.read_text(encoding="utf-8")
        for wpf_dll in ("UIAutomationClient.dll", "UIAutomationTypes.dll", "WindowsBase.dll"):
            self.assertNotIn(wpf_dll, cli_src)

        cfg_local = self.cli.load_default_config("/nonexistent/config.json", local=True, gui_port=18799)
        data_local = self.cli.build_mcp_config_data(cfg_local)
        args_local = data_local["clients"]["claude"]["config"]["mcpServers"]["win-ssh-gui"]["args"]
        self.assertEqual(args_local, ["--from", "win-ssh-gui", "win-ssh-gui-mcp", "--local", "--auto-init"])
        self.assertNotIn("git+https://", json.dumps(data_local))

        cfg_ssh = self.cli.load_default_config("/nonexistent/config.json", local=False, gui_port=18799)
        data_ssh = self.cli.build_mcp_config_data(cfg_ssh)
        args_ssh = data_ssh["clients"]["claude"]["config"]["mcpServers"]["win-ssh-gui"]["args"]
        self.assertEqual(args_ssh, ["--from", "win-ssh-gui", "win-ssh-gui-mcp"])
        self.assertNotIn("--auto-init", args_ssh)

        cfg_ai = self.cli.load_default_config("/nonexistent/config.json", local=True, auto_init=True)
        self.assertTrue(cfg_ai["auto_init"])
        with mock.patch.dict(os.environ, {"WIN_SSH_GUI_AUTO_INIT": "1"}, clear=False):
            cfg_ai_env = self.cli.load_default_config("/nonexistent/config.json", local=True)
            self.assertTrue(cfg_ai_env["auto_init"])

    def test_save_embedded_image_error_returns_json_and_rc1(self):
        with tempfile.TemporaryDirectory() as td:
            dest = str(Path(td) / "out.jpg")
            fake_resp = {
                "ok": True,
                "action": "shot",
                "image": {"data_b64": base64.b64encode(b"jpg").decode("ascii"), "format": "jpeg", "bytes": 3},
            }
            buf = io.StringIO()
            with mock.patch.object(self.cli, "send_request", return_value=fake_resp):
                with mock.patch.object(self.cli, "save_embedded_image", side_effect=RuntimeError("Refusing symlink")):
                    with redirect_stdout(buf):
                        rc = self.cli.main(["--local", "shot", "-o", dest])
            self.assertEqual(rc, 1)
            out = json.loads(buf.getvalue())
            self.assertFalse(out["ok"])
            self.assertIn("Refusing symlink", out["error"])

    def test_persistent_client_close_skips_stream_close_if_reader_thread_alive(self):
        pc = self.cli.PersistentClient()
        fake_stdout = mock.MagicMock()
        fake_stderr = mock.MagicMock()
        fake_proc = mock.MagicMock()
        fake_proc.stdin = mock.MagicMock()
        fake_proc.stdout = fake_stdout
        fake_proc.stderr = fake_stderr
        alive_reader = mock.MagicMock()
        alive_reader.is_alive.return_value = True
        dead_drainer = mock.MagicMock()
        dead_drainer.is_alive.return_value = False

        pc._mode = "ssh"
        pc._proc = fake_proc
        pc._proc_reader = alive_reader
        pc._stderr_drainer = dead_drainer
        pc.close()

        fake_stdout.close.assert_not_called()
        fake_stderr.close.assert_called_once()

    def test_cmd_init_local_refuses_symlink_ancestor_and_exe_path(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = self.cli.load_default_config("/nonexistent/config.json", local=True, local_dir=td, gui_port=18825)
            buf = io.StringIO()
            with mock.patch.object(self.cli, "_is_windows", return_value=True):
                with mock.patch.object(self.cli, "find_local_csc", return_value=Path("csc.exe")):
                    with mock.patch.object(self.cli, "_ensure_path_no_reparse_points", side_effect=RuntimeError("Refusing symlink/junction parent directory")):
                        with redirect_stdout(buf):
                            rc = self.cli.cmd_init_local(cfg, "", no_task=True)
            self.assertEqual(rc, 1)
            out = json.loads(buf.getvalue())
            self.assertFalse(out["ok"])
            self.assertIn("symlink/junction", out["error"])

    def test_no_local_and_no_auto_init_override_env_and_config(self):
        parser = self.cli.build_parser()
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_p = Path(tmpdir) / "cfg.json"
            cfg_p.write_text(
                json.dumps({"local": True, "auto_init": True, "host": "user@10.0.0.5"}),
                encoding="utf-8",
            )
            env_patch = {"WIN_SSH_GUI_LOCAL": "1", "WIN_SSH_GUI_AUTO_INIT": "1"}
            with mock.patch.dict(os.environ, env_patch, clear=False):
                # Without explicit negation flags, env/config wins
                cfg_default = self.cli.load_config(parser.parse_args(["--config", str(cfg_p), "ping"]))
                self.assertTrue(cfg_default["local"])
                self.assertTrue(cfg_default["auto_init"])

                # Negation flags before OR after subcommand override env and config
                for argv in (
                    ["--config", str(cfg_p), "--no-local", "--no-auto-init", "ping"],
                    ["--config", str(cfg_p), "ping", "--no-local", "--no-auto-init"],
                    ["--config", str(cfg_p), "--local", "--no-local", "--auto-init", "--no-auto-init", "ping"],
                    ["--config", str(cfg_p), "--local", "ping", "--no-local", "--no-auto-init"],
                ):
                    with self.subTest(argv=argv):
                        cfg = self.cli.load_config(parser.parse_args(argv))
                        self.assertFalse(cfg["local"])
                        self.assertFalse(cfg["auto_init"])

                # Explicit --local / --auto-init after negation re-enables them
                cfg_re = self.cli.load_config(parser.parse_args(["--config", str(cfg_p), "--no-local", "--local", "--no-auto-init", "--auto-init", "ping"]))
                self.assertTrue(cfg_re["local"])
                self.assertTrue(cfg_re["auto_init"])

            # --auto-init also overrides config=false and env=0
            cfg_p.write_text(json.dumps({"local": False, "auto_init": False}), encoding="utf-8")
            with mock.patch.dict(os.environ, {"WIN_SSH_GUI_LOCAL": "0", "WIN_SSH_GUI_AUTO_INIT": "0"}, clear=False):
                for argv in (
                    ["--config", str(cfg_p), "--local", "--auto-init", "ping"],
                    ["--config", str(cfg_p), "ping", "--local", "--auto-init"],
                ):
                    with self.subTest(enable_argv=argv):
                        cfg = self.cli.load_config(parser.parse_args(argv))
                        self.assertTrue(cfg["local"])
                        self.assertTrue(cfg["auto_init"])

    def test_mock_local_listener_accepts_concurrent_connections_while_handler_blocked(self):
        tok = "a" * 48
        in_click = threading.Event()
        release_click = threading.Event()
        seen_actions = []
        seen_lock = threading.Lock()

        def blocking_handler(req):
            act = req.get("action")
            with seen_lock:
                seen_actions.append(act)
            if act == "click":
                in_click.set()
                release_click.wait(timeout=3.0)
            return {"ok": True, "action": act}

        with tempfile.TemporaryDirectory() as tmpdir:
            tok_path = Path(tmpdir) / "win-ssh-gui.token"
            tok_path.write_text(tok + "\n", encoding="utf-8")
            with MockLocalListener(tok, handler=blocking_handler, dedup=True, require_v2=True) as srv:
                cfg = self.cli.load_default_config("/nonexistent/config.json", local=True, gui_port=srv.port, token_file=str(tok_path))
                client_a = self.cli.PersistentClient()
                client_b = self.cli.PersistentClient()
                res_a = []
                try:
                    t_a = threading.Thread(target=lambda: res_a.append(client_a.send(cfg, {"action": "click", "x": 1, "y": 2}, token=tok, timeout=3.0)))
                    t_a.start()
                    self.assertTrue(in_click.wait(timeout=2.0), "First connection did not enter click handler")
                    # While connection A is blocked inside handler, connection B must be accepted and served immediately
                    r_b = client_b.send(cfg, {"action": "ping", "req_id": "conc0001" * 4}, token=tok, timeout=2.0)
                    r_b_dup = client_b.send(cfg, {"action": "ping", "req_id": "conc0001" * 4}, token=tok, timeout=2.0)
                    self.assertTrue(r_b["ok"])
                    self.assertIs(r_b_dup.get("deduplicated"), True)
                    release_click.set()
                    t_a.join(timeout=2.0)
                    self.assertEqual(len(res_a), 1)
                    self.assertTrue(res_a[0]["ok"])
                    self.assertEqual(srv.accept_count, 2)
                finally:
                    release_click.set()
                    client_a.close()
                    client_b.close()

    def test_linear_scanned_cursor_handles_multichunk_and_coalesced_lines(self):
        # 1. Verify _PipeStreamReader.readline handles many small chunks + coalesced lines cleanly
        reader = self.cli._PipeStreamReader.__new__(self.cli._PipeStreamReader)
        reader._q = self.cli.queue.Queue()
        reader._buf = bytearray()
        reader._eof = False
        reader._closed = threading.Event()
        for _ in range(256):
            reader._q.put(b"A" * 4096)
        reader._q.put(b"END\nSECOND_LINE\n")
        line1 = reader.readline(timeout=2.0, max_bytes=2 * 1024 * 1024)
        self.assertEqual(len(line1), 256 * 4096 + 4)
        self.assertTrue(line1.endswith(b"END\n"))
        line2 = reader.readline(timeout=2.0, max_bytes=2 * 1024 * 1024)
        self.assertEqual(line2, b"SECOND_LINE\n")

        # 2. Verify PersistentClient._read_line handles multi-chunk TCP payload without O(N^2) rescanning
        tok = "a" * 48
        big_blob = "X" * (512 * 1024)
        with tempfile.TemporaryDirectory() as tmpdir:
            tok_path = Path(tmpdir) / "win-ssh-gui.token"
            tok_path.write_text(tok + "\n", encoding="utf-8")
            with MockLocalListener(tok, handler=lambda _req: {"ok": True, "blob": big_blob}) as srv:
                cfg = self.cli.load_default_config("/nonexistent/config.json", local=True, gui_port=srv.port, token_file=str(tok_path))
                resp = self.cli.send_request(cfg, {"action": "shot"}, timeout=5)
                self.assertTrue(resp["ok"])
                self.assertEqual(len(resp["blob"]), len(big_blob))

        # Verify source retains linear scanned cursor in both readers
        cli_src = CLI_PATH.read_text(encoding="utf-8")
        self.assertIn('self._buf.find(b"\\n", scanned)', cli_src)
        self.assertIn('self._sock_buf.find(b"\\n", scanned)', cli_src)

    def test_v320_cli_wait_for_window_closed_flag(self):
        sent = []
        with mock.patch.object(
            self.cli,
            "send_request",
            side_effect=lambda cfg, payload, **kw: (sent.append(dict(payload)), {"ok": True, "matched": True, "match": {"window_closed": "Saving"}})[1],
        ):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = self.cli.main(["--local", "wait-for", "--window-closed", "Saving", "--process", "notepad", "--timeout-ms", "2000"])
        self.assertEqual(rc, 0)
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["action"], "wait_for")
        self.assertEqual(sent[0]["window_closed"], "Saving")
        self.assertEqual(sent[0]["process"], "notepad")
        self.assertEqual(sent[0]["timeout_ms"], 2000)

    def test_v330_batch_key_keys_alias_normalization(self):
        raw_steps = [
            {"action": "key", "key": "Ctrl+t"},
            {"action": "key", "keys": "Ctrl+Shift+T", "wait_ms": 100},
            {"action": "key", "combo": "Enter", "key": "Esc"},
            {"action": "key", "combo": "   ", "keys": "Alt+F4"},
            {"action": "KEY", "key": "Tab"},
            {"action": "key", "key": 123},
            {"action": "type", "text": "keep"},
        ]
        norm = self.cli.normalize_batch_steps(raw_steps)
        # Input dicts must not be mutated
        self.assertIn("key", raw_steps[0])
        self.assertNotIn("combo", raw_steps[0])
        self.assertEqual(norm[0], {"action": "key", "combo": "Ctrl+t"})
        self.assertEqual(norm[1], {"action": "key", "combo": "Ctrl+Shift+T", "wait_ms": 100})
        self.assertEqual(norm[2], {"action": "key", "combo": "Enter", "key": "Esc"})
        self.assertEqual(norm[3], {"action": "key", "combo": "Alt+F4"})
        self.assertEqual(norm[4], {"action": "KEY", "combo": "Tab"})
        self.assertEqual(norm[5], {"action": "key", "key": 123})
        self.assertEqual(norm[6], {"action": "type", "text": "keep"})

        # End-to-end CLI batch dispatch normalizes key/keys -> combo before sending
        sent = []
        with mock.patch.object(
            self.cli,
            "send_request",
            side_effect=lambda cfg, payload, **kw: (sent.append(dict(payload)), {"ok": True})[1],
        ):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = self.cli.main([
                    "--local",
                    "batch",
                    json.dumps([
                        {"action": "key", "key": "Ctrl+l"},
                        {"action": "key", "keys": "Enter"},
                    ]),
                ])
        self.assertEqual(rc, 0)
        self.assertEqual(sent[0]["steps"], [
            {"action": "key", "combo": "Ctrl+l"},
            {"action": "key", "combo": "Enter"},
        ])

    def test_v330_send_request_isolated_persistent_clients(self):
        tok_a = "a" * 48
        tok_b = "b" * 48
        with tempfile.TemporaryDirectory() as tmpdir:
            tok_a_p = Path(tmpdir) / "a.token"
            tok_b_p = Path(tmpdir) / "b.token"
            tok_a_p.write_text(tok_a + "\n", encoding="utf-8")
            tok_b_p.write_text(tok_b + "\n", encoding="utf-8")
            with MockLocalListener(tok_a, handler=lambda req: {"ok": True, "who": "a", "action": req["action"]}) as srv_a:
                with MockLocalListener(tok_b, handler=lambda req: {"ok": True, "who": "b", "action": req["action"]}) as srv_b:
                    cfg_a = self.cli.load_default_config("/nonexistent/a.json", local=True, gui_port=srv_a.port, token_file=str(tok_a_p))
                    cfg_b = self.cli.load_default_config("/nonexistent/b.json", local=True, gui_port=srv_b.port, token_file=str(tok_b_p))
                    client_a = self.cli.PersistentClient()
                    client_b = self.cli.PersistentClient()
                    try:
                        r1 = self.cli.send_request(cfg_a, {"action": "ping"}, timeout=5, client=client_a)
                        r2 = self.cli.send_request(cfg_b, {"action": "ping"}, timeout=5, client=client_b)
                        r3 = self.cli.send_request(cfg_a, {"action": "status"}, timeout=5, client=client_a)
                        r4 = self.cli.execute_click_uia(cfg_b, query="OK", client=client_b)
                    finally:
                        client_a.close()
                        client_b.close()
                    self.assertEqual((r1["who"], r2["who"], r3["who"], r4["who"]), ("a", "b", "a", "b"))
                    # Alternating targets must NOT tear down each other's persistent connections
                    self.assertEqual(srv_a.accept_count, 1)
                    self.assertEqual(srv_b.accept_count, 1)


if __name__ == "__main__":
    unittest.main()
