# Changelog

## 2026-12-21
- **CLI (`cli/win-ssh-gui`):** fix `write_private_file` so saving screenshots never `chmod 700`s parent directories (`~`, `/tmp`), use atomic `mkstemp` temp files, switch `csc.exe` discovery to `$env:WINDIR`, scale `type` and `batch` timeouts accurately, guard `fetch_token` / `estimate_batch_timeout`, and tighten `remote_dir` + retry checks.
- **Windows agent (`windows/win-ssh-gui.cs`):** fix `EncoderParameter`, `Process.GetCurrentProcess()`, and `WindowsIdentity.GetCurrent()` disposal; cache `CurrentSessionId` and `JpegCodec`; mark clipboard STA thread as background; harden existing token files' NTFS ACLs; split UIA property vs traversal exception handling; use `CultureInfo.InvariantCulture` in `GetInt`/`GetBool`; deduplicate post-action capture via `AttachPostAction`; validate `batch` steps array and wrap `Json.Serialize`.
- **MCP (`mcp/win_ssh_gui_mcp.py`):** validate JSON-RPC `method`/`params`/`arguments` types, preserve screenshots taken inside `win_gui_batch` with matching `.png`/`.jpg` suffix, and clean up empty 0-byte temp files on failed `win_gui_shot` calls.
- **CI (`.github/workflows/ci.yml`):** use `$env:WINDIR` and `/warn:4` for `csc.exe`.
- **Docs (`README.md`, `docs/BENCHMARKS.md`, `docs/SPEC.md`, `docs/SECURITY.md`):** align benchmark numbers with `benchmarks/results-2026-12-20.json` (27 KB binary, 0.31–0.53s ping, 1.05s median JPEG, 2.34s Calculator batch), clarify managed C# `.exe` (`csc.exe`) terminology, document `sleep` action, 700 ms retry delay, constant-time token auth, NTFS ACLs, 1 MB request cap, and corporate EDR note.

## 1.0.0 — 2026-12-20
- Initial public release of `win-ssh-gui` (MIT license).
- **Windows agent (`windows/win-ssh-gui.cs`):** 27 KB native C# listener compiled via built-in `csc.exe`, `PER_MONITOR_AWARE_V2`, `SendInput` (mouse, smooth `drag`, scroll, layout-independent Unicode `type` with UTF-16 surrogate pairs, hotkey `key`), Windows UI Automation (`uia`), STA Unicode `clipboard`, multi-monitor / virtual screen `shot` (JPEG/PNG), `batch` execution, constant-time token auth + NTFS ACL, `LogonUI` lock-screen guardrail, and maximized-preserving `focus`.
- **CLI (`cli/win-ssh-gui`):** zero-dependency Python 3 client over `ssh -W` with OpenSSH `ControlMaster` multiplexing, externalized JSON/env/flag configuration, automatic batch timeout calculation, and 1-command `init` remote compiler/installer.
- **MCP adapter (`mcp/win_ssh_gui_mcp.py`):** zero-dependency stdio JSON-RPC 2.0 MCP server exposing 12 tools to Claude Code, Cursor, Antigravity, OpenClaw, and Hermes Agent.
- **Documentation & Benchmarks:** `README.md`, `docs/SPEC.md`, `docs/SECURITY.md`, `docs/BENCHMARKS.md`, and 10-target real-world benchmark suite.
