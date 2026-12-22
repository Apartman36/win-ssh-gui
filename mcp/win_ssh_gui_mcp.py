#!/usr/bin/env python3
"""Zero-dependency stdio MCP server adapter for win-ssh-gui v1.4.0.

Compatible with Claude Code, Cursor, Antigravity, OpenClaw, and Hermes Agent.
Uses JSON-RPC 2.0 over stdin/stdout without requiring external MCP SDK packages.
In v1.2.0+, loads the CLI module in-process (zero Python subprocess spawn per call)
and streams screenshots directly from RAM as native MCP image content blocks.
In v1.3.0+, supports fail-closed session & layout guardrails (expected_layout_hash
and require_active_console) on all mutating tools.
In v1.4.0+, preserves full coordinate-scaling & monitor offset metadata on image
responses and forwards optional UIA/drag/type/key timing & depth parameters.
"""
import importlib.machinery
import importlib.util
import json
import os
import sys
from pathlib import Path

VERSION = "1.4.0"
CLI = os.environ.get("WIN_SSH_GUI_CLI", str(Path(__file__).resolve().parent.parent / "cli" / "win-ssh-gui"))

GUARD_SCHEMA_PROPERTIES = {
    "expected_layout_hash": {
        "type": "string",
        "description": "Optional 12-char layout_hash from win_gui_shot/status; fails closed with error_code='stale_layout' if monitor/DPI layout changed.",
    },
    "require_active_console": {
        "type": "boolean",
        "default": False,
        "description": "If true, fails closed with error_code='inactive_session' when the agent session is not the active Windows console.",
    },
}


def _with_guard_props(props: dict) -> dict:
    merged = dict(props)
    merged.update(GUARD_SCHEMA_PROPERTIES)
    return merged


TOOLS = [
    {
        "name": "win_gui_ping",
        "description": "Check remote Windows listener health, version, PID, RAM usage, session_id, is_active_console, and layout_hash.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "win_gui_status",
        "description": "Get Windows lock status, session_id, is_active_console, layout_hash, active window (including virtual desktop visibility), monitors, and top-level windows.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "win_gui_shot",
        "description": "Capture a DPI-aware screenshot of the remote Windows desktop (returns native MCP image content + metadata including layout_hash, session_id, and is_active_console; defaults to max_width=1280 for fast LLM vision, pass 0 for native 1:1).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "png": {"type": "boolean", "default": False},
                "monitor": {"type": "integer", "default": -1},
                "virtual_screen": {"type": "boolean", "default": False},
                "max_width": {"type": "integer", "default": 1280},
                "quality": {"type": "integer", "default": 82},
            },
        },
    },
    {
        "name": "win_gui_uia",
        "description": "Inspect the Windows UI Automation accessibility tree of the foreground window.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "max": {"type": "integer", "default": 60},
                "depth": {"type": "integer", "default": 8},
            },
        },
    },
    {
        "name": "win_gui_focus",
        "description": "Focus a Windows window by process name or title substring without un-maximizing it.",
        "inputSchema": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    },
    {
        "name": "win_gui_click",
        "description": "Click at physical screen coordinates (x, y) via Win32 SendInput.",
        "inputSchema": {
            "type": "object",
            "properties": _with_guard_props({
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "right": {"type": "boolean", "default": False},
                "double": {"type": "boolean", "default": False},
                "wait_ms": {"type": "integer", "default": 350},
            }),
            "required": ["x", "y"],
        },
    },
    {
        "name": "win_gui_click_uia",
        "description": "Find a UI element by name or AutomationId in the foreground Windows UIA tree and click its center.",
        "inputSchema": {
            "type": "object",
            "properties": _with_guard_props({
                "query": {"type": "string"},
                "role": {"type": "string", "default": ""},
                "right": {"type": "boolean", "default": False},
                "double": {"type": "boolean", "default": False},
                "wait_ms": {"type": "integer", "default": 350},
                "max": {"type": "integer", "default": 80},
                "depth": {"type": "integer", "default": 8},
            }),
            "required": ["query"],
        },
    },
    {
        "name": "win_gui_drag",
        "description": "Drag mouse smoothly from (x1, y1) to (x2, y2).",
        "inputSchema": {
            "type": "object",
            "properties": _with_guard_props({
                "x1": {"type": "integer"},
                "y1": {"type": "integer"},
                "x2": {"type": "integer"},
                "y2": {"type": "integer"},
                "steps": {"type": "integer", "default": 12},
                "step_ms": {"type": "integer", "default": 15},
                "right": {"type": "boolean", "default": False},
                "wait_ms": {"type": "integer", "default": 250},
            }),
            "required": ["x1", "y1", "x2", "y2"],
        },
    },
    {
        "name": "win_gui_scroll",
        "description": "Scroll mouse wheel at (x, y). Positive delta scrolls up; negative scrolls down.",
        "inputSchema": {
            "type": "object",
            "properties": _with_guard_props({
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "delta": {"type": "integer", "default": -600},
            }),
            "required": ["x", "y"],
        },
    },
    {
        "name": "win_gui_type",
        "description": "Type Unicode text (layout-independent) via SendInput KEYEVENTF_UNICODE.",
        "inputSchema": {
            "type": "object",
            "properties": _with_guard_props({
                "text": {"type": "string"},
                "wait_ms": {"type": "integer", "default": 150},
            }),
            "required": ["text"],
        },
    },
    {
        "name": "win_gui_key",
        "description": "Send a key or hotkey combo (e.g. Enter, Esc, Ctrl+K).",
        "inputSchema": {
            "type": "object",
            "properties": _with_guard_props({
                "combo": {"type": "string"},
                "wait_ms": {"type": "integer", "default": 200},
            }),
            "required": ["combo"],
        },
    },
    {
        "name": "win_gui_clipboard",
        "description": "Get or set Windows Unicode clipboard text.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["get", "set"]},
                "text": {"type": "string", "default": ""},
            },
            "required": ["mode"],
        },
    },
    {
        "name": "win_gui_batch",
        "description": "Run a sequence of GUI actions in one SSH round-trip.",
        "inputSchema": {
            "type": "object",
            "properties": _with_guard_props({
                "steps": {"type": "array", "items": {"type": "object"}},
            }),
            "required": ["steps"],
        },
    },
]

