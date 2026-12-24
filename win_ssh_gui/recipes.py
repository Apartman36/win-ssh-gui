"""Opt-in safe JSON recipe storage & compiler for win-ssh-gui (--recipes)."""
from __future__ import annotations

import errno
import json
import math
import os
import re
import secrets
import stat
import tempfile
from pathlib import Path
from typing import Any

RECIPE_NAME_RE = re.compile(r"\A[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}\Z")
PARAM_NAME_RE = re.compile(r"\A[a-zA-Z_][a-zA-Z0-9_]{0,63}\Z")
PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]{0,63})\}")
EXACT_PLACEHOLDER_RE = re.compile(r"\A\{([a-zA-Z_][a-zA-Z0-9_]{0,63})\}\Z")
_WIN_RESERVED_DEVICE_NAMES = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)}
)
MAX_RECIPE_STEPS = 50
MAX_RECIPE_BYTES = 32 * 1024
MAX_COMPILED_RECIPE_BYTES = 1024 * 1024
MAX_DESCRIPTION_LEN = 200
MAX_PROCESS_LEN = 128
MAX_RECIPE_DEPTH = 32
ALLOWED_STEP_ACTIONS = frozenset({
    "ping", "status", "shot", "uia", "wait_for", "focus",
    "click", "click_uia", "drag", "scroll", "type", "key", "clipboard", "sleep",
})


class RecipeError(Exception):
    def __init__(self, error_code: str, message: str):
        super().__init__(message)
        self.error_code = error_code
        self.message = message


def default_recipes_dir() -> Path:
    env_dir = os.environ.get("WIN_SSH_GUI_RECIPES_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    if os.name == "nt" and os.environ.get("LOCALAPPDATA", "").strip():
        return Path(os.environ["LOCALAPPDATA"].strip()) / "win-ssh-gui" / "recipes"
    return Path.home() / ".config" / "win-ssh-gui" / "recipes"


def _is_reparse_or_symlink(path: Path) -> bool:
    for fn in (lambda p: p.is_symlink(), getattr(os.path, "isjunction", None)):
        if callable(fn):
            try:
                if fn(path):
                    return True
            except OSError:
                pass
    try:
        st = os.lstat(path)
        reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
        return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & reparse)
    except OSError:
        return False


def validate_recipe_name(name: Any) -> str:
    if not isinstance(name, str) or not RECIPE_NAME_RE.match(name) or ".." in name or name.endswith("."):
        raise RecipeError("invalid_recipe_name", "Recipe name must match ^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$ without '..' or trailing '.'")
    if name.split(".", 1)[0].lower() in _WIN_RESERVED_DEVICE_NAMES:
        raise RecipeError("invalid_recipe_name", f"Recipe name uses reserved Windows device name: {name!r}")
    return name


def _check_dir_no_symlinks(raw_dir: Path) -> None:
    abs_dir = Path(os.path.abspath(str(raw_dir)))
    if _is_reparse_or_symlink(abs_dir):
        raise RecipeError("symlink_refused", f"Refusing symlink/junction recipes_dir: {raw_dir}")
    stop_roots = set()
    for p in (Path.home(), Path(tempfile.gettempdir())):
        stop_roots.add(os.path.normcase(str(p)))
        try:
            stop_roots.add(os.path.normcase(str(p.resolve())))
        except OSError:
            pass
    if os.environ.get("LOCALAPPDATA"):
        stop_roots.add(os.path.normcase(os.environ["LOCALAPPDATA"]))
    cur = abs_dir.parent
    for _ in range(16):
        if not cur or cur == cur.parent or os.path.normcase(str(cur)) in stop_roots:
            break
        if _is_reparse_or_symlink(cur):
            raise RecipeError("symlink_refused", f"Refusing symlink/junction parent of recipes_dir: {cur}")
        cur = cur.parent


