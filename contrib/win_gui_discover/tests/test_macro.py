"""Unit tests for win_gui_run_macro compiler and executor."""

from __future__ import annotations

from win_gui_discover.backend import MockGuiBackend
from win_gui_discover.macro import compile_macro, win_gui_run_macro


def _profile_with_macros() -> dict:
    return {
        "schema_version": "1.0",
        "process": "AnyLogic",
        "version": "8.9.10",
        "anchor_fallback_order": ["api_cli", "hotkey", "uia", "relative_coords", "vision"],
        "macros": {
            "open_model": {
                "params": ["path"],
                "steps": [
                    {"action": "focus", "process": "AnyLogic"},
                    {
                        "action": "api_cli",
                        "anchor": "api_cli",
                        "command": ["AnyLogic.exe", "{path}"],
                        "fallbacks": [
                            {
                                "action": "key",
                                "anchor": "hotkey",
                                "combo": "Ctrl+O",
                                "expect_window": "Open model",
                                "timeout_ms": 3000,
                            }
                        ],
                    },
                    {
                        "action": "type",
                        "anchor": "uia",
                        "text": "{path}",
                        "press_enter": True,
                        "verify": "window_title_contains:{basename}",
                    },
                ],
                "post_condition": "active_window:{stem}",
            },
            "click_rel_only": {
                "params": [],
                "steps": [
                    {
                        "action": "click",
                        "anchor": "relative_coords",
                        "relative_coords": [0.5, 0.2],
                    }
                ],
            },
            "click_run_btn": {
                "params": [],
                "steps": [
                    {
                        "action": "click",
                        "anchor": "relative_coords",
                        "relative_coords": [0.5, 0.2],
                        "fallbacks": [
                            {"action": "click_uia", "anchor": "uia", "query": "Run"},
                        ],
                    }
                ],
            },
            "dangerous_exit": {
                "params": [],
                "steps": [{"action": "key", "combo": "Alt+F4"}],
            },
        },
    }


def test_compile_macro_substitutes_guards_and_fallback():
    prof = _profile_with_macros()
    compiled = compile_macro(prof, "open_model", {"path": r"C:\models\Taganka.alp"})
    steps = compiled["payload"]["steps"]

    # 0: focus AnyLogic
    assert steps[0] == {"action": "focus", "query": "AnyLogic"}
    # 1: api_cli skipped -> hotkey Ctrl+O (no duplicate guard since step 0 was focus AnyLogic)
    assert steps[1] == {"action": "key", "combo": "Ctrl+O", "expect_process": "AnyLogic"}
    # 2: expect_window -> wait_for
    assert steps[2]["action"] == "wait_for" and steps[2]["window_title"] == "Open model"
    # 3: strict guard injected before type because step 2 was wait_for(window_title=...)
    assert steps[3]["action"] == "wait_for" and steps[3]["active_window"] == "AnyLogic"
    # 4: type with substituted path and expect_process
    assert steps[4]["action"] == "type"
    assert steps[4]["text"] == r"C:\models\Taganka.alp"
    assert steps[4]["press_enter"] is True
    assert steps[4]["expect_process"] == "AnyLogic"
    # 5: verify -> window_title_contains:{basename}
    assert steps[5]["action"] == "wait_for" and steps[5]["window_title"] == "Taganka.alp"
    # 6: macro post_condition -> active_window:{stem}
    assert steps[6]["action"] == "wait_for" and steps[6]["active_window"] == "Taganka"

    # Anchor audit records skipping api_cli and choosing hotkey.
    assert compiled["anchor_audit"][1]["selected"] == "hotkey"
    assert compiled["anchor_audit"][1]["skipped"][0]["anchor"] == "api_cli"


