# Benchmarks (`win-ssh-gui` v1.0.0)

All measurements were recorded live on **2026-12-20** over a real reverse-SSH tunnel (`Linux VPS → Windows 11 laptop behind NAT`, `1920×1200 @ 125% DPI`, 8 GB RAM host).

Raw JSON output: [`benchmarks/results-2026-12-20.json`](../benchmarks/results-2026-12-20.json) · Script: [`benchmarks/run_10_services.py`](../benchmarks/run_10_services.py).

---

## 1. Architecture Evolution (v0 → v1.0.0)

| Generation | Transport / Execution | `ping` / `status` | `1920×1200` Shot | 4-Step Batch | Idle RAM |
| :--- | :--- | :---: | :---: | :---: | :---: |
| **Gen 1 (Ad-hoc)** | Temp `.ps1` + `schtasks /Create` + `Add-Type` + `scp` PNG | ~11–12 s | ~12 s (~720 KB) | ~45 s | 0 MB |
| **Gen 2 (On-demand PS1)** | Pre-registered `schtasks /Run` + PowerShell | 4.1 s | ~5.5 s (~720 KB) | ~18–20 s | 0 MB |
| **Gen 3 (C# `.exe`, cold SSH)** | 27 KB C# `csc.exe` + `ssh -W` | 1.89 s | 3.11 s (~180 KB) | ~4.5 s | ~8–21 MB |
| **Gen 4 (`v1.0.0`, ControlMaster)** | **27 KB C# `.exe` + `ssh -W` + `ControlMaster` + `batch`** | **0.31–0.53 s** | **1.05 s (JPEG)** | **~2.3–3.5 s** | **~8–24 MB** |

---

## 2. Primitive Latency (Warm OpenSSH `ControlMaster`)

- **`ping` (min / median):** `310.6 ms` / `529.1 ms` (Windows-side `exec_ms`: **`23–24 ms`**)
- **`shot` JPEG (`1920×1200`, q=82, median):** **`1,050.9 ms`** (single SSH stream, no `scp`, no temp files)
- **`shot` PNG (`1920×1200`, median):** **`1,483.4 ms`**
- **`clipboard` Unicode (`set` / `get`):** `106 ms` / `24 ms` (Windows-side)
- **Listener RAM (`win-ssh-gui.exe`, 27 KB binary):** `8.0 MB` idle (`23.5 MB` warm start → `42.5 MB` peak during 10-target stress run, trims back to `~8 MB` at idle).

---

## 3. 10-Target Real-World Benchmark (Chrome + Native Windows Apps)

Each web target ran a **6-step `batch`** in one SSH call: `Ctrl+L → type URL → Enter → wait → scroll -700 → UIA dump → 1920×1200 JPEG shot`.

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
| 10 | **Windows Notepad** | Native WinUI | FAIL* | 0.30 s | 28 ms | — | 0 | *WinUI cold-start took >1s before `focus` fired |

### Key Takeaways
1. **Why Hybrid (`UIA + Vision`) Matters:** On native Windows apps (Calculator), UIA immediately returns **40 structured buttons with exact centers** in 754 ms. On Chromium web apps (with accessibility off), UIA returns only 4 top-level nodes — where the 1-second JPEG screenshot takes over seamlessly.
2. **Real-World Cold-Start Lesson:** Modern Windows 11 WinUI apps (like Notepad) need ~2s after launch before their window handle appears; adding a short `sleep` or retry before `focus` eliminates race conditions.
3. **Anti-Bot Honesty:** Cloudflare challenges (observed on Stack Overflow) are surfaced transparently via window title/screenshot and never bypassed.
