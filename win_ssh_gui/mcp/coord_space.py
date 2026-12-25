"""Shot-space coordinate mapping, screenshot metadata cache, and strict scalar helpers."""
from __future__ import annotations

import math
import threading

_LAST_SHOT_LOCK = threading.Lock()
_LAST_SHOT_META = None
_TARGET_SHOT_META = {}


class _ShotCoordError(Exception):
    """Raised when coord_space='shot' cannot safely map screenshot coordinates."""

    def __init__(self, error_code: str, message: str):
        super().__init__(message)
        self.error_code = error_code
        self.message = message


def _is_strict_int(val) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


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


def _step_truthy_for_csharp(val) -> bool:
    """Fail-closed truthiness check matching C# Convert.ToBoolean coercions."""
    if val is None or val is False:
        return False
    if isinstance(val, (int, float)):
        return val != 0
    if isinstance(val, str):
        return val.strip().lower() not in ("", "0", "0.0", "false")
    return True


def _step_positive_int_for_csharp(val) -> bool:
    """Fail-closed non-zero int check matching C# unchecked((int)Convert.ToInt64) coercions."""
    if val is None or val is False:
        return False
    if val is True:
        return True
    if isinstance(val, (int, float)):
        return val != 0
    if isinstance(val, str):
        s = val.strip().lower()
        if s in ("", "0", "0.0", "false"):
            return False
        try:
            return float(s) != 0
        except ValueError:
            return True
    return True


def _clear_shot_meta() -> None:
    global _LAST_SHOT_META
    with _LAST_SHOT_LOCK:
        _LAST_SHOT_META = None
        _TARGET_SHOT_META.clear()


def _last_shot_was_active_window(target: str = None) -> bool:
    with _LAST_SHOT_LOCK:
        raw_shot = _LAST_SHOT_META if target is None else _TARGET_SHOT_META.get(target)
        return bool(raw_shot.get("active_window")) if isinstance(raw_shot, dict) else False


def _record_shot_meta(resp: dict, img: dict, target: str = None, active_window: bool = False) -> None:
    global _LAST_SHOT_META
    x = img.get("x", 0)
    y = img.get("y", 0)
    w = img.get("width", 0)
    h = img.get("height", 0)
    orig_w = img.get("orig_width", w)
    orig_h = img.get("orig_height", h)
    if not all(_is_strict_int(v) for v in (x, y, w, h, orig_w, orig_h)):
        return
    if w <= 0 or h <= 0 or orig_w <= 0 or orig_h <= 0:
        return
    if any(abs(v) > 10**9 for v in (x, y, w, h, orig_w, orig_h)):
        return
    raw_sx = img.get("scale_x")
    raw_sy = img.get("scale_y")
    if not isinstance(raw_sx, bool) and isinstance(raw_sx, (int, float)) and math.isfinite(raw_sx) and raw_sx > 0:
        sx = float(raw_sx)
    else:
        sx = float(orig_w) / float(w)
    if not isinstance(raw_sy, bool) and isinstance(raw_sy, (int, float)) and math.isfinite(raw_sy) and raw_sy > 0:
        sy = float(raw_sy)
    else:
        sy = float(orig_h) / float(h)
    layout_hash = str(resp.get("layout_hash") or "").strip()
    meta_entry = {
        "x": x,
        "y": y,
        "width": w,
        "height": h,
        "orig_width": orig_w,
        "orig_height": orig_h,
        "scale_x": sx,
        "scale_y": sy,
        "layout_hash": layout_hash,
        "active_window": bool(active_window),
    }
    with _LAST_SHOT_LOCK:
        if target is None:
            _LAST_SHOT_META = meta_entry
        else:
            _TARGET_SHOT_META[target] = meta_entry


def _parse_coord_space(a: dict, default: str = "screen") -> str:
    raw = _as_str(a, "coord_space", default=default).strip().lower()
    if not raw:
        return default
    if raw not in ("screen", "shot"):
        raise ValueError(f"Invalid coord_space: {raw!r} (expected 'screen' or 'shot')")
    return raw


def _map_shot_point(img_x: int, img_y: int, target: str = None) -> tuple:
    with _LAST_SHOT_LOCK:
        raw_shot = _LAST_SHOT_META if target is None else _TARGET_SHOT_META.get(target)
        shot = dict(raw_shot) if raw_shot is not None else None
    if shot is None:
        if target is not None:
            raise _ShotCoordError(
                "no_shot_context",
                f"No cached screenshot metadata for target {target!r}; call win_gui_shot(target={target!r}) first before using coord_space='shot'",
            )
        raise _ShotCoordError(
            "no_shot_context",
            "No cached screenshot metadata; call win_gui_shot first before using coord_space='shot'",
        )
    w = shot["width"]
    h = shot["height"]
    if img_x < 0 or img_y < 0 or img_x >= w or img_y >= h:
        raise _ShotCoordError(
            "point_off_screen",
            f"Shot coordinate ({img_x}, {img_y}) is outside last shot_size [{w}, {h}]",
        )
    try:
        raw_x = shot["x"] + img_x * shot["scale_x"]
        raw_y = shot["y"] + img_y * shot["scale_y"]
    except OverflowError:
        raise _ShotCoordError(
            "point_off_screen",
            f"Shot coordinate ({img_x}, {img_y}) overflowed transform",
        )
    if not (math.isfinite(raw_x) and math.isfinite(raw_y)):
        raise _ShotCoordError(
            "point_off_screen",
            f"Shot coordinate ({img_x}, {img_y}) produced non-finite transform",
        )
    px = int(round(raw_x))
    py = int(round(raw_y))
    px = max(shot["x"], min(shot["x"] + shot["orig_width"] - 1, px))
    py = max(shot["y"], min(shot["y"] + shot["orig_height"] - 1, py))
    return px, py, shot["layout_hash"]