def _resolve_base_dir(recipes_dir: str | Path, *, create: bool = False) -> Path:
    raw = Path(recipes_dir).expanduser() if recipes_dir else default_recipes_dir()
    _check_dir_no_symlinks(raw)
    if create:
        raw.mkdir(parents=True, exist_ok=True)
        _check_dir_no_symlinks(raw)
    elif raw.exists() and not raw.is_dir():
        raise RecipeError("invalid_argument", f"recipes_dir is not a directory: {raw}")
    return raw.resolve()


def resolve_recipe_path(recipes_dir: str | Path, name: Any, *, create_dir: bool = False) -> tuple[Path, Path]:
    safe_name = validate_recipe_name(name)
    base = _resolve_base_dir(recipes_dir, create=create_dir)
    cand = base / f"{safe_name}.json"
    if _is_reparse_or_symlink(cand):
        raise RecipeError("symlink_refused", f"Refusing symlink/junction recipe file: {safe_name}")
    resolved = cand.resolve()
    base_str, res_str = str(base), str(resolved)
    if (
        not resolved.is_relative_to(base)
        or resolved.parent != base
        or os.path.commonpath([base_str, res_str]) != base_str
        or not res_str.startswith(base_str + os.sep)
    ):
        raise RecipeError("path_outside_recipes_dir", f"Recipe path escapes recipes_dir: {safe_name}")
    return base, resolved


