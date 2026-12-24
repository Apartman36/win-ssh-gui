#!/usr/bin/env python3
"""Atheris fuzz target for win-ssh-gui recipe & MCP argument/coord parsers.

Bounded, deterministic, zero side effects, zero filesystem/network/OS/GUI calls.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import atheris

_REPO_ROOT = Path(__file__).resolve().parent.parent
for _path_entry in (str(_REPO_ROOT), str(_REPO_ROOT / "mcp")):
    if _path_entry not in sys.path:
        sys.path.insert(0, _path_entry)

with atheris.instrument_imports():
    from win_ssh_gui import recipes
    import win_ssh_gui_mcp as mcp_mod

_MAX_JSON_BYTES = 4096


def _fuzz_recipes(fdp: atheris.FuzzedDataProvider) -> None:
    name_candidate = fdp.ConsumeUnicodeNoSurrogates(128)
    try:
        safe = recipes.validate_recipe_name(name_candidate)
    except recipes.RecipeError:
        safe = None
    if safe is not None:
        assert recipes.RECIPE_NAME_RE.match(safe), f"regex mismatch: {safe!r}"
        assert "/" not in safe and "\\" not in safe and ".." not in safe
        assert "\n" not in safe and "\r" not in safe and not safe.endswith(".")
        assert safe.split(".", 1)[0].lower() not in recipes._WIN_RESERVED_DEVICE_NAMES

    raw_bytes = fdp.ConsumeBytes(min(fdp.remaining_bytes(), _MAX_JSON_BYTES))
    expected_name = safe or "fuzz_recipe"
    parsed_recipe = None
    try:
        parsed_recipe = recipes._parse_recipe_bytes(raw_bytes, expected_name)
    except recipes.RecipeError:
        parsed_recipe = None

    if parsed_recipe is not None:
        assert parsed_recipe["name"] == expected_name
        assert 1 <= len(parsed_recipe["steps"]) <= recipes.MAX_RECIPE_STEPS
        assert len(parsed_recipe["process"]) <= recipes.MAX_PROCESS_LEN
        assert len(parsed_recipe["description"]) <= recipes.MAX_DESCRIPTION_LEN

        params_raw = fdp.ConsumeBytes(min(fdp.remaining_bytes(), 1024))
        provided_params = None
        if params_raw:
            try:
                provided_params = json.loads(params_raw.decode("utf-8", errors="ignore"))
            except Exception:
                provided_params = None

        try:
            compiled = recipes.compile_recipe_steps(parsed_recipe, provided_params)
        except recipes.RecipeError:
            compiled = None
        if compiled is not None:
            assert len(compiled) == len(parsed_recipe["steps"])
            for step in compiled:
                assert step["action"] in recipes.ALLOWED_STEP_ACTIONS
                assert step["action"] not in ("shutdown", "batch", "recipe", "win_gui_recipe")

    # Exercise validate_steps & _validate_params_dict on arbitrary JSON structures
    if raw_bytes:
        try:
            obj = json.loads(raw_bytes.decode("utf-8", errors="ignore"))
        except Exception:
            obj = None
        if obj is not None:
            try:
                validated_steps = recipes.validate_steps(obj)
                assert 1 <= len(validated_steps) <= recipes.MAX_RECIPE_STEPS
            except recipes.RecipeError:
                pass
            try:
                recipes._validate_params_dict(obj, allow_none_values=fdp.ConsumeBool())
            except recipes.RecipeError:
                pass


def _fuzz_mcp_coords_and_args(fdp: atheris.FuzzedDataProvider) -> None:
    # Reset global shot metadata before each iteration for strict determinism
    with mcp_mod._LAST_SHOT_LOCK:
        mcp_mod._LAST_SHOT_META = None

    x0 = fdp.ConsumeIntInRange(-32768, 32768)
    y0 = fdp.ConsumeIntInRange(-32768, 32768)
    w = fdp.ConsumeIntInRange(-16, 4096)
    h = fdp.ConsumeIntInRange(-16, 4096)
    orig_w = fdp.ConsumeIntInRange(-16, 8192)
    orig_h = fdp.ConsumeIntInRange(-16, 8192)
    scale_x = fdp.ConsumeFloat()
    scale_y = fdp.ConsumeFloat()
    layout_hash = fdp.ConsumeUnicodeNoSurrogates(32)

    if fdp.ConsumeBool():
        img = {
            "x": x0,
            "y": y0,
            "width": w,
            "height": h,
            "orig_width": orig_w,
            "orig_height": orig_h,
            "scale_x": scale_x,
            "scale_y": scale_y,
        }
        mcp_mod._record_shot_meta({"ok": True, "layout_hash": layout_hash}, img)

    img_x = fdp.ConsumeIntInRange(-100, 5000)
    img_y = fdp.ConsumeIntInRange(-100, 5000)
    try:
        px, py, lhash = mcp_mod._map_shot_point(img_x, img_y)
    except mcp_mod._ShotCoordError as exc:
        assert exc.error_code in ("no_shot_context", "point_off_screen")
    else:
        with mcp_mod._LAST_SHOT_LOCK:
            shot = dict(mcp_mod._LAST_SHOT_META)
        assert shot["x"] <= px <= shot["x"] + shot["orig_width"] - 1
        assert shot["y"] <= py <= shot["y"] + shot["orig_height"] - 1
        assert isinstance(lhash, str)

    raw_json = fdp.ConsumeBytes(min(fdp.remaining_bytes(), _MAX_JSON_BYTES))
    parsed = None
    if raw_json:
        try:
            parsed = json.loads(raw_json.decode("utf-8", errors="ignore"))
        except Exception:
            parsed = None

    # Fail-closed C# coercion helpers must never raise on any JSON value
    assert isinstance(mcp_mod._step_truthy_for_csharp(parsed), bool)
    assert isinstance(mcp_mod._step_positive_int_for_csharp(parsed), bool)

    # Multi-target name/path/port validators must fail closed without filesystem I/O
    cand_name = fdp.ConsumeUnicodeNoSurrogates(80)
    try:
        safe_t = mcp_mod._validate_target_name(cand_name)
    except ValueError:
        safe_t = None
    if safe_t is not None:
        assert mcp_mod.TARGET_NAME_RE.match(safe_t) and ".." not in safe_t and safe_t != "default"

    cand_path = fdp.ConsumeUnicodeNoSurrogates(96)
    try:
        safe_p = mcp_mod._validate_safe_path_str(cand_path, "fuzz_path", allow_empty=True, reject_leading_dash=True)
    except ValueError:
        safe_p = None
    if safe_p:
        assert ".." not in Path(safe_p).parts and not safe_p.startswith("-") and "\x00" not in safe_p

    try:
        port_val = mcp_mod._parse_port_field(parsed, "fuzz_port", allow_str=True)
    except ValueError:
        pass
    else:
        assert 1 <= port_val <= 65535

    try:
        rect = mcp_mod._parse_rect_param(parsed, "region")
    except (ValueError, TypeError):
        pass
    else:
        assert len(rect) == 4 and rect[2] > 0 and rect[3] > 0

    if isinstance(parsed, dict):
        try:
            cs = mcp_mod._parse_coord_space(parsed)
            assert cs in ("screen", "shot")
        except (ValueError, TypeError):
            cs = "screen"

        for fn in (
            lambda d: mcp_mod._as_bool(d, "flag", default=False),
            lambda d: mcp_mod._as_int(d, "num", default=0),
            lambda d: mcp_mod._as_str(d, "text", default=""),
            lambda d: mcp_mod._apply_guard_args({}, d),
            lambda d: mcp_mod._apply_target_guard_args({}, d),
            lambda d: mcp_mod._apply_window_selector_args({}, d),
            lambda d: mcp_mod._apply_post_shot_args({"action": "click"}, d),
        ):
            try:
                fn(parsed)
            except (KeyError, ValueError, TypeError, mcp_mod._ToolDisabledError):
                pass

        ok, blocks = mcp_mod.response_to_content(parsed)
        assert isinstance(ok, bool) and isinstance(blocks, list) and len(blocks) >= 1
        tool_name = fdp.ConsumeUnicodeNoSurrogates(32)
        res = mcp_mod.build_tool_call_result(tool_name, ok, blocks)
        assert "content" in res and "isError" in res

        steps = parsed.get("steps")
        if steps is not None:
            try:
                policy_err = mcp_mod._validate_batch_steps_policy(steps)
            except ValueError:
                policy_err = ("err", [])
            if policy_err is None:
                try:
                    resolved, _ = mcp_mod._resolve_batch_coord_space(steps, cs)
                    assert len(resolved) == len(steps)
                except (KeyError, ValueError, TypeError, mcp_mod._ShotCoordError):
                    pass

    with mcp_mod._LAST_SHOT_LOCK:
        mcp_mod._LAST_SHOT_META = None


def test_one_input(data: bytes) -> None:
    if len(data) > 8192:
        data = data[:8192]
    fdp = atheris.FuzzedDataProvider(data)
    mode = fdp.ConsumeIntInRange(0, 1)
    if mode == 0:
        _fuzz_recipes(fdp)
    else:
        _fuzz_mcp_coords_and_args(fdp)


def main() -> None:
    mcp_mod.configure_runtime(
        local=True,
        read_only=False,
        disable_tools=set(),
        require_active_console=False,
    )
    atheris.Setup(sys.argv, test_one_input)
    atheris.Fuzz()


if __name__ == "__main__":
    main()
