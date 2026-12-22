# win-ssh-gui

[![CI](https://github.com/Apartman36/win-ssh-gui/actions/workflows/ci.yml/badge.svg)](https://github.com/Apartman36/win-ssh-gui/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/Apartman36/win-ssh-gui)](https://github.com/Apartman36/win-ssh-gui/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE) [![Glama](https://glama.ai/mcp/servers/Apartman36/win-ssh-gui/badges/score.svg)](https://glama.ai/mcp/servers/Apartman36/win-ssh-gui)
[![Indexed on TensorBlock MCP Index](https://mcp-index.tensorblock.co/v1/servers/github-apartman36-win-ssh-gui-fde194cb/badge.svg)](https://www.tensorblock.co/mcp/servers/github-apartman36-win-ssh-gui-fde194cb)
![MCP: 14 tools](https://img.shields.io/badge/MCP-14_tools-blue)

**Control any Windows 10/11 desktop locally with `--local` or remotely over SSH. Single 63.5 KB C# `.exe` compiled with built-in `csc.exe`, zero dependencies, ~7 MB idle RAM, zero telemetry, no exposed ports.**

![Live Windows 11 demo: win-ssh-gui v2.0.1 clicking, typing, dragging, scrolling and annotating Set-of-Marks](assets/demo-live-v2.gif)

| Project | Footprint | Idle RAM | Transport | Telemetry | Verified E2E |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`win-ssh-gui v2.0.1`** | **63.5 KB** C# `.exe` (0 deps) | **~7 MB** | Local TCP (`1.1–1.4 ms`) + SSH | **None (0 outbound)** | **41/41** state-oracle + 83 unit |
| `Windows-MCP` | 33K LOC Python + 91 packages | ~200–400 MB | Local stdio/HTTP | PostHog on by default | Unit tests |
| `DeskDive` | 14.9 MB Rust binary | Low | Local daemon | None | Local benchmarks |

**2-command local quickstart (Windows / Windows VM, zero SSH):**
```powershell
uvx --from git+https://github.com/Apartman36/win-ssh-gui win-ssh-gui init --local
uvx --from git+https://github.com/Apartman36/win-ssh-gui win-ssh-gui mcp-config --local --client claude
```

## Why `win-ssh-gui`?

Most Windows "Computer Use" MCP servers pull in heavy Python/Node stacks (15+ packages, Python 3.14+ requirements, 100–300 MB RAM, telemetry) or break on mixed DPI, non-English keyboards, ARM64 wheels, locked desktops, and remote SSH Session 0 Isolation.

`win-ssh-gui` works **both** locally on Windows / Windows VMs (`--local`) **and** remotely from Linux/macOS/Windows over SSH / reverse-SSH:

- **Zero dependencies on Windows & Python:** compiles a single auditable C# file (`windows/win-ssh-gui.cs`) into a **63.5 KB (`<64 KB`)** windowless `.exe` using Windows' built-in `.NET Framework 4.x csc.exe /warn:4` (0 warnings, x64/x86/ARM64). No Node, no .NET SDK, no NuGet, no pip dependencies, no unsigned downloaded binaries, **zero telemetry**.
- **Two persistent keep-alive transports (`v2.0.1`):**
  - **Local / Windows VM (`--local` / `WIN_SSH_GUI_LOCAL=1`):** persistent `TCP_NODELAY` loopback connection to `127.0.0.1:18799` with **v2 mutual HMAC-SHA256 authentication**: **1.14 ms median `ping`** (0.75 ms min), **3.8 ms `status`**, **39.8 ms active-window screenshots**, `CREATE_NO_WINDOW`, UTF-8 stdio.
  - **Remote over SSH (default):** persistent keep-alive `ssh -W 127.0.0.1:18799` tunnel with OpenSSH `ControlMaster` multiplexing and 32 MB response cap, bypassing Session 0 Isolation over reverse-SSH behind NAT.
- **No exposed ports & anti-port-squatting (`v2.0.1`):** binds strictly to `127.0.0.1` (`ExclusiveAddressUse`) with a 192-bit CSPRNG token (owner+SYSTEM NTFS ACL, ancestor symlink/junction rejection) and **mutual HMAC-SHA256 challenge-response** so tokens are never sent to untrusted local listeners.
- **Hybrid Perception (`CacheRequest UIA + Set-of-Marks + frame_hash`):** captures full desktop, monitor, foreground window, or custom region with fast `Bilinear` downscaling, zero-copy Base64, 16×16 luma **`frame_hash`** (`--if-changed-from` skips unchanged frames), optional in-memory high-contrast **Set-of-Marks (`--annotate`)** with 0-ms **`--uia-index`** click/type resolution, and **`.NET CacheRequest`** UIA trees (**34 ms median**) with `RuntimeId` cycle guard and hard outer `timeout_ms`.
- **Blazing batched Unicode typing & multi-format paste (`v2.0.1`):** batched `SendInput` (`KEYEVENTF_UNICODE`, 64-char chunks) types 200 Cyrillic+Latin chars in **27–61 ms** (**50–115× faster** than v1.5's 3.1 s), plus multi-format-safe `--paste` (preserves text/RTF/HTML/images/files with `GetClipboardSequenceNumber()` check), `--clear`, and `--press-enter`.
- **Bounded Windows-side `wait_for` (`v2.0.1`):** polls `window_title`, `active_window`, `uia_text`, or `frame_change` directly inside C# without holding `_inputLock` (**7.5 ms** immediate match), cutting polling round-trips.
- **Fail-Closed Security & Policy Controls:** `<0.02 ms` `OpenInputDesktop` lock & UAC secure-desktop detection, `MonitorFromPoint` dead-gap check (`point_off_screen`), `GW_ENABLEDPOPUP` modal dialog warnings, `expected_layout_hash`, `require_active_console` (including `clipboard`), checked `SendInput` (`input_blocked`), and MCP flags (`--read-only`, `--disable-tools`, `--require-active-console`).
- **Lean 14-tool MCP server with fused `want_shot` & MCP `annotations`:** cuts agent turns in half via optional post-action screenshots on mutating tools. Works out of the box with **Antigravity CLI (`agy`)**, **Claude Code**, **Codex CLI** (no `structuredContent` image bug), **Cursor**, **OpenClaw**, and **Hermes Agent**.

---

## Architecture

```
Local Windows / VM Agent (--local)         Remote Linux/macOS Agent (SSH mode)
   │  Direct TCP 127.0.0.1:18799              │  ssh -T -o ControlMaster=auto -W 127.0.0.1:18799 user@host
   │  (zero SSH, ~1.4 ms ping)                  ▼
   │                                       OpenSSH on Windows (Session 0)
   └─────────────────────────┬────────────────┘
                             ▼
               127.0.0.1:18799 (192-bit token-authenticated NDJSON)
                             │
                             ▼
                win-ssh-gui.exe (Interactive Session 1+, RunLevel Limited)
                • 63.5 KB windowless C# .exe (built-in csc.exe /warn:4)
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

This compiles `win-ssh-gui.exe` (63.5 KB) into `%LOCALAPPDATA%\win-ssh-gui\`, creates an owner-only NTFS ACL token, starts the background listener on `127.0.0.1:18799`, registers an optional `AtLogOn` task (pass `--no-task` to skip), and verifies `ping`.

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

> **Windows VM Tip:** Running your agent **inside the Windows VM** with `--local` gives ~1.4 ms median ping, zero SSH setup, and clean VM isolation. If your agent runs on a **macOS/Linux host** controlling a Windows VM, use **SSH mode** below over a loopback port-forward (`127.0.0.1:2222 -> guest:22`) for encrypted transport and remote `init`.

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

# Screenshots: primary monitor, Set-of-Marks annotated, active window, or skip-unchanged
win-ssh-gui shot -o /tmp/screen.jpg --max-width 1280
win-ssh-gui shot -o /tmp/som.jpg --max-width 1280 --annotate
win-ssh-gui shot -o /tmp/win.jpg --active-window --if-changed-from a376c709fb04735a

# Click or type directly by annotated Set-of-Marks index [N]
win-ssh-gui click --uia-index 5 --shot /tmp/after.jpg --max-width 1280
win-ssh-gui type "Hello, world! Café 🚀" --uia-index 3 --clear --press-enter

# Wait on Windows for window, UIA element, or frame change (bounded timeout)
win-ssh-gui wait-for --window-title "Save As" --timeout-ms 5000 --shot /tmp/dialog.jpg

# Bounded UIA inspection (hard wall-clock budget)
win-ssh-gui uia --max 60 --timeout-ms 2500

# Focus & window management + fail-closed guardrails
win-ssh-gui focus "chrome" --state maximize
win-ssh-gui focus "notepad" --rect 100,100,900,700
win-ssh-gui click 800 290 --expect-layout a1b2c3d4e5f6 --require-active-console
win-ssh-gui click-uia "Save" --role Button --timeout-ms 2000
win-ssh-gui drag 200 300 600 300 --steps 12

# Unicode typing or instant clipboard paste (preserves previous multi-format clipboard)
win-ssh-gui type "Hello, world! Café 🚀" --clear --press-enter
win-ssh-gui type "Long prompt or Cyrillic/CJK text..." --paste
win-ssh-gui clipboard get

# Multi-step workflow in a single round-trip
win-ssh-gui batch '[{"action":"focus","query":"chrome"},{"action":"key","combo":"Ctrl+l"},{"action":"type","text":"https://github.com/trending","paste":true,"press_enter":true,"wait_ms":2500},{"action":"shot"}]' --shot /tmp/gh.jpg
```

---

## Benchmarks (`v2.0.1` Live Windows 11 `--local`, `1920×1200 @ 125% DPI`)

![Benchmark: win-ssh-gui v1.5 vs v2.0 (11-115x faster)](assets/benchmark-v2.gif)

| Metric | `v1.5.0` (`--local`) | `v2.0.1` (`--local` keep-alive) | Speedup |
| :--- | :---: | :---: | :---: |
| `ping` median (min) | 12.6 ms | **1.14 ms** (`0.75 ms` min) | **11×** |
| `status` (single-pass `EnumWindows`) | ~40–120 ms | **3.80 ms** (`2.68 ms` min) | **10–30×** |
| `shot` `1280×800` JPEG / active window | ~60–100 ms | **54.0 ms** / **39.8 ms** | **1.5–2×** |
| `shot --annotate` (Set-of-Marks warm) | — | **108.3 ms** (`12` badges) | new |
| `shot --if-changed-from` (skip encode) | — | **33–44 ms** (`0` image bytes) | new |
| `uia` (`CacheRequest` batching) | ~150–250 ms | **34.1 ms** | **5–7×** |
| `type` 200 Unicode chars (batched) | ~3,125 ms | **27–61 ms** (`100%` exact) | **50–115×** |
| `wait-for` (immediate match) | — | **7.5 ms** | new |
| Binary size (`csc.exe /warn:4`) | `48,640 B` | **`65,024 B` (`63.5 KB`)** | `<64 KB` |

Full v2.0.1 state-oracle benchmarks (`--local` vs persistent SSH, 41/41 + 4/4 PASS, GDI +0 leak check, and historical 10-target baseline): see [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md).

---

## FAQ

**Does it trigger Windows Defender / SmartScreen?**
`win-ssh-gui` never ships unsigned precompiled binaries. `win-ssh-gui init` compiles a single auditable C# file (`windows/win-ssh-gui.cs`) directly on your own Windows host using Microsoft's built-in `csc.exe`, and binds strictly to `127.0.0.1` with a per-install token. (Note: on managed corporate laptops, strict EDR policies may flag invoking `csc.exe` programmatically; `win-ssh-gui` is intended for personal, owner-authorized machines and VMs.)

**Why not a local Python/Node MCP server with 15+ dependencies?**
Heavy Python/Node Windows MCP servers require 100–300 MB RAM, Python 3.14+ / fragile wheels (often failing on ARM64 or Store Python updates), can freeze Chrome/VS Code on unbounded UIA walks, and some ship outbound telemetry. `win-ssh-gui` stays **63.5 KB**, **~7 MB idle RAM**, **0 dependencies**, **0 telemetry**, and works both locally (`--local`) and remotely over SSH.

**Is `csc.exe` preinstalled on Windows 10 and Windows 11?**
Yes — `.NET Framework 4.x` (`%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe`) is built into Windows 10 and Windows 11 out of the box (verified on every push by our `windows-latest` GitHub Actions CI, including live `--local` E2E tests).

---

## Documentation
- [`docs/SPEC.md`](docs/SPEC.md) — full JSON protocol, CLI & MCP specification
- [`docs/SECURITY.md`](docs/SECURITY.md) — threat model (Local, VM & SSH), NTFS ACLs, `LogonUI`, and Windows `UIPI` / `UAC` boundaries
- [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md) — v2.0.1 state-oracle (`--local` vs SSH), leak stability & 10-target benchmark report

## License
[MIT](LICENSE)

## Articles, Benchmarks & Listings

- **Deep-dive article (DEV.to):** [Why OpenSSH Session 0 Breaks Windows Computer Use](https://dev.to/apartman36/why-openssh-session-0-breaks-windows-computer-use-and-how-i-solved-it-in-a-27-kb-c-exe-1ne1)
- **Live E2E State-Oracle Benchmark:** [`scripts/bench_e2e.py`](scripts/bench_e2e.py) & [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md) (`41/41` local + `4/4` SSH pass, `GDI +0` leaks)
- **MCP Registries:** [Glama (`A/B/B`)](https://glama.ai/mcp/servers/Apartman36/win-ssh-gui) · [TensorBlock MCP Index](https://www.tensorblock.co/mcp/servers/github-apartman36-win-ssh-gui-fde194cb)