def _safe_read_bytes(path: Path) -> bytes:
    if _is_reparse_or_symlink(path):
        raise RecipeError("symlink_refused", f"Refusing symlink/junction recipe file: {path.stem}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(str(path), flags)
    except FileNotFoundError:
        raise RecipeError("recipe_not_found", f"Recipe not found: {path.stem}")
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise RecipeError("symlink_refused", f"Refusing symlink recipe file: {path.stem}")
        raise RecipeError("recipe_invalid", f"Failed to open recipe '{path.stem}': {exc}")
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise RecipeError("recipe_invalid", f"Recipe is not a regular file: {path.stem}")
        if st.st_size > MAX_RECIPE_BYTES:
            raise RecipeError("recipe_too_large", f"Recipe exceeds {MAX_RECIPE_BYTES} byte limit")
        chunks, total = [], 0
        while True:
            chunk = os.read(fd, 8192)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_RECIPE_BYTES:
                raise RecipeError("recipe_too_large", f"Recipe exceeds {MAX_RECIPE_BYTES} byte limit")
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def _safe_write_atomic(path: Path, base: Path, payload: bytes) -> None:
    if _is_reparse_or_symlink(path):
        raise RecipeError("symlink_refused", f"Refusing to overwrite symlink/junction recipe: {path.stem}")
    tmp = base / f".{path.stem}.{secrets.token_hex(6)}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(str(tmp), flags, 0o600)
    try:
        view, written = memoryview(payload), 0
        while written < len(payload):
            n = os.write(fd, view[written:])
            if n <= 0:
                raise OSError("Short write saving recipe")
            written += n
        os.close(fd)
        fd = -1
        if _is_reparse_or_symlink(path):
            raise RecipeError("symlink_refused", f"Refusing to overwrite symlink/junction recipe: {path.stem}")
        os.replace(str(tmp), str(path))
    except Exception:
        if fd >= 0:
            os.close(fd)
        try:
            os.unlink(str(tmp))
        except OSError:
            pass
        raise


def validate_steps(steps: Any) -> list[dict]:
    if not isinstance(steps, list) or not (1 <= len(steps) <= MAX_RECIPE_STEPS):
        raise RecipeError("invalid_argument", f"steps must be a list of 1..{MAX_RECIPE_STEPS} step objects")
    out = []
    for idx, st in enumerate(steps):
        if not isinstance(st, dict):
            raise RecipeError("invalid_argument", f"Recipe step {idx} must be an object")
        act = st.get("action")
        if not isinstance(act, str) or not act.strip():
            raise RecipeError("invalid_argument", f"Recipe step {idx} requires a string action")
        act_norm = act.strip().lower()
        if act_norm == "shutdown":
            raise RecipeError("tool_disabled", "Action 'shutdown' is not allowed inside recipes")
        if act_norm in ("batch", "recipe", "win_gui_recipe"):
            raise RecipeError("nested_batch", f"Nested '{act_norm}' action is not allowed inside recipes")
        if act_norm not in ALLOWED_STEP_ACTIONS:
            raise RecipeError("invalid_argument", f"Unknown recipe step action at index {idx}: {act!r}")
        step_copy = dict(st)
        step_copy["action"] = act_norm
        out.append(step_copy)
    return out


def _validate_params_dict(params: Any, *, allow_none_values: bool) -> dict:
    if params is None:
        return {}
    if not isinstance(params, dict):
        raise RecipeError("invalid_argument", "params must be an object")
    clean = {}
    for k, v in params.items():
        if not isinstance(k, str) or not PARAM_NAME_RE.match(k):
            raise RecipeError("invalid_argument", f"Invalid recipe parameter name: {k!r}")
        if v is None:
            if allow_none_values:
                clean[k] = None
                continue
            raise RecipeError("invalid_argument", f"Recipe parameter '{k}' cannot be null")
        if not isinstance(v, (str, int, float, bool)):
            raise RecipeError("invalid_argument", f"Recipe parameter '{k}' must be string, number, or boolean")
        if isinstance(v, float) and not math.isfinite(v):
            raise RecipeError("invalid_argument", f"Recipe parameter '{k}' must be a finite number")
        clean[k] = v
    return clean


def _parse_recipe_bytes(raw: bytes, expected_name: str) -> dict:
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise RecipeError("recipe_invalid", f"Invalid recipe JSON for '{expected_name}': {exc}")
    if not isinstance(data, dict):
        raise RecipeError("recipe_invalid", f"Recipe '{expected_name}' must be a JSON object")
    steps = validate_steps(data.get("steps"))
    process, desc = data.get("process", ""), data.get("description", "")
    if not isinstance(process, str) or len(process) > MAX_PROCESS_LEN:
        raise RecipeError("recipe_invalid", f"Invalid process field in recipe '{expected_name}'")
    if not isinstance(desc, str) or len(desc) > MAX_DESCRIPTION_LEN:
        raise RecipeError("recipe_invalid", f"Invalid description field in recipe '{expected_name}'")
    params = _validate_params_dict(data.get("params"), allow_none_values=True)
    return {"name": expected_name, "process": process.strip(), "description": desc.strip(), "params": params, "steps": steps}


def list_recipes(recipes_dir: str | Path, process_filter: str = "") -> dict:
    base = _resolve_base_dir(recipes_dir, create=False)
    proc_q = process_filter.strip().lower() if isinstance(process_filter, str) else ""
    items = []
    if base.is_dir():
        for entry in sorted(base.iterdir(), key=lambda p: p.name):
            if entry.suffix != ".json" or not RECIPE_NAME_RE.match(entry.stem) or _is_reparse_or_symlink(entry):
                continue
            try:
                resolved = entry.resolve()
                if not resolved.is_relative_to(base) or resolved.parent != base:
                    continue
                rec = _parse_recipe_bytes(_safe_read_bytes(resolved), entry.stem)
            except RecipeError:
                continue
            if proc_q and rec["process"].lower() != proc_q:
                continue
            items.append({
                "name": rec["name"], "process": rec["process"],
                "description": rec["description"], "params": rec["params"], "step_count": len(rec["steps"]),
            })
    return {"ok": True, "action": "recipe", "mode": "list", "recipes_dir": str(base), "recipes": items, "count": len(items)}


def get_recipe(recipes_dir: str | Path, name: Any) -> dict:
    _, resolved = resolve_recipe_path(recipes_dir, name, create_dir=False)
    return {"ok": True, "action": "recipe", "mode": "get", "recipe": _parse_recipe_bytes(_safe_read_bytes(resolved), resolved.stem)}


def save_recipe(recipes_dir: str | Path, name: Any, steps: Any, *, process: str = "", description: str = "", params: Any = None) -> dict:
    safe_name = validate_recipe_name(name)
    if not isinstance(process, str) or len(process.strip()) > MAX_PROCESS_LEN:
        raise RecipeError("invalid_argument", f"process must be a string <= {MAX_PROCESS_LEN} chars")
    if not isinstance(description, str) or len(description.strip()) > MAX_DESCRIPTION_LEN:
        raise RecipeError("invalid_argument", f"description must be a string <= {MAX_DESCRIPTION_LEN} chars")
    clean_steps = validate_steps(steps)
    record = {
        "name": safe_name, "process": process.strip(), "description": description.strip(),
        "params": _validate_params_dict(params, allow_none_values=True), "steps": clean_steps,
    }
    try:
        encoded = (json.dumps(record, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")
    except ValueError as exc:
        raise RecipeError("invalid_argument", f"Recipe contains non-JSON-serializable value: {exc}")
    if len(encoded) > MAX_RECIPE_BYTES:
        raise RecipeError("recipe_too_large", f"Recipe JSON exceeds {MAX_RECIPE_BYTES} byte limit")
    base, resolved = resolve_recipe_path(recipes_dir, safe_name, create_dir=True)
    _safe_write_atomic(resolved, base, encoded)
    return {"ok": True, "action": "recipe", "mode": "save", "name": safe_name, "process": record["process"], "step_count": len(clean_steps), "bytes": len(encoded)}


def delete_recipe(recipes_dir: str | Path, name: Any) -> dict:
    _, resolved = resolve_recipe_path(recipes_dir, name, create_dir=False)
    if _is_reparse_or_symlink(resolved):
        raise RecipeError("symlink_refused", f"Refusing to delete symlink/junction recipe: {resolved.stem}")
    try:
        os.unlink(str(resolved))
    except FileNotFoundError:
        raise RecipeError("recipe_not_found", f"Recipe not found: {resolved.stem}")
    return {"ok": True, "action": "recipe", "mode": "delete", "name": resolved.stem, "deleted": True}


def _substitute_value(val: Any, values: dict, _depth: int = 0) -> Any:
    if _depth > MAX_RECIPE_DEPTH:
        raise RecipeError("recipe_invalid", f"Recipe nesting depth exceeds {MAX_RECIPE_DEPTH}")
    if isinstance(val, str):
        exact = EXACT_PLACEHOLDER_RE.fullmatch(val)
        if exact is not None:
            key = exact.group(1)
            if key not in values or values[key] is None:
                raise RecipeError("missing_recipe_param", f"Missing required recipe parameter: {key}")
            return values[key]

        def _repl(m: re.Match) -> str:
            key = m.group(1)
            if key not in values or values[key] is None:
                raise RecipeError("missing_recipe_param", f"Missing required recipe parameter: {key}")
            v = values[key]
            return ("true" if v else "false") if isinstance(v, bool) else str(v)
        return PLACEHOLDER_RE.sub(_repl, val)
    if isinstance(val, list):
        return [_substitute_value(item, values, _depth + 1) for item in val]
    if isinstance(val, dict):
        return {k: _substitute_value(v, values, _depth + 1) for k, v in val.items()}
    return val


def compile_recipe_steps(recipe: dict, provided_params: Any = None) -> list[dict]:
    merged = dict(recipe.get("params") or {})
    merged.update(_validate_params_dict(provided_params, allow_none_values=False))
    compiled = validate_steps([{k: (v if k == "action" else _substitute_value(v, merged)) for k, v in st.items()} for st in recipe["steps"]])
    try:
        encoded = json.dumps(compiled, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    except ValueError as exc:
        raise RecipeError("invalid_argument", f"Compiled recipe contains non-JSON-serializable value: {exc}")
    if len(encoded) > MAX_COMPILED_RECIPE_BYTES:
        raise RecipeError("recipe_too_large", f"Compiled recipe exceeds {MAX_COMPILED_RECIPE_BYTES} byte limit")
    return compiled
