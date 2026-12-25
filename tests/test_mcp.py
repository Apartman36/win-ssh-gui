"""Unit tests for mcp/win_ssh_gui_mcp.py (v4.0.0 modular MCP, parallel per-target dispatch, opt-in UIA cache/diff, active_window shot inheritance, SoM JSON diet, --targets, coord_space='shot', --profile core, --recipes, --auto-init & Glama TDQS schemas)."""
import base64
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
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
            auto_init=False,
            profile="full",
            recipes=False,
            recipes_dir="",
            targets="",
            config="",
            gui_port=None,
            local_dir="",
            token_file="",
            read_only=False,
            disable_tools=set(),
            require_active_console=False,
        )

    def tearDown(self):
        self.mcp.close_target_clients()
        if self.mcp._CLI_MOD is not None:
            self.mcp._CLI_MOD.close_persistent_connection()

    def test_version_14_tools_annotations_and_schemas(self):
        self.assertEqual(self.mcp.VERSION, "4.0.0")
        self.assertEqual(len(self.mcp.TOOLS), 14)
        tools_by_name = {t["name"]: t for t in self.mcp.TOOLS}

        for t in self.mcp.TOOLS:
            with self.subTest(annotations=t["name"]):
                self.assertTrue(t.get("title"), f"Tool {t['name']} missing title")
                ann = t.get("annotations")
                self.assertIsInstance(ann, dict)
                for hint in ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"):
                    self.assertIn(hint, ann)
                    self.assertIsInstance(ann[hint], bool)
                # Glama TDQS: 100% of schema parameters must have non-empty descriptions
                for p_name, p_schema in t["inputSchema"].get("properties", {}).items():
                    self.assertTrue(p_schema.get("description"), f"{t['name']}.{p_name} missing description")

        # Corrected annotations (focus supports close -> destructive; scroll is cumulative -> non-idempotent)
        self.assertTrue(tools_by_name["win_gui_focus"]["annotations"]["destructiveHint"])
        self.assertFalse(tools_by_name["win_gui_focus"]["annotations"]["idempotentHint"])
        self.assertFalse(tools_by_name["win_gui_scroll"]["annotations"]["idempotentHint"])

        # Compact typed batch steps with action enum + additionalProperties (and no oneOf)
        steps_items = tools_by_name["win_gui_batch"]["inputSchema"]["properties"]["steps"]["items"]
        self.assertIn("action", steps_items["properties"])
        self.assertIn("enum", steps_items["properties"]["action"])
        self.assertIs(steps_items.get("additionalProperties"), True)
        self.assertNotIn("oneOf", json.dumps(tools_by_name["win_gui_batch"]))

        for tool_name in MUTATING_TOOLS:
            with self.subTest(guards=tool_name):
                props = tools_by_name[tool_name]["inputSchema"]["properties"]
                self.assertIn("expected_layout_hash", props)

        for tool_name in FUSED_SHOT_TOOLS:
            with self.subTest(want_shot=tool_name):
                props = tools_by_name[tool_name]["inputSchema"]["properties"]
                self.assertIn("want_shot", props)

        shot_props = tools_by_name["win_gui_shot"]["inputSchema"]["properties"]
        self.assertIn("annotate", shot_props)
        self.assertIn("if_changed_from", shot_props)
        self.assertIn("window", shot_props)
        self.assertIn("win_gui_wait_for", tools_by_name)
        self.assertIn("uia_index", tools_by_name["win_gui_click"]["inputSchema"]["properties"])
        self.assertIn("middle", tools_by_name["win_gui_click"]["inputSchema"]["properties"])
        self.assertIn("delta_x", tools_by_name["win_gui_scroll"]["inputSchema"]["properties"])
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
                by_id = {obj["id"]: obj for obj in lines if obj.get("id") is not None}
                null_id_errs = [obj for obj in lines if obj.get("id") is None]
                self.assertEqual(by_id[1]["result"]["protocolVersion"], "2025-03-26")
                self.assertEqual(by_id[1]["result"]["serverInfo"]["version"], "4.0.0")
                self.assertIn("instructions", by_id[1]["result"])
                self.assertIn("shot_rect", by_id[1]["result"]["instructions"])
                self.assertEqual(by_id[2]["result"], {})
                self.assertEqual(len(by_id[3]["result"]["tools"]), 14)
                # Non-image tools (win_gui_ping, win_gui_status) emit structuredContent
                self.assertIsInstance(by_id[4]["result"].get("structuredContent"), dict)
                self.assertEqual(by_id[4]["result"]["structuredContent"]["action"], "ping")
                self.assertIsInstance(by_id[5]["result"].get("structuredContent"), dict)
                self.assertEqual(by_id[5]["result"]["structuredContent"]["action"], "status")
                self.assertFalse(by_id[4]["result"]["isError"])
                self.assertFalse(by_id[5]["result"]["isError"])
                # Single persistent TCP connection reused across win_gui_ping + win_gui_status!
                self.assertEqual(srv.accept_count, 1)
                # Explicit "id": null and parse error got JSON-RPC error responses
                self.assertEqual({e["error"]["code"] for e in null_id_errs}, {-32601, -32700})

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
        self.assertEqual(lines[0]["result"]["serverInfo"]["version"], "4.0.0")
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
        # MCP spec: unsupported client version negotiates to server's newest supported protocol
        self.assertEqual(lines[0]["result"]["protocolVersion"], "2025-11-25")
        self.assertEqual(lines[1]["error"]["code"], -32600)
        self.assertEqual(lines[2]["error"]["code"], -32602)
        self.assertEqual(lines[3]["error"]["code"], -32602)
        # Unknown tool name must return JSON-RPC -32602 (Invalid params) per MCP spec
        self.assertIn("error", lines[4])
        self.assertEqual(lines[4]["error"]["code"], -32602)
        self.assertEqual(lines[5]["error"]["code"], -32700)

    def test_v21_new_params_forwarding_window_middle_delta_x_and_error_hints(self):
        cli = self.mcp._get_cli_module()
        sent = []
        with mock.patch.object(cli, "send_request", side_effect=lambda _c, p, **kw: (sent.append(dict(p)), {"ok": True})[1]):
            ok1, _ = self.mcp.dispatch_tool("win_gui_shot", {"window": "Calculator"})
            ok2, _ = self.mcp.dispatch_tool("win_gui_click", {"x": 100, "y": 200, "middle": True})
            ok3, _ = self.mcp.dispatch_tool("win_gui_click_uia", {"query": "Tab", "middle": True})
            ok4, _ = self.mcp.dispatch_tool("win_gui_scroll", {"x": 300, "y": 400, "delta_x": 120})
        self.assertTrue(all((ok1, ok2, ok3, ok4)))
        self.assertEqual(sent[0]["window"], "Calculator")
        self.assertIs(sent[1]["middle"], True)
        self.assertIs(sent[2]["middle"], True)
        self.assertEqual(sent[3]["delta"], 0)
        self.assertEqual(sent[3]["delta_x"], 120)

        # Error hints & retryable attached cleanly
        for code, exp_retry in (("stale_element", True), ("target_elevated", False), ("window_minimized", True), ("wait_timeout", True)):
            with self.subTest(code=code):
                with mock.patch.object(cli, "send_request", return_value={"ok": False, "error_code": code, "error": "boom"}):
                    ok, blocks = self.mcp.dispatch_tool("win_gui_ping", {})
                self.assertFalse(ok)
                meta = json.loads(blocks[0]["text"])
                self.assertTrue(meta.get("hint"))
                self.assertIs(meta.get("retryable"), exp_retry)

    def test_v21_type_with_uia_index_respects_disabled_click_policy(self):
        self.mcp.configure_runtime(read_only=False, disable_tools="win_gui_click")
        cli = self.mcp._get_cli_module()
        with mock.patch.object(cli, "send_request", side_effect=AssertionError("must not invoke send_request")):
            ok1, b1 = self.mcp.dispatch_tool("win_gui_type", {"text": "abc", "uia_index": 3})
            ok2, b2 = self.mcp.dispatch_tool("win_gui_batch", {"steps": [{"action": "type", "text": "abc", "uia_index": 3}]})
        self.assertFalse(ok1)
        self.assertFalse(ok2)
        self.assertEqual(json.loads(b1[0]["text"])["error_code"], "tool_disabled")
        self.assertEqual(json.loads(b2[0]["text"])["error_code"], "tool_disabled")

    def test_v21_initialize_instructions_and_protocol_2025_11_25(self):
        req = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}}) + "\n"
        p = subprocess.run([sys.executable, str(MCP_PATH), "--local"], input=req, capture_output=True, text=True, check=True)
        res = json.loads(p.stdout.strip())["result"]
        self.assertEqual(res["protocolVersion"], "2025-11-25")
        instr = res["instructions"]
        for tok in ("shot_rect", "expected_layout_hash", "win_gui_wait_for", "stale_layout", "target_elevated"):
            self.assertIn(tok, instr)

    def test_v21_all_tools_have_bounds_enums_and_concise_descriptions(self):
        tools_by_name = {t["name"]: t for t in self.mcp.TOOLS}
        for t in self.mcp.TOOLS:
            dlen = len(t["description"])
            self.assertTrue(40 <= dlen <= 240, f"{t['name']} description length {dlen} out of range")
        self.assertEqual(tools_by_name["win_gui_uia"]["inputSchema"]["properties"]["max"]["maximum"], 300)
        self.assertEqual(tools_by_name["win_gui_uia"]["inputSchema"]["properties"]["depth"]["maximum"], 16)
        self.assertEqual(tools_by_name["win_gui_shot"]["inputSchema"]["properties"]["quality"]["maximum"], 100)
        self.assertIn("Button", tools_by_name["win_gui_click_uia"]["inputSchema"]["properties"]["role"]["enum"])
        self.assertIn("Edit", tools_by_name["win_gui_wait_for"]["inputSchema"]["properties"]["role"]["enum"])

    def test_v21_error_catalog_covers_all_critical_codes(self):
        expected = (
            "locked", "target_elevated", "input_blocked", "target_hung",
            "stale_layout", "stale_element", "window_minimized", "wait_timeout",
            "not_initialized", "untrusted_listener", "tool_disabled", "invalid_argument", "nested_batch",
        )
        for code in expected:
            self.assertIn(code, self.mcp.ERROR_HINTS)
            hint, retryable = self.mcp.ERROR_HINTS[code]
            self.assertTrue(isinstance(hint, str) and len(hint) > 10)
            self.assertIsInstance(retryable, bool)

    def test_v21_wait_for_max_width_and_strict_type_checks_for_new_params(self):
        cli = self.mcp._get_cli_module()
        sent = []
        with mock.patch.object(cli, "send_request", side_effect=lambda _c, p, **kw: (sent.append(dict(p)), {"ok": True})[1]):
            ok, _ = self.mcp.dispatch_tool("win_gui_wait_for", {"frame_change": True, "max_width": 1280})
        self.assertTrue(ok)
        self.assertEqual(sent[0]["max_width"], 1280)

        for tool_name, bad_args in (
            ("win_gui_click", {"x": 10, "y": 20, "middle": "false"}),
            ("win_gui_scroll", {"x": 10, "y": 20, "delta_x": True}),
            ("win_gui_shot", {"window": 123}),
            ("win_gui_click", {"x": 10, "y": 20, "expect_process": 42}),
        ):
            with self.subTest(tool=tool_name, args=bad_args):
                ok_bad, blocks = self.mcp.dispatch_tool(tool_name, bad_args)
                self.assertFalse(ok_bad)
                meta = json.loads(blocks[0]["text"])
                self.assertEqual(meta["error_code"], "invalid_argument")
                self.assertTrue(meta.get("hint"))

    def test_v250_output_schema_and_structured_content_strictly_on_4_non_image_tools(self):
        expected_structured = {"win_gui_ping", "win_gui_status", "win_gui_uia", "win_gui_clipboard"}
        self.assertEqual(set(self.mcp.STRUCTURED_OUTPUT_TOOLS), expected_structured)

        for t in self.mcp.TOOLS:
            name = t["name"]
            if name in expected_structured:
                self.assertIn("outputSchema", t, f"{name} missing outputSchema")
                self.assertEqual(t["outputSchema"]["type"], "object")
                for prop_name, prop_def in t["outputSchema"]["properties"].items():
                    self.assertTrue(prop_def.get("description"), f"{name}.outputSchema.{prop_name} missing description")
            else:
                self.assertNotIn("outputSchema", t, f"Image/want_shot tool {name} must NOT declare outputSchema")

        # structuredContent emitted ONLY on ok=True non-image tools, NEVER on errors or image tools
        text_only = [{"type": "text", "text": json.dumps({"ok": True, "action": "ping"})}]
        with_image = [
            {"type": "text", "text": json.dumps({"ok": True, "action": "shot"})},
            {"type": "image", "data": "AAAA", "mimeType": "image/jpeg"},
        ]
        for tool_name in expected_structured:
            res_ok = self.mcp.build_tool_call_result(tool_name, True, text_only)
            self.assertIn("structuredContent", res_ok)
            self.assertEqual(res_ok["structuredContent"]["ok"], True)
            res_err = self.mcp.build_tool_call_result(tool_name, False, text_only)
            self.assertNotIn("structuredContent", res_err)
            res_img = self.mcp.build_tool_call_result(tool_name, True, with_image)
            self.assertNotIn("structuredContent", res_img)

        for tool_name in ("win_gui_shot", "win_gui_click", "win_gui_focus", "win_gui_batch", "win_gui_wait_for"):
            self.assertNotIn("structuredContent", self.mcp.build_tool_call_result(tool_name, True, text_only))
            self.assertNotIn("structuredContent", self.mcp.build_tool_call_result(tool_name, True, with_image))

    def test_v250_expect_process_forwarding_on_click_and_click_uia(self):
        cli = self.mcp._get_cli_module()
        sent = []
        with mock.patch.object(cli, "send_request", side_effect=lambda _c, p, **kw: (sent.append(dict(p)), {"ok": True})[1]):
            ok1, _ = self.mcp.dispatch_tool("win_gui_click", {"x": 50, "y": 60, "expect_process": "OracleApp"})
            ok2, _ = self.mcp.dispatch_tool("win_gui_click_uia", {"query": "OK", "expect_process": "Calculator"})
        self.assertTrue(ok1 and ok2)
        self.assertEqual(sent[0]["expect_process"], "OracleApp")
        self.assertEqual(sent[1]["expect_process"], "Calculator")

    def test_v250_error_catalog_and_instructions_cover_v250_codes(self):
        for code in ("wrong_target", "ambiguous_match", "clipboard_private", "unauthorized", "read_timeout"):
            self.assertIn(code, self.mcp.ERROR_HINTS)
            hint, retryable = self.mcp.ERROR_HINTS[code]
            self.assertTrue(isinstance(hint, str) and len(hint) > 10)
            self.assertIsInstance(retryable, bool)
        for tok in ("expect_process", "wrong_target", "clipboard_private", "untrusted data"):
            self.assertIn(tok, self.mcp.SERVER_INSTRUCTIONS)

    def test_v250_protocol_negotiation_newest_first_and_all_supported(self):
        self.assertEqual(self.mcp.SUPPORTED_PROTOCOL_VERSIONS[0], "2025-11-25")
        reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": i + 1, "method": "initialize", "params": {"protocolVersion": pv}})
            for i, pv in enumerate(self.mcp.SUPPORTED_PROTOCOL_VERSIONS)
        ] + [
            json.dumps({"jsonrpc": "2.0", "id": 99, "method": "initialize", "params": {"protocolVersion": "2099-01-01"}}),
        ]) + "\n"
        p = subprocess.run([sys.executable, str(MCP_PATH), "--local"], input=reqs, capture_output=True, text=True, check=True)
        lines = [json.loads(line) for line in p.stdout.strip().splitlines()]
        for i, pv in enumerate(self.mcp.SUPPORTED_PROTOCOL_VERSIONS):
            self.assertEqual(lines[i]["result"]["protocolVersion"], pv)
        self.assertEqual(lines[-1]["result"]["protocolVersion"], "2025-11-25")

    def test_v250_100pct_param_descriptions_including_batch_steps_and_allow_v1_flag(self):
        tools_by_name = {t["name"]: t for t in self.mcp.TOOLS}
        step_props = tools_by_name["win_gui_batch"]["inputSchema"]["properties"]["steps"]["items"]["properties"]
        for k, v in step_props.items():
            self.assertTrue(v.get("description"), f"win_gui_batch.steps.items.{k} missing description")

        parser = self.mcp.build_arg_parser()
        ns = parser.parse_args(["--local", "--allow-v1-fallback"])
        self.assertTrue(ns.local)
        self.assertTrue(ns.allow_v1_fallback)
        self.mcp.configure_runtime(local=True, allow_v1_fallback=True)
        cfg = self.mcp._get_cached_config(self.mcp._get_cli_module())
        self.assertTrue(cfg["allow_v1_fallback"])

    def test_v260_global_expect_target_on_all_input_tools_and_batch(self):
        cli = self.mcp._get_cli_module()
        cases = [
            ("win_gui_click", {"x": 50, "y": 60}, "click"),
            ("win_gui_click_uia", {"query": "OK"}, "click_uia"),
            ("win_gui_drag", {"x1": 10, "y1": 20, "x2": 30, "y2": 40}, "drag"),
            ("win_gui_scroll", {"x": 100, "y": 200, "delta": -120}, "scroll"),
            ("win_gui_type", {"text": "hello"}, "type"),
            ("win_gui_key", {"combo": "Ctrl+S"}, "key"),
            ("win_gui_batch", {"steps": [{"action": "type", "text": "abc", "paste": True, "clear": True, "press_enter": True}]}, "batch"),
        ]
        for tool_name, base_args, expected_act in cases:
            with self.subTest(tool=tool_name):
                sent = []
                args = dict(base_args)
                args.update({"expect_process": "AnyLogic", "expect_pid": 4321, "expect_hwnd": 98765})
                with mock.patch.object(cli, "send_request", side_effect=lambda _c, p, **kw: (sent.append(dict(p)), {"ok": True})[1]):
                    ok, _ = self.mcp.dispatch_tool(tool_name, args)
                self.assertTrue(ok)
                self.assertEqual(sent[0]["action"], expected_act)
                self.assertEqual(sent[0]["expect_process"], "AnyLogic")
                self.assertEqual(sent[0]["expect_pid"], 4321)
                self.assertEqual(sent[0]["expect_hwnd"], 98765)

        for tool_name, bad_args in (
            ("win_gui_type", {"text": "hi", "expect_pid": -1}),
            ("win_gui_key", {"combo": "Enter", "expect_hwnd": True}),
            ("win_gui_scroll", {"x": 1, "y": 2, "expect_process": 123}),
            ("win_gui_drag", {"x1": 1, "y1": 2, "x2": 3, "y2": 4, "expect_hwnd": -10}),
            ("win_gui_batch", {"steps": [{"action": "sleep", "ms": 10}], "expect_pid": "42"}),
        ):
            with self.subTest(bad=tool_name, args=bad_args):
                ok_b, blocks = self.mcp.dispatch_tool(tool_name, bad_args)
                self.assertFalse(ok_b)
                self.assertEqual(json.loads(blocks[0]["text"])["error_code"], "invalid_argument")

    def test_v260_structured_window_selectors_focus_shot_wait_for(self):
        cli = self.mcp._get_cli_module()
        sent = []
        with mock.patch.object(cli, "send_request", side_effect=lambda _c, p, **kw: (sent.append(dict(p)), {"ok": True})[1]):
            ok_f, _ = self.mcp.dispatch_tool("win_gui_focus", {"process": "AnyLogic", "title_regex": "^AnyLogic", "exclude_title": "Errors", "hwnd": 555})
            ok_s1, _ = self.mcp.dispatch_tool("win_gui_shot", {"window": "Calculator"})
            ok_s2, _ = self.mcp.dispatch_tool("win_gui_shot", {"process": "AnyLogic", "title_regex": "Model", "exclude_title": "Open", "hwnd": 555})
            ok_w, _ = self.mcp.dispatch_tool("win_gui_wait_for", {"process": "explorer", "title_regex": "^Run$", "exclude_title": "Error", "timeout_ms": 3000})
        self.assertTrue(all((ok_f, ok_s1, ok_s2, ok_w)))
        self.assertEqual(sent[0]["process"], "AnyLogic")
        self.assertNotIn("query", sent[0])
        self.assertEqual(sent[0]["title_regex"], "^AnyLogic")
        self.assertEqual(sent[0]["exclude_title"], "Errors")
        self.assertEqual(sent[0]["hwnd"], 555)
        self.assertEqual(sent[1]["window"], "Calculator")
        self.assertEqual(sent[2]["process"], "AnyLogic")
        self.assertEqual(sent[2]["title_regex"], "Model")
        self.assertEqual(sent[2]["exclude_title"], "Open")
        self.assertEqual(sent[3]["process"], "explorer")
        self.assertEqual(sent[3]["title_regex"], "^Run$")
        self.assertEqual(sent[3]["exclude_title"], "Error")

        for tool_name, bad_args in (
            ("win_gui_focus", {}),
            ("win_gui_focus", {"exclude_title": "Errors"}),
            ("win_gui_focus", {"process": "notepad", "hwnd": -1}),
            ("win_gui_shot", {"exclude_title": "Errors"}),
            ("win_gui_wait_for", {"exclude_title": "Errors"}),
        ):
            with self.subTest(bad=tool_name, args=bad_args):
                ok_b, blocks = self.mcp.dispatch_tool(tool_name, bad_args)
                self.assertFalse(ok_b)
                self.assertEqual(json.loads(blocks[0]["text"])["error_code"], "invalid_argument")

    def test_v260_batch_wait_for_policy_and_full_batch_step_schema_descriptions(self):
        self.mcp.configure_runtime(read_only=False, disable_tools="win_gui_wait_for")
        cli = self.mcp._get_cli_module()
        with mock.patch.object(cli, "send_request", side_effect=AssertionError("disabled wait_for step must not send")):
            ok, blocks = self.mcp.dispatch_tool("win_gui_batch", {
                "steps": [
                    {"action": "key", "combo": "Win+R"},
                    {"action": "wait_for", "active_window": "Run", "timeout_ms": 3000},
                ],
            })
        self.assertFalse(ok)
        self.assertEqual(json.loads(blocks[0]["text"])["error_code"], "tool_disabled")

        tools_by_name = {t["name"]: t for t in self.mcp.TOOLS}
        step_items = tools_by_name["win_gui_batch"]["inputSchema"]["properties"]["steps"]["items"]
        self.assertIs(step_items.get("additionalProperties"), True)
        step_props = step_items["properties"]
        for req_step_prop in ("action", "ms", "wait_ms"):
            self.assertIn(req_step_prop, step_props)
            self.assertTrue(step_props[req_step_prop].get("description"), f"step.{req_step_prop} missing description")

        for tname in ("win_gui_click", "win_gui_click_uia", "win_gui_drag", "win_gui_scroll", "win_gui_type", "win_gui_key", "win_gui_batch"):
            props = tools_by_name[tname]["inputSchema"]["properties"]
            self.assertIn("expect_process", props, f"{tname} missing expect_process")
            self.assertTrue(props["expect_process"].get("description"))
        for k in ("expect_pid", "expect_hwnd"):
            self.assertIn(k, tools_by_name["win_gui_batch"]["inputSchema"]["properties"])
            self.assertTrue(tools_by_name["win_gui_batch"]["inputSchema"]["properties"][k].get("description"))

        cb_out = tools_by_name["win_gui_clipboard"]["outputSchema"]["properties"]
        self.assertIn("clipboard_len", cb_out)
        self.assertIn("verified", cb_out)
        self.assertTrue(cb_out["clipboard_len"].get("description"))
        self.assertTrue(cb_out["verified"].get("description"))
        self.assertIn("accelerator_key", tools_by_name["win_gui_uia"]["description"])
        self.assertIn("access_key", tools_by_name["win_gui_uia"]["description"])

    def test_v300_context_diet_under_16500_chars_and_100pct_param_descriptions(self):
        full_compact = len(json.dumps(self.mcp.TOOLS, separators=(",", ":"))) + len(self.mcp.SERVER_INSTRUCTIONS)
        full_spaced = len(json.dumps(self.mcp.TOOLS)) + len(self.mcp.SERVER_INSTRUCTIONS)
        self.assertLessEqual(full_compact, 16500, f"Compact tools/list + instructions={full_compact} exceeds 16500")
        self.assertLessEqual(full_spaced, 16500, f"Spaced tools/list + instructions={full_spaced} exceeds 16500")

        for t in self.mcp.TOOLS:
            for p_name, p_schema in t["inputSchema"].get("properties", {}).items():
                desc = p_schema.get("description", "")
                self.assertTrue(isinstance(desc, str) and len(desc.strip()) >= 5, f"{t['name']}.{p_name} missing description")
            if "outputSchema" in t:
                for p_name, p_schema in t["outputSchema"].get("properties", {}).items():
                    desc = p_schema.get("description", "")
                    self.assertTrue(isinstance(desc, str) and len(desc.strip()) >= 5, f"{t['name']}.out.{p_name} missing description")
        step_props = {t["name"]: t for t in self.mcp.TOOLS}["win_gui_batch"]["inputSchema"]["properties"]["steps"]["items"]["properties"]
        for p_name, p_schema in step_props.items():
            self.assertTrue(p_schema.get("description"), f"win_gui_batch.steps.{p_name} missing description")

    def test_v300_profile_core_7_tools_and_batch_steps(self):
        expected_core = {
            "win_gui_status", "win_gui_shot", "win_gui_click",
            "win_gui_type", "win_gui_key", "win_gui_focus", "win_gui_batch",
        }
        self.assertEqual(set(self.mcp.CORE_PROFILE_TOOLS), expected_core)

        self.mcp.configure_runtime(profile="core")
        core_tools = self.mcp.get_active_tools()
        self.assertEqual({t["name"] for t in core_tools}, expected_core)
        core_chars = len(json.dumps(core_tools, separators=(",", ":"))) + len(self.mcp.SERVER_INSTRUCTIONS)
        self.assertLessEqual(core_chars, 8800, f"Core profile size={core_chars} exceeds ~2.2K tokens")

        # win_gui_batch under --profile core must still permit wait_for / scroll / clipboard steps
        cli = self.mcp._get_cli_module()
        sent = []
        with mock.patch.object(cli, "send_request", side_effect=lambda _c, p, **kw: (sent.append(dict(p)), {"ok": True})[1]):
            ok_b, _ = self.mcp.dispatch_tool("win_gui_batch", {
                "steps": [
                    {"action": "wait_for", "window_title": "Notepad", "timeout_ms": 2000},
                    {"action": "scroll", "x": 100, "y": 200, "delta": -120},
                ],
            })
        self.assertTrue(ok_b)
        self.assertEqual(sent[0]["action"], "batch")

        # --profile core + --read-only exposes only the 2 read-only core tools
        self.mcp.configure_runtime(profile="core", read_only=True)
        self.assertEqual({t["name"] for t in self.mcp.get_active_tools()}, {"win_gui_status", "win_gui_shot"})

        # End-to-end stdio JSON-RPC check for --profile core
        reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
        ]) + "\n"
        p = subprocess.run([sys.executable, str(MCP_PATH), "--local", "--profile", "core"], input=reqs, capture_output=True, text=True, check=True)
        lines = [json.loads(line) for line in p.stdout.strip().splitlines()]
        self.assertEqual({t["name"] for t in lines[1]["result"]["tools"]}, expected_core)

    def test_v300_auto_init_once_thread_safe_and_respects_boundaries(self):
        parser = self.mcp.build_arg_parser()
        ns = parser.parse_args(["--local", "--auto-init", "--profile", "core"])
        self.assertTrue(ns.local)
        self.assertTrue(ns.auto_init)
        self.assertEqual(ns.profile, "core")

        cli = self.mcp._get_cli_module()

        # 1. Auto-init runs cmd_init_local(..., no_task=True, quiet=True) ONCE on not_initialized and retries
        self.mcp.configure_runtime(local=True, auto_init=True, gui_port=18819, local_dir="/tmp/wsg-ai-test-1")
        init_calls = []
        send_calls = [0]

        def fake_init(cfg, src, no_task=False, quiet=False):
            init_calls.append((no_task, quiet, cfg["gui_port"]))
            return 0

        def fake_send(cfg, payload, timeout=20):
            send_calls[0] += 1
            self.assertFalse(cfg.get("auto_init"), "MCP must own auto_init without delegating back to CLI")
            if send_calls[0] == 1:
                return {"ok": False, "error_code": "not_initialized", "error": "missing token"}
            return {"ok": True, "action": payload["action"], "version": "4.0.0"}

        with mock.patch.object(cli, "cmd_init_local", side_effect=fake_init):
            with mock.patch.object(cli, "send_request", side_effect=fake_send):
                ok1, _ = self.mcp.dispatch_tool("win_gui_ping", {})
        self.assertTrue(ok1)
        self.assertEqual(init_calls, [(True, True, 18819)])
        self.assertEqual(send_calls[0], 2)

        # 2. Subsequent failure on the same endpoint must NOT re-invoke cmd_init_local
        with mock.patch.object(cli, "cmd_init_local", side_effect=AssertionError("must not re-run auto-init")):
            with mock.patch.object(cli, "send_request", return_value={"ok": False, "error_code": "not_initialized", "error": "down again"}):
                ok2, b2 = self.mcp.dispatch_tool("win_gui_ping", {})
        self.assertFalse(ok2)
        self.assertEqual(json.loads(b2[0]["text"])["error_code"], "not_initialized")

        # 3. Concurrent calls trigger cmd_init_local exactly ONCE (race lock)
        self.mcp.configure_runtime(local=True, auto_init=True, gui_port=18820, local_dir="/tmp/wsg-ai-test-2")
        init_done = threading.Event()
        conc_inits = [0]
        barrier = threading.Barrier(2)

        def slow_init(cfg, src, no_task=False, quiet=False):
            conc_inits[0] += 1
            time.sleep(0.08)
            init_done.set()
            return 0

        def conc_send(cfg, payload, timeout=20):
            if not init_done.is_set():
                try:
                    barrier.wait(timeout=1.0)
                except threading.BrokenBarrierError:
                    pass
                return {"ok": False, "error_code": "not_initialized", "error": "not ready"}
            return {"ok": True, "action": payload["action"]}

        results = []
        with mock.patch.object(cli, "cmd_init_local", side_effect=slow_init):
            with mock.patch.object(cli, "send_request", side_effect=conc_send):
                t1 = threading.Thread(target=lambda: results.append(self.mcp.dispatch_tool("win_gui_ping", {})[0]))
                t2 = threading.Thread(target=lambda: results.append(self.mcp.dispatch_tool("win_gui_status", {})[0]))
                t1.start()
                t2.start()
                t1.join(timeout=3.0)
                t2.join(timeout=3.0)
        self.assertEqual(conc_inits[0], 1)
        self.assertEqual(results, [True, True])

        # 4. Never triggers when auto_init=False, in SSH mode, or on untrusted_listener/locked/user_interrupted
        for mode_local, mode_ai, err_code in (
            (True, False, "not_initialized"),
            (False, True, "not_initialized"),
            (True, True, "untrusted_listener"),
            (True, True, "locked"),
            (True, True, "user_interrupted"),
        ):
            with self.subTest(local=mode_local, auto_init=mode_ai, err=err_code):
                self.mcp.configure_runtime(local=mode_local, auto_init=mode_ai, gui_port=18821)
                with mock.patch.object(cli, "cmd_init_local", side_effect=AssertionError("auto-init must not trigger")):
                    with mock.patch.object(cli, "send_request", return_value={"ok": False, "error_code": err_code, "error": err_code}):
                        ok_n, _ = self.mcp.dispatch_tool("win_gui_ping", {})
                self.assertFalse(ok_n)

    def test_v300_user_interrupted_kill_switch_error_hint_and_instructions(self):
        self.assertIn("user_interrupted", self.mcp.ERROR_HINTS)
        hint, retryable = self.mcp.ERROR_HINTS["user_interrupted"]
        self.assertIn("mouse", hint.lower())
        self.assertIs(retryable, False)
        self.assertIn("user_interrupted", self.mcp.SERVER_INSTRUCTIONS)

        cli = self.mcp._get_cli_module()
        with mock.patch.object(cli, "send_request", return_value={"ok": False, "error_code": "user_interrupted", "error": "User moved mouse", "delta_px": 120, "threshold_px": 40}):
            ok, blocks = self.mcp.dispatch_tool("win_gui_batch", {"steps": [{"action": "sleep", "ms": 50}]})
        self.assertFalse(ok)
        meta = json.loads(blocks[0]["text"])
        self.assertEqual(meta["error_code"], "user_interrupted")
        self.assertIs(meta["retryable"], False)
        self.assertTrue(meta["hint"])
        self.assertEqual(meta["delta_px"], 120)

    def test_disable_tools_enforced_across_post_shot_annotate_uia_text_paste_and_batch_coercions(self):
        cli = self.mcp._get_cli_module()
        with mock.patch.object(cli, "send_request", side_effect=AssertionError("policy-blocked request must not send")):
            # 1. --disable-tools win_gui_shot blocks want_shot on top-level tools and batch steps
            self.mcp.configure_runtime(read_only=False, disable_tools="win_gui_shot")
            for tool_name, tool_args in (
                ("win_gui_focus", {"query": "notepad", "want_shot": True}),
                ("win_gui_click", {"x": 10, "y": 20, "want_shot": True}),
                ("win_gui_click_uia", {"query": "Save", "want_shot": True}),
                ("win_gui_wait_for", {"window_title": "Save", "want_shot": True}),
                ("win_gui_batch", {"steps": [{"action": "sleep", "ms": 1}], "want_shot": True}),
                ("win_gui_batch", {"steps": [{"action": "sleep", "ms": 1, "want_shot": True}]}),
                ("win_gui_batch", {"steps": [{"action": "sleep", "ms": 1, "want_shot": "true"}]}),
            ):
                with self.subTest(case="disable_shot", tool=tool_name, args=tool_args):
                    ok, blocks = self.mcp.dispatch_tool(tool_name, tool_args)
                    self.assertFalse(ok)
                    self.assertEqual(json.loads(blocks[0]["text"])["error_code"], "tool_disabled")

            # 2. --disable-tools win_gui_uia blocks annotate, shot_annotate, and wait_for(uia_text)
            self.mcp.configure_runtime(read_only=False, disable_tools="win_gui_uia")
            for tool_name, tool_args in (
                ("win_gui_shot", {"annotate": True}),
                ("win_gui_wait_for", {"uia_text": "Submit"}),
                ("win_gui_click", {"x": 10, "y": 20, "want_shot": True, "shot_annotate": True}),
                ("win_gui_click_uia", {"query": "Save", "want_shot": True, "shot_annotate": True}),
                ("win_gui_batch", {"steps": [{"action": "sleep", "ms": 1}], "want_shot": True, "shot_annotate": True}),
                ("win_gui_batch", {"steps": [{"action": "sleep", "ms": 1, "want_shot": True, "annotate": True}]}),
                ("win_gui_batch", {"steps": [{"action": "wait_for", "uia_text": "Done"}]}),
                ("win_gui_batch", {"steps": [{"action": "wait_for", "uia_text": 0}]}),
                ("win_gui_batch", {"steps": [{"action": "wait_for", "uia_text": False}]}),
            ):
                with self.subTest(case="disable_uia", tool=tool_name, args=tool_args):
                    ok, blocks = self.mcp.dispatch_tool(tool_name, tool_args)
                    self.assertFalse(ok)
                    self.assertEqual(json.loads(blocks[0]["text"])["error_code"], "tool_disabled")

            # 3. --disable-tools win_gui_clipboard blocks type(paste=true) top-level and inside batch
            self.mcp.configure_runtime(read_only=False, disable_tools="win_gui_clipboard")
            for tool_name, tool_args in (
                ("win_gui_type", {"text": "secret", "paste": True}),
                ("win_gui_batch", {"steps": [{"action": "type", "text": "secret", "paste": True}]}),
                ("win_gui_batch", {"steps": [{"action": "type", "text": "secret", "paste": "true"}]}),
            ):
                with self.subTest(case="disable_clipboard", tool=tool_name, args=tool_args):
                    ok, blocks = self.mcp.dispatch_tool(tool_name, tool_args)
                    self.assertFalse(ok)
                    self.assertEqual(json.loads(blocks[0]["text"])["error_code"], "tool_disabled")

            # 4. --disable-tools win_gui_click blocks string/float/bool uia_index coercions in batch
            self.mcp.configure_runtime(read_only=False, disable_tools="win_gui_click")
            for bad_idx in ("1", " 2 ", 1.0, True, -4294967295, "-4294967295"):
                with self.subTest(case="disable_click_coercion", uia_index=bad_idx):
                    ok, blocks = self.mcp.dispatch_tool(
                        "win_gui_batch",
                        {"steps": [{"action": "type", "text": "hi", "uia_index": bad_idx}]},
                    )
                    self.assertFalse(ok)
                    self.assertEqual(json.loads(blocks[0]["text"])["error_code"], "tool_disabled")

        # Non-paste type without uia_index still works when clipboard & click are disabled
        sent = []
        self.mcp.configure_runtime(read_only=False, disable_tools="win_gui_clipboard,win_gui_click")
        with mock.patch.object(cli, "send_request", side_effect=lambda c, p, **kw: (sent.append(dict(p)), {"ok": True})[1]):
            ok_t, _ = self.mcp.dispatch_tool("win_gui_batch", {"steps": [{"action": "type", "text": "ok", "uia_index": 0, "paste": False}]})
        self.assertTrue(ok_t)
        self.assertEqual(len(sent), 1)

    def test_wait_for_want_shot_uses_shot_max_width_without_clobbering_frame_change_max_width(self):
        cli = self.mcp._get_cli_module()
        sent = []
        with mock.patch.object(cli, "send_request", side_effect=lambda c, p, **kw: (sent.append(dict(p)), {"ok": True})[1]):
            ok1, _ = self.mcp.dispatch_tool("win_gui_wait_for", {
                "frame_change": True,
                "from_frame_hash": "0123456789abcdef",
                "want_shot": True,
                "shot_max_width": 1024,
            })
            ok2, _ = self.mcp.dispatch_tool("win_gui_wait_for", {
                "frame_change": True,
                "max_width": 640,
                "want_shot": True,
                "shot_max_width": 1024,
            })
        self.assertTrue(ok1 and ok2)
        # Native-res wait_for must NOT have max_width clobbered to 1024/1280
        self.assertNotIn("max_width", sent[0])
        self.assertEqual(sent[0]["shot_max_width"], 1024)
        # Explicit frame_change max_width=640 must remain 640 while shot_max_width=1024
        self.assertEqual(sent[1]["max_width"], 640)
        self.assertEqual(sent[1]["shot_max_width"], 1024)

    def test_mcp_stdio_rejects_oversized_line_without_crashing(self):
        big = "{" + (" " * (self.mcp.MAX_MCP_LINE_BYTES + 128)) + "}\n"
        ping = json.dumps({"jsonrpc": "2.0", "id": 9, "method": "ping"}) + "\n"
        p = subprocess.run(
            [sys.executable, str(MCP_PATH), "--local"],
            input=big + ping,
            capture_output=True,
            text=True,
            check=True,
        )
        lines = [json.loads(line) for line in p.stdout.strip().splitlines()]
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0]["error"]["code"], -32600)
        self.assertEqual(lines[1]["id"], 9)
        self.assertEqual(lines[1]["result"], {})

    def test_no_local_and_no_auto_init_flags_override_env_and_config(self):
        parser = self.mcp.build_arg_parser()

        ns_default = parser.parse_args([])
        self.assertIsNone(ns_default.local)
        self.assertIsNone(ns_default.auto_init)

        ns_neg = parser.parse_args(["--no-local", "--no-auto-init"])
        self.assertIs(ns_neg.local, False)
        self.assertIs(ns_neg.auto_init, False)

        ns_last_neg = parser.parse_args(["--local", "--no-local", "--auto-init", "--no-auto-init"])
        self.assertIs(ns_last_neg.local, False)
        self.assertIs(ns_last_neg.auto_init, False)

        ns_last_pos = parser.parse_args(["--no-local", "--local", "--no-auto-init", "--auto-init"])
        self.assertIs(ns_last_pos.local, True)
        self.assertIs(ns_last_pos.auto_init, True)

        cli = self.mcp._get_cli_module()
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_p = Path(tmpdir) / "cfg.json"
            cfg_p.write_text(
                json.dumps({"local": True, "auto_init": True, "host": "user@10.0.0.9"}),
                encoding="utf-8",
            )
            env_patch = {"WIN_SSH_GUI_LOCAL": "1", "WIN_SSH_GUI_AUTO_INIT": "1"}
            with mock.patch.dict(os.environ, env_patch, clear=False):
                # Without flags, env/config enables local + auto_init
                self.mcp.configure_runtime(local=ns_default.local, auto_init=ns_default.auto_init, config=str(cfg_p))
                cfg_on = self.mcp._get_cached_config(cli)
                self.assertTrue(cfg_on["local"])
                self.assertTrue(cfg_on["auto_init"])

                # --no-local and --no-auto-init override both env and config.json
                self.mcp.configure_runtime(local=ns_neg.local, auto_init=ns_neg.auto_init, config=str(cfg_p))
                cfg_off = self.mcp._get_cached_config(cli)
                self.assertFalse(cfg_off["local"])
                self.assertFalse(cfg_off["auto_init"])

                # --local --no-auto-init prevents auto-init even when WIN_SSH_GUI_AUTO_INIT=1
                ns_loc_no_ai = parser.parse_args(["--local", "--no-auto-init"])
                self.mcp.configure_runtime(local=ns_loc_no_ai.local, auto_init=ns_loc_no_ai.auto_init, config=str(cfg_p), gui_port=18829)
                with mock.patch.object(cli, "cmd_init_local", side_effect=AssertionError("--no-auto-init must block auto-init")):
                    with mock.patch.object(cli, "send_request", return_value={"ok": False, "error_code": "not_initialized", "error": "missing token"}):
                        ok_res, _ = self.mcp.dispatch_tool("win_gui_ping", {})
                self.assertFalse(ok_res)

    def test_v320_wait_for_window_closed_schema_and_dispatch(self):
        tools_by_name = {t["name"]: t for t in self.mcp.TOOLS}
        wf_props = tools_by_name["win_gui_wait_for"]["inputSchema"]["properties"]
        self.assertIn("window_closed", wf_props)
        self.assertTrue(wf_props["window_closed"].get("description"))

        cli = self.mcp._get_cli_module()
        sent = []
        with mock.patch.object(cli, "send_request", side_effect=lambda _c, p, **kw: (sent.append(dict(p)), {"ok": True, "matched": True})[1]):
            ok1, _ = self.mcp.dispatch_tool("win_gui_wait_for", {"window_closed": "Save As", "timeout_ms": 3000})
            ok2, _ = self.mcp.dispatch_tool("win_gui_wait_for", {"window_closed": "Progress", "process": "msiexec", "exclude_title": "Main", "want_shot": True})
        self.assertTrue(ok1 and ok2)
        self.assertEqual(sent[0]["window_closed"], "Save As")
        self.assertEqual(sent[1]["window_closed"], "Progress")
        self.assertEqual(sent[1]["process"], "msiexec")
        self.assertEqual(sent[1]["exclude_title"], "Main")
        self.assertIs(sent[1]["want_shot"], True)

        for bad_args in (
            {"window_closed": 123},
            {"window_closed": True},
            {"window_closed": "   "},
        ):
            with self.subTest(bad_args=bad_args):
                ok_b, blocks = self.mcp.dispatch_tool("win_gui_wait_for", bad_args)
                self.assertFalse(ok_b)
                self.assertEqual(json.loads(blocks[0]["text"])["error_code"], "invalid_argument")

    def test_v320_coord_space_shot_mapping_bounds_layout_and_batch(self):
        tools_by_name = {t["name"]: t for t in self.mcp.TOOLS}
        for tname in ("win_gui_click", "win_gui_drag", "win_gui_scroll", "win_gui_batch"):
            cs_schema = tools_by_name[tname]["inputSchema"]["properties"].get("coord_space")
            self.assertIsInstance(cs_schema, dict, f"{tname} missing coord_space")
            self.assertEqual(cs_schema.get("enum"), ["screen", "shot"])
            self.assertTrue(cs_schema.get("description"))

        self.assertIn("no_shot_context", self.mcp.ERROR_HINTS)
        self.assertIn("no_shot_context", self.mcp._AUTO_INIT_NEVER_CODES)
        self.assertIn("coord_space='shot'", self.mcp.SERVER_INSTRUCTIONS)

        cli = self.mcp._get_cli_module()
        # 1. Fail closed with no_shot_context before any screenshot is cached
        with mock.patch.object(cli, "send_request", side_effect=AssertionError("must fail before send_request")):
            for tname, targs in (
                ("win_gui_click", {"x": 100, "y": 200, "coord_space": "shot"}),
                ("win_gui_drag", {"x1": 10, "y1": 20, "x2": 30, "y2": 40, "coord_space": "shot"}),
                ("win_gui_scroll", {"x": 50, "y": 60, "coord_space": "shot"}),
                ("win_gui_batch", {"coord_space": "shot", "steps": [{"action": "click", "x": 10, "y": 20}]}),
            ):
                with self.subTest(no_shot=tname):
                    ok_ns, blocks = self.mcp.dispatch_tool(tname, targs)
                    self.assertFalse(ok_ns)
                    meta = json.loads(blocks[0]["text"])
                    self.assertEqual(meta["error_code"], "no_shot_context")
                    self.assertIs(meta["retryable"], True)

        # 2. Failed shot with image must NOT populate cache
        b64 = base64.b64encode(b"\xff\xd8\xff\xd9").decode("ascii")
        failed_shot = {
            "ok": False,
            "error_code": "capture_failed",
            "image": {"format": "jpeg", "x": 0, "y": 0, "width": 100, "height": 100, "data_b64": b64},
        }
        with mock.patch.object(cli, "send_request", return_value=failed_shot):
            ok_fs, _ = self.mcp.dispatch_tool("win_gui_shot", {})
        self.assertFalse(ok_fs)
        ok_still_ns, blocks = self.mcp.dispatch_tool("win_gui_click", {"x": 10, "y": 10, "coord_space": "shot"})
        self.assertFalse(ok_still_ns)
        self.assertEqual(json.loads(blocks[0]["text"])["error_code"], "no_shot_context")

        # 3. Populate cache from multi-monitor negative-origin scaled shot (-1920, 120, 1920x1200 -> 1280x800, 1.5x)
        shot_resp = {
            "ok": True,
            "action": "shot",
            "layout_hash": "layout_v320_a",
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
        with mock.patch.object(cli, "send_request", return_value=shot_resp):
            ok_s, _ = self.mcp.dispatch_tool("win_gui_shot", {"max_width": 1280})
        self.assertTrue(ok_s)

        # 4. Unchanged shot keeps previous cached shot transform intact
        with mock.patch.object(cli, "send_request", return_value={"ok": True, "unchanged": True, "frame_hash": "0123456789abcdef"}):
            ok_u, _ = self.mcp.dispatch_tool("win_gui_shot", {"if_changed_from": "0123456789abcdef"})
        self.assertTrue(ok_u)

        # 5. click, drag, scroll map accurately, auto-attach expected_layout_hash, and respect explicit override
        sent = []
        with mock.patch.object(cli, "send_request", side_effect=lambda _c, p, **kw: (sent.append(dict(p)), {"ok": True})[1]):
            ok_c1, _ = self.mcp.dispatch_tool("win_gui_click", {"x": 640, "y": 400, "coord_space": "shot"})
            ok_c2, _ = self.mcp.dispatch_tool("win_gui_click", {"x": 0, "y": 0, "coord_space": "shot", "expected_layout_hash": "custom_hash"})
            ok_d, _ = self.mcp.dispatch_tool("win_gui_drag", {"x1": 100, "y1": 200, "x2": 1279, "y2": 799, "coord_space": "shot"})
            ok_sc, _ = self.mcp.dispatch_tool("win_gui_scroll", {"x": 200, "y": 100, "delta": -120, "coord_space": "shot"})
            ok_uia, _ = self.mcp.dispatch_tool("win_gui_click", {"uia_index": 3, "coord_space": "shot"})
        self.assertTrue(all((ok_c1, ok_c2, ok_d, ok_sc, ok_uia)))
        self.assertEqual((sent[0]["x"], sent[0]["y"]), (-960, 720))
        self.assertEqual(sent[0]["expected_layout_hash"], "layout_v320_a")
        self.assertNotIn("coord_space", sent[0])
        self.assertEqual((sent[1]["x"], sent[1]["y"]), (-1920, 120))
        self.assertEqual(sent[1]["expected_layout_hash"], "custom_hash")
        self.assertEqual((sent[2]["x1"], sent[2]["y1"], sent[2]["x2"], sent[2]["y2"]), (-1770, 420, -2, 1318))
        self.assertEqual(sent[2]["expected_layout_hash"], "layout_v320_a")
        self.assertEqual((sent[3]["x"], sent[3]["y"]), (-1620, 270))
        self.assertEqual(sent[3]["expected_layout_hash"], "layout_v320_a")
        self.assertEqual(sent[4]["uia_index"], 3)
        self.assertNotIn("x", sent[4])

        # 6. Out-of-bounds shot coordinates fail closed with point_off_screen; invalid coord_space -> invalid_argument
        with mock.patch.object(cli, "send_request", side_effect=AssertionError("invalid coord must not send")):
            for bad_x, bad_y in ((-1, 0), (0, -1), (1280, 100), (100, 800)):
                with self.subTest(oob=(bad_x, bad_y)):
                    ok_o, blocks = self.mcp.dispatch_tool("win_gui_click", {"x": bad_x, "y": bad_y, "coord_space": "shot"})
                    self.assertFalse(ok_o)
                    self.assertEqual(json.loads(blocks[0]["text"])["error_code"], "point_off_screen")
            for bad_cs in ("window", 123, True):
                with self.subTest(bad_cs=bad_cs):
                    ok_i, blocks = self.mcp.dispatch_tool("win_gui_click", {"x": 10, "y": 10, "coord_space": bad_cs})
                    self.assertFalse(ok_i)
                    self.assertEqual(json.loads(blocks[0]["text"])["error_code"], "invalid_argument")

        # 7. Batch top-level inheritance, per-step override, uia_index bypass, non-mutation & post-action want_shot cache refresh
        orig_steps = [
            {"action": "click", "x": 100, "y": 100},
            {"action": "click", "x": 500, "y": 600, "coord_space": "screen"},
            {"action": "drag", "x1": 10, "y1": 20, "x2": 30, "y2": 40},
            {"action": "scroll", "x": 40, "y": 50, "delta": -120},
            {"action": "click", "uia_index": 2},
            {"action": "type", "text": "ok"},
        ]
        new_shot_resp = {
            "ok": True,
            "action": "batch",
            "layout_hash": "layout_v320_b",
            "image": {
                "format": "jpeg",
                "bytes": 4,
                "x": 0,
                "y": 0,
                "width": 1000,
                "height": 500,
                "orig_width": 2000,
                "orig_height": 1000,
                "scale_x": 2.0,
                "scale_y": 2.0,
                "data_b64": b64,
            },
        }
        batch_sent = []
        with mock.patch.object(cli, "send_request", side_effect=lambda _c, p, **kw: (batch_sent.append(dict(p)), new_shot_resp)[1]):
            ok_b, _ = self.mcp.dispatch_tool("win_gui_batch", {"coord_space": "shot", "steps": orig_steps, "want_shot": True})
        self.assertTrue(ok_b)
        # Caller's steps were not mutated
        self.assertEqual(orig_steps[0]["x"], 100)
        self.assertEqual(orig_steps[1]["coord_space"], "screen")
        sent_steps = batch_sent[0]["steps"]
        self.assertEqual((sent_steps[0]["x"], sent_steps[0]["y"]), (-1770, 270))
        self.assertEqual((sent_steps[1]["x"], sent_steps[1]["y"]), (500, 600))
        self.assertNotIn("coord_space", sent_steps[1])
        self.assertEqual((sent_steps[2]["x1"], sent_steps[2]["y1"], sent_steps[2]["x2"], sent_steps[2]["y2"]), (-1905, 150, -1875, 180))
        self.assertEqual((sent_steps[3]["x"], sent_steps[3]["y"]), (-1860, 195))
        self.assertEqual(sent_steps[4]["uia_index"], 2)
        self.assertEqual(batch_sent[0]["expected_layout_hash"], "layout_v320_a")

        # Next click automatically uses the refreshed 2.0x post-action shot cache
        next_sent = []
        with mock.patch.object(cli, "send_request", side_effect=lambda _c, p, **kw: (next_sent.append(dict(p)), {"ok": True})[1]):
            ok_next, _ = self.mcp.dispatch_tool("win_gui_click", {"x": 250, "y": 150, "coord_space": "shot"})
        self.assertTrue(ok_next)
        self.assertEqual((next_sent[0]["x"], next_sent[0]["y"]), (500, 300))
        self.assertEqual(next_sent[0]["expected_layout_hash"], "layout_v320_b")

    def test_v330_batch_key_keys_alias_normalization_mcp_and_recipes(self):
        cli = self.mcp._get_cli_module()
        orig_steps = [
            {"action": "key", "key": "Ctrl+t"},
            {"action": "key", "keys": "Ctrl+Shift+T", "wait_ms": 120},
            {"action": "key", "combo": "Enter", "key": "Esc"},
            {"action": "key", "combo": "   ", "keys": "Alt+F4"},
            {"action": "key", "key": 42},
        ]
        sent = []
        with mock.patch.object(cli, "send_request", side_effect=lambda _c, p, **kw: (sent.append(dict(p)), {"ok": True})[1]):
            ok, _ = self.mcp.dispatch_tool("win_gui_batch", {"steps": orig_steps})
        self.assertTrue(ok)
        # Caller input must not be mutated
        self.assertIn("key", orig_steps[0])
        self.assertNotIn("combo", orig_steps[0])
        self.assertEqual(sent[0]["steps"], [
            {"action": "key", "combo": "Ctrl+t"},
            {"action": "key", "combo": "Ctrl+Shift+T", "wait_ms": 120},
            {"action": "key", "combo": "Enter", "key": "Esc"},
            {"action": "key", "combo": "Alt+F4"},
            {"action": "key", "key": 42},
        ])

        # Also works in --recipes dry_run / run compilation
        with tempfile.TemporaryDirectory() as rdir:
            self.mcp.configure_runtime(recipes=True, recipes_dir=rdir, targets="")
            ok_s, _ = self.mcp.dispatch_tool("win_gui_recipe", {
                "mode": "save",
                "name": "open_tab",
                "steps": [{"action": "key", "key": "{hotkey}"}],
                "params": {"hotkey": "Ctrl+t"},
            })
            self.assertTrue(ok_s)
            ok_r, blocks = self.mcp.dispatch_tool("win_gui_recipe", {
                "mode": "run",
                "name": "open_tab",
                "dry_run": True,
            })
            self.assertTrue(ok_r)
            data = json.loads(blocks[0]["text"])
            self.assertEqual(data["batch"]["steps"], [{"action": "key", "combo": "Ctrl+t"}])

    def test_v330_targets_zero_overhead_when_omitted(self):
        env_clean = {k: v for k, v in os.environ.items() if k != "WIN_SSH_GUI_TARGETS"}
        reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "win_gui_targets", "arguments": {}}}),
        ]) + "\n"
        p_full = subprocess.run([sys.executable, str(MCP_PATH)], input=reqs, capture_output=True, text=True, env=env_clean, check=True)
        lines_full = [json.loads(l) for l in p_full.stdout.strip().splitlines()]
        tools_full = lines_full[1]["result"]["tools"]
        instr_full = lines_full[0]["result"]["instructions"]
        self.assertEqual(len(tools_full), 14)
        self.assertEqual(tools_full, self.mcp.TOOLS)
        full_chars = len(json.dumps(tools_full, separators=(",", ":"))) + len(instr_full)
        self.assertEqual(full_chars, 15299)
        for t in tools_full:
            self.assertNotIn("target", t["inputSchema"].get("properties", {}))
            self.assertNotEqual(t["name"], "win_gui_targets")
        # Calling win_gui_targets when --targets is off fails with JSON-RPC -32602
        self.assertEqual(lines_full[2]["error"]["code"], -32602)

        # Core profile also byte-identical without --targets (7,840 chars)
        p_core = subprocess.run([sys.executable, str(MCP_PATH), "--profile", "core"], input=reqs, capture_output=True, text=True, env=env_clean, check=True)
        lines_core = [json.loads(l) for l in p_core.stdout.strip().splitlines()]
        tools_core = lines_core[1]["result"]["tools"]
        core_chars = len(json.dumps(tools_core, separators=(",", ":"))) + len(lines_core[0]["result"]["instructions"])
        self.assertEqual(len(tools_core), 7)
        self.assertEqual(core_chars, 7840)

        # Explicitly passing target= when --targets is off fails closed with unknown_target
        cli = self.mcp._get_cli_module()
        with mock.patch.object(cli, "send_request", side_effect=AssertionError("must fail closed")):
            ok_u, blocks = self.mcp.dispatch_tool("win_gui_ping", {"target": "rtx"})
        self.assertFalse(ok_u)
        self.assertEqual(json.loads(blocks[0]["text"])["error_code"], "unknown_target")

    def test_v330_targets_schema_glama_a_profiles_policy_and_list_tool(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            base_cfg = Path(tmpdir) / "laptop.json"
            base_cfg.write_text(json.dumps({
                "host": "79601@127.0.0.1",
                "ssh_port": "2224",
                "gui_port": 18799,
                "task_name": "HOH-Home-Laptop-GUI",
            }), encoding="utf-8")

            targets_file = Path(tmpdir) / "targets.json"
            targets_file.write_text(json.dumps({
                "default": "rtx",
                "rtx": {
                    "host": "127.0.0.1",
                    "user": "hustlePC",
                    "port": 2223,
                    "identity": "~/.ssh/id_ed25519_rtx",
                    "description": "Home RTX desktop",
                },
                "laptop": {
                    "config": "laptop.json",
                    "description": "Personal laptop",
                },
                "local-vm": {
                    "local": True,
                    "port": 18811,
                    "auto_init": True,
                },
            }), encoding="utf-8")

            # Verify via WIN_SSH_GUI_TARGETS env var too
            with mock.patch.dict(os.environ, {"WIN_SSH_GUI_TARGETS": str(targets_file)}, clear=False):
                self.mcp.configure_runtime(profile="full", read_only=False, recipes=False, disable_tools=set(), targets=None)
                tools_full = self.mcp.get_active_tools()
                self.assertEqual(len(tools_full), 15)
                names = [t["name"] for t in tools_full]
                self.assertIn("win_gui_targets", names)
                for t in tools_full:
                    self.assertTrue(t.get("title"))
                    props = t["inputSchema"].get("properties", {})
                    for p_name, p_schema in props.items():
                        self.assertTrue(p_schema.get("description"), f"{t['name']}.{p_name} missing description")
                    if t["name"] == "win_gui_targets":
                        self.assertNotIn("target", props)
                        self.assertIn("outputSchema", t)
                    else:
                        self.assertIn("target", props)
                        self.assertEqual(props["target"]["enum"], ["rtx", "laptop", "local-vm"])
                        self.assertIn("rtx", props["target"]["description"])

                # Global TOOLS constant must remain completely unmutated
                for base_tool in self.mcp.TOOLS:
                    self.assertNotIn("target", base_tool["inputSchema"].get("properties", {}))

                # Call win_gui_targets and verify structuredContent + no secret leakage
                ok_t, blocks_t = self.mcp.dispatch_tool("win_gui_targets", {})
                self.assertTrue(ok_t)
                res_t = self.mcp.build_tool_call_result("win_gui_targets", ok_t, blocks_t)
                self.assertIn("structuredContent", res_t)
                sc = res_t["structuredContent"]
                self.assertEqual(sc["default"], "rtx")
                self.assertEqual(sc["count"], 3)
                by_name = {item["name"]: item for item in sc["targets"]}
                self.assertEqual(by_name["rtx"]["host"], "hustlePC@127.0.0.1")
                self.assertEqual(by_name["rtx"]["ssh_port"], 2223)
                self.assertTrue(by_name["rtx"]["default"])
                self.assertEqual(by_name["rtx"]["description"], "Home RTX desktop")
                self.assertNotIn("key", by_name["rtx"])
                self.assertEqual(by_name["laptop"]["host"], "79601@127.0.0.1")
                self.assertEqual(by_name["laptop"]["ssh_port"], 2224)
                self.assertEqual(by_name["local-vm"]["mode"], "local")
                self.assertEqual(by_name["local-vm"]["gui_port"], 18811)

            # Profile core + read-only + recipes + disable-tools interactions
            self.mcp.configure_runtime(profile="core", targets=str(targets_file))
            self.assertEqual(len(self.mcp.get_active_tools()), 8)

            self.mcp.configure_runtime(profile="full", read_only=True, targets=str(targets_file))
            ro_names = {t["name"] for t in self.mcp.get_active_tools()}
            self.assertEqual(ro_names, {"win_gui_ping", "win_gui_status", "win_gui_shot", "win_gui_uia", "win_gui_wait_for", "win_gui_targets"})

            self.mcp.configure_runtime(profile="full", recipes=True, targets=str(targets_file))
            rec_tools = {t["name"]: t for t in self.mcp.get_active_tools()}
            self.assertEqual(len(rec_tools), 16)
            self.assertIn("target", rec_tools["win_gui_recipe"]["inputSchema"]["properties"])
            self.assertNotIn("target", self.mcp.RECIPE_TOOL["inputSchema"]["properties"])

            self.mcp.configure_runtime(profile="full", disable_tools="win_gui_targets", targets=str(targets_file))
            self.assertEqual(len(self.mcp.get_active_tools()), 14)
            ok_dis, b_dis = self.mcp.dispatch_tool("win_gui_targets", {})
            self.assertFalse(ok_dis)
            self.assertEqual(json.loads(b_dis[0]["text"])["error_code"], "tool_disabled")

            # Nested {"targets": {...}} layout without explicit "default" defaults to first key
            nested_file = Path(tmpdir) / "nested.json"
            nested_file.write_text(json.dumps({
                "targets": {
                    "first": {"local": True, "gui_port": 18812},
                    "second": {"host": "u@10.0.0.2"},
                }
            }), encoding="utf-8")
            self.mcp.configure_runtime(targets=str(nested_file))
            ok_n, b_n = self.mcp.dispatch_tool("win_gui_targets", {})
            self.assertTrue(ok_n)
            self.assertEqual(json.loads(b_n[0]["text"])["default"], "first")

    def test_v330_targets_live_routing_isolated_clients_and_isolated_shot_meta(self):
        tok_a = "1" * 48
        tok_b = "2" * 48
        b64 = base64.b64encode(b"\xff\xd8\xff\xd9").decode("ascii")

        def make_handler(label, x0, y0, w, h, ow, oh, sx, sy, lhash):
            def _h(req):
                act = req.get("action")
                if act == "shot":
                    return {
                        "ok": True,
                        "action": "shot",
                        "machine": label,
                        "layout_hash": lhash,
                        "image": {
                            "format": "jpeg",
                            "bytes": 4,
                            "x": x0,
                            "y": y0,
                            "width": w,
                            "height": h,
                            "orig_width": ow,
                            "orig_height": oh,
                            "scale_x": sx,
                            "scale_y": sy,
                            "data_b64": b64,
                        },
                    }
                return {"ok": True, "action": act, "machine": label, "layout_hash": lhash, "echo": dict(req)}
            return _h

        with tempfile.TemporaryDirectory() as tmpdir:
            tok_a_p = Path(tmpdir) / "alpha.token"
            tok_b_p = Path(tmpdir) / "beta.token"
            tok_a_p.write_text(tok_a + "\n", encoding="utf-8")
            tok_b_p.write_text(tok_b + "\n", encoding="utf-8")

            with MockLocalListener(tok_a, handler=make_handler("alpha", 0, 0, 960, 540, 1920, 1080, 2.0, 2.0, "hash_alpha")) as srv_a:
                with MockLocalListener(tok_b, handler=make_handler("beta", -2560, 100, 1280, 720, 2560, 1440, 2.0, 2.0, "hash_beta")) as srv_b:
                    targets_file = Path(tmpdir) / "targets.json"
                    targets_file.write_text(json.dumps({
                        "default": "alpha",
                        "alpha": {"local": True, "gui_port": srv_a.port, "token_file": str(tok_a_p)},
                        "beta": {"local": True, "gui_port": srv_b.port, "token_file": str(tok_b_p)},
                    }), encoding="utf-8")
                    self.mcp.configure_runtime(targets=str(targets_file))

                    # 1. Default target (omitted) routes to alpha; explicit beta routes to beta
                    ok1, b1 = self.mcp.dispatch_tool("win_gui_ping", {})
                    ok2, b2 = self.mcp.dispatch_tool("win_gui_ping", {"target": "beta"})
                    ok3, b3 = self.mcp.dispatch_tool("win_gui_status", {"target": "alpha"})
                    ok4, b4 = self.mcp.dispatch_tool("win_gui_click_uia", {"target": "beta", "query": "OK"})
                    self.assertTrue(all((ok1, ok2, ok3, ok4)))
                    self.assertEqual((json.loads(b1[0]["text"])["machine"], json.loads(b1[0]["text"])["target"]), ("alpha", "alpha"))
                    self.assertEqual((json.loads(b2[0]["text"])["machine"], json.loads(b2[0]["text"])["target"]), ("beta", "beta"))
                    self.assertEqual(json.loads(b3[0]["text"])["machine"], "alpha")
                    self.assertEqual(json.loads(b4[0]["text"])["machine"], "beta")

                    # 2. Shot on alpha populates ONLY alpha's shot_meta; beta still has no_shot_context!
                    ok_sa, _ = self.mcp.dispatch_tool("win_gui_shot", {"target": "alpha"})
                    self.assertTrue(ok_sa)
                    ok_cb_no, blocks_cb_no = self.mcp.dispatch_tool("win_gui_click", {"target": "beta", "x": 100, "y": 100, "coord_space": "shot"})
                    self.assertFalse(ok_cb_no)
                    self.assertEqual(json.loads(blocks_cb_no[0]["text"])["error_code"], "no_shot_context")

                    # 3. Shot on beta populates ONLY beta's shot_meta without clobbering alpha!
                    ok_sb, _ = self.mcp.dispatch_tool("win_gui_shot", {"target": "beta"})
                    self.assertTrue(ok_sb)

                    ok_ca, blocks_ca = self.mcp.dispatch_tool("win_gui_click", {"target": "alpha", "x": 100, "y": 50, "coord_space": "shot"})
                    ok_cb, blocks_cb = self.mcp.dispatch_tool("win_gui_batch", {
                        "target": "beta",
                        "coord_space": "shot",
                        "steps": [
                            {"action": "click", "x": 100, "y": 50},
                            {"action": "key", "key": "Ctrl+t"},
                        ],
                    })
                    self.assertTrue(ok_ca and ok_cb)
                    ca_echo = json.loads(blocks_ca[0]["text"])["echo"]
                    cb_echo = json.loads(blocks_cb[0]["text"])["echo"]
                    self.assertEqual((ca_echo["x"], ca_echo["y"], ca_echo["expected_layout_hash"]), (200, 100, "hash_alpha"))
                    self.assertEqual(cb_echo["expected_layout_hash"], "hash_beta")
                    self.assertEqual((cb_echo["steps"][0]["x"], cb_echo["steps"][0]["y"]), (-2360, 200))
                    self.assertEqual(cb_echo["steps"][1], {"action": "key", "combo": "Ctrl+t"})

                    # 4. Isolated PersistentClient per target: both kept single keep-alive TCP connection!
                    self.assertEqual(srv_a.accept_count, 1)
                    self.assertEqual(srv_b.accept_count, 1)

                    # 5. Fail-closed unknown_target & invalid target types
                    for bad_t in ("gamma", "", " alpha ", "../alpha"):
                        with self.subTest(unknown_target=bad_t):
                            ok_u, blocks_u = self.mcp.dispatch_tool("win_gui_ping", {"target": bad_t})
                            self.assertFalse(ok_u)
                            meta_u = json.loads(blocks_u[0]["text"])
                            self.assertEqual(meta_u["error_code"], "unknown_target")
                            self.assertIs(meta_u["retryable"], False)
                    for bad_type in (123, True, ["alpha"]):
                        with self.subTest(bad_type=bad_type):
                            ok_bt, blocks_bt = self.mcp.dispatch_tool("win_gui_ping", {"target": bad_type})
                            self.assertFalse(ok_bt)
                            self.assertEqual(json.loads(blocks_bt[0]["text"])["error_code"], "invalid_argument")

    def test_v330_targets_rejects_path_traversal_symlinks_and_malformed_configs_on_startup(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            td = Path(tmpdir)

            # 1. Path traversal and empty --targets rejected on CLI startup (exit code 2)
            for bad_arg in ("", "../targets.json", "sub/../../targets.json", r"..\targets.json"):
                with self.subTest(cli_bad_targets=bad_arg):
                    p = subprocess.run(
                        [sys.executable, str(MCP_PATH), "--targets", bad_arg],
                        input="",
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(p.returncode, 2)
                    self.assertTrue(p.stderr.strip())

            # 2. Malformed JSON / schema / path-traversal / option-injection configs fail closed
            bad_configs = {
                "not_json": "{broken",
                "not_object": "[]",
                "empty_obj": "{}",
                "unknown_default": json.dumps({"default": "missing", "a": {"local": True}}),
                "non_str_default": json.dumps({"default": 1, "a": {"local": True}}),
                "bad_target_name_traversal": json.dumps({"../evil": {"local": True}}),
                "bad_target_name_space": json.dumps({"bad name": {"local": True}}),
                "unknown_field": json.dumps({"a": {"local": True, "bogus": 1}}),
                "missing_host_ssh": json.dumps({"a": {"port": 2222}}),
                "host_opt_inject": json.dumps({"a": {"host": "-oProxyCommand=id"}}),
                "user_opt_inject": json.dumps({"a": {"host": "127.0.0.1", "user": "-oBad"}}),
                "identity_traversal": json.dumps({"a": {"host": "u@127.0.0.1", "identity": "../secret.key"}}),
                "identity_opt_inject": json.dumps({"a": {"host": "u@127.0.0.1", "identity": "-oBad"}}),
                "local_dir_traversal": json.dumps({"a": {"local": True, "local_dir": "/tmp/../etc"}}),
                "token_file_traversal": json.dumps({"a": {"local": True, "token_file": "../tok"}}),
                "config_traversal": json.dumps({"a": {"config": "../other.json"}}),
                "bad_port_bool": json.dumps({"a": {"host": "u@127.0.0.1", "port": True}}),
                "bad_port_range": json.dumps({"a": {"host": "u@127.0.0.1", "port": 70000}}),
                "bad_local_type": json.dumps({"a": {"local": "true"}}),
                "conflict_ports": json.dumps({"a": {"host": "u@127.0.0.1", "port": 2222, "ssh_port": 2223}}),
                "conflict_user_host": json.dumps({"a": {"host": "alice@127.0.0.1", "user": "bob"}}),
                "bad_control_persist": json.dumps({"a": {"host": "u@127.0.0.1", "control_persist": "-oBad"}}),
            }
            for case_name, content in bad_configs.items():
                with self.subTest(bad_config=case_name):
                    fp = td / f"{case_name}.json"
                    fp.write_text(content, encoding="utf-8")
                    with self.assertRaises(ValueError):
                        self.mcp.configure_runtime(targets=str(fp))

            # Startup subprocess check on a malformed config returns exit code 2
            malformed_p = td / "not_json.json"
            proc = subprocess.run(
                [sys.executable, str(MCP_PATH), "--targets", str(malformed_p)],
                input="",
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 2)
            self.assertIn("error:", proc.stderr.lower())

            # 3. Symlink targets file refused on startup (where platform supports symlinks)
            real_t = td / "real.json"
            real_t.write_text(json.dumps({"a": {"local": True}}), encoding="utf-8")
            sym_t = td / "link.json"
            try:
                os.symlink(str(real_t), str(sym_t))
                symlink_created = True
            except (OSError, NotImplementedError):
                symlink_created = False
            if symlink_created:
                with self.assertRaises(ValueError):
                    self.mcp.configure_runtime(targets=str(sym_t))

    def test_v340_compact_som_json_diet_and_core_annotate_max_40(self):
        tools_by_name = {t["name"]: t for t in self.mcp.TOOLS}
        shot_props = tools_by_name["win_gui_shot"]["inputSchema"]["properties"]
        self.assertIn("annotate_max", shot_props)
        self.assertEqual(shot_props["annotate_max"]["minimum"], 1)
        self.assertTrue(shot_props["annotate_max"].get("description"))

        # Build a realistic 60-element Paint/Save-Dialog annotated shot (35 interactive + 25 Text)
        raw_elements = []
        for i in range(1, 61):
            role = "Text" if i <= 25 else "Button"
            raw_elements.append({
                "index": i,
                "role": role,
                "name": f"Control {i}",
                "id": "" if i % 2 == 0 else f"btn_{i}",
                "enabled": False if i == 30 else True,
                "rect": [100 + i * 10, 200, 80, 28],
                "center": [140 + i * 10, 214],
                "value": "",
                "access_key": "",
                "accelerator_key": "Ctrl+S" if i == 26 else "",
            })
        b64 = base64.b64encode(b"\xff\xd8\xff\xd9").decode("ascii")
        agent_resp = {
            "ok": True,
            "action": "shot",
            "locked": False,
            "annotated": True,
            "annotation_id": "beef1234",
            "layout_hash": "0123456789ab",
            "elements": raw_elements,
            "screen": {
                "width": 2560,
                "height": 1440,
                "active_window": "Paint",
                "active_process": "mspaint",
                "in_menu_mode": False,
                "in_popup_menu": False,
                "active_window_on_current_desktop": True,
            },
            "image": {
                "format": "jpeg",
                "bytes": 4,
                "x": 0,
                "y": 0,
                "width": 1280,
                "height": 720,
                "orig_width": 2560,
                "orig_height": 1440,
                "scale_x": 2.0,
                "scale_y": 2.0,
                "frame_hash": "fedcba9876543210",
                "data_b64": b64,
            },
        }
        legacy_chars = len(json.dumps({k: v for k, v in agent_resp.items() if k != "image"}, ensure_ascii=False))

        cli = self.mcp._get_cli_module()
        sent = []
        self.mcp.configure_runtime(profile="core")
        with mock.patch.object(cli, "send_request", side_effect=lambda _c, p, **kw: (sent.append(dict(p)), agent_resp)[1]):
            ok, blocks = self.mcp.dispatch_tool("win_gui_shot", {"active_window": True, "annotate": True})
            ok_custom, _ = self.mcp.dispatch_tool("win_gui_shot", {"annotate": True, "annotate_max": 25})
        self.assertTrue(ok and ok_custom)
        self.assertEqual(sent[0]["annotate_max"], 40)
        self.assertEqual(sent[1]["annotate_max"], 25)

        raw_text = blocks[0]["text"]
        # Compact JSON separators (no spaced key-value punctuation)
        self.assertNotIn('": ', raw_text)
        self.assertNotIn('", "', raw_text)
        # Significant payload reduction (>= 60% chars saved vs legacy spaced 60-element JSON)
        reduction = 1.0 - (len(raw_text) / float(legacy_chars))
        self.assertGreaterEqual(reduction, 0.60, f"Expected >=60% SoM JSON reduction, got {reduction:.1%}")

        meta = json.loads(raw_text)
        self.assertEqual(len(meta["elements"]), 40)
        # All 35 interactive buttons prioritized ahead of decorative Text nodes
        btn_count = sum(1 for e in meta["elements"] if e["role"] == "Button")
        self.assertEqual(btn_count, 35)
        for el in meta["elements"]:
            self.assertNotIn("center", el)
            if el["index"] == 30:
                self.assertIs(el["enabled"], False)
            else:
                self.assertNotIn("enabled", el)
            if el["index"] % 2 == 0:
                self.assertNotIn("id", el)
            else:
                self.assertEqual(el["id"], f"btn_{el['index']}")
            self.assertNotIn("value", el)
            self.assertNotIn("access_key", el)
            if el["index"] == 26:
                self.assertEqual(el["accelerator_key"], "Ctrl+S")
            else:
                self.assertNotIn("accelerator_key", el)
        # Preserve shot_meta & active_window/active_process while trimming noisy defaults
        self.assertEqual(meta["shot_rect"], [0, 0, 2560, 1440])
        self.assertEqual(meta["shot_size"], [1280, 720])
        self.assertEqual(meta["annotation_id"], "beef1234")
        self.assertNotIn("locked", meta)
        self.assertEqual(meta["screen"]["active_process"], "mspaint")
        self.assertNotIn("in_menu_mode", meta["screen"])
        self.assertNotIn("in_popup_menu", meta["screen"])
        self.assertNotIn("active_window_on_current_desktop", meta["screen"])

        # Full profile keeps default annotate_max=60; invalid annotate_max fails closed
        self.mcp.configure_runtime(profile="full")
        sent_full = []
        with mock.patch.object(cli, "send_request", side_effect=lambda _c, p, **kw: (sent_full.append(dict(p)), {"ok": True})[1]):
            ok_f, _ = self.mcp.dispatch_tool("win_gui_shot", {"annotate": True})
        self.assertTrue(ok_f)
        self.assertEqual(sent_full[0]["annotate_max"], 60)
        for bad_am in (0, -5, 301, True, "40"):
            with self.subTest(bad_annotate_max=bad_am):
                ok_b, b_b = self.mcp.dispatch_tool("win_gui_shot", {"annotate": True, "annotate_max": bad_am})
                self.assertFalse(ok_b)
                self.assertEqual(json.loads(b_b[0]["text"])["error_code"], "invalid_argument")

    def test_v340_batch_drag_fail_closed_in_screen_and_shot_and_core_legend(self):
        self.mcp.configure_runtime(profile="core")
        core_by_name = {t["name"]: t for t in self.mcp.get_active_tools()}
        batch_desc = core_by_name["win_gui_batch"]["description"]
        for tok in ("drag:{x1,y1,x2,y2}", "scroll:{x,y,delta}", "key:{combo}"):
            self.assertIn(tok, batch_desc)

        cli = self.mcp._get_cli_module()
        # Populate shot cache so coord_space="shot" reaches drag validation too
        b64 = base64.b64encode(b"\xff\xd8\xff\xd9").decode("ascii")
        with mock.patch.object(cli, "send_request", return_value={
            "ok": True,
            "action": "shot",
            "layout_hash": "hash_drag",
            "image": {"format": "jpeg", "bytes": 4, "x": 0, "y": 0, "width": 1000, "height": 500, "orig_width": 2000, "orig_height": 1000, "scale_x": 2.0, "scale_y": 2.0, "data_b64": b64},
        }):
            self.assertTrue(self.mcp.dispatch_tool("win_gui_shot", {})[0])

        bad_drag_steps = [
            {"action": "drag"},
            {"action": "drag", "from_x": 10, "from_y": 20, "to_x": 100, "to_y": 200},
            {"action": "drag", "x1": 10, "y1": 20, "x2": 100},
            {"action": "drag", "x1": None, "y1": 20, "x2": 100, "y2": 200},
            {"action": "drag", "x1": True, "y1": 20, "x2": 100, "y2": 200},
            {"action": "drag", "x1": "10", "y1": 20, "x2": 100, "y2": 200},
            {"action": "drag", "x1": 10.5, "y1": 20, "x2": 100, "y2": 200},
        ]
        with mock.patch.object(cli, "send_request", side_effect=AssertionError("invalid drag must fail closed")):
            for cs in ("screen", "shot"):
                for st in bad_drag_steps:
                    with self.subTest(coord_space=cs, step=st):
                        ok, blocks = self.mcp.dispatch_tool("win_gui_batch", {"coord_space": cs, "steps": [st]})
                        self.assertFalse(ok)
                        self.assertEqual(json.loads(blocks[0]["text"])["error_code"], "invalid_argument")

        # Valid integer drag passes cleanly in both screen and shot modes
        sent = []
        with mock.patch.object(cli, "send_request", side_effect=lambda _c, p, **kw: (sent.append(dict(p)), {"ok": True})[1]):
            ok_scr, _ = self.mcp.dispatch_tool("win_gui_batch", {"coord_space": "screen", "steps": [{"action": "drag", "x1": 10, "y1": 20, "x2": 300, "y2": 400}]})
            ok_sh, _ = self.mcp.dispatch_tool("win_gui_batch", {"coord_space": "shot", "steps": [{"action": "drag", "x1": 10, "y1": 20, "x2": 300, "y2": 400}]})
        self.assertTrue(ok_scr and ok_sh)
        self.assertEqual((sent[0]["steps"][0]["x1"], sent[0]["steps"][0]["y2"]), (10, 400))
        self.assertEqual((sent[1]["steps"][0]["x1"], sent[1]["steps"][0]["y2"]), (20, 800))

    def test_v340_action_response_diet_and_non_editable_type_warning(self):
        cli = self.mcp._get_cli_module()
        # Non-editable controls emit compact warning; editable controls do not
        for role in ("Button", "MenuItem", "TabItem"):
            with self.subTest(non_editable=role):
                resp = {
                    "ok": True,
                    "action": "type",
                    "locked": False,
                    "matched": {"index": 28, "role": role, "name": "One", "id": "", "enabled": True, "rect": [10, 20, 40, 30], "center": [30, 35]},
                    "screen": {
                        "active_window": "Калькулятор",
                        "active_process": "CalculatorApp",
                        "in_menu_mode": False,
                        "in_popup_menu": False,
                        "active_window_on_current_desktop": True,
                    },
                }
                with mock.patch.object(cli, "send_request", return_value=resp):
                    ok, blocks = self.mcp.dispatch_tool("win_gui_type", {"text": "17", "uia_index": 28})
                self.assertTrue(ok)
                meta = json.loads(blocks[0]["text"])
                self.assertEqual(meta["warning"], f"uia_index matched non-editable role={role}")
                self.assertNotIn("locked", meta)
                self.assertNotIn("center", meta["matched"])
                self.assertNotIn("enabled", meta["matched"])
                self.assertNotIn("id", meta["matched"])
                self.assertEqual(meta["screen"]["active_window"], "Калькулятор")
                self.assertNotIn("in_menu_mode", meta["screen"])
                self.assertNotIn("in_popup_menu", meta["screen"])
                self.assertNotIn("active_window_on_current_desktop", meta["screen"])

        for role in ("Edit", "Document", "ComboBox", "Spinner"):
            with self.subTest(editable=role):
                resp = {
                    "ok": True,
                    "action": "type",
                    "matched": {"index": 5, "role": role, "name": "Input", "rect": [0, 0, 200, 30]},
                }
                with mock.patch.object(cli, "send_request", return_value=resp):
                    ok, blocks = self.mcp.dispatch_tool("win_gui_type", {"text": "hello", "uia_index": 5})
                self.assertTrue(ok)
                self.assertNotIn("warning", json.loads(blocks[0]["text"]))

        # Non-default booleans (locked=True, in_menu_mode=True, active_window_on_current_desktop=False) & ping/status locked are preserved
        non_default_resp = {
            "ok": True,
            "action": "click",
            "locked": True,
            "screen": {
                "active_window": "Menu",
                "active_process": "explorer",
                "in_menu_mode": True,
                "in_popup_menu": True,
                "active_window_on_current_desktop": False,
            },
        }
        with mock.patch.object(cli, "send_request", return_value=non_default_resp):
            _, blocks_nd = self.mcp.dispatch_tool("win_gui_click", {"x": 10, "y": 20})
        nd = json.loads(blocks_nd[0]["text"])
        self.assertIs(nd["locked"], True)
        self.assertIs(nd["screen"]["in_menu_mode"], True)
        self.assertIs(nd["screen"]["in_popup_menu"], True)
        self.assertIs(nd["screen"]["active_window_on_current_desktop"], False)

        with mock.patch.object(cli, "send_request", return_value={"ok": True, "action": "ping", "locked": False}):
            _, blocks_p = self.mcp.dispatch_tool("win_gui_ping", {})
        self.assertIs(json.loads(blocks_p[0]["text"])["locked"], False)

    def test_v340_uia_index_minimum_1_and_window_not_found_open_windows(self):
        # Schema minimum: 1 on all MCP tools that expose uia_index
        uia_index_tools = []
        for t in self.mcp.TOOLS:
            props = t["inputSchema"].get("properties", {})
            if "uia_index" in props:
                uia_index_tools.append(t["name"])
                self.assertEqual(props["uia_index"]["minimum"], 1, f"{t['name']}.uia_index must have minimum=1")
        self.assertEqual(set(uia_index_tools), {"win_gui_click", "win_gui_type"})

        cli = self.mcp._get_cli_module()
        with mock.patch.object(cli, "send_request", side_effect=AssertionError("uia_index < 1 must fail closed")):
            for tool_name, bad_args in (
                ("win_gui_click", {"uia_index": 0}),
                ("win_gui_click", {"uia_index": 0, "x": 100, "y": 100}),
                ("win_gui_click", {"uia_index": -1}),
                ("win_gui_type", {"text": "hi", "uia_index": 0}),
                ("win_gui_type", {"text": "hi", "uia_index": -2}),
            ):
                with self.subTest(tool=tool_name, args=bad_args):
                    ok, blocks = self.mcp.dispatch_tool(tool_name, bad_args)
                    self.assertFalse(ok)
                    self.assertEqual(json.loads(blocks[0]["text"])["error_code"], "invalid_argument")

        # Localized window_not_found preserves open_windows list & retryable hint
        wnf_resp = {
            "ok": False,
            "action": "focus",
            "error_code": "window_not_found",
            "error": "Window not found",
            "open_windows": ["Калькулятор", "Безымянный - Блокнот"],
        }
        with mock.patch.object(cli, "send_request", return_value=wnf_resp):
            ok_f, blocks_f = self.mcp.dispatch_tool("win_gui_focus", {"query": "Calculator"})
        self.assertFalse(ok_f)
        meta_f = json.loads(blocks_f[0]["text"])
        self.assertEqual(meta_f["error_code"], "window_not_found")
        self.assertEqual(meta_f["open_windows"], ["Калькулятор", "Безымянный - Блокнот"])
        self.assertIn("open_windows", meta_f["hint"])
        self.assertIs(meta_f["retryable"], True)

    def test_v340_batch_click_uia_with_uia_index_normalizes_to_click(self):
        cli = self.mcp._get_cli_module()
        orig_steps = [
            {"action": "click_uia", "uia_index": 28, "annotation_id": "a1b2c3d4"},
            {"action": "click_uia", "query": "   ", "uia_index": 7},
            {"action": "click_uia", "query": "Save", "uia_index": 9},
            {"action": "click_uia", "query": "OK"},
        ]
        sent = []
        with mock.patch.object(cli, "send_request", side_effect=lambda _c, p, **kw: (sent.append(dict(p)), {"ok": True})[1]):
            ok, _ = self.mcp.dispatch_tool("win_gui_batch", {"steps": orig_steps})
        self.assertTrue(ok)
        # Caller steps must not be mutated
        self.assertEqual(orig_steps[0]["action"], "click_uia")
        self.assertEqual(sent[0]["steps"], [
            {"action": "click", "uia_index": 28, "annotation_id": "a1b2c3d4"},
            {"action": "click", "uia_index": 7},
            {"action": "click_uia", "query": "Save", "uia_index": 9},
            {"action": "click_uia", "query": "OK"},
        ])

        # CLI normalize_batch_steps matches the same rule
        self.assertEqual(cli.normalize_batch_steps(orig_steps), sent[0]["steps"])

        # Policy guardrail: --disable-tools win_gui_click still blocks click_uia+uia_index fail-closed
        self.mcp.configure_runtime(read_only=False, disable_tools="win_gui_click")
        with mock.patch.object(cli, "send_request", side_effect=AssertionError("blocked step must not send")):
            ok_dis, b_dis = self.mcp.dispatch_tool("win_gui_batch", {"steps": [{"action": "click_uia", "uia_index": 28}]})
        self.assertFalse(ok_dis)
        self.assertEqual(json.loads(b_dis[0]["text"])["error_code"], "tool_disabled")

    def test_v4_want_shot_inherits_active_window_crop_and_respects_explicit_false(self):
        cli = self.mcp._get_cli_module()
        b64 = base64.b64encode(b"\xff\xd8\xff\xd9").decode("ascii")
        shot_img = {
            "format": "jpeg",
            "bytes": 4,
            "x": 100,
            "y": 80,
            "width": 640,
            "height": 480,
            "orig_width": 640,
            "orig_height": 480,
            "scale_x": 1.0,
            "scale_y": 1.0,
            "data_b64": b64,
        }
        sent = []

        def fake_send(_cfg, payload, **kw):
            sent.append(dict(payload))
            resp = {"ok": True, "action": payload["action"], "layout_hash": "a1b2c3d4e5f6"}
            if payload["action"] == "shot" or payload.get("want_shot"):
                resp["image"] = dict(shot_img)
            return resp

        with mock.patch.object(cli, "send_request", side_effect=fake_send):
            # 1. Active-window shot caches active_window=True
            ok_s, _ = self.mcp.dispatch_tool("win_gui_shot", {"active_window": True})
            self.assertTrue(ok_s)
            self.assertIs(sent[-1].get("active_window"), True)

            # 2. Subsequent actions with want_shot=True inherit shot_active_window=True
            for tool_name, args in (
                ("win_gui_click", {"x": 120, "y": 100, "want_shot": True}),
                ("win_gui_type", {"text": "hi", "want_shot": True}),
                ("win_gui_key", {"combo": "Enter", "want_shot": True}),
                ("win_gui_focus", {"query": "Calc", "want_shot": True}),
                ("win_gui_drag", {"x1": 110, "y1": 100, "x2": 200, "y2": 150, "want_shot": True}),
                ("win_gui_scroll", {"x": 120, "y": 100, "delta": -120, "want_shot": True}),
                ("win_gui_wait_for", {"active_window": "Calc", "want_shot": True}),
                ("win_gui_batch", {"steps": [{"action": "sleep", "ms": 10}], "want_shot": True}),
            ):
                with self.subTest(inherit_tool=tool_name):
                    ok_a, _ = self.mcp.dispatch_tool(tool_name, args)
                    self.assertTrue(ok_a)
                    self.assertIs(sent[-1].get("shot_active_window"), True)
                    if tool_name == "win_gui_wait_for":
                        self.assertEqual(sent[-1]["active_window"], "Calc")

            # 3. win_gui_click_uia also inherits shot_active_window=True when want_shot=True
            cuia_calls = []
            with mock.patch.object(
                cli,
                "execute_click_uia",
                side_effect=lambda _c, **kw: (cuia_calls.append(dict(kw)), {"ok": True, "action": "click_uia", "image": dict(shot_img)})[1],
            ):
                ok_cu, _ = self.mcp.dispatch_tool("win_gui_click_uia", {"query": "OK", "want_shot": True})
                self.assertTrue(ok_cu)
                self.assertIs(cuia_calls[-1]["shot_active_window"], True)

                # Explicit shot_active_window=False overrides inheritance on click_uia and resets cached mode
                ok_cu2, _ = self.mcp.dispatch_tool("win_gui_click_uia", {"query": "OK", "want_shot": True, "shot_active_window": False})
                self.assertTrue(ok_cu2)
                self.assertIs(cuia_calls[-1]["shot_active_window"], False)

            # 4. After explicit shot_active_window=False returned a full-screen shot, next want_shot stays full-screen
            ok_c2, _ = self.mcp.dispatch_tool("win_gui_click", {"x": 120, "y": 100, "want_shot": True})
            self.assertTrue(ok_c2)
            self.assertNotIn("shot_active_window", sent[-1])

            # 5. Re-enable active_window via win_gui_shot, then override via explicit shot_active_window=False on click
            self.mcp.dispatch_tool("win_gui_shot", {"active_window": True})
            ok_ov, _ = self.mcp.dispatch_tool("win_gui_click", {"x": 120, "y": 100, "want_shot": True, "shot_active_window": False})
            self.assertTrue(ok_ov)
            self.assertNotIn("shot_active_window", sent[-1])

            # 6. Full-screen win_gui_shot(), PrintWindow shot, and region shot reset active_window inheritance
            for reset_args in (
                {},
                {"window": "Calc", "active_window": True},
                {"region": [0, 0, 200, 200], "active_window": True},
            ):
                with self.subTest(reset_args=reset_args):
                    self.mcp.dispatch_tool("win_gui_shot", {"active_window": True})
                    self.mcp.dispatch_tool("win_gui_shot", reset_args)
                    self.mcp.dispatch_tool("win_gui_click", {"x": 50, "y": 50, "want_shot": True})
                    self.assertNotIn("shot_active_window", sent[-1])

            # 7. Batch inner step with want_shot=True inherits active_window unless explicitly overridden
            self.mcp.dispatch_tool("win_gui_shot", {"active_window": True})
            ok_b, _ = self.mcp.dispatch_tool(
                "win_gui_batch",
                {"steps": [{"action": "click", "x": 10, "y": 10, "want_shot": True}]},
            )
            self.assertTrue(ok_b)
            self.assertIs(sent[-1]["steps"][0].get("shot_active_window"), True)

    def test_v4_want_shot_active_window_inheritance_isolated_per_target(self):
        cli = self.mcp._get_cli_module()
        b64 = base64.b64encode(b"\xff\xd8\xff\xd9").decode("ascii")
        shot_img = {
            "format": "jpeg",
            "bytes": 4,
            "x": 0,
            "y": 0,
            "width": 640,
            "height": 480,
            "orig_width": 640,
            "orig_height": 480,
            "scale_x": 1.0,
            "scale_y": 1.0,
            "data_b64": b64,
        }
        with tempfile.TemporaryDirectory() as td:
            tf = Path(td) / "targets.json"
            tf.write_text(
                json.dumps({
                    "default": "box_a",
                    "targets": {
                        "box_a": {"local": True, "gui_port": 18851},
                        "box_b": {"local": True, "gui_port": 18852},
                    },
                }),
                encoding="utf-8",
            )
            self.mcp.configure_runtime(targets=str(tf), read_only=False, disable_tools=set())
            sent = []

            def fake_send(_cfg, payload, **kw):
                sent.append((_cfg["gui_port"], dict(payload)))
                resp = {"ok": True, "action": payload["action"], "layout_hash": "a1b2c3d4e5f6"}
                if payload["action"] == "shot" or payload.get("want_shot"):
                    resp["image"] = dict(shot_img)
                return resp

            with mock.patch.object(cli, "send_request", side_effect=fake_send):
                self.mcp.dispatch_tool("win_gui_shot", {"target": "box_a", "active_window": True})
                self.mcp.dispatch_tool("win_gui_click", {"target": "box_a", "x": 10, "y": 10, "want_shot": True})
                self.mcp.dispatch_tool("win_gui_click", {"target": "box_b", "x": 10, "y": 10, "want_shot": True})

            self.assertEqual(sent[1][0], 18851)
            self.assertIs(sent[1][1].get("shot_active_window"), True)
            self.assertEqual(sent[2][0], 18852)
            self.assertNotIn("shot_active_window", sent[2][1])

    def test_v4_exact_mcp_schema_char_budget_preserved(self):
        self.mcp.configure_runtime(profile="full", recipes=False, targets="", read_only=False, disable_tools=set())
        full_chars = len(json.dumps(self.mcp.get_active_tools(), separators=(",", ":"))) + len(self.mcp.SERVER_INSTRUCTIONS)
        self.assertEqual(full_chars, 15299)

        self.mcp.configure_runtime(profile="core", recipes=False, targets="", read_only=False, disable_tools=set())
        core_chars = len(json.dumps(self.mcp.get_active_tools(), separators=(",", ":"))) + len(self.mcp.SERVER_INSTRUCTIONS)
        self.assertEqual(core_chars, 7840)

    def test_v4_concurrent_distinct_targets_overlap_in_wall_clock(self):
        tok_a = "a" * 48
        tok_b = "b" * 48
        timings = {}
        t_lock = threading.Lock()

        def make_slow_handler(label):
            def _h(req):
                t0 = time.monotonic()
                time.sleep(0.25)
                t1 = time.monotonic()
                with t_lock:
                    timings.setdefault(label, []).append((t0, t1))
                return {"ok": True, "action": req.get("action"), "machine": label}
            return _h

        with tempfile.TemporaryDirectory() as td:
            tok_a_p = Path(td) / "a.token"
            tok_b_p = Path(td) / "b.token"
            tok_a_p.write_text(tok_a + "\n", encoding="utf-8")
            tok_b_p.write_text(tok_b + "\n", encoding="utf-8")
            with MockLocalListener(tok_a, handler=make_slow_handler("alpha")) as srv_a:
                with MockLocalListener(tok_b, handler=make_slow_handler("beta")) as srv_b:
                    tf = Path(td) / "targets.json"
                    tf.write_text(json.dumps({
                        "default": "alpha",
                        "alpha": {"local": True, "gui_port": srv_a.port, "token_file": str(tok_a_p)},
                        "beta": {"local": True, "gui_port": srv_b.port, "token_file": str(tok_b_p)},
                    }), encoding="utf-8")
                    reqs = "\n".join([
                        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "win_gui_ping", "arguments": {"target": "alpha"}}}),
                        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "win_gui_ping", "arguments": {"target": "beta"}}}),
                    ]) + "\n"
                    t_start = time.monotonic()
                    p = subprocess.run(
                        [sys.executable, str(MCP_PATH), "--targets", str(tf)],
                        input=reqs,
                        capture_output=True,
                        text=True,
                        check=True,
                    )
                    elapsed = time.monotonic() - t_start

        lines = [json.loads(l) for l in p.stdout.strip().splitlines()]
        self.assertEqual(len(lines), 2)
        by_id = {obj["id"]: obj for obj in lines}
        self.assertEqual(by_id[1]["result"]["structuredContent"]["machine"], "alpha")
        self.assertEqual(by_id[2]["result"]["structuredContent"]["machine"], "beta")
        # Both handlers overlapped in wall-clock time (true parallel dispatch across targets)
        (a0, a1) = timings["alpha"][0]
        (b0, b1) = timings["beta"][0]
        self.assertLess(max(a0, b0), min(a1, b1), f"Distinct targets did not overlap: alpha={(a0, a1)} beta={(b0, b1)}")
        self.assertLess(elapsed, 1.5)

    def test_v4_same_target_calls_serialize_strictly_zero_overlap(self):
        tok_a = "c" * 48
        state_lock = threading.Lock()
        in_flight = [0]
        max_in_flight = [0]
        intervals = []

        def slow_handler(req):
            t0 = time.monotonic()
            with state_lock:
                in_flight[0] += 1
                if in_flight[0] > max_in_flight[0]:
                    max_in_flight[0] = in_flight[0]
            time.sleep(0.06)
            t1 = time.monotonic()
            with state_lock:
                in_flight[0] -= 1
                intervals.append((t0, t1))
            return {"ok": True, "action": req.get("action"), "machine": "alpha"}

        with tempfile.TemporaryDirectory() as td:
            tok_p = Path(td) / "a.token"
            tok_p.write_text(tok_a + "\n", encoding="utf-8")
            with MockLocalListener(tok_a, handler=slow_handler) as srv_a:
                tf = Path(td) / "targets.json"
                tf.write_text(json.dumps({
                    "default": "alpha",
                    "alpha": {"local": True, "gui_port": srv_a.port, "token_file": str(tok_p)},
                    "beta": {"local": True, "gui_port": srv_a.port, "token_file": str(tok_p)},
                }), encoding="utf-8")
                self.mcp.configure_runtime(targets=str(tf))

                results = []
                res_lock = threading.Lock()
                barrier = threading.Barrier(4)

                def worker():
                    barrier.wait()
                    ok, blocks = self.mcp.dispatch_tool("win_gui_ping", {"target": "alpha"})
                    with res_lock:
                        results.append((ok, json.loads(blocks[0]["text"])["machine"]))

                threads = [threading.Thread(target=worker) for _ in range(4)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join(timeout=10)

        self.assertEqual(len(results), 4)
        self.assertTrue(all(ok and m == "alpha" for ok, m in results))
        self.assertEqual(max_in_flight[0], 1, "Same-target calls must never overlap")
        intervals.sort()
        for i in range(len(intervals) - 1):
            self.assertLessEqual(intervals[i][1], intervals[i + 1][0] + 1e-6, f"Overlap detected: {intervals}")

    def test_v4_concurrent_reply_produces_atomic_non_interleaved_jsonrpc(self):
        class YieldingWriter:
            def __init__(self):
                self.chunks = []

            def write(self, s):
                mid = len(s) // 2
                self.chunks.append(s[:mid])
                time.sleep(0.0001)
                self.chunks.append(s[mid:])
                return len(s)

            def flush(self):
                pass

            def getvalue(self):
                return "".join(self.chunks)

        writer = YieldingWriter()
        num_threads = 12
        per_thread = 20
        barrier = threading.Barrier(num_threads)

        def spam(tid):
            barrier.wait()
            for seq in range(per_thread):
                self.mcp.reply({
                    "jsonrpc": "2.0",
                    "id": f"{tid}-{seq}",
                    "result": {"tid": tid, "seq": seq, "pad": "z" * 120},
                })

        with mock.patch.object(sys, "stdout", writer):
            threads = [threading.Thread(target=spam, args=(i,)) for i in range(num_threads)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=15)

        raw_lines = writer.getvalue().splitlines()
        self.assertEqual(len(raw_lines), num_threads * per_thread)
        seen_ids = set()
        for line in raw_lines:
            obj = json.loads(line)
            self.assertEqual(obj["jsonrpc"], "2.0")
            seen_ids.add(obj["id"])
        self.assertEqual(len(seen_ids), num_threads * per_thread)

    def test_v4_server_max_workers_bounds(self):
        from win_ssh_gui.mcp import server as mcp_server
        self.mcp.configure_runtime(targets="")
        self.assertEqual(mcp_server._compute_max_workers(), 2)
        with tempfile.TemporaryDirectory() as td:
            for count, expected in ((1, 2), (2, 2), (5, 5), (12, 8)):
                tf = Path(td) / f"t{count}.json"
                tf.write_text(json.dumps({
                    f"box{i}": {"local": True, "gui_port": 18800 + i}
                    for i in range(count)
                }), encoding="utf-8")
                self.mcp.configure_runtime(targets=str(tf))
                self.assertEqual(mcp_server._compute_max_workers(), expected)

    def test_v4_uia_cache_hit_ttl_expiry_and_ping_invalidation(self):
        cli = self.mcp._get_cli_module()
        from win_ssh_gui.mcp import handlers as mcp_handlers, uia_cache as uia_cache_mod

        fake_now = [100.0]
        test_cache = uia_cache_mod.UiaSnapshotCache(max_entries=3, clock=lambda: fake_now[0])
        ping_state = {"ok": True, "action": "ping", "locked": False, "layout_hash": "lh_111", "active_hwnd": 1001}
        uia_calls = []
        ping_calls = []

        def fake_send(_cfg, payload, **kw):
            act = payload["action"]
            if act == "ping":
                ping_calls.append(dict(payload))
                return dict(ping_state)
            if act == "uia":
                uia_calls.append(dict(payload))
                return {
                    "ok": True,
                    "action": "uia",
                    "layout_hash": ping_state["layout_hash"],
                    "truncated": False,
                    "timed_out": False,
                    "uia_backend": "com_uia8",
                    "screen": {"active_hwnd": ping_state["active_hwnd"], "active_window": "Calc"},
                    "elements": [
                        {"index": 1, "role": "Button", "name": "One", "id": "num1", "enabled": True, "rect": [10, 20, 40, 30], "center": [30, 35]},
                    ],
                }
            return {"ok": True, "action": act}

        with mock.patch.object(mcp_handlers, "_UIA_CACHE", test_cache), \
             mock.patch.object(uia_cache_mod, "_UIA_CACHE", test_cache), \
             mock.patch.object(cli, "send_request", side_effect=fake_send):
            # 1. Default cache_ttl_ms=0 never pings and never serves cached=True
            ok1, b1 = self.mcp.dispatch_tool("win_gui_uia", {})
            ok2, b2 = self.mcp.dispatch_tool("win_gui_uia", {})
            self.assertTrue(ok1 and ok2)
            self.assertEqual(len(uia_calls), 2)
            self.assertEqual(len(ping_calls), 0)
            self.assertNotIn("cached", json.loads(b2[0]["text"]))

            # 2. Opt-in cache_ttl_ms=5000 hits cached entry via fast ping
            fake_now[0] += 0.25
            ok3, b3 = self.mcp.dispatch_tool("win_gui_uia", {"cache_ttl_ms": 5000})
            self.assertTrue(ok3)
            m3 = json.loads(b3[0]["text"])
            self.assertIs(m3["cached"], True)
            self.assertEqual(m3["cache_age_ms"], 250)
            self.assertEqual(len(uia_calls), 2)
            self.assertEqual(len(ping_calls), 1)
            # structuredContent preserved on cached win_gui_uia
            res3 = self.mcp.build_tool_call_result("win_gui_uia", ok3, b3)
            self.assertIs(res3["structuredContent"]["cached"], True)

            # 3. Different depth/max misses cache
            ok4, b4 = self.mcp.dispatch_tool("win_gui_uia", {"cache_ttl_ms": 5000, "depth": 4})
            self.assertTrue(ok4)
            self.assertNotIn("cached", json.loads(b4[0]["text"]))
            self.assertEqual(len(uia_calls), 3)

            # 4. TTL expiry misses cache without extra ping
            fake_now[0] += 6.0
            pings_before = len(ping_calls)
            ok5, b5 = self.mcp.dispatch_tool("win_gui_uia", {"cache_ttl_ms": 5000})
            self.assertTrue(ok5)
            self.assertNotIn("cached", json.loads(b5[0]["text"]))
            self.assertEqual(len(uia_calls), 4)
            self.assertEqual(len(ping_calls), pings_before)

            # 5. layout_hash mismatch invalidates cache and re-fetches live UIA
            ping_state["layout_hash"] = "lh_222"
            fake_now[0] += 0.1
            ok6, b6 = self.mcp.dispatch_tool("win_gui_uia", {"cache_ttl_ms": 5000})
            self.assertTrue(ok6)
            self.assertNotIn("cached", json.loads(b6[0]["text"]))
            self.assertEqual(len(uia_calls), 5)

            # 6. active_hwnd change (external Alt+Tab) invalidates cache
            ping_state["active_hwnd"] = 2002
            fake_now[0] += 0.1
            ok7, b7 = self.mcp.dispatch_tool("win_gui_uia", {"cache_ttl_ms": 5000})
            self.assertTrue(ok7)
            self.assertNotIn("cached", json.loads(b7[0]["text"]))
            self.assertEqual(len(uia_calls), 6)

            # 7. Locked desktop on ping never serves cached UIA
            ping_state["locked"] = True
            fake_now[0] += 0.1
            ok8, b8 = self.mcp.dispatch_tool("win_gui_uia", {"cache_ttl_ms": 5000})
            self.assertTrue(ok8)
            self.assertNotIn("cached", json.loads(b8[0]["text"]))
            self.assertEqual(len(uia_calls), 7)
            ping_state["locked"] = False

            # 8. Invalid cache_ttl_ms fails closed
            for bad_ttl in (-1, 60001, True, "5000"):
                with self.subTest(bad_ttl=bad_ttl):
                    ok_b, b_b = self.mcp.dispatch_tool("win_gui_uia", {"cache_ttl_ms": bad_ttl})
                    self.assertFalse(ok_b)
                    self.assertEqual(json.loads(b_b[0]["text"])["error_code"], "invalid_argument")

            # 9. Bounded LRU evicts oldest when exceeding max_entries=3
            test_cache.clear()
            for m in (10, 20, 30, 40):
                self.mcp.dispatch_tool("win_gui_uia", {"max": m})
            self.assertEqual(test_cache.size(), 3)

    def test_v4_uia_cache_mutation_invalidation_and_read_only_preservation(self):
        cli = self.mcp._get_cli_module()
        uia_calls = [0]

        def fake_send(_cfg, payload, **kw):
            act = payload["action"]
            if act == "ping":
                return {"ok": True, "action": "ping", "locked": False, "layout_hash": "lh_mut", "active_hwnd": 55}
            if act == "uia":
                uia_calls[0] += 1
                return {
                    "ok": True,
                    "action": "uia",
                    "layout_hash": "lh_mut",
                    "screen": {"active_hwnd": 55, "active_window": "App"},
                    "elements": [{"index": 1, "role": "Button", "name": "OK", "rect": [0, 0, 50, 20]}],
                }
            return {"ok": True, "action": act}

        with mock.patch.object(cli, "send_request", side_effect=fake_send), \
             mock.patch.object(cli, "execute_click_uia", return_value={"ok": True, "action": "click_uia"}):
            # Seed cache + verify hit
            self.assertTrue(self.mcp.dispatch_tool("win_gui_uia", {"cache_ttl_ms": 10000})[0])
            ok_hit, b_hit = self.mcp.dispatch_tool("win_gui_uia", {"cache_ttl_ms": 10000})
            self.assertTrue(ok_hit and json.loads(b_hit[0]["text"]).get("cached") is True)
            self.assertEqual(uia_calls[0], 1)

            # Read-only clipboard get / status / ping must NOT invalidate UIA cache
            self.mcp.dispatch_tool("win_gui_clipboard", {"mode": "get"})
            self.mcp.dispatch_tool("win_gui_status", {})
            self.mcp.dispatch_tool("win_gui_ping", {})
            ok_still, b_still = self.mcp.dispatch_tool("win_gui_uia", {"cache_ttl_ms": 10000})
            self.assertTrue(ok_still and json.loads(b_still[0]["text"]).get("cached") is True)
            self.assertEqual(uia_calls[0], 1)

            # Every mutating tool MUST invalidate UIA cache immediately
            mutating_calls = [
                ("win_gui_click", {"x": 10, "y": 20}),
                ("win_gui_click_uia", {"query": "OK"}),
                ("win_gui_type", {"text": "abc"}),
                ("win_gui_key", {"combo": "Enter"}),
                ("win_gui_drag", {"x1": 1, "y1": 2, "x2": 3, "y2": 4}),
                ("win_gui_scroll", {"x": 10, "y": 20, "delta": -120}),
                ("win_gui_batch", {"steps": [{"action": "sleep", "ms": 10}]}),
                ("win_gui_focus", {"query": "App"}),
                ("win_gui_clipboard", {"mode": "set", "text": "hello"}),
            ]
            for tool_name, args in mutating_calls:
                with self.subTest(mutator=tool_name):
                    before = uia_calls[0]
                    self.mcp.dispatch_tool(tool_name, args)
                    ok_after, b_after = self.mcp.dispatch_tool("win_gui_uia", {"cache_ttl_ms": 10000})
                    self.assertTrue(ok_after)
                    self.assertNotIn("cached", json.loads(b_after[0]["text"]), f"{tool_name} failed to invalidate UIA cache")
                    self.assertEqual(uia_calls[0], before + 1)

    def test_v4_uia_diff_only_seed_unchanged_and_exact_changes(self):
        cli = self.mcp._get_cli_module()
        snapshots = [
            # Snap 1 (seed)
            [
                {"index": 1, "role": "Button", "name": "Save", "id": "btnSave", "enabled": True, "rect": [10, 10, 80, 30], "center": [50, 25]},
                {"index": 2, "role": "Button", "name": "Cancel", "id": "btnCancel", "enabled": True, "rect": [100, 10, 80, 30], "center": [140, 25]},
                {"index": 3, "role": "Edit", "name": "Notes", "id": "txtNotes", "enabled": True, "value": "draft", "rect": [10, 50, 200, 30]},
                {"index": 4, "role": "Text", "name": "Ready", "id": "", "enabled": True, "rect": [10, 90, 120, 20]},
            ],
            # Snap 2 (identical)
            [
                {"index": 1, "role": "Button", "name": "Save", "id": "btnSave", "enabled": True, "rect": [10, 10, 80, 30]},
                {"index": 2, "role": "Button", "name": "Cancel", "id": "btnCancel", "enabled": True, "rect": [100, 10, 80, 30]},
                {"index": 3, "role": "Edit", "name": "Notes", "id": "txtNotes", "enabled": True, "value": "draft", "rect": [10, 50, 200, 30]},
                {"index": 4, "role": "Text", "name": "Ready", "id": "", "enabled": True, "rect": [10, 90, 120, 20]},
            ],
            # Snap 3 (Cancel removed, Confirm added, Save disabled, Notes value updated, Ready unchanged with shifted index)
            [
                {"index": 1, "role": "Button", "name": "Save", "id": "btnSave", "enabled": False, "rect": [10, 10, 80, 30]},
                {"index": 2, "role": "Edit", "name": "Notes", "id": "txtNotes", "enabled": True, "value": "final", "rect": [10, 50, 200, 30]},
                {"index": 3, "role": "Text", "name": "Ready", "id": "", "enabled": True, "rect": [10, 90, 120, 20]},
                {"index": 4, "role": "Button", "name": "Confirm", "id": "btnConfirm", "enabled": True, "rect": [100, 10, 80, 30]},
            ],
            # Snap 4 (post-click change: Ready stays, Confirm removed)
            [
                {"index": 1, "role": "Button", "name": "Save", "id": "btnSave", "enabled": False, "rect": [10, 10, 80, 30]},
                {"index": 2, "role": "Edit", "name": "Notes", "id": "txtNotes", "enabled": True, "value": "final", "rect": [10, 50, 200, 30]},
                {"index": 3, "role": "Text", "name": "Ready", "id": "", "enabled": True, "rect": [10, 90, 120, 20]},
            ],
        ]
        snap_idx = [0]

        def fake_send(_cfg, payload, **kw):
            if payload["action"] == "uia":
                els = snapshots[snap_idx[0]]
                snap_idx[0] += 1
                return {
                    "ok": True,
                    "action": "uia",
                    "truncated": False,
                    "timed_out": False,
                    "uia_backend": "com_uia8",
                    "layout_hash": "lh_diff",
                    "screen": {"active_hwnd": 77, "active_window": "Editor"},
                    "elements": els,
                }
            return {"ok": True, "action": payload["action"]}

        with mock.patch.object(cli, "send_request", side_effect=fake_send):
            # 1. No prior snapshot -> full snapshot with diff: False, seeds cache
            ok1, b1 = self.mcp.dispatch_tool("win_gui_uia", {"diff_only": True})
            self.assertTrue(ok1)
            m1 = json.loads(b1[0]["text"])
            self.assertIs(m1["diff"], False)
            self.assertEqual(len(m1["elements"]), 4)

            # 2. Unchanged snapshot -> diff: True, changed: False, 0 added/removed/updated, unchanged_count: 4
            ok2, b2 = self.mcp.dispatch_tool("win_gui_uia", {"diff_only": True})
            self.assertTrue(ok2)
            m2 = json.loads(b2[0]["text"])
            self.assertIs(m2["ok"], True)
            self.assertIs(m2["diff"], True)
            self.assertIs(m2["changed"], False)
            self.assertEqual(m2["added"], [])
            self.assertEqual(m2["removed"], [])
            self.assertEqual(m2["updated"], [])
            self.assertEqual(m2["unchanged_count"], 4)
            self.assertNotIn("elements", m2)

            # 3. Changed snapshot -> exact added/removed/updated/unchanged_count
            ok3, b3 = self.mcp.dispatch_tool("win_gui_uia", {"diff_only": True})
            self.assertTrue(ok3)
            m3 = json.loads(b3[0]["text"])
            self.assertIs(m3["diff"], True)
            self.assertIs(m3["changed"], True)
            self.assertEqual([e["name"] for e in m3["added"]], ["Confirm"])
            self.assertEqual([e["name"] for e in m3["removed"]], ["Cancel"])
            self.assertEqual(m3["unchanged_count"], 1)
            upd_by_id = {e["id"]: e for e in m3["updated"]}
            self.assertEqual(set(upd_by_id.keys()), {"btnSave", "txtNotes"})
            self.assertIs(upd_by_id["btnSave"]["enabled"], False)
            self.assertEqual(upd_by_id["btnSave"]["prev"], {"enabled": True})
            self.assertEqual(upd_by_id["txtNotes"]["value"], "final")
            self.assertEqual(upd_by_id["txtNotes"]["prev"], {"value": "draft"})

            # 4. After a click mutation, diff_only=True still computes fresh diff against Snap 3
            self.mcp.dispatch_tool("win_gui_click", {"x": 120, "y": 20})
            ok4, b4 = self.mcp.dispatch_tool("win_gui_uia", {"diff_only": True})
            self.assertTrue(ok4)
            m4 = json.loads(b4[0]["text"])
            self.assertIs(m4["diff"], True)
            self.assertIs(m4["changed"], True)
            self.assertEqual([e["name"] for e in m4["removed"]], ["Confirm"])
            self.assertEqual(m4["added"], [])
            self.assertEqual(m4["updated"], [])
            self.assertEqual(m4["unchanged_count"], 3)
            res4 = self.mcp.build_tool_call_result("win_gui_uia", ok4, b4)
            self.assertIs(res4["structuredContent"]["diff"], True)


if __name__ == "__main__":
    unittest.main()
