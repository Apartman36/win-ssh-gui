"""Unit tests for mcp/win_ssh_gui_mcp.py (v2.0.1 14 tools, annotations, strict validation & keep-alive)."""
import base64
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:
    from tests.test_cli import MockLocalListener
except ImportError:
    from test_cli import MockLocalListener

REPO_ROOT = Path(__file__).resolve().parent.parent
MCP_PATH = REPO_ROOT / "mcp" / "win_ssh_gui_mcp.py"

MUTATING_TOOLS = (
    "win_gui_focus",
    "win_gui_click",
    "win_gui_click_uia",
    "win_gui_drag",
    "win_gui_scroll",
    "win_gui_type",
    "win_gui_key",
    "win_gui_clipboard",
    "win_gui_batch",
)

FUSED_SHOT_TOOLS = (
    "win_gui_wait_for",
    "win_gui_focus",
    "win_gui_click",
    "win_gui_click_uia",
    "win_gui_drag",
    "win_gui_scroll",
    "win_gui_type",
    "win_gui_key",
    "win_gui_batch",
)


def load_mcp_module():
    spec = importlib.util.spec_from_file_location("win_ssh_gui_mcp_test", str(MCP_PATH))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestMcpServerV20(unittest.TestCase):
    def setUp(self):
        self.mcp = load_mcp_module()
        self.mcp.configure_runtime(
            local=None,
            config="",
            gui_port=None,
            local_dir="",
            token_file="",
            read_only=False,
            disable_tools=set(),
            require_active_console=False,
        )

    def tearDown(self):
        if self.mcp._CLI_MOD is not None:
            self.mcp._CLI_MOD.close_persistent_connection()

    def test_version_14_tools_annotations_and_schemas(self):
        self.assertEqual(self.mcp.VERSION, "2.0.1")
        self.assertEqual(len(self.mcp.TOOLS), 14)
        tools_by_name = {t["name"]: t for t in self.mcp.TOOLS}

        for t in self.mcp.TOOLS:
            with self.subTest(annotations=t["name"]):
                ann = t.get("annotations")
                self.assertIsInstance(ann, dict)
                for hint in ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"):
                    self.assertIn(hint, ann)
                    self.assertIsInstance(ann[hint], bool)

        for tool_name in MUTATING_TOOLS:
            with self.subTest(guards=tool_name):
                props = tools_by_name[tool_name]["inputSchema"]["properties"]
                self.assertIn("expected_layout_hash", props)
                self.assertIn("require_active_console", props)

        for tool_name in FUSED_SHOT_TOOLS:
            with self.subTest(want_shot=tool_name):
                props = tools_by_name[tool_name]["inputSchema"]["properties"]
                self.assertIn("want_shot", props)
                self.assertIn("shot_max_width", props)
                self.assertIn("shot_annotate", props)

        shot_props = tools_by_name["win_gui_shot"]["inputSchema"]["properties"]
        self.assertIn("annotate", shot_props)
        self.assertIn("if_changed_from", shot_props)
        self.assertIn("win_gui_wait_for", tools_by_name)
        self.assertIn("uia_index", tools_by_name["win_gui_click"]["inputSchema"]["properties"])
        self.assertIn("uia_index", tools_by_name["win_gui_type"]["inputSchema"]["properties"])

    def test_strict_type_validation_rejects_bool_false_str_and_none(self):
        bad_cases = [
            ("win_gui_click", {"x": 10, "y": 20, "right": "false"}),
            ("win_gui_click", {"x": True, "y": 20}),
            ("win_gui_shot", {"png": "false"}),
            ("win_gui_shot", {"virtual_screen": "false"}),
            ("win_gui_type", {"text": None}),
            ("win_gui_type", {"text": "hi", "clear": "false"}),
            ("win_gui_focus", {"query": None}),
            ("win_gui_key", {"combo": None}),
            ("win_gui_clipboard", {"mode": "explode"}),
            ("win_gui_clipboard", {"mode": "set", "text": None}),
            ("win_gui_wait_for", {}),
        ]
        for tool_name, args in bad_cases:
            with self.subTest(tool=tool_name, args=args):
                ok, blocks = self.mcp.dispatch_tool(tool_name, args)
                self.assertFalse(ok)
                self.assertIn("Invalid arguments", json.loads(blocks[0]["text"])["error"])

    def test_mutating_handlers_forward_guardrails_and_fused_want_shot(self):
        cli = self.mcp._get_cli_module()
        cases = [
            ("win_gui_focus", {"query": "notepad"}, "focus", True),
            ("win_gui_click", {"x": 100, "y": 200}, "click", True),
            ("win_gui_click_uia", {"query": "OK", "role": "Button"}, "click_uia", True),
            ("win_gui_drag", {"x1": 10, "y1": 20, "x2": 30, "y2": 40}, "drag", True),
            ("win_gui_scroll", {"x": 50, "y": 60, "delta": -240}, "scroll", True),
            ("win_gui_type", {"text": "hello"}, "type", True),
            ("win_gui_key", {"combo": "Enter"}, "key", True),
            ("win_gui_clipboard", {"mode": "set", "text": "abc"}, "clipboard", False),
            ("win_gui_batch", {"steps": [{"action": "sleep", "ms": 50}]}, "batch", True),
        ]
        for tool_name, base_args, expected_action, has_shot in cases:
            with self.subTest(tool=tool_name):
                sent = []

                def fake_send(cfg, payload, retry_autostart=True, timeout=20):
                    sent.append(dict(payload))
                    return {"ok": True, "action": payload["action"], "session_id": 1, "is_active_console": True}

                args = dict(base_args)
                args["expected_layout_hash"] = "0123456789ab"
                args["require_active_console"] = True
                if has_shot:
                    args["want_shot"] = True
                    args["shot_max_width"] = 1024
                    args["shot_annotate"] = True

                with mock.patch.object(cli, "send_request", side_effect=fake_send):
                    ok, _ = self.mcp.dispatch_tool(tool_name, args)

                self.assertTrue(ok)
                self.assertEqual(sent[0]["action"], expected_action)
                self.assertEqual(sent[0]["expected_layout_hash"], "0123456789ab")
                self.assertIs(sent[0]["require_active_console"], True)
                if has_shot:
                    self.assertIs(sent[0]["want_shot"], True)
                    self.assertEqual(sent[0]["max_width"], 1024)
                    self.assertIs(sent[0]["annotate"], True)

    def test_v20_wait_for_and_uia_index_forwarding(self):
        cli = self.mcp._get_cli_module()
        sent = []
        with mock.patch.object(cli, "send_request", side_effect=lambda cfg, p, **kw: (sent.append(dict(p)), {"ok": True})[1]):
            ok1, _ = self.mcp.dispatch_tool("win_gui_wait_for", {"window_title": "Chrome", "frame_change": True, "timeout_ms": 6000, "want_shot": True})
            ok2, _ = self.mcp.dispatch_tool("win_gui_click", {"uia_index": 7, "annotation_id": "deadbeef"})
            ok3, _ = self.mcp.dispatch_tool("win_gui_type", {"text": "abc", "uia_index": 2, "paste": True, "paste_delay_ms": 200})
            ok4, _ = self.mcp.dispatch_tool("win_gui_shot", {"annotate": True, "if_changed_from": "0123456789abcdef"})
        self.assertTrue(all((ok1, ok2, ok3, ok4)))
        self.assertEqual(sent[0]["action"], "wait_for")
        self.assertEqual(sent[0]["window_title"], "Chrome")
        self.assertIs(sent[0]["want_shot"], True)
        self.assertEqual(sent[1]["uia_index"], 7)
        self.assertEqual(sent[1]["annotation_id"], "deadbeef")
        self.assertEqual(sent[2]["uia_index"], 2)
        self.assertEqual(sent[2]["paste_delay_ms"], 200)
        self.assertIs(sent[3]["annotate"], True)
        self.assertEqual(sent[3]["if_changed_from"], "0123456789abcdef")

    def test_policy_controls_read_only_has_5_tools_including_wait_for(self):
        self.mcp.configure_runtime(read_only=True)
        ro_names = {t["name"] for t in self.mcp.get_active_tools()}
        self.assertEqual(ro_names, {"win_gui_ping", "win_gui_status", "win_gui_shot", "win_gui_uia", "win_gui_wait_for"})
        ok_click, blocks = self.mcp.dispatch_tool("win_gui_click", {"x": 10, "y": 20})
        self.assertFalse(ok_click)
        self.assertEqual(json.loads(blocks[0]["text"])["error_code"], "tool_disabled")

    def test_batch_enforces_disable_tools_blocks_shutdown_and_nested_batch(self):
        self.mcp.configure_runtime(read_only=False, disable_tools="win_gui_clipboard,win_gui_key")
        cli = self.mcp._get_cli_module()
        with mock.patch.object(cli, "send_request", side_effect=AssertionError("blocked batch must not call send_request")):
            ok1, b1 = self.mcp.dispatch_tool("win_gui_batch", {"steps": [{"action": "clipboard", "mode": "get"}]})
            ok2, b2 = self.mcp.dispatch_tool("win_gui_batch", {"steps": [{"action": "key", "combo": "Alt+F4"}]})
            ok3, b3 = self.mcp.dispatch_tool("win_gui_batch", {"steps": [{"action": "shutdown"}]})
            ok4, b4 = self.mcp.dispatch_tool("win_gui_batch", {"steps": [{"action": "batch", "steps": []}]})
        self.assertFalse(any((ok1, ok2, ok3, ok4)))
        self.assertEqual(json.loads(b1[0]["text"])["error_code"], "tool_disabled")
        self.assertEqual(json.loads(b2[0]["text"])["error_code"], "tool_disabled")
        self.assertEqual(json.loads(b3[0]["text"])["error_code"], "tool_disabled")
        self.assertEqual(json.loads(b4[0]["text"])["error_code"], "nested_batch")

    def test_configure_runtime_explicit_false_overrides_env_vars(self):
        with mock.patch.dict(
            "os.environ",
            {"WIN_SSH_GUI_READ_ONLY": "1", "WIN_SSH_GUI_REQUIRE_ACTIVE_CONSOLE": "1", "WIN_SSH_GUI_DISABLE_TOOLS": "win_gui_click"},
            clear=False,
        ):
            self.mcp.configure_runtime(read_only=False, disable_tools=set(), require_active_console=False)
            self.assertEqual(len(self.mcp.get_active_tools()), 14)
            cli = self.mcp._get_cli_module()
            sent = []
            with mock.patch.object(cli, "send_request", side_effect=lambda cfg, p, **kw: (sent.append(dict(p)), {"ok": True})[1]):
                ok, _ = self.mcp.dispatch_tool("win_gui_click", {"x": 10, "y": 20})
            self.assertTrue(ok)
            self.assertNotIn("require_active_console", sent[0])

    def test_shot_preserves_physical_shot_rect_and_frame_hash_without_structured_content(self):
        cli = self.mcp._get_cli_module()
        b64 = base64.b64encode(b"\xff\xd8\xff\xd9").decode("ascii")
        agent_resp = {
            "ok": True,
            "action": "shot",
            "locked": False,
            "session_id": 1,
            "is_active_console": True,
            "layout_hash": "cafebabe0011",
            "frame_hash": "0123456789abcdef",
            "screen": {"width": 1920, "height": 1200, "active_window_on_current_desktop": True},
            "image": {
                "format": "jpeg",
                "bytes": 4,
                "x": -1920,
                "y": 120,
                "width": 1280,
                "height": 800,
                "orig_width": 1920,
                "orig_height": 1200,
                "scale_x": 1.5,
                "scale_y": 1.5,
                "frame_hash": "0123456789abcdef",
                "data_b64": b64,
            },
        }
        with mock.patch.object(cli, "send_request", return_value=agent_resp):
            ok, blocks = self.mcp.dispatch_tool("win_gui_shot", {"max_width": 1280})

        self.assertTrue(ok)
        self.assertEqual(len(blocks), 2)
        meta = json.loads(blocks[0]["text"])
        self.assertEqual(meta["layout_hash"], "cafebabe0011")
        self.assertEqual(meta["shot_rect"], [-1920, 120, 1920, 1200])
        self.assertEqual(meta["shot_size"], [1280, 800])
        self.assertEqual(meta["scale_x"], 1.5)
        self.assertEqual(meta["frame_hash"], "0123456789abcdef")
        self.assertEqual(blocks[1], {"type": "image", "data": b64, "mimeType": "image/jpeg"})

    def test_jsonrpc_stdio_keep_alive_null_id_and_protocol_negotiation(self):
        tok = "e" * 48
        with tempfile.TemporaryDirectory() as tmpdir:
            tok_path = Path(tmpdir) / "win-ssh-gui.token"
            tok_path.write_text(tok + "\n", encoding="utf-8")
            with MockLocalListener(tok) as srv:
                reqs = "\n".join([
                    json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}}),
                    json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                    json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}),
                    json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}),
                    json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "win_gui_ping", "arguments": {}}}),
                    json.dumps({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "win_gui_status", "arguments": {}}}),
                    json.dumps({"jsonrpc": "2.0", "id": None, "method": "unknown/method"}),
                    "not-valid-json",
                ]) + "\n"
                p = subprocess.run(
                    [
                        sys.executable,
                        str(MCP_PATH),
                        "--local",
                        "--gui-port",
                        str(srv.port),
                        "--token-file",
                        str(tok_path),
                    ],
                    input=reqs,
                    capture_output=True,
                    text=True,
                    check=True,
                )
                lines = [json.loads(line) for line in p.stdout.strip().splitlines()]
                self.assertEqual(len(lines), 7)
                self.assertEqual(lines[0]["result"]["protocolVersion"], "2025-03-26")
                self.assertEqual(lines[0]["result"]["serverInfo"]["version"], "2.0.1")
                self.assertEqual(lines[1]["result"], {})
                self.assertEqual(len(lines[2]["result"]["tools"]), 14)
                self.assertNotIn("structuredContent", lines[3]["result"])
                self.assertFalse(lines[3]["result"]["isError"])
                self.assertFalse(lines[4]["result"]["isError"])
                # Single persistent TCP connection reused across win_gui_ping + win_gui_status!
                self.assertEqual(srv.accept_count, 1)
                # Explicit "id": null got a JSON-RPC error response
                self.assertIsNone(lines[5]["id"])
                self.assertEqual(lines[5]["error"]["code"], -32601)
                self.assertEqual(lines[6]["error"]["code"], -32700)

    def test_mcp_lazy_startup_with_read_only_flag_without_listener(self):
        reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
        ]) + "\n"
        p = subprocess.run(
            [sys.executable, str(MCP_PATH), "--local", "--gui-port", "19999", "--read-only"],
            input=reqs,
            capture_output=True,
            text=True,
            check=True,
        )
        lines = [json.loads(line) for line in p.stdout.strip().splitlines()]
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0]["result"]["serverInfo"]["version"], "2.0.1")
        self.assertEqual(len(lines[1]["result"]["tools"]), 5)

    def test_strict_validators_reject_bool_as_int_and_invalid_rects(self):
        bad_cases = [
            ("win_gui_click", {"x": False, "y": 20}),
            ("win_gui_shot", {"region": [10, 20, 300]}),
            ("win_gui_shot", {"region": [10, 20, 0, 100]}),
            ("win_gui_shot", {"region": [10, 20, 100, -1]}),
            ("win_gui_shot", {"region": [True, 20, 100, 100]}),
            ("win_gui_focus", {"query": "Oracle", "rect": [0, 0, 0, 200]}),
            ("win_gui_drag", {"x1": 0, "y1": 0, "x2": 10, "y2": True}),
        ]
        for tool_name, args in bad_cases:
            with self.subTest(tool=tool_name, args=args):
                ok, blocks = self.mcp.dispatch_tool(tool_name, args)
                self.assertFalse(ok)
                self.assertIn("Invalid arguments", json.loads(blocks[0]["text"])["error"])

    def test_wait_for_all_modes_and_timeout_scaling(self):
        cli = self.mcp._get_cli_module()
        captured = []

        def fake_send(_cfg, payload, retry_autostart=True, timeout=20):
            captured.append((dict(payload), timeout))
            return {"ok": True, "action": "wait_for", "matched": True, "elapsed_ms": 15}

        with mock.patch.object(cli, "send_request", side_effect=fake_send):
            ok, _ = self.mcp.dispatch_tool("win_gui_wait_for", {
                "window_title": "Oracle",
                "active_window": "Oracle",
                "uia_text": "Clicks: 3",
                "role": "Text",
                "frame_change": True,
                "from_frame_hash": "0123456789abcdef",
                "capture_active_window": True,
                "region": [10, 20, 400, 300],
                "timeout_ms": 30000,
                "poll_ms": 100,
                "want_shot": True,
            })
        self.assertTrue(ok)
        payload, timeout = captured[0]
        self.assertEqual(payload["window_title"], "Oracle")
        self.assertEqual(payload["active_window"], "Oracle")
        self.assertEqual(payload["uia_text"], "Clicks: 3")
        self.assertEqual(payload["role"], "Text")
        self.assertIs(payload["frame_change"], True)
        self.assertEqual(payload["from_frame_hash"], "0123456789abcdef")
        self.assertIs(payload["capture_active_window"], True)
        self.assertEqual(payload["region"], [10, 20, 400, 300])
        self.assertIs(payload["want_shot"], True)
        self.assertGreaterEqual(timeout, 45)

    def test_wait_for_shot_active_window_does_not_clobber_active_window_query(self):
        cli = self.mcp._get_cli_module()
        sent = []
        with mock.patch.object(cli, "send_request", side_effect=lambda _c, p, **kw: (sent.append(dict(p)), {"ok": True, "matched": True})[1]):
            ok1, _ = self.mcp.dispatch_tool("win_gui_wait_for", {
                "active_window": "Chrome",
                "want_shot": True,
                "shot_active_window": True,
            })
            ok2, _ = self.mcp.dispatch_tool("win_gui_wait_for", {
                "window_title": "Save As",
                "want_shot": True,
                "shot_active_window": True,
            })
        self.assertTrue(ok1 and ok2)
        self.assertEqual(sent[0]["active_window"], "Chrome")
        self.assertIs(sent[0]["shot_active_window"], True)
        self.assertNotIn("active_window", sent[1])
        self.assertIs(sent[1]["shot_active_window"], True)

    def test_wait_for_timeout_error_returns_is_error_true(self):
        cli = self.mcp._get_cli_module()
        with mock.patch.object(cli, "send_request", return_value={"ok": False, "error_code": "wait_timeout", "matched": False, "elapsed_ms": 500}):
            ok, blocks = self.mcp.dispatch_tool("win_gui_wait_for", {"window_title": "Missing", "timeout_ms": 500})
        self.assertFalse(ok)
        meta = json.loads(blocks[0]["text"])
        self.assertEqual(meta["error_code"], "wait_timeout")
        self.assertIs(meta["matched"], False)

    def test_shot_if_changed_from_unchanged_omits_image_block(self):
        cli = self.mcp._get_cli_module()
        with mock.patch.object(cli, "send_request", return_value={"ok": True, "action": "shot", "unchanged": True, "frame_hash": "0123456789abcdef"}):
            ok, blocks = self.mcp.dispatch_tool("win_gui_shot", {"if_changed_from": "0123456789abcdef"})
        self.assertTrue(ok)
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0]["type"], "text")
        self.assertIs(json.loads(blocks[0]["text"])["unchanged"], True)

    def test_shot_annotate_preserves_annotation_metadata_with_image(self):
        cli = self.mcp._get_cli_module()
        b64 = base64.b64encode(b"\xff\xd8\xff\xd9").decode("ascii")
        resp = {
            "ok": True,
            "action": "shot",
            "annotated": True,
            "annotation_id": "ab12cd34",
            "elements": [{"index": 1, "role": "Button", "name": "OK", "center": [50, 60]}],
            "image": {"format": "jpeg", "bytes": 4, "x": 0, "y": 0, "width": 800, "height": 600, "data_b64": b64},
        }
        with mock.patch.object(cli, "send_request", return_value=resp):
            ok, blocks = self.mcp.dispatch_tool("win_gui_shot", {"annotate": True})
        self.assertTrue(ok)
        self.assertEqual(len(blocks), 2)
        meta = json.loads(blocks[0]["text"])
        self.assertTrue(meta["annotated"])
        self.assertEqual(meta["annotation_id"], "ab12cd34")
        self.assertEqual(meta["elements"][0]["index"], 1)

    def test_click_and_type_uia_index_vs_coords_validation(self):
        ok_missing, blocks = self.mcp.dispatch_tool("win_gui_click", {})
        self.assertFalse(ok_missing)
        self.assertIn("Invalid arguments", json.loads(blocks[0]["text"])["error"])

        cli = self.mcp._get_cli_module()
        sent = []
        with mock.patch.object(cli, "send_request", side_effect=lambda _c, p, **kw: (sent.append(dict(p)), {"ok": True})[1]):
            ok_c, _ = self.mcp.dispatch_tool("win_gui_click", {"uia_index": 4, "annotation_id": "abcd1234"})
            ok_t, _ = self.mcp.dispatch_tool("win_gui_type", {"text": "hi", "uia_index": 2, "annotation_id": "abcd1234"})
        self.assertTrue(ok_c and ok_t)
        self.assertNotIn("x", sent[0])
        self.assertEqual(sent[0]["uia_index"], 4)
        self.assertEqual(sent[1]["uia_index"], 2)
        self.assertEqual(sent[1]["annotation_id"], "abcd1234")

    def test_focus_valid_and_invalid_states(self):
        ok_bad, blocks = self.mcp.dispatch_tool("win_gui_focus", {"query": "Oracle", "state": "explode"})
        self.assertFalse(ok_bad)
        self.assertIn("Invalid arguments", json.loads(blocks[0]["text"])["error"])

        cli = self.mcp._get_cli_module()
        sent = []
        with mock.patch.object(cli, "send_request", side_effect=lambda _c, p, **kw: (sent.append(dict(p)), {"ok": True})[1]):
            for st in ("focus", "maximize", "minimize", "restore", "close"):
                ok, _ = self.mcp.dispatch_tool("win_gui_focus", {"query": "Oracle", "state": st})
                self.assertTrue(ok)
        self.assertEqual(len(sent), 5)
        self.assertNotIn("state", sent[0])
        self.assertEqual([s.get("state") for s in sent[1:]], ["maximize", "minimize", "restore", "close"])

    def test_batch_rejects_unknown_action_and_malformed_steps(self):
        cli = self.mcp._get_cli_module()
        bad_batches = [
            {"steps": "not-a-list"},
            {"steps": ["not-a-dict"]},
            {"steps": [{}]},
            {"steps": [{"action": ""}]},
            {"steps": [{"action": "reboot"}]},
        ]
        with mock.patch.object(cli, "send_request", side_effect=AssertionError("malformed batch must not send")):
            for args in bad_batches:
                with self.subTest(args=args):
                    ok, blocks = self.mcp.dispatch_tool("win_gui_batch", args)
                    self.assertFalse(ok)
                    self.assertIn("Invalid arguments", json.loads(blocks[0]["text"])["error"])

    def test_batch_allows_sleep_even_when_other_tools_disabled(self):
        self.mcp.configure_runtime(read_only=False, disable_tools="win_gui_clipboard,win_gui_key")
        cli = self.mcp._get_cli_module()
        sent = []
        with mock.patch.object(cli, "send_request", side_effect=lambda _c, p, **kw: (sent.append(dict(p)), {"ok": True})[1]):
            ok, _ = self.mcp.dispatch_tool("win_gui_batch", {
                "steps": [{"action": "sleep", "ms": 50}, {"action": "click", "x": 10, "y": 20}],
                "want_shot": True,
                "expected_layout_hash": "a1b2c3d4e5f6",
                "require_active_console": True,
            })
        self.assertTrue(ok)
        self.assertEqual(sent[0]["action"], "batch")
        self.assertIs(sent[0]["want_shot"], True)
        self.assertEqual(sent[0]["expected_layout_hash"], "a1b2c3d4e5f6")
        self.assertIs(sent[0]["require_active_console"], True)

    def test_env_policy_vars_apply_when_runtime_opts_unset(self):
        self.mcp.configure_runtime(read_only=None, disable_tools=None, require_active_console=None)
        with mock.patch.dict(
            "os.environ",
            {"WIN_SSH_GUI_DISABLE_TOOLS": "win_gui_clipboard", "WIN_SSH_GUI_REQUIRE_ACTIVE_CONSOLE": "1"},
            clear=False,
        ):
            active = {t["name"] for t in self.mcp.get_active_tools()}
            self.assertNotIn("win_gui_clipboard", active)
            self.assertEqual(len(active), 13)
            cli = self.mcp._get_cli_module()
            sent = []
            with mock.patch.object(cli, "send_request", side_effect=lambda _c, p, **kw: (sent.append(dict(p)), {"ok": True})[1]):
                ok, _ = self.mcp.dispatch_tool("win_gui_click", {"x": 10, "y": 20})
            self.assertTrue(ok)
            self.assertIs(sent[0]["require_active_console"], True)

    def test_jsonrpc_stdio_error_paths_and_protocol_fallback(self):
        reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "1999-01-01"}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": 123}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": "bad"}),
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "win_gui_ping", "arguments": "bad"}}),
            json.dumps({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "win_gui_nope", "arguments": {}}}),
            json.dumps([1, 2, 3]),
        ]) + "\n"
        p = subprocess.run([sys.executable, str(MCP_PATH), "--local"], input=reqs, capture_output=True, text=True, check=True)
        lines = [json.loads(line) for line in p.stdout.strip().splitlines()]
        self.assertEqual(len(lines), 6)
        self.assertEqual(lines[0]["result"]["protocolVersion"], "2024-11-05")
        self.assertEqual(lines[1]["error"]["code"], -32600)
        self.assertEqual(lines[2]["error"]["code"], -32602)
        self.assertEqual(lines[3]["error"]["code"], -32602)
        self.assertTrue(lines[4]["result"]["isError"])
        self.assertEqual(lines[5]["error"]["code"], -32700)


if __name__ == "__main__":
    unittest.main()
