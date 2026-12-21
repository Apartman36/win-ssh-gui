#!/usr/bin/env python3
"""10-target real-world benchmark for win-ssh-gui v1.0.0.

Measures end-to-end latency, Windows-side exec_ms, JPEG payload size, UIA tree
coverage, and listener RAM stability across 8 international web services
(in Chrome) and 2 native Windows applications.
"""
import json
import os
import subprocess
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CLI = os.environ.get("WIN_SSH_GUI_CLI", str(REPO_ROOT / "cli" / "win-ssh-gui"))
OUT_JSON = REPO_ROOT / "benchmarks" / "results-2026-12-20.json"
SSH_HOST = os.environ.get("WIN_SSH_GUI_HOST", "user@127.0.0.1")
SSH_PORT = os.environ.get("WIN_SSH_GUI_SSH_PORT", "2222")
SSH_KEY = os.environ.get("WIN_SSH_GUI_KEY", "")

WEB_TARGETS = [
    ("X (Twitter)", "https://x.com/home", 3800),
    ("Internet Archive", "https://archive.org", 3500),
    ("GitHub Trending", "https://github.com/trending", 3200),
    ("Hacker News", "https://news.ycombinator.com", 2200),
    ("Wikipedia", "https://en.wikipedia.org/wiki/Model_Context_Protocol", 2600),
    ("Reddit (r/LocalLLaMA)", "https://old.reddit.com/r/LocalLLaMA/", 3200),
    ("Stack Overflow", "https://stackoverflow.com/questions", 3200),
    ("Hugging Face Models", "https://huggingface.co/models", 3500),
]


def ssh_prefix() -> list:
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-p", SSH_PORT]
    if SSH_KEY:
        cmd += ["-i", os.path.expanduser(SSH_KEY)]
    return cmd + [SSH_HOST]


def run_cli(args: list, timeout: int = 35) -> tuple:
    t0 = time.perf_counter()
    p = subprocess.run([CLI] + args, capture_output=True, text=True, timeout=timeout)
    dt_ms = round((time.perf_counter() - t0) * 1000, 1)
    try:
        data = json.loads(p.stdout)
    except Exception:
        data = {"ok": False, "error": p.stderr.strip() or p.stdout.strip()}
    return dt_ms, data


