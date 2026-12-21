#!/usr/bin/env python3
"""Zero-dependency stdio MCP server adapter for win-ssh-gui.

Compatible with Claude Code, Cursor, Antigravity, OpenClaw, and Hermes Agent.
Uses JSON-RPC 2.0 over stdin/stdout without requiring external MCP SDK packages.
"""
import base64
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

VERSION = "1.1.0"
CLI = os.environ.get("WIN_SSH_GUI_CLI", str(Path(__file__).resolve().parent.parent / "cli" / "win-ssh-gui"))

TOOLS = [
    {
        "name": "win_gui_ping",
        "description": "Check remote Windows listener health, version, PID, and RAM usage.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "win_gui_status",
        "description": "Get Windows lock status, active window, monitors, and top-level windows.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "win_gui_shot",
        "description": "Capture a DPI-aware screenshot of the remote Windows desktop (returns native MCP image content + metadata).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "png": {"type": "boolean", "default": False},
                "monitor": {"type": "integer", "default": -1},
                "virtual_screen": {"type": "boolean", "default": False},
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
            "properties": {
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "right": {"type": "boolean", "default": False},
                "double": {"type": "boolean", "default": False},
                "wait_ms": {"type": "integer", "default": 350},
            },
            "required": ["x", "y"],
        },
    },
    {
        "name": "win_gui_click_uia",
        "description": "Find a UI element by name or AutomationId in the foreground Windows UIA tree and click its center.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "role": {"type": "string", "default": ""},
                "right": {"type": "boolean", "default": False},
                "double": {"type": "boolean", "default": False},
                "wait_ms": {"type": "integer", "default": 350},
            },
            "required": ["query"],
        },
    },
    {
        "name": "win_gui_drag",
        "description": "Drag mouse smoothly from (x1, y1) to (x2, y2).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "x1": {"type": "integer"},
                "y1": {"type": "integer"},
                "x2": {"type": "integer"},
                "y2": {"type": "integer"},
                "steps": {"type": "integer", "default": 12},
            },
            "required": ["x1", "y1", "x2", "y2"],
        },
    },
    {
        "name": "win_gui_scroll",
        "description": "Scroll mouse wheel at (x, y). Positive delta scrolls up; negative scrolls down.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "delta": {"type": "integer", "default": -600},
            },
            "required": ["x", "y"],
        },
    },
    {
        "name": "win_gui_type",
        "description": "Type Unicode text (layout-independent) via SendInput KEYEVENTF_UNICODE.",
        "inputSchema": {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
    },
    {
        "name": "win_gui_key",
        "description": "Send a key or hotkey combo (e.g. Enter, Esc, Ctrl+K).",
        "inputSchema": {
            "type": "object",
            "properties": {"combo": {"type": "string"}},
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
            "properties": {
                "steps": {"type": "array", "items": {"type": "object"}},
            },
            "required": ["steps"],
        },
    },
]


def call_cli(args: list, timeout: int = 90) -> tuple:
    try:
        p = subprocess.run([sys.executable, CLI] + args, capture_output=True, text=True, timeout=timeout)
        out = p.stdout.strip() or p.stderr.strip()
        return (p.returncode == 0), out
    except subprocess.TimeoutExpired:
        return False, json.dumps({"ok": False, "error": f"CLI timed out after {timeout}s"})
    except Exception as exc:
        return False, json.dumps({"ok": False, "error": str(exc)})


def build_image_content(ok: bool, out: str, tmp_path: str | None) -> tuple:
    blocks = [{"type": "text", "text": out}]
    if tmp_path:
        try:
            if ok and os.path.exists(tmp_path) and os.path.getsize(tmp_path) > 0:
                raw = Path(tmp_path).read_bytes()
                mime = "image/png" if tmp_path.lower().endswith(".png") else "image/jpeg"
                blocks.append({"type": "image", "data": base64.b64encode(raw).decode("ascii"), "mimeType": mime})
        finally:
            try:
                if os.path.exists(tmp_path):
                    os.unlink(tmp_path)
            except OSError:
                pass
    return ok, blocks


