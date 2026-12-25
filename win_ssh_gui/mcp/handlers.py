"""Tool dispatch, runtime policy, response diet, and fused post-action shot handling."""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from . import coord_space, targets as targets_mod
from .coord_space import (
    _ShotCoordError,
    _as_bool,
    _as_int,
    _as_str,
    _clear_shot_meta,
    _is_strict_int,
    _last_shot_was_active_window,
    _map_shot_point,
    _parse_coord_space,
    _parse_rect_param,
    _record_shot_meta,
    _step_positive_int_for_csharp,
    _step_truthy_for_csharp,
)
from .schemas import (
    BATCH_ACTION_TO_TOOL,
    CORE_PROFILE_TOOLS,
    ERROR_HINTS,
    KNOWN_TOOL_NAMES,
    READ_ONLY_TOOLS,
    RECIPE_TOOL,
    STRUCTURED_OUTPUT_TOOLS,
    TARGETS_TOOL,
    TOOLS,
    _with_target_param,
)
from .targets import (
    _TARGETS_STATE,
    _UnknownTargetError,
    _get_target_client,
    _is_targets_enabled,
    _list_targets_payload,
    _resolve_target_for_call,
    close_target_clients,
    get_target_lock,
)
from .uia_cache import (
    _UIA_CACHE,
    DEFAULT_SELECTOR_KEY,
    MAX_CACHE_TTL_MS,
    clear_uia_cache,
    diff_uia_elements,
    invalidate_target_uia_cache,
)


def _default_cli_path() -> str:
    env_cli = os.environ.get("WIN_SSH_GUI_CLI")
    if env_cli:
        return env_cli
    here = Path(__file__).resolve()
    repo_cand = here.parent.parent.parent / "cli" / "win-ssh-gui"
    if repo_cand.is_file():
        return str(repo_cand)
    pkg_cand = here.parent.parent / "data" / "win-ssh-gui"
    if pkg_cand.is_file():
        return str(pkg_cand)
    return str(repo_cand)


CLI = _default_cli_path()

