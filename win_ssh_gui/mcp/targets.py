"""Opt-in multi-target (--targets) config validation, client pooling, and routing."""
from __future__ import annotations

import atexit
import errno
import json
import os
import re
import stat
import threading
from pathlib import Path

TARGET_NAME_RE = re.compile(r"\A[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}\Z")
CONTROL_PERSIST_RE = re.compile(r"\A(?:yes|no|[0-9]+[smhdSMHD]?)\Z")
MAX_TARGETS = 64
MAX_TARGETS_BYTES = 128 * 1024
MAX_TARGET_DESC_LEN = 200
ALLOWED_TARGET_KEYS = frozenset({
    "host",
    "user",
    "port",
    "ssh_port",
    "identity",
    "identity_file",
    "key",
    "gui_port",
    "local",
    "auto_init",
    "allow_v1_fallback",
    "local_dir",
    "token_file",
    "task_name",
    "remote_dir",
    "exe_name",
    "token_name",
    "token_cache",
    "control_persist",
    "config",
    "description",
})

_TARGET_CLIENTS_LOCK = threading.Lock()
_TARGET_CLIENTS = {}
_TARGET_LOCKS_GUARD = threading.Lock()
_DEFAULT_TARGET_LOCK = threading.Lock()
_TARGET_EXEC_LOCKS = {}
_TARGETS_STATE = {
    "enabled": False,
    "path": "",
    "default": "",
    "order": [],
    "targets": {},
}


class _UnknownTargetError(Exception):
    """Raised when a requested target name is not configured."""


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


def _validate_safe_path_str(
    raw,
    field_name: str,
    *,
    allow_empty: bool = False,
    reject_leading_dash: bool = False,
) -> str:
    if not isinstance(raw, str):
        raise ValueError(f"{field_name} must be a string")
    val = raw.strip()
    if not val:
        if allow_empty:
            return ""
        raise ValueError(f"{field_name} must not be empty")
    if any(ord(ch) < 32 or ch == '"' for ch in val):
        raise ValueError(f"Unsafe characters in {field_name}: {val!r}")
    if any(part == ".." for part in re.split(r"[/\\]+", val)) or ".." in Path(val).parts:
        raise ValueError(f"Path traversal ('..') is forbidden in {field_name}: {val!r}")
    if reject_leading_dash and val.startswith("-"):
        raise ValueError(f"Unsafe leading '-' in {field_name}: {val!r}")
    return val


def _check_path_ancestors_no_symlinks(path: Path, field_name: str) -> None:
    import tempfile

    abs_p = Path(os.path.abspath(str(path)))
    if _is_reparse_or_symlink(abs_p):
        raise ValueError(f"Refusing symlink/junction {field_name}: {path}")
    stop_roots = set()
    for base in (Path.home(), Path(tempfile.gettempdir())):
        stop_roots.add(os.path.normcase(str(base)))
        try:
            stop_roots.add(os.path.normcase(str(base.resolve())))
        except OSError:
            pass
    lad = os.environ.get("LOCALAPPDATA", "")
    if lad:
        stop_roots.add(os.path.normcase(lad))
    cur = abs_p.parent
    for _ in range(16):
        if not cur or cur == cur.parent or os.path.normcase(str(cur)) in stop_roots:
            break
        if _is_reparse_or_symlink(cur):
            raise ValueError(f"Refusing symlink/junction parent of {field_name}: {cur}")
        cur = cur.parent


def _read_safe_json_file(raw_path: str, field_name: str, *, base_dir: Path = None) -> tuple:
    clean = _validate_safe_path_str(raw_path, field_name)
    p = Path(os.path.expanduser(clean))
    if not p.is_absolute() and base_dir is not None and not clean.startswith("~"):
        p = base_dir / p
    _check_path_ancestors_no_symlinks(p, field_name)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(str(p), flags)
    except FileNotFoundError:
        raise ValueError(f"{field_name} not found: {raw_path!r}")
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise ValueError(f"Refusing symlink {field_name}: {raw_path!r}")
        raise ValueError(f"Failed to open {field_name} ({raw_path!r}): {exc}")
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"{field_name} must be a regular file: {raw_path!r}")
        if st.st_size > MAX_TARGETS_BYTES:
            raise ValueError(f"{field_name} exceeds {MAX_TARGETS_BYTES} byte limit")
        chunks = []
        total = 0
        while True:
            chunk = os.read(fd, 8192)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_TARGETS_BYTES:
                raise ValueError(f"{field_name} exceeds {MAX_TARGETS_BYTES} byte limit")
            chunks.append(chunk)
        raw_bytes = b"".join(chunks)
    finally:
        os.close(fd)
    try:
        parsed = json.loads(raw_bytes.decode("utf-8-sig"))
    except Exception as exc:
        raise ValueError(f"Malformed JSON in {field_name} ({raw_path!r}): {exc}")
    if not isinstance(parsed, dict):
        raise ValueError(f"{field_name} must contain a JSON object")
    return parsed, p.resolve().parent


