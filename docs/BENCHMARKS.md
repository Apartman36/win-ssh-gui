# Benchmarks (`win-ssh-gui` v3.0.0)

All measurements were recorded live on **Windows 11 Build 26300** (local `--local` on desktop Windows 11, plus reverse-SSH `Linux VPS -> Windows 11 behind NAT`). GitHub Actions CI (`windows-latest`) runs on Windows Server for automated build (`<88 KB`, 0 warnings) + `--local` smoke checks on every push.

- Reusable state-oracle & multi-app E2E suite (v3.0.0, all 14 MCP tools + `--profile core` + physical user kill-switch + Win11 Calculator + hung-window + occluded `PrintWindow` + security + 50-op leak burst): [`scripts/bench_e2e.py`](../scripts/bench_e2e.py)
- Historical v1.0.0 10-target real-world suite: [`benchmarks/results-2026-12-20.json`](../benchmarks/results-2026-12-20.json) · [`benchmarks/run_10_services.py`](../benchmarks/run_10_services.py)

---

## 1. v3.0.0 Live Multi-App & State-Oracle Benchmark (`--local` vs Persistent SSH vs One-Shot CLI)

Recorded **2026-12-23** against compiled **`87,040`-byte (`85.0 KB`)** single-file `win-ssh-gui.exe` (`csc.exe /warn:4 /warnaserror /optimize`, `0` warnings, **zero WPF refs**, **`135.7 ms`** compile) using real persistent MCP stdio JSON-RPC (`mcp/win_ssh_gui_mcp.py`), an independent WinForms state-oracle (`WinSshGui-E2E-Oracle`), an intentionally hung Win32 window (`WinSshGui-E2E-HungWindow`), and real **Windows 11 Calculator (WinUI 3/UWP)**: **63 / 63 local checks PASS + 128 / 128 unit tests PASS**.

### Context & Binary Diet (`v2.6.0` -> `v3.0.0`)

| Metric | `v2.6.0` | `v3.0.0` | Improvement |
| :--- | :---: | :---: | :---: |
| Compiled `win-ssh-gui.exe` (`/warn:4 /warnaserror`) | `101,888 B` (`99.5 KB`) | **`87,040 B` (`85.0 KB`)** | **`-14.6%`** (`-14,848 B`, 0 WPF refs) |
| MCP `tools/list` + `instructions` (`--profile full`, 14 tools) | `39,357` chars (~9.8K tok) | **`15,249` chars (~3.8K tok)** | **`-61.3%`** (**2.58x lighter**) |
| MCP `tools/list` + `instructions` (`--profile core`, 7 tools) | - | **`7,898` chars (~2.0K tok)** | **`-79.9%`** (**4.98x lighter**) |

### Transport & Primitive Latencies

| Operation | `--local` MCP Keep-Alive (`v3.0.0`) | Live SSH MCP Keep-Alive | Live SSH CLI One-Shot (`ControlMaster`) | Notes |
| :--- | :---: | :---: | :---: | :--- |
| `ping` (p50 / p95) | **`0.57 ms` / `0.85 ms`** (min `0.49 ms`) | **`61.7 ms` / `121.8 ms`** (min `61.6 ms`) | `492.0 ms` / `507.3 ms` | **8.0x faster** (SSH), **863x** (`--local`), `win_exec_ms = 0` |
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
| MCP Context Diet & `--profile core` | PASS | `87.5 ms` | Full `15,249` chars (`<=16,500`), `--profile core` 7 tools `7,898` chars + live `win_gui_status` PASS |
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

Idle resident listener RAM on live Windows 11 (`port 18799`): **`~7 MB`** idle (`6.8 MB` measured) -> `~24 MB` active.

---

## 2. Architecture Evolution (Gen 1 -> v3.0.0)

| Generation | Transport / Execution | `ping` (p50) | `status` (p50) | Active Shot | Binary / RAM |
| :--- | :--- | :---: | :---: | :---: | :---: |
| **Gen 1 (Ad-hoc)** | Temp `.ps1` + `schtasks /Create` + `Add-Type` + `scp` PNG | ~11-12 s | ~12 s | ~12 s (~720 KB) | 0 MB |
| **Gen 2 (On-demand PS1)** | Pre-registered `schtasks /Run` + PowerShell | 4.1 s | 4.5 s | ~5.5 s (~720 KB) | 0 MB |
| **Gen 3 (C# `.exe`, cold SSH)** | 27 KB C# `csc.exe` + `ssh -W` | 1.89 s | 2.1 s | 3.11 s (~180 KB) | 27 KB / ~8-21 MB |
| **Gen 4 (`v1.0.0`, ControlMaster)** | 27 KB C# `.exe` + `ssh -W` + `ControlMaster` + `batch` | 529 ms | ~600 ms | 1.05 s (JPEG) | 27 KB / ~8-24 MB |
| **Gen 5 (`v2.5.0`, Persistent SSH)** | 97.0 KB C# `.exe` + Persistent `ssh -W` + v2-only HMAC | **61.7 ms** | **64.2 ms** | **167 ms (JPEG)** | 97.0 KB / ~7-24 MB |
| **Gen 6 (`v3.0.0`, `--local` TCP)** | **85.0 KB C# `.exe` (0 WPF) + Keep-Alive TCP + Kill-Switch** | **0.57 ms** | **1.11 ms** | **10.6 ms (JPEG)** | **85.0 KB / ~7 MB idle** |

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