_CLI_MOD = None
_RECIPES_MOD = None
_MODULE_LOAD_LOCK = threading.Lock()
_CFG_CACHE_LOCK = threading.Lock()
_RECIPES_LOCK = threading.Lock()
_CFG_CACHE = {"key": None, "cfg": None}
_AUTO_INIT_LOCK = threading.Lock()
_AUTO_INIT_RESULTS = {}
_MUTATING_UI_TOOLS = frozenset({
    "win_gui_focus",
    "win_gui_click",
    "win_gui_click_uia",
    "win_gui_drag",
    "win_gui_scroll",
    "win_gui_type",
    "win_gui_key",
    "win_gui_batch",
})
_RUNTIME_OPTS = {
    "local": None,
    "allow_v1_fallback": None,
    "auto_init": None,
    "profile": None,
    "recipes": None,
    "recipes_dir": "",
    "targets": None,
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
    "WIN_SSH_GUI_ALLOW_V1_FALLBACK",
    "WIN_SSH_GUI_LEGACY_AUTH",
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

_AUTO_INIT_NEVER_CODES = frozenset({
    "untrusted_listener",
    "unauthorized",
    "locked",
    "read_timeout",
    "wrong_target",
    "invalid_argument",
    "user_interrupted",
    "tool_disabled",
    "target_elevated",
    "target_hung",
    "input_blocked",
    "stale_layout",
    "stale_element",
    "point_off_screen",
    "no_shot_context",
    "window_not_found",
    "window_minimized",
    "element_not_found",
    "wait_timeout",
    "clipboard_private",
    "ambiguous_match",
    "nested_batch",
    "request_too_large",
    "server_busy",
    "unknown_target",
})

_EDITABLE_UIA_ROLES = frozenset({"edit", "document", "combobox", "spinner"})


class _ToolDisabledError(Exception):
    """Raised when a nested/secondary capability is blocked by server policy."""


def _parse_bool_env(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def _parse_disabled_tools(raw: str) -> set:
    if not raw:
        return set()
    return {item.strip() for item in str(raw).split(",") if item.strip()}


def _load_targets_file(raw_path: str, *, allow_v1_fallback_default=None, auto_init_default=None) -> dict:
    return targets_mod._load_targets_file(
        raw_path,
        _get_cli_module(),
        allow_v1_fallback_default=allow_v1_fallback_default,
        auto_init_default=auto_init_default,
    )


def configure_runtime(
    local=None,
    allow_v1_fallback=None,
    auto_init=None,
    profile=None,
    config: str = "",
    gui_port=None,
    local_dir: str = "",
    token_file: str = "",
    read_only=None,
    disable_tools=None,
    require_active_console=None,
    recipes=None,
    recipes_dir: str = "",
    targets=None,
) -> None:
    _RUNTIME_OPTS["local"] = bool(local) if local is not None else None
    _RUNTIME_OPTS["allow_v1_fallback"] = bool(allow_v1_fallback) if allow_v1_fallback is not None else None
    _RUNTIME_OPTS["auto_init"] = bool(auto_init) if auto_init is not None else None
    if profile is not None:
        prof = str(profile).strip().lower()
        if prof not in ("full", "core"):
            raise ValueError(f"Invalid profile: {profile!r} (expected 'full' or 'core')")
        _RUNTIME_OPTS["profile"] = prof
    else:
        _RUNTIME_OPTS["profile"] = None
    _RUNTIME_OPTS["recipes"] = bool(recipes) if recipes is not None else None
    _RUNTIME_OPTS["recipes_dir"] = str(recipes_dir or "")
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

    if targets is False or targets == "":
        eff_targets = ""
    elif targets is not None:
        eff_targets = str(targets)
        if not eff_targets.strip():
            raise ValueError("targets config path must not be empty")
    else:
        eff_targets = os.environ.get("WIN_SSH_GUI_TARGETS", "").strip()

    if eff_targets:
        loaded_targets = _load_targets_file(
            eff_targets,
            allow_v1_fallback_default=_RUNTIME_OPTS["allow_v1_fallback"],
            auto_init_default=_RUNTIME_OPTS["auto_init"],
        )
        _RUNTIME_OPTS["targets"] = eff_targets
    else:
        loaded_targets = {"enabled": False, "path": "", "default": "", "order": [], "targets": {}}
        _RUNTIME_OPTS["targets"] = None

    close_target_clients()
    _TARGETS_STATE.clear()
    _TARGETS_STATE.update(loaded_targets)
    with _CFG_CACHE_LOCK:
        _CFG_CACHE["key"] = None
        _CFG_CACHE["cfg"] = None
    with _AUTO_INIT_LOCK:
        _AUTO_INIT_RESULTS.clear()
    _clear_shot_meta()
    clear_uia_cache()


def _get_profile() -> str:
    prof_opt = _RUNTIME_OPTS.get("profile")
    raw = prof_opt if prof_opt is not None else os.environ.get("WIN_SSH_GUI_PROFILE", "")
    return "core" if str(raw).strip().lower() == "core" else "full"


def _is_recipes_enabled() -> bool:
    opt = _RUNTIME_OPTS.get("recipes")
    return bool(opt) if opt is not None else _parse_bool_env("WIN_SSH_GUI_RECIPES")


def _get_recipes_dir() -> str:
    d = _RUNTIME_OPTS.get("recipes_dir")
    if d:
        return str(d)
    return os.environ.get("WIN_SSH_GUI_RECIPES_DIR", "").strip()


def _is_read_only() -> bool:
    ro_opt = _RUNTIME_OPTS.get("read_only")
    return bool(ro_opt) if ro_opt is not None else _parse_bool_env("WIN_SSH_GUI_READ_ONLY")


def _get_disabled_tools() -> set:
    dis_opt = _RUNTIME_OPTS.get("disable_tools")
    return set(dis_opt) if dis_opt is not None else _parse_disabled_tools(os.environ.get("WIN_SSH_GUI_DISABLE_TOOLS", ""))


def _known_tool_names() -> frozenset:
    names = set(KNOWN_TOOL_NAMES)
    if _is_recipes_enabled():
        names.add("win_gui_recipe")
    if _is_targets_enabled():
        names.add("win_gui_targets")
    return frozenset(names)


def _is_tool_enabled(name: str) -> bool:
    disabled = _get_disabled_tools()
    if name in disabled:
        return False
    if name == "win_gui_targets":
        return _is_targets_enabled()
    if name == "win_gui_recipe":
        return _is_recipes_enabled()
    if _is_read_only() and name not in READ_ONLY_TOOLS:
        return False
    return True


def get_active_tools() -> list:
    prof = _get_profile()
    tools = [
        t for t in TOOLS
        if _is_tool_enabled(t["name"]) and (prof != "core" or t["name"] in CORE_PROFILE_TOOLS)
    ]
    if _is_tool_enabled("win_gui_recipe"):
        tools.append(RECIPE_TOOL)
    if not _is_targets_enabled():
        return tools
    target_prop = {
        "type": "string",
        "enum": list(_TARGETS_STATE["order"]),
        "description": f"Target machine name (default: {_TARGETS_STATE['default']}).",
    }
    augmented = [_with_target_param(t, target_prop) for t in tools]
    if _is_tool_enabled("win_gui_targets"):
        augmented.append(TARGETS_TOOL)
    return augmented


def _get_recipes_module():
    global _RECIPES_MOD
    with _MODULE_LOAD_LOCK:
        if _RECIPES_MOD is None:
            try:
                from win_ssh_gui import recipes as mod
                _RECIPES_MOD = mod
                return _RECIPES_MOD
            except ImportError:
                pass
            here = Path(__file__).resolve().parent
            for cand in (here.parent / "recipes.py", here.parent.parent / "win_ssh_gui" / "recipes.py"):
                if cand.is_file():
                    import importlib.util

                    spec = importlib.util.spec_from_file_location("win_ssh_gui_recipes_inproc", str(cand))
                    if spec is not None and spec.loader is not None:
                        mod = importlib.util.module_from_spec(spec)
                        spec.loader.exec_module(mod)
                        _RECIPES_MOD = mod
                        return _RECIPES_MOD
            raise RuntimeError("Could not locate win_ssh_gui/recipes.py")
        return _RECIPES_MOD


def _get_cli_module():
    global _CLI_MOD
    with _MODULE_LOAD_LOCK:
        if _CLI_MOD is None:
            import importlib.machinery
            import importlib.util

            cli_path = os.environ.get("WIN_SSH_GUI_CLI") or CLI
            loader = importlib.machinery.SourceFileLoader("win_ssh_gui_cli_inproc", cli_path)
            spec = importlib.util.spec_from_loader("win_ssh_gui_cli_inproc", loader)
            if spec is None or spec.loader is None:
                raise RuntimeError(f"Failed to load CLI module from {cli_path}")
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
        _RUNTIME_OPTS.get("allow_v1_fallback"),
        _RUNTIME_OPTS.get("auto_init"),
        _RUNTIME_OPTS.get("gui_port"),
        _RUNTIME_OPTS.get("local_dir") or "",
        _RUNTIME_OPTS.get("token_file") or "",
        env_sig,
    )
    with _CFG_CACHE_LOCK:
        if _CFG_CACHE["key"] == cache_key and _CFG_CACHE["cfg"] is not None:
            return dict(_CFG_CACHE["cfg"])
    cfg = cli.load_default_config(
        cfg_path,
        local=_RUNTIME_OPTS.get("local"),
        allow_v1_fallback=_RUNTIME_OPTS.get("allow_v1_fallback"),
        auto_init=_RUNTIME_OPTS.get("auto_init"),
        gui_port=_RUNTIME_OPTS.get("gui_port"),
        local_dir=_RUNTIME_OPTS.get("local_dir") or "",
        token_file=_RUNTIME_OPTS.get("token_file") or "",
    )
    with _CFG_CACHE_LOCK:
        _CFG_CACHE["key"] = cache_key
        _CFG_CACHE["cfg"] = dict(cfg)
    return cfg


def _should_auto_init(resp: dict) -> bool:
    if not isinstance(resp, dict) or resp.get("ok"):
        return False
    code = str(resp.get("error_code") or "").strip()
    if code == "not_initialized":
        return True
    if code in _AUTO_INIT_NEVER_CODES:
        return False
    err = str(resp.get("error") or "").lower()
    return any(
        needle in err
        for needle in (
            "local listener unavailable",
            "connection refused",
            "cannot connect",
            "winerror 10061",
            "econnrefused",
            "failed to connect",
        )
    )


def _auto_init_key(cfg: dict, target_name: str = None) -> tuple:
    return (
        str(target_name or ""),
        int(cfg.get("gui_port", 18799)),
        str(cfg.get("local_dir") or ""),
        str(cfg.get("token_file") or ""),
    )


def _call_with_auto_init(cli, cfg: dict, call_fn, *, client=None, target_name: str = None) -> dict:
    req_cfg = dict(cfg)
    want_auto = bool(req_cfg.get("local") and req_cfg.get("auto_init"))
    if want_auto:
        req_cfg["auto_init"] = False
    key = _auto_init_key(req_cfg, target_name=target_name)
    with _AUTO_INIT_LOCK:
        already_attempted = key in _AUTO_INIT_RESULTS

    resp = call_fn(req_cfg)
    if not want_auto or already_attempted or not _should_auto_init(resp):
        return resp

    with _AUTO_INIT_LOCK:
        if key not in _AUTO_INIT_RESULTS:
            if client is not None:
                try:
                    client.close()
                except Exception:
                    pass
            elif hasattr(cli, "close_persistent_connection"):
                try:
                    cli.close_persistent_connection()
                except Exception:
                    pass
            try:
                rc = cli.cmd_init_local(req_cfg, "", no_task=True, quiet=True)
                _AUTO_INIT_RESULTS[key] = (rc == 0)
            except Exception:
                _AUTO_INIT_RESULTS[key] = False
        init_ok = bool(_AUTO_INIT_RESULTS.get(key))

    if not init_ok:
        return resp
    return call_fn(req_cfg)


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


def _apply_target_guard_args(payload: dict, a: dict) -> dict:
    exp_proc = _as_str(a, "expect_process", default="").strip()
    exp_pid = _as_int(a, "expect_pid", default=0)
    exp_hwnd = _as_int(a, "expect_hwnd", default=0)
    if exp_pid < 0 or exp_hwnd < 0:
        raise ValueError("expect_pid and expect_hwnd must be >= 0")
    if exp_proc:
        payload["expect_process"] = exp_proc
    if exp_pid > 0:
        payload["expect_pid"] = exp_pid
    if exp_hwnd > 0:
        payload["expect_hwnd"] = exp_hwnd
    return payload


def _apply_window_selector_args(payload: dict, a: dict) -> tuple:
    proc = _as_str(a, "process", default="").strip()
    title_rx = _as_str(a, "title_regex", default="").strip()
    excl = _as_str(a, "exclude_title", default="").strip()
    hwnd = _as_int(a, "hwnd", default=0)
    if hwnd < 0:
        raise ValueError("hwnd must be >= 0")
    if proc:
        payload["process"] = proc
    if title_rx:
        payload["title_regex"] = title_rx
    if excl:
        payload["exclude_title"] = excl
    if hwnd > 0:
        payload["hwnd"] = hwnd
    return bool(proc or title_rx or hwnd > 0), bool(excl)


def _normalize_batch_step(step_copy: dict) -> dict:
    act = step_copy.get("action")
    if isinstance(act, str):
        act_norm = act.strip().lower()
        if act_norm == "key":
            cur = step_copy.get("combo")
            if cur is None or (isinstance(cur, str) and not cur.strip()):
                for alias in ("key", "keys"):
                    alt = step_copy.get(alias)
                    if isinstance(alt, str) and alt.strip():
                        step_copy["combo"] = alt
                        step_copy.pop("key", None)
                        step_copy.pop("keys", None)
                        break
        elif act_norm == "click_uia":
            q = step_copy.get("query")
            idx = step_copy.get("uia_index")
            if (q is None or (isinstance(q, str) and not q.strip())) and _is_strict_int(idx) and idx >= 1:
                step_copy["action"] = "click"
                step_copy.pop("query", None)
    return step_copy


def _default_annotate_max() -> int:
    return 40 if _get_profile() == "core" else 60


def _step_shot_is_active_window(step: dict, act_norm: str) -> bool:
    if act_norm == "shot":
        has_bg_sel = any(
            step.get(k) not in (None, "", 0)
            for k in ("window", "process", "title_regex", "hwnd")
        )
        return _step_truthy_for_csharp(step.get("active_window")) and not has_bg_sel and step.get("region") is None
    if _step_truthy_for_csharp(step.get("shot_active_window")):
        return True
    return act_norm != "wait_for" and _step_truthy_for_csharp(step.get("active_window"))


def _batch_result_shot_active_window(resolved_steps: list, payload: dict) -> bool:
    for st in reversed(resolved_steps):
        act_norm = str(st.get("action") or "").strip().lower()
        if act_norm == "shot" or _step_truthy_for_csharp(st.get("want_shot")):
            return _step_shot_is_active_window(st, act_norm)
    return bool(payload.get("shot_active_window"))


def _resolve_batch_coord_space(steps: list, top_coord_space: str, target: str = None) -> tuple:
    resolved = []
    inferred_layout = ""
    cur_active_win = _last_shot_was_active_window(target=target)
    for st in steps:
        step_copy = _normalize_batch_step(dict(st))
        step_cs = _parse_coord_space(step_copy, default=top_coord_space)
        step_copy.pop("coord_space", None)
        act_norm = step_copy["action"].strip().lower()
        if act_norm == "drag":
            x1 = _as_int(step_copy, "x1", required=True)
            y1 = _as_int(step_copy, "y1", required=True)
            x2 = _as_int(step_copy, "x2", required=True)
            y2 = _as_int(step_copy, "y2", required=True)
            if step_cs == "shot":
                px1, py1, lhash1 = _map_shot_point(x1, y1, target=target)
                px2, py2, lhash2 = _map_shot_point(x2, y2, target=target)
                step_copy["x1"], step_copy["y1"] = px1, py1
                step_copy["x2"], step_copy["y2"] = px2, py2
                if (lhash1 or lhash2) and not inferred_layout:
                    inferred_layout = lhash1 or lhash2
        elif step_cs == "shot":
            if act_norm == "click" and not _step_positive_int_for_csharp(step_copy.get("uia_index")):
                px, py, lhash = _map_shot_point(_as_int(step_copy, "x", required=True), _as_int(step_copy, "y", required=True), target=target)
                step_copy["x"], step_copy["y"] = px, py
                if lhash and not inferred_layout:
                    inferred_layout = lhash
            elif act_norm == "scroll":
                px, py, lhash = _map_shot_point(_as_int(step_copy, "x", required=True), _as_int(step_copy, "y", required=True), target=target)
                step_copy["x"], step_copy["y"] = px, py
                if lhash and not inferred_layout:
                    inferred_layout = lhash
        if act_norm == "shot":
            if _step_truthy_for_csharp(step_copy.get("annotate")) and "annotate_max" not in step_copy and _get_profile() == "core":
                step_copy["annotate_max"] = 40
            cur_active_win = _step_shot_is_active_window(step_copy, act_norm)
        elif _step_truthy_for_csharp(step_copy.get("want_shot")):
            if "shot_active_window" in step_copy and step_copy["shot_active_window"] is not None:
                cur_active_win = _step_truthy_for_csharp(step_copy["shot_active_window"])
            elif act_norm != "wait_for" and "active_window" in step_copy and step_copy["active_window"] is not None:
                cur_active_win = _step_truthy_for_csharp(step_copy["active_window"])
            elif cur_active_win:
                step_copy["shot_active_window"] = True
        resolved.append(step_copy)
    return resolved, inferred_layout


def _resolve_shot_active_window(a: dict, target: str = None) -> bool:
    if "shot_active_window" in a and a["shot_active_window"] is not None:
        return _as_bool(a, "shot_active_window", default=False)
    return _last_shot_was_active_window(target=target)


def _apply_post_shot_args(payload: dict, a: dict, target: str = None) -> dict:
    want_shot = _as_bool(a, "want_shot", default=False)
    if not want_shot:
        return payload
    if not _is_tool_enabled("win_gui_shot"):
        raise _ToolDisabledError("want_shot blocked because win_gui_shot is disabled by server policy")
    shot_annotate = _as_bool(a, "shot_annotate", default=False)
    if shot_annotate and not _is_tool_enabled("win_gui_uia"):
        raise _ToolDisabledError("shot_annotate blocked because win_gui_uia is disabled by server policy")
    payload["want_shot"] = True
    payload["format"] = "png" if _as_bool(a, "shot_png", default=False) else "jpeg"
    payload["quality"] = _as_int(a, "shot_quality", default=82)
    shot_mw = _as_int(a, "shot_max_width", default=1280)
    if payload.get("action") == "wait_for":
        payload["shot_max_width"] = shot_mw
    else:
        payload["max_width"] = shot_mw
    if _resolve_shot_active_window(a, target=target):
        payload["shot_active_window"] = True
    if shot_annotate:
        annot_max = _as_int(a, "annotate_max", default=_default_annotate_max())
        if annot_max < 1 or annot_max > 300:
            raise ValueError("annotate_max must be between 1 and 300")
        payload["annotate"] = True
        payload["annotate_max"] = annot_max
    return payload


def _attach_error_hint(meta: dict) -> dict:
    if meta.get("ok"):
        return meta
    code = str(meta.get("error_code") or "").strip()
    if not code and meta.get("locked"):
        code = "locked"
        meta["error_code"] = code
    elif not code:
        code = "internal_error"
        meta["error_code"] = code
    if code in ERROR_HINTS:
        hint, retryable = ERROR_HINTS[code]
        if not meta.get("hint"):
            meta["hint"] = hint
        if "retryable" not in meta:
            meta["retryable"] = retryable
    else:
        if not meta.get("hint"):
            meta["hint"] = "Inspect the error message and check desktop state with win_gui_status or win_gui_shot."
        if "retryable" not in meta:
            meta["retryable"] = False
    return meta


def _compact_element(el):
    if not isinstance(el, dict):
        return el
    out = {}
    has_rect = "rect" in el and el["rect"] is not None
    for k, v in el.items():
        if k == "center" and has_rect:
            continue
        if k == "enabled" and v is True:
            continue
        if k in ("id", "name", "value", "access_key", "accelerator_key") and (v is None or v == ""):
            continue
        out[k] = v
    return out


def _compact_response_meta(meta: dict, ok: bool) -> None:
    act = str(meta.get("action") or "").strip().lower()
    elems = meta.get("elements")
    if isinstance(elems, list):
        if _get_profile() == "core" and meta.get("annotated") is True and len(elems) > 40:
            non_text = [e for e in elems if not (isinstance(e, dict) and str(e.get("role") or "").lower() == "text")]
            text_only = [e for e in elems if isinstance(e, dict) and str(e.get("role") or "").lower() == "text"]
            elems = (non_text + text_only)[:40]
        meta["elements"] = [_compact_element(e) for e in elems]
    matched = meta.get("matched")
    if isinstance(matched, dict):
        if ok and act == "type" and "warning" not in meta:
            m_role = str(matched.get("role") or "").strip()
            if m_role and m_role.lower() not in _EDITABLE_UIA_ROLES:
                meta["warning"] = f"uia_index matched non-editable role={m_role}"
        meta["matched"] = _compact_element(matched)
    if act not in ("ping", "status") and meta.get("locked") is False:
        meta.pop("locked", None)
    scr = meta.get("screen")
    if isinstance(scr, dict):
        scr_copy = dict(scr)
        if scr_copy.get("in_menu_mode") is False:
            scr_copy.pop("in_menu_mode", None)
        if scr_copy.get("in_popup_menu") is False:
            scr_copy.pop("in_popup_menu", None)
        if scr_copy.get("active_window_on_current_desktop") is True:
            scr_copy.pop("active_window_on_current_desktop", None)
        meta["screen"] = scr_copy


def _error_block(error_code: str, message: str) -> tuple:
    payload = _attach_error_hint({"ok": False, "error_code": error_code, "error": message})
    return False, [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, separators=(",", ":"))}]