_CLI_MOD = None


def _get_cli_module():
    global _CLI_MOD
    if _CLI_MOD is None:
        loader = importlib.machinery.SourceFileLoader("win_ssh_gui_cli_inproc", CLI)
        spec = importlib.util.spec_from_loader("win_ssh_gui_cli_inproc", loader)
        if spec is None or spec.loader is None:
            raise RuntimeError(f"Failed to load CLI module from {CLI}")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _CLI_MOD = mod
    return _CLI_MOD


def _extract_guard_args(a: dict) -> tuple:
    expected = a.get("expected_layout_hash")
    if expected is None:
        expected_str = ""
    elif isinstance(expected, str):
        expected_str = expected.strip()
    else:
        raise TypeError("expected_layout_hash must be a string")

    req_active = a.get("require_active_console", False)
    if not isinstance(req_active, bool):
        raise TypeError("require_active_console must be a boolean")
    return expected_str, req_active


def _apply_guard_args(payload: dict, a: dict) -> dict:
    expected_str, req_active = _extract_guard_args(a)
    if expected_str:
        payload["expected_layout_hash"] = expected_str
    if req_active:
        payload["require_active_console"] = True
    return payload


def response_to_content(resp: dict) -> tuple:
    ok = bool(resp.get("ok"))
    meta = dict(resp)
    img = meta.pop("image", None)
    blocks = []
    if isinstance(img, dict) and img.get("data_b64"):
        fmt = str(img.get("format", "jpeg")).lower()
        mime = "image/png" if fmt == "png" else "image/jpeg"
        img_x = img.get("x", 0)
        img_y = img.get("y", 0)
        img_w = img.get("width", 0)
        img_h = img.get("height", 0)
        meta["shot_format"] = fmt
        meta["shot_bytes"] = img.get("bytes")
        meta["shot_size"] = [img_w, img_h]
        meta["shot_rect"] = [img_x, img_y, img_w, img_h]
        meta["x"] = img_x
        meta["y"] = img_y
        for key in ("orig_width", "orig_height", "scale_x", "scale_y"):
            if img.get(key) is not None:
                meta[key] = img[key]
        if img.get("orig_width"):
            meta["shot_orig_size"] = [img.get("orig_width"), img.get("orig_height")]
        blocks.append({"type": "text", "text": json.dumps(meta, ensure_ascii=False)})
        blocks.append({"type": "image", "data": img["data_b64"], "mimeType": mime})
    else:
        blocks.append({"type": "text", "text": json.dumps(meta, ensure_ascii=False)})
    return ok, blocks