def _parse_port_field(val, field_name: str, *, allow_str: bool = False) -> int:
    if isinstance(val, bool):
        raise ValueError(f"{field_name} must be an integer port 1..65535")
    if isinstance(val, int):
        port = val
    elif allow_str and isinstance(val, str) and val.strip().isdigit():
        port = int(val.strip())
    else:
        raise ValueError(f"{field_name} must be an integer port 1..65535")
    if not (1 <= port <= 65535):
        raise ValueError(f"{field_name} out of range 1..65535: {port}")
    return port


def _parse_target_bool(val, field_name: str) -> bool:
    if not isinstance(val, bool):
        raise ValueError(f"{field_name} must be a boolean")
    return val


def _validate_target_name(name) -> str:
    if not isinstance(name, str) or not TARGET_NAME_RE.match(name) or ".." in name or name == "default":
        raise ValueError(
            f"Invalid target name {name!r} (must match ^[a-zA-Z0-9][a-zA-Z0-9._-]{{0,63}}$ without '..' or reserved 'default')"
        )
    return name


def _build_single_target_entry(
    cli,
    name: str,
    raw_entry,
    *,
    base_dir: Path = None,
    allow_v1_fallback_default=None,
    auto_init_default=None,
) -> dict:
    if not isinstance(raw_entry, dict):
        raise ValueError(f"Target {name!r} must be a JSON object")
    unknown_keys = sorted(set(raw_entry.keys()) - ALLOWED_TARGET_KEYS)
    if unknown_keys:
        raise ValueError(f"Target {name!r} has unknown field(s): {', '.join(unknown_keys)}")

    merged = {}
    if "config" in raw_entry and raw_entry["config"] is not None:
        cfg_obj, _ = _read_safe_json_file(raw_entry["config"], f"target {name!r} config", base_dir=base_dir)
        cfg_unknown = sorted(set(cfg_obj.keys()) - (ALLOWED_TARGET_KEYS - {"config"}))
        if cfg_unknown:
            raise ValueError(f"Target {name!r} config file has unknown field(s): {', '.join(cfg_unknown)}")
        merged.update(cfg_obj)
    for k, v in raw_entry.items():
        if k != "config" and v is not None:
            merged[k] = v

    desc = ""
    if "description" in merged and merged["description"] is not None:
        if not isinstance(merged["description"], str):
            raise ValueError(f"Target {name!r}: description must be a string")
        desc = merged["description"].strip()
        if len(desc) > MAX_TARGET_DESC_LEN:
            raise ValueError(f"Target {name!r}: description exceeds {MAX_TARGET_DESC_LEN} chars")

    is_local = _parse_target_bool(merged["local"], f"target {name!r}.local") if "local" in merged else False
    if "auto_init" in merged:
        auto_init = _parse_target_bool(merged["auto_init"], f"target {name!r}.auto_init")
    elif auto_init_default is not None:
        auto_init = bool(auto_init_default)
    else:
        auto_init = False

    if "allow_v1_fallback" in merged:
        allow_v1 = _parse_target_bool(merged["allow_v1_fallback"], f"target {name!r}.allow_v1_fallback")
    elif allow_v1_fallback_default is not None:
        allow_v1 = bool(allow_v1_fallback_default)
    else:
        allow_v1 = False

    host_raw = merged.get("host", "")
    user_raw = merged.get("user", "")
    if host_raw is None:
        host_raw = ""
    if user_raw is None:
        user_raw = ""
    if not isinstance(host_raw, str):
        raise ValueError(f"Target {name!r}: host must be a string")
    if not isinstance(user_raw, str):
        raise ValueError(f"Target {name!r}: user must be a string")
    host = host_raw.strip()
    user = user_raw.strip()
    if host and (any(ch.isspace() or ord(ch) < 32 for ch in host) or host.startswith("-")):
        raise ValueError(f"Target {name!r}: invalid host {host!r}")
    if user and (any(ch.isspace() or ord(ch) < 32 or ch in "@\\/" for ch in user) or user.startswith("-")):
        raise ValueError(f"Target {name!r}: invalid user {user!r}")
    if user:
        if not host and not is_local:
            raise ValueError(f"Target {name!r}: 'user' requires 'host'")
        if host:
            if "@" in host:
                if host.split("@", 1)[0] != user:
                    raise ValueError(f"Target {name!r}: conflicting 'user' ({user!r}) and 'host' ({host!r})")
            else:
                host = f"{user}@{host}"

    # Resolve identity / identity_file / key aliases
    key_candidates = []
    for key_field in ("key", "identity", "identity_file"):
        if key_field in merged and merged[key_field] is not None:
            kval = _validate_safe_path_str(
                merged[key_field],
                f"target {name!r}.{key_field}",
                allow_empty=True,
                reject_leading_dash=True,
            )
            if kval:
                key_candidates.append(kval)
    if len(set(key_candidates)) > 1:
        raise ValueError(f"Target {name!r}: conflicting key/identity fields")
    key_path = key_candidates[0] if key_candidates else ""

    # Resolve port aliases (SSH: port -> ssh_port; local: port -> gui_port)
    has_port = "port" in merged and merged["port"] is not None
    has_ssh_port = "ssh_port" in merged and merged["ssh_port"] is not None
    has_gui_port = "gui_port" in merged and merged["gui_port"] is not None
    if is_local:
        gui_port_val = _parse_port_field(merged["gui_port"], f"target {name!r}.gui_port") if has_gui_port else None
        port_val = _parse_port_field(merged["port"], f"target {name!r}.port", allow_str=True) if has_port else None
        if gui_port_val is not None and port_val is not None and gui_port_val != port_val:
            raise ValueError(f"Target {name!r}: conflicting 'port' and 'gui_port'")
        gui_port = gui_port_val if gui_port_val is not None else (port_val if port_val is not None else 18799)
        ssh_port = str(_parse_port_field(merged["ssh_port"], f"target {name!r}.ssh_port", allow_str=True)) if has_ssh_port else "22"
        host = host or "localhost"
    else:
        if not host:
            raise ValueError(f"Target {name!r}: SSH target requires 'host' (or set 'local': true)")
        ssh_port_val = _parse_port_field(merged["ssh_port"], f"target {name!r}.ssh_port", allow_str=True) if has_ssh_port else None
        port_val = _parse_port_field(merged["port"], f"target {name!r}.port", allow_str=True) if has_port else None
        if ssh_port_val is not None and port_val is not None and ssh_port_val != port_val:
            raise ValueError(f"Target {name!r}: conflicting 'port' and 'ssh_port'")
        ssh_port = str(ssh_port_val if ssh_port_val is not None else (port_val if port_val is not None else 22))
        gui_port = _parse_port_field(merged["gui_port"], f"target {name!r}.gui_port") if has_gui_port else 18799

    local_dir = (
        _validate_safe_path_str(merged["local_dir"], f"target {name!r}.local_dir", allow_empty=False)
        if "local_dir" in merged and merged["local_dir"] is not None
        else cli.default_local_dir()
    )
    token_file = (
        _validate_safe_path_str(merged["token_file"], f"target {name!r}.token_file", allow_empty=True)
        if "token_file" in merged and merged["token_file"] is not None
        else ""
    )
    remote_dir = merged.get("remote_dir", ".ssh")
    task_name = merged.get("task_name", "WinSshGui")
    exe_name = merged.get("exe_name", "win-ssh-gui.exe")
    token_name = merged.get("token_name", "win-ssh-gui.token")
    for fname, fval in (
        ("remote_dir", remote_dir),
        ("task_name", task_name),
        ("exe_name", exe_name),
        ("token_name", token_name),
    ):
        if not isinstance(fval, str) or not fval.strip():
            raise ValueError(f"Target {name!r}: {fname} must be a non-empty string")
    remote_dir = remote_dir.strip()
    task_name = task_name.strip()
    exe_name = exe_name.strip()
    token_name = token_name.strip()

    explicit_token_cache = (
        _validate_safe_path_str(merged["token_cache"], f"target {name!r}.token_cache", allow_empty=True)
        if "token_cache" in merged and merged["token_cache"] is not None
        else ""
    )
    token_cache = explicit_token_cache or cli.default_token_cache_path(host, ssh_port, gui_port, remote_dir, token_name)

    cp_raw = merged.get("control_persist", "120")
    if isinstance(cp_raw, bool):
        raise ValueError(f"Target {name!r}: control_persist must be a string or integer")
    control_persist = str(cp_raw).strip()
    if not CONTROL_PERSIST_RE.match(control_persist):
        raise ValueError(f"Target {name!r}: invalid control_persist {cp_raw!r}")

    cfg = cli.validate_config({
        "local": is_local,
        "auto_init": auto_init,
        "allow_v1_fallback": allow_v1,
        "local_dir": local_dir,
        "token_file": token_file,
        "host": host,
        "ssh_port": ssh_port,
        "key": key_path,
        "gui_port": gui_port,
        "task_name": task_name,
        "remote_dir": remote_dir,
        "exe_name": exe_name,
        "token_name": token_name,
        "token_cache": token_cache,
        "control_persist": control_persist,
    })
    return {"cfg": cfg, "description": desc}


