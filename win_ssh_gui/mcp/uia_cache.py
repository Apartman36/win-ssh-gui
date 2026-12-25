"""Opt-in LRU UIA snapshot cache and structural diff engine for win_gui_uia."""
from __future__ import annotations

import copy
import threading
import time
from collections import OrderedDict, deque

MAX_UIA_CACHE_ENTRIES = 32
MAX_CACHE_TTL_MS = 60000
DEFAULT_SELECTOR_KEY = "foreground"

_COMPARE_FIELDS = (
    "role",
    "name",
    "id",
    "enabled",
    "rect",
    "value",
    "accelerator_key",
    "access_key",
)


def _norm_target(target_name) -> str:
    return "" if target_name is None else str(target_name)


def _extract_layout_hash(resp: dict) -> str:
    if not isinstance(resp, dict):
        return ""
    return str(resp.get("layout_hash") or "").strip()


def _extract_active_hwnd(resp: dict):
    if not isinstance(resp, dict):
        return None
    raw = resp.get("active_hwnd")
    if raw is None:
        scr = resp.get("screen")
        if isinstance(scr, dict):
            raw = scr.get("active_hwnd")
    if isinstance(raw, int) and not isinstance(raw, bool):
        return raw
    return None


def _extract_active_window(resp: dict) -> str:
    if not isinstance(resp, dict):
        return ""
    raw = resp.get("active_window")
    if raw is None:
        scr = resp.get("screen")
        if isinstance(scr, dict):
            raw = scr.get("active_window")
    return str(raw or "").strip()


def _compact_node(el) -> dict:
    if not isinstance(el, dict):
        return {}
    out = {}
    has_rect = "rect" in el and el["rect"] is not None
    for k, v in el.items():
        if k == "center" and has_rect:
            continue
        if k == "enabled" and v is True:
            continue
        if k in ("id", "name", "value", "access_key", "accelerator_key") and (v is None or v == ""):
            continue
        out[k] = list(v) if isinstance(v, list) else copy.deepcopy(v) if isinstance(v, dict) else v
    return out


def _node_role(el: dict) -> str:
    return str(el.get("role") or el.get("control_type") or "").strip()


def _node_aid(el: dict) -> str:
    return str(el.get("id") or el.get("automation_id") or "").strip()


def _node_name(el: dict) -> str:
    return str(el.get("name") or "").strip()


def _node_loc(el: dict):
    path = el.get("path")
    if path is not None and str(path).strip():
        return ("path", str(path).strip())
    rect = el.get("rect")
    if isinstance(rect, (list, tuple)) and len(rect) == 4:
        return ("rect", tuple(rect))
    return None


def _node_identity(el: dict) -> tuple:
    return (_node_role(el), _node_aid(el), _node_name(el), _node_loc(el))


def _canonical_field_value(el: dict, field: str):
    if field == "role":
        return _node_role(el)
    if field == "id":
        return _node_aid(el)
    if field == "name":
        return _node_name(el)
    if field == "enabled":
        val = el.get("enabled", True)
        return True if val is None else bool(val)
    if field == "rect":
        rect = el.get("rect")
        return tuple(rect) if isinstance(rect, (list, tuple)) else None
    val = el.get(field)
    return "" if val is None else str(val)


def _diff_node_fields(old_el: dict, new_el: dict) -> dict:
    prev = {}
    for field in _COMPARE_FIELDS:
        old_val = _canonical_field_value(old_el, field)
        new_val = _canonical_field_value(new_el, field)
        if old_val != new_val:
            if field == "rect":
                prev[field] = list(old_val) if old_val is not None else None
            else:
                prev[field] = old_val
    return prev


def _pair_unique_by_key(old_nodes: list, new_nodes: list, old_rem: list, new_rem: list, key_fn):
    old_by_key = {}
    old_counts = {}
    for idx in old_rem:
        k = key_fn(old_nodes[idx])
        if k is None:
            continue
        old_counts[k] = old_counts.get(k, 0) + 1
        old_by_key[k] = idx

    new_by_key = {}
    new_counts = {}
    for idx in new_rem:
        k = key_fn(new_nodes[idx])
        if k is None:
            continue
        new_counts[k] = new_counts.get(k, 0) + 1
        new_by_key[k] = idx

    matched = []
    matched_old = set()
    matched_new = set()
    for k, old_idx in old_by_key.items():
        if old_counts[k] == 1 and new_counts.get(k) == 1:
            new_idx = new_by_key[k]
            matched.append((old_idx, new_idx))
            matched_old.add(old_idx)
            matched_new.add(new_idx)
    next_old = [i for i in old_rem if i not in matched_old]
    next_new = [i for i in new_rem if i not in matched_new]
    return matched, next_old, next_new


