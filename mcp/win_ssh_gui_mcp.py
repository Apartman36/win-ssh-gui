#!/usr/bin/env python3
"""Zero-dependency stdio MCP server adapter for win-ssh-gui v1.5.0.

Compatible with Antigravity CLI, Claude Code, Codex, Cursor, OpenClaw, and Hermes Agent.
Uses JSON-RPC 2.0 over stdin/stdout without requiring external MCP SDK packages.
Supports both zero-SSH local Windows mode (--local / WIN_SSH_GUI_LOCAL=1) and
remote SSH tunneling, with lazy connection (never fails startup when desktop is locked),
in-process CLI dispatch, native MCP image blocks, and optional policy guardrails
(--read-only, --disable-tools, --require-active-console).
"""
import argparse
import importlib.machinery
import importlib.util
import json
import os
import sys
from pathlib import Path

VERSION = "1.5.0"
CLI = os.environ.get("WIN_SSH_GUI_CLI", str(Path(__file__).resolve().parent.parent / "cli" / "win-ssh-gui"))

READ_ONLY_TOOLS = frozenset({
    "win_gui_ping",
    "win_gui_status",
    "win_gui_shot",
    "win_gui_uia",
})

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
        "description": "Check Windows listener health, version, PID, RAM usage, session_id, is_active_console, and layout_hash.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "win_gui_status",
        "description": "Get Windows lock status, session_id, is_active_console, layout_hash, active window (including virtual desktop visibility), monitors, and top-level windows with bounds.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "win_gui_shot",
        "description": "Capture a DPI-aware screenshot of the Windows desktop, active window, or explicit physical region (returns native MCP image content + metadata including layout_hash, session_id, and scaling; defaults to max_width=1280, pass 0 for native 1:1).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "png": {"type": "boolean", "default": False},
                "monitor": {"type": "integer", "default": -1},
                "virtual_screen": {"type": "boolean", "default": False},
                "active_window": {"type": "boolean", "default": False, "description": "Capture only the foreground window bounds."},
                "region": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "minItems": 4,
                    "maxItems": 4,
                    "description": "Optional explicit physical capture rect [x, y, width, height].",
                },
                "max_width": {"type": "integer", "default": 1280},
                "quality": {"type": "integer", "default": 82},
            },
        },
    },
    {
        "name": "win_gui_uia",
        "description": "Inspect the Windows UI Automation accessibility tree of the foreground window (with bounded wall-clock timeout_ms).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "max": {"type": "integer", "default": 60},
                "depth": {"type": "integer", "default": 8},
                "timeout_ms": {"type": "integer", "default": 2500, "description": "Wall-clock walk budget in ms (200..10000)."},
            },
        },
    },
    {
        "name": "win_gui_focus",
        "description": "Focus or manage a Windows window by process name or title substring (supports focus/maximize/minimize/restore/close and optional move/resize rect).",
        "inputSchema": {
            "type": "object",
            "properties": _with_guard_props({
                "query": {"type": "string"},
                "state": {
                    "type": "string",
                    "enum": ["focus", "maximize", "minimize", "restore", "close"],
                    "default": "focus",
                },
                "rect": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "minItems": 4,
                    "maxItems": 4,
                    "description": "Optional physical target bounds [x, y, width, height] to move/resize the window.",
                },
            }),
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
                "timeout_ms": {"type": "integer", "default": 2500},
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
        "description": "Type Unicode text (layout-independent) via SendInput KEYEVENTF_UNICODE, or fast Unicode clipboard paste (with optional clear and press_enter).",
        "inputSchema": {
            "type": "object",
            "properties": _with_guard_props({
                "text": {"type": "string"},
                "clear": {"type": "boolean", "default": False, "description": "Send Ctrl+A and Backspace before typing."},
                "paste": {"type": "boolean", "default": False, "description": "Paste via Unicode clipboard + Ctrl+V and restore previous text clipboard."},
                "press_enter": {"type": "boolean", "default": False, "description": "Press Enter after typing."},
                "wait_ms": {"type": "integer", "default": 150},
            }),
            "required": ["text"],
        },
    },
    {
        "name": "win_gui_key",
        "description": "Send a key or hotkey combo (e.g. Enter, Esc, Ctrl+K, Ctrl++).",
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
        "description": "Run a sequence of GUI actions in a single round-trip.",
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
_RUNTIME_OPTS = {
    "local": None,
    "config": "",
    "gui_port": None,
    "local_dir": "",
    "token_file": "",
    "read_only": False,
    "disable_tools": set(),
    "require_active_console": False,
}


def _configure_utf8_stdio() -> None:
    if hasattr(sys.stdin, "reconfigure"):
        try:
            sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                if os.name == "nt":
                    stream.reconfigure(encoding="utf-8", errors="replace", newline="\n")
                else:
                    stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _parse_bool_env(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def _parse_disabled_tools(raw: str) -> set:
    if not raw:
        return set()
    return {item.strip() for item in str(raw).split(",") if item.strip()}


def configure_runtime(
    local=None,
    config: str = "",
    gui_port=None,
    local_dir: str = "",
    token_file: str = "",
    read_only=None,
    disable_tools=None,
    require_active_console=None,
) -> None:
    _RUNTIME_OPTS["local"] = local
    _RUNTIME_OPTS["config"] = config or ""
    _RUNTIME_OPTS["gui_port"] = gui_port
    _RUNTIME_OPTS["local_dir"] = local_dir or ""
    _RUNTIME_OPTS["token_file"] = token_file or ""
    _RUNTIME_OPTS["read_only"] = bool(read_only) if read_only is not None else _parse_bool_env("WIN_SSH_GUI_READ_ONLY")
    if disable_tools is not None:
        if isinstance(disable_tools, str):
            _RUNTIME_OPTS["disable_tools"] = _parse_disabled_tools(disable_tools)
        else:
            _RUNTIME_OPTS["disable_tools"] = {str(x).strip() for x in disable_tools if str(x).strip()}
    else:
        _RUNTIME_OPTS["disable_tools"] = _parse_disabled_tools(os.environ.get("WIN_SSH_GUI_DISABLE_TOOLS", ""))
    _RUNTIME_OPTS["require_active_console"] = (
        bool(require_active_console)
        if require_active_console is not None
        else _parse_bool_env("WIN_SSH_GUI_REQUIRE_ACTIVE_CONSOLE")
    )


def _is_tool_enabled(name: str) -> bool:
    read_only = bool(_RUNTIME_OPTS.get("read_only")) or _parse_bool_env("WIN_SSH_GUI_READ_ONLY")
    if read_only and name not in READ_ONLY_TOOLS:
        return False
    disabled = set(_RUNTIME_OPTS.get("disable_tools") or ()) | _parse_disabled_tools(os.environ.get("WIN_SSH_GUI_DISABLE_TOOLS", ""))
    if name in disabled:
        return False
    return True


def get_active_tools() -> list:
    return [t for t in TOOLS if _is_tool_enabled(t["name"])]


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
    if bool(_RUNTIME_OPTS.get("require_active_console")) or _parse_bool_env("WIN_SSH_GUI_REQUIRE_ACTIVE_CONSOLE"):
        req_active = True
    return expected_str, req_active


def _apply_guard_args(payload: dict, a: dict) -> dict:
    expected_str, req_active = _extract_guard_args(a)
    if expected_str:
        payload["expected_layout_hash"] = expected_str
    if req_active:
        payload["require_active_console"] = True
    return payload


def _parse_rect_param(val, name: str) -> list:
    if not isinstance(val, list) or len(val) != 4:
        raise ValueError(f"{name} must be an array of 4 integers [x, y, width, height]")
    nums = [int(v) for v in val]
    if nums[2] <= 0 or nums[3] <= 0:
        raise ValueError(f"{name} width and height must be positive")
    return nums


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
        known = {t["name"] for t in TOOLS}
        if name not in known:
            return False, [{"type": "text", "text": json.dumps({"ok": False, "error": f"Unknown tool: {name}"})}]
        if not _is_tool_enabled(name):
            return False, [{"type": "text", "text": json.dumps({
                "ok": False,
                "error_code": "tool_disabled",
                "error": f"Tool disabled by server policy: {name}",
            })}]

        cli = _get_cli_module()
        cfg_path = _RUNTIME_OPTS.get("config") or os.environ.get("WIN_SSH_GUI_CONFIG", "")
        cfg = cli.load_default_config(
            cfg_path,
            local=_RUNTIME_OPTS.get("local"),
            gui_port=_RUNTIME_OPTS.get("gui_port"),
            local_dir=_RUNTIME_OPTS.get("local_dir") or "",
            token_file=_RUNTIME_OPTS.get("token_file") or "",
        )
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
            if a.get("active_window"):
                payload["active_window"] = True
            if a.get("region") is not None:
                payload["region"] = _parse_rect_param(a["region"], "region")
        elif name == "win_gui_uia":
            payload = {
                "action": "uia",
                "max": int(a.get("max", 60)),
                "depth": int(a.get("depth", 8)),
                "timeout_ms": int(a.get("timeout_ms", 2500)),
            }
        elif name == "win_gui_focus":
            payload = {"action": "focus", "query": str(a["query"])}
            state = str(a.get("state", "focus")).strip().lower()
            if state and state != "focus":
                if state not in ("maximize", "minimize", "restore", "close"):
                    raise ValueError(f"Invalid focus state: {state!r}")
                payload["state"] = state
            if a.get("rect") is not None:
                payload["rect"] = _parse_rect_param(a["rect"], "rect")
            _apply_guard_args(payload, a)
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
                timeout_ms=int(a.get("timeout_ms", 2500)),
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
            paste = bool(a.get("paste", False))
            payload = {"action": "type", "text": txt, "wait_ms": wait_ms}
            if a.get("clear"):
                payload["clear"] = True
            if paste:
                payload["paste"] = True
            if a.get("press_enter"):
                payload["press_enter"] = True
            _apply_guard_args(payload, a)
            if paste:
                timeout = max(20, int(max(0, wait_ms) / 1000.0) + 15)
            else:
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


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="win-ssh-gui-mcp", description="Stdio MCP server for win-ssh-gui")
    p.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    p.add_argument("--local", action="store_true", default=None, help="Direct loopback TCP mode on Windows (zero SSH)")
    p.add_argument("--config", default="", help="Path to win-ssh-gui JSON config")
    p.add_argument("--gui-port", type=int, default=None, help="Loopback listener port (default 18799)")
    p.add_argument("--local-dir", default="", help="Local install dir in --local mode")
    p.add_argument("--token-file", default="", help="Explicit local token file path in --local mode")
    p.add_argument("--read-only", action="store_true", default=None, help="Expose only read-only tools (ping, status, shot, uia)")
    p.add_argument("--disable-tools", default="", help="Comma-separated list of MCP tool names to disable")
    p.add_argument("--require-active-console", action="store_true", default=None, help="Enforce require_active_console=true on all mutating tools")
    return p


def main(argv=None) -> None:
    _configure_utf8_stdio()
    args = build_arg_parser().parse_args(argv)
    configure_runtime(
        local=args.local,
        config=args.config,
        gui_port=args.gui_port,
        local_dir=args.local_dir,
        token_file=args.token_file,
        read_only=args.read_only,
        disable_tools=args.disable_tools if args.disable_tools else None,
        require_active_console=args.require_active_console,
    )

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
                reply({"jsonrpc": "2.0", "id": rid, "result": {"tools": get_active_tools()}})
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