def main():
    results = {
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "version": "1.0.0",
        "targets": [],
    }

    _, ping0 = run_cli(["ping"])
    results["ram_start_mb"] = ping0.get("ram_mb")

    # 8 web targets in active Chrome window
    for name, url, load_ms in WEB_TARGETS:
        steps = [
            {"action": "key", "combo": "Ctrl+l", "wait_ms": 120},
            {"action": "type", "text": url, "wait_ms": 100},
            {"action": "key", "combo": "Enter", "wait_ms": load_ms},
            {"action": "scroll", "x": 960, "y": 600, "delta": -700, "wait_ms": 500},
            {"action": "uia", "max": 40, "depth": 6},
            {"action": "shot", "format": "jpeg", "quality": 82},
        ]
        wall_ms, resp = run_cli(["batch", json.dumps(steps, ensure_ascii=False), "--shot", "/tmp/bench-last.jpg"])
        scr = resp.get("screen") or {}
        row = {
            "target": name,
            "kind": "web",
            "url": url,
            "ok": bool(resp.get("ok")),
            "wall_ms": wall_ms,
            "win_exec_ms": resp.get("exec_ms"),
            "active_window": scr.get("active_window", ""),
            "shot_kb": round((resp.get("shot_bytes") or 0) / 1024.0, 1),
            "uia_count": len(resp.get("elements") or []),
            "steps_done": resp.get("steps_done", 0),
        }
        results["targets"].append(row)
        print(f"[WEB] {name:24s} ok={row['ok']} wall={wall_ms:6.0f}ms exec={row['win_exec_ms']}ms shot={row['shot_kb']:5.1f}KB uia={row['uia_count']:2d} title={row['active_window'][:45]}")

    # Close benchmark Chrome tab cleanly
    run_cli(["key", "Ctrl+w"])

    # Native Windows App #9: Calculator (UIA showcase)
    subprocess.run(
        ssh_prefix() + [
         'schtasks /Create /TN WinSshGuiBenchCalc /SC ONCE /ST 23:59 /IT /TR "calc.exe" /F >nul && schtasks /Run /TN WinSshGuiBenchCalc >nul && ping -n 3 127.0.0.1 >nul && schtasks /Delete /TN WinSshGuiBenchCalc /F >nul'],
        capture_output=True,
        timeout=15,
    )
    calc_steps = [
        {"action": "focus", "query": "Calculator"},
        {"action": "sleep", "ms": 300},
        {"action": "uia", "max": 50, "depth": 8},
        {"action": "shot", "format": "jpeg", "quality": 82},
    ]
    wall_ms, resp = run_cli(["batch", json.dumps(calc_steps, ensure_ascii=False), "--shot", "/tmp/bench-calc.jpg"])
    scr = resp.get("screen") or {}
    row = {
        "target": "Windows Calculator",
        "kind": "native_uwp",
        "ok": bool(resp.get("ok")),
        "wall_ms": wall_ms,
        "win_exec_ms": resp.get("exec_ms"),
        "active_window": scr.get("active_window", ""),
        "shot_kb": round((resp.get("shot_bytes") or 0) / 1024.0, 1),
        "uia_count": len(resp.get("elements") or []),
        "steps_done": resp.get("steps_done", 0),
    }
    results["targets"].append(row)
    print(f"[APP] {'Windows Calculator':24s} ok={row['ok']} wall={wall_ms:6.0f}ms exec={row['win_exec_ms']}ms shot={row['shot_kb']:5.1f}KB uia={row['uia_count']:2d}")

    # Native Windows App #10: Notepad (Unicode SendInput + Clipboard + UIA)
    subprocess.run(
        ssh_prefix() + [
         'schtasks /Create /TN WinSshGuiBenchPad /SC ONCE /ST 23:59 /IT /TR "notepad.exe" /F >nul && schtasks /Run /TN WinSshGuiBenchPad >nul && ping -n 3 127.0.0.1 >nul && schtasks /Delete /TN WinSshGuiBenchPad /F >nul'],
        capture_output=True,
        timeout=15,
    )
    pad_steps = [
        {"action": "focus", "query": "Notepad"},
        {"action": "sleep", "ms": 250},
        {"action": "type", "text": "win-ssh-gui v1.0 benchmark OK!", "wait_ms": 150},
        {"action": "key", "combo": "Ctrl+a", "wait_ms": 100},
        {"action": "key", "combo": "Ctrl+c", "wait_ms": 150},
        {"action": "clipboard", "mode": "get"},
        {"action": "uia", "max": 40, "depth": 8},
        {"action": "shot", "format": "jpeg", "quality": 82},
    ]
    wall_ms, resp = run_cli(["batch", json.dumps(pad_steps, ensure_ascii=False), "--shot", "/tmp/bench-pad.jpg"])
    scr = resp.get("screen") or {}
    row = {
        "target": "Windows Notepad",
        "kind": "native_winui",
        "ok": bool(resp.get("ok")) and resp.get("clipboard_text", "").strip() == "win-ssh-gui v1.0 benchmark OK!",
        "wall_ms": wall_ms,
        "win_exec_ms": resp.get("exec_ms"),
        "active_window": scr.get("active_window", ""),
        "shot_kb": round((resp.get("shot_bytes") or 0) / 1024.0, 1),
        "uia_count": len(resp.get("elements") or []),
        "clipboard_match": resp.get("clipboard_text", "").strip() == "win-ssh-gui v1.0 benchmark OK!",
        "steps_done": resp.get("steps_done", 0),
    }
    results["targets"].append(row)
    print(f"[APP] {'Windows Notepad':24s} ok={row['ok']} wall={wall_ms:6.0f}ms exec={row['win_exec_ms']}ms shot={row['shot_kb']:5.1f}KB uia={row['uia_count']:2d} clip={row['clipboard_match']}")

    # Close benchmark Calc & Notepad cleanly
    subprocess.run(
        ssh_prefix() + [
         "taskkill /IM CalculatorApp.exe /F 2>nul & taskkill /IM Notepad.exe /F 2>nul"],
        capture_output=True,
        timeout=10,
    )

    _, ping1 = run_cli(["ping"])
    results["ram_end_mb"] = ping1.get("ram_mb")

    # Also measure pure transport primitives (5x ping, 3x shot JPEG, 3x shot PNG)
    pings = [run_cli(["ping"])[0] for _ in range(5)]
    shots_jpg = [run_cli(["shot", "-o", "/tmp/bench-last.jpg"])[0] for _ in range(3)]
    shots_png = [run_cli(["shot", "--png", "-o", "/tmp/bench-last.png"])[0] for _ in range(3)]
    results["primitives_ms"] = {
        "ping_median": sorted(pings)[2],
        "ping_min": min(pings),
        "shot_jpeg_median": sorted(shots_jpg)[1],
        "shot_png_median": sorted(shots_png)[1],
    }

    OUT_JSON.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print("SUMMARY:", json.dumps({
        "ram_start_mb": results["ram_start_mb"],
        "ram_end_mb": results["ram_end_mb"],
        "passed": sum(1 for t in results["targets"] if t["ok"]),
        "total": len(results["targets"]),
        "primitives_ms": results["primitives_ms"],
    }))


if __name__ == "__main__":
    main()
