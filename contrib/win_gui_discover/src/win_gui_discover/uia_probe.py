"""Optional Windows UIAutomationClient probe for AcceleratorKey, AccessKey, HelpText, and ClassName.

win-ssh-gui v2.5.0's win_gui_uia returns {index, role, name, id, enabled, rect, center, value?}
without AcceleratorKey, AccessKey, HelpText, class_name, or framework_id. This module runs a
bounded, read-only UIAutomationClient BFS via PowerShell when running locally on Windows with
access to the interactive desktop, and gracefully degrades elsewhere.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from .models import normalize_process_name

_PS_UIA_SCRIPT = r"""
param(
    [int]$TargetPid = 0,
    [int]$TargetHwnd = 0,
    [string]$ProcessName = "",
    [int]$MaxDepth = 8,
    [int]$MaxElements = 200,
    [int]$TimeoutMs = 3000
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes

$sw = [System.Diagnostics.Stopwatch]::StartNew()
$root = [System.Windows.Automation.AutomationElement]::RootElement

function Map-ControlType([string]$prog) {
    if (-not $prog) { return "Unknown" }
    $p = $prog -replace '^ControlType\.', ''
    return $p
}

$targetEl = $null
if ($TargetHwnd -ne 0) {
    try {
        $targetEl = [System.Windows.Automation.AutomationElement]::FromHandle([IntPtr]$TargetHwnd)
    } catch { $targetEl = $null }
}

if ($null -eq $targetEl -and $TargetPid -ne 0) {
    $cond = New-Object System.Windows.Automation.PropertyCondition(
        [System.Windows.Automation.AutomationElement]::ProcessIdProperty, $TargetPid
    )
    $targetEl = $root.FindFirst([System.Windows.Automation.TreeScope]::Children, $cond)
}

if ($null -eq $targetEl -and $ProcessName -ne "") {
    $want = $ProcessName.ToLowerInvariant()
    if ($want.EndsWith(".exe")) { $want = $want.Substring(0, $want.Length - 4) }
    $winCond = New-Object System.Windows.Automation.PropertyCondition(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
        [System.Windows.Automation.ControlType]::Window
    )
    $wins = $root.FindAll([System.Windows.Automation.TreeScope]::Children, $winCond)
    foreach ($w in $wins) {
        try {
            $wpid = $w.Current.ProcessId
            $proc = Get-Process -Id $wpid -ErrorAction SilentlyContinue
            if ($proc -and $proc.ProcessName.ToLowerInvariant() -eq $want) {
                $targetEl = $w
                break
            }
        } catch {}
    }
}

if ($null -eq $targetEl) {
    $out = @{
        ok = $false
        error_code = "window_not_found"
        error = "UIAutomationClient could not locate target window on this desktop"
    }
    $out | ConvertTo-Json -Depth 4 -Compress
    exit 0
}

$procInfo = $null
$fileVersion = ""
$procNameOut = ""
$exePath = ""
try {
    $procInfo = Get-Process -Id $targetEl.Current.ProcessId -ErrorAction SilentlyContinue
    if ($procInfo) {
        $procNameOut = $procInfo.ProcessName
        try {
            $exePath = $procInfo.MainModule.FileName
            $fileVersion = $procInfo.MainModule.FileVersionInfo.FileVersion
        } catch {}
    }
} catch {}

# Inspect UWP / WinUI 3 packaged version if FileVersion is missing
if (-not $fileVersion -and $exePath -match "WindowsApps\\([^\\]+)") {
    $pkg = $Matches[1]
    if ($pkg -match "_([0-9]+\.[0-9]+\.[0-9]+\.[0-9]+)_") {
        $fileVersion = $Matches[1]
    }
}

$walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
$visited = New-Object 'System.Collections.Generic.HashSet[string]'
$queue = New-Object 'System.Collections.Queue'
$queue.Enqueue(@{ el = $targetEl; depth = 0; parent_role = "" })

$elements = New-Object 'System.Collections.ArrayList'
$truncated = $false
$timedOut = $false

$winRect = $targetEl.Current.BoundingRectangle
$winInfo = @{
    title = [string]$targetEl.Current.Name
    class_name = [string]$targetEl.Current.ClassName
    framework_id = [string]$targetEl.Current.FrameworkId
    hwnd = [int64]$targetEl.Current.NativeWindowHandle
    pid = [int]$targetEl.Current.ProcessId
    process = $procNameOut
    executable = $exePath
    file_version = $fileVersion
    rect = @(
        [int]($(if ([double]::IsInfinity($winRect.X) -or [double]::IsNaN($winRect.X)) { 0 } else { [Math]::Round($winRect.X) })),
        [int]($(if ([double]::IsInfinity($winRect.Y) -or [double]::IsNaN($winRect.Y)) { 0 } else { [Math]::Round($winRect.Y) })),
        [int]($(if ([double]::IsInfinity($winRect.Width) -or [double]::IsNaN($winRect.Width)) { 0 } else { [Math]::Round($winRect.Width) })),
        [int]($(if ([double]::IsInfinity($winRect.Height) -or [double]::IsNaN($winRect.Height)) { 0 } else { [Math]::Round($winRect.Height) }))
    )
}

while ($queue.Count -gt 0) {
    if ($sw.ElapsedMilliseconds -ge $TimeoutMs) {
        $timedOut = $true
        break
    }
    if ($elements.Count -ge $MaxElements) {
        $truncated = $true
        break
    }
    $node = $queue.Dequeue()
    $el = $node.el
    $d = [int]$node.depth

    try {
        $rid = ($el.GetRuntimeId() -join ".")
        if (-not $rid -or -not $visited.Add($rid)) { continue }
    } catch { continue }

    try {
        $cur = $el.Current
        $role = Map-ControlType $cur.ControlType.ProgrammaticName
        $name = [string]$cur.Name
        $autoId = [string]$cur.AutomationId
        $accel = [string]$cur.AcceleratorKey
        $access = [string]$cur.AccessKey
        $help = [string]$cur.HelpText
        $cls = [string]$cur.ClassName
        $fw = [string]$cur.FrameworkId
        $isOff = [bool]$cur.IsOffscreen
        $isEn = [bool]$cur.IsEnabled
        $isPwd = [bool]$cur.IsPassword
        $br = $cur.BoundingRectangle

        $rectValid = -not ([double]::IsInfinity($br.X) -or [double]::IsInfinity($br.Y) -or [double]::IsInfinity($br.Width) -or [double]::IsInfinity($br.Height) -or [double]::IsNaN($br.X) -or [double]::IsNaN($br.Width))
        $rectArr = @(0, 0, 0, 0)
        if ($rectValid) {
            $rectArr = @([int][Math]::Round($br.X), [int][Math]::Round($br.Y), [int][Math]::Round($br.Width), [int][Math]::Round($br.Height))
        }

        if ($d -gt 0 -and ($name -ne "" -or $autoId -ne "" -or $accel -ne "" -or $access -ne "") -and (-not $isOff -or $role -eq "MenuItem" -or $accel -ne "" -or $access -ne "")) {
            $item = @{
                role = $role
                name = $name
                id = $autoId
                class_name = $cls
                framework_id = $fw
                help_text = $help
                accelerator_key = $accel
                access_key = $access
                enabled = $isEn
                offscreen = $isOff
                is_password = $isPwd
                parent_role = [string]$node.parent_role
                depth = $d
                rect = $rectArr
            }
            [void]$elements.Add($item)
        }

        if ($d -lt $MaxDepth) {
            $child = $walker.GetFirstChild($el)
            $childCount = 0
            while ($null -ne $child -and $childCount -lt 200) {
                if ($sw.ElapsedMilliseconds -ge $TimeoutMs) { $timedOut = $true; break }
                $queue.Enqueue(@{ el = $child; depth = $d + 1; parent_role = $role })
                $childCount++
                try { $child = $walker.GetNextSibling($child) } catch { break }
            }
        }
    } catch {
        continue
    }
}

$sw.Stop()
$result = @{
    ok = $true
    window = $winInfo
    elements = $elements
    truncated = $truncated
    timed_out = $timedOut
    elapsed_ms = [int]$sw.ElapsedMilliseconds
    uia_backend = "UIAutomationClient"
}
$result | ConvertTo-Json -Depth 5 -Compress
"""


def probe_window_uia(
    *,
    process: str = "",
    pid: int = 0,
    hwnd: int = 0,
    depth: int = 8,
    max_elements: int = 200,
    timeout_ms: int = 3000,
) -> dict[str, Any]:
    """Run read-only Windows UIAutomationClient probe for extended UIA properties.

    Returns a dict with ok=True, window={...}, elements=[...] or ok=False on failure/non-Windows.
    """
    if sys.platform != "win32":
        return {
            "ok": False,
            "error_code": "uia_probe_unavailable",
            "error": "Direct UIAutomationClient probe requires Windows",
        }

    if not process and not pid and not hwnd:
        return {
            "ok": False,
            "error_code": "invalid_argument",
            "error": "probe_window_uia requires at least one of process, pid, or hwnd",
        }

    norm_proc = normalize_process_name(process)
    tmp_path: Path | None = None
    try:
        fd, raw_path = tempfile.mkstemp(prefix="win_gui_uia_probe_", suffix=".ps1")
        tmp_path = Path(raw_path)
        with os.fdopen(fd, "w", encoding="utf-8-sig") as fh:
            fh.write(_PS_UIA_SCRIPT)

        cmd = [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(tmp_path),
            "-TargetPid",
            str(int(pid)),
            "-TargetHwnd",
            str(int(hwnd)),
            "-ProcessName",
            norm_proc,
            "-MaxDepth",
            str(max(1, min(16, int(depth)))),
            "-MaxElements",
            str(max(1, min(500, int(max_elements)))),
            "-TimeoutMs",
            str(max(200, min(15000, int(timeout_ms)))),
        ]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(5.0, (timeout_ms / 1000.0) + 5.0),
        )
        stdout = (proc.stdout or "").strip()
        if not stdout:
            return {
                "ok": False,
                "error_code": "uia_probe_failed",
                "error": (proc.stderr or f"Empty output (exit {proc.returncode})").strip()[:400],
            }
        # Take last JSON line in case PowerShell emitted warnings earlier.
        last_line = stdout.splitlines()[-1]
        data = json.loads(last_line)
        if not isinstance(data, dict):
            return {
                "ok": False,
                "error_code": "uia_probe_failed",
                "error": "Unexpected non-object JSON output from UIA probe",
            }
        return data
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "error_code": "uia_probe_timeout",
            "error": f"UIAutomationClient probe exceeded timeout ({timeout_ms} ms)",
        }
    except Exception as exc:
        return {
            "ok": False,
            "error_code": "uia_probe_failed",
            "error": str(exc),
        }
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