def _parse_targets_data(
    raw: dict,
    cli,
    *,
    base_dir: Path = None,
    allow_v1_fallback_default=None,
    auto_init_default=None,
) -> dict:
    if not isinstance(raw, dict):
        raise ValueError("Targets config must be a JSON object")
    default_name = raw.get("default")
    if default_name is not None and not isinstance(default_name, str):
        raise ValueError("Targets config 'default' must be a string")

    if (
        "targets" in raw
        and isinstance(raw["targets"], dict)
        and set(raw.keys()) <= {"targets", "default"}
        and all(isinstance(v, dict) for v in raw["targets"].values())
    ):
        raw_map = raw["targets"]
    else:
        raw_map = {k: v for k, v in raw.items() if k != "default"}

    if not raw_map:
        raise ValueError("Targets config must define at least one target")
    if len(raw_map) > MAX_TARGETS:
        raise ValueError(f"Targets config exceeds maximum of {MAX_TARGETS} targets")

    targets = {}
    order = []
    for tname, tentry in raw_map.items():
        safe_name = _validate_target_name(tname)
        targets[safe_name] = _build_single_target_entry(
            cli,
            safe_name,
            tentry,
            base_dir=base_dir,
            allow_v1_fallback_default=allow_v1_fallback_default,
            auto_init_default=auto_init_default,
        )
        order.append(safe_name)

    if default_name is not None:
        if default_name not in targets:
            raise ValueError(f"Targets config default {default_name!r} is not in configured targets: {', '.join(order)}")
        resolved_default = default_name
    else:
        resolved_default = order[0]

    return {
        "enabled": True,
        "default": resolved_default,
        "order": order,
        "targets": targets,
    }


