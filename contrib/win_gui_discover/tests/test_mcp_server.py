"""Unit tests for the thin stdio MCP server wrapper."""

from __future__ import annotations

import json

from win_gui_discover.backend import MockGuiBackend
from win_gui_discover.mcp_server import DiscoverMcpServer
from win_gui_discover.schema import save_profile


def test_mcp_initialize_list_and_notification(tmp_path):
    server = DiscoverMcpServer(backend=MockGuiBackend(), profiles_dir=tmp_path)
    init = server.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}})
    assert init is not None
    assert init["result"]["protocolVersion"] == "2025-03-26"
    assert init["result"]["serverInfo"]["name"] == "win-gui-discover"

    assert server.handle_request({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert server.handle_request({"jsonrpc": "2.0", "id": 2, "method": "ping"})["result"] == {}

    listed = server.handle_request({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
    tool_names = {t["name"] for t in listed["result"]["tools"]}
    assert {"win_gui_discover", "win_gui_run_macro", "win_gui_profile_list", "win_gui_profile_get", "win_gui_profile_validate"} <= tool_names

    bad_method = server.handle_request({"jsonrpc": "2.0", "id": 4, "method": "nope"})
    assert bad_method["error"]["code"] == -32601


def test_mcp_discover_save_get_validate_and_dry_run_macro(tmp_path):
    backend = MockGuiBackend(
        windows=[{"process": "Notepad", "pid": 42, "title": "Untitled - Notepad", "rect": [0, 0, 800, 600]}],
        base_elements=[{"index": 1, "role": "MenuItem", "name": "File", "rect": [10, 30, 40, 20]}],
    )
    server = DiscoverMcpServer(backend=backend, profiles_dir=tmp_path)

    disc = server.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 10,
            "method": "tools/call",
            "params": {
                "name": "win_gui_discover",
                "arguments": {"process": "Notepad", "mode": "passive", "uia_enrich": False, "version": "11.0", "save": True},
            },
        }
    )
    payload = disc["result"]["structuredContent"]
    assert payload["ok"] is True
    assert payload["saved_path"].endswith("notepad_11.0.json")
    assert json.loads(disc["result"]["content"][0]["text"])["ok"] is True

    # Attach a macro and test win_gui_run_macro dry_run via MCP.
    prof = payload["profile"]
    prof["macros"]["open_dialog"] = {
        "params": [],
        "steps": [
            {"action": "focus", "process": "Notepad"},
            {"action": "key", "combo": "Ctrl+O", "expect_window": "Open"},
        ],
    }
    save_profile(prof, profiles_dir=tmp_path)

    plist = server.call_tool("win_gui_profile_list")
    assert len(plist["structuredContent"]["profiles"]) == 1

    pget = server.call_tool("win_gui_profile_get", {"profile": "notepad_11.0.json"})
    assert pget["structuredContent"]["ok"] is True

    pval = server.call_tool("win_gui_profile_validate", {"profile_path": "notepad_11.0.json"})
    assert pval["structuredContent"]["ok"] is True

    dry = server.call_tool("win_gui_run_macro", {"profile": "notepad_11.0.json", "macro": "open_dialog", "dry_run": True})
    assert dry["structuredContent"]["ok"] is True
    assert dry["structuredContent"]["dry_run"] is True
    assert len(dry["structuredContent"]["payload"]["steps"]) == 3

    miss = server.call_tool("win_gui_profile_get", {"profile": "missing.json"})
    assert miss["isError"] is True
    assert miss["structuredContent"]["error_code"] == "profile_not_found"

    unk = server.call_tool("nonexistent_tool")
    assert unk["isError"] is True
    assert unk["structuredContent"]["error_code"] == "unknown_tool"


def test_mcp_profile_query_and_no_oneof_anyof(tmp_path):
    from win_gui_discover.mcp_server import TOOLS

    # Upstream MCP tool-schema rule: avoid oneOf/anyOf in inputSchema.
    for tool in TOOLS:
        raw_schema = json.dumps(tool["inputSchema"])
        assert '"oneOf"' not in raw_schema
        assert '"anyOf"' not in raw_schema

    prof = {
        "schema_version": "1.0",
        "process": "Notepad",
        "version": "11.0",
        "menus": [
            {
                "name": "File",
                "clean_name": "File",
                "items": [
                    {"name": "Save as", "clean_name": "Save as", "accelerator_key": "Ctrl+Shift+S", "shortcut": "Ctrl+Shift+S"}
                ],
            }
        ],
        "hotkeys": {
            "save_as": {"combo": "Ctrl+Shift+S", "description": "Save file as"},
            "open": "Ctrl+O",
        },
        "controls": [
            {"id": "SettingsButton", "automation_id": "SettingsButton", "name": "Settings", "role": "Button"}
        ],
        "macros": {
            "open_file": {"description": "Open dialog", "steps": [{"action": "focus", "process": "Notepad"}]}
        },
    }
    save_profile(prof, profiles_dir=tmp_path)
    server = DiscoverMcpServer(backend=MockGuiBackend(), profiles_dir=tmp_path)

    q_hk = server.call_tool("win_gui_profile_query", {"profile": "notepad_11.0.json", "hotkey": "save_as"})
    assert q_hk["isError"] is False
    assert q_hk["structuredContent"]["found"] is True
    assert q_hk["structuredContent"]["matches"]["hotkey"]["save_as"]["combo"] == "Ctrl+Shift+S"

    q_menu = server.call_tool("win_gui_profile_query", {"profile": "notepad_11.0.json", "menu_item": "save"})
    assert q_menu["structuredContent"]["matches"]["menu_item"][0]["shortcut"] == "Ctrl+Shift+S"

    q_ctrl = server.call_tool("win_gui_profile_query", {"profile": "notepad_11.0.json", "control": "settings"})
    assert q_ctrl["structuredContent"]["matches"]["control"][0]["automation_id"] == "SettingsButton"

    q_macro = server.call_tool("win_gui_profile_query", {"profile": "notepad_11.0.json", "macro": "open"})
    assert "open_file" in q_macro["structuredContent"]["matches"]["macro"]

    q_summary = server.call_tool("win_gui_profile_query", {"profile": "notepad_11.0.json"})
    assert q_summary["structuredContent"]["summary"]["hotkey_keys"] == ["open", "save_as"]

    q_miss = server.call_tool("win_gui_profile_query", {"profile": "missing.json", "hotkey": "save_as"})
    assert q_miss["isError"] is True
    assert q_miss["structuredContent"]["error_code"] == "profile_not_found"


def test_mcp_discover_compact_mode_omits_full_profile(tmp_path):
    backend = MockGuiBackend(
        windows=[{"process": "Notepad", "pid": 42, "title": "Untitled - Notepad", "rect": [0, 0, 800, 600]}],
        base_elements=[{"index": 1, "role": "MenuItem", "name": "File", "rect": [10, 30, 40, 20]}],
    )
    server = DiscoverMcpServer(backend=backend, profiles_dir=tmp_path)
    res = server.call_tool(
        "win_gui_discover",
        {"process": "Notepad", "mode": "passive", "uia_enrich": False, "version": "11.0", "save": True, "compact": True},
    )
    assert res["isError"] is False
    sc = res["structuredContent"]
    assert sc["ok"] is True
    assert "profile" not in sc
    assert sc["saved_path"].endswith("notepad_11.0.json")
    assert sc["profile_summary"]["process"] == "Notepad"
    assert sc["profile_summary"]["counts"]["menus"] == 1
    assert sc["profile_summary"]["menus"] == ["File"]