def dispatch_tool(name: str, a: dict) -> tuple:
    try:
        cli = _get_cli_module()
        cfg = cli.load_default_config(os.environ.get("WIN_SSH_GUI_CONFIG", ""))
        timeout = 20

        if name == "win_gui_ping":
            payload = {"action": "ping"}
        elif name == "win_gui_status":
            payload = {"action": "status"}
        elif name == "win_gui_shot":
            payload = {
                "action": "shot",
                "format": "png" if a.get("png") else "jpeg",
                "quality": int(a.get("quality", 82)),
                "monitor": int(a.get("monitor", -1)),
                "virtual_screen": bool(a.get("virtual_screen", False)),
                "max_width": int(a.get("max_width", 1280)),
            }
        elif name == "win_gui_uia":
            payload = {"action": "uia", "max": int(a.get("max", 60)), "depth": int(a.get("depth", 8))}
        elif name == "win_gui_focus":
            payload = {"action": "focus", "query": str(a["query"])}
        elif name == "win_gui_click":
            payload = _apply_guard_args(
                {
                    "action": "click",
                    "x": int(a["x"]),
                    "y": int(a["y"]),
                    "right": bool(a.get("right", False)),
                    "double": bool(a.get("double", False)),
                    "wait_ms": int(a.get("wait_ms", 350)),
                },
                a,
            )
        elif name == "win_gui_click_uia":
            expected_str, req_active = _extract_guard_args(a)
            click_resp = cli.execute_click_uia(
                cfg,
                query=str(a["query"]),
                role=str(a.get("role", "")),
                right=bool(a.get("right", False)),
                double=bool(a.get("double", False)),
                wait_ms=int(a.get("wait_ms", 350)),
                max_items=int(a.get("max", 80)),
                depth=int(a.get("depth", 8)),
                expected_layout_hash=expected_str,
                require_active_console=req_active,
                timeout=20,
            )
            return response_to_content(click_resp)
        elif name == "win_gui_drag":
            steps = int(a.get("steps", 12))
            step_ms = int(a.get("step_ms", 15))
            wait_ms = int(a.get("wait_ms", 250))
            payload = _apply_guard_args(
                {
                    "action": "drag",
                    "x1": int(a["x1"]),
                    "y1": int(a["y1"]),
                    "x2": int(a["x2"]),
                    "y2": int(a["y2"]),
                    "steps": steps,
                    "step_ms": step_ms,
                    "right": bool(a.get("right", False)),
                    "wait_ms": wait_ms,
                },
                a,
            )
            timeout = max(20, int((max(1, min(100, steps)) * max(0, min(200, step_ms)) + max(0, wait_ms)) / 1000.0) + 15)
        elif name == "win_gui_scroll":
            payload = _apply_guard_args(
                {
                    "action": "scroll",
                    "x": int(a["x"]),
                    "y": int(a["y"]),
                    "delta": int(a.get("delta", -600)),
                },
                a,
            )
        elif name == "win_gui_type":
            txt = str(a["text"])
            wait_ms = int(a.get("wait_ms", 150))
            payload = _apply_guard_args({"action": "type", "text": txt, "wait_ms": wait_ms}, a)
            timeout = max(20, int(len(txt) * 0.02 + max(0, wait_ms) / 1000.0) + 15)
        elif name == "win_gui_key":
            wait_ms = int(a.get("wait_ms", 200))
            payload = _apply_guard_args({"action": "key", "combo": str(a["combo"]), "wait_ms": wait_ms}, a)
            timeout = max(20, int(max(0, wait_ms) / 1000.0) + 15)
        elif name == "win_gui_clipboard":
            payload = {"action": "clipboard", "mode": str(a["mode"]), "text": str(a.get("text", ""))}
        elif name == "win_gui_batch":
            steps = a["steps"]
            if not isinstance(steps, list):
                raise ValueError("steps must be a list")
            payload = _apply_guard_args({"action": "batch", "steps": steps}, a)
            timeout = cli.estimate_batch_timeout(steps)
        else:
            return False, [{"type": "text", "text": json.dumps({"ok": False, "error": f"Unknown tool: {name}"})}]

        resp = cli.send_request(cfg, payload, timeout=timeout)
        return response_to_content(resp)
    except (KeyError, ValueError, TypeError) as exc:
        return False, [{"type": "text", "text": json.dumps({"ok": False, "error": f"Invalid arguments: {exc}"})}]
    except Exception as exc:
        return False, [{"type": "text", "text": json.dumps({"ok": False, "error": str(exc)})}]


def reply(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> None:
    while True:
        line = sys.stdin.readline()
        if not line:
            break
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            if not isinstance(req, dict):
                raise ValueError("JSON-RPC request must be an object")
        except Exception as exc:
            reply({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}})
            continue

        rid = req.get("id")
        method = req.get("method")
        if not isinstance(method, str):
            if rid is not None:
                reply({"jsonrpc": "2.0", "id": rid, "error": {"code": -32600, "message": "Invalid Request: method must be a string"}})
            continue
        if method.startswith("notifications/"):
            continue
        if method == "initialize":
            res = {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "win-ssh-gui", "version": VERSION},
            }
            if rid is not None:
                reply({"jsonrpc": "2.0", "id": rid, "result": res})
        elif method == "ping":
            if rid is not None:
                reply({"jsonrpc": "2.0", "id": rid, "result": {}})
        elif method == "tools/list":
            if rid is not None:
                reply({"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOLS}})
        elif method == "tools/call":
            params = req.get("params")
            if not isinstance(params, dict):
                if rid is not None:
                    reply({"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": "Invalid params: expected object"}})
                continue
            tool_args = params.get("arguments")
            if tool_args is None:
                tool_args = {}
            if not isinstance(tool_args, dict):
                if rid is not None:
                    reply({"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": "Invalid params: arguments must be an object"}})
                continue
            ok, content = dispatch_tool(str(params.get("name", "")), tool_args)
            if rid is not None:
                reply({"jsonrpc": "2.0", "id": rid, "result": {"content": content, "isError": not ok}})
        else:
            if rid is not None:
                reply({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"Method not found: {method}"}})


if __name__ == "__main__":
    main()