def build_tool_call_result(tool_name: str, ok: bool, content: list) -> dict:
    """Build MCP tools/call result; emit structuredContent ONLY for non-image tools."""
    result = {"content": content, "isError": not ok}
    if ok and (tool_name in STRUCTURED_OUTPUT_TOOLS or (tool_name == "win_gui_targets" and _is_targets_enabled())):
        has_image = any(isinstance(b, dict) and b.get("type") == "image" for b in content)
        if not has_image and content and isinstance(content[0], dict) and content[0].get("type") == "text":
            try:
                parsed = json.loads(content[0]["text"])
                if isinstance(parsed, dict):
                    result["structuredContent"] = parsed
            except Exception:
                pass
    return result


def response_to_content(resp: dict, target: str = None, shot_active_window: bool = False) -> tuple:
    ok = bool(resp.get("ok"))
    meta = dict(resp)
    if target is not None and "target" not in meta:
        meta["target"] = target
    if not ok:
        _attach_error_hint(meta)
    _compact_response_meta(meta, ok)
    img = meta.pop("image", None)
    blocks = []
    if isinstance(img, dict) and img.get("data_b64"):
        if ok:
            _record_shot_meta(resp, img, target=target, active_window=bool(shot_active_window))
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
        blocks.append({"type": "text", "text": json.dumps(meta, ensure_ascii=False, separators=(",", ":"))})
        blocks.append({"type": "image", "data": img["data_b64"], "mimeType": mime})
    else:
        blocks.append({"type": "text", "text": json.dumps(meta, ensure_ascii=False, separators=(",", ":"))})
    return ok, blocks