def diff_uia_elements(prev_elements: list, new_elements: list) -> dict:
    """Compare two UIA element snapshots and return compact added/removed/updated diff."""
    old_nodes = [el for el in (prev_elements or ()) if isinstance(el, dict)]
    new_nodes = [el for el in (new_elements or ()) if isinstance(el, dict)]

    # Pass 1: exact (control_type, automation_id, name, path/rect) FIFO match
    old_buckets = {}
    for idx, el in enumerate(old_nodes):
        old_buckets.setdefault(_node_identity(el), deque()).append(idx)

    matched_pairs = []
    matched_old = set()
    matched_new = set()
    for new_idx, el in enumerate(new_nodes):
        q = old_buckets.get(_node_identity(el))
        if q:
            old_idx = q.popleft()
            matched_pairs.append((old_idx, new_idx))
            matched_old.add(old_idx)
            matched_new.add(new_idx)

    old_rem = [i for i in range(len(old_nodes)) if i not in matched_old]
    new_rem = [i for i in range(len(new_nodes)) if i not in matched_new]

    # Pass 2: unique stable fallbacks for updated nodes (renamed, moved, or toggled)
    for key_fn in (
        lambda el: (_node_role(el), _node_aid(el)) if _node_aid(el) else None,
        lambda el: (_node_role(el), _node_name(el)) if (not _node_aid(el) and _node_name(el)) else None,
        lambda el: (_node_role(el), _node_loc(el)) if (not _node_aid(el) and _node_loc(el) is not None) else None,
    ):
        if not old_rem or not new_rem:
            break
        pairs, old_rem, new_rem = _pair_unique_by_key(old_nodes, new_nodes, old_rem, new_rem, key_fn)
        matched_pairs.extend(pairs)

    matched_pairs.sort(key=lambda p: p[1])
    updated = []
    unchanged_count = 0
    for old_idx, new_idx in matched_pairs:
        prev_diff = _diff_node_fields(old_nodes[old_idx], new_nodes[new_idx])
        if not prev_diff:
            unchanged_count += 1
        else:
            item = _compact_node(new_nodes[new_idx])
            item["prev"] = prev_diff
            updated.append(item)

    removed = [_compact_node(old_nodes[i]) for i in old_rem]
    added = [_compact_node(new_nodes[i]) for i in new_rem]
    changed = bool(added or removed or updated)
    return {
        "changed": changed,
        "added": added,
        "removed": removed,
        "updated": updated,
        "unchanged_count": unchanged_count,
    }


