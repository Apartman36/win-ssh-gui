"""Unit tests for mcp/win_ssh_gui_mcp.py (v1.5.0 local mode, policy controls & 13 tools)."""
import base64
import importlib.util
import json
import os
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
    "win_gui_batch",
)


def load_mcp_module():
    spec = importlib.util.spec_from_file_location("win_ssh_gui_mcp_test", str(MCP_PATH))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestMcpServer(unittest.TestCase):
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

    def test_version_and_exact_13_tool_schemas(self):
        self.assertEqual(self.mcp.VERSION, "1.5.0")
        self.assertEqual(len(self.mcp.TOOLS), 13)
        tools_by_name = {t["name"]: t for t in self.mcp.TOOLS}

        for tool_name in MUTATING_TOOLS:
            with self.subTest(tool=tool_name):
                self.assertIn(tool_name, tools_by_name)
                props = tools_by_name[tool_name]["inputSchema"]["properties"]
                self.assertIn("expected_layout_hash", props)
                self.assertEqual(props["expected_layout_hash"]["type"], "string")
                self.assertIn("require_active_console", props)
                self.assertEqual(props["require_active_console"]["type"], "boolean")
                self.assertIs(props["require_active_console"]["default"], False)

        # v1.5.0 optional parameters on existing tools (still 13 tools total)
        shot_props = tools_by_name["win_gui_shot"]["inputSchema"]["properties"]
        self.assertIn("active_window", shot_props)
        self.assertIn("region", shot_props)
        self.assertIn("timeout_ms", tools_by_name["win_gui_uia"]["inputSchema"]["properties"])
        cuia_props = tools_by_name["win_gui_click_uia"]["inputSchema"]["properties"]
        self.assertIn("timeout_ms", cuia_props)
        focus_props = tools_by_name["win_gui_focus"]["inputSchema"]["properties"]
        self.assertIn("state", focus_props)
        self.assertIn("rect", focus_props)
        type_props = tools_by_name["win_gui_type"]["inputSchema"]["properties"]
        self.assertIn("clear", type_props)
        self.assertIn("paste", type_props)
        self.assertIn("press_enter", type_props)

    def test_mutating_handlers_forward_guardrails(self):
        cli = self.mcp._get_cli_module()
        cases = [
            ("win_gui_focus", {"query": "notepad"}, "focus"),
            ("win_gui_click", {"x": 100, "y": 200}, "click"),
            ("win_gui_click_uia", {"query": "OK", "role": "Button"}, "click_uia"),
            ("win_gui_drag", {"x1": 10, "y1": 20, "x2": 30, "y2": 40}, "drag"),
            ("win_gui_scroll", {"x": 50, "y": 60, "delta": -240}, "scroll"),
            ("win_gui_type", {"text": "hello"}, "type"),
            ("win_gui_key", {"combo": "Enter"}, "key"),
            ("win_gui_batch", {"steps": [{"action": "sleep", "ms": 50}]}, "batch"),
        ]
        for tool_name, base_args, expected_action in cases:
            with self.subTest(tool=tool_name):
                sent = []

                def fake_send(cfg, payload, retry_autostart=True, timeout=20):
                    sent.append(dict(payload))
                    return {"ok": True, "action": payload["action"], "session_id": 1, "is_active_console": True}

                args = dict(base_args)
                args["expected_layout_hash"] = "0123456789ab"
                args["require_active_console"] = True

                with mock.patch.object(cli, "send_request", side_effect=fake_send):
                    ok, blocks = self.mcp.dispatch_tool(tool_name, args)

                self.assertTrue(ok)
                self.assertEqual(len(sent), 1)
                self.assertEqual(sent[0]["action"], expected_action)
                self.assertEqual(sent[0]["expected_layout_hash"], "0123456789ab")
                self.assertIs(sent[0]["require_active_console"], True)
                self.assertTrue(json.loads(blocks[0]["text"])["ok"])

    def test_v15_extra_parameters_forwarded_and_validated(self):
        cli = self.mcp._get_cli_module()
        sent = []

        def fake_send(cfg, payload, retry_autostart=True, timeout=20):
            sent.append(dict(payload))
            return {"ok": True, "action": payload["action"]}

        with mock.patch.object(cli, "send_request", side_effect=fake_send):
            ok1, _ = self.mcp.dispatch_tool("win_gui_shot", {"active_window": True, "region": [5, 10, 400, 300]})
            ok2, _ = self.mcp.dispatch_tool("win_gui_uia", {"max": 50, "depth": 6, "timeout_ms": 1500})
            ok3, _ = self.mcp.dispatch_tool("win_gui_click_uia", {"query": "OK", "timeout_ms": 1800})
            ok4, _ = self.mcp.dispatch_tool("win_gui_focus", {"query": "notepad", "state": "maximize", "rect": [0, 0, 1280, 720]})
            ok5, _ = self.mcp.dispatch_tool("win_gui_type", {"text": "Привет 🚀", "clear": True, "paste": True, "press_enter": True})

        self.assertTrue(all((ok1, ok2, ok3, ok4, ok5)))
        self.assertEqual(len(sent), 5)
        self.assertIs(sent[0]["active_window"], True)
        self.assertEqual(sent[0]["region"], [5, 10, 400, 300])
        self.assertEqual(sent[1]["timeout_ms"], 1500)
        self.assertEqual(sent[2]["timeout_ms"], 1800)
        self.assertEqual(sent[3]["state"], "maximize")
        self.assertEqual(sent[3]["rect"], [0, 0, 1280, 720])
        self.assertIs(sent[4]["clear"], True)
        self.assertIs(sent[4]["paste"], True)
        self.assertIs(sent[4]["press_enter"], True)

        # Invalid region & focus state rejected
        bad1, _ = self.mcp.dispatch_tool("win_gui_shot", {"region": [0, 0, -5, 100]})
        bad2, _ = self.mcp.dispatch_tool("win_gui_focus", {"query": "notepad", "state": "explode"})
        self.assertFalse(bad1)
        self.assertFalse(bad2)

    def test_policy_controls_read_only_disable_tools_and_require_active_console(self):
        # 1. --read-only exposes only 4 read-only tools and blocks mutating calls
        self.mcp.configure_runtime(read_only=True)
        ro_names = [t["name"] for t in self.mcp.get_active_tools()]
        self.assertEqual(set(ro_names), {"win_gui_ping", "win_gui_status", "win_gui_shot", "win_gui_uia"})
        ok_click, blocks_click = self.mcp.dispatch_tool("win_gui_click", {"x": 10, "y": 20})
        self.assertFalse(ok_click)
        self.assertEqual(json.loads(blocks_click[0]["text"])["error_code"], "tool_disabled")

        # 2. --disable-tools hides & blocks specific tools
        self.mcp.configure_runtime(read_only=False, disable_tools="win_gui_clipboard,win_gui_key")
        active_names = {t["name"] for t in self.mcp.get_active_tools()}
        self.assertEqual(len(active_names), 11)
        self.assertNotIn("win_gui_clipboard", active_names)
        self.assertNotIn("win_gui_key", active_names)
        ok_clip, blocks_clip = self.mcp.dispatch_tool("win_gui_clipboard", {"mode": "get"})
        self.assertFalse(ok_clip)
        self.assertEqual(json.loads(blocks_clip[0]["text"])["error_code"], "tool_disabled")

        # 3. --require-active-console enforces guardrail even when caller passes False
        self.mcp.configure_runtime(read_only=False, disable_tools=set(), require_active_console=True)
        cli = self.mcp._get_cli_module()
        sent = []
        with mock.patch.object(cli, "send_request", side_effect=lambda cfg, p, **kw: (sent.append(p), {"ok": True})[1]):
            ok_c, _ = self.mcp.dispatch_tool("win_gui_click", {"x": 1, "y": 2, "require_active_console": False})
            ok_u, _ = self.mcp.dispatch_tool("win_gui_click_uia", {"query": "OK"})
        self.assertTrue(ok_c and ok_u)
        self.assertIs(sent[0]["require_active_console"], True)
        self.assertIs(sent[1]["require_active_console"], True)

    def test_invalid_guardrail_argument_types_rejected(self):
        ok1, blocks1 = self.mcp.dispatch_tool("win_gui_click", {"x": 1, "y": 2, "expected_layout_hash": 12345})
        self.assertFalse(ok1)
        self.assertIn("expected_layout_hash", json.loads(blocks1[0]["text"])["error"])

        ok2, blocks2 = self.mcp.dispatch_tool("win_gui_click", {"x": 1, "y": 2, "require_active_console": "yes"})
        self.assertFalse(ok2)
        self.assertIn("require_active_console", json.loads(blocks2[0]["text"])["error"])

    def test_shot_preserves_session_layout_scaling_and_offset_with_image_block(self):
        cli = self.mcp._get_cli_module()
        b64 = base64.b64encode(b"\xff\xd8\xff\xd9").decode("ascii")
        agent_resp = {
            "ok": True,
            "action": "shot",
            "locked": False,
            "session_id": 1,
            "is_active_console": True,
            "layout_hash": "cafebabe0011",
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
                "data_b64": b64,
            },
        }
        with mock.patch.object(cli, "send_request", return_value=agent_resp):
            ok, blocks = self.mcp.dispatch_tool("win_gui_shot", {"max_width": 1280})

        self.assertTrue(ok)
        self.assertEqual(len(blocks), 2)
        meta = json.loads(blocks[0]["text"])
        self.assertEqual(meta["layout_hash"], "cafebabe0011")
        self.assertEqual(meta["shot_rect"], [-1920, 120, 1280, 800])
        self.assertEqual(meta["scale_x"], 1.5)
        self.assertEqual(blocks[1], {"type": "image", "data": b64, "mimeType": "image/jpeg"})
        self.assertIn("image", agent_resp)

    def test_jsonrpc_stdio_protocol_and_local_mode_e2e(self):
        tok = "e" * 48
        with tempfile.TemporaryDirectory() as tmpdir:
            tok_path = Path(tmpdir) / "win-ssh-gui.token"
            tok_path.write_text(tok + "\n", encoding="utf-8")
            with MockLocalListener(tok) as srv:
                reqs = "\n".join([
                    json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}),
                    json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}),
                    json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}),
                    json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "win_gui_ping", "arguments": {}}}),
                    json.dumps({"jsonrpc": "2.0", "id": 5, "method": "unknown/method"}),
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
                self.assertEqual(len(lines), 6)
                self.assertEqual(lines[0]["result"]["serverInfo"]["name"], "win-ssh-gui")
                self.assertEqual(lines[0]["result"]["serverInfo"]["version"], "1.5.0")
                self.assertEqual(lines[1]["result"], {})
                self.assertEqual(len(lines[2]["result"]["tools"]), 13)
                self.assertFalse(lines[3]["result"]["isError"])
                ping_body = json.loads(lines[3]["result"]["content"][0]["text"])
                self.assertTrue(ping_body["ok"])
                self.assertEqual(ping_body["version"], "1.5.0")
                self.assertEqual(lines[4]["error"]["code"], -32601)
                self.assertEqual(lines[5]["error"]["code"], -32700)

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
        self.assertEqual(lines[0]["result"]["serverInfo"]["version"], "1.5.0")
        self.assertEqual(len(lines[1]["result"]["tools"]), 4)


if __name__ == "__main__":
    unittest.main()
