# Contributing to `win-ssh-gui`

Thank you for contributing! `win-ssh-gui` is built around four strict engineering invariants:

1. **Zero external dependencies:** `windows/win-ssh-gui.cs` must compile cleanly as a single C# 5 file using Windows' built-in `.NET Framework 4.x csc.exe /warn:4 /optimize` with **0 warnings**, and Python CLI/MCP code (`cli/win-ssh-gui`, `mcp/win_ssh_gui_mcp.py`) must use Python 3.9+ stdlib only (`dependencies = []`).
2. **Fail-closed security & OS respect:** Always bind strictly to `127.0.0.1`, enforce v2 mutual HMAC-SHA256 authentication (never silently downgrade to v1 plaintext tokens), keep the Windows listener non-elevated (`RunLevel Limited` / UIPI-compliant), never add telemetry, and never bypass UAC or lock screens.
3. **Exactly-once safety & MCP schema quality:** Never replay timed-out mutating requests, preserve `req_id` deduplication, keep 100% parameter descriptions and bounds across all 14 MCP tools (without `oneOf`/`anyOf`), and never attach `structuredContent` alongside MCP image blocks.
4. **Verifiable tests:** Every change should update `CHANGELOG.md` and pass the full Python unit suite plus Windows CI build and smoke checks.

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
