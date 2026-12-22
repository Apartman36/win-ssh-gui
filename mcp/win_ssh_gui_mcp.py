#!/usr/bin/env python3
"""Zero-dependency stdio MCP server adapter for win-ssh-gui v2.0.1.

Compatible with Antigravity CLI, Claude Code, Codex, Cursor, OpenClaw, and Hermes Agent.
Uses JSON-RPC 2.0 over stdin/stdout without requiring external MCP SDK packages.
Supports both zero-SSH local Windows mode (--local / WIN_SSH_GUI_LOCAL=1) and
remote persistent SSH tunneling, with lazy connection (never fails startup when desktop
is locked), persistent keep-alive connections, v2 mutual HMAC authentication, fused
post-action screenshots, Set-of-Marks annotation, bounded wait_for, MCP tool annotations
(without structuredContent), and policy guardrails (--read-only, --disable-tools,
--require-active-console).
"""
import argparse
import importlib.machinery
import importlib.util
import json
import os
import sys
from pathlib import Path

VERSION = "2.0.1"
SUPPORTED_PROTOCOL_VERSIONS = ("2024-11-05", "2025-03-26", "2025-06-18")
CLI = os.environ.get("WIN_SSH_GUI_CLI", str(Path(__file__).resolve().parent.parent / "cli" / "win-ssh-gui"))

READ_ONLY_TOOLS = frozenset({
    "win_gui_ping",
    "win_gui_status",
    "win_gui_shot",
    "win_gui_uia",
    "win_gui_wait_for",
})

BATCH_ACTION_TO_TOOL = {
    "ping": "win_gui_ping",
    "status": "win_gui_status",
    "shot": "win_gui_shot",
    "uia": "win_gui_uia",
    "wait_for": "win_gui_wait_for",
    "focus": "win_gui_focus",
    "click": "win_gui_click",
    "click_uia": "win_gui_click_uia",
    "drag": "win_gui_drag",
    "scroll": "win_gui_scroll",
    "type": "win_gui_type",
    "key": "win_gui_key",
    "clipboard": "win_gui_clipboard",
}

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

POST_SHOT_SCHEMA_PROPERTIES = {
    "want_shot": {
        "type": "boolean",
        "default": False,
        "description": "If true, capture and return a post-action screenshot in the same round-trip (cuts agent turns in half).",
    },
    "shot_max_width": {
        "type": "integer",
        "default": 1280,
        "description": "Downscale post-action screenshot to max width in px when want_shot=true (0 = native 1:1).",
    },
    "shot_active_window": {
        "type": "boolean",
        "default": False,
        "description": "Capture only the foreground window when want_shot=true.",
    },
    "shot_annotate": {
        "type": "boolean",
        "default": False,
        "description": "Overlay high-contrast Set-of-Marks UIA badges [1..N] when want_shot=true.",
    },
    "shot_png": {
        "type": "boolean",
        "default": False,
        "description": "Use lossless PNG instead of JPEG when want_shot=true.",
    },
    "shot_quality": {
        "type": "integer",
        "default": 82,
        "description": "JPEG quality (1..100) when want_shot=true.",
    },
}

ANNOT_READ_ONLY = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}

ANNOT_WINDOW_OP = {
    "readOnlyHint": False,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}

ANNOT_MUTATING = {
    "readOnlyHint": False,
    "destructiveHint": True,
    "idempotentHint": False,
    "openWorldHint": True,
}


def _with_guard_props(props: dict) -> dict:
    merged = dict(props)
    merged.update(GUARD_SCHEMA_PROPERTIES)
    return merged


def _with_guard_and_shot_props(props: dict) -> dict:
    merged = dict(props)
    merged.update(POST_SHOT_SCHEMA_PROPERTIES)
    merged.update(GUARD_SCHEMA_PROPERTIES)
    return merged


def _with_shot_props(props: dict) -> dict:
    merged = dict(props)
    merged.update(POST_SHOT_SCHEMA_PROPERTIES)
    return merged


