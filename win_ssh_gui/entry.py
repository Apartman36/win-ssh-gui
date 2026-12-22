"""Console entry points for `win-ssh-gui` and `win-ssh-gui-mcp` (uvx/pipx)."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import sys
from pathlib import Path


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _resolve_script(rel_repo: str, bundled_name: str) -> Path:
    repo_candidate = _repo_root() / rel_repo
    if repo_candidate.is_file():
        return repo_candidate
    pkg_candidate = Path(__file__).resolve().parent / "data" / bundled_name
    if pkg_candidate.is_file():
        return pkg_candidate
    raise FileNotFoundError(f"Could not locate {rel_repo} or bundled {bundled_name}")


def _load_module(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run_cli() -> None:
    cli_path = _resolve_script("cli/win-ssh-gui", "win-ssh-gui")
    mod = _load_module("win_ssh_gui_cli_mod", cli_path)
    sys.exit(mod.main(sys.argv[1:]))


def run_mcp() -> None:
    cli_path = _resolve_script("cli/win-ssh-gui", "win-ssh-gui")
    os.environ.setdefault("WIN_SSH_GUI_CLI", str(cli_path))
    mcp_path = _resolve_script("mcp/win_ssh_gui_mcp.py", "win_ssh_gui_mcp.py")
    mod = _load_module("win_ssh_gui_mcp_mod", mcp_path)
    mod.main(sys.argv[1:])
