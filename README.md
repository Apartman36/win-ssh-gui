# win-ssh-gui

[![CI](https://github.com/Apartman36/win-ssh-gui/actions/workflows/ci.yml/badge.svg)](https://github.com/Apartman36/win-ssh-gui/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/Apartman36/win-ssh-gui)](https://github.com/Apartman36/win-ssh-gui/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE) [![Glama](https://glama.ai/mcp/servers/Apartman36/win-ssh-gui/badges/score.svg)](https://glama.ai/mcp/servers/Apartman36/win-ssh-gui)
[![Indexed on TensorBlock MCP Index](https://mcp-index.tensorblock.co/v1/servers/github-apartman36-win-ssh-gui-fde194cb/badge.svg)](https://www.tensorblock.co/mcp/servers/github-apartman36-win-ssh-gui-fde194cb)

![MCP: 13 tools](https://img.shields.io/badge/MCP-13_tools-blue)

**Control any Windows 10/11 desktop locally (`--local`, zero SSH) or remotely over SSH — ~48 KB C# `.exe` compiled with built-in `csc.exe`, zero dependencies, ~8 MB idle RAM, zero telemetry, no exposed ports.**

![Demo: remote mouse drag slider + glowing virtual keyboard with live ticking clock](assets/demo-promo.gif)

## Why `win-ssh-gui`?

Most Windows "Computer Use" MCP servers pull in heavy Python/Node stacks (15+ packages, Python 3.14+ requirements, 100–300 MB RAM, telemetry) or break on mixed DPI, non-English keyboards, ARM64 wheels, locked desktops, and remote SSH Session 0 Isolation.

`win-ssh-gui` works **both** locally on Windows / Windows VMs (`--local`) **and** remotely from Linux/macOS/Windows over SSH / reverse-SSH:

- **Zero dependencies on Windows & Python:** compiles a single auditable C# file (`windows/win-ssh-gui.cs`) into a **~48 KB** windowless `.exe` using Windows' built-in `.NET Framework 4.x csc.exe` (x64, x86, ARM64). No Node, no .NET SDK, no NuGet, no pip dependencies, no unsigned downloaded binaries, **zero telemetry**.
- **Two seamless transports (`v1.5`):**
  - **Local / Windows VM (`--local` / `WIN_SSH_GUI_LOCAL=1`):** direct loopback TCP to `127.0.0.1:18799` — zero OpenSSH setup, ~6–20 ms `ping` (median 12.6 ms), ~38–100 ms active-window screenshots, `CREATE_NO_WINDOW` (no flashing CMD popups), UTF-8 stdio.
  - **Remote over SSH (default):** tunnels newline-delimited JSON directly over `ssh -W 127.0.0.1:18799` with OpenSSH `ControlMaster` multiplexing — bypasses Session 0 Isolation over reverse-SSH behind NAT.
- **No exposed ports:** binds strictly to `127.0.0.1` with a per-install 192-bit random auth token (owner+SYSTEM NTFS ACL, symlink/reparse-point rejection, constant-time check).
- **Hybrid Perception (`UIA + Vision`):** captures full desktop, specific monitor, **foreground window** (`--active-window`, DWM extended bounds), or **custom region** (`--region x,y,w,h`) with `--max-width 1280` downscaling and exact physical scaling metadata (`orig_width`/`scale_x`/`shot_rect`), plus foreground-scoped Windows UI Automation trees with a hard **wall-clock `timeout_ms` budget** (prevents Electron/Chrome UIA deadlocks).
- **Layout-independent Unicode typing & fast paste (`v1.5`):** `SendInput` (`KEYEVENTF_UNICODE`) works on any keyboard layout (EN/RU/ZH/DE/emoji), plus optional `--clear`, `--paste` (instant Unicode clipboard paste with clipboard restore), and `--press-enter`.
- **Window management (`v1.5`):** `focus` preserves maximized state by default and supports `--state focus|maximize|minimize|restore|close` and `--rect x,y,w,h`; `status` reports each window's `rect`.
- **Fail-Closed Security & Policy Controls (`v1.4–v1.5`):** `expected_layout_hash`, `require_active_console`, checked `SendInput` (`input_blocked` on UIPI/UAC), fail-closed `LogonUI` lock check, lazy MCP startup when locked, and server-side MCP flags (`--read-only`, `--disable-tools`, `--require-active-console`).
- **Lean 13-tool MCP server:** zero context-window "Tool Tax" — works out of the box with **Antigravity CLI (`agy`)**, **Claude Code**, **Codex CLI**, **Cursor**, **OpenClaw**, and **Hermes Agent**.

---

## Architecture

```
Local Windows / VM Agent (--local)         Remote Linux/macOS Agent (SSH mode)
   │  Direct TCP 127.0.0.1:18799              │  ssh -T -o ControlMaster=auto -W 127.0.0.1:18799 user@host
   │  (zero SSH, ~5 ms ping)                  ▼
   │                                       OpenSSH on Windows (Session 0)
   └─────────────────────────┬────────────────┘
                             ▼
               127.0.0.1:18799 (192-bit token-authenticated NDJSON)
                             │
                             ▼
                win-ssh-gui.exe (Interactive Session 1+, RunLevel Limited)
                • ~48 KB windowless C# .exe (built-in csc.exe)
                • PER_MONITOR_AWARE_V2 + SendInput + bounded UIA + DWM window crop
```

---

## Quick Start A: Local Windows or Windows VM (`--local`, Zero SSH)

Ideal for running **Antigravity CLI (`agy`)**, **Claude Code**, **Codex**, or **Cursor** directly on Windows or inside a sandboxed **Windows VM** — no OpenSSH Server required.

**Prerequisites:** Windows 10/11 (already includes `csc.exe`) + `uv` (`winget install astral-sh.uv`) or Python 3.9+.

### 1. Build & start the local listener (1 command)
```powershell
uvx --from git+https://github.com/Apartman36/win-ssh-gui win-ssh-gui init --local
```
*(Without `uv`: `git clone https://github.com/Apartman36/win-ssh-gui && python win-ssh-gui/cli/win-ssh-gui init --local`)*

This compiles `win-ssh-gui.exe` (~48 KB) into `%LOCALAPPDATA%\win-ssh-gui\`, creates an owner-only NTFS ACL token, starts the background listener on `127.0.0.1:18799`, registers an optional `AtLogOn` task (pass `--no-task` to skip), and verifies `ping`.

Run a quick self-check or print ready-to-paste client configs:
```powershell
uvx --from git+https://github.com/Apartman36/win-ssh-gui win-ssh-gui doctor --local
uvx --from git+https://github.com/Apartman36/win-ssh-gui win-ssh-gui mcp-config --local --client antigravity
```

### 2. Connect your AI agent (choose your client)

- **Antigravity CLI (`agy`)** — `%USERPROFILE%\.gemini\config\mcp_config.json` (and **Cursor** — `%USERPROFILE%\.cursor\mcp.json`):
```json
{
  "mcpServers": {
    "win-ssh-gui": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/Apartman36/win-ssh-gui", "win-ssh-gui-mcp", "--local"]
    }
  }
}
```
- **Claude Code** (1-line CLI, or add the JSON above to `%USERPROFILE%\.claude.json`):
```powershell
claude mcp add win-ssh-gui -- uvx --from git+https://github.com/Apartman36/win-ssh-gui win-ssh-gui-mcp --local
```
- **OpenAI Codex CLI** (1-line CLI, or `%USERPROFILE%\.codex\config.toml`):
```powershell
codex mcp add win-ssh-gui -- uvx --from git+https://github.com/Apartman36/win-ssh-gui win-ssh-gui-mcp --local
```
*(Without `uvx`, use `"command": "python"` and `"args": ["C:/path/to/win-ssh-gui/mcp/win_ssh_gui_mcp.py", "--local"]`. Optional safety flags: `--read-only`, `--disable-tools win_gui_clipboard`, `--require-active-console`.)*

> **Windows VM Tip:** Running your agent **inside the Windows VM** with `--local` gives ~5 ms latency, zero SSH setup, and clean VM isolation. If your agent runs on a **macOS/Linux host** controlling a Windows VM, use **SSH mode** below over a loopback port-forward (`127.0.0.1:2222 -> guest:22`) for encrypted transport and remote `init`.

---

## Quick Start B: Remote Windows over SSH / Reverse-SSH

### 1. Configure your SSH target
Create `~/.config/win-ssh-gui/config.json` (or pass `--host`, `--ssh-port`, `--key` / `WIN_SSH_GUI_*` env vars):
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

### 3. Connect as an MCP Server (remote SSH mode)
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

---

## CLI Examples (add `--local` for zero-SSH local Windows)

```bash
# Health & diagnostics
win-ssh-gui doctor --local
win-ssh-gui status

# Screenshots: primary monitor, active window (DWM bounds), or explicit region
win-ssh-gui shot -o /tmp/screen.jpg --max-width 1280
win-ssh-gui shot -o /tmp/win.jpg --active-window
win-ssh-gui shot -o /tmp/crop.jpg --region 100,100,800,600

# Bounded UIA inspection (hard wall-clock budget)
win-ssh-gui uia --max 60 --timeout-ms 2500

# Focus & window management + fail-closed guardrails
win-ssh-gui focus "chrome" --state maximize
win-ssh-gui focus "notepad" --rect 100,100,900,700
win-ssh-gui click 800 290 --expect-layout a1b2c3d4e5f6 --require-active-console
win-ssh-gui click-uia "Save" --role Button --timeout-ms 2000
win-ssh-gui drag 200 300 600 300 --steps 12

# Unicode typing or instant clipboard paste (restores previous text clipboard)
win-ssh-gui type "Hello, world! Café 🚀" --clear --press-enter
win-ssh-gui type "Long prompt or Cyrillic/CJK text..." --paste
win-ssh-gui clipboard get

# Multi-step workflow in a single round-trip
win-ssh-gui batch '[{"action":"focus","query":"chrome"},{"action":"key","combo":"Ctrl+l"},{"action":"type","text":"https://github.com/trending","paste":true,"press_enter":true,"wait_ms":2500},{"action":"shot"}]' --shot /tmp/gh.jpg
```

---

## Benchmarks (Real Reverse-SSH Tunnel, `1920×1200 @ 125% DPI`)

| Metric | Ad-hoc PowerShell (`schtasks`) | `win-ssh-gui` (SSH mode) | `win-ssh-gui` (`--local`) |
| :--- | :---: | :---: | :---: |
| `ping` / health check | ~4.1–11 s | **0.31–0.53 s** (`23 ms` on Win) | **6–20 ms** (`4 ms` on Win) |
| `1920×1200` / window shot | ~5.5–12 s (720 KB PNG) | **1.05 s median** (JPEG) | **38–100 ms** (`--active-window`) |
| 4-step `batch` + UIA + shot | ~20–45 s | **2.34 s** (Calculator, 40 UIA nodes) | **<0.5 s** (`250 ms` UIA) |
| Binary size / Idle RAM | — | **~48 KB** (`48,640 B`) / **~8 MB idle** | **~48 KB** (`48,640 B`) / **~8 MB idle** |

Full 10-target benchmark report: see [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md).

---

## FAQ

**Does it trigger Windows Defender / SmartScreen?**
`win-ssh-gui` never ships unsigned precompiled binaries. `win-ssh-gui init` compiles a single auditable C# file (`windows/win-ssh-gui.cs`) directly on your own Windows host using Microsoft's built-in `csc.exe`, and binds strictly to `127.0.0.1` with a per-install token. (Note: on managed corporate laptops, strict EDR policies may flag invoking `csc.exe` programmatically; `win-ssh-gui` is intended for personal, owner-authorized machines and VMs.)

**Why not a local Python/Node MCP server with 15+ dependencies?**
Heavy Python/Node Windows MCP servers require 100–300 MB RAM, Python 3.14+ / fragile wheels (often failing on ARM64 or Store Python updates), can freeze Chrome/VS Code on unbounded UIA walks, and some ship outbound telemetry. `win-ssh-gui` stays **~48 KB**, **~8 MB idle RAM**, **0 dependencies**, **0 telemetry**, and works both locally (`--local`) and remotely over SSH.

**Is `csc.exe` preinstalled on Windows 10 and Windows 11?**
Yes — `.NET Framework 4.x` (`%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe`) is built into Windows 10 and Windows 11 out of the box (verified on every push by our `windows-latest` GitHub Actions CI, including live `--local` E2E tests).

---

## Documentation
- [`docs/SPEC.md`](docs/SPEC.md) — full JSON protocol, CLI & MCP specification
- [`docs/SECURITY.md`](docs/SECURITY.md) — threat model (Local, VM & SSH), NTFS ACLs, `LogonUI`, and Windows `UIPI` / `UAC` boundaries
- [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md) — full 10-target benchmark report

## License
[MIT](LICENSE)
