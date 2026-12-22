# win-ssh-gui

[![CI](https://github.com/Apartman36/win-ssh-gui/actions/workflows/ci.yml/badge.svg)](https://github.com/Apartman36/win-ssh-gui/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/Apartman36/win-ssh-gui)](https://github.com/Apartman36/win-ssh-gui/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE) [![Glama](https://glama.ai/mcp/servers/Apartman36/win-ssh-gui/badges/score.svg)](https://glama.ai/mcp/servers/Apartman36/win-ssh-gui)
![MCP: 13 tools](https://img.shields.io/badge/MCP-13_tools-blue)

**Control any Windows desktop from a remote Linux, macOS, or Windows AI agent over SSH — ~35 KB C# `.exe` compiled with built-in `csc.exe`, zero dependencies, ~8 MB idle RAM, ~0.3–0.5s latency, no exposed ports.**

![Demo: remote mouse drag slider + glowing virtual keyboard with live ticking clock](assets/demo-promo.gif)

## Why `win-ssh-gui`?

Most Windows "Computer Use" / MCP tools assume the AI agent runs **locally on the same Windows PC** and pull in heavy Python/Node runtimes (100–300 MB RAM). If your agent runs on a **Linux VPS** (OpenClaw, Claude Code, Antigravity, Hermes, custom Python) and talks to a Windows laptop behind NAT over **reverse SSH**, standard SSH commands land in **Session 0 Isolation** and cannot see the desktop or send GUI input.

`win-ssh-gui` solves this cleanly:
- **Zero dependencies on Windows:** compiles a single auditable C# file (`windows/win-ssh-gui.cs`) into a **~35 KB** windowless `.exe` using Windows' built-in `.NET Framework 4.x csc.exe`. No Python, no Node, no .NET SDK, no NuGet.
- **Zero PowerShell per click:** tunnels newline-delimited JSON directly over `ssh -W 127.0.0.1:18799` with OpenSSH `ControlMaster` multiplexing.
- **No exposed ports:** binds strictly to `127.0.0.1` with a per-install 192-bit random auth token.
- **Hybrid Perception (`UIA + Vision`):** extracts Windows UI Automation trees for native apps (40+ controls in <1s) and streams `1920×1200` JPEG/PNG screenshots directly inside the same SSH connection (~1.05s, no `scp`, no temp files).
- **Layout-independent Unicode typing:** uses Win32 `SendInput` (`KEYEVENTF_UNICODE`) — types English, Cyrillic, symbols, and emojis regardless of active Windows keyboard layout.
- **DPI-safe & Batch-native:** `PER_MONITOR_AWARE_V2` 1:1 physical pixel mapping + single-round-trip `batch` workflows with automatic timeout calculation.
- **Fail-Closed Security & Concurrency Hardening (`v1.4`):** `ping`, `status`, and `shot` return `session_id`, `is_active_console`, and a deterministic 12-char monitor/DPI `layout_hash` (plus `active_window_on_current_desktop` in `status`). Pass `--expect-layout <hash>` or `--require-active-console` (CLI or MCP) on any mutating action to fail closed (`stale_layout` / `inactive_session`, non-weakening inside `batch`). All `SendInput` calls verify injected counts (`input_blocked` on UIPI/UAC), `IsLocked()` fails closed, tokens are created with owner-only NTFS ACLs before secrets hit disk, and the listener handles concurrent sockets with a 5 s slowloris read deadline while keeping `ping`/`status`/`shutdown` responsive during long batches.
- **MCP-ready (`v1.4`):** zero-dependency in-process stdio MCP adapter (`mcp/win_ssh_gui_mcp.py`, 13 tools, zero Python subprocess spawn per call) with **native MCP `image` content blocks** preserving full `orig_width`/`orig_height`/`scale_x`/`scale_y`/`shot_rect`/`x`/`y` scaling metadata, `--max-width 1280` downscaling for faster LLM vision, ranked `win_gui_click_uia`, fail-closed guardrails, and 1-command `uvx`/`pipx` install.

---

## Architecture

```
Linux Agent (CLI / MCP)
   │  ssh -T -o ControlMaster=auto -W 127.0.0.1:18799 user@host
   ▼
OpenSSH on Windows (Session 0) ──► 127.0.0.1:18799 (token-authenticated)
                                        │
                                        ▼
                           win-ssh-gui.exe (Interactive Session 1+)
                           • ~35 KB windowless C# .exe (csc.exe)
                           • PER_MONITOR_AWARE_V2 + SendInput + UIA
                           • Auto-started via Task Scheduler (AtLogOn /IT)
```

---

## Benchmarks (Real Reverse-SSH Tunnel, `1920×1200 @ 125% DPI`)

| Metric | Ad-hoc PowerShell (`schtasks`) | `win-ssh-gui` v1.0.0 | Speedup |
| :--- | :---: | :---: | :---: |
| `ping` / health check | ~4.1–11 s | **0.31–0.53 s** (`23–24 ms` on Win) | **~10–30×** |
| `1920×1200` screenshot | ~5.5–12 s (720 KB PNG) | **1.05 s median** (80–368 KB JPEG) | **~5–11×** |
| 4-step `batch` + UIA + shot | ~20–45 s | **2.34 s** (Calculator, 40 UIA nodes) | **~9–19×** |
| Binary size / Idle RAM | — | **~35 KB** (`27 KB` in v1.0) / **8 MB idle** | — |

Full 10-target benchmark (X/Twitter, Internet Archive, GitHub, HN, Wikipedia, Reddit, Stack Overflow, Hugging Face, Windows Calculator, Notepad): see [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md).

---

## Quick Start (60 Seconds)

### 1. Configure your SSH target
Create `~/.config/win-ssh-gui/config.json` (or pass `--host`, `--ssh-port`, `--key` flags / `WIN_SSH_GUI_*` env vars):
```json
{
  "host": "user@127.0.0.1",
  "ssh_port": "2222",
  "key": "~/.ssh/id_ed25519_windows",
  "gui_port": 18799,
  "task_name": "WinSshGui"
}
```

### 2. One-command remote build & install on Windows
```bash
chmod +x cli/win-ssh-gui mcp/win_ssh_gui_mcp.py
./cli/win-ssh-gui init
```
This uploads `windows/win-ssh-gui.cs`, compiles it on Windows with `csc.exe`, registers an interactive `AtLogOn` Scheduled Task, starts the listener, caches the auth token (`chmod 600`), and verifies `ping`.

### 3. Use from CLI
```bash
# Check lock status, monitors, and open windows
./cli/win-ssh-gui status

# Capture 1920x1200 JPEG screenshot (or --max-width 1280 / --png / --monitor 1 / --virtual-screen)
./cli/win-ssh-gui shot -o /tmp/screen.jpg --max-width 1280

# Dump Windows UI Automation tree of active window
./cli/win-ssh-gui uia --max 50

# Focus window (preserves maximized state), click by coordinates OR by UIA element name
./cli/win-ssh-gui focus "chrome"
./cli/win-ssh-gui click 800 290 --shot /tmp/after.jpg
./cli/win-ssh-gui click 800 290 --expect-layout a1b2c3d4e5f6 --require-active-console
./cli/win-ssh-gui click-uia "Save" --role Button --expect-layout a1b2c3d4e5f6
./cli/win-ssh-gui drag 200 300 600 300 --steps 12
./cli/win-ssh-gui type "Hello, world! Café 🚀"
./cli/win-ssh-gui clipboard get

# Run a multi-step workflow in a single SSH round-trip
./cli/win-ssh-gui batch '[{"action":"focus","query":"chrome"},{"action":"key","combo":"Ctrl+l"},{"action":"type","text":"https://github.com/trending"},{"action":"key","combo":"Enter","wait_ms":3000},{"action":"shot"}]' --shot /tmp/gh.jpg
```

### 4. Optional: Connect as an MCP Server (1-line `uvx` or local script)
Add to your MCP config (Claude Code, Cursor, Antigravity, OpenClaw, Hermes):
```json
{
  "mcpServers": {
    "win-ssh-gui": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/Apartman36/win-ssh-gui", "win-ssh-gui-mcp"]
    }
  }
}
```
Or run directly from a local checkout without `uvx`:
```json
{
  "mcpServers": {
    "win-ssh-gui": {
      "command": "python3",
      "args": ["/path/to/win-ssh-gui/mcp/win_ssh_gui_mcp.py"]
    }
  }
}
```

---

## FAQ

**Does it trigger Windows Defender / SmartScreen?**
`win-ssh-gui` does not ship precompiled binaries. `win-ssh-gui init` compiles a single auditable C# file (`windows/win-ssh-gui.cs`) directly on your own Windows host using Microsoft's built-in `csc.exe`, and binds strictly to `127.0.0.1` with a per-install token. (Note: on managed corporate laptops, strict EDR policies may flag invoking `csc.exe` over SSH as a LOLBin heuristic; `win-ssh-gui` is intended for personal, owner-authorized machines.)

**Why not VNC, RDP, or a local Python/Node MCP server?**
VNC/RDP require open ports or VPN layers and don't expose Windows UI Automation trees. Local Python/Node MCP servers eat 100–300 MB RAM and assume your AI agent runs on the same Windows machine. `win-ssh-gui` bridges a **remote Linux agent** over an existing SSH / reverse-SSH tunnel in **~35 KB** and **~8 MB idle RAM**.

**Is `csc.exe` preinstalled on Windows 10 and Windows 11?**
Yes — `.NET Framework 4.x` (`C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe`) is built into Windows 10 and Windows 11 out of the box (verified on every push by our `windows-latest` GitHub Actions CI).

---

## Documentation
- [`docs/SPEC.md`](docs/SPEC.md) — full JSON protocol & CLI specification
- [`docs/SECURITY.md`](docs/SECURITY.md) — threat model, token auth, `LogonUI`, and Windows `UIPI` / `UAC` boundaries
- [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md) — full 10-target benchmark report

## License
[MIT](LICENSE)