def _validate_batch_steps_policy(steps, *, max_steps: int = 100):
    if not isinstance(steps, list):
        raise ValueError("steps must be a list")
    if len(steps) < 1 or len(steps) > max_steps:
        raise ValueError(f"steps must contain between 1 and {max_steps} items")
    for idx, st in enumerate(steps):
        if not isinstance(st, dict):
            raise ValueError(f"batch step {idx} must be an object")
        act = st.get("action")
        if not isinstance(act, str) or not act.strip():
            raise ValueError(f"batch step {idx} requires a string action")
        act_norm = act.strip().lower()
        if act_norm == "shutdown":
            return _error_block("tool_disabled", "Action 'shutdown' is not allowed inside win_gui_batch")
        if act_norm in ("batch", "recipe", "win_gui_recipe"):
            return _error_block("nested_batch", f"Nested '{act_norm}' actions are not allowed inside win_gui_batch")
        if act_norm == "sleep":
            pass
        else:
            mapped_tool = BATCH_ACTION_TO_TOOL.get(act_norm)
            if mapped_tool is None:
                raise ValueError(f"Unknown batch step action at index {idx}: {act!r}")
            if not _is_tool_enabled(mapped_tool):
                return _error_block(
                    "tool_disabled",
                    f"Batch step action '{act_norm}' blocked because tool '{mapped_tool}' is disabled by server policy",
                )
        if _step_truthy_for_csharp(st.get("want_shot")) and not _is_tool_enabled("win_gui_shot"):
            return _error_block(
                "tool_disabled",
                f"Batch step '{act_norm}' with want_shot blocked because win_gui_shot is disabled by server policy",
            )
        if (_step_truthy_for_csharp(st.get("annotate")) or _step_truthy_for_csharp(st.get("shot_annotate"))) and not _is_tool_enabled("win_gui_uia"):
            return _error_block(
                "tool_disabled",
                f"Batch step '{act_norm}' with annotate blocked because win_gui_uia is disabled by server policy",
            )
        if act_norm == "wait_for" and st.get("uia_text") is not None and str(st.get("uia_text")).strip() and not _is_tool_enabled("win_gui_uia"):
            return _error_block(
                "tool_disabled",
                "Batch step 'wait_for' with uia_text blocked because win_gui_uia is disabled by server policy",
            )
        if act_norm == "type" and _step_truthy_for_csharp(st.get("paste")) and not _is_tool_enabled("win_gui_clipboard"):
            return _error_block(
                "tool_disabled",
                "Batch step 'type' with paste blocked because win_gui_clipboard is disabled by server policy",
            )
        if act_norm == "type" and _step_positive_int_for_csharp(st.get("uia_index")) and not _is_tool_enabled("win_gui_click"):
            return _error_block(
                "tool_disabled",
                "Batch step 'type' with uia_index blocked because win_gui_click is disabled by server policy",
            )
        if act_norm == "click_uia" and not (isinstance(st.get("query"), str) and st.get("query").strip()) and _step_positive_int_for_csharp(st.get("uia_index")) and not _is_tool_enabled("win_gui_click"):
            return _error_block(
                "tool_disabled",
                "Batch step 'click_uia' with uia_index blocked because win_gui_click is disabled by server policy",
            )
    return None


