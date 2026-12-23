# Benchmarks (`win-ssh-gui` v2.5.0)

All measurements were recorded live on **Windows 11 Build 26300** (`1920x1200 @ 125% DPI`, 8 GB RAM host), both locally (`--local`, zero SSH) and over a real reverse-SSH tunnel (`Linux VPS -> Windows 11 laptop behind NAT`). GitHub Actions CI (`windows-latest`) runs on Windows Server for automated build + `--local` smoke checks on every push.

- Reusable state-oracle & multi-app E2E suite (v2.5.0, all 14 MCP tools + Win11 Calculator + hung-window + occluded `PrintWindow` + security + 50-op leak burst): [`scripts/bench_e2e.py`](../scripts/bench_e2e.py)
- Historical v1.0.0 10-target real-world suite: [`benchmarks/results-2026-12-20.json`](../benchmarks/results-2026-12-20.json) · [`benchmarks/run_10_services.py`](../benchmarks/run_10_services.py)

---

## 1. v2.5.0 Live Multi-App & State-Oracle Benchmark (`--local` vs Persistent SSH vs One-Shot CLI)

Recorded **2026-12-22** against compiled **`99,328`-byte (`97.0 KB`)** single-file `win-ssh-gui.exe` (`csc.exe /warn:4 /warnaserror /optimize`, `0` warnings, `846.9 ms` compile) using real persistent MCP stdio JSON-RPC (`mcp/win_ssh_gui_mcp.py`), an independent WinForms state-oracle (`WinSshGui-E2E-Oracle`), an intentionally hung Win32 window (`WinSshGui-E2E-HungWindow`), and real **Windows 11 Calculator (WinUI 3/UWP)**: **55 / 55 local checks PASS + 4 / 4 live SSH checks PASS**.

### Transport & Primitive Latencies

| Operation | `--local` MCP Keep-Alive (`v2.5.0`) | Live SSH MCP Keep-Alive | Live SSH CLI One-Shot (`ControlMaster`) | Notes |
| :--- | :---: | :---: | :---: | :--- |
| `ping` (p50 / p95) | **`1.52 ms` / `1.86 ms`** (min `1.06 ms`) | **`61.7 ms` / `121.8 ms`** (min `61.6 ms`) | `492.0 ms` / `507.3 ms` | **8.0x faster** (SSH), **324x** (`--local`), `win_exec_ms = 0` |
| `status` (p50 / min) | **`4.57 ms` / `2.49 ms`** | **`64.2 ms` / `64.1 ms`** | - | Single-pass `EnumWindows` + `GetGUIThreadInfo` caret |
| `shot --active-window` (p50) | **`15.0 ms`** (`43.1 KB` Oracle) | **`167.1 ms`** (`147.7 KB` Chrome) | `570.6 ms` | **3.4x faster** (SSH), 32bpp DIB |
| `shot` full `1920->1280` JPEG | **`82.8 ms`** (`150.7 KB`, `exec_ms=79`) | - | - | 32bpp `CreateDIBSection` + `StretchBlt(HALFTONE)` |
| `shot --region` `400x300` PNG | **`12.9 ms`** (`6.5 KB`) | - | - | Exact physical region |
| `shot --window` (`PrintWindow`) | **`25.7 ms`** (`30.2 KB`, `exec_ms=24`) | - | - | Occluded Oracle behind Calculator, 0 focus steal |
| `shot --if-changed-from` skip | **`18.6 ms`** (`unchanged=true`, 0 B image) | - | - | Full-frame BGR hash (1-char edit detected reliably) |
| `uia` (`com_uia8`, Win11 Calculator) | **`44.8 ms`** (`40` controls, `exec_ms=43`) | - | - | Native `CUIAutomation8` (`TransactionTimeout=500ms`) |
| `shot --annotate` (Win11 Calculator) | **`40.9 ms`** (`40` badges, `70.6 KB` JPEG) | - | - | Set-of-Marks + live `7 + 5 = 12` click verification |
| `uia` (`com_uia8`, Oracle 24 nodes) | **`123.0 ms`** p50 (`IsPassword` redacted) | - | - | Zero password leak |
| `type` 200-char Cyrillic+Latin | **`317.9 ms`** (`200/200` exact, incl. 120 ms wait) | - | - | Batched `SendInput` + `uia_index` + `clear` |
| `clipboard` Unicode round-trip | **`6.0 ms`** (`set` + `get`) | - | - | Persistent `StaWorker` + privacy check |
| `wait_for` (`window_title`) | **`22.0 ms`** (`elapsed_ms=16`) | - | - | Event-driven `SetWinEventHook` |
| `batch` 3-step + `want_shot` | **`442.8 ms`** (`46.5 KB` JPEG) | - | - | Single round-trip |

### v2.5.0 Reliability & Guardrail Latencies (Live Windows 11)