def dispatch_tool(name: str, a: dict) -> tuple:
    try:
        if name == "win_gui_ping":
            ok, out = call_cli(["ping"])
            return ok, [{"type": "text", "text": out}]
        if name == "win_gui_status":
            ok, out = call_cli(["status"])
            return ok, [{"type": "text", "text": out}]
        if name == "win_gui_shot":
            ext = ".png" if a.get("png") else ".jpg"
            fd, tmp_path = tempfile.mkstemp(prefix="win-ssh-gui-", suffix=ext)
            os.close(fd)
            cmd = ["shot", "-o", tmp_path, "--monitor", str(int(a.get("monitor", -1)))]
            if a.get("png"):
                cmd.append("--png")
            if a.get("virtual_screen"):
                cmd.append("--virtual-screen")
            ok, out = call_cli(cmd)
            return build_image_content(ok, out, tmp_path)
        if name == "win_gui_uia":
            ok, out = call_cli(["uia", "--max", str(int(a.get("max", 60))), "--depth", str(int(a.get("depth", 8)))])
            return ok, [{"type": "text", "text": out}]
        if name == "win_gui_focus":
            ok, out = call_cli(["focus", "--", str(a["query"])])
            return ok, [{"type": "text", "text": out}]
        if name == "win_gui_click":
            cmd = ["click", str(int(a["x"])), str(int(a["y"])), "--wait-ms", str(int(a.get("wait_ms", 350)))]
            if a.get("right"):
                cmd.append("--right")
            if a.get("double"):
                cmd.append("--double")
            ok, out = call_cli(cmd)
            return ok, [{"type": "text", "text": out}]
        if name == "win_gui_click_uia":
            cmd = ["click-uia", "--wait-ms", str(int(a.get("wait_ms", 350)))]
            if a.get("role"):
                cmd += ["--role", str(a["role"])]
            if a.get("right"):
                cmd.append("--right")
            if a.get("double"):
                cmd.append("--double")
            cmd += ["--", str(a["query"])]
            ok, out = call_cli(cmd)
            return ok, [{"type": "text", "text": out}]
        if name == "win_gui_drag":
            ok, out = call_cli(["drag", str(int(a["x1"])), str(int(a["y1"])), str(int(a["x2"])), str(int(a["y2"])), "--steps", str(int(a.get("steps", 12)))])
            return ok, [{"type": "text", "text": out}]
        if name == "win_gui_scroll":
            ok, out = call_cli(["scroll", str(int(a["x"])), str(int(a["y"])), str(int(a.get("delta", -600)))])
            return ok, [{"type": "text", "text": out}]
        if name == "win_gui_type":
            ok, out = call_cli(["type", "--", str(a["text"])])
            return ok, [{"type": "text", "text": out}]
        if name == "win_gui_key":
            ok, out = call_cli(["key", "--", str(a["combo"])])
            return ok, [{"type": "text", "text": out}]
        if name == "win_gui_clipboard":
            mode = str(a["mode"])
            cmd = ["clipboard", mode]
            if mode == "set":
                cmd += ["--", str(a.get("text", ""))]
            ok, out = call_cli(cmd)
            return ok, [{"type": "text", "text": out}]
        if name == "win_gui_batch":
            steps = a["steps"]
            cmd = ["batch", json.dumps(steps, ensure_ascii=False)]
            tmp_path = None
            shot_steps = [
                s for s in steps
                if isinstance(s, dict) and (s.get("action") == "shot" or s.get("want_shot"))
            ] if isinstance(steps, list) else []
            if shot_steps:
                last_fmt = str(shot_steps[-1].get("format", "jpeg")).lower()
                ext = ".png" if last_fmt == "png" else ".jpg"
                fd, tmp_path = tempfile.mkstemp(prefix="win-ssh-gui-batch-", suffix=ext)
                os.close(fd)
                cmd += ["--shot", tmp_path]
            ok, out = call_cli(cmd, timeout=120)
            return build_image_content(ok, out, tmp_path)
        return False, [{"type": "text", "text": json.dumps({"ok": False, "error": f"Unknown tool: {name}"})}]
    except (KeyError, ValueError, TypeError) as exc:
        return False, [{"type": "text", "text": json.dumps({"ok": False, "error": f"Invalid arguments: {exc}"})}]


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