def _dispatch_recipe_tool(a: dict) -> tuple:
    mode = _as_str(a, "mode", required=True).strip().lower()
    if mode not in ("list", "get", "save", "delete", "run"):
        raise ValueError(f"Invalid recipe mode: {mode!r}")
    target_name, target_cfg = _resolve_target_for_call(a)
    recipes = _get_recipes_module()
    rdir = _get_recipes_dir()
    try:
        if mode == "list":
            proc_filter = _as_str(a, "process", default="")
            with _RECIPES_LOCK:
                return response_to_content(recipes.list_recipes(rdir, process_filter=proc_filter))
        if mode == "get":
            with _RECIPES_LOCK:
                return response_to_content(recipes.get_recipe(rdir, a.get("name")))
        if mode == "save":
            if _is_read_only():
                return _error_block("tool_disabled", "Recipe mode 'save' is disabled in --read-only mode")
            with _RECIPES_LOCK:
                return response_to_content(
                    recipes.save_recipe(
                        rdir,
                        a.get("name"),
                        a.get("steps"),
                        process=_as_str(a, "process", default=""),
                        description=_as_str(a, "description", default=""),
                        params=a.get("params"),
                    )
                )
        if mode == "delete":
            if _is_read_only():
                return _error_block("tool_disabled", "Recipe mode 'delete' is disabled in --read-only mode")
            with _RECIPES_LOCK:
                return response_to_content(recipes.delete_recipe(rdir, a.get("name")))

        # mode == "run"
        dry_run = _as_bool(a, "dry_run", default=False)
        want_shot = _as_bool(a, "want_shot", default=False)
        with _RECIPES_LOCK:
            rec = recipes.get_recipe(rdir, a.get("name"))["recipe"]
        compiled_steps = recipes.compile_recipe_steps(rec, a.get("params"))
        policy_err = _validate_batch_steps_policy(compiled_steps, max_steps=recipes.MAX_RECIPE_STEPS)
        if policy_err is not None:
            return policy_err
        if not dry_run and "win_gui_batch" in _get_disabled_tools():
            return _error_block("tool_disabled", "Recipe execution blocked because win_gui_batch is disabled by server policy")

        top_cs = _parse_coord_space(a)

        def _compile_and_run_recipe():
            resolved_steps, shot_layout = _resolve_batch_coord_space(compiled_steps, top_cs, target=target_name)
            batch_args = dict(a)
            batch_args["steps"] = resolved_steps
            batch_args["want_shot"] = want_shot
            eff_proc = _as_str(a, "expect_process", default="").strip() or _as_str(a, "process", default="").strip() or rec.get("process", "")
            if eff_proc:
                batch_args["expect_process"] = eff_proc

            payload = {"action": "batch", "steps": resolved_steps}
            _apply_target_guard_args(payload, batch_args)
            _apply_post_shot_args(payload, batch_args, target=target_name)
            _apply_guard_args(payload, batch_args)
            if shot_layout and "expected_layout_hash" not in payload:
                payload["expected_layout_hash"] = shot_layout
            if dry_run:
                return response_to_content({
                    "ok": True,
                    "action": "recipe",
                    "mode": "run",
                    "name": rec["name"],
                    "dry_run": True,
                    "batch": payload,
                }, target=target_name)

            cli = _get_cli_module()
            cfg = target_cfg if target_cfg is not None else _get_cached_config(cli)
            timeout = cli.estimate_batch_timeout(resolved_steps)
            target_client = _get_target_client(cli, target_name) if target_name is not None else None
            try:
                resp = _send_to_target(
                    cli,
                    cfg,
                    payload,
                    timeout=timeout,
                    target_client=target_client,
                    target_name=target_name,
                )
            finally:
                invalidate_target_uia_cache(target_name)
            return response_to_content(
                resp,
                target=target_name,
                shot_active_window=_batch_result_shot_active_window(resolved_steps, payload),
            )

        if dry_run:
            return _compile_and_run_recipe()
        with get_target_lock(target_name):
            return _compile_and_run_recipe()
    except recipes.RecipeError as exc:
        return _error_block(exc.error_code, exc.message)


