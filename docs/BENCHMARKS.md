# Benchmarks (`win-ssh-gui` v4.0.0)

All measurements were recorded live on **Windows 11 Build 26300** (local `--local` on desktop Windows 11, plus reverse-SSH `Linux VPS -> Windows 11 behind NAT`). GitHub Actions CI (`windows-latest`) runs on Windows Server for automated build (`<88 KB`, 0 warnings) + `--local` smoke checks on every push.

- Reusable state-oracle & multi-app E2E suite (v3.0.0+, all 14 MCP tools + `--profile core` + physical user kill-switch + Win11 Calculator + hung-window + occluded `PrintWindow` + security + 50-op leak burst): [`scripts/bench_e2e.py`](../scripts/bench_e2e.py)
- Historical v1.0.0 10-target real-world suite: [`benchmarks/results-2026-12-20.json`](../benchmarks/results-2026-12-20.json) · [`benchmarks/run_10_services.py`](../benchmarks/run_10_services.py)

---

## 1. Head-to-Head Benchmark: `win-ssh-gui v4.0.0` vs Windows Computer-Use MCP Servers

Reproducible apples-to-apples benchmark on a single Windows 11 desktop machine in the active interactive console session (`win-ssh-gui v4.0.0` measured fresh on **2026-12-25**; competitor baselines preserved from **2026-12-23** on the exact same machine).

### 1.1 Test Hardware & Methodology

- **OS:** Windows 11 Pro `10.0.26300` (Build 26300)
- **CPU / RAM / GPU:** AMD Ryzen 7 8700F (8-Core) / 32 GB RAM / NVIDIA GeForce RTX 5060 Ti 16 GB
- **Display:** Single primary monitor `2560x1440` @ `96 DPI` (`100%` scale, 1:1 physical/logical pixels)
- **Session:** Active interactive Windows console (`Session 7` for `v4.0.0`, `Session 3` for competitor baselines), executed windowlessly via Windows Task Scheduler (`LogonType Interactive`, `pythonw.exe`) so no console window obstructed focus, DXGI/GDI capture, UIA, or `SendInput`
- **Keyboard layout:** `ru-RU` (`HKL 0x0419`), reflecting a real bilingual Windows 11 desktop
- **Target app (Oracle):** Custom `PER_MONITOR_AWARE_V2` C# WinForms window (`WSG H2H Bench Oracle`, `820x560` at `(200,150)`, ~18 Win32/UIA controls) exposing a local TCP verifier (`127.0.0.1:18819`) to confirm exact click counts (`5/5`) and exact character-for-character Unicode text delivery
- **Typing payload (131 chars, 55 Cyrillic + Latin + digits + symbols):**
  `Привет, мир! Тест ввода кириллицы и Latin text 12345: ёжик, съешь ещё этих мягких булок, email@test.com, path C:\tmp\bench_01 [ok]!`
- **Protocol fairness:**
  - All 4 contenders installed fresh from official PyPI / GitHub Releases into isolated directories under `C:\tmp` (deleted after the run).
  - **Cold start:** 3 fresh process spawns (`spawn -> initialize -> notifications/initialized -> tools/list`), reporting median (`p50`).
  - **Context tax:** compact JSON serialization of `tools/list` (`separators=(",",":")`) + `initialize.result.instructions`, tokens estimated as `round(chars / 4)`.
  - **Memory:** Win32 `GetProcessMemoryInfo` (`PROCESS_MEMORY_COUNTERS_EX`: `WorkingSetSize` RSS and `PrivateUsage` commit) summed across the entire spawned process tree. For `win-ssh-gui`, both the native C# bridge alone and the combined C# bridge + Python MCP total are reported.
  - **Live latency:** 5 runs per operation, reporting median (`p50`).
  - **Competitor-specific fairness adjustments:**
    - Slept **12 s** with zero input before `Windows-MCP` so its default `--control-idle-timeout=10.0s` did not distort steady-state clicks (runs 2-5 ran at steady 560-574 ms; run 1 still saw the 10.9 s idle gate, so `p50` reflects true steady speed).
    - Ran `DeskDive` with `--headless` (hides HUD overlay) and issued an untimed `desktop_observe` before each `desktop_act` so its fresh-observation gate succeeded `5/5` (consecutive `desktop_act` calls without re-observing return `nack: Stale observation`).

### 1.2 Contenders Tested

