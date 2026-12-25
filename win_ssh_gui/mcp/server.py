"""JSON-RPC 2.0 stdio server loop and CLI entrypoint for win-ssh-gui MCP."""
from __future__ import annotations

import argparse
import collections
import json
import os
import sys
import threading

from . import handlers
from .handlers import (
    _known_tool_names,
    build_tool_call_result,
    configure_runtime,
    dispatch_tool,
    get_active_tools,
)
from .schemas import SERVER_INSTRUCTIONS, SUPPORTED_PROTOCOL_VERSIONS, VERSION
from .targets import _TARGETS_STATE, _is_targets_enabled, close_target_clients

MAX_MCP_LINE_BYTES = 4 * 1024 * 1024
SHUTDOWN_DRAIN_TIMEOUT_S = 15.0
_REPLY_LOCK = threading.Lock()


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


def reply(obj: dict) -> None:
    line = json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n"
    with _REPLY_LOCK:
        sys.stdout.write(line)
        sys.stdout.flush()


def _compute_max_workers() -> int:
    if _is_targets_enabled():
        return min(8, max(2, len(_TARGETS_STATE.get("targets") or ())))
    return 2


def _resolve_dispatch_lane(tool_name: str, tool_args: dict) -> str:
    """Resolve the serialized FIFO lane key for an incoming tools/call request."""
    if tool_name == "win_gui_targets":
        return "__meta__"
    if _is_targets_enabled():
        raw_t = tool_args.get("target")
        if raw_t is None:
            return f"target:{_TARGETS_STATE['default']}"
        if isinstance(raw_t, str) and raw_t in _TARGETS_STATE["targets"]:
            return f"target:{raw_t}"
        return "__invalid__"
    return "__default__"


def _execute_tool_call(rid, tool_name: str, tool_args: dict) -> None:
    try:
        ok, content = dispatch_tool(tool_name, tool_args)
        reply({"jsonrpc": "2.0", "id": rid, "result": build_tool_call_result(tool_name, ok, content)})
    except Exception as exc:
        reply({"jsonrpc": "2.0", "id": rid, "error": {"code": -32603, "message": f"Internal error: {exc}"}})


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="win-ssh-gui-mcp", description="Stdio MCP server for win-ssh-gui")
    p.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    p.add_argument("--local", dest="local", action="store_true", default=None, help="Direct loopback TCP mode on Windows (zero SSH)")
    p.add_argument("--no-local", dest="local", action="store_false", default=argparse.SUPPRESS, help="Force SSH mode, overriding WIN_SSH_GUI_LOCAL=1 or config")
    p.add_argument("--auto-init", dest="auto_init", action="store_true", default=None, help="In --local mode, auto-run 'init --local --no-task' once on first unresponsive call")
    p.add_argument("--no-auto-init", dest="auto_init", action="store_false", default=argparse.SUPPRESS, help="Disable auto-init, overriding WIN_SSH_GUI_AUTO_INIT=1 or config")
    p.add_argument("--profile", choices=("full", "core"), default=None, help="Tool profile: 'full' (14 tools, default) or 'core' (7 main tools)")
    p.add_argument("--recipes", action="store_true", default=None, help="Opt-in safe JSON recipe tool (win_gui_recipe; default off)")
    p.add_argument("--recipes-dir", default="", help="Directory for --recipes JSON files")
    p.add_argument("--targets", default=None, help="Opt-in JSON file mapping named Windows targets for multi-target routing (or WIN_SSH_GUI_TARGETS)")
    p.add_argument("--allow-v1-fallback", action="store_true", default=None, help="Explicitly allow legacy v1 plaintext token fallback (unsafe; default off)")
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
    if args.targets is not None and not str(args.targets).strip():
        sys.stderr.write("error: --targets path must not be empty\n")
        sys.exit(2)
    try:
        configure_runtime(
            local=args.local,
            allow_v1_fallback=args.allow_v1_fallback,
            auto_init=args.auto_init,
            profile=args.profile,
            recipes=args.recipes,
            recipes_dir=args.recipes_dir,
            targets=args.targets,
            config=args.config,
            gui_port=args.gui_port,
            local_dir=args.local_dir,
            token_file=args.token_file,
            read_only=args.read_only,
            disable_tools=args.disable_tools if args.disable_tools else None,
            require_active_console=args.require_active_console,
        )
    except (ValueError, OSError) as exc:
        sys.stderr.write(f"error: {exc}\n")
        sys.exit(2)

    executor = None
    pending_lock = threading.Lock()
    pending_futures = set()
    lane_queues = {}
    lane_active = set()

    def _get_executor():
        nonlocal executor
        if executor is None:
            from concurrent.futures import ThreadPoolExecutor

            executor = ThreadPoolExecutor(
                max_workers=_compute_max_workers(),
                thread_name_prefix="wsg-mcp",
            )
        return executor

    def _on_future_done(fut) -> None:
        with pending_lock:
            pending_futures.discard(fut)

    def _drain_lane(lane_key: str) -> None:
        while True:
            with pending_lock:
                q = lane_queues.get(lane_key)
                if not q:
                    lane_queues.pop(lane_key, None)
                    lane_active.discard(lane_key)
                    return
                rid, tool_name, tool_args = q.popleft()
            _execute_tool_call(rid, tool_name, tool_args)

    def _submit_tool_call(rid, tool_name: str, tool_args: dict) -> None:
        lane_key = _resolve_dispatch_lane(tool_name, tool_args)
        with pending_lock:
            q = lane_queues.setdefault(lane_key, collections.deque())
            q.append((rid, tool_name, tool_args))
            if lane_key not in lane_active:
                lane_active.add(lane_key)
                fut = _get_executor().submit(_drain_lane, lane_key)
                pending_futures.add(fut)
                fut.add_done_callback(_on_future_done)

    try:
        while True:
            line = sys.stdin.readline(MAX_MCP_LINE_BYTES + 1)
            if not line:
                break
            if len(line) > MAX_MCP_LINE_BYTES and not line.endswith("\n"):
                while True:
                    discard = sys.stdin.readline(65536)
                    if not discard or discard.endswith("\n"):
                        break
                reply({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": f"Invalid Request: line exceeds {MAX_MCP_LINE_BYTES} byte limit"}})
                continue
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
                proto = client_proto if client_proto in SUPPORTED_PROTOCOL_VERSIONS else SUPPORTED_PROTOCOL_VERSIONS[0]
                res = {
                    "protocolVersion": proto,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "win-ssh-gui", "version": VERSION},
                    "instructions": SERVER_INSTRUCTIONS,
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
                tool_name = params.get("name")
                if not isinstance(tool_name, str) or tool_name not in _known_tool_names():
                    reply({"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": f"Unknown tool: {tool_name}"}})
                    continue
                tool_args = params.get("arguments")
                if tool_args is None:
                    tool_args = {}
                if not isinstance(tool_args, dict):
                    reply({"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": "Invalid params: arguments must be an object"}})
                    continue
                _submit_tool_call(rid, tool_name, tool_args)
            else:
                reply({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"Method not found: {method}"}})
    finally:
        with pending_lock:
            in_flight = list(pending_futures)
        if in_flight:
            from concurrent.futures import wait as _wait_futures

            _wait_futures(in_flight, timeout=SHUTDOWN_DRAIN_TIMEOUT_S)
        if executor is not None:
            executor.shutdown(wait=False, cancel_futures=True)
        close_target_clients()
        if handlers._CLI_MOD is not None and hasattr(handlers._CLI_MOD, "close_persistent_connection"):
            try:
                handlers._CLI_MOD.close_persistent_connection()
            except Exception:
                pass
