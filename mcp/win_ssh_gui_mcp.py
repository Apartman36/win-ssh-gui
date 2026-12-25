#!/usr/bin/env python3
"""Backwards-compatible stdio MCP entrypoint shim for win_ssh_gui.mcp."""
from __future__ import annotations

import sys
import types
from pathlib import Path

_HERE = Path(__file__).resolve()
for _cand in (_HERE.parent.parent, _HERE.parent.parent.parent):
    if (_cand / "win_ssh_gui" / "mcp" / "__init__.py").is_file():
        _s = str(_cand)
        if _s not in sys.path:
            sys.path.insert(0, _s)
        break

from win_ssh_gui.mcp import coord_space as _coord_space  # noqa: E402
from win_ssh_gui.mcp import handlers as _handlers  # noqa: E402
from win_ssh_gui.mcp import schemas as _schemas  # noqa: E402
from win_ssh_gui.mcp import server as _server  # noqa: E402
from win_ssh_gui.mcp import targets as _targets  # noqa: E402
from win_ssh_gui.mcp import uia_cache as _uia_cache  # noqa: E402
from win_ssh_gui.mcp import (  # noqa: E402, F401
    CORE_PROFILE_TOOLS,
    ERROR_HINTS,
    MAX_MCP_LINE_BYTES,
    READ_ONLY_TOOLS,
    RECIPE_TOOL,
    SERVER_INSTRUCTIONS,
    STRUCTURED_OUTPUT_TOOLS,
    SUPPORTED_PROTOCOL_VERSIONS,
    TARGETS_TOOL,
    TOOLS,
    VERSION,
    UiaSnapshotCache,
    build_arg_parser,
    build_tool_call_result,
    clear_uia_cache,
    close_target_clients,
    configure_runtime,
    diff_uia_elements,
    dispatch_tool,
    get_active_tools,
    get_target_lock,
    invalidate_target_uia_cache,
    main,
    reply,
    response_to_content,
)

_LIVE_ATTR_MODULES = {
    "_LAST_SHOT_META": _coord_space,
    "_CLI_MOD": _handlers,
    "_RECIPES_MOD": _handlers,
    "CLI": _handlers,
}
_FALLBACK_MODULES = (_schemas, _coord_space, _targets, _uia_cache, _handlers, _server)


def __getattr__(name: str):
    target_mod = _LIVE_ATTR_MODULES.get(name)
    if target_mod is not None:
        return getattr(target_mod, name)
    for mod in _FALLBACK_MODULES:
        if hasattr(mod, name):
            return getattr(mod, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


class _ShimModule(types.ModuleType):
    def __getattr__(self, name: str):
        return __getattr__(name)

    def __setattr__(self, name: str, value) -> None:
        target_mod = _LIVE_ATTR_MODULES.get(name)
        if target_mod is not None:
            setattr(target_mod, name, value)
            return
        super().__setattr__(name, value)


_self_mod = sys.modules.get(__name__)
if _self_mod is not None and getattr(_self_mod, "__dict__", None) is globals():
    _self_mod.__class__ = _ShimModule


if __name__ == "__main__":
    main()
