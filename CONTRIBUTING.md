# Contributing to `win-ssh-gui`

Thank you for contributing! `win-ssh-gui` is built around strict core boundaries and engineering invariants:

## Core Scope & Hard Boundaries

`win-ssh-gui` is deliberately a **minimal, auditable Windows OS bridge**, not an all-in-one agent framework:

- **Binary budget (`< 100 KB`, target `~75–85 KB`):** `windows/win-ssh-gui.cs` must stay a single C# 5 file compiled by built-in `.NET Framework 4.x csc.exe /warn:4 /warnaserror /optimize` with **0 warnings** and **0 WPF / NuGet / SDK dependencies** (only `System.Windows.Forms.dll`, `System.Drawing.dll`, `System.Web.Extensions.dll`, plus native Win32/COM P/Invoke).
- **Zero external dependencies (`0 deps`):** Python CLI & MCP code (`cli/win-ssh-gui`, `mcp/win_ssh_gui_mcp.py`) must remain pure Python 3.9+ standard library (`dependencies = []`).
- **Lean MCP tool surface (`<= 14 tools`, `<= 16.5 KB` schema):** Do not add app-specific tools or exceed 14 MCP tools (`--profile core` exposes the 7 main tools). Higher-level recipes, OCR, VLM planners, and app-specific adapters belong in separate community packages or skills (see `Community Extensions` in `README.md`).
- **OS-bridge only & fail-closed security:** Always bind strictly to `127.0.0.1`, enforce v2 mutual HMAC-SHA256 authentication (never silently downgrade to v1 plaintext tokens), keep the listener non-elevated (`RunLevel Limited` / UIPI-compliant), preserve the physical user kill-switch (`user_interrupted`), never add telemetry, and never bypass UAC or lock screens.

## Engineering Invariants

1. **Zero external dependencies & clean builds:** `csc.exe /warn:4 /warnaserror /optimize` produces 0 warnings and `< 88 KB` `.exe`; Python stdlib only.
2. **Exactly-once safety & MCP schema quality:** Never replay timed-out mutating requests, preserve `req_id` deduplication, keep 100% parameter descriptions and bounds across all 14 MCP tools (without `oneOf`/`anyOf`), and never attach `structuredContent` alongside MCP image blocks.
3. **Verifiable tests:** Every change should update `CHANGELOG.md` and pass the full Python unit suite plus Windows CI build and smoke checks.

## Local Development & Testing

```bash
# Run full Python unit test suite (Linux / macOS / Windows)
python3 -m unittest discover -s tests -v

# Syntax & bytecode compilation check
python3 -m py_compile cli/win-ssh-gui mcp/win_ssh_gui_mcp.py win_ssh_gui/entry.py scripts/bench_e2e.py
```

On Windows 10/11, compile and run the isolated state-oracle E2E suite without touching port `18799`:

```powershell
python scripts/bench_e2e.py --mode local --gui-port 18803
```

## Pull Request Checklist

- Keep changes focused and backwards-compatible unless explicitly bumping the minor/major version.
- Bump versions consistently across `pyproject.toml`, `win_ssh_gui/__init__.py`, `cli/win-ssh-gui`, `mcp/win_ssh_gui_mcp.py`, and `windows/win-ssh-gui.cs` for releases.
- Add or update unit tests in `tests/` for new CLI flags, MCP parameters, error codes, or protocol behaviors.
- Document user-facing changes in `CHANGELOG.md` and `docs/SPEC.md`.

## Reporting Bugs & Security Issues

- Use the GitHub Issue templates in `.github/ISSUE_TEMPLATE/` for bug reports and feature requests.
- For security vulnerabilities, see [`.github/SECURITY.md`](.github/SECURITY.md) and [`docs/SECURITY.md`](docs/SECURITY.md).
