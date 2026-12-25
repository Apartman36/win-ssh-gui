# win-ssh-gui
<!-- mcp-name: io.github.Apartman36/win-ssh-gui -->

[![CI](https://github.com/Apartman36/win-ssh-gui/actions/workflows/ci.yml/badge.svg)](https://github.com/Apartman36/win-ssh-gui/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/win-ssh-gui?color=blue)](https://pypi.org/project/win-ssh-gui/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/Apartman36/win-ssh-gui/badge)](https://scorecard.dev/viewer/?uri=github.com/Apartman36/win-ssh-gui)

Control one or many Windows 10/11 desktops in parallel (locally or over SSH) from a single MCP server. Single 85.5 KB C# bridge compiled from 6 modular `windows/*.cs` files with built-in Windows .NET 4.x `csc.exe`, zero third-party pip dependencies (requires Python 3.9+), ~24 MB bridge RSS (~55-57 MB with Python MCP), physical mouse kill-switch, and zero telemetry.

![Live Windows 11 demo: win-ssh-gui clicking, typing, dragging, scrolling, and annotating Set-of-Marks](https://raw.githubusercontent.com/Apartman36/win-ssh-gui/main/assets/demo-live-v3.gif)

**1-command local quickstart (Windows / Windows VM, no SSH):**
```powershell
claude mcp add win-ssh-gui -- uvx --from win-ssh-gui win-ssh-gui-mcp --local --auto-init
```
*(Or install with `pip install win-ssh-gui && win-ssh-gui init --local`; requires Python 3.9+, zero third-party pip dependencies.)*

## Head-to-Head Benchmarks

| Metric (Win11 `2560x1440`, p50) | **`win-ssh-gui 4.0.0`** (`core` / `full`) | `Windows-MCP 0.9.1` | `DeskDive 0.4.2` | `computer-control-mcp 0.3.18` |
| :--- | :--- | :--- | :--- | :--- |
| **Disk / Binary / Deps** | **0.67 MB** / **85.5 KB** `.exe` / **0 pip deps** | 159.6 MB (+124.1 MB Py 3.14*) / 82 deps | 14.92 MB Rust `.exe` / **0 deps** | 325.5 MB / 75 deps |
| **Cold start (`tools/list`)** | 94.3 ms (`full`) / 96.2 ms (`core`) | 1,635.4 ms | **28.7 ms** (Rust) | 1,217.6 ms |
| **MCP context tax** | **~1,960 tok** (`core`, 7) / ~3,825 (`full`, 14) | ~7,428 tok (21 tools) | ~3,314 tok (6 tools) | ~3,405 tok (16 tools) |
| **Idle RAM (RSS / Private)** | Bridge 24.5 / 19.6 MB (tree 57.3 / 33.3 MB) | 155.7 / 120.5 MB | **12.5 / 3.6 MB** (`exe`, tree **20.0 / 4.9**) | 168.1 / 605.1 MB |
| **Active RAM (RSS / Private)** | Bridge 76.1 / **45.7 MB** (tree 115.4 / 63.1 MB) | 226.8 / 670.9 MB | **84.6** / 61.9 MB (`exe`, tree **92.2** / **63.1**) | 206.7 / 612.2 MB (OCR: 655.7) |
| **UIA text snapshot** | **29.9 ms** fresh / **1.3 ms** cached (`CUIAutomation8`) | 127.8 ms | N/A (vision-only) | N/A (RapidOCR 3,213 ms) |
| **Screenshot `2560x1440`** | **37.6 ms** (JPEG, **127 KB**); SoM **65.1 ms** | 125.7 ms (PNG, 567 KB); SoM 273.0 ms | 91.1 ms (JPEG, 444 KB) | 327.0 ms (PNG, 303 KB) |
| **Verified click (`5/5`)** | **5.0 ms** (`wait_ms=0`) / 367.5 ms (default) | 570.0 ms | 101.9 ms / 135.7 ms | 107.4 ms |
| **Type 131 chars RU+EN** | **83.2 ms** (**100%** `5/5`, `55/55` RU) | 749.6 ms (100% `5/5`) | 2,243.8 ms (100% `5/5`) | 123.5 ms (FAILED: 0% RU) |
| **Transport** | **Local TCP (`0.59 ms`) + Parallel Multi-Target SSH** | Local stdio/HTTP | Local Rust daemon | Local stdio |
| **External telemetry** | **None (0)** | PostHog ON by default | **None** | **None** |

*`win-ssh-gui 4.0.0` measured on 2026-12-25 (competitor baselines 2026-12-23) on the same Windows 11 Build 26300 desktop (`Ryzen 7 8700F`, `2560x1440`, `ru-RU` keyboard layout, verified by a WinForms TCP oracle). `Windows-MCP 0.9.1` requires Python `>=3.14` (+124.1 MB runtime) and ships a broader 21-tool system suite (PowerShell/FS/Registry). Full methodology: [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md).*

![Head-to-head animated dashboard: win-ssh-gui v4.0.0 vs Windows-MCP 0.9.1](https://raw.githubusercontent.com/Apartman36/win-ssh-gui/main/assets/benchmark-v3.gif)

## Limitations & Trade-offs

- **No admin/UAC windows by design (UIPI):** runs at Medium Integrity (`target_elevated` error on elevated windows like Task Manager, `regedit`, or UAC prompts) so a prompt-injected agent cannot silently elevate privileges.
- **Corporate EDR / Defender:** compiling an unsigned `.exe` on the fly with `csc.exe` in `%LOCALAPPDATA%` that calls `SendInput` and captures screenshots can trigger strict enterprise EDR policies; designed for personal workstations, dev machines, and VMs.
- **Cold start vs Rust:** native Rust tools like `DeskDive` start faster (`28.7 ms` vs `94.3 ms`) and use less idle RAM (`12.5 MB` vs `24.5 MB` bridge / `57.3 MB` tree), while `win-ssh-gui` trades ~66 ms startup for zero Rust toolchain, SSH Session 0 bypass, parallel multi-target MCP, native UIA with caching/diffs, and a smaller MCP schema (`~1.96K` tokens in `--profile core`).
- **Requires unlocked desktop session:** standard Windows desktop automation limitation (`OpenInputDesktop` detects `LogonUI` lock screens cleanly in `<0.02 ms`).

## Architecture & Core Design

```
Local Windows / VM Agent (--local)         Remote Linux/macOS Agent (SSH mode)
   |  Keep-alive TCP 127.0.0.1:18799          |  Persistent ssh -T -W 127.0.0.1:18799 user@host
   |  (v2 mutual HMAC, ~0.6 ms ping)          v
   |                                       OpenSSH on Windows (Session 0)
   +-------------------------+----------------+
                             v
               127.0.0.1:18799 (v2 HMAC-SHA256 NDJSON + req_id dedup)
                             |
                             v
                win-ssh-gui.exe (Interactive Session 1+, RunLevel Limited)
                - 85.5 KB windowless C# .exe (csc.exe /warn:4 /warnaserror, 0 WPF deps)
                - PER_MONITOR_AWARE_V2 + CUIAutomation8 + 32bpp DIB/PrintWindow + SendInput
                - Physical mouse kill-switch (>40 px -> fail-closed user_interrupted)
```

- **Auditable modular C# bridge:** 6 focused C# 5 source files (`windows/*.cs`) compile locally via built-in `.NET Framework 4.x csc.exe` (`/warn:4 /warnaserror /optimize`, x64/x86/ARM64, no WPF, no NuGet, no downloaded binaries) into a single `85.5 KB` `.exe`.
- **Local TCP & Remote SSH transports:** `--local` connects over persistent `TCP_NODELAY` loopback (`0.59 ms` p50 ping); SSH mode tunnels `ssh -W 127.0.0.1:18799` across OpenSSH Session 0 Isolation behind NAT/reverse-SSH.
- **Compact MCP schema, parallel dispatch & profiles:** 14 tools in `15,299` chars (~3.8K tokens), or `--profile core` for 7 essential tools in `7,840` chars (~1.96K tokens). Supports bounded concurrent per-target dispatch (distinct `--targets` run in parallel while each target serializes), `coord_space="shot"` for scaled screenshot coordinates, sticky `active_window` inheritance on `want_shot`, opt-in `win_gui_uia` snapshot caching (`cache_ttl_ms`) and structural diffs (`diff_only`), compact Set-of-Marks JSON (`annotate_max=40`, interactive roles prioritized), and opt-in `--recipes`.
- **Native capture & `CUIAutomation8`:** 32bpp `CreateDIBSection` + `StretchBlt(HALFTONE)` (`+0` GDI/USER/Handle/Thread leaks over 50-op stress burst), `PrintWindow` occluded capture without focus steal, full-frame BGR `frame_hash` (`--if-changed-from`), 500 ms COM timeouts, Chromium/Edge/Electron lazy AXTree warm-up, `IsPassword` redaction, and `GetGUIThreadInfo` caret/menu state.
- **Input, waits & guardrails:** physical mouse kill-switch (`>40 px` aborts `batch`/`drag` with `user_interrupted`), `SetWinEventHook` event-driven `wait_for`, structured selectors (`process`, `title_regex`, `exclude_title`, `hwnd`), adaptive `SendInput` (burst on Win32, paced on WinUI3), clipboard `--paste` without `Win+V`/Cloud history, `IsHungAppWindow` (`target_hung`), `expect_process`/`expect_pid`/`expect_hwnd`, `clipboard_private` refusal, and `--read-only` / `--disable-tools` / `--require-active-console`.
- **Auth & secret hygiene:** binds strictly to `127.0.0.1` (`ExclusiveAddressUse`) with a 192-bit CSPRNG token (owner+SYSTEM NTFS ACL, symlink/junction refusal), v2 mutual HMAC-SHA256 by default, UUID4 `req_id` replay deduplication, and `--text-file <path|->` to keep secrets out of `argv`.

## Quick Start

### Local Windows or Windows VM (`--local`, no SSH)

**Prerequisites:** Windows 10/11 (includes `csc.exe`) and `uv` (`winget install astral-sh.uv`) or Python 3.9+.

With `--auto-init`, the MCP server compiles and launches `win-ssh-gui.exe` into `%LOCALAPPDATA%\win-ssh-gui\` on the first tool call.

- **Claude Code:**
```powershell
claude mcp add win-ssh-gui -- uvx --from win-ssh-gui win-ssh-gui-mcp --local --auto-init
```
- **OpenAI Codex CLI:**
```powershell
codex mcp add win-ssh-gui -- uvx --from win-ssh-gui win-ssh-gui-mcp --local --auto-init
```
- **Antigravity CLI (`%USERPROFILE%\.gemini\config\mcp_config.json`) / Cursor (`%USERPROFILE%\.cursor\mcp.json`):**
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
Add `"--profile", "core"` for the 7-tool ~1.96K token profile, `"--recipes"` for opt-in `win_gui_recipe`, or policy flags (`--read-only`, `--disable-tools win_gui_clipboard`, `--require-active-console`).

Optional manual setup and diagnostics:
```powershell
uvx win-ssh-gui init --local
uvx win-ssh-gui doctor --local
uvx win-ssh-gui mcp-config --local --client antigravity
```

### Remote Windows over SSH / Reverse-SSH

1. Create `~/.config/win-ssh-gui/config.json` (or pass `--host`, `--ssh-port`, `--key` / `WIN_SSH_GUI_*` env vars):
```json
{
  "host": "user@127.0.0.1",
  "ssh_port": "2222",
  "key": "~/.ssh/id_ed25519_windows",
  "gui_port": 18799,
  "task_name": "WinSshGui"
}
```
2. Build and install the listener remotely:
```bash
uvx win-ssh-gui init
```
3. Register the MCP server without `--local`:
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

## Parallel Multi-Target Fleet (`--targets`)

One `win-ssh-gui-mcp` process can drive multiple Windows machines (or VMs) on **completely independent tasks at the same time** (none of the single-host local MCP tools support this):

```text
                                 +--> SSH tunnel --> host-1 (browser automation)
One MCP server (--targets) ------+--> SSH tunnel --> host-2 (Excel / desktop app)
(bounded worker pool,            +--> SSH tunnel --> host-3 (form / wait_for)
 isolated per-target FIFO)
```

- **True cross-host parallelism:** distinct targets run concurrently over a bounded `ThreadPoolExecutor` (`min(8, max(2, len(targets)))`), so a `wait_for` or long `batch` on `host-1` never blocks `host-2` or `host-3`.
- **Strict per-target isolation:** each host keeps its own persistent SSH tunnel, per-target FIFO lock (calls to the same host never race), `coord_space="shot"` cache, sticky `active_window`, and `win_gui_uia` cache/diff baseline.
- **Zero cost when off:** disabled by default (`0` extra schema tokens). Works with parallel tool calls from Claude, Gemini, or Codex, or with multiple subagents targeting different hosts.

Create `targets.json`:
```json
{
  "default": "host-1",
  "host-1": {
    "host": "127.0.0.1",
    "user": "alice",
    "port": 2223,
    "identity": "~/.ssh/id_ed25519_host1",
    "description": "Workstation 1"
  },
  "host-2": {
    "host": "alice@127.0.0.1",
    "ssh_port": 2224,
    "key": "~/.ssh/id_ed25519_host2",
    "description": "Laptop 2"
  },
  "host-3": {
    "host": "alice@10.0.0.35",
    "ssh_port": 22,
    "key": "~/.ssh/id_ed25519_host3",
    "description": "Build VM 3"
  }
}
```
Pass `--targets /path/to/targets.json` (or `WIN_SSH_GUI_TARGETS`). Tools gain an optional `target` enum parameter, `win_gui_targets` lists configured hosts, and unknown targets fail closed with `unknown_target`.

## CLI Examples

Add `--local` for local Windows without SSH:

```bash
# Health & diagnostics
win-ssh-gui doctor --local
win-ssh-gui status

# Screenshots: full, Set-of-Marks, occluded PrintWindow, or skip-unchanged
win-ssh-gui shot -o /tmp/screen.jpg --max-width 1280
win-ssh-gui shot -o /tmp/som.jpg --max-width 1280 --annotate
win-ssh-gui shot -o /tmp/bg.jpg --window "Calculator" --max-width 640
win-ssh-gui shot -o /tmp/win.jpg --active-window --if-changed-from 11fb3113a3e5b076

# Click, scroll, type, and secret-safe stdin/file input
win-ssh-gui click --uia-index 5 --expect-process notepad --shot /tmp/after.jpg --max-width 1280
win-ssh-gui click 400 300 --middle
win-ssh-gui scroll 400 300 --delta-x 240
win-ssh-gui type "Hello, world! Cafe" --uia-index 3 --clear --press-enter
printf '%s' "$MY_SECRET" | win-ssh-gui type --text-file - --paste

# Event-driven waits, UIA inspection, window focus, and batching
win-ssh-gui wait-for --window-title "Save As" --timeout-ms 5000 --shot /tmp/dialog.jpg
win-ssh-gui uia --max 60 --timeout-ms 2500
win-ssh-gui focus "chrome" --state maximize
win-ssh-gui drag 200 300 600 300 --steps 12
win-ssh-gui batch '[{"action":"focus","query":"chrome"},{"action":"key","combo":"Ctrl+l"},{"action":"type","text":"https://github.com/trending","paste":true,"press_enter":true,"wait_ms":2500},{"action":"shot"}]' --shot /tmp/gh.jpg
```

## Local & SSH Latency Breakdown

| Operation | `--local` Keep-Alive | SSH Keep-Alive | Notes |
| :--- | :---: | :---: | :--- |
| `ping` p50 (min) | **0.59 ms** (`0.53 ms`) | **61.7 ms** | `win_exec_ms = 0` |
| `status` p50 (min) | **1.11 ms** (`0.92 ms`) | **64.2 ms** | Single-pass `EnumWindows` + `GetGUIThreadInfo` |
| `shot` active / full `1280` | **9.8 ms** / **37.6 ms** | **167.1 ms** | 32bpp DIB + `StretchBlt(HALFTONE)` (`127 KB` JPEG) |
| `shot --window` (`PrintWindow`) | **17.0 ms** (`27.4 KB`) | - | Occluded capture, 0 focus steal |
| `shot --if-changed-from` skip | **10.1 ms** (`0 B`) | - | Full-frame BGR hash |
| `uia` / `uia` cached / `shot --annotate` | **23.6 ms** / **1.3 ms** / **29.8 ms** | - | 40 nodes/badges (Calc), `cache_ttl_ms` / `diff_only`, `IsPassword` redacted |
| `target_hung` rejection | **2.8 ms** | - | `IsHungAppWindow`, `0` leaked threads |
| 50-op stress resource delta | **`+0` GDI/USER/Handles/Threads** | - | `10x` mixed SoM, PrintWindow, UIA, clipboard |

Reproduce MCP context token tax, cold start, RSS RAM, and schema checks with [`mcp-ctx`](https://github.com/Apartman36/mcp-ctx):
```bash
uvx mcp-ctx compare -- "uvx --from win-ssh-gui win-ssh-gui-mcp --local --profile core" "uvx --from win-ssh-gui win-ssh-gui-mcp --local"
```

![Local VLM Computer Use benchmark on RTX 5060 Ti 16 GB: win-ssh-gui 3.4.0 profile diet and 8-app real-apps canary](https://raw.githubusercontent.com/Apartman36/win-ssh-gui/main/assets/chart-local-vlm.png)

## Community Extensions

`win-ssh-gui` core stays scoped as a minimal OS bridge (`<100 KB` binary, 0 pip deps, `<= 14` MCP tools; see [`CONTRIBUTING.md`](CONTRIBUTING.md)). Higher-level tools layer on top as separate packages or skills:

- **Agent Skill:** [`SKILL.md`](SKILL.md) (Claude Code, Cursor, Codex, OpenClaw, Antigravity)
- **OCR / VLM Grounding:** pair `win_gui_shot` / `win_gui_uia` with local OCR or grounding servers
- **[`win-gui-discover`](https://github.com/fdmvivolet/win-gui-discover)** *(by `@fdmvivolet`)*: standalone app capability map, cached JSON profiles, and parameterized macro compiler for repetitive legacy desktop workflows

## Security & Verification

- **OpenSSF Best Practices:** [![OpenSSF Best Practices](https://www.bestpractices.dev/projects/18632/badge)](https://www.bestpractices.dev/en/projects/18632)
- **OpenSSF Scorecard:** 8.1/10 (12 checks at 10/10) via [Scorecard Viewer](https://scorecard.dev/viewer/?uri=github.com/Apartman36/win-ssh-gui)
- **Release provenance:** keyless Sigstore + SLSA v1.0 attestations on GitHub Releases
- **Continuous fuzzing:** ClusterFuzzLite + Atheris (10/10)
- **Test suite:** 183 unit tests + 63/63 live Windows `--local` E2E state-oracle checks
- **MCP listings:** [Official MCP Registry (`io.github.Apartman36/win-ssh-gui`)](https://registry.modelcontextprotocol.io) | [Glama](https://glama.ai/mcp/servers/Apartman36/win-ssh-gui) | [TensorBlock MCP Index](https://www.tensorblock.co/mcp/servers/github-apartman36-win-ssh-gui-fde194cb)

Full threat model, NTFS ACLs, v2-only HMAC, and UIPI/UAC boundaries: [`docs/SECURITY.md`](docs/SECURITY.md).

## Documentation & Writeups

- [`docs/SPEC.md`](docs/SPEC.md) - JSON protocol, CLI, and 14-tool (`--profile core`: 7) MCP spec
- [`docs/SECURITY.md`](docs/SECURITY.md) - threat model (Local, VM, SSH), v2 HMAC, kill-switch, and UIPI boundaries
- [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md) - head-to-head comparison, state-oracle E2E, and 50-op leak checks
- [`SKILL.md`](SKILL.md) / [`llms.txt`](llms.txt) / [`CONTRIBUTING.md`](CONTRIBUTING.md)
- DEV.to writeups: [Why OpenSSH Session 0 Breaks Windows Computer Use](https://dev.to/apartman36/why-openssh-session-0-breaks-windows-computer-use-and-how-i-solved-it-in-a-27-kb-c-exe-1ne1) | [Inside win-ssh-gui v2.5: Native C# Windows Computer Use, Raw CUIAutomation8, and Live E2E Tests](https://dev.to/apartman36/inside-win-ssh-gui-v25-97-kb-native-c-windows-computer-use-raw-cuiautomation8-and-55-live-e2e-26be)

## License

[MIT](LICENSE)