| Contender | Version | Source | GitHub Stars (2026-12-23) | Runtime / Stack |
| --- | --- | --- | ---: | --- |
| **`win-ssh-gui` (`--profile core`)** | `4.0.0` | PyPI `win-ssh-gui==4.0.0` | - | Python 3.12 (0 pip deps) + `85.5 KB` modular 6-file C# `csc.exe` bridge |
| **`win-ssh-gui` (`--profile full`)** | `4.0.0` | PyPI `win-ssh-gui==4.0.0` | - | Python 3.12 (0 pip deps) + `85.5 KB` modular 6-file C# `csc.exe` bridge |
| **`CursorTouch/Windows-MCP`** | `0.9.1` | PyPI `windows-mcp==0.9.1` | 13,176 | Python 3.14 (`>=3.14`), FastMCP, `comtypes`, `dxcam`, Pillow, PostHog |
| **`lymvista/DeskDive`** | `0.4.2` | GitHub Release (`x86_64-pc-windows-msvc.zip`) | 5,784 | Native Rust binary (`deskdive.exe`, vision-only MCP) |
| **`AB498/computer-control-mcp`** | `0.3.18` | PyPI `computer-control-mcp==0.3.18` | 179 | Python 3.12, OpenCV, ONNX Runtime, RapidOCR, PyAutoGUI |

### 1.3 Summary Comparison Table