| Check | Result | Latency | Observed Behavior |
| :--- | :-: | :---: | :--- |
| `req_id` deduplication replay (`click`) | PASS | `107.0 ms` | Second replay returned `deduplicated: true`; Oracle clicks incremented `+1` (not `+2`) |
| `expect_process` (`wrong_target` + match) | PASS | `104.3 ms` | Mismatch rejected with `wrong_target` (clicks unchanged); match succeeded |
| `focus(state="close")` multi-match | PASS | `3.4 ms` | Refused with `ambiguous_match` + `candidates` (`matched_count: 2`) |
| `GetGUIThreadInfo` caret telemetry | PASS | `5.4 ms` | Returned physical `caret_rect: [403, 307, 1, 23]`, `caret_blinking: true` |
| 1-char `frame_hash` sensitivity | PASS | `119.1 ms` | Single character `"Z"` reliably flipped full-frame BGR hash |
| Hung Win32 window (`>5s` `IsHungAppWindow`) | PASS | **`2.6-5.8 ms`** | `uia` (`2.6 ms`), `focus` (`5.7 ms`), `shot --window` (`5.8 ms`) all returned `target_hung`, **`0` leaked threads** (`19 -> 18`) |
| Pre-5s UI freeze (`1.8s` sleep) | PASS | `518.3 ms` | `CUIAutomation8` `TransactionTimeout=500ms` aborted cleanly and recovered (`111.5 ms`, 24 nodes) |
| Real Windows 11 Calculator (WinUI 3/UWP) | PASS | `44.8 ms` UIA / `40.9 ms` SoM | 40 controls & 40 Set-of-Marks badges; computed `7 + 5 = 12` via `uia_index` clicks |
| Plaintext v1 rejection by default | PASS | `420.6 ms` | Even valid plaintext token rejected (`unauthorized`); wrong CLI token -> `untrusted_listener` |

### Resource & Handle Leak Stability (`50-op` Stress Burst)

Measured inside interactive Session 1 via Win32 `GetGuiResources`, `GetProcessHandleCount`, and `K32GetProcessMemoryInfo` across all 55 checks + a dedicated 50-operation steady-state stress burst (`10x` `shot+annotate`, `shot --window` `PrintWindow`, `uia`, `clipboard`, `status`):

| Snapshot | Working Set RAM | Private Bytes | Process Handles | GDI Objects | USER Objects | Threads |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| Cold start (`before_all`) | `29.4 MB` | `23.9 MB` | `333` | `3` | `8` | `14` |
| Post-warmup (`_capSurface` allocated) | `72.5 MB` | `43.7 MB` | `434` | `5` | `13` | `19` |
| Pre-burst (both DIB surfaces allocated) | `89.3 MB` | `61.1 MB` | `466` | `7` | `15` | `21` |
| Post-50-op burst (`after_all`) | `88.9 MB` | `60.5 MB` | `465` | `7` | `15` | `21` |
| **Steady-state 50-op burst delta** | **`-0.4 MB`** | **`-0.6 MB`** | **`-1`** | **`+0`** | **`+0`** | **`+0`** |

*(The `+2` GDI shift from cold start to post-warmup is the one-time cached `_capSurface` DIB/MemDC pair; the `+2` from post-warmup to pre-burst is the one-time cached `_winSurface` DIB/MemDC pair created on the first `PrintWindow` call. Both are disposed cleanly on shutdown.)*

Idle resident listener RAM on live Windows 11 (`port 18799`): **`~7 MB`** idle (`6.8 MB` measured) -> `~24 MB` active.

---

## 2. Architecture Evolution (Gen 1 -> v2.5.0)

| Generation | Transport / Execution | `ping` (p50) | `status` (p50) | Active Shot | Idle RAM |
| :--- | :--- | :---: | :---: | :---: | :---: |
| **Gen 1 (Ad-hoc)** | Temp `.ps1` + `schtasks /Create` + `Add-Type` + `scp` PNG | ~11-12 s | ~12 s | ~12 s (~720 KB) | 0 MB |
| **Gen 2 (On-demand PS1)** | Pre-registered `schtasks /Run` + PowerShell | 4.1 s | 4.5 s | ~5.5 s (~720 KB) | 0 MB |
| **Gen 3 (C# `.exe`, cold SSH)** | 27 KB C# `csc.exe` + `ssh -W` | 1.89 s | 2.1 s | 3.11 s (~180 KB) | ~8-21 MB |
| **Gen 4 (`v1.0.0`, ControlMaster)** | 27 KB C# `.exe` + `ssh -W` + `ControlMaster` + `batch` | 529 ms | ~600 ms | 1.05 s (JPEG) | ~8-24 MB |
| **Gen 5 (`v2.5.0`, Persistent SSH)** | **97.0 KB C# `.exe` + Persistent `ssh -W` + v2-only HMAC** | **61.7 ms** | **64.2 ms** | **167 ms (JPEG)** | **~7-24 MB** |
| **Gen 5 (`v2.5.0`, `--local` TCP)** | **97.0 KB C# `.exe` + Keep-Alive Loopback TCP + CUIAutomation8** | **1.52 ms** | **4.57 ms** | **15.0 ms (JPEG)** | **~7-29 MB** |

---

## 3. Historical 10-Target Real-World Benchmark (v1.0.0 Baseline, 2026-12-20)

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
