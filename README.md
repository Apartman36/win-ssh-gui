# win-ssh-gui
<!-- mcp-name: io.github.Apartman36/win-ssh-gui -->

[![CI](https://github.com/Apartman36/win-ssh-gui/actions/workflows/ci.yml/badge.svg)](https://github.com/Apartman36/win-ssh-gui/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/win-ssh-gui?color=blue)](https://pypi.org/project/win-ssh-gui/)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/Apartman36/win-ssh-gui/badge)](https://scorecard.dev/viewer/?uri=github.com/Apartman36/win-ssh-gui)
[![OpenSSF Best Practices](https://www.bestpractices.dev/projects/18632/badge)](https://www.bestpractices.dev/en/projects/18632)
[![Release](https://img.shields.io/github/v/release/Apartman36/win-ssh-gui)](https://github.com/Apartman36/win-ssh-gui/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE) [![Glama](https://glama.ai/mcp/servers/Apartman36/win-ssh-gui/badges/score.svg)](https://glama.ai/mcp/servers/Apartman36/win-ssh-gui)
[![Indexed on TensorBlock MCP Index](https://mcp-index.tensorblock.co/v1/servers/github-apartman36-win-ssh-gui-fde194cb/badge.svg)](https://www.tensorblock.co/mcp/servers/github-apartman36-win-ssh-gui-fde194cb)
![MCP: 14 tools](https://img.shields.io/badge/MCP-14_tools_(core:_7)-blue)

**Control any Windows 10/11 desktop locally with `--local --auto-init` or remotely over SSH. Single 85.5 KB (<88 KB) C# `.exe` compiled with built-in `csc.exe`, zero dependencies, ~7 MB idle RAM, physical user kill-switch, zero telemetry, no exposed ports.**

![Live Windows 11 demo: win-ssh-gui v3.2.0 clicking, typing, dragging, scrolling and annotating Set-of-Marks](https://raw.githubusercontent.com/Apartman36/win-ssh-gui/main/assets/demo-live-v3.gif)

| Metric (Win11 `2560x1440`, p50) | **`win-ssh-gui 3.1.0`** (`core` / `full`) | `Windows-MCP 0.9.1` | `DeskDive 0.4.2` | `computer-control-mcp 0.3.18` |
| :--- | :--- | :--- | :--- | :--- |
| **Disk / Binary / Deps** | **1.23 MB** / **85.0 KB** `.exe` / **0 deps** | 159.6 MB (+124.1 MB Py 3.14*) / 82 deps | 14.92 MB Rust `.exe` / **0 deps** | 325.5 MB / 75 deps |
| **Cold start (`tools/list`)** | 68.1 ms (`full`) / 70.8 ms (`core`) | 1,635.4 ms (24x slower) | **28.7 ms** (Rust) | 1,217.6 ms (18x slower) |
| **MCP context tax** | **~1,974 tok** (`core`, 7) / ~3,812 (`full`, 14) | ~7,428 tok (21 tools) | ~3,314 tok (6 tools) | ~3,405 tok (16 tools) |
| **Idle RAM (RSS / Private)** | Bridge 24.4 / 19.5 MB (tree 55.0 / 31.3 MB) | 155.7 / 120.5 MB | **12.5 / 3.6 MB** (`exe`, tree **20.0 / 4.9**) | 168.1 / 605.1 MB |
| **Active RAM (RSS / Private)** | Bridge 76.2 / **46.5 MB** (tree 112.7 / **61.1 MB**) | 226.8 / 670.9 MB | **84.6** / 61.9 MB (`exe`, tree **92.2** / 63.1) | 206.7 / 612.2 MB (OCR: 655.7) |
| **UIA text snapshot** | **22.6 ms** (`CUIAutomation8`) | 127.8 ms (5.7x slower) | N/A (vision-only) | N/A (RapidOCR 3,213 ms) |
| **Screenshot `2560x1440`** | **40.7 ms** (JPEG, **129 KB**); SoM **65.6 ms** | 125.7 ms (PNG, 567 KB); SoM 273.0 ms | 91.1 ms (JPEG, 444 KB) | 327.0 ms (PNG, 303 KB) |
| **Verified click (`5/5`)** | **4.2 ms** (`wait_ms=0`) / 362.2 ms (default) | 570.0 ms | 101.9 ms / 135.7 ms | 107.4 ms |
| **Type 131 chars RU+EN** | **36.5 ms** (**100%** `5/5`, `55/55` RU) | 749.6 ms (100% `5/5`) | 2,243.8 ms (100% `5/5`) | 123.5 ms (**FAILED: 0% RU**) |
| **Transport** | **Local TCP (`0.57 ms`) + Remote SSH** | Local stdio/HTTP | Local Rust daemon | Local stdio |
| **External telemetry** | **None (0)** | **PostHog ON by default** | **None** | **None** |

*\*Measured head-to-head on 2026-12-23 on the same Windows 11 Build 26300 desktop (`Ryzen 7 8700F`, `2560x1440`, `ru-RU` keyboard layout, verified by a WinForms TCP oracle). **Honest trade-offs:** `DeskDive 0.4.2` wins cold start (**28.7 ms**) and idle RAM (**12.5 MB** RSS / 3.6 MB Private for `deskdive.exe`) as a cross-platform native Rust binary; `Windows-MCP 0.9.1` requires Python `>=3.14` (+124.1 MB runtime) and ships a broader 21-tool system suite (PowerShell/FS/Registry) with PostHog telemetry on by default. Full methodology and detailed findings: [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md).*

![Head-to-head benchmark: win-ssh-gui 3.1.0 vs Windows-MCP, DeskDive, and computer-control-mcp](https://raw.githubusercontent.com/Apartman36/win-ssh-gui/main/assets/chart-head-to-head.png)

**1-command local quickstart (Windows / Windows VM, zero SSH):**
```powershell
claude mcp add win-ssh-gui -- uvx --from win-ssh-gui win-ssh-gui-mcp --local --auto-init
```
*(Or initialize manually via `uvx win-ssh-gui init --local` / `pip install win-ssh-gui` — zero runtime dependencies.)*

## Why `win-ssh-gui`?

Most Windows "Computer Use" MCP servers pull in heavy Python/Node stacks (15+ packages, fragile wheels, 100-300 MB RAM, telemetry), bloat agent context windows, or break on mixed DPI, non-English keyboards, ARM64, locked desktops, hung apps, and remote SSH Session 0 Isolation.

`win-ssh-gui` works **both** locally on Windows / Windows VMs (`--local`) **and** remotely from Linux/macOS/Windows over SSH / reverse-SSH:

- **Zero dependencies on Windows & Python (`v3.0.0+`):** compiles a single auditable C# 5 file (`windows/win-ssh-gui.cs`) into an **85.5 KB (`87,552` bytes)** windowless `.exe` using Windows' built-in `.NET Framework 4.x csc.exe /warn:4 /warnaserror /optimize` (0 warnings, **zero WPF assemblies**, pure native COM `CUIAutomation8`, x64/x86/ARM64). No Node, no .NET SDK, no NuGet, no pip dependencies, no unsigned downloaded binaries, **zero telemetry**.
- **2.6x-5x lighter MCP context + `--profile core` + `coord_space="shot"` + compact SoM JSON (`v3.4.0`):** full 14-tool schema + `InitializeResult.instructions` fits in **`15,128` chars (~3.8K tokens)** with 100% Glama Quality A parameter descriptions, bounds, enums, and `outputSchema` on the 4 non-image tools (`win_gui_ping`, `win_gui_status`, `win_gui_uia`, `win_gui_clipboard`). Pass **`--profile core`** for the 7 essential tools (`win_gui_status`, `win_gui_shot`, `win_gui_click`, `win_gui_type`, `win_gui_key`, `win_gui_focus`, `win_gui_batch`) in **`7,840` chars (~1.96K tokens)** with compact SoM JSON (`annotate_max=40`, interactive roles prioritized over `Text`, ~65-75% smaller annotated payloads) and slim action responses. Pass **`coord_space="shot"`** on `click`/`drag`/`scroll`/`batch` to auto-map scaled screenshot pixels via the last shot's `shot_rect`/`scale_x`/`scale_y` with zero C# bloat.
- **Physical User Kill-Switch (`v3.0.0`):** tracks expected cursor position across `batch` and `drag` steps; if a human physically moves the mouse **`> 40 px`** mid-operation, the listener immediately aborts fail-closed (releasing mouse buttons in `finally`) with `error_code: "user_interrupted"` (`retryable: false`).
- **1-Command Start (`--auto-init`), Official MCP Registry & `SKILL.md` (`v3.1.0`):** `--local --auto-init` automatically runs `init --local --no-task` once (race-safe locked, silent stdio) on the first unresponsive call, so agents connect with a single MCP entry. Ships [`server.json`](server.json) (`io.github.Apartman36/win-ssh-gui`) for the Official MCP Registry and an official root [`SKILL.md`](SKILL.md) for Claude Code, Cursor, Codex, OpenClaw, and Antigravity.
- **Opt-In Multi-Target Routing (`--targets`, `v3.3.0`):** disabled by default (0 extra tokens in `--profile full` / `--profile core`, 0 C# bytes). Pass `--targets <json-file>` (`WIN_SSH_GUI_TARGETS`) to route one MCP server across multiple local or SSH Windows hosts via an optional `target` enum parameter and a compact `win_gui_targets` tool, with isolated per-target keep-alive `PersistentClient` streams, isolated per-target `coord_space="shot"` caches, fail-closed `unknown_target` errors, and startup path-traversal/symlink/config validation.
- **Opt-In Parameterized Recipes (`--recipes`, `v3.1.0`):** disabled by default (0 extra tokens in `--profile full` / `--profile core`, 0 C# binary bloat). Pass `--recipes` (`WIN_SSH_GUI_RECIPES=1`, optional `--recipes-dir`) to enable a single compact `win_gui_recipe` tool (`list|get|save|delete|run`, `dry_run`, `{param}` substitution, strict regex names + `is_relative_to` containment + symlink/junction refusal, automatic `expect_process` forwarding, and `--read-only`/`--disable-tools` step enforcement via `win_gui_batch`).
- **Two persistent keep-alive transports:**
  - **Local / Windows VM (`--local` / `WIN_SSH_GUI_LOCAL=1`):** persistent `TCP_NODELAY` loopback connection to `127.0.0.1:18799` with mandatory **v2 mutual HMAC-SHA256 authentication**: **0.57 ms median `ping`** (0.49 ms min), **1.11 ms `status`**, **10.6 ms active-window screenshots**, `CREATE_NO_WINDOW`, UTF-8 stdio.
  - **Remote over SSH (default):** persistent keep-alive `ssh -W 127.0.0.1:18799` tunnel (**61.7 ms median `ping`**, **167 ms active-window shots**) with OpenSSH `ControlMaster` multiplexing and 32 MB response cap, bypassing Session 0 Isolation over reverse-SSH behind NAT.
- **v2-only mutual HMAC, exactly-once `req_id` dedup & secret hygiene:** binds strictly to `127.0.0.1` (`ExclusiveAddressUse`) with a 192-bit CSPRNG token (owner+SYSTEM NTFS ACL, ancestor symlink/junction refusal). Plaintext v1 tokens are rejected by default (`unauthorized`) unless explicitly opted in (`--allow-v1` / `--allow-v1-fallback`). Every request carries a UUID4 `req_id` for replay deduplication (`deduplicated: true`), `TimeoutError` never retries mutating actions (`read_timeout`), and CLI `type` / `clipboard set` accept `--text-file <path|->` so secrets stay out of `argv`/`ps`.
- **Native Win32 capture & `CUIAutomation8` perception:**
  - **32bpp `CreateDIBSection` + `StretchBlt(HALFTONE)`** cached surfaces (**`+0` GDI / `+0` USER / `+0` Handles / `+0` Threads** across a 50-op stress burst) with exact full-frame BGR **`frame_hash`** (`--if-changed-from` skips unchanged frames in **10.1 ms**).
  - **Occluded background capture (`PrintWindow`):** `shot --window "<title>"` captures obscured windows without stealing focus (**17.0 ms** behind Windows 11 Calculator; fails cleanly with `window_minimized` if minimized).
  - **Pure native COM `CUIAutomation8` (`IUIAutomation2`):** 500 ms COM `TransactionTimeout`/`ConnectionTimeout`, popup/menu-aware walking, one-shot 150 ms Chromium/Edge/Electron lazy AXTree warm-up (`v3.4.0`), **`accelerator_key` & `access_key`** hotkey discovery, `RuntimeId` cycle guard, `IsPassword` redaction, and in-memory **Set-of-Marks (`--annotate`)** with inset badges + 1px dark/white dual-contrast halo (`v3.3.1`), interactive role prioritization (`v3.4.0`), and 0-ms `uia_index` resolution (**23.6 ms** UIA / **29.8 ms** 40-badge SoM on Windows 11 Calculator).
  - **`GetGUIThreadInfo` caret & menu telemetry** (`caret_rect`, `caret_blinking`, `in_menu_mode`) in `status`/`screen`, plus **`EnumDisplayMonitors`** multi-monitor DPI inspection.
- **Event-driven `wait_for`, structured selectors & fail-closed guardrails:**
  - `wait_for` uses `SetWinEventHook` for low-CPU event-driven window waits (`window_title`, `active_window`, **`window_closed`**) alongside `uia_text` and `frame_change`, standalone or as conditional steps inside `win_gui_batch` (`timeout_ms <= 15000`, 60 s cumulative budget, without holding `_inputLock`).
  - **Structured window selectors** (`process`, ReDoS-safe 200 ms `title_regex`, `exclude_title`, `hwnd`) on `focus`, occluded `shot`, and `wait_for`.
  - Adaptive `SendInput` (`KEYEVENTF_UNICODE`: 64-char bursts on Win32/WinForms/Chrome/cmd, synchronized per-char pacing on WinUI3 `RichEditD2DPT`/XAML/UWP targets in `v3.3.1`) + clipboard `--paste` (preserves multi-format clipboards, no `Win+V`/Cloud history) + verified `clipboard set` (`clipboard_len`, `verified: true`).
  - Full mouse support: left, right, double, **middle** click, smooth `drag` (`try/finally` release + user kill-switch), vertical `scroll`, and horizontal **`delta_x` (`MOUSEEVENTF_HWHEEL`)**.
  - `<0.02 ms` `OpenInputDesktop` lock/UAC detection, **`IsHungAppWindow`** (`target_hung` in **2.8 ms**, `0` leaked threads), process Integrity Level check (**`target_elevated`**), global **`expect_process` / `expect_pid` / `expect_hwnd`** (`wrong_target`), **`ambiguous_match`** refusal on multi-match `focus close`, **`clipboard_private`** refusal on password-manager clipboards, `MonitorFromPoint` dead-gap check (`point_off_screen`), `expected_layout_hash`, `require_active_console`, checked `SendInput` (`input_blocked`), and MCP policy flags (`--read-only`, `--disable-tools`, `--require-active-console`).

---

## Architecture

```
Local Windows / VM Agent (--local)         Remote Linux/macOS Agent (SSH mode)
   │  Keep-alive TCP 127.0.0.1:18799          │  Persistent ssh -T -W 127.0.0.1:18799 user@host
   │  (v2 mutual HMAC, ~0.6 ms ping)          ▼
   │                                       OpenSSH on Windows (Session 0)
   └─────────────────────────┬────────────────┘
                             ▼
               127.0.0.1:18799 (v2 HMAC-SHA256 NDJSON + req_id dedup)
                             │
                             ▼
                win-ssh-gui.exe (Interactive Session 1+, RunLevel Limited)
                • 85.5 KB windowless C# .exe (csc.exe /warn:4 /warnaserror, 0 WPF deps)
                • PER_MONITOR_AWARE_V2 + CUIAutomation8 + 32bpp DIB/PrintWindow + SendInput
                • Physical User Kill-Switch (>40 px -> fail-closed user_interrupted)
```

---

## Quick Start A: Local Windows or Windows VM (`--local`, Zero SSH)

Ideal for running **Antigravity CLI (`agy`)**, **Claude Code**, **Codex**, **Cursor**, or **OpenClaw** directly on Windows or inside a sandboxed **Windows VM** without OpenSSH Server.

**Prerequisites:** Windows 10/11 (includes `csc.exe`) + `uv` (`winget install astral-sh.uv`) or Python 3.9+.

### 1. Connect your AI agent (1 command with `--auto-init`)

With `--auto-init`, the MCP server automatically compiles and launches `win-ssh-gui.exe` (85.5 KB) into `%LOCALAPPDATA%\win-ssh-gui\` on the first tool call - no separate setup step needed.

- **Claude Code** (1-line CLI, or add the JSON below to `%USERPROFILE%\.claude.json`):
```powershell
claude mcp add win-ssh-gui -- uvx --from win-ssh-gui win-ssh-gui-mcp --local --auto-init
```
- **OpenAI Codex CLI** (1-line CLI, or `%USERPROFILE%\.codex\config.toml`):
```powershell
codex mcp add win-ssh-gui -- uvx --from win-ssh-gui win-ssh-gui-mcp --local --auto-init
```
- **Antigravity CLI (`agy`)** - `%USERPROFILE%\.gemini\config\mcp_config.json` (and **Cursor** - `%USERPROFILE%\.cursor\mcp.json`):
```json
{
  "mcpServers": {
    "win-ssh-gui": {
      "command": "uvx",
      "args": ["--from", "win-ssh-gui", "win-ssh-gui-mcp", "--local", "--auto-init"]
    }
  }
}
```
*(Add `"--profile", "core"` for the ultra-lean 7-tool ~2.0K token profile, or `"--recipes"` for the opt-in parameterized `win_gui_recipe` tool. Optional policy flags: `--read-only`, `--disable-tools win_gui_clipboard`, `--require-active-console`.)*

### 2. Optional manual build, AtLogOn task & diagnostics
```powershell
uvx win-ssh-gui init --local
uvx win-ssh-gui doctor --local
uvx win-ssh-gui mcp-config --local --client antigravity
```
*(Without `uv`: `pip install win-ssh-gui && win-ssh-gui init --local`.)*

> **Windows VM Tip:** Running your agent **inside the Windows VM** with `--local --auto-init` gives ~0.6 ms median ping, zero SSH setup, and clean VM isolation. If your agent runs on a **macOS/Linux host** controlling a Windows VM, use **SSH mode** below over a loopback port-forward (`127.0.0.1:2222 -> guest:22`) for encrypted transport and remote `init`.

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
uvx win-ssh-gui init
```

### 3. Connect as an MCP Server (remote SSH mode)
```json
{
  "mcpServers": {
    "win-ssh-gui": {
      "command": "uvx",
      "args": ["--from", "win-ssh-gui", "win-ssh-gui-mcp"]
    }
  }
}
```

### 4. Opt-in Multi-Target Routing (`--targets`, v3.3.0)
Control multiple Windows hosts (SSH and/or local) from a single MCP server with zero schema overhead when disabled. Create `targets.json`:
```json
{
  "default": "rtx",
  "rtx": {
    "host": "127.0.0.1",
    "user": "hustlePC",
    "port": 2223,
    "identity": "~/.ssh/id_ed25519_rtx",
    "description": "Home desktop"
  },
  "laptop": {
    "host": "user@127.0.0.1",
    "ssh_port": 2224,
    "key": "~/.ssh/id_ed25519_laptop"
  }
}
```
Pass `--targets /path/to/targets.json` (or `WIN_SSH_GUI_TARGETS=/path/to/targets.json`) to `win-ssh-gui-mcp`. Each GUI tool gains an optional `target` enum parameter, `win_gui_targets` lists configured targets and default, each target keeps its own persistent keep-alive client and `coord_space="shot"` cache, and unknown targets fail closed with `unknown_target`.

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

# Event-driven wait on Windows for window open, close, UIA element, or frame change
win-ssh-gui wait-for --window-title "Save As" --timeout-ms 5000 --shot /tmp/dialog.jpg
win-ssh-gui wait-for --window-closed "Saving" --timeout-ms 10000

# Bounded CUIAutomation8 inspection (500 ms COM timeout + wall-clock budget)
win-ssh-gui uia --max 60 --timeout-ms 2500

# Focus & window management + fail-closed guardrails
win-ssh-gui focus "chrome" --state maximize
win-ssh-gui focus "notepad" --rect 100,100,900,700
win-ssh-gui click 800 290 --expect-layout 35c34c372e63 --require-active-console
win-ssh-gui click-uia "Save" --role Button --expect-process notepad --timeout-ms 2000
win-ssh-gui drag 200 300 600 300 --steps 12

# Multi-step workflow in a single round-trip (with user kill-switch)
win-ssh-gui batch '[{"action":"focus","query":"chrome"},{"action":"key","combo":"Ctrl+l"},{"action":"type","text":"https://github.com/trending","paste":true,"press_enter":true,"wait_ms":2500},{"action":"shot"}]' --shot /tmp/gh.jpg
```

---

## Benchmarks (`v3.0.0+` Live Windows 11 `--local` & SSH)

![Animated head-to-head benchmark: win-ssh-gui v3.2.0 vs Windows-MCP 0.9.1](https://raw.githubusercontent.com/Apartman36/win-ssh-gui/main/assets/benchmark-v3.gif)

| Operation | `--local` MCP Keep-Alive (`v3.0.0`) | Live SSH MCP Keep-Alive | Notes |
| :--- | :---: | :---: | :--- |
| `ping` p50 (min) | **0.57 ms** (`0.49 ms` min) | **61.7 ms** (8.0x vs one-shot CLI) | `win_exec_ms = 0` |
| `status` p50 (min) | **1.11 ms** (`0.92 ms` min) | **64.2 ms** | Single-pass `EnumWindows` + `GetGUIThreadInfo` |
| `shot` active window / full `1280` | **10.6 ms** / **78.0 ms** | **167.1 ms** (3.4x vs one-shot) | 32bpp DIB + `StretchBlt(HALFTONE)` |
| `shot --window` (`PrintWindow`) | **17.0 ms** (`27.4 KB`) | - | Occluded window behind Calculator, 0 focus steal |
| `shot --if-changed-from` skip | **10.1 ms** (`0 B` image) | - | Exact full-frame BGR hash (1-char sensitive) |
| `uia` (`com_uia8`, Win11 Calculator) | **23.6 ms** (40 nodes) | - | Pure native COM `CUIAutomation8`, `IsPassword` redacted |
| `shot --annotate` (Win11 Calculator) | **29.8 ms** (40 badges) | - | In-memory Set-of-Marks + live `7+5=12` PASS |
| Hung window rejection (`target_hung`) | **2.8 ms** (`0` leaked threads) | - | `IsHungAppWindow` fast fail-closed |
| User kill-switch (`batch` / `drag`) | **PASS** (`user_interrupted`) | - | Aborts `>40 px` mouse shift + releases buttons |
| 50-op stress burst resource delta | **`+0` GDI / `+0` USER / `+0` Handles / `+0` Threads** | - | `10x` (SoM + PrintWindow + UIA + clipboard + status) |
| Binary size (`csc.exe /warn:4 /warnaserror`) | **`87,552 B` (`85.5 KB`)** | - | `<88 KB`, 0 warnings, 0 WPF/external deps |
| MCP context (`tools/list` + instructions) | **`15,128` chars (~3.8K tok)** | **`7,840` chars (`--profile core`)** | **2.6x-5.0x lighter** than v2.6.0 (`39,357` chars) |

Full head-to-head comparison (`win-ssh-gui 3.1.0` vs `Windows-MCP 0.9.1` vs `DeskDive 0.4.2` vs `computer-control-mcp 0.3.18`), state-oracle multi-app benchmarks (**172 unit + 63/63 local E2E PASS**, **OpenSSF Scorecard 8.1/10** with 12 checks at 10/10, keyless **Sigstore + SLSA v1.0** release provenance, and **ClusterFuzzLite + Atheris** fuzzing 10/10): see [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md) and [`docs/SECURITY.md`](docs/SECURITY.md).

Reproduce MCP context token tax, cold start, RSS RAM, and Glama schema hygiene with [`mcp-ctx`](https://github.com/Apartman36/mcp-ctx): `uvx mcp-ctx compare -- "uvx --from win-ssh-gui win-ssh-gui-mcp --local --profile core" "uvx --from win-ssh-gui win-ssh-gui-mcp --local"`.

![Local VLM Computer Use benchmark on RTX 5060 Ti 16 GB: core vs full MCP profile](https://raw.githubusercontent.com/Apartman36/win-ssh-gui/main/assets/chart-local-vlm.png)

---

## Community Extensions

`win-ssh-gui` core stays strictly focused as a minimal Windows OS bridge (`<100 KB` binary, 0 external dependencies, `<= 14` MCP tools — see [`CONTRIBUTING.md`](CONTRIBUTING.md)). Higher-level capabilities work cleanly on top of `win-ssh-gui` as separate community packages, MCP servers, or agent skills:

- **Agent Skills:** Start with [`SKILL.md`](SKILL.md) (compatible with Claude Code, Cursor, Codex, OpenClaw, and Antigravity).
- **OCR / Vision / VLM Grounding:** Pair `win_gui_shot` / `win_gui_uia` with local OCR or grounding models in a separate tool server without inflating the core `.exe`.
- **App-Specific Workflows:** Build reusable `win_gui_batch` recipes (Excel, 1C, CAD/IDEs, legacy ERP) as standalone skills or wrapper libraries.
- **[`win-gui-discover`](https://github.com/fdmvivolet/win-gui-discover)** *(by `@fdmvivolet`)*: Standalone App Capability Map, cached JSON profiles, and parameterized macro compiler built on top of `win-ssh-gui` for repetitive legacy desktop workflows.

---

## FAQ

**Does it trigger Windows Defender / SmartScreen?**
`win-ssh-gui` never ships unsigned precompiled binaries. `win-ssh-gui init` (or `--auto-init`) compiles a single auditable C# file (`windows/win-ssh-gui.cs`) directly on your own Windows host using Microsoft's built-in `csc.exe`, and binds strictly to `127.0.0.1` with a per-install token. (Note: on managed corporate laptops, strict EDR policies may flag invoking `csc.exe` programmatically; `win-ssh-gui` is intended for personal, owner-authorized machines and VMs.)

**Why not a local Python/Node MCP server with 15+ dependencies?**
Heavy Python/Node Windows MCP servers require 100-300 MB RAM, fragile native wheels (often failing on ARM64 or Store Python updates), can freeze Chrome/VS Code on unbounded UIA walks, and some ship outbound telemetry. `win-ssh-gui` stays **85.5 KB (<88 KB)**, **~7 MB idle RAM**, **0 dependencies**, **0 telemetry**, and works both locally (`--local --auto-init`) and remotely over SSH.

**Is `csc.exe` preinstalled on Windows 10 and Windows 11?**
Yes. `.NET Framework 4.x` (`%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe`) is built into Windows 10, Windows 11, and Windows Server out of the box (verified on every push by our `windows-latest` Windows Server GitHub Actions CI, including live `--local` E2E tests, plus live Windows 11 multi-app state-oracle benchmarks).

---

## Documentation
- [`SKILL.md`](SKILL.md) - concise official AI-agent skill (Claude Code, Cursor, Codex, OpenClaw, Antigravity)
- [`docs/SPEC.md`](docs/SPEC.md) - full JSON protocol, CLI & compact 14-tool (`--profile core`: 7) MCP specification
- [`docs/SECURITY.md`](docs/SECURITY.md) - threat model (Local, VM & SSH), v2-only HMAC, physical user kill-switch, NTFS ACLs, and `UIPI`/`UAC` boundaries
- [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md) - head-to-head Windows MCP benchmarks, live state-oracle (`--local` vs SSH), 50-op leak stability & 10-target baseline
- [`llms.txt`](llms.txt) - concise AI-agent quick reference
- [`CONTRIBUTING.md`](CONTRIBUTING.md) - core boundaries (`<100 KB`, 0 deps, `<=14` tools), testing & PR guidelines

## License
[MIT](LICENSE)

## Articles, Benchmarks & Listings

- **Deep-dive article (DEV.to):** [Why OpenSSH Session 0 Breaks Windows Computer Use](https://dev.to/apartman36/why-openssh-session-0-breaks-windows-computer-use-and-how-i-solved-it-in-a-27-kb-c-exe-1ne1)
- **Architecture & benchmark writeup (DEV.to):** [Inside win-ssh-gui v2.5: Native C# Windows Computer Use, Raw CUIAutomation8, and Live E2E Tests](https://dev.to/apartman36/inside-win-ssh-gui-v25-97-kb-native-c-windows-computer-use-raw-cuiautomation8-and-55-live-e2e-26be)
- **Live E2E State-Oracle Benchmark:** [`scripts/bench_e2e.py`](scripts/bench_e2e.py) & [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md) (`63/63` local pass, `GDI/USER/Handles/Threads +0` leaks)
- **MCP Registries:** [Official MCP Registry (`io.github.Apartman36/win-ssh-gui`)](https://registry.modelcontextprotocol.io) · [Glama](https://glama.ai/mcp/servers/Apartman36/win-ssh-gui) · [TensorBlock MCP Index](https://www.tensorblock.co/mcp/servers/github-apartman36-win-ssh-gui-fde194cb)
