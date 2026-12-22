"""Unit tests for mcp/win_ssh_gui_mcp.py (v1.4.0 security, concurrency & accuracy hardening)."""
import base64
import importlib.util
import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
MCP_PATH = REPO_ROOT / "mcp" / "win_ssh_gui_mcp.py"

MUTATING_TOOLS = (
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

    def test_version_and_tool_schemas(self):
        self.assertEqual(self.mcp.VERSION, "1.4.0")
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

        # v1.4.0 optional parameters in tool schemas
        cuia_props = tools_by_name["win_gui_click_uia"]["inputSchema"]["properties"]
        self.assertIn("max", cuia_props)
        self.assertIn("depth", cuia_props)
        drag_props = tools_by_name["win_gui_drag"]["inputSchema"]["properties"]
        self.assertIn("step_ms", drag_props)
        self.assertIn("right", drag_props)
        self.assertIn("wait_ms", drag_props)
        self.assertIn("wait_ms", tools_by_name["win_gui_type"]["inputSchema"]["properties"])
        self.assertIn("wait_ms", tools_by_name["win_gui_key"]["inputSchema"]["properties"])

    def test_mutating_handlers_forward_guardrails(self):
        cli = self.mcp._get_cli_module()
        cases = [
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

    def test_mutating_handlers_omit_guardrails_when_unspecified(self):
        cli = self.mcp._get_cli_module()
        sent = []

        def fake_send(cfg, payload, retry_autostart=True, timeout=20):
            sent.append(dict(payload))
            return {"ok": True, "action": payload["action"]}

        with mock.patch.object(cli, "send_request", side_effect=fake_send):
            ok, _ = self.mcp.dispatch_tool("win_gui_click", {"x": 10, "y": 20})

        self.assertTrue(ok)
        self.assertNotIn("expected_layout_hash", sent[0])
        self.assertNotIn("require_active_console", sent[0])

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
        self.assertEqual(blocks[0]["type"], "text")
        meta = json.loads(blocks[0]["text"])
        self.assertEqual(meta["layout_hash"], "cafebabe0011")
        self.assertEqual(meta["session_id"], 1)
        self.assertIs(meta["is_active_console"], True)
        self.assertEqual(meta["shot_size"], [1280, 800])
        self.assertEqual(meta["shot_orig_size"], [1920, 1200])
        self.assertEqual(meta["shot_rect"], [-1920, 120, 1280, 800])
        self.assertEqual(meta["x"], -1920)
        self.assertEqual(meta["y"], 120)
        self.assertEqual(meta["orig_width"], 1920)
        self.assertEqual(meta["orig_height"], 1200)
        self.assertEqual(meta["scale_x"], 1.5)
        self.assertEqual(meta["scale_y"], 1.5)
        self.assertEqual(blocks[1], {"type": "image", "data": b64, "mimeType": "image/jpeg"})
        # Source response dict must not have been mutated by response_to_content
        self.assertIn("image", agent_resp)

    def test_batch_image_preserves_scaling_and_offset_fields(self):
        cli = self.mcp._get_cli_module()
        b64 = base64.b64encode(b"\x89PNG\r\n\x1a\n").decode("ascii")
        batch_resp = {
            "ok": True,
            "action": "batch",
            "steps_done": 1,
            "completed_steps": 1,
            "image": {
                "format": "png",
                "bytes": 8,
                "x": 1920,
                "y": 0,
                "width": 960,
                "height": 540,
                "orig_width": 1920,
                "orig_height": 1080,
                "scale_x": 2.0,
                "scale_y": 2.0,
                "data_b64": b64,
            },
        }
        with mock.patch.object(cli, "send_request", return_value=batch_resp):
            ok, blocks = self.mcp.dispatch_tool("win_gui_batch", {"steps": [{"action": "shot"}]})
        self.assertTrue(ok)
        self.assertEqual(len(blocks), 2)
        meta = json.loads(blocks[0]["text"])
        self.assertEqual(meta["shot_rect"], [1920, 0, 960, 540])
        self.assertEqual(meta["x"], 1920)
        self.assertEqual(meta["y"], 0)
        self.assertEqual(meta["orig_width"], 1920)
        self.assertEqual(meta["orig_height"], 1080)
        self.assertEqual(meta["scale_x"], 2.0)
        self.assertEqual(meta["scale_y"], 2.0)
        self.assertEqual(blocks[1]["mimeType"], "image/png")

    def test_v14_extra_parameters_forwarded(self):
        cli = self.mcp._get_cli_module()
        sent = []

        def fake_send(cfg, payload, retry_autostart=True, timeout=20):
            sent.append(dict(payload))
            return {"ok": True, "action": payload["action"]}

        with mock.patch.object(cli, "send_request", side_effect=fake_send):
            ok1, _ = self.mcp.dispatch_tool("win_gui_click_uia", {"query": "OK", "max": 150, "depth": 12})
            ok2, _ = self.mcp.dispatch_tool(
                "win_gui_drag",
                {"x1": 10, "y1": 20, "x2": 300, "y2": 400, "steps": 25, "step_ms": 30, "right": True, "wait_ms": 600},
            )
            ok3, _ = self.mcp.dispatch_tool("win_gui_type", {"text": "hello", "wait_ms": 450})
            ok4, _ = self.mcp.dispatch_tool("win_gui_key", {"combo": "Ctrl++", "wait_ms": 330})

        self.assertTrue(ok1 and ok2 and ok3 and ok4)
        self.assertEqual(len(sent), 4)
        self.assertEqual(sent[0]["max"], 150)
        self.assertEqual(sent[0]["depth"], 12)
        self.assertEqual(sent[1]["steps"], 25)
        self.assertEqual(sent[1]["step_ms"], 30)
        self.assertIs(sent[1]["right"], True)
        self.assertEqual(sent[1]["wait_ms"], 600)
        self.assertEqual(sent[2]["wait_ms"], 450)
        self.assertEqual(sent[3]["combo"], "Ctrl++")
        self.assertEqual(sent[3]["wait_ms"], 330)

    def test_stale_layout_and_inactive_session_return_error_content(self):
        cli = self.mcp._get_cli_module()
        stale_resp = {
            "ok": False,
            "action": "click",
            "error_code": "stale_layout",
            "error": "Desktop layout changed since screenshot",
            "expected_layout_hash": "aaaa1111bbbb",
            "layout_hash": "cccc2222dddd",
            "session_id": 1,
            "is_active_console": True,
        }
        with mock.patch.object(cli, "send_request", return_value=stale_resp):
            ok, blocks = self.mcp.dispatch_tool(
                "win_gui_click", {"x": 50, "y": 50, "expected_layout_hash": "aaaa1111bbbb"}
            )
        self.assertFalse(ok)
        body = json.loads(blocks[0]["text"])
        self.assertEqual(body["error_code"], "stale_layout")
        self.assertEqual(body["expected_layout_hash"], "aaaa1111bbbb")
        self.assertEqual(body["layout_hash"], "cccc2222dddd")

        inactive_resp = {
            "ok": False,
            "action": "batch",
            "error_code": "inactive_session",
            "error": "Agent session is not the active console",
            "session_id": 2,
            "is_active_console": False,
        }
        with mock.patch.object(cli, "send_request", return_value=inactive_resp):
            ok2, blocks2 = self.mcp.dispatch_tool(
                "win_gui_batch", {"steps": [{"action": "key", "combo": "Enter"}], "require_active_console": True}
            )
        self.assertFalse(ok2)
        body2 = json.loads(blocks2[0]["text"])
        self.assertEqual(body2["error_code"], "inactive_session")
        self.assertEqual(body2["session_id"], 2)
        self.assertIs(body2["is_active_console"], False)

    def test_jsonrpc_stdio_protocol(self):
        reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}),
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "unknown/method"}),
            "not-valid-json",
        ]) + "\n"
        p = subprocess.run(
            [sys.executable, str(MCP_PATH)],
            input=reqs,
            capture_output=True,
            text=True,
            check=True,
        )
        lines = [json.loads(line) for line in p.stdout.strip().splitlines()]
        self.assertEqual(len(lines), 5)
        self.assertEqual(lines[0]["result"]["serverInfo"]["name"], "win-ssh-gui")
        self.assertEqual(lines[0]["result"]["serverInfo"]["version"], "1.4.0")
        self.assertEqual(lines[1]["result"], {})
        tools = lines[2]["result"]["tools"]
        self.assertEqual(len(tools), 13)
        click_tool = next(t for t in tools if t["name"] == "win_gui_click")
        self.assertIn("expected_layout_hash", click_tool["inputSchema"]["properties"])
        self.assertIn("require_active_console", click_tool["inputSchema"]["properties"])
        self.assertEqual(lines[3]["error"]["code"], -32601)
        self.assertEqual(lines[4]["error"]["code"], -32700)


if __name__ == "__main__":
    unittest.main()
