# Benchmarks (`win-ssh-gui` v2.0.1)

All measurements were recorded live on **Windows 11 Build 26300** (`1920×1200 @ 125% DPI`, 8 GB RAM host), both locally (`--local`, zero SSH) and over a real reverse-SSH tunnel (`Linux VPS → Windows 11 laptop behind NAT`).

- Reusable state-oracle E2E suite (v2.0.1, all 14 MCP tools + security + leak burst): [`scripts/bench_e2e.py`](../scripts/bench_e2e.py)
- Historical v1.0.0 10-target real-world suite: [`benchmarks/results-2026-12-20.json`](../benchmarks/results-2026-12-20.json) · [`benchmarks/run_10_services.py`](../benchmarks/run_10_services.py)

---

## 1. v2.0.1 Live State-Oracle Benchmark (`--local` vs Persistent SSH vs One-Shot CLI)

Recorded **2026-12-22** against compiled **`65,024`-byte (`63.5 KB`)** single-file `win-ssh-gui.exe` (`csc.exe /warn:4`, `0` warnings) using real persistent MCP stdio JSON-RPC (`mcp/win_ssh_gui_mcp.py`) and an independent WinForms state-oracle window (`WinSshGui-E2E-Oracle`): **41 / 41 local checks PASS + 4 / 4 live SSH checks PASS**.

### Transport & Primitive Latencies

| Operation | `--local` MCP Keep-Alive | Live SSH MCP Keep-Alive (`v2.0.1`) | Live SSH CLI One-Shot (`ControlMaster`) | Speedup (Keep-Alive vs One-Shot) |
| :--- | :---: | :---: | :---: | :---: |
| `ping` (p50 / p95) | **`1.42 ms` / `1.91 ms`** (min `1.16 ms`) | **`86.6 ms` / `295.6 ms`** (min `75.5 ms`) | `685.7 ms` / `823.1 ms` | **7.9× faster** (SSH), **483×** (`--local`) |
| `status` (p50 / p95) | **`4.89 ms` / `52.8 ms`** (min `2.77 ms`) | **`68.4 ms` / `76.7 ms`** (min `64.9 ms`) | — | Single-pass `EnumWindows` + `DWMWA_CLOAKED` |
| `shot --active-window` (p50) | **`13.2 ms`** (`38.9 KB` Oracle) | **`543.3 ms`** (`147.7 KB` Chrome) | `1,467.3 ms` | **2.7× faster** (SSH) |
| `shot` full `1920→1280` JPEG | **`84.7 ms`** (`131.1 KB`, `exec_ms=81`) | — | — | `Bilinear` + zero-copy Base64 |
| `shot --region` `400×300` PNG | **`13.8 ms`** (`5.8 KB`) | — | — | Exact physical region |
| `shot --if-changed-from` skip | **`17.5 ms`** (`unchanged=true`, 0 B image) | — | — | Skips JPEG/PNG encode |
| `uia` (`CacheRequest`, 28 nodes) | **`188.9 ms`** p50 (`IsPassword` redacted) | — | — | Zero password leak |
| `type` 200-char Cyrillic+Latin | **`373.2 ms`** (`~113 ms` net typing, 200/200) | — | — | Batched `SendInput` + `uia_index` + `clear` |
| `clipboard` Unicode round-trip | **`6.0 ms`** (`set` + `get`) | — | — | Persistent `StaWorker` |
| `wait_for` (`window_title`) | **`14.9 ms`** | — | — | Native Windows-side polling |
| `batch` 3-step + `want_shot` | **`478.0 ms`** (`42.1 KB` JPEG) | — | — | Single round-trip |

### Resource & Handle Leak Stability (`40-op` Stress Burst)

Measured inside interactive Session 1 via Win32 `GetGuiResources`, `GetProcessHandleCount`, and `K32GetProcessMemoryInfo` across all 14 tools + a 40-operation stress burst (`10×` `shot+annotate`, `uia`, `clipboard`, `status`):

| Snapshot | Working Set RAM | Private Bytes | Process Handles | GDI Objects | USER Objects | Threads |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| Cold start (`before_all`) | `28.9 MB` | `23.7 MB` | `341` | `3` | `11` | `15` |
| Post-warmup (JIT / GDI+ / UIA) | `67.0 MB` | `36.7 MB` | `443` | `3` | `13` | `18` |
| Post-40-op stress (`after_all`) | `75.9 MB` | `44.7 MB` | `464` | `3` | `15` | `19` |
| **Steady-state delta (`after_all - warmup`)** | **`+8.9 MB`** | **`+8.1 MB`** | **`+21`** | **`+0`** | **`+2`** | **`+1`** |

Idle resident listener RAM on live Windows 11 (`port 18799`): **`6.8 MB`** idle → `23.9 MB` active.

---

## 2. Architecture Evolution (Gen 1 → v2.0.1)

| Generation | Transport / Execution | `ping` (p50) | `status` (p50) | Active Shot | Idle RAM |
| :--- | :--- | :---: | :---: | :---: | :---: |
| **Gen 1 (Ad-hoc)** | Temp `.ps1` + `schtasks /Create` + `Add-Type` + `scp` PNG | ~11–12 s | ~12 s | ~12 s (~720 KB) | 0 MB |
| **Gen 2 (On-demand PS1)** | Pre-registered `schtasks /Run` + PowerShell | 4.1 s | 4.5 s | ~5.5 s (~720 KB) | 0 MB |
| **Gen 3 (C# `.exe`, cold SSH)** | 27 KB C# `csc.exe` + `ssh -W` | 1.89 s | 2.1 s | 3.11 s (~180 KB) | ~8–21 MB |
| **Gen 4 (`v1.0.0`, ControlMaster)** | 27 KB C# `.exe` + `ssh -W` + `ControlMaster` + `batch` | 529 ms | ~600 ms | 1.05 s (JPEG) | ~8–24 MB |
| **Gen 5 (`v2.0.1`, Persistent SSH)** | **63.5 KB C# `.exe` + Persistent `ssh -W` + Mutual HMAC** | **86.6 ms** | **68.4 ms** | **543 ms (JPEG)** | **~7–24 MB** |
| **Gen 5 (`v2.0.1`, `--local` TCP)** | **63.5 KB C# `.exe` + Keep-Alive Loopback TCP (zero SSH)** | **1.42 ms** | **4.89 ms** | **13.2 ms (JPEG)** | **~7–29 MB** |

---

## 3. Historical 10-Target Real-World Benchmark (v1.0.0 Baseline, 2026-12-20)

Each web target ran a **6-step `batch`** over reverse-SSH: `Ctrl+L → type URL → Enter → wait → scroll -700 → UIA dump → 1920×1200 JPEG shot`.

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
| 10 | **Windows Notepad** | Native WinUI | FAIL* | 0.30 s | 28 ms | — | 0 | *WinUI cold-start took >1s before `focus` fired (solved by v2.0 `wait_for`) |