def _send_to_target(cli, cfg: dict, payload: dict, *, timeout: int = 20, target_client=None, target_name: str = None) -> dict:
    if target_client is not None:
        return _call_with_auto_init(
            cli,
            cfg,
            lambda c: cli.send_request(c, payload, timeout=timeout, client=target_client),
            client=target_client,
            target_name=target_name,
        )
    return _call_with_auto_init(cli, cfg, lambda c: cli.send_request(c, payload, timeout=timeout))


def _handle_uia_tool(cli, cfg: dict, a: dict, *, target_client=None, target_name: str = None) -> dict:
    uia_max = _as_int(a, "max", default=60)
    uia_depth = _as_int(a, "depth", default=8)
    uia_to = _as_int(a, "timeout_ms", default=2500)
    cache_ttl_ms = _as_int(a, "cache_ttl_ms", default=0)
    if cache_ttl_ms < 0 or cache_ttl_ms > MAX_CACHE_TTL_MS:
        raise ValueError(f"cache_ttl_ms must be between 0 and {MAX_CACHE_TTL_MS}")
    diff_only = _as_bool(a, "diff_only", default=False)

    selector_key = DEFAULT_SELECTOR_KEY
    format_flags = f"compact:{_get_profile()}"
    cache_key = _UIA_CACHE.make_cache_key(target_name, selector_key, uia_depth, uia_max, format_flags)

    if cache_ttl_ms > 0 and not diff_only:
        cached = _UIA_CACHE.peek_ttl(cache_key, cache_ttl_ms)
        if cached is not None:
            entry, age_ms = cached
            ping_resp = _send_to_target(
                cli,
                cfg,
                {"action": "ping"},
                timeout=5,
                target_client=target_client,
                target_name=target_name,
            )
            if _UIA_CACHE.is_ping_consistent(entry, ping_resp):
                return _UIA_CACHE.build_cached_response(entry, age_ms)
            invalidate_target_uia_cache(target_name)

    payload = {
        "action": "uia",
        "max": uia_max,
        "depth": uia_depth,
        "timeout_ms": uia_to,
    }
    timeout = cli.calc_action_timeout(0, extra_ms=min(10000, max(200, uia_to)) + 500)
    resp = _send_to_target(
        cli,
        cfg,
        payload,
        timeout=timeout,
        target_client=target_client,
        target_name=target_name,
    )
    if not isinstance(resp, dict) or not resp.get("ok"):
        return resp

    if diff_only:
        prev_baseline = _UIA_CACHE.get_diff_baseline(target_name=target_name, selector_key=selector_key)
        _UIA_CACHE.store(cache_key, resp, target_name=target_name, selector_key=selector_key)
        if prev_baseline is None:
            seeded = dict(resp)
            seeded["diff"] = False
            return seeded
        diff = diff_uia_elements(prev_baseline.get("elements") or [], resp.get("elements") or [])
        out = {
            "ok": True,
            "action": resp.get("action", "uia"),
            "diff": True,
            "changed": diff["changed"],
            "added": diff["added"],
            "removed": diff["removed"],
            "updated": diff["updated"],
            "unchanged_count": diff["unchanged_count"],
        }
        for k in ("truncated", "timed_out", "uia_backend", "layout_hash", "screen"):
            if k in resp:
                out[k] = resp[k]
        return out

    _UIA_CACHE.store(cache_key, resp, target_name=target_name, selector_key=selector_key)
    return resp