def test_relative_coords_conversion_and_anchor_preference():
    prof = _profile_with_macros()

    # Without active_window_rect -> relative_coords skipped, falls back to click_uia("Run").
    no_rect = compile_macro(prof, "click_run_btn")
    assert no_rect["payload"]["steps"][0] == {"action": "click_uia", "query": "Run", "expect_process": "AnyLogic"}
    assert no_rect["anchor_audit"][0]["selected"] == "uia"

    # Even with active_window_rect -> anchor_fallback_order prefers uia over relative_coords.
    prefers_uia = compile_macro(prof, "click_run_btn", active_window_rect=[100, 50, 1000, 500])
    assert prefers_uia["payload"]["steps"][0] == {"action": "click_uia", "query": "Run", "expect_process": "AnyLogic"}
    assert prefers_uia["anchor_audit"][0]["selected"] == "uia"

    # When only relative_coords is provided -> computes physical pixels (100+0.5*1000=600, 50+0.2*500=150).
    with_rect = compile_macro(prof, "click_rel_only", active_window_rect=[100, 50, 1000, 500])
    assert with_rect["payload"]["steps"][0] == {
        "action": "click",
        "x": 600,
        "y": 150,
        "expect_process": "AnyLogic",
    }
    assert with_rect["anchor_audit"][0]["selected"] == "relative_coords"

    # Without rect and without fallback -> structured no_usable_anchor error.
    no_anchor = win_gui_run_macro(MockGuiBackend(), prof, "click_rel_only", dry_run=True)
    assert no_anchor["ok"] is False and no_anchor["error_code"] == "no_usable_anchor"


def test_dry_run_does_not_call_batch():
    backend = MockGuiBackend(windows=[{"process": "AnyLogic", "title": "AnyLogic", "rect": [0, 0, 1000, 800]}])
    res = win_gui_run_macro(
        backend,
        _profile_with_macros(),
        "open_model",
        params={"path": r"C:\m\demo.alp"},
        dry_run=True,
    )
    assert res["ok"] is True
    assert res["dry_run"] is True
    assert all(name != "win_gui_batch" for name, _ in backend.calls)


def test_structured_failure_reporting():
    backend = MockGuiBackend(
        windows=[{"process": "AnyLogic", "title": "AnyLogic", "rect": [0, 0, 1000, 800]}],
        batch_response={
            "ok": False,
            "error_code": "wait_timeout",
            "error": "Timed out waiting for Open model",
            "failed_step_index": 2,
            "completed_steps": 2,
        },
    )
    res = win_gui_run_macro(
        backend,
        _profile_with_macros(),
        "open_model",
        params={"path": r"C:\m\demo.alp"},
        dry_run=False,
    )
    assert res["ok"] is False
    assert res["error_code"] == "wait_timeout"
    assert res["failed_batch_index"] == 2
    assert res["failed_step"]["kind"] == "post_condition"
    assert res["failed_step"]["source_step_index"] == 1
    assert res["anchor_tried"] == "hotkey"
    assert res["hint"]


def test_missing_param_unknown_macro_destructive_gate_and_batch_limit():
    prof = _profile_with_macros()
    backend = MockGuiBackend()

    r_missing = win_gui_run_macro(backend, prof, "open_model", params={}, dry_run=True)
    assert r_missing["ok"] is False and r_missing["error_code"] == "missing_param"

    r_unknown = win_gui_run_macro(backend, prof, "nope", dry_run=True)
    assert r_unknown["ok"] is False and r_unknown["error_code"] == "macro_not_found"

    r_danger = win_gui_run_macro(backend, prof, "dangerous_exit", dry_run=True)
    assert r_danger["ok"] is False and r_danger["error_code"] == "confirmation_required"

    r_confirmed = win_gui_run_macro(backend, prof, "dangerous_exit", dry_run=True, confirm=True)
    assert r_confirmed["ok"] is True

    # >100 compiled steps rejected cleanly (60 key steps * 2 with guards > 100).
    big_prof = {
        "schema_version": "1.0",
        "process": "Notepad",
        "version": "1.0",
        "macros": {
            "huge": {
                "steps": [{"action": "key", "combo": "Tab", "expect_window": "Notepad"} for _ in range(40)],
            }
        },
    }
    r_big = win_gui_run_macro(backend, big_prof, "huge", dry_run=True)
    assert r_big["ok"] is False and r_big["error_code"] == "batch_too_large"
