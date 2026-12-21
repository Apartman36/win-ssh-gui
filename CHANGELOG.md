# Changelog

## 1.0.0 — 2026-12-20
- Initial public release of `win-ssh-gui` (MIT license).
- **Windows agent (`windows/win-ssh-gui.cs`):** 27 KB native C# listener compiled via built-in `csc.exe`, `PER_MONITOR_AWARE_V2`, `SendInput` (mouse, smooth `drag`, scroll, layout-independent Unicode `type` with UTF-16 surrogate pairs, hotkey `key`), Windows UI Automation (`uia`), STA Unicode `clipboard`, multi-monitor / virtual screen `shot` (JPEG/PNG), `batch` execution, constant-time token auth + NTFS ACL, `LogonUI` lock-screen guardrail, and maximized-preserving `focus`.
- **CLI (`cli/win-ssh-gui`):** zero-dependency Python 3 client over `ssh -W` with OpenSSH `ControlMaster` multiplexing, externalized JSON/env/flag configuration, automatic batch timeout calculation, and 1-command `init` remote compiler/installer.
- **MCP adapter (`mcp/win_ssh_gui_mcp.py`):** zero-dependency stdio JSON-RPC 2.0 MCP server exposing 12 tools to Claude Code, Cursor, Antigravity, OpenClaw, and Hermes Agent.
- **Documentation & Benchmarks:** `README.md`, `docs/SPEC.md`, `docs/SECURITY.md`, `docs/BENCHMARKS.md`, and 10-target real-world benchmark suite.