class UiaSnapshotCache:
    """Thread-safe bounded LRU cache for UIA snapshots and diff baselines."""

    def __init__(self, max_entries: int = MAX_UIA_CACHE_ENTRIES, clock=None):
        self._lock = threading.Lock()
        self._max_entries = max(1, int(max_entries))
        self._clock = clock or time.monotonic
        self._ttl_entries: OrderedDict = OrderedDict()
        self._diff_baselines: OrderedDict = OrderedDict()

    @staticmethod
    def make_cache_key(
        target_name,
        selector_key: str,
        depth: int,
        max_nodes: int,
        format_flags: str = "compact",
    ) -> tuple:
        return (
            _norm_target(target_name),
            str(selector_key or DEFAULT_SELECTOR_KEY),
            int(depth),
            int(max_nodes),
            str(format_flags or "compact"),
        )

    def peek_ttl(self, cache_key: tuple, ttl_ms: int):
        if ttl_ms <= 0:
            return None
        now = self._clock()
        with self._lock:
            entry = self._ttl_entries.get(cache_key)
            if entry is None:
                return None
            age_ms = int((now - entry["stored_at"]) * 1000.0)
            if age_ms < 0:
                age_ms = 0
            if age_ms > ttl_ms:
                self._ttl_entries.pop(cache_key, None)
                return None
            self._ttl_entries.move_to_end(cache_key)
            return copy.deepcopy(entry), age_ms

    @staticmethod
    def is_ping_consistent(entry: dict, ping_resp: dict) -> bool:
        if not isinstance(entry, dict) or not isinstance(ping_resp, dict):
            return False
        if not ping_resp.get("ok") or ping_resp.get("locked"):
            return False

        cached_lh = str(entry.get("layout_hash") or "").strip()
        ping_lh = _extract_layout_hash(ping_resp)
        if cached_lh or ping_lh:
            if cached_lh.lower() != ping_lh.lower():
                return False

        cached_hwnd = entry.get("active_hwnd")
        ping_hwnd = _extract_active_hwnd(ping_resp)
        if cached_hwnd is not None and ping_hwnd is not None and cached_hwnd != ping_hwnd:
            return False

        cached_win = str(entry.get("active_window") or "").strip()
        ping_win = _extract_active_window(ping_resp)
        if cached_win and ping_win and cached_win != ping_win:
            return False

        return True

    @staticmethod
    def build_cached_response(entry: dict, age_ms: int) -> dict:
        out = copy.deepcopy(entry["response"])
        out["cached"] = True
        out["cache_age_ms"] = max(0, int(age_ms))
        return out

    def store(
        self,
        cache_key: tuple,
        resp: dict,
        *,
        target_name=None,
        selector_key: str = DEFAULT_SELECTOR_KEY,
    ) -> None:
        if not isinstance(resp, dict) or not resp.get("ok"):
            return
        now = self._clock()
        tkey = _norm_target(target_name)
        skey = str(selector_key or DEFAULT_SELECTOR_KEY)
        elements = [el for el in (resp.get("elements") or ()) if isinstance(el, dict)]
        entry = {
            "stored_at": now,
            "response": copy.deepcopy(resp),
            "elements": copy.deepcopy(elements),
            "layout_hash": _extract_layout_hash(resp),
            "active_hwnd": _extract_active_hwnd(resp),
            "active_window": _extract_active_window(resp),
            "target_key": tkey,
            "selector_key": skey,
        }
        diff_key = (tkey, skey)
        with self._lock:
            self._ttl_entries[cache_key] = entry
            self._ttl_entries.move_to_end(cache_key)
            while len(self._ttl_entries) > self._max_entries:
                self._ttl_entries.popitem(last=False)

            self._diff_baselines[diff_key] = {
                "stored_at": now,
                "elements": copy.deepcopy(elements),
                "layout_hash": entry["layout_hash"],
                "active_hwnd": entry["active_hwnd"],
                "active_window": entry["active_window"],
            }
            self._diff_baselines.move_to_end(diff_key)
            while len(self._diff_baselines) > self._max_entries:
                self._diff_baselines.popitem(last=False)

    def get_diff_baseline(self, target_name=None, selector_key: str = DEFAULT_SELECTOR_KEY):
        diff_key = (_norm_target(target_name), str(selector_key or DEFAULT_SELECTOR_KEY))
        with self._lock:
            base = self._diff_baselines.get(diff_key)
            if base is None:
                return None
            self._diff_baselines.move_to_end(diff_key)
            return copy.deepcopy(base)

    def invalidate_target(self, target_name=None, *, clear_diff: bool = False) -> int:
        tkey = _norm_target(target_name)
        removed = 0
        with self._lock:
            for k in [k for k in self._ttl_entries if k[0] == tkey]:
                self._ttl_entries.pop(k, None)
                removed += 1
            if clear_diff:
                for k in [k for k in self._diff_baselines if k[0] == tkey]:
                    self._diff_baselines.pop(k, None)
        return removed

    def clear(self) -> None:
        with self._lock:
            self._ttl_entries.clear()
            self._diff_baselines.clear()

    def size(self) -> int:
        with self._lock:
            return len(self._ttl_entries)


_UIA_CACHE = UiaSnapshotCache()


def invalidate_target_uia_cache(target_name=None, *, clear_diff: bool = False) -> int:
    return _UIA_CACHE.invalidate_target(target_name=target_name, clear_diff=clear_diff)


def clear_uia_cache() -> None:
    _UIA_CACHE.clear()