| Metric | `win-ssh-gui v4.0.0` (`core` / `full`) | `Windows-MCP 0.9.1` | `DeskDive v0.4.2` | `computer-control-mcp 0.3.18` |
| --- | --- | --- | --- | --- |
| **Disk footprint (venv / release dir)** | **0.67 MB** (`0.47 MB` site-pkg) | 159.57 MB (+124.1 MB Py 3.14*) | 14.92 MB | 325.50 MB |
| **Native Windows binary size** | **85.5 KB** (`87,552 B`, 6 C# files) | None (Python + wheels) | 14.87 MB (`15.6 MB`) | None (Python + wheels) |
| **Installed pip packages (3rd-party deps)** | **1 (0 pip deps)** | 83 (82 deps) | **0** (standalone Rust) | 76 (75 deps) |
| **Python version requirement** | `>=3.9` | **`>=3.14`** | None | `>=3.10` |
| **Cold start to `tools/list` (p50, 3x)** | **94.3 ms** (`full`) / **96.2 ms** (`core`)† | 1,635.4 ms (17.4x slower) | **28.7 ms** (Rust) | 1,217.6 ms (12.9x slower) |
| **MCP tools exposed** | **7** (`core`) / 14 (`full`) | 21 | 6 | 16 |
| **MCP context tax (`tools` + `instructions`)** | **7,840 c / ~1,960 tok** (`core`)<br>15,299 c / ~3,825 tok (`full`) | 29,710 c / **~7,428 tok** (3.8x `core`) | 13,257 c / ~3,314 tok | 13,621 c / ~3,405 tok |
| **Idle RAM: RSS / Private (MB)** | Bridge: **24.5 / 19.6**<br>Combined tree: **57.3 / 33.3**‡ | 155.7 / 120.5 | **20.0 / 4.9** (`exe`: 12.5 / 3.6) | 168.1 / 605.1 |
| **Active RAM after 5x shots: RSS / Private (MB)** | Bridge: **76.1 / 45.7**<br>Combined tree: 115.4 / 63.1 | 226.8 / **670.9** | **92.2 / 63.1** (`exe`: 84.6 / 61.9) | 206.7 / 612.2 (OCR peak: 655.7 RSS) |
| **UIA / state snapshot, text-only (p50)** | **29.9 ms** fresh / **1.3 ms** cached (`win_gui_uia`)<br>1.36 ms (`win_gui_status`) | 127.8 ms (`Snapshot`, 4.3x slower) | N/A (vision-only; `session_status` 0.13 ms) | N/A (no UIA; `list_windows` 3.5 ms; RapidOCR **3,213 ms**) |
| **Screenshot 2560x1440 (p50 + payload)** | **37.6 ms** (JPEG, **127 KB**)<br>65.1 ms (`annotate=true` SoM) | 125.7 ms (PNG, 567 KB)<br>273.0 ms (`Snapshot` vision+SoM) | 91.1 ms (JPEG, 444 KB) | 327.0 ms (PNG, 303 KB) |
| **Real click on Oracle button (p50, verified)** | **5.0 ms** (`wait_ms=0`, `5/5`)<br>367.5 ms (default `wait_ms=200`, `5/5`) | 570.0 ms (`5/5`) | 101.9 ms (`client_managed`, `5/5`)<br>135.7 ms (default, `5/5`) | 107.4 ms (`5/5`) |
| **Type 131 chars RU+EN (p50)** | **83.2 ms** (`SendInput`, `wait_ms=0`)<br>166.5 ms (`paste=true`)<br>245.3 ms (default `wait_ms=150`) | 749.6 ms (9.0x slower) | 2,243.8 ms (27.0x slower) | 123.5 ms |
| **Typing accuracy (RU + EN, verified)** | **100.0% (`5/5` exact, `55/55` RU)** | **100.0% (`5/5` exact, `55/55` RU)** | **100.0% (`5/5` exact, `55/55` RU)** | **FAILED: 0/5 exact, `0/55` (0%) RU, 44.0% sim** |
| **External telemetry** | **None (0)** | **PostHog ON by default (opt-out)** | **None (local ledger only)** | **None (0)** |

*\* `Windows-MCP` requires Python `>=3.14`; `uv` downloaded an additional `124.1 MB` CPython 3.14.3 runtime (`283.7 MB` total on a Python 3.12 machine).*
*† One-time cold boot of `win-ssh-gui.exe` itself took `158.3 ms` to open its loopback port (`~253 ms` combined cold start if bridge was not already running).*
*‡ Full process tree includes Windows `conhost.exe` (`7.0 MB` RSS) and `uv` console launcher shims (`9.3 MB` RSS) identically across all Python contenders. Long-running idle `win-ssh-gui.exe` (port 18799) trims to `~14.3 MB` RSS.*

![Head-to-head benchmark: win-ssh-gui 4.0.0 vs Windows-MCP, DeskDive, and computer-control-mcp](../assets/chart-head-to-head.png)

### 1.4 Detailed Findings & Honest Trade-offs

- **Footprint & install friction:**
  - **`win-ssh-gui v4.0.0`** installs in **< 1 second** (`1` package, `0` third-party pip dependencies, `0.67 MB` venv / `0.47 MB` site-packages) and compiles an **`85.5 KB`** native C# bridge from 6 modular `windows/*.cs` files via the `csc.exe` already present on every Windows 10/11 system. Works on any Python `>=3.9`.
  - **`DeskDive v0.4.2`** is a single self-contained **`14.87 MB`** Rust executable (`0` Python deps): clean install, ~178x larger binary than `win-ssh-gui.exe`, no UIA tree or SSH remote transport.
  - **`Windows-MCP 0.9.1`** pulls **83 packages** (`159.6 MB` venv) and requires **Python `>=3.14`**, forcing a `124.1 MB` standalone runtime download on typical Python 3.11/3.12 machines (`283.7 MB` total).
  - **`computer-control-mcp 0.3.18`** pulls **76 packages** (`325.5 MB` venv) including OpenCV, ONNX Runtime, RapidOCR models, NumPy, and SymPy, and had to build 6 sdists from source (`pyautogui`, `pygetwindow`, `pyscreeze`, etc.), taking **~9 minutes** to install.
- **Cold start & MCP context tax:**
  - **Fastest cold start:** **`DeskDive v0.4.2` (`28.7 ms`)** wins outright as a compiled native Rust binary.
  - **`win-ssh-gui v4.0.0`** is the fastest Python MCP server by a wide margin (**`94.3 ms`** `full`, **`96.2 ms`** `core`) because it imports only Python stdlib (`win_ssh_gui/mcp/` modular package + `concurrent.futures`): **12.9x faster** than `computer-control-mcp` (`1,217.6 ms`, loading RapidOCR ONNX models at boot) and **17.4x faster** than `Windows-MCP` (`1,635.4 ms`, importing FastMCP + Pydantic + COM + DXCam).
  - **Lowest MCP context tax:** **`win-ssh-gui --profile core`** (`7` tools, `7,840 chars`, **~1,960 tokens**) beats every competitor, including `DeskDive` (6 tools with a deeply nested `desktop_act` schema = `13,257 chars` / ~3,314 tokens) and cuts context overhead by **73.6%** compared to `Windows-MCP` (`21` tools, `29,710 chars`, ~7,428 tokens).
- **Memory footprint (RSS & Private Commit):**
  - **Lowest idle RAM:** **`DeskDive v0.4.2`** (`12.5 MB` RSS / `3.6 MB` Private for `deskdive.exe`; `20.0 / 4.9 MB` tree with `conhost.exe`).
  - **`win-ssh-gui v4.0.0`** starts at `24.5 MB` RSS / `19.6 MB` Private for `win-ssh-gui.exe` (`57.3 / 33.3 MB` full combined tree with Python MCP + shims + `conhost.exe`). After 5x UIA + 5x `2560x1440` screenshots, the native bridge commits **`45.7 MB` Private** (`76.1 MB` RSS), while the combined tree (`63.1 MB` Private / `115.4 MB` RSS) matches `DeskDive` (`63.1 MB` Private tree / `61.9 MB` exe).
  - **`Windows-MCP 0.9.1`** uses `155.7 MB` RSS / `120.5 MB` Private at idle and jumps to **`226.8 MB` RSS / `670.9 MB` Private commit** (`259.4 MB` OS peak RSS) after 5 snapshots + 5 screenshots: **10.6x** the Private Bytes commit of `win-ssh-gui` combined.
  - **`computer-control-mcp 0.3.18`** commits **`605.1 MB` Private Bytes at idle** (ONNX/RapidOCR runtime loaded on startup) and peaks at **`655.7 MB` RSS** during RapidOCR runs.
- **Live latency & accuracy on Windows 11 (`2560x1440`):**
  - **UIA Snapshot:** `win-ssh-gui` (`win_gui_uia`: **29.9 ms** fresh, `2,702` chars compact JSON; **1.26 ms** cached with `cache_ttl_ms=5000` validated via fast `ping`) is **4.3x faster** fresh (and **101x faster** on cache hit) than `Windows-MCP` (`Snapshot(use_vision=false)`: **127.8 ms**, `5,115` chars). Neither `DeskDive` (vision-only) nor `computer-control-mcp` (window list + 3.2 s RapidOCR) exposes a UIA accessibility tree.
  - **Screenshot (`2560x1440`):** `win-ssh-gui` (`win_gui_shot`: **37.6 ms**, `126.5 KB` JPEG) is **2.4x faster** than `DeskDive` (`91.1 ms`, `444 KB` JPEG), **3.3x faster** than `Windows-MCP` (`125.7 ms`, `567 KB` PNG), and **8.7x faster** than `computer-control-mcp` (`327.0 ms`, `303 KB` PNG). For annotated Set-of-Marks (UIA + labeled screenshot), `win-ssh-gui` (`annotate=true`: **65.1 ms**) is **4.2x faster** than `Windows-MCP` (`Snapshot(use_vision=true, use_annotation=true)`: **273.0 ms**).
  - **Click:** All 4 contenders landed `5/5` verified clicks on the WinForms Oracle button. With `wait_ms=0`, `win-ssh-gui` executes in **5.0 ms** (~20x faster than `DeskDive` `101.9 ms`, ~21x faster than `computer-control-mcp` `107.4 ms`, and ~114x faster than `Windows-MCP` `570.0 ms`). Note that `win-ssh-gui`'s default `win_gui_click` intentionally includes a `wait_ms=200` UI-settle delay (`367.5 ms` total, still faster than `Windows-MCP`'s `570.0 ms`, though slower than `DeskDive`'s `135.7 ms` default). Also note `DeskDive` enforces fresh-observation gating: calling `desktop_act` twice without an intervening `desktop_observe` returns `nack: Stale observation`.
  - **Typing 131 chars (Cyrillic + Latin + symbols):** `win-ssh-gui` completed in **83.2 ms** (`SendInput` Unicode, `wait_ms=0`) with **100.0% accuracy (`5/5`, `55/55` Cyrillic)** (`245.3 ms` default `wait_ms=150`; `166.5 ms` `paste=true`). `Windows-MCP` achieved 100.0% accuracy in **749.6 ms** (9.0x slower). `DeskDive` achieved 100.0% accuracy in **2,243.8 ms** (27.0x slower, ~17 ms/char pacing). `computer-control-mcp` finished in `123.5 ms` but **FAILED (`0/5` exact, `0/55` Cyrillic = `0.0%`)**: only `37/131` chars reached the TextBox because `pyautogui.write()` drops non-ASCII Unicode and mis-types Latin on a `ru-RU` (`0x0419`) keyboard layout.
- **Telemetry & privacy audit:**
  - **`win-ssh-gui v4.0.0`:** Zero telemetry, zero third-party pip dependencies, zero outbound network connections.
  - **`CursorTouch/Windows-MCP 0.9.1`:** Ships **`posthog==8.20.1`** and **`opentelemetry-api==1.46.2`** in its dependency tree with telemetry **enabled by default** (`ANONYMIZED_TELEMETRY` defaults to `"true"`, targeting `https://us.i.posthog.com` and persisting a tracking UUID in `%USERPROFILE%\.windows-mcp\.windows-mcp-user-id` on first run).
  - **`lymvista/DeskDive v0.4.2`:** No external telemetry SDKs (internal `telemetry` strings refer solely to local session usage/ledger files).
  - **`AB498/computer-control-mcp 0.3.18`:** No telemetry SDKs or analytics endpoints in package code.

### 1.5 Where Each Tool Wins (Honest Summary)

- **`win-ssh-gui v4.0.0` wins:** Smallest footprint (`85.5 KB` 6-file modular C# `.exe`, `0` third-party pip deps, `0.67 MB` venv), lowest MCP context tax (`--profile core`: ~1,960 tokens), fastest UIA snapshot (`29.9 ms` fresh / `1.3 ms` cached + structural `diff_only`), fastest screenshot (`37.6 ms`, `127 KB` JPEG) & Set-of-Marks (`65.1 ms`), fastest raw click (`5.0 ms`) and fastest 100%-accurate Unicode typing (`83.2 ms`), zero telemetry, plus parallel multi-target SSH/local control, `PrintWindow` background capture, and physical kill-switch.
- **`DeskDive v0.4.2` wins:** Fastest cold start (`28.7 ms`), lowest idle RAM (`12.5 MB` exe / `20.0 MB` tree), cross-platform (Linux/macOS/Windows) native Rust binary with built-in HUD & local confirmation overlay (trade-off: vision-only without UIA tree, 27x slower typing, strict re-observe gating).
- **`Windows-MCP 0.9.1` wins:** Broadest out-of-the-box system toolset (21 tools including PowerShell, FileSystem, Registry, Process, Scrape) and accurate Unicode typing (trade-off: Python `>=3.14`, 83 packages / 160-284 MB disk, 7,428-token context tax, 671 MB active private memory commit, 3-17x slower GUI ops, PostHog telemetry on by default).
- **`computer-control-mcp 0.3.18`:** Ships built-in local RapidOCR (`take_screenshot_with_ocr`), at the cost of a 325 MB install, 605 MB idle private commit, 3.2 s OCR latency, and broken Unicode/non-US typing via PyAutoGUI (`0%` Cyrillic).

---

## 2. Live Multi-App & State-Oracle Benchmark (`--local` vs Persistent SSH vs One-Shot CLI)

Recorded against compiled `win-ssh-gui.exe` (6 modular `windows/*.cs` files compiled via `csc.exe /warn:4 /warnaserror /optimize`, `0` warnings, **zero WPF refs**, **`87,552` B / `85.5 KB`** in `v4.0.0`) using real persistent MCP stdio JSON-RPC (`win_ssh_gui/mcp/` via shim `mcp/win_ssh_gui_mcp.py`), an independent WinForms state-oracle (`WinSshGui-E2E-Oracle`), an intentionally hung Win32 window (`WinSshGui-E2E-HungWindow`), and real **Windows 11 Calculator (WinUI 3/UWP)**: **63 / 63 local E2E checks PASS + 4 / 4 SSH PASS + 183 / 183 unit tests PASS**.

### Context & Binary Diet (`v2.6.0` -> `v4.0.0`)

| Metric | `v2.6.0` | `v4.0.0` | Improvement |
| :--- | :---: | :---: | :---: |
| Compiled `win-ssh-gui.exe` (`/warn:4 /warnaserror`) | `101,888 B` (`99.5 KB`) | **`87,552 B` (`85.5 KB`)** | **`-14.1%`** (`-14,336 B`, 0 WPF refs, 6 modular `.cs` files) |
| MCP `tools/list` + `instructions` (`--profile full`, 14 tools) | `39,357` chars (~9.8K tok) | **`15,299` chars (~3.8K tok)** | **`-61.1%`** (**2.57x lighter**, incl. UIA cache/diff) |
| MCP `tools/list` + `instructions` (`--profile core`, 7 tools) | - | **`7,840` chars (~1.96K tok)** | **`-80.1%`** (**5.02x lighter**) |

### Transport & Primitive Latencies

| Operation | `--local` MCP Keep-Alive | Live SSH MCP Keep-Alive | Live SSH CLI One-Shot (`ControlMaster`) | Notes |
| :--- | :---: | :---: | :---: | :--- |
| `ping` (p50 / min) | **`0.59 ms` / `0.53 ms`** | **`61.7 ms`** (min `61.6 ms`) | `492.0 ms` / `507.3 ms` | **8.0x faster** (SSH), **834x** (`--local`), `win_exec_ms = 0` |
| `status` (p50 / min) | **`1.11 ms` / `0.92 ms`** | **`64.2 ms` / `64.1 ms`** | - | Single-pass `EnumWindows` + `GetGUIThreadInfo` caret |
| `shot --active-window` (p50) | **`10.6 ms`** (`36.7 KB` Oracle, `exec_ms=8`) | **`167.1 ms`** (`147.7 KB` Chrome) | `570.6 ms` | **3.4x faster** (SSH), 32bpp DIB |
| `shot` full `1280` JPEG | **`78.0 ms`** (`164.2 KB`, `exec_ms=74`) | - | - | 32bpp `CreateDIBSection` + `StretchBlt(HALFTONE)` |
| `shot --region` `400x300` PNG | **`7.5 ms`** | - | - | Exact physical region |
| `shot --window` (`PrintWindow`) | **`17.0 ms`** (`27.4 KB`, `exec_ms=15`) | - | - | Occluded Oracle behind Calculator, 0 focus steal |
| `shot --if-changed-from` skip | **`10.1 ms`** (`unchanged=true`, 0 B image) | - | - | Full-frame BGR hash (1-char edit detected reliably) |
| `uia` (`com_uia8`, Win11 Calculator) | **`23.6 ms`** (`40` controls, `exec_ms=22`) | - | - | Pure native COM `CUIAutomation8` (`TransactionTimeout=500ms`) |
| `shot --annotate` (Win11 Calculator) | **`29.8 ms`** (`40` badges, `58.8 KB` JPEG) | - | - | Set-of-Marks + live `7 + 5 = 12` click verification |
| `uia` (`com_uia8`, Oracle) | **`63.5 ms`** p50 (`IsPassword` redacted) | - | - | Zero password leak |
| `type` 200-char Cyrillic+Latin | **`517.9 ms`** (`200/200` exact, incl. 120 ms wait) | - | - | Batched `SendInput` (5 ms chunk pacing) + `uia_index` |
| `clipboard` Unicode round-trip | **`2.6 ms`** (`set` + `get`) | - | - | Persistent `StaWorker` + verified readback + privacy check |
| `wait_for` (`window_title`) | **`4.9 ms`** | - | - | Event-driven `SetWinEventHook` |
| `batch` 3-step + `want_shot` | **`405.3 ms`** (`38.8 KB` JPEG) | - | - | Single round-trip + physical user kill-switch |

### Reliability & Guardrail Verification (Live Windows 11)

| Check | Result | Latency | Observed Behavior |
| :--- | :-: | :---: | :--- |
| Physical User Kill-Switch (`batch`) | PASS | `576.5 ms` | Session-1 cursor shift `+120 px` during sleep aborted Step 2 (`user_interrupted`, `failed_step_index: 2`, clicks `+1` not `+2`) |
| Physical User Kill-Switch (`drag`) | PASS | `276.1 ms` | Session-1 cursor shift `+140 px` mid-drag aborted (`user_interrupted`) AND released mouse (`left_mouse_down: false`) |
| MCP Context Diet & `--profile core` | PASS | `87.5 ms` | Full `15,299` chars (`<=16,500`), `--profile core` 7 tools `7,840` chars + live `win_gui_status` PASS |
| `req_id` deduplication replay (`click`) | PASS | `102.6 ms` | Second replay returned `deduplicated: true`; Oracle clicks incremented `+1` (not `+2`) |
| Global `expect_process`/`pid`/`hwnd` | PASS | `261.6 ms` | Mismatch rejected (`wrong_target`) across `type`, `key`, `scroll`, `drag`, and `batch`; matching guarded batch succeeded |
| `focus(state="close")` multi-match | PASS | `1.7 ms` | Refused with `ambiguous_match` + `candidates` (`matched_count: 2`) |
| Hung Win32 window (`IsHungAppWindow`) | PASS | **`2.8 ms`** | `uia`, `focus`, `shot --window` all returned `target_hung`, **`0` leaked threads** |
| Pre-5s UI freeze (`1.8s` sleep) | PASS | `505.1 ms` | `CUIAutomation8` `TransactionTimeout=500ms` aborted cleanly and recovered |
| Real Windows 11 Calculator (WinUI 3/UWP) | PASS | `23.6 ms` UIA / `29.8 ms` SoM | 40 controls & 40 Set-of-Marks badges; computed `7 + 5 = 12` via `uia_index` clicks |
| Plaintext v1 rejection by default | PASS | `125.0 ms` | Valid plaintext token rejected (`unauthorized`); wrong CLI token -> `untrusted_listener` |

### Resource & Handle Leak Stability (`50-op` Stress Burst)

Measured inside interactive Session 1 via Win32 `GetGuiResources`, `GetProcessHandleCount`, and `K32GetProcessMemoryInfo` across all 63 checks + a dedicated 50-operation steady-state stress burst (`10x` `shot+annotate`, `shot --window` `PrintWindow`, `uia`, `clipboard`, `status`):

| Snapshot | Working Set RAM | Private Bytes | Process Handles | GDI Objects | USER Objects | Threads |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| Cold start (`before_all`) | `32.1 MB` | `23.9 MB` | `331` | `3` | `8` | `15` |
| Post-warmup (`_capSurface` allocated) | `77.7 MB` | `43.4 MB` | `431` | `5` | `13` | `19` |
| Pre-burst (both DIB surfaces allocated) | `77.7 MB` | `52.4 MB` | `463` | `7` | `15` | `21` |
| Post-50-op burst (`after_all`) | `77.9 MB` | `52.5 MB` | `463` | `7` | `15` | `21` |
| **Steady-state 50-op burst delta** | **`+0.2 MB`** | **`+0.1 MB`** | **`+0`** | **`+0`** | **`+0`** | **`+0`** |

*(The `+2` GDI shift from cold start to post-warmup is the one-time cached `_capSurface` DIB/MemDC pair; the `+2` from post-warmup to pre-burst is the one-time cached `_winSurface` DIB/MemDC pair created on the first `PrintWindow` call. Both are disposed cleanly on shutdown.)*

Fresh idle listener RAM on live Windows 11: **`24.5 MB`** RSS / **`19.6 MB`** Private (long-running resident idle trims to `~14.3 MB` RSS; active after 5x 1440p screenshots `76.1 MB` RSS / `45.7 MB` Private; `57.3 MB` RSS combined tree with Python MCP).

---

## 3. Architecture Evolution (Gen 1 -> v4.0.0)

| Generation | Transport / Execution | `ping` (p50) | `status` (p50) | Active Shot | Binary / RAM |
| :--- | :--- | :---: | :---: | :---: | :---: |
| **Gen 1 (Ad-hoc)** | Temp `.ps1` + `schtasks /Create` + `Add-Type` + `scp` PNG | ~11-12 s | ~12 s | ~12 s (~720 KB) | 0 MB |
| **Gen 2 (On-demand PS1)** | Pre-registered `schtasks /Run` + PowerShell | 4.1 s | 4.5 s | ~5.5 s (~720 KB) | 0 MB |
| **Gen 3 (C# `.exe`, cold SSH)** | 27 KB C# `csc.exe` + `ssh -W` | 1.89 s | 2.1 s | 3.11 s (~180 KB) | 27 KB / ~8-21 MB |
| **Gen 4 (`v1.0.0`, ControlMaster)** | 27 KB C# `.exe` + `ssh -W` + `ControlMaster` + `batch` | 529 ms | ~600 ms | 1.05 s (JPEG) | 27 KB / ~8-24 MB |
| **Gen 5 (`v2.5.0`, Persistent SSH)** | 97.0 KB C# `.exe` + Persistent `ssh -W` + v2-only HMAC | **61.7 ms** | **64.2 ms** | **167 ms (JPEG)** | 97.0 KB / ~24 MB active |
| **Gen 6 (`v4.0.0`, `--local` TCP & Parallel MCP)** | **85.5 KB 6-file C# `.exe` (0 WPF) + `win_ssh_gui/mcp/` + Parallel Multi-Target + UIA Cache/Diff + Kill-Switch** | **0.59 ms** | **1.11 ms** | **9.8 ms (JPEG)** | **85.5 KB / ~24 MB bridge RSS** |

---

## 4. Historical 10-Target Real-World Benchmark (v1.0.0 Baseline, 2026-12-20)

Each web target ran a **6-step `batch`** over reverse-SSH: `Ctrl+L -> type URL -> Enter -> wait -> scroll -700 -> UIA dump -> 1920x1200 JPEG shot`.

| # | Target | Type | Result | Wall Time | Win `exec_ms` | Shot Size | UIA Nodes | Notes |
| :-: | :--- | :--- | :-: | :---: | :---: | :---: | :-: | :--- |
| 1 | **X (Twitter)** | Web SPA | PASS | 18.40 s* | 5,569 ms | 81.5 KB | 4 | *Includes initial cold SSH handshake |
| 2 | **Internet Archive** | Web | PASS | 6.25 s | 4,755 ms | 95.7 KB | 4 | Full catalog loaded & scrolled |
| 3 | **GitHub Trending** | Web | PASS | 5.52 s | 4,489 ms | 209.1 KB | 4 | Clean repo cards captured |
| 4 | **Hacker News** | Web | PASS | 4.88 s | 3,604 ms | 235.8 KB | 4 | Fastest web target |
| 5 | **Wikipedia** | Web | PASS | 6.20 s | 4,367 ms | 367.6 KB | 4 | Dense text article |
| 6 | **Reddit (`old.reddit`)** | Web | PASS | 5.74 s | 4,706 ms | 112.7 KB | 4 | Feed loaded & scrolled |
| 7 | **Stack Overflow** | Web | PASS* | 5.20 s | 4,610 ms | 80.2 KB | 4 | *Cloudflare challenge detected (not bypassed) |
| 8 | **Hugging Face Models** | Web SPA | PASS | 6.92 s | 4,862 ms | 288.5 KB | 4 | Heavy SPA model hub |
| 9 | **Windows Calculator** | Native UWP | PASS | 2.34 s | 754 ms | 175.5 KB | **40** | Full UIA button tree extracted |
| 10 | **Windows Notepad** | Native WinUI | FAIL* | 0.30 s | 28 ms | - | 0 | *WinUI cold-start took >1s before `focus` fired (solved by v2.0 `wait_for`) |

---

## Local VLM Computer Use Benchmark (RTX 5060 Ti 16 GB, 8K Context)

Live end-to-end agent loop (4-task WinForms profile-diet baseline, `--local`, WinForms state-oracle verification, `temperature=0`, max 6 turns per task) running locally on **NVIDIA GeForce RTX 5060 Ti 16 GB** via `llama-server.exe 2.84.0` (CUDA 12, `-c 8192`, zero cloud APIs, zero telemetry):

| Model (GGUF + mmproj) | MCP Profile | Tasks Passed (Oracle) | Turn-1 Prompt Tokens | 8K Context Overflows | Avg Turns | Gen Speed | Peak VRAM |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **`Qwen3.5-4B-Q8_0`** (4B, thinking) | **`--profile core` (7 tools)** | **3 / 4 (75%)** | **2,314** | **0** | 3.50 | **76.6 tok/s** | **7.1 GiB** |
| `Qwen3.5-4B-Q8_0` (4B, thinking) | `--profile full` (14 tools) | 2 / 4 (50%) | 3,977 (+72%) | 2 (HTTP 400) | 3.50 | 75.8 tok/s | 7.1 GiB |
| **`Qwen3VL-8B-Instruct-Q8_0`** (8B) | **`--profile core` (7 tools)** | **2 / 4 (50%)** | **2,193** | **0** | 4.50 | **45.1 tok/s** | **11.4 GiB** |
| `Qwen3VL-8B-Instruct-Q8_0` (8B) | `--profile full` (14 tools) | 1 / 4 (25%) | 3,856 (+76%) | 1 (HTTP 400) | 4.75 | 44.0 tok/s | 11.4 GiB |

![Local VLM Computer Use benchmark on RTX 5060 Ti 16 GB: win-ssh-gui 3.4.0 profile diet and 8-app real-apps canary](../assets/chart-local-vlm.png)

Key takeaways:
- **`--profile core` beat `--profile full` on both models**, cutting Turn-1 prompt tokens by **~42%** (`-1,663` tokens) and eliminating 8K context overflows (`0/8` vs `3/8`).
- **Set-of-Marks (`T4`: `shot --annotate` -> `uia_index` click):** **4 / 4 (100%)** across all runs in exactly 3 turns (`3.56-7.99 s` wall clock, of which MCP tool calls took `< 2.3 s` total across all 4 tasks).
- **Single-batch Cyrillic + click (`T3`):** **2 / 2 (100%)** in `--profile core` on both models.
- **4B thinking beat 8B non-thinking** on accuracy (`75%` vs `50%`), throughput (`1.7x` faster), and VRAM (`-4.3 GiB`).

### Real-Apps Canary Before vs After (`v3.3.1` -> `v3.4.0`, 8 Native Windows 11 Apps)

Live end-to-end stress test conducted on **2026-12-24** on the same RTX 5060 Ti 16 GB desktop (`--local --profile core`, `7` tools, `max_turns=8`, `per_task_timeout=45s`, `temperature=0`, `-c 8192`, `llama-server.exe 2.89.0`, `only_n_most_recent_images=1`) across `8` real Windows 11 apps (`WinUI3 Notepad`, `Calculator`, `File Explorer`, `Chrome Incognito`, `Command Prompt`, `Modal Save Dialog`, `Microsoft Paint`, `Multi-App Focus Notepad -> Calculator`):

| Model (GGUF + mmproj) | Version | Oracle PASS | Clean PASS (No 8K OVF) | 8K Overflows (`HTTP 400`) | Max Peak Prompt | Paint (`T7`) | Explorer (`T3`) / Save (`T6`) OVF |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`qwen3.5-4b`** (`4B Q8_0`) | `v3.3.1` | 5 / 8 (62.5%) | 3 / 8 | 4 *(2 post-solve)* | 8,062 | FAIL (OVF T3) | 1 OVF (`>11K` Explorer) |
| **`qwen3.5-4b`** (`4B Q8_0`) | **`v3.4.0`** | **5 / 8 (62.5%)** | **4 / 8 (+1)** | **2 (-50%)** *(1 post-solve)* | **6,941 (-1,121)** | FAIL (OVF T5)* | **0 OVFs** (Explorer Clean PASS) |
| **`gemma-4-12b-it`** (`12B Q4_K_S`) | `v3.3.1` | 4 / 8 (50.0%) | 4 / 8 | 2 *(+1 ceiling trunc)* | 8,064 | FAIL (`8,192` trunc) | 2 OVFs (`8.3K` / `11.0K`) |
| **`gemma-4-12b-it`** (`12B Q4_K_S`) | **`v3.4.0`** | **4 / 8 (50.0%)** | **4 / 8** | **0 (-100%)** | **7,852 (-212)** | **PASS (`17.9s`, `3,951` pk)** | **0 OVFs** |

*\* On `v3.4.0` Paint (`T7`), `qwen3.5-4b` survived Shot 1 (`+2,871` tokens vs `>+5,622` OVF in `v3.3.1`) and attempted `win_gui_batch(drag)` before corrupting its tool-call JSON tail and taking a second annotated shot.*

Key `v3.4.0` verification highlights:
- **66.7% fewer 8K context overflows (`6 -> 2` across 16 live runs):** `gemma-4-12b-it` dropped to **`0` 8K overflows** across all 8 apps, and `qwen3.5-4b` cut overflows in half (`4 -> 2`) while raising Clean PASS from `3/8` to `4/8`.
- **Compact SoM JSON diet (`-35%` to `-55%` tokens per annotated shot):** Calculator shot delta fell `-35.4%` (`qwen3.5-4b`: `+3,733 -> +2,410`) and `-38.5%` / `-43.4%` (`gemma-4-12b-it`), File Explorer fell `-55.3%` (`+4,721 -> +2,109`), Common Save Dialog fell `-55.5%` (`11,015` OVF -> `+2,117` / `7,075`), and Paint fell `-48.9%` (`8,865` OVF -> `+2,871`).
- **First-ever Microsoft Paint (`T7`) PASS:** `gemma-4-12b-it` completed a verified canvas drag stroke in 4 turns (`174` delta pixels, `used_batch_drag=true`, `peak_pt=3,951` vs `8,049` truncation in `v3.3.1`), enabled by compact SoM JSON and `--profile core` `win_gui_batch` drag docs.
- **Chromium lazy AXTree warm-up (`T4` Chrome Incognito):** `qwen3.5-4b` received DOM buttons (`Enable Mode`, `index=5`) on the very first annotated shot (vs 0 DOM controls on Shot 1 across all models in `v3.3.1`), cutting T4 wall time by `35.1%` (`23.80s -> 15.44s`). On a colder Chrome launch (`gemma-4-12b-it` T4), Shot 1 still caught frame-only controls before Shot 2 returned full DOM, leaving a clean follow-up to extend the retry window beyond `150 ms`.