def _load_targets_file(raw_path: str, cli, *, allow_v1_fallback_default=None, auto_init_default=None) -> dict:
    parsed, base_dir = _read_safe_json_file(raw_path, "targets config")
    state = _parse_targets_data(
        parsed,
        cli,
        base_dir=base_dir,
        allow_v1_fallback_default=allow_v1_fallback_default,
        auto_init_default=auto_init_default,
    )
    state["path"] = str(raw_path)
    return state


def close_target_clients() -> None:
    with _TARGET_CLIENTS_LOCK:
        clients = list(_TARGET_CLIENTS.values())
        _TARGET_CLIENTS.clear()
    with _TARGET_LOCKS_GUARD:
        _TARGET_EXEC_LOCKS.clear()
    for client in clients:
        try:
            client.close()
        except Exception:
            pass


atexit.register(close_target_clients)


def get_target_lock(target_name: str = None) -> threading.Lock:
    """Return a per-target execution lock so distinct targets run concurrently while each target serializes."""
    if target_name is None:
        return _DEFAULT_TARGET_LOCK
    with _TARGET_LOCKS_GUARD:
        lock = _TARGET_EXEC_LOCKS.get(target_name)
        if lock is None:
            lock = threading.Lock()
            _TARGET_EXEC_LOCKS[target_name] = lock
        return lock


def _get_target_client(cli, target_name: str):
    with _TARGET_CLIENTS_LOCK:
        client = _TARGET_CLIENTS.get(target_name)
        if client is None:
            client = cli.PersistentClient()
            _TARGET_CLIENTS[target_name] = client
        return client


def _is_targets_enabled() -> bool:
    return bool(_TARGETS_STATE.get("enabled"))


def _resolve_target_for_call(a: dict) -> tuple:
    has_arg = "target" in a and a["target"] is not None
    raw_target = a.get("target")
    if has_arg and not isinstance(raw_target, str):
        raise TypeError("target must be a string")
    if not _is_targets_enabled():
        if has_arg:
            raise _UnknownTargetError(
                f"Unknown target {raw_target!r}: multi-target mode (--targets) is not enabled"
            )
        return None, None
    chosen = raw_target if has_arg else _TARGETS_STATE["default"]
    entry = _TARGETS_STATE["targets"].get(chosen)
    if entry is None:
        avail = ", ".join(_TARGETS_STATE["order"])
        raise _UnknownTargetError(f"Unknown target {chosen!r} (configured: {avail})")
    return chosen, dict(entry["cfg"])


def _list_targets_payload() -> dict:
    default_name = _TARGETS_STATE["default"]
    items = []
    for tname in _TARGETS_STATE["order"]:
        entry = _TARGETS_STATE["targets"][tname]
        cfg = entry["cfg"]
        is_local = bool(cfg.get("local"))
        item = {
            "name": tname,
            "mode": "local" if is_local else "ssh",
            "default": (tname == default_name),
            "gui_port": int(cfg["gui_port"]),
        }
        if not is_local:
            item["host"] = cfg["host"]
            item["ssh_port"] = int(cfg["ssh_port"])
        if entry.get("description"):
            item["description"] = entry["description"]
        items.append(item)
    return {
        "ok": True,
        "action": "targets",
        "default": default_name,
        "targets": items,
        "count": len(items),
    }