TOOLS = [
    {
        "name": "win_gui_ping",
        "description": "Check Windows listener health, version, PID, RAM usage, session_id, is_active_console, and layout_hash.",
        "annotations": ANNOT_READ_ONLY,
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "win_gui_status",
        "description": "Get Windows lock/secure-desktop status, session_id, is_active_console, layout_hash, active window (with virtual desktop and modal popup info), monitors, and visible top-level windows with bounds.",
        "annotations": ANNOT_READ_ONLY,
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "win_gui_shot",
        "description": "Capture a DPI-aware screenshot of the Windows desktop, active window, or physical region. Supports optional Set-of-Marks UIA annotation (annotate=true) and frame_hash unchanged skipping (if_changed_from). Returns native MCP image content + physical shot_rect, shot_size, scale_x/y, frame_hash, and layout_hash.",
        "annotations": ANNOT_READ_ONLY,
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
                "annotate": {"type": "boolean", "default": False, "description": "Overlay high-contrast Set-of-Marks UIA badges [1..N] and return clickable element indices + annotation_id."},
                "annotate_max": {"type": "integer", "default": 60, "description": "Max UIA elements to annotate when annotate=true."},
                "if_changed_from": {"type": "string", "default": "", "description": "Optional previous 16-hex frame_hash; skips encoding and returns unchanged=true if screen did not change."},
            },
        },
    },
    {
        "name": "win_gui_uia",
        "description": "Inspect the Windows UI Automation accessibility tree of the foreground window (CacheRequest-batched with bounded wall-clock timeout_ms and RuntimeId cycle guard).",
        "annotations": ANNOT_READ_ONLY,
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
        "name": "win_gui_wait_for",
        "description": "Wait on the Windows side until a window title, active window, UIA element text, or screen frame_hash change matches (bounded timeout_ms, optional fused want_shot).",
        "annotations": ANNOT_READ_ONLY,
        "inputSchema": {
            "type": "object",
            "properties": _with_shot_props({
                "window_title": {"type": "string", "default": "", "description": "Wait until any visible top-level window title/process matches substring."},
                "active_window": {"type": "string", "default": "", "description": "Wait until foreground window title/process matches substring."},
                "uia_text": {"type": "string", "default": "", "description": "Wait until foreground UIA tree contains matching element name/id."},
                "role": {"type": "string", "default": "", "description": "Optional UIA role filter when using uia_text."},
                "frame_change": {"type": "boolean", "default": False, "description": "Wait until screen luma frame_hash changes."},
                "from_frame_hash": {"type": "string", "default": "", "description": "Optional baseline frame_hash for frame_change (auto-captured if omitted)."},
                "monitor": {"type": "integer", "default": -1},
                "virtual_screen": {"type": "boolean", "default": False},
                "capture_active_window": {"type": "boolean", "default": False},
                "region": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "minItems": 4,
                    "maxItems": 4,
                },
                "timeout_ms": {"type": "integer", "default": 5000, "description": "Wait budget in ms (200..30000)."},
                "poll_ms": {"type": "integer", "default": 200, "description": "Poll interval in ms (50..2000)."},
            }),
        },
    },
    {
        "name": "win_gui_focus",
        "description": "Focus or manage a Windows window by process name or title substring (supports focus/maximize/minimize/restore/close, optional move/resize rect, and optional fused want_shot).",
        "annotations": ANNOT_WINDOW_OP,
        "inputSchema": {
            "type": "object",
            "properties": _with_guard_and_shot_props({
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
        "description": "Click at physical screen coordinates (x, y) OR annotated Set-of-Marks element uia_index via Win32 SendInput (with off-screen dead-gap validation and optional fused want_shot).",
        "annotations": ANNOT_MUTATING,
        "inputSchema": {
            "type": "object",
            "properties": _with_guard_and_shot_props({
                "x": {"type": "integer", "description": "Physical screen X coordinate (required unless uia_index is set)."},
                "y": {"type": "integer", "description": "Physical screen Y coordinate (required unless uia_index is set)."},
                "uia_index": {"type": "integer", "default": 0, "description": "1-based element index from win_gui_shot(annotate=true)."},
                "annotation_id": {"type": "string", "default": "", "description": "Optional annotation_id guard from win_gui_shot(annotate=true)."},
                "right": {"type": "boolean", "default": False},
                "double": {"type": "boolean", "default": False},
                "wait_ms": {"type": "integer", "default": 350},
            }),
        },
    },
    {
        "name": "win_gui_click_uia",
        "description": "Find a UI element by name or AutomationId in the foreground Windows UIA tree and click its center (with optional fused want_shot).",
        "annotations": ANNOT_MUTATING,
        "inputSchema": {
            "type": "object",
            "properties": _with_guard_and_shot_props({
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
        "description": "Drag mouse smoothly from (x1, y1) to (x2, y2) with guaranteed mouse-up release and optional fused want_shot.",
        "annotations": ANNOT_MUTATING,
        "inputSchema": {
            "type": "object",
            "properties": _with_guard_and_shot_props({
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
        "description": "Scroll mouse wheel at (x, y). Positive delta scrolls up; negative scrolls down. Supports optional fused want_shot.",
        "annotations": ANNOT_WINDOW_OP,
        "inputSchema": {
            "type": "object",
            "properties": _with_guard_and_shot_props({
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "delta": {"type": "integer", "default": -600},
                "wait_ms": {"type": "integer", "default": 300},
            }),
            "required": ["x", "y"],
        },
    },
    {
        "name": "win_gui_type",
        "description": "Type Unicode text (layout-independent) via fast batched SendInput KEYEVENTF_UNICODE, or multi-format-safe clipboard paste (with optional uia_index click-before-type, clear, press_enter, and fused want_shot).",
        "annotations": ANNOT_MUTATING,
        "inputSchema": {
            "type": "object",
            "properties": _with_guard_and_shot_props({
                "text": {"type": "string"},
                "uia_index": {"type": "integer", "default": 0, "description": "Optional 1-based element index from win_gui_shot(annotate=true) to click before typing."},
                "annotation_id": {"type": "string", "default": "", "description": "Optional annotation_id guard when uia_index is set."},
                "clear": {"type": "boolean", "default": False, "description": "Send Ctrl+A and Backspace before typing."},
                "paste": {"type": "boolean", "default": False, "description": "Paste via Unicode clipboard + Ctrl+V while preserving previous multi-format clipboard."},
                "paste_delay_ms": {"type": "integer", "default": 150, "description": "Wait before restoring clipboard after Ctrl+V (50..1000 ms)."},
                "press_enter": {"type": "boolean", "default": False, "description": "Press Enter after typing."},
                "wait_ms": {"type": "integer", "default": 150},
            }),
            "required": ["text"],
        },
    },
    {
        "name": "win_gui_key",
        "description": "Send a key or hotkey combo (e.g. Enter, Esc, Ctrl+K, Ctrl++, PageUp, Win+D) with optional fused want_shot.",
        "annotations": ANNOT_MUTATING,
        "inputSchema": {
            "type": "object",
            "properties": _with_guard_and_shot_props({
                "combo": {"type": "string"},
                "wait_ms": {"type": "integer", "default": 200},
            }),
            "required": ["combo"],
        },
    },
    {
        "name": "win_gui_clipboard",
        "description": "Get or set Windows Unicode clipboard text (supports fail-closed session/layout guardrails).",
        "annotations": ANNOT_MUTATING,
        "inputSchema": {
            "type": "object",
            "properties": _with_guard_props({
                "mode": {"type": "string", "enum": ["get", "set"]},
                "text": {"type": "string", "default": ""},
            }),
            "required": ["mode"],
        },
    },
    {
        "name": "win_gui_batch",
        "description": "Run a sequence of GUI actions in a single round-trip (up to 100 steps, optional fused want_shot).",
        "annotations": ANNOT_MUTATING,
        "inputSchema": {
            "type": "object",
            "properties": _with_guard_and_shot_props({
                "steps": {"type": "array", "items": {"type": "object"}},
            }),
            "required": ["steps"],
        },
    },
]

_CLI_MOD = None
_CFG_CACHE = {"key": None, "cfg": None}
_RUNTIME_OPTS = {
    "local": None,
    "config": "",
    "gui_port": None,
    "local_dir": "",
    "token_file": "",
    "read_only": None,
    "disable_tools": None,
    "require_active_console": None,
}

_CONFIG_ENV_KEYS = (
    "WIN_SSH_GUI_CONFIG",
    "WIN_SSH_GUI_LOCAL",
    "WIN_SSH_GUI_AUTO_INIT",
    "WIN_SSH_GUI_LOCAL_DIR",
    "WIN_SSH_GUI_TOKEN_FILE",
    "WIN_SSH_GUI_HOST",
    "WIN_SSH_GUI_SSH_PORT",
    "WIN_SSH_GUI_KEY",
    "WIN_SSH_GUI_PORT",
    "WIN_SSH_GUI_TASK",
    "WIN_SSH_GUI_REMOTE_DIR",
    "WIN_SSH_GUI_EXE_NAME",
    "WIN_SSH_GUI_TOKEN_NAME",
    "WIN_SSH_GUI_TOKEN_CACHE",
    "WIN_SSH_GUI_CONTROL_PERSIST",
)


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
    _RUNTIME_OPTS["read_only"] = bool(read_only) if read_only is not None else None
    if disable_tools is not None:
        if isinstance(disable_tools, str):
            _RUNTIME_OPTS["disable_tools"] = _parse_disabled_tools(disable_tools)
        else:
            _RUNTIME_OPTS["disable_tools"] = {str(x).strip() for x in disable_tools if str(x).strip()}
    else:
        _RUNTIME_OPTS["disable_tools"] = None
    _RUNTIME_OPTS["require_active_console"] = bool(require_active_console) if require_active_console is not None else None
    _CFG_CACHE["key"] = None
    _CFG_CACHE["cfg"] = None


def _is_tool_enabled(name: str) -> bool:
    ro_opt = _RUNTIME_OPTS.get("read_only")
    read_only = bool(ro_opt) if ro_opt is not None else _parse_bool_env("WIN_SSH_GUI_READ_ONLY")
    if read_only and name not in READ_ONLY_TOOLS:
        return False
    dis_opt = _RUNTIME_OPTS.get("disable_tools")
    disabled = set(dis_opt) if dis_opt is not None else _parse_disabled_tools(os.environ.get("WIN_SSH_GUI_DISABLE_TOOLS", ""))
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


def _get_cached_config(cli) -> dict:
    cfg_path = _RUNTIME_OPTS.get("config") or os.environ.get("WIN_SSH_GUI_CONFIG", "")
    resolved_path = Path(cfg_path) if cfg_path else cli.DEFAULT_CONFIG_PATH
    try:
        st = resolved_path.stat()
        mtime_ns = (st.st_mtime_ns, st.st_size)
    except OSError:
        mtime_ns = None
    env_sig = tuple((k, os.environ.get(k, "")) for k in _CONFIG_ENV_KEYS)
    cache_key = (
        str(resolved_path),
        mtime_ns,
        _RUNTIME_OPTS.get("local"),
        _RUNTIME_OPTS.get("gui_port"),
        _RUNTIME_OPTS.get("local_dir") or "",
        _RUNTIME_OPTS.get("token_file") or "",
        env_sig,
    )
    if _CFG_CACHE["key"] == cache_key and _CFG_CACHE["cfg"] is not None:
        return dict(_CFG_CACHE["cfg"])
    cfg = cli.load_default_config(
        cfg_path,
        local=_RUNTIME_OPTS.get("local"),
        gui_port=_RUNTIME_OPTS.get("gui_port"),
        local_dir=_RUNTIME_OPTS.get("local_dir") or "",
        token_file=_RUNTIME_OPTS.get("token_file") or "",
    )
    _CFG_CACHE["key"] = cache_key
    _CFG_CACHE["cfg"] = dict(cfg)
    return cfg


def _as_bool(a: dict, key: str, default: bool = False) -> bool:
    if key not in a or a[key] is None:
        return default
    val = a[key]
    if not isinstance(val, bool):
        raise TypeError(f"{key} must be a boolean")
    return val


def _as_int(a: dict, key: str, default=None, required: bool = False):
    if key not in a or a[key] is None:
        if required:
            raise KeyError(key)
        return default
    val = a[key]
    if isinstance(val, bool) or not isinstance(val, int):
        raise TypeError(f"{key} must be an integer")
    return val


def _as_str(a: dict, key: str, default: str = "", required: bool = False) -> str:
    if key not in a or a[key] is None:
        if required:
            raise TypeError(f"{key} must be a string")
        return default
    val = a[key]
    if not isinstance(val, str):
        raise TypeError(f"{key} must be a string")
    return val


def _extract_guard_args(a: dict) -> tuple:
    expected_str = _as_str(a, "expected_layout_hash", default="").strip()
    req_active = _as_bool(a, "require_active_console", default=False)
    force_opt = _RUNTIME_OPTS.get("require_active_console")
    force_active = bool(force_opt) if force_opt is not None else _parse_bool_env("WIN_SSH_GUI_REQUIRE_ACTIVE_CONSOLE")
    if force_active:
        req_active = True
    return expected_str, req_active


def _apply_guard_args(payload: dict, a: dict) -> dict:
    expected_str, req_active = _extract_guard_args(a)
    if expected_str:
        payload["expected_layout_hash"] = expected_str
    if req_active:
        payload["require_active_console"] = True
    return payload


def _apply_post_shot_args(payload: dict, a: dict) -> dict:
    want_shot = _as_bool(a, "want_shot", default=False)
    if not want_shot:
        return payload
    payload["want_shot"] = True
    payload["format"] = "png" if _as_bool(a, "shot_png", default=False) else "jpeg"
    payload["quality"] = _as_int(a, "shot_quality", default=82)
    payload["max_width"] = _as_int(a, "shot_max_width", default=1280)
    if _as_bool(a, "shot_active_window", default=False):
        payload["shot_active_window"] = True
    if _as_bool(a, "shot_annotate", default=False):
        payload["annotate"] = True
    return payload


def _parse_rect_param(val, name: str) -> list:
    if not isinstance(val, list) or len(val) != 4:
        raise ValueError(f"{name} must be an array of 4 integers [x, y, width, height]")
    nums = []
    for v in val:
        if isinstance(v, bool) or not isinstance(v, int):
            raise TypeError(f"{name} must contain 4 integers")
        nums.append(v)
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
        orig_w = img.get("orig_width", img_w)
        orig_h = img.get("orig_height", img_h)
        meta["shot_format"] = fmt
        meta["shot_bytes"] = img.get("bytes")
        meta["shot_size"] = [img_w, img_h]
        meta["shot_rect"] = [img_x, img_y, orig_w, orig_h]
        meta["x"] = img_x
        meta["y"] = img_y
        for key in ("orig_width", "orig_height", "scale_x", "scale_y", "frame_hash"):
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
        cfg = _get_cached_config(cli)
        timeout = 20

        if name == "win_gui_ping":
            payload = {"action": "ping"}
        elif name == "win_gui_status":
            payload = {"action": "status"}
        elif name == "win_gui_shot":
            payload = {
                "action": "shot",
                "format": "png" if _as_bool(a, "png", default=False) else "jpeg",
                "quality": _as_int(a, "quality", default=82),
                "monitor": _as_int(a, "monitor", default=-1),
                "virtual_screen": _as_bool(a, "virtual_screen", default=False),
                "max_width": _as_int(a, "max_width", default=1280),
            }
            if _as_bool(a, "active_window", default=False):
                payload["active_window"] = True
            if _as_bool(a, "annotate", default=False):
                payload["annotate"] = True
                payload["annotate_max"] = _as_int(a, "annotate_max", default=60)
            if_changed = _as_str(a, "if_changed_from", default="").strip()
            if if_changed:
                payload["if_changed_from"] = if_changed
            if a.get("region") is not None:
                payload["region"] = _parse_rect_param(a["region"], "region")
        elif name == "win_gui_uia":
            uia_to = _as_int(a, "timeout_ms", default=2500)
            payload = {
                "action": "uia",
                "max": _as_int(a, "max", default=60),
                "depth": _as_int(a, "depth", default=8),
                "timeout_ms": uia_to,
            }
            timeout = cli.calc_action_timeout(0, extra_ms=min(10000, max(200, uia_to)) + 500)
        elif name == "win_gui_wait_for":
            timeout_ms = _as_int(a, "timeout_ms", default=5000)
            poll_ms = _as_int(a, "poll_ms", default=200)
            payload = {
                "action": "wait_for",
                "timeout_ms": timeout_ms,
                "poll_ms": poll_ms,
            }
            wt = _as_str(a, "window_title", default="").strip()
            aw = _as_str(a, "active_window", default="").strip()
            ut = _as_str(a, "uia_text", default="").strip()
            fc = _as_bool(a, "frame_change", default=False)
            if not (wt or aw or ut or fc):
                raise ValueError("wait_for requires at least one of window_title, active_window, uia_text, or frame_change=true")
            if wt:
                payload["window_title"] = wt
            if aw:
                payload["active_window"] = aw
            if ut:
                payload["uia_text"] = ut
                role_val = _as_str(a, "role", default="").strip()
                if role_val:
                    payload["role"] = role_val
            if fc:
                payload["frame_change"] = True
                payload["monitor"] = _as_int(a, "monitor", default=-1)
                from_h = _as_str(a, "from_frame_hash", default="").strip()
                if from_h:
                    payload["from_frame_hash"] = from_h
                if _as_bool(a, "virtual_screen", default=False):
                    payload["virtual_screen"] = True
                if _as_bool(a, "capture_active_window", default=False):
                    payload["capture_active_window"] = True
                if a.get("region") is not None:
                    payload["region"] = _parse_rect_param(a["region"], "region")
            _apply_post_shot_args(payload, a)
            timeout = max(20, int(max(200, min(30000, timeout_ms)) / 1000.0) + 15)
        elif name == "win_gui_focus":
            payload = {"action": "focus", "query": _as_str(a, "query", required=True)}
            state = _as_str(a, "state", default="focus").strip().lower()
            if state and state != "focus":
                if state not in ("maximize", "minimize", "restore", "close"):
                    raise ValueError(f"Invalid focus state: {state!r}")
                payload["state"] = state
            if a.get("rect") is not None:
                payload["rect"] = _parse_rect_param(a["rect"], "rect")
            _apply_post_shot_args(payload, a)
            _apply_guard_args(payload, a)
        elif name == "win_gui_click":
            uia_idx = _as_int(a, "uia_index", default=0)
            wait_ms = _as_int(a, "wait_ms", default=350)
            payload = {
                "action": "click",
                "right": _as_bool(a, "right", default=False),
                "double": _as_bool(a, "double", default=False),
                "wait_ms": wait_ms,
            }
            if uia_idx > 0:
                payload["uia_index"] = uia_idx
                annot_id = _as_str(a, "annotation_id", default="").strip()
                if annot_id:
                    payload["annotation_id"] = annot_id
            else:
                payload["x"] = _as_int(a, "x", required=True)
                payload["y"] = _as_int(a, "y", required=True)
            _apply_post_shot_args(payload, a)
            _apply_guard_args(payload, a)
            timeout = cli.calc_action_timeout(wait_ms)
        elif name == "win_gui_click_uia":
            expected_str, req_active = _extract_guard_args(a)
            want_shot = _as_bool(a, "want_shot", default=False)
            cuia_wait = _as_int(a, "wait_ms", default=350)
            cuia_to = _as_int(a, "timeout_ms", default=2500)
            click_resp = cli.execute_click_uia(
                cfg,
                query=_as_str(a, "query", required=True),
                role=_as_str(a, "role", default=""),
                right=_as_bool(a, "right", default=False),
                double=_as_bool(a, "double", default=False),
                wait_ms=cuia_wait,
                max_items=_as_int(a, "max", default=80),
                depth=_as_int(a, "depth", default=8),
                timeout_ms=cuia_to,
                want_shot=want_shot,
                fmt="png" if _as_bool(a, "shot_png", default=False) else "jpeg",
                quality=_as_int(a, "shot_quality", default=82),
                max_width=_as_int(a, "shot_max_width", default=1280) if want_shot else 0,
                shot_active_window=_as_bool(a, "shot_active_window", default=False),
                shot_annotate=_as_bool(a, "shot_annotate", default=False),
                expected_layout_hash=expected_str,
                require_active_console=req_active,
            )
            return response_to_content(click_resp)
        elif name == "win_gui_drag":
            steps = _as_int(a, "steps", default=12)
            step_ms = _as_int(a, "step_ms", default=15)
            wait_ms = _as_int(a, "wait_ms", default=250)
            payload = {
                "action": "drag",
                "x1": _as_int(a, "x1", required=True),
                "y1": _as_int(a, "y1", required=True),
                "x2": _as_int(a, "x2", required=True),
                "y2": _as_int(a, "y2", required=True),
                "steps": steps,
                "step_ms": step_ms,
                "right": _as_bool(a, "right", default=False),
                "wait_ms": wait_ms,
            }
            _apply_post_shot_args(payload, a)
            _apply_guard_args(payload, a)
            drag_ms = max(2, min(100, steps)) * max(5, min(200, step_ms)) + 250
            timeout = cli.calc_action_timeout(wait_ms, extra_ms=drag_ms)
        elif name == "win_gui_scroll":
            wait_ms = _as_int(a, "wait_ms", default=300)
            payload = {
                "action": "scroll",
                "x": _as_int(a, "x", required=True),
                "y": _as_int(a, "y", required=True),
                "delta": _as_int(a, "delta", default=-600),
                "wait_ms": wait_ms,
            }
            _apply_post_shot_args(payload, a)
            _apply_guard_args(payload, a)
            timeout = cli.calc_action_timeout(wait_ms)
        elif name == "win_gui_type":
            txt = _as_str(a, "text", required=True)
            wait_ms = _as_int(a, "wait_ms", default=150)
            paste = _as_bool(a, "paste", default=False)
            paste_delay = _as_int(a, "paste_delay_ms", default=150)
            payload = {"action": "type", "text": txt, "wait_ms": wait_ms}
            uia_idx = _as_int(a, "uia_index", default=0)
            if uia_idx > 0:
                payload["uia_index"] = uia_idx
                annot_id = _as_str(a, "annotation_id", default="").strip()
                if annot_id:
                    payload["annotation_id"] = annot_id
            if _as_bool(a, "clear", default=False):
                payload["clear"] = True
            if paste:
                payload["paste"] = True
                if paste_delay != 150:
                    payload["paste_delay_ms"] = paste_delay
            if _as_bool(a, "press_enter", default=False):
                payload["press_enter"] = True
            _apply_post_shot_args(payload, a)
            _apply_guard_args(payload, a)
            if paste:
                timeout = cli.calc_action_timeout(wait_ms, extra_ms=min(1000, max(50, paste_delay)) + 200)
            else:
                timeout = cli.calc_action_timeout(wait_ms, extra_ms=len(txt) * 5 + 200)
        elif name == "win_gui_key":
            wait_ms = _as_int(a, "wait_ms", default=200)
            payload = {"action": "key", "combo": _as_str(a, "combo", required=True), "wait_ms": wait_ms}
            _apply_post_shot_args(payload, a)
            _apply_guard_args(payload, a)
            timeout = cli.calc_action_timeout(wait_ms)
        elif name == "win_gui_clipboard":
            mode = _as_str(a, "mode", required=True).strip().lower()
            if mode not in ("get", "set"):
                raise ValueError(f"Invalid clipboard mode: {mode!r}")
            clip_text = _as_str(a, "text", required=(mode == "set"), default="")
            payload = {"action": "clipboard", "mode": mode, "text": clip_text}
            _apply_guard_args(payload, a)
        elif name == "win_gui_batch":
            steps = a["steps"]
            if not isinstance(steps, list):
                raise ValueError("steps must be a list")
            for idx, st in enumerate(steps):
                if not isinstance(st, dict):
                    raise ValueError(f"batch step {idx} must be an object")
                act = st.get("action")
                if not isinstance(act, str) or not act.strip():
                    raise ValueError(f"batch step {idx} requires a string action")
                act_norm = act.strip().lower()
                if act_norm == "shutdown":
                    return False, [{"type": "text", "text": json.dumps({
                        "ok": False,
                        "error_code": "tool_disabled",
                        "error": "Action 'shutdown' is not allowed inside win_gui_batch",
                    })}]
                if act_norm == "batch":
                    return False, [{"type": "text", "text": json.dumps({
                        "ok": False,
                        "error_code": "nested_batch",
                        "error": "Nested batch actions are not allowed inside win_gui_batch",
                    })}]
                if act_norm == "sleep":
                    continue
                mapped_tool = BATCH_ACTION_TO_TOOL.get(act_norm)
                if mapped_tool is None:
                    raise ValueError(f"Unknown batch step action at index {idx}: {act!r}")
                if not _is_tool_enabled(mapped_tool):
                    return False, [{"type": "text", "text": json.dumps({
                        "ok": False,
                        "error_code": "tool_disabled",
                        "error": f"Batch step action '{act_norm}' blocked because tool '{mapped_tool}' is disabled by server policy",
                    })}]
            payload = {"action": "batch", "steps": steps}
            _apply_post_shot_args(payload, a)
            _apply_guard_args(payload, a)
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
    p.add_argument("--read-only", action="store_true", default=None, help="Expose only read-only tools (ping, status, shot, uia, wait_for)")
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

    try:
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

            has_id = "id" in req
            rid = req.get("id")
            method = req.get("method")
            if not isinstance(method, str):
                if has_id:
                    reply({"jsonrpc": "2.0", "id": rid, "error": {"code": -32600, "message": "Invalid Request: method must be a string"}})
                continue
            if not has_id or method.startswith("notifications/"):
                continue
            if method == "initialize":
                params = req.get("params") if isinstance(req.get("params"), dict) else {}
                client_proto = params.get("protocolVersion") if isinstance(params, dict) else None
                proto = client_proto if client_proto in SUPPORTED_PROTOCOL_VERSIONS else "2024-11-05"
                res = {
                    "protocolVersion": proto,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "win-ssh-gui", "version": VERSION},
                }
                reply({"jsonrpc": "2.0", "id": rid, "result": res})
            elif method == "ping":
                reply({"jsonrpc": "2.0", "id": rid, "result": {}})
            elif method == "tools/list":
                reply({"jsonrpc": "2.0", "id": rid, "result": {"tools": get_active_tools()}})
            elif method == "tools/call":
                params = req.get("params")
                if not isinstance(params, dict):
                    reply({"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": "Invalid params: expected object"}})
                    continue
                tool_args = params.get("arguments")
                if tool_args is None:
                    tool_args = {}
                if not isinstance(tool_args, dict):
                    reply({"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": "Invalid params: arguments must be an object"}})
                    continue
                ok, content = dispatch_tool(str(params.get("name", "")), tool_args)
                # Note: intentionally omit structuredContent alongside image blocks (Codex CLI compatibility)
                reply({"jsonrpc": "2.0", "id": rid, "result": {"content": content, "isError": not ok}})
            else:
                reply({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"Method not found: {method}"}})
    finally:
        if _CLI_MOD is not None and hasattr(_CLI_MOD, "close_persistent_connection"):
            try:
                _CLI_MOD.close_persistent_connection()
            except Exception:
                pass


if __name__ == "__main__":
    main()