def dispatch_tool(name: str, a: dict) -> tuple:
    try:
        all_known = KNOWN_TOOL_NAMES | {"win_gui_recipe", "win_gui_targets"}
        if name not in all_known:
            return _error_block("invalid_argument", f"Unknown tool: {name}")
        if not _is_tool_enabled(name):
            return _error_block("tool_disabled", f"Tool disabled by server policy: {name}")
        if name == "win_gui_targets":
            return response_to_content(_list_targets_payload())
        if name == "win_gui_recipe":
            return _dispatch_recipe_tool(a)

        target_name, target_cfg = _resolve_target_for_call(a)
        with get_target_lock(target_name):
            cli = _get_cli_module()
            cfg = target_cfg if target_cfg is not None else _get_cached_config(cli)
            target_client = _get_target_client(cli, target_name) if target_name is not None else None
            timeout = 20
            shot_active_win = False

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
                win_q = _as_str(a, "window", default="").strip()
                if win_q:
                    payload["window"] = win_q
                has_win_sel, has_excl = _apply_window_selector_args(payload, a)
                if not (win_q or has_win_sel) and has_excl:
                    raise ValueError("exclude_title requires window, process, title_regex, or hwnd")
                if _as_bool(a, "annotate", default=False):
                    if not _is_tool_enabled("win_gui_uia"):
                        raise _ToolDisabledError("win_gui_shot with annotate blocked because win_gui_uia is disabled by server policy")
                    annot_max = _as_int(a, "annotate_max", default=_default_annotate_max())
                    if annot_max < 1 or annot_max > 300:
                        raise ValueError("annotate_max must be between 1 and 300")
                    payload["annotate"] = True
                    payload["annotate_max"] = annot_max
                if_changed = _as_str(a, "if_changed_from", default="").strip()
                if if_changed:
                    payload["if_changed_from"] = if_changed
                if a.get("region") is not None:
                    payload["region"] = _parse_rect_param(a["region"], "region")
                shot_active_win = bool(payload.get("active_window")) and not (win_q or has_win_sel) and ("region" not in payload)
            elif name == "win_gui_uia":
                resp = _handle_uia_tool(
                    cli,
                    cfg,
                    a,
                    target_client=target_client,
                    target_name=target_name,
                )
                return response_to_content(resp, target=target_name)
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
                wc = _as_str(a, "window_closed", default="").strip()
                ut = _as_str(a, "uia_text", default="").strip()
                fc = _as_bool(a, "frame_change", default=False)
                has_win_sel, _ = _apply_window_selector_args(payload, a)
                if not (wt or aw or wc or has_win_sel or ut or fc):
                    raise ValueError("wait_for requires at least one of window_title, active_window, window_closed, process, title_regex, hwnd, uia_text, or frame_change=true")
                if wt:
                    payload["window_title"] = wt
                if aw:
                    payload["active_window"] = aw
                if wc:
                    payload["window_closed"] = wc
                if ut:
                    if not _is_tool_enabled("win_gui_uia"):
                        raise _ToolDisabledError("win_gui_wait_for with uia_text blocked because win_gui_uia is disabled by server policy")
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
                    wait_mw = _as_int(a, "max_width", default=0)
                    if wait_mw > 0:
                        payload["max_width"] = wait_mw
                    if _as_bool(a, "virtual_screen", default=False):
                        payload["virtual_screen"] = True
                    if _as_bool(a, "capture_active_window", default=False):
                        payload["capture_active_window"] = True
                    if a.get("region") is not None:
                        payload["region"] = _parse_rect_param(a["region"], "region")
                _apply_post_shot_args(payload, a, target=target_name)
                shot_active_win = bool(payload.get("shot_active_window"))
                timeout = max(20, int(max(200, min(30000, timeout_ms)) / 1000.0) + 15)
            elif name == "win_gui_focus":
                if "query" in a and a["query"] is None:
                    raise TypeError("query must be a string")
                payload = {"action": "focus"}
                q_val = _as_str(a, "query", default="").strip()
                if q_val:
                    payload["query"] = q_val
                has_win_sel, _ = _apply_window_selector_args(payload, a)
                if not (q_val or has_win_sel):
                    raise ValueError("focus requires at least one of query, process, title_regex, or hwnd")
                state = _as_str(a, "state", default="focus").strip().lower()
                if state and state != "focus":
                    if state not in ("maximize", "minimize", "restore", "close"):
                        raise ValueError(f"Invalid focus state: {state!r}")
                    payload["state"] = state
                if a.get("rect") is not None:
                    payload["rect"] = _parse_rect_param(a["rect"], "rect")
                _apply_post_shot_args(payload, a, target=target_name)
                _apply_guard_args(payload, a)
                shot_active_win = bool(payload.get("shot_active_window"))
            elif name == "win_gui_click":
                if "uia_index" in a and a["uia_index"] is not None:
                    uia_idx = _as_int(a, "uia_index")
                    if uia_idx < 1:
                        raise ValueError("uia_index must be >= 1")
                else:
                    uia_idx = 0
                coord_space_val = _parse_coord_space(a)
                wait_ms = _as_int(a, "wait_ms", default=350)
                payload = {
                    "action": "click",
                    "right": _as_bool(a, "right", default=False),
                    "double": _as_bool(a, "double", default=False),
                    "wait_ms": wait_ms,
                }
                if _as_bool(a, "middle", default=False):
                    payload["middle"] = True
                _apply_target_guard_args(payload, a)
                shot_layout = ""
                if uia_idx > 0:
                    payload["uia_index"] = uia_idx
                    annot_id = _as_str(a, "annotation_id", default="").strip()
                    if annot_id:
                        payload["annotation_id"] = annot_id
                else:
                    cx = _as_int(a, "x", required=True)
                    cy = _as_int(a, "y", required=True)
                    if coord_space_val == "shot":
                        cx, cy, shot_layout = _map_shot_point(cx, cy, target=target_name)
                    payload["x"] = cx
                    payload["y"] = cy
                _apply_post_shot_args(payload, a, target=target_name)
                _apply_guard_args(payload, a)
                shot_active_win = bool(payload.get("shot_active_window"))
                if shot_layout and "expected_layout_hash" not in payload:
                    payload["expected_layout_hash"] = shot_layout
                timeout = cli.calc_action_timeout(wait_ms)
            elif name == "win_gui_click_uia":
                expected_str, req_active = _extract_guard_args(a)
                want_shot = _as_bool(a, "want_shot", default=False)
                shot_annotate = _as_bool(a, "shot_annotate", default=False)
                if want_shot and not _is_tool_enabled("win_gui_shot"):
                    raise _ToolDisabledError("win_gui_click_uia with want_shot blocked because win_gui_shot is disabled by server policy")
                if want_shot and shot_annotate and not _is_tool_enabled("win_gui_uia"):
                    raise _ToolDisabledError("win_gui_click_uia with shot_annotate blocked because win_gui_uia is disabled by server policy")
                cuia_wait = _as_int(a, "wait_ms", default=350)
                cuia_to = _as_int(a, "timeout_ms", default=2500)
                exp_pid = _as_int(a, "expect_pid", default=0)
                exp_hwnd = _as_int(a, "expect_hwnd", default=0)
                if exp_pid < 0 or exp_hwnd < 0:
                    raise ValueError("expect_pid and expect_hwnd must be >= 0")
                cuia_shot_active = _resolve_shot_active_window(a, target=target_name) if want_shot else _as_bool(a, "shot_active_window", default=False)
                cuia_kw = dict(
                    query=_as_str(a, "query", required=True),
                    role=_as_str(a, "role", default=""),
                    right=_as_bool(a, "right", default=False),
                    double=_as_bool(a, "double", default=False),
                    middle=_as_bool(a, "middle", default=False),
                    expect_process=_as_str(a, "expect_process", default=""),
                    expect_pid=exp_pid,
                    expect_hwnd=exp_hwnd,
                    wait_ms=cuia_wait,
                    max_items=_as_int(a, "max", default=80),
                    depth=_as_int(a, "depth", default=8),
                    timeout_ms=cuia_to,
                    want_shot=want_shot,
                    fmt="png" if _as_bool(a, "shot_png", default=False) else "jpeg",
                    quality=_as_int(a, "shot_quality", default=82),
                    max_width=_as_int(a, "shot_max_width", default=1280) if want_shot else 0,
                    shot_active_window=cuia_shot_active,
                    shot_annotate=shot_annotate,
                    expected_layout_hash=expected_str,
                    require_active_console=req_active,
                )
                try:
                    if target_client is not None:
                        cuia_kw["client"] = target_client
                        click_resp = _call_with_auto_init(
                            cli,
                            cfg,
                            lambda c: cli.execute_click_uia(c, **cuia_kw),
                            client=target_client,
                            target_name=target_name,
                        )
                    else:
                        click_resp = _call_with_auto_init(
                            cli,
                            cfg,
                            lambda c: cli.execute_click_uia(c, **cuia_kw),
                        )
                finally:
                    invalidate_target_uia_cache(target_name)
                return response_to_content(click_resp, target=target_name, shot_active_window=cuia_shot_active)
            elif name == "win_gui_drag":
                coord_space_val = _parse_coord_space(a)
                steps = _as_int(a, "steps", default=12)
                step_ms = _as_int(a, "step_ms", default=15)
                wait_ms = _as_int(a, "wait_ms", default=250)
                x1 = _as_int(a, "x1", required=True)
                y1 = _as_int(a, "y1", required=True)
                x2 = _as_int(a, "x2", required=True)
                y2 = _as_int(a, "y2", required=True)
                shot_layout = ""
                if coord_space_val == "shot":
                    x1, y1, l1 = _map_shot_point(x1, y1, target=target_name)
                    x2, y2, l2 = _map_shot_point(x2, y2, target=target_name)
                    shot_layout = l1 or l2
                payload = {
                    "action": "drag",
                    "x1": x1,
                    "y1": y1,
                    "x2": x2,
                    "y2": y2,
                    "steps": steps,
                    "step_ms": step_ms,
                    "right": _as_bool(a, "right", default=False),
                    "wait_ms": wait_ms,
                }
                _apply_target_guard_args(payload, a)
                _apply_post_shot_args(payload, a, target=target_name)
                _apply_guard_args(payload, a)
                shot_active_win = bool(payload.get("shot_active_window"))
                if shot_layout and "expected_layout_hash" not in payload:
                    payload["expected_layout_hash"] = shot_layout
                drag_ms = max(2, min(100, steps)) * max(5, min(200, step_ms)) + 250
                timeout = cli.calc_action_timeout(wait_ms, extra_ms=drag_ms)
            elif name == "win_gui_scroll":
                coord_space_val = _parse_coord_space(a)
                wait_ms = _as_int(a, "wait_ms", default=300)
                delta_x = _as_int(a, "delta_x", default=0)
                default_dy = 0 if ("delta" not in a and delta_x != 0) else -600
                delta = _as_int(a, "delta", default=default_dy)
                sx = _as_int(a, "x", required=True)
                sy = _as_int(a, "y", required=True)
                shot_layout = ""
                if coord_space_val == "shot":
                    sx, sy, shot_layout = _map_shot_point(sx, sy, target=target_name)
                payload = {
                    "action": "scroll",
                    "x": sx,
                    "y": sy,
                    "delta": delta,
                    "wait_ms": wait_ms,
                }
                if delta_x != 0:
                    payload["delta_x"] = delta_x
                _apply_target_guard_args(payload, a)
                _apply_post_shot_args(payload, a, target=target_name)
                _apply_guard_args(payload, a)
                shot_active_win = bool(payload.get("shot_active_window"))
                if shot_layout and "expected_layout_hash" not in payload:
                    payload["expected_layout_hash"] = shot_layout
                timeout = cli.calc_action_timeout(wait_ms)
            elif name == "win_gui_type":
                txt = _as_str(a, "text", required=True)
                wait_ms = _as_int(a, "wait_ms", default=150)
                paste = _as_bool(a, "paste", default=False)
                paste_delay = _as_int(a, "paste_delay_ms", default=150)
                payload = {"action": "type", "text": txt, "wait_ms": wait_ms}
                if "uia_index" in a and a["uia_index"] is not None:
                    uia_idx = _as_int(a, "uia_index")
                    if uia_idx < 1:
                        raise ValueError("uia_index must be >= 1")
                else:
                    uia_idx = 0
                if uia_idx > 0:
                    if not _is_tool_enabled("win_gui_click"):
                        return _error_block(
                            "tool_disabled",
                            "win_gui_type with uia_index blocked because win_gui_click is disabled by server policy",
                        )
                    payload["uia_index"] = uia_idx
                    annot_id = _as_str(a, "annotation_id", default="").strip()
                    if annot_id:
                        payload["annotation_id"] = annot_id
                if _as_bool(a, "clear", default=False):
                    payload["clear"] = True
                if paste:
                    if not _is_tool_enabled("win_gui_clipboard"):
                        raise _ToolDisabledError("win_gui_type with paste blocked because win_gui_clipboard is disabled by server policy")
                    payload["paste"] = True
                    if paste_delay != 150:
                        payload["paste_delay_ms"] = paste_delay
                if _as_bool(a, "press_enter", default=False):
                    payload["press_enter"] = True
                _apply_target_guard_args(payload, a)
                _apply_post_shot_args(payload, a, target=target_name)
                _apply_guard_args(payload, a)
                shot_active_win = bool(payload.get("shot_active_window"))
                if paste:
                    timeout = cli.calc_action_timeout(wait_ms, extra_ms=min(1000, max(50, paste_delay)) + 200)
                else:
                    timeout = cli.calc_action_timeout(wait_ms, extra_ms=len(txt) * 5 + 200)
            elif name == "win_gui_key":
                wait_ms = _as_int(a, "wait_ms", default=200)
                payload = {"action": "key", "combo": _as_str(a, "combo", required=True), "wait_ms": wait_ms}
                _apply_target_guard_args(payload, a)
                _apply_post_shot_args(payload, a, target=target_name)
                _apply_guard_args(payload, a)
                shot_active_win = bool(payload.get("shot_active_window"))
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
                policy_err = _validate_batch_steps_policy(steps, max_steps=100)
                if policy_err is not None:
                    return policy_err
                top_cs = _parse_coord_space(a)
                resolved_steps, shot_layout = _resolve_batch_coord_space(steps, top_cs, target=target_name)
                payload = {"action": "batch", "steps": resolved_steps}
                _apply_target_guard_args(payload, a)
                _apply_post_shot_args(payload, a, target=target_name)
                _apply_guard_args(payload, a)
                shot_active_win = _batch_result_shot_active_window(resolved_steps, payload)
                if shot_layout and "expected_layout_hash" not in payload:
                    payload["expected_layout_hash"] = shot_layout
                timeout = cli.estimate_batch_timeout(resolved_steps)
            else:
                return _error_block("invalid_argument", f"Unknown tool: {name}")

            is_mutating = (
                name in _MUTATING_UI_TOOLS
                or (name == "win_gui_clipboard" and payload.get("mode") == "set")
                or payload.get("action") == "shutdown"
            )
            try:
                resp = _send_to_target(
                    cli,
                    cfg,
                    payload,
                    timeout=timeout,
                    target_client=target_client,
                    target_name=target_name,
                )
            finally:
                if is_mutating:
                    invalidate_target_uia_cache(
                        target_name,
                        clear_diff=(payload.get("action") == "shutdown"),
                    )
            return response_to_content(resp, target=target_name, shot_active_window=shot_active_win)
    except _ToolDisabledError as exc:
        return _error_block("tool_disabled", str(exc))
    except _UnknownTargetError as exc:
        return _error_block("unknown_target", str(exc))
    except _ShotCoordError as exc:
        return _error_block(exc.error_code, exc.message)
    except (KeyError, ValueError, TypeError) as exc:
        return _error_block("invalid_argument", f"Invalid arguments: {exc}")
    except Exception as exc:
        return _error_block("internal_error", str(exc))
