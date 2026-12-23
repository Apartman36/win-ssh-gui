# win-ssh-gui

[![CI](https://github.com/Apartman36/win-ssh-gui/actions/workflows/ci.yml/badge.svg)](https://github.com/Apartman36/win-ssh-gui/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/win-ssh-gui?color=blue)](https://pypi.org/project/win-ssh-gui/)
[![Release](https://img.shields.io/github/v/release/Apartman36/win-ssh-gui)](https://github.com/Apartman36/win-ssh-gui/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE) [![Glama](https://glama.ai/mcp/servers/Apartman36/win-ssh-gui/badges/score.svg)](https://glama.ai/mcp/servers/Apartman36/win-ssh-gui)
[![Indexed on TensorBlock MCP Index](https://mcp-index.tensorblock.co/v1/servers/github-apartman36-win-ssh-gui-fde194cb/badge.svg)](https://www.tensorblock.co/mcp/servers/github-apartman36-win-ssh-gui-fde194cb)
![MCP: 14 tools](https://img.shields.io/badge/MCP-14_tools-blue)

**Control any Windows 10/11 desktop locally with `--local` or remotely over SSH. Single 99.5 KB (<100 KB) C# `.exe` compiled with built-in `csc.exe`, zero dependencies, ~7 MB idle RAM, zero telemetry, no exposed ports.**

![Live Windows 11 demo: win-ssh-gui clicking, typing, dragging, scrolling and annotating Set-of-Marks](https://raw.githubusercontent.com/Apartman36/win-ssh-gui/main/assets/demo-live-v2.gif)

| Project | Footprint | Idle RAM | Transport | Telemetry | Verified E2E |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`win-ssh-gui v2.6.0`** | **99.5 KB** C# `.exe` (0 deps) | **~7 MB** | Local TCP (`0.5-1.5 ms`) + SSH | **None (0 outbound)** | **60/60** state-oracle + 122 unit |
| `Windows-MCP` | 33K LOC Python + 91 packages | ~200-400 MB | Local stdio/HTTP | PostHog on by default | Unit tests |
| `DeskDive` | 14.9 MB Rust binary | Low | Local daemon | None | Local benchmarks |

**2-command local quickstart (Windows / Windows VM, zero SSH):**
```powershell
uvx win-ssh-gui init --local
uvx win-ssh-gui mcp-config --local --client claude
```
*(Or `pip install win-ssh-gui` — zero runtime dependencies.)*

## Why `win-ssh-gui`?

Most Windows "Computer Use" MCP servers pull in heavy Python/Node stacks (15+ packages, fragile wheels, 100-300 MB RAM, telemetry) or break on mixed DPI, non-English keyboards, ARM64, locked desktops, hung apps, and remote SSH Session 0 Isolation.

`win-ssh-gui` works **both** locally on Windows / Windows VMs (`--local`) **and** remotely from Linux/macOS/Windows over SSH / reverse-SSH:

- **Zero dependencies on Windows & Python:** compiles a single auditable C# 5 file (`windows/win-ssh-gui.cs`) into a **99.5 KB (`101,888` bytes, `<100 KB`)** windowless `.exe` using Windows' built-in `.NET Framework 4.x csc.exe /warn:4 /warnaserror` (0 warnings, x64/x86/ARM64). No Node, no .NET SDK, no NuGet, no pip dependencies, no unsigned downloaded binaries, **zero telemetry**.
- **Two persistent keep-alive transports (`v2.5.0`):**
  - **Local / Windows VM (`--local` / `WIN_SSH_GUI_LOCAL=1`):** persistent `TCP_NODELAY` loopback connection to `127.0.0.1:18799` with mandatory **v2 mutual HMAC-SHA256 authentication**: **1.52 ms median `ping`** (1.06 ms min), **4.57 ms `status`**, **15.0 ms active-window screenshots**, `CREATE_NO_WINDOW`, UTF-8 stdio.
  - **Remote over SSH (default):** persistent keep-alive `ssh -W 127.0.0.1:18799` tunnel (**61.7 ms median `ping`**, **167 ms active-window shots**) with OpenSSH `ControlMaster` multiplexing and 32 MB response cap, bypassing Session 0 Isolation over reverse-SSH behind NAT.
- **v2-only mutual HMAC, exactly-once `req_id` dedup & secret hygiene:** binds strictly to `127.0.0.1` (`ExclusiveAddressUse`) with a 192-bit CSPRNG token (owner+SYSTEM NTFS ACL, ancestor symlink/junction refusal). Plaintext v1 tokens are rejected by default (`unauthorized`) in both local and SSH modes unless explicitly opted in (`--allow-v1` / `--allow-v1-fallback`). Every request carries a UUID4 `req_id` for server-side replay deduplication (`deduplicated: true`), `TimeoutError` never retries mutating actions (`read_timeout`), and CLI `type` / `clipboard set` accept `--text-file <path|- >` so secrets stay out of `argv`/`ps`.
- **Native Win32 capture & `CUIAutomation8` perception (`v2.5.0`):**
  - **32bpp `CreateDIBSection` + `StretchBlt(HALFTONE)`** cached surfaces (`+0` GDI / `+0` USER / `+0` thread leaks across a 50-op stress burst) with exact full-frame BGR **`frame_hash`** (detects single-character edits reliably; `--if-changed-from` skips unchanged frames in **18.6 ms**).
  - **Occluded background capture (`PrintWindow`):** `shot --window "<title>"` captures obscured windows without stealing focus (**25.7 ms** behind Windows 11 Calculator; fails cleanly with `window_minimized` if minimized).
  - **Bounded `CUIAutomation8` (`IUIAutomation2`):** 500 ms COM `TransactionTimeout`/`ConnectionTimeout`, popup/menu-aware walking, **`accelerator_key` & `access_key`** hotkey discovery (omitted when empty), `RuntimeId` cycle guard, `IsPassword` value redaction, and in-memory **Set-of-Marks (`--annotate`)** with 0-ms `uia_index` resolution (**44.8 ms** UIA / **40.9 ms** 40-badge SoM on Windows 11 Calculator).
  - **`GetGUIThreadInfo` caret & menu telemetry** (`caret_rect`, `caret_blinking`, `in_menu_mode`) in `status`/`screen`, plus **`EnumDisplayMonitors`** multi-monitor DPI inspection.
- **Event-driven `wait_for`, structured selectors & fast Unicode typing (`v2.6.0`):**
  - `wait_for` uses `SetWinEventHook` (`EVENT_SYSTEM_FOREGROUND`, `EVENT_OBJECT_NAMECHANGE`) for low-CPU event-driven window waits alongside `uia_text` and `frame_change` — now also supported as conditional steps inside `win_gui_batch` (`timeout_ms <= 15000`, 60 s cumulative budget, without blocking `_inputLock`).
  - **Structured window selectors** (`process`, ReDoS-safe 200 ms `title_regex`, `exclude_title`, `hwnd`) on `focus`, occluded `shot`, and `wait_for` (backward-compatible with string `window`/`query`).
  - Batched `SendInput` (`KEYEVENTF_UNICODE`, 64-char chunks) types 200 Cyrillic+Latin chars with 100% accuracy; `--paste` / `paste: true` (including inside `batch` for long quoted paths) preserves multi-format clipboards while marking pasted payloads no-history (`Win+V` / Cloud Clipboard excluded); `clipboard set` verifies writes and returns `clipboard_len` + `verified: true`.
  - Full mouse support: left, right, double, **middle** click, smooth `drag` (`try/finally` release), vertical `scroll`, and horizontal **`delta_x` (`MOUSEEVENTF_HWHEEL`)**.
- **Fail-Closed OS & Global Target Guardrails (`v2.6.0`):** `<0.02 ms` `OpenInputDesktop` lock/UAC detection, **`IsHungAppWindow`** (`target_hung` in **1.9-5.8 ms** with 0 leaked threads), process Integrity Level check (**`target_elevated`**), global **`expect_process` / `expect_pid` / `expect_hwnd`** (`wrong_target`) on `click`, `click_uia`, `drag`, `scroll`, `type`, `key`, and top-level **`win_gui_batch`**, **`ambiguous_match`** refusal on multi-match `focus close`, **`clipboard_private`** refusal on password-manager clipboards, `MonitorFromPoint` dead-gap check (`point_off_screen`), `expected_layout_hash`, `require_active_console`, checked `SendInput` (`input_blocked`), and MCP policy flags (`--read-only`, `--disable-tools`, `--require-active-console`).
- **MCP `2025-11-25` 14-tool server:** negotiates `2025-11-25` newest-first, exposes `InitializeResult.instructions`, MCP tool `title`/`annotations`, actionable error `hint`/`retryable`, and `outputSchema` + `structuredContent` strictly on the 4 non-image tools (`win_gui_ping`, `win_gui_status`, `win_gui_uia`, `win_gui_clipboard`) while omitting `structuredContent` on image/`want_shot` tools for **Codex CLI** compatibility. Works out of the box with **Antigravity CLI (`agy`)**, **Claude Code**, **Codex CLI**, **Cursor**, **OpenClaw**, and **Hermes Agent**.

---

## Architecture

```
Local Windows / VM Agent (--local)         Remote Linux/macOS Agent (SSH mode)
   │  Keep-alive TCP 127.0.0.1:18799          │  Persistent ssh -T -W 127.0.0.1:18799 user@host
   │  (v2 mutual HMAC, ~1.5 ms ping)          ▼
   │                                       OpenSSH on Windows (Session 0)
   └─────────────────────────┬────────────────┘
                             ▼
               127.0.0.1:18799 (v2 HMAC-SHA256 NDJSON + req_id dedup)
                             │
                             ▼
                win-ssh-gui.exe (Interactive Session 1+, RunLevel Limited)
                • 99.5 KB windowless C# .exe (csc.exe /warn:4 /warnaserror)
                • PER_MONITOR_AWARE_V2 + CUIAutomation8 + 32bpp DIB/PrintWindow + SendInput
```

---

## Quick Start A: Local Windows or Windows VM (`--local`, Zero SSH)

Ideal for running **Antigravity CLI (`agy`)**, **Claude Code**, **Codex**, or **Cursor** directly on Windows or inside a sandboxed **Windows VM** without OpenSSH Server.

**Prerequisites:** Windows 10/11 (includes `csc.exe`) + `uv` (`winget install astral-sh.uv`) or Python 3.9+.

### 1. Build & start the local listener (1 command)
```powershell
uvx --from git+https://github.com/Apartman36/win-ssh-gui win-ssh-gui init --local
```
*(Without `uv`: `git clone https://github.com/Apartman36/win-ssh-gui && python win-ssh-gui/cli/win-ssh-gui init --local`)*

This compiles `win-ssh-gui.exe` (99.5 KB) into `%LOCALAPPDATA%\win-ssh-gui\`, creates an owner-only NTFS ACL token, starts the background listener on `127.0.0.1:18799`, registers an optional `AtLogOn` task (pass `--no-task` to skip), and verifies `ping`.

Run a quick self-check or print ready-to-paste client configs:
```powershell
uvx --from git+https://github.com/Apartman36/win-ssh-gui win-ssh-gui doctor --local
uvx --from git+https://github.com/Apartman36/win-ssh-gui win-ssh-gui mcp-config --local --client antigravity
```

### 2. Connect your AI agent (choose your client)

- **Antigravity CLI (`agy`)** - `%USERPROFILE%\.gemini\config\mcp_config.json` (and **Cursor** - `%USERPROFILE%\.cursor\mcp.json`):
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

> **Windows VM Tip:** Running your agent **inside the Windows VM** with `--local` gives ~1.5 ms median ping, zero SSH setup, and clean VM isolation. If your agent runs on a **macOS/Linux host** controlling a Windows VM, use **SSH mode** below over a loopback port-forward (`127.0.0.1:2222 -> guest:22`) for encrypted transport and remote `init`.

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

# Screenshots: primary monitor, Set-of-Marks, active window, occluded PrintWindow, or skip-unchanged
win-ssh-gui shot -o /tmp/screen.jpg --max-width 1280
win-ssh-gui shot -o /tmp/som.jpg --max-width 1280 --annotate
win-ssh-gui shot -o /tmp/bg.jpg --window "Calculator" --max-width 640
win-ssh-gui shot -o /tmp/win.jpg --active-window --if-changed-from 11fb3113a3e5b076

# Click or type by annotated Set-of-Marks index [N] with process guard
win-ssh-gui click --uia-index 5 --expect-process notepad --shot /tmp/after.jpg --max-width 1280
win-ssh-gui click 400 300 --middle
win-ssh-gui scroll 400 300 --delta-x 240
win-ssh-gui type "Hello, world! Café 🚀" --uia-index 3 --clear --press-enter

# Secret-safe typing / clipboard from file or stdin (keeps secrets out of argv/ps)
printf '%s' "$MY_SECRET" | win-ssh-gui type --text-file - --paste
win-ssh-gui clipboard set --text-file ./payload.txt

# Event-driven wait on Windows for window, UIA element, or frame change
win-ssh-gui wait-for --window-title "Save As" --timeout-ms 5000 --shot /tmp/dialog.jpg

# Bounded CUIAutomation8 inspection (500 ms COM timeout + wall-clock budget)
win-ssh-gui uia --max 60 --timeout-ms 2500

# Focus & window management + fail-closed guardrails
win-ssh-gui focus "chrome" --state maximize
win-ssh-gui focus "notepad" --rect 100,100,900,700
win-ssh-gui click 800 290 --expect-layout 35c34c372e63 --require-active-console
win-ssh-gui click-uia "Save" --role Button --expect-process notepad --timeout-ms 2000
win-ssh-gui drag 200 300 600 300 --steps 12

# Multi-step workflow in a single round-trip
win-ssh-gui batch '[{"action":"focus","query":"chrome"},{"action":"key","combo":"Ctrl+l"},{"action":"type","text":"https://github.com/trending","paste":true,"press_enter":true,"wait_ms":2500},{"action":"shot"}]' --shot /tmp/gh.jpg
```

---

## Benchmarks (`v2.5.0` Live Windows 11 `--local` & SSH, `1920x1200 @ 125% DPI`)

![Benchmark: win-ssh-gui v1.5 vs v2.x speedups](https://raw.githubusercontent.com/Apartman36/win-ssh-gui/main/assets/benchmark-v2.gif)

| Operation | `--local` MCP Keep-Alive (`v2.5.0`) | Live SSH MCP Keep-Alive | Notes |
| :--- | :---: | :---: | :--- |
| `ping` p50 (min) | **1.52 ms** (`1.06 ms` min) | **61.7 ms** (8.0x vs one-shot CLI) | `win_exec_ms = 0` |
| `status` p50 (min) | **4.57 ms** (`2.49 ms` min) | **64.2 ms** | Single-pass `EnumWindows` + `GetGUIThreadInfo` |
| `shot` active window / full `1280` | **15.0 ms** / **82.8 ms** | **167.1 ms** (3.4x vs one-shot) | 32bpp DIB + `StretchBlt(HALFTONE)` |
| `shot --window` (`PrintWindow`) | **25.7 ms** (`30.2 KB`) | - | Occluded window behind Calculator, 0 focus steal |
| `shot --if-changed-from` skip | **18.6 ms** (`0 B` image) | - | Exact full-frame BGR hash (1-char sensitive) |
| `uia` (`com_uia8`, Win11 Calculator) | **44.8 ms** (40 nodes) | - | 500 ms COM `TransactionTimeout`, `IsPassword` redacted |
| `shot --annotate` (Win11 Calculator) | **40.9 ms** (40 badges) | - | In-memory Set-of-Marks + live `7+5=12` PASS |
| Hung window rejection (`target_hung`) | **2.6-5.8 ms** (`0` leaked threads) | - | `IsHungAppWindow` fast fail-closed |
| 50-op stress burst resource delta | **`+0` GDI / `+0` USER / `+0` threads** | - | `10x` (SoM + PrintWindow + UIA + clipboard + status) |
| Binary size (`csc.exe /warn:4 /warnaserror`) | **`99,328 B` (`97.0 KB`)** | - | `<100 KB`, 0 warnings, 0 dependencies |

Full `v2.5.0` state-oracle + multi-app benchmarks (**55/55 local + 4/4 live SSH PASS**, resource tables, and historical 10-target baseline): see [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md).

---

## FAQ

**Does it trigger Windows Defender / SmartScreen?**
`win-ssh-gui` never ships unsigned precompiled binaries. `win-ssh-gui init` compiles a single auditable C# file (`windows/win-ssh-gui.cs`) directly on your own Windows host using Microsoft's built-in `csc.exe`, and binds strictly to `127.0.0.1` with a per-install token. (Note: on managed corporate laptops, strict EDR policies may flag invoking `csc.exe` programmatically; `win-ssh-gui` is intended for personal, owner-authorized machines and VMs.)

**Why not a local Python/Node MCP server with 15+ dependencies?**
Heavy Python/Node Windows MCP servers require 100-300 MB RAM, fragile native wheels (often failing on ARM64 or Store Python updates), can freeze Chrome/VS Code on unbounded UIA walks, and some ship outbound telemetry. `win-ssh-gui` stays **99.5 KB (<100 KB)**, **~7 MB idle RAM**, **0 dependencies**, **0 telemetry**, and works both locally (`--local`) and remotely over SSH.

**Is `csc.exe` preinstalled on Windows 10 and Windows 11?**
Yes. `.NET Framework 4.x` (`%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe`) is built into Windows 10, Windows 11, and Windows Server out of the box (verified on every push by our `windows-latest` Windows Server GitHub Actions CI, including live `--local` E2E tests, plus live Windows 11 multi-app state-oracle benchmarks).

---

## Documentation
- [`docs/SPEC.md`](docs/SPEC.md) - full JSON protocol, CLI & 14-tool MCP specification
- [`docs/SECURITY.md`](docs/SECURITY.md) - threat model (Local, VM & SSH), v2-only HMAC, NTFS ACLs, clipboard privacy, and `UIPI`/`UAC` boundaries
- [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md) - v2.5.0 live Windows 11 multi-app state-oracle (`--local` vs SSH), 50-op leak stability & 10-target baseline
- [`llms.txt`](llms.txt) - concise AI-agent quick reference
- [`CONTRIBUTING.md`](CONTRIBUTING.md) - development, testing & PR guidelines

## License
[MIT](LICENSE)

## Articles, Benchmarks & Listings

- **Deep-dive article (DEV.to):** [Why OpenSSH Session 0 Breaks Windows Computer Use](https://dev.to/apartman36/why-openssh-session-0-breaks-windows-computer-use-and-how-i-solved-it-in-a-27-kb-c-exe-1ne1)
- **v2.5.0 architecture & benchmark writeup (DEV.to):** [Inside win-ssh-gui v2.5: 97 KB Native C# Windows Computer Use, Raw CUIAutomation8, and 55 Live E2E Tests](https://dev.to/apartman36/inside-win-ssh-gui-v25-97-kb-native-c-windows-computer-use-raw-cuiautomation8-and-55-live-e2e-26be)
- **Live E2E State-Oracle Benchmark:** [`scripts/bench_e2e.py`](scripts/bench_e2e.py) & [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md) (`55/55` local + `4/4` SSH pass, `GDI +0` leaks)
- **MCP Registries:** [Glama](https://glama.ai/mcp/servers/Apartman36/win-ssh-gui) · [TensorBlock MCP Index](https://www.tensorblock.co/mcp/servers/github-apartman36-win-ssh-gui-fde194cb)
