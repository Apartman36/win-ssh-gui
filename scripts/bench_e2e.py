#!/usr/bin/env python3
"""Deterministic End-to-End Functional + Performance + Leak Benchmark for win-ssh-gui.

Verifies ALL 14 MCP tools, CLI commands, security guardrails, and Win32 resource/handle
stability against a live compiled WinForms state-oracle application ("WinSshGui-E2E-Oracle")
that records actual GUI state mutations to disk so every assertion validates real UI changes.

Modes:
  --mode local            Run directly on Windows against an isolated listener port (default 18803)
  --mode ssh              Run non-destructive persistent-SSH vs one-shot CLI benchmark (default live config)
  --mode orchestrate-ssh  Run from Linux/macOS: stage repo to Windows temp dir via SSH, run --mode local
                          on Windows, clean up remote stage, then run --mode ssh from this host.
"""
import argparse
import base64
import ctypes
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def detect_repo_version(repo_root: Path) -> str:
    cli_path = repo_root / "cli" / "win-ssh-gui"
    if cli_path.is_file():
        m = re.search(r'^VERSION\s*=\s*"([^"]+)"', cli_path.read_text(encoding="utf-8"), re.MULTILINE)
        if m:
            return m.group(1)
    return "2.0.1"

ORACLE_APP_CS = r'''using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace WinSshGuiE2EOracle
{
    internal static class Native
    {
        [StructLayout(LayoutKind.Sequential)]
        public struct RECT { public int Left; public int Top; public int Right; public int Bottom; }

        [StructLayout(LayoutKind.Sequential)]
        public struct PROCESS_MEMORY_COUNTERS_EX
        {
            public uint cb;
            public uint PageFaultCount;
            public UIntPtr PeakWorkingSetSize;
            public UIntPtr WorkingSetSize;
            public UIntPtr QuotaPeakPagedPoolUsage;
            public UIntPtr QuotaPagedPoolUsage;
            public UIntPtr QuotaPeakNonPagedPoolUsage;
            public UIntPtr QuotaNonPagedPoolUsage;
            public UIntPtr PagefileUsage;
            public UIntPtr PeakPagefileUsage;
            public UIntPtr PrivateUsage;
        }

        [DllImport("user32.dll")] public static extern bool SetProcessDpiAwarenessContext(IntPtr dpiFlag);
        [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
        [DllImport("user32.dll")] public static extern short GetAsyncKeyState(int vKey);
        [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
        [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);
        [DllImport("user32.dll")] public static extern uint GetGuiResources(IntPtr hProcess, uint uiFlags);
        [DllImport("user32.dll", CharSet = CharSet.Auto)] public static extern IntPtr SendMessage(IntPtr hWnd, uint Msg, IntPtr wParam, ref RECT lParam);
        [DllImport("kernel32.dll", SetLastError = true)] public static extern IntPtr OpenProcess(uint dwDesiredAccess, bool bInheritHandle, uint dwProcessId);
        [DllImport("kernel32.dll", SetLastError = true)] public static extern bool CloseHandle(IntPtr hObject);
        [DllImport("kernel32.dll", SetLastError = true)] public static extern bool GetProcessHandleCount(IntPtr hProcess, out uint pdwHandleCount);
        [DllImport("kernel32.dll", SetLastError = true)] public static extern bool K32GetProcessMemoryInfo(IntPtr Process, out PROCESS_MEMORY_COUNTERS_EX ppsmemCounters, uint cb);
        [DllImport("dwmapi.dll")] public static extern int DwmGetWindowAttribute(IntPtr hwnd, int dwAttribute, out RECT pvAttribute, int cbAttribute);

        public const uint TBM_GETTHUMBRECT = 0x0419;

        public static void EnableDpiAwareness()
        {
            try { if (!SetProcessDpiAwarenessContext(new IntPtr(-4))) SetProcessDPIAware(); }
            catch (Exception) { try { SetProcessDPIAware(); } catch (Exception) { } }
        }

        public static Dictionary<string, object> QueryProcessResources(int pid)
        {
            if (pid <= 0) return null;
            var d = new Dictionary<string, object>();
            d["pid"] = pid;
            IntPtr h = OpenProcess(0x0400u, false, unchecked((uint)pid));
            if (h == IntPtr.Zero) h = OpenProcess(0x1000u, false, unchecked((uint)pid));
            if (h != IntPtr.Zero)
            {
                try
                {
                    uint hc;
                    if (GetProcessHandleCount(h, out hc)) d["handles"] = (int)hc;
                    d["gdi_objects"] = (int)GetGuiResources(h, 0u);
                    d["user_objects"] = (int)GetGuiResources(h, 1u);
                    PROCESS_MEMORY_COUNTERS_EX pmc = new PROCESS_MEMORY_COUNTERS_EX();
                    pmc.cb = (uint)Marshal.SizeOf(typeof(PROCESS_MEMORY_COUNTERS_EX));
                    if (K32GetProcessMemoryInfo(h, out pmc, pmc.cb))
                    {
                        d["ram_mb"] = Math.Round(pmc.WorkingSetSize.ToUInt64() / (1024.0 * 1024.0), 2);
                        d["private_mb"] = Math.Round(pmc.PrivateUsage.ToUInt64() / (1024.0 * 1024.0), 2);
                    }
                }
                catch (Exception) { }
                finally { try { CloseHandle(h); } catch (Exception) { } }
            }
            try
            {
                using (Process pr = Process.GetProcessById(pid))
                {
                    d["threads"] = pr.Threads.Count;
                    if (!d.ContainsKey("handles")) d["handles"] = pr.HandleCount;
                    if (!d.ContainsKey("ram_mb")) d["ram_mb"] = Math.Round(pr.WorkingSet64 / (1024.0 * 1024.0), 2);
                    if (!d.ContainsKey("private_mb")) d["private_mb"] = Math.Round(pr.PrivateMemorySize64 / (1024.0 * 1024.0), 2);
                }
            }
            catch (Exception) { }
            return d;
        }
    }

    internal sealed class ObservableListBox : ListBox
    {
        public event EventHandler WheelScrolled;

        protected override void WndProc(ref Message m)
        {
            base.WndProc(ref m);
            if (m.Msg == 0x020A || m.Msg == 0x0115)
            {
                EventHandler h = WheelScrolled;
                if (h != null) h(this, EventArgs.Empty);
            }
        }
    }

    internal sealed class OracleForm : Form
    {
        private readonly string _stateFile;
        private readonly int _watchPid;
        private readonly JavaScriptSerializer _json = new JavaScriptSerializer();
        private readonly Stopwatch _sw = Stopwatch.StartNew();
        private readonly UTF8Encoding _utf8 = new UTF8Encoding(false);

        private readonly Label _lblClicks;
        private readonly Button _btnClick;
        private readonly Button _btnPulse;
        private readonly Label _lblPulse;
        private readonly Panel _pulsePanel;
        private readonly TextBox _txtInput;
        private readonly TextBox _txtPassword;
        private readonly Label _lblSlider;
        private readonly TrackBar _slider;
        private readonly ObservableListBox _listBox;
        private readonly Timer _pollTimer;
        private readonly Timer _pulseTimer;

        private int _clicks = 0;
        private int _enterCount = 0;
        private int _sliderChanges = 0;
        private int _sliderMouseDowns = 0;
        private int _sliderMouseUps = 0;
        private int _listWheelEvents = 0;
        private int _pulseCount = 0;
        private bool _pulseYellow = false;
        private bool _closing = false;
        private long _seq = 0;

        public OracleForm(string stateFile, int watchPid)
        {
            _stateFile = stateFile;
            _watchPid = watchPid;

            Text = "WinSshGui-E2E-Oracle";
            Name = "WinSshGuiE2EOracleForm";
            StartPosition = FormStartPosition.Manual;
            AutoScaleMode = AutoScaleMode.None;
            Location = new Point(120, 100);
            Size = new Size(760, 560);
            MinimumSize = new Size(500, 420);
            FormBorderStyle = FormBorderStyle.Sizable;
            BackColor = Color.FromArgb(245, 247, 250);
            Font = new Font("Segoe UI", 10f, FontStyle.Regular, GraphicsUnit.Point);

            _lblClicks = new Label
            {
                Name = "OracleClicksLabel",
                Text = "Clicks: 0",
                Location = new Point(20, 14),
                Size = new Size(180, 26),
                AutoSize = false
            };

            _lblPulse = new Label
            {
                Name = "OraclePulseLabel",
                AccessibleName = "OraclePulseLabel",
                Text = "Pulse: 0",
                Location = new Point(400, 14),
                Size = new Size(180, 26),
                AutoSize = false
            };

            _btnClick = new Button
            {
                Name = "OracleBtn",
                AccessibleName = "OracleBtn",
                Text = "OracleBtn",
                Location = new Point(20, 46),
                Size = new Size(165, 42),
                UseVisualStyleBackColor = true
            };
            _btnClick.Click += OnOracleBtnClick;

            _btnPulse = new Button
            {
                Name = "OraclePulseBtn",
                AccessibleName = "OraclePulseBtn",
                Text = "OraclePulseBtn",
                Location = new Point(205, 46),
                Size = new Size(165, 42),
                UseVisualStyleBackColor = true
            };
            _btnPulse.Click += OnPulseBtnClick;

            _pulsePanel = new Panel
            {
                Name = "OraclePulsePanel",
                AccessibleName = "OraclePulsePanel",
                Location = new Point(400, 50),
                Size = new Size(310, 210),
                BackColor = Color.Black,
                BorderStyle = BorderStyle.FixedSingle
            };

            Label lblInput = new Label
            {
                Name = "OracleInputCaption",
                Text = "OracleInput:",
                Location = new Point(20, 102),
                Size = new Size(140, 22)
            };

            _txtInput = new TextBox
            {
                Name = "OracleInput",
                AccessibleName = "OracleInput",
                Location = new Point(20, 126),
                Size = new Size(350, 28),
                MaxLength = 4096
            };
            _txtInput.TextChanged += OnInputChanged;
            _txtInput.KeyDown += OnInputKeyDown;

            Label lblPass = new Label
            {
                Name = "OraclePasswordCaption",
                Text = "OraclePassword:",
                Location = new Point(20, 166),
                Size = new Size(160, 22)
            };

            _txtPassword = new TextBox
            {
                Name = "OraclePassword",
                AccessibleName = "OraclePassword",
                UseSystemPasswordChar = true,
                Text = "TopSecret123",
                Location = new Point(20, 190),
                Size = new Size(350, 28)
            };

            _lblSlider = new Label
            {
                Name = "OracleSliderLabel",
                AccessibleName = "OracleSliderLabel",
                Text = "Slider: 10",
                Location = new Point(20, 232),
                Size = new Size(180, 22)
            };

            _slider = new TrackBar
            {
                Name = "OracleSlider",
                AccessibleName = "OracleSlider",
                Minimum = 0,
                Maximum = 100,
                Value = 10,
                TickStyle = TickStyle.None,
                AutoSize = false,
                LargeChange = 10,
                SmallChange = 1,
                Location = new Point(20, 258),
                Size = new Size(350, 34)
            };
            _slider.ValueChanged += OnSliderChanged;
            _slider.MouseDown += OnSliderMouseDown;
            _slider.MouseUp += OnSliderMouseUp;

            _listBox = new ObservableListBox
            {
                Name = "OracleList",
                AccessibleName = "OracleList",
                Location = new Point(20, 318),
                Size = new Size(350, 185),
                IntegralHeight = false
            };
            for (int i = 0; i < 50; i++)
            {
                _listBox.Items.Add("Item " + i.ToString("D2"));
            }
            _listBox.WheelScrolled += OnListScrolled;

            Controls.Add(_lblClicks);
            Controls.Add(_lblPulse);
            Controls.Add(_btnClick);
            Controls.Add(_btnPulse);
            Controls.Add(_pulsePanel);
            Controls.Add(lblInput);
            Controls.Add(_txtInput);
            Controls.Add(lblPass);
            Controls.Add(_txtPassword);
            Controls.Add(_lblSlider);
            Controls.Add(_slider);
            Controls.Add(_listBox);

            _pulseTimer = new Timer { Interval = 450 };
            _pulseTimer.Tick += OnPulseTimerTick;

            _pollTimer = new Timer { Interval = 100 };
            _pollTimer.Tick += OnPollTick;

            Shown += OnFormShown;
            Move += OnBoundsMutated;
            Resize += OnBoundsMutated;
            Activated += OnBoundsMutated;
            Deactivate += OnBoundsMutated;
            FormClosing += OnFormClosing;
            FormClosed += OnFormClosed;
        }

        private void OnFormShown(object sender, EventArgs e)
        {
            WriteState();
            _pollTimer.Start();
        }

        private void OnBoundsMutated(object sender, EventArgs e) { WriteState(); }

        private void OnOracleBtnClick(object sender, EventArgs e)
        {
            _clicks++;
            _lblClicks.Text = "Clicks: " + _clicks;
            WriteState();
        }

        private void OnPulseBtnClick(object sender, EventArgs e)
        {
            _pulseTimer.Stop();
            _pulseTimer.Start();
            WriteState();
        }

        private void OnPulseTimerTick(object sender, EventArgs e)
        {
            _pulseTimer.Stop();
            _pulseYellow = !_pulseYellow;
            _pulseCount++;
            _pulsePanel.BackColor = _pulseYellow ? Color.Yellow : Color.Black;
            _lblPulse.Text = "Pulse: " + _pulseCount;
            _pulsePanel.Refresh();
            WriteState();
        }

        private void OnInputChanged(object sender, EventArgs e) { WriteState(); }

        private void OnInputKeyDown(object sender, KeyEventArgs e)
        {
            if (e.KeyCode == Keys.Enter)
            {
                _enterCount++;
                e.SuppressKeyPress = true;
                WriteState();
            }
        }

        private void OnSliderChanged(object sender, EventArgs e)
        {
            _sliderChanges++;
            _lblSlider.Text = "Slider: " + _slider.Value;
            WriteState();
        }

        private void OnSliderMouseDown(object sender, MouseEventArgs e)
        {
            _sliderMouseDowns++;
            WriteState();
        }

        private void OnSliderMouseUp(object sender, MouseEventArgs e)
        {
            _sliderMouseUps++;
            WriteState();
        }

        private void OnListScrolled(object sender, EventArgs e)
        {
            _listWheelEvents++;
            WriteState();
        }

        private void OnPollTick(object sender, EventArgs e) { WriteState(); }

        private void OnFormClosing(object sender, FormClosingEventArgs e)
        {
            _closing = true;
            _pollTimer.Stop();
            _pulseTimer.Stop();
            WriteClosedMarker();
        }

        private void OnFormClosed(object sender, FormClosedEventArgs e)
        {
            _closing = true;
            _pollTimer.Stop();
            _pulseTimer.Stop();
            WriteClosedMarker();
        }

        private void WriteClosedMarker()
        {
            if (string.IsNullOrEmpty(_stateFile)) return;
            try
            {
                _seq++;
                var state = new Dictionary<string, object>
                {
                    {"seq", _seq},
                    {"pid", Process.GetCurrentProcess().Id},
                    {"title", "WinSshGui-E2E-Oracle"},
                    {"closed", true},
                    {"clicks", _clicks},
                    {"elapsed_ms", _sw.ElapsedMilliseconds}
                };
                string jsonStr = _json.Serialize(state);
                string tmp = _stateFile + ".tmp";
                File.WriteAllText(tmp, jsonStr, _utf8);
                File.Copy(tmp, _stateFile, true);
            }
            catch (Exception) { }
        }

        private int[] GetSliderThumbCenterScreen()
        {
            try
            {
                Native.RECT tr = new Native.RECT();
                Native.SendMessage(_slider.Handle, Native.TBM_GETTHUMBRECT, IntPtr.Zero, ref tr);
                Point pt = _slider.PointToScreen(new Point((tr.Left + tr.Right) / 2, (tr.Top + tr.Bottom) / 2));
                return new int[] { pt.X, pt.Y };
            }
            catch (Exception) { return null; }
        }

        private int[] GetDwmRect()
        {
            Native.RECT r = new Native.RECT();
            try
            {
                if (Native.DwmGetWindowAttribute(Handle, 9, out r, Marshal.SizeOf(typeof(Native.RECT))) == 0 && r.Right > r.Left)
                    return new int[] { r.Left, r.Top, r.Right - r.Left, r.Bottom - r.Top };
            }
            catch (Exception) { }
            if (Native.GetWindowRect(Handle, out r))
                return new int[] { r.Left, r.Top, r.Right - r.Left, r.Bottom - r.Top };
            return new int[] { Bounds.X, Bounds.Y, Bounds.Width, Bounds.Height };
        }

        private void WriteState() { WriteState(false); }

        private void WriteState(bool closed)
        {
            if (string.IsNullOrEmpty(_stateFile) || _closing) return;
            try
            {
                _seq++;
                bool isFg = (!closed && IsHandleCreated && Native.GetForegroundWindow() == Handle);
                bool lmbDown = (Native.GetAsyncKeyState(0x01) & 0x8000) != 0;
                var state = new Dictionary<string, object>
                {
                    {"seq", _seq},
                    {"pid", Process.GetCurrentProcess().Id},
                    {"hwnd", IsHandleCreated ? Handle.ToInt64() : 0L},
                    {"title", Text},
                    {"closed", closed},
                    {"focused", isFg},
                    {"window_state", WindowState.ToString()},
                    {"form_bounds", new int[] { Bounds.X, Bounds.Y, Bounds.Width, Bounds.Height }},
                    {"dwm_rect", IsHandleCreated ? GetDwmRect() : new int[] { Bounds.X, Bounds.Y, Bounds.Width, Bounds.Height }},
                    {"clicks", _clicks},
                    {"input_text", _txtInput.Text},
                    {"input_len", _txtInput.Text.Length},
                    {"enter_count", _enterCount},
                    {"slider_value", _slider.Value},
                    {"slider_changes", _sliderChanges},
                    {"slider_mouse_downs", _sliderMouseDowns},
                    {"slider_mouse_ups", _sliderMouseUps},
                    {"slider_thumb_center", IsHandleCreated ? GetSliderThumbCenterScreen() : null},
                    {"list_top_index", _listBox.TopIndex},
                    {"list_wheel_events", _listWheelEvents},
                    {"pulse_count", _pulseCount},
                    {"pulse_color", _pulseYellow ? "yellow" : "black"},
                    {"left_mouse_down", lmbDown},
                    {"elapsed_ms", _sw.ElapsedMilliseconds}
                };
                if (_watchPid > 0)
                {
                    state["listener_stats"] = Native.QueryProcessResources(_watchPid);
                }

                string jsonStr = _json.Serialize(state);
                string tmp = _stateFile + ".tmp";
                File.WriteAllText(tmp, jsonStr, _utf8);
                File.Copy(tmp, _stateFile, true);
            }
            catch (Exception) { }
        }
    }

    internal static class Program
    {
        [STAThread]
        public static void Main(string[] args)
        {
            Native.EnableDpiAwareness();
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            string stateFile = "";
            int watchPid = 0;
            for (int i = 0; i < args.Length; i++)
            {
                if (args[i] == "--state-file" && i + 1 < args.Length) stateFile = args[++i];
                else if (args[i] == "--watch-pid" && i + 1 < args.Length) int.TryParse(args[++i], out watchPid);
            }
            Application.Run(new OracleForm(stateFile, watchPid));
        }
    }
}
'''


def percentile(values: list, p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    if len(s) == 1:
        return round(float(s[0]), 2)
    idx = (len(s) - 1) * (p / 100.0)
    lo = int(idx)
    hi = min(len(s) - 1, lo + 1)
    frac = idx - lo
    return round(float(s[lo] + (s[hi] - s[lo]) * frac), 2)


def summarize_latencies(values: list) -> dict:
    if not values:
        return {"count": 0, "min_ms": 0.0, "p50_ms": 0.0, "p95_ms": 0.0, "max_ms": 0.0}
    return {
        "count": len(values),
        "min_ms": round(float(min(values)), 2),
        "p50_ms": percentile(values, 50),
        "p95_ms": percentile(values, 95),
        "max_ms": round(float(max(values)), 2),
    }


def _find_csc() -> tuple:
    windir = Path(os.environ.get("WINDIR", r"C:\Windows"))
    for arch in ("Framework64", "Framework"):
        csc = windir / "Microsoft.NET" / arch / "v4.0.30319" / "csc.exe"
        if csc.is_file():
            return csc, csc.parent / "WPF"
    raise RuntimeError("csc.exe (.NET Framework 4.x) not found")


def _get_windows_session_id() -> int:
    if os.name != "nt":
        return -1
    sid = ctypes.c_uint32(0)
    ok = ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(sid))
    return int(sid.value) if ok else -1


def _run_powershell(script: str, timeout: int = 20) -> subprocess.CompletedProcess:
    enc = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    return subprocess.run(
        ["powershell", "-NoProfile", "-EncodedCommand", enc],
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _start_interactive_windows_process(exe_path: Path, arg_str: str, task_name: str, session_id: int) -> tuple:
    """Launch a GUI process in interactive Session 1 (directly if already interactive, else via Scheduled Task)."""
    if session_id != 0:
        cmd = [str(exe_path)]
        if arg_str:
            # Split simple args cleanly
            import shlex
            cmd += shlex.split(arg_str, posix=False)
            cmd = [c.strip('"') for c in cmd]
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return proc, False

    exe_ps = str(exe_path).replace("'", "''")
    arg_ps = arg_str.replace("'", "''")
    task_ps = task_name.replace("'", "''")
    ps = f"""
$ErrorActionPreference = 'Stop'
$act = New-ScheduledTaskAction -Execute '{exe_ps}' -Argument '{arg_ps}'
$trg = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$prn = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
$set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName '{task_ps}' -Action $act -Trigger $trg -Principal $prn -Settings $set -Force | Out-Null
Start-ScheduledTask -TaskName '{task_ps}'
"""
    res = _run_powershell(ps, timeout=20)
    if res.returncode != 0:
        raise RuntimeError(f"Failed to start interactive task {task_name}: {res.stderr or res.stdout}")
    return None, True


def _unregister_task(task_name: str) -> None:
    if os.name != "nt":
        return
    task_ps = task_name.replace("'", "''")
    try:
        _run_powershell(f"Unregister-ScheduledTask -TaskName '{task_ps}' -Confirm:$false -ErrorAction SilentlyContinue", timeout=15)
    except Exception:
        pass


def _stop_process_by_pid(pid: int) -> None:
    if os.name != "nt" or not pid or pid <= 0:
        return
    try:
        subprocess.run(["taskkill", "/PID", str(int(pid)), "/F"], capture_output=True, timeout=10)
    except Exception:
        pass


def _stop_process_by_path(exe_path: Path) -> None:
    if os.name != "nt":
        return
    p_ps = str(exe_path).replace("'", "''")
    try:
        _run_powershell(f"Get-Process | Where-Object {{ $_.Path -eq '{p_ps}' }} | Stop-Process -Force -ErrorAction SilentlyContinue", timeout=10)
    except Exception:
        pass


def _read_oracle_state(state_file: Path, min_seq: int = 0, wait_s: float = 0.0) -> dict:
    deadline = time.monotonic() + max(0.0, wait_s)
    last = None
    while True:
        if state_file.is_file():
            for _ in range(8):
                try:
                    raw = state_file.read_text(encoding="utf-8-sig")
                    if raw.strip():
                        data = json.loads(raw)
                        last = data
                        if data.get("seq", 0) >= min_seq:
                            return data
                        break
                except Exception:
                    time.sleep(0.02)
        if time.monotonic() >= deadline:
            if last is not None:
                return last
            raise TimeoutError(f"Oracle state file not ready: {state_file}")
        time.sleep(0.04)


def _wait_oracle_cond(state_file: Path, predicate, timeout_s: float = 2.0) -> dict:
    deadline = time.monotonic() + timeout_s
    last = {}
    while True:
        try:
            last = _read_oracle_state(state_file)
            if predicate(last):
                return last
        except Exception:
            pass
        if time.monotonic() >= deadline:
            return last
        time.sleep(0.05)


def _tcp_raw_exchange(port: int, lines: list, timeout: float = 5.0) -> list:
    out = []
    with socket.create_connection(("127.0.0.1", int(port)), timeout=timeout) as sock:
        sock.settimeout(timeout)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        buf = bytearray()
        for obj in lines:
            raw = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
            sock.sendall(raw)
            while True:
                nl = buf.find(b"\n")
                if nl >= 0:
                    line = bytes(buf[:nl]).decode("utf-8", errors="replace").strip()
                    del buf[:nl + 1]
                    out.append(json.loads(line))
                    break
                chunk = sock.recv(65536)
                if not chunk:
                    if buf:
                        out.append(json.loads(buf.decode("utf-8", errors="replace").strip()))
                    return out
                buf.extend(chunk)
    return out


class McpJsonRpcClient:
    """Real persistent stdio JSON-RPC 2.0 client for mcp/win_ssh_gui_mcp.py."""

    def __init__(self, mcp_path: Path, args: list, env: dict = None):
        cmd = [sys.executable, str(mcp_path)] + list(args)
        run_env = os.environ.copy()
        run_env["PYTHONUNBUFFERED"] = "1"
        if env:
            run_env.update(env)
        self.proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=run_env,
        )
        self._req_id = 0

    def notify(self, method: str, params: dict = None) -> None:
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()

    def request(self, method: str, params: dict = None) -> tuple:
        self._req_id += 1
        rid = self._req_id
        msg = {"jsonrpc": "2.0", "id": rid, "method": method}
        if params is not None:
            msg["params"] = params
        assert self.proc.stdin is not None and self.proc.stdout is not None
        t0 = time.perf_counter()
        self.proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        if not line:
            err = self.proc.stderr.read() if self.proc.stderr else ""
            raise RuntimeError(f"MCP server closed stdout unexpectedly (rc={self.proc.poll()}): {err.strip()}")
        resp = json.loads(line)
        if resp.get("id") != rid:
            raise RuntimeError(f"JSON-RPC id mismatch: expected {rid}, got {resp.get('id')}")
        return dt_ms, resp

    def call_tool(self, name: str, arguments: dict = None) -> tuple:
        dt_ms, rpc = self.request("tools/call", {"name": name, "arguments": arguments if arguments is not None else {}})
        res = rpc.get("result")
        if not isinstance(res, dict):
            return dt_ms, False, {"ok": False, "rpc_error": rpc.get("error")}, None, rpc
        if "structuredContent" in res:
            raise AssertionError(f"Tool {name} unexpectedly returned structuredContent")
        content = res.get("content") or []
        meta = {}
        img = None
        if content and content[0].get("type") == "text":
            try:
                meta = json.loads(content[0]["text"])
            except Exception:
                meta = {"raw_text": content[0].get("text")}
        for blk in content[1:]:
            if blk.get("type") == "image":
                img = blk
                break
        ok = not bool(res.get("isError"))
        return dt_ms, ok, meta, img, rpc

    def close(self) -> None:
        if self.proc is None:
            return
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
        except Exception:
            pass
        try:
            self.proc.wait(timeout=3.0)
        except Exception:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=2.0)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
        for s in (self.proc.stdout, self.proc.stderr):
            if s is not None:
                try:
                    s.close()
                except Exception:
                    pass
        self.proc = None


class BenchRecorder:
    def __init__(self):
        self.checks = []

    def record(self, check_id: str, tool: str, passed: bool, elapsed_ms: float = 0.0, details: dict = None, error: str = "") -> bool:
        entry = {
            "id": check_id,
            "tool": tool,
            "status": "PASS" if passed else "FAIL",
            "elapsed_ms": round(float(elapsed_ms), 2),
            "details": details or {},
        }
        if error:
            entry["error"] = error
        self.checks.append(entry)
        tag = "PASS" if passed else "FAIL"
        msg = f"[{tag}] {check_id} ({tool}) {entry['elapsed_ms']:.1f}ms"
        if error:
            msg += f" :: {error}"
        print(msg, flush=True)
        return passed


def run_cli_cmd(cli_path: Path, args: list, timeout: int = 25) -> tuple:
    t0 = time.perf_counter()
    p = subprocess.run(
        [sys.executable, str(cli_path)] + args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    try:
        data = json.loads(p.stdout)
    except Exception:
        data = {"ok": False, "rc": p.returncode, "stdout": p.stdout.strip()[:400], "stderr": p.stderr.strip()[:400]}
    return dt_ms, p.returncode, data


def run_local_suite(gui_port: int, repo_root: Path, expected_version: str = "") -> dict:
    if os.name != "nt":
        raise RuntimeError("--mode local must run directly on Windows")

    expected_version = expected_version or detect_repo_version(repo_root)
    cli_path = repo_root / "cli" / "win-ssh-gui"
    mcp_path = repo_root / "mcp" / "win_ssh_gui_mcp.py"
    cs_path = repo_root / "windows" / "win-ssh-gui.cs"

    rec = BenchRecorder()
    session_id = _get_windows_session_id()
    # Avoid tempfile.mkdtemp()'s 0o700 SDDL on Windows (when launched from elevated SSH,
    # 0o700 strips User access for RunLevel Limited interactive Scheduled Tasks -> 0x80070005).
    tmpdir = Path(tempfile.gettempdir()) / f"wsg-e2e-p{gui_port}-{os.getpid()}-{int(time.time() * 1000)}"
    tmpdir.mkdir(parents=True, exist_ok=True)
    listener_exe = tmpdir / f"win-ssh-gui-e2e-{gui_port}.exe"
    token_file = tmpdir / "e2e.token"
    oracle_cs = tmpdir / "OracleApp.cs"
    oracle_exe = tmpdir / "OracleApp.exe"
    oracle_state_file = tmpdir / "oracle_state.json"

    listener_task = f"WinSshGuiE2EBenchListener{gui_port}"
    oracle_task = f"WinSshGuiE2EBenchOracle{gui_port}"
    created_listener_task = False
    created_oracle_task = False
    listener_proc = None
    oracle_proc = None
    listener_pid = 0
    oracle_pid = 0
    orig_clipboard = None
    mcp = None
    mcp_policy = None

    results = {
        "mode": "local",
        "expected_version": expected_version,
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "python": platform.python_version(),
        "os": platform.platform(),
        "runner_session_id": session_id,
        "gui_port": gui_port,
        "build": {},
        "latencies": {},
        "resources": {},
        "checks": [],
    }

    try:
        # 1. Compile C# listener with /warn:4
        csc, wpf = _find_csc()
        t0 = time.perf_counter()
        c1 = subprocess.run(
            [
                str(csc), "/nologo", "/warn:4", "/optimize", "/target:winexe",
                f"/out:{listener_exe}",
                "/r:System.Windows.Forms.dll", "/r:System.Drawing.dll", "/r:System.Web.Extensions.dll",
                f"/r:{wpf / 'UIAutomationClient.dll'}",
                f"/r:{wpf / 'UIAutomationTypes.dll'}",
                f"/r:{wpf / 'WindowsBase.dll'}",
                str(cs_path),
            ],
            capture_output=True, text=True, timeout=40,
        )
        build_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        exe_bytes = listener_exe.stat().st_size if listener_exe.is_file() else 0
        c1_out = (c1.stdout + "\n" + c1.stderr).strip()
        results["build"]["listener"] = {
            "rc": c1.returncode,
            "warnings_or_output": c1_out,
            "exe_bytes": exe_bytes,
            "build_ms": build_ms,
        }
        rec.record(
            "build_listener", "build",
            c1.returncode == 0 and c1_out == "" and 0 < exe_bytes < 65536,
            build_ms,
            {"exe_bytes": exe_bytes, "output": c1_out},
            "" if (c1.returncode == 0 and c1_out == "" and exe_bytes < 65536) else f"rc={c1.returncode} bytes={exe_bytes} out={c1_out}",
        )
        if c1.returncode != 0:
            raise RuntimeError(f"Listener build failed: {c1_out}")

        # 2. Compile OracleApp.cs
        oracle_cs.write_text(ORACLE_APP_CS, encoding="utf-8")
        t0 = time.perf_counter()
        c2 = subprocess.run(
            [
                str(csc), "/nologo", "/warn:4", "/optimize", "/target:winexe",
                f"/out:{oracle_exe}",
                "/r:System.Windows.Forms.dll", "/r:System.Drawing.dll", "/r:System.Web.Extensions.dll",
                str(oracle_cs),
            ],
            capture_output=True, text=True, timeout=40,
        )
        o_build_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        c2_out = (c2.stdout + "\n" + c2.stderr).strip()
        results["build"]["oracle"] = {
            "rc": c2.returncode,
            "warnings_or_output": c2_out,
            "exe_bytes": oracle_exe.stat().st_size if oracle_exe.is_file() else 0,
            "build_ms": o_build_ms,
        }
        rec.record(
            "build_oracle", "build",
            c2.returncode == 0 and c2_out == "",
            o_build_ms,
            results["build"]["oracle"],
            "" if (c2.returncode == 0 and c2_out == "") else f"rc={c2.returncode} out={c2_out}",
        )
        if c2.returncode != 0:
            raise RuntimeError(f"Oracle build failed: {c2_out}")

        # 3. Start isolated listener on gui_port in interactive Session 1
        listener_proc, created_listener_task = _start_interactive_windows_process(
            listener_exe,
            f'--port {gui_port} --token-file "{token_file}"',
            listener_task,
            session_id,
        )
        deadline = time.monotonic() + 25.0
        while time.monotonic() < deadline:
            if token_file.is_file() and token_file.stat().st_size >= 16:
                try:
                    with socket.create_connection(("127.0.0.1", gui_port), timeout=0.2):
                        break
                except OSError:
                    pass
            time.sleep(0.15)
        if not token_file.is_file():
            diag = ""
            if created_listener_task:
                d_res = _run_powershell(
                    f"$t=Get-ScheduledTask -TaskName '{listener_task}' -ErrorAction SilentlyContinue; "
                    f"$i=Get-ScheduledTaskInfo -TaskName '{listener_task}' -ErrorAction SilentlyContinue; "
                    f"Write-Output ('task_state=' + $t.State + ' last_res=' + $i.LastTaskResult + ' exe_exists=' + (Test-Path '{listener_exe}'))",
                    timeout=10,
                )
                diag = f" [{d_res.stdout.strip()} {d_res.stderr.strip()}]"
            raise RuntimeError(f"Isolated listener did not write token file {token_file}{diag}")
        token_str = token_file.read_text(encoding="utf-8-sig").strip()

        # 4. Launch persistent real MCP stdio JSON-RPC server
        mcp = McpJsonRpcClient(
            mcp_path,
            ["--local", "--gui-port", str(gui_port), "--token-file", str(token_file)],
        )
        init_ms, init_resp = mcp.request("initialize", {"protocolVersion": "2025-03-26", "clientInfo": {"name": "bench_e2e", "version": "1.0"}})
        mcp.notify("notifications/initialized")
        list_ms, list_resp = mcp.request("tools/list")
        tools_list = (list_resp.get("result") or {}).get("tools") or []
        tool_names = [t["name"] for t in tools_list]
        rec.record(
            "mcp_handshake_14_tools", "mcp_protocol",
            (init_resp.get("result") or {}).get("serverInfo", {}).get("version") == expected_version
            and (init_resp.get("result") or {}).get("protocolVersion") == "2025-03-26"
            and len(tools_list) == 14
            and all(isinstance(t.get("annotations"), dict) for t in tools_list),
            init_ms + list_ms,
            {"tool_count": len(tools_list), "tools": tool_names, "serverInfo": (init_resp.get("result") or {}).get("serverInfo")},
        )

        # Initial ping to get listener PID and save original clipboard
        _, ok_p0, p0_meta, _, _ = mcp.call_tool("win_gui_ping")
        if not ok_p0:
            raise RuntimeError(f"Initial ping failed: {p0_meta}")
        listener_pid = int(p0_meta.get("pid", 0))
        if p0_meta.get("locked"):
            raise RuntimeError("Windows desktop is locked — cannot run GUI benchmark")

        _, ok_cb0, cb0_meta, _, _ = mcp.call_tool("win_gui_clipboard", {"mode": "get"})
        if ok_cb0 and isinstance(cb0_meta.get("text"), str):
            orig_clipboard = cb0_meta["text"]

        # 5. Start OracleApp in interactive Session 1 watching listener_pid
        oracle_proc, created_oracle_task = _start_interactive_windows_process(
            oracle_exe,
            f'--state-file "{oracle_state_file}" --watch-pid {listener_pid}',
            oracle_task,
            session_id,
        )
        oracle0 = _read_oracle_state(oracle_state_file, min_seq=1, wait_s=20.0)
        oracle_pid = int(oracle0.get("pid", 0))
        results["resources"]["before_all"] = dict(oracle0.get("listener_stats") or {})
        results["resources"]["before_all"]["ping_ram_mb"] = p0_meta.get("ram_mb")

        # =====================================================================
        # TOOL 1: win_gui_ping (10 iterations)
        # =====================================================================
        ping_times = []
        ping_execs = []
        ping_ok_all = True
        last_ping = {}
        for _ in range(10):
            dt, ok, meta, _, _ = mcp.call_tool("win_gui_ping")
            ping_times.append(dt)
            ping_execs.append(meta.get("exec_ms", 0))
            last_ping = meta
            if not (ok and meta.get("version") == expected_version and meta.get("port") == gui_port and meta.get("is_active_console") is True and len(str(meta.get("layout_hash", ""))) == 12):
                ping_ok_all = False
        results["latencies"]["win_gui_ping"] = summarize_latencies(ping_times)
        results["latencies"]["win_gui_ping"]["win_exec_ms_p50"] = percentile(ping_execs, 50)
        rec.record(
            "tool_01_ping_10x", "win_gui_ping", ping_ok_all,
            results["latencies"]["win_gui_ping"]["p50_ms"],
            {"latency": results["latencies"]["win_gui_ping"], "sample": last_ping},
            "" if ping_ok_all else f"Ping assertion failed: {last_ping}",
        )

        # =====================================================================
        # TOOL 2: win_gui_status (5 iterations)
        # =====================================================================
        status_times = []
        status_execs = []
        status_ok = True
        oracle_win = None
        visible_procs = []
        ghost_clutter = []
        ghost_names = {"textinputhost", "applicationframehost", "searchhost", "shellexperiencehost", "startmenuexperiencehost"}
        for _ in range(5):
            dt, ok, meta, _, _ = mcp.call_tool("win_gui_status")
            status_times.append(dt)
            status_execs.append(meta.get("exec_ms", 0))
            wins = meta.get("windows") or []
            visible_procs = [f"{w.get('process')}:{w.get('title', '')[:30]}" for w in wins]
            found = [w for w in wins if "WinSshGui-E2E-Oracle" in str(w.get("title", ""))]
            if not (ok and found and len(found[0].get("rect") or []) == 4 and found[0]["rect"][2] > 100 and found[0]["rect"][3] > 100):
                status_ok = False
            else:
                oracle_win = found[0]
            ghost_clutter = [w for w in wins if str(w.get("process", "")).lower() in ghost_names and w.get("minimized") is False and (w.get("title") in ("Windows Input Experience", "Settings", "") or str(w.get("process", "")).lower() == "textinputhost")]
        results["latencies"]["win_gui_status"] = summarize_latencies(status_times)
        results["latencies"]["win_gui_status"]["win_exec_ms_p50"] = percentile(status_execs, 50)
        rec.record(
            "tool_02_status_5x", "win_gui_status",
            status_ok and len(ghost_clutter) == 0,
            results["latencies"]["win_gui_status"]["p50_ms"],
            {"latency": results["latencies"]["win_gui_status"], "oracle_win": oracle_win, "window_count": len(visible_procs), "ghost_clutter": ghost_clutter, "windows": visible_procs},
            "" if (status_ok and len(ghost_clutter) == 0) else f"status_ok={status_ok} ghost={ghost_clutter}",
        )

        # =====================================================================
        # TOOL 3: win_gui_focus (focus, rect move/resize, minimize, restore)
        # =====================================================================
        dt_f1, ok_f1, f1_meta, _, _ = mcp.call_tool("win_gui_focus", {"query": "WinSshGui-E2E-Oracle", "state": "focus"})
        st_f1 = _wait_oracle_cond(oracle_state_file, lambda s: s.get("focused") is True, timeout_s=1.5)
        rec.record(
            "tool_03a_focus", "win_gui_focus",
            ok_f1 and f1_meta.get("focused_verified") is True and st_f1.get("focused") is True,
            dt_f1,
            {
                "focused_verified": f1_meta.get("focused_verified"),
                "oracle_focused": st_f1.get("focused"),
                "active_after": (f1_meta.get("screen") or {}).get("active_process"),
                "active_title_after": (f1_meta.get("screen") or {}).get("active_window"),
                "matched_count": f1_meta.get("matched_count"),
            },
            "" if (ok_f1 and f1_meta.get("focused_verified") is True and st_f1.get("focused") is True)
            else f"focused_verified={f1_meta.get('focused_verified')} oracle_focused={st_f1.get('focused')} active_after={(f1_meta.get('screen') or {}).get('active_process')}",
        )

        target_rect = [200, 140, 820, 600]
        dt_f2, ok_f2, f2_meta, _, _ = mcp.call_tool("win_gui_focus", {"query": "WinSshGui-E2E-Oracle", "rect": target_rect})
        st_f2 = _wait_oracle_cond(oracle_state_file, lambda s: s.get("form_bounds") == target_rect, timeout_s=1.5)
        actual_bounds = st_f2.get("form_bounds")
        moved_ok = (
            ok_f2
            and isinstance(actual_bounds, list) and len(actual_bounds) == 4
            and abs(actual_bounds[0] - target_rect[0]) <= 2
            and abs(actual_bounds[1] - target_rect[1]) <= 2
            and abs(actual_bounds[2] - target_rect[2]) <= 2
            and abs(actual_bounds[3] - target_rect[3]) <= 2
        )
        rec.record(
            "tool_03b_focus_rect_move_resize", "win_gui_focus",
            moved_ok, dt_f2,
            {
                "target_rect": target_rect,
                "oracle_form_bounds": actual_bounds,
                "resp_rect": (f2_meta.get("focused") or {}).get("rect"),
                "focused_verified": f2_meta.get("focused_verified"),
            },
            "" if moved_ok else f"Expected {target_rect}, oracle got {actual_bounds}",
        )

        dt_f3, ok_f3, f3_meta, _, _ = mcp.call_tool("win_gui_focus", {"query": "WinSshGui-E2E-Oracle", "state": "minimize"})
        st_f3 = _wait_oracle_cond(oracle_state_file, lambda s: s.get("window_state") == "Minimized", timeout_s=1.5)
        min_ok = ok_f3 and (f3_meta.get("focused") or {}).get("minimized") is True and st_f3.get("window_state") == "Minimized"
        dt_f4, ok_f4, f4_meta, _, _ = mcp.call_tool("win_gui_focus", {"query": "WinSshGui-E2E-Oracle", "state": "restore"})
        st_f4 = _wait_oracle_cond(oracle_state_file, lambda s: s.get("window_state") == "Normal" and s.get("focused") is True, timeout_s=1.5)
        rest_ok = ok_f4 and (f4_meta.get("focused") or {}).get("minimized") is False and f4_meta.get("focused_verified") is True and st_f4.get("window_state") == "Normal"
        rec.record(
            "tool_03c_focus_minimize_restore", "win_gui_focus",
            min_ok and rest_ok, dt_f3 + dt_f4,
            {"minimized_oracle": st_f3.get("window_state"), "restored_oracle": st_f4.get("window_state"), "restored_focused": st_f4.get("focused")},
            "" if (min_ok and rest_ok) else f"min_ok={min_ok} rest_ok={rest_ok}",
        )

        # =====================================================================
        # TOOL 4: win_gui_shot (full, active_window, region PNG, if_changed_from, annotate)
        # =====================================================================
        dt_s1, ok_s1, s1_meta, s1_img, _ = mcp.call_tool("win_gui_shot", {"max_width": 1280, "quality": 82})
        s1_raw = base64.b64decode(s1_img["data"]) if s1_img else b""
        s1_orig_w = (s1_meta.get("shot_rect") or [0, 0, 0, 0])[2]
        s1_ok = (
            ok_s1 and s1_img is not None and s1_img.get("mimeType") == "image/jpeg"
            and s1_raw.startswith(b"\xff\xd8\xff")
            and len(s1_meta.get("shot_rect") or []) == 4
            and s1_orig_w > 0 and (s1_meta.get("shot_size") or [0])[0] == min(s1_orig_w, 1280)
            and len(str(s1_meta.get("frame_hash", ""))) == 16
        )
        results["latencies"]["win_gui_shot_full_1280"] = {"wall_ms": dt_s1, "win_exec_ms": s1_meta.get("exec_ms"), "bytes": len(s1_raw)}
        rec.record(
            "tool_04a_shot_full", "win_gui_shot", s1_ok, dt_s1,
            {"shot_rect": s1_meta.get("shot_rect"), "shot_size": s1_meta.get("shot_size"), "bytes": len(s1_raw), "frame_hash": s1_meta.get("frame_hash")},
            "" if s1_ok else f"Unexpected full shot response: {s1_meta}",
        )

        dt_s2, ok_s2, s2_meta, s2_img, _ = mcp.call_tool("win_gui_shot", {"active_window": True})
        s2_raw = base64.b64decode(s2_img["data"]) if s2_img else b""
        s2_rect = s2_meta.get("shot_rect") or [0, 0, 0, 0]
        s2_ok = (
            ok_s2 and s2_img is not None and s2_raw.startswith(b"\xff\xd8\xff")
            and abs(s2_rect[2] - 820) <= 24 and abs(s2_rect[3] - 600) <= 24
        )
        results["latencies"]["win_gui_shot_active_window"] = {"wall_ms": dt_s2, "win_exec_ms": s2_meta.get("exec_ms"), "bytes": len(s2_raw)}
        rec.record(
            "tool_04b_shot_active_window", "win_gui_shot", s2_ok, dt_s2,
            {"shot_rect": s2_rect, "bytes": len(s2_raw), "frame_hash": s2_meta.get("frame_hash")},
            "" if s2_ok else f"Unexpected active_window shot: {s2_meta}",
        )

        reg = [220, 160, 400, 300]
        dt_s3, ok_s3, s3_meta, s3_img, _ = mcp.call_tool("win_gui_shot", {"region": reg, "png": True, "max_width": 0})
        s3_raw = base64.b64decode(s3_img["data"]) if s3_img else b""
        s3_ok = (
            ok_s3 and s3_img is not None and s3_img.get("mimeType") == "image/png"
            and s3_raw.startswith(b"\x89PNG\r\n\x1a\n")
            and s3_meta.get("shot_rect") == reg and s3_meta.get("shot_size") == [400, 300]
        )
        rec.record(
            "tool_04c_shot_region_png", "win_gui_shot", s3_ok, dt_s3,
            {"shot_rect": s3_meta.get("shot_rect"), "shot_size": s3_meta.get("shot_size"), "bytes": len(s3_raw)},
            "" if s3_ok else f"Unexpected region PNG shot: {s3_meta}",
        )

        dt_s4, ok_s4, s4_meta, s4_img, _ = mcp.call_tool("win_gui_shot", {"active_window": True, "if_changed_from": s2_meta.get("frame_hash", "")})
        s4_ok = ok_s4 and s4_meta.get("unchanged") is True and s4_img is None
        results["latencies"]["win_gui_shot_if_changed_skip"] = {"wall_ms": dt_s4, "win_exec_ms": s4_meta.get("exec_ms")}
        rec.record(
            "tool_04d_shot_if_changed_from", "win_gui_shot", s4_ok, dt_s4,
            {"unchanged": s4_meta.get("unchanged"), "image_omitted": s4_img is None, "frame_hash": s4_meta.get("frame_hash")},
            "" if s4_ok else f"Expected unchanged=true & no image, got {s4_meta}",
        )

        dt_s5, ok_s5, s5_meta, s5_img, _ = mcp.call_tool("win_gui_shot", {"active_window": True, "annotate": True})
        s5_raw = base64.b64decode(s5_img["data"]) if s5_img else b""
        s5_elems = s5_meta.get("elements") or []
        annot_id = str(s5_meta.get("annotation_id") or "")
        annot_btn = next((e for e in s5_elems if e.get("name") == "OracleBtn" or e.get("id") == "OracleBtn"), None)
        annot_inp = next((e for e in s5_elems if e.get("name") == "OracleInput" or e.get("id") == "OracleInput"), None)
        s5_ok = (
            ok_s5 and s5_meta.get("annotated") is True and len(annot_id) >= 6
            and s5_img is not None and s5_raw.startswith(b"\xff\xd8\xff")
            and s5_raw != s2_raw
            and annot_btn is not None and int(annot_btn.get("index", 0)) >= 1
            and annot_inp is not None and int(annot_inp.get("index", 0)) >= 1
        )
        results["latencies"]["win_gui_shot_annotate"] = {"wall_ms": dt_s5, "win_exec_ms": s5_meta.get("exec_ms"), "elements": len(s5_elems)}
        rec.record(
            "tool_04e_shot_annotate_som", "win_gui_shot", s5_ok, dt_s5,
            {"annotation_id": annot_id, "element_count": len(s5_elems), "oracle_btn_index": annot_btn.get("index") if annot_btn else None, "oracle_inp_index": annot_inp.get("index") if annot_inp else None, "image_modified_by_badges": s5_raw != s2_raw},
            "" if s5_ok else f"Annotate failed: id={annot_id} btn={annot_btn} inp={annot_inp}",
        )

        # Capture post-warmup resource baseline (after JIT + GDI+ + UIA static init)
        time.sleep(0.15)
        st_warm = _read_oracle_state(oracle_state_file)
        _, _, pw_meta, _, _ = mcp.call_tool("win_gui_ping")
        results["resources"]["after_warmup"] = dict(st_warm.get("listener_stats") or {})
        results["resources"]["after_warmup"]["ping_ram_mb"] = pw_meta.get("ram_mb")

        # =====================================================================
        # TOOL 5: win_gui_uia + IsPassword Redaction (3 iterations)
        # =====================================================================
        uia_times = []
        uia_execs = []
        uia_meta = {}
        uia_ok_all = True
        for _ in range(3):
            dt, ok, meta, _, _ = mcp.call_tool("win_gui_uia", {"max": 100, "depth": 8, "timeout_ms": 2500})
            uia_times.append(dt)
            uia_execs.append(meta.get("exec_ms", 0))
            uia_meta = meta
            if not ok or meta.get("timed_out"):
                uia_ok_all = False
        elems = uia_meta.get("elements") or []
        el_btn = next((e for e in elems if e.get("id") == "OracleBtn" or e.get("name") == "OracleBtn"), None)
        el_inp = next((e for e in elems if e.get("id") == "OracleInput" or e.get("name") == "OracleInput"), None)
        el_sld = next((e for e in elems if e.get("id") == "OracleSlider" or e.get("name") == "OracleSlider"), None)
        el_pwd = next((e for e in elems if e.get("id") == "OraclePassword" or e.get("name") == "OraclePassword"), None)
        el_itm = next((e for e in elems if e.get("role") == "ListItem" and "Item 0" in str(e.get("name", ""))), None)
        uia_serialized = json.dumps(uia_meta, ensure_ascii=False)
        secret_leaked = "TopSecret123" in uia_serialized
        pwd_has_value = bool(el_pwd and el_pwd.get("value"))
        results["latencies"]["win_gui_uia"] = summarize_latencies(uia_times)
        results["latencies"]["win_gui_uia"]["win_exec_ms_p50"] = percentile(uia_execs, 50)
        uia_pass = (
            uia_ok_all and el_btn is not None and el_inp is not None and el_sld is not None
            and not secret_leaked and not pwd_has_value
        )
        rec.record(
            "tool_05_uia_and_password_redaction", "win_gui_uia", uia_pass,
            results["latencies"]["win_gui_uia"]["p50_ms"],
            {
                "latency": results["latencies"]["win_gui_uia"],
                "element_count": len(elems),
                "found_btn": bool(el_btn), "found_input": bool(el_inp), "found_slider": bool(el_sld),
                "found_password_control": bool(el_pwd), "found_list_item": bool(el_itm),
                "password_secret_leaked": secret_leaked,
                "password_value_field_present": pwd_has_value,
            },
            "" if uia_pass else f"btn={bool(el_btn)} inp={bool(el_inp)} sld={bool(el_sld)} secret_leaked={secret_leaked} pwd_val={pwd_has_value}",
        )

        # =====================================================================
        # TOOL 6 & 7: win_gui_click (coords) + win_gui_click_uia + win_gui_click(uia_index)
        # =====================================================================
        assert el_btn is not None and el_inp is not None and el_sld is not None
        btn_cx, btn_cy = el_btn["center"]
        inp_cx, inp_cy = el_inp["center"]

        st_pre_click = _read_oracle_state(oracle_state_file)
        assert st_pre_click["clicks"] == 0, f"Expected initial clicks=0, got {st_pre_click['clicks']}"

        # 6a. Coordinate click
        dt_c1, ok_c1, c1_meta, _, _ = mcp.call_tool("win_gui_click", {"x": btn_cx, "y": btn_cy, "wait_ms": 120})
        st_c1 = _wait_oracle_cond(oracle_state_file, lambda s: s.get("clicks") == 1, timeout_s=1.5)
        rec.record(
            "tool_06a_click_coords", "win_gui_click",
            ok_c1 and st_c1.get("clicks") == 1, dt_c1,
            {"clicked_xy": [btn_cx, btn_cy], "oracle_clicks": st_c1.get("clicks")},
            "" if (ok_c1 and st_c1.get("clicks") == 1) else f"ok={ok_c1} clicks={st_c1.get('clicks')}",
        )

        # 6b. win_gui_click_uia
        dt_c2, ok_c2, c2_meta, _, _ = mcp.call_tool("win_gui_click_uia", {"query": "OracleBtn", "role": "Button", "wait_ms": 120})
        st_c2 = _wait_oracle_cond(oracle_state_file, lambda s: s.get("clicks") == 2, timeout_s=1.5)
        rec.record(
            "tool_07_click_uia", "win_gui_click_uia",
            ok_c2 and st_c2.get("clicks") == 2 and (c2_meta.get("matched") or {}).get("name") == "OracleBtn",
            dt_c2,
            {"matched": c2_meta.get("matched"), "oracle_clicks": st_c2.get("clicks")},
            "" if (ok_c2 and st_c2.get("clicks") == 2) else f"ok={ok_c2} clicks={st_c2.get('clicks')} meta={c2_meta}",
        )

        # 6c. win_gui_click by uia_index + annotation_id (Set-of-Marks)
        dt_c3, ok_c3, c3_meta, _, _ = mcp.call_tool("win_gui_click", {"uia_index": int(annot_btn["index"]), "annotation_id": annot_id, "wait_ms": 120})
        st_c3 = _wait_oracle_cond(oracle_state_file, lambda s: s.get("clicks") == 3, timeout_s=1.5)
        rec.record(
            "tool_06b_click_uia_index", "win_gui_click",
            ok_c3 and st_c3.get("clicks") == 3, dt_c3,
            {"uia_index": annot_btn["index"], "annotation_id": annot_id, "oracle_clicks": st_c3.get("clicks")},
            "" if (ok_c3 and st_c3.get("clicks") == 3) else f"ok={ok_c3} clicks={st_c3.get('clicks')} meta={c3_meta}",
        )

        # Stale annotation_id guard check
        dt_c4, ok_c4, c4_meta, _, _ = mcp.call_tool("win_gui_click", {"uia_index": int(annot_btn["index"]), "annotation_id": "deadbeef", "wait_ms": 50})
        st_c4 = _read_oracle_state(oracle_state_file)
        rec.record(
            "sec_stale_annotation_id", "win_gui_click",
            (not ok_c4) and c4_meta.get("error_code") == "stale_element" and st_c4.get("clicks") == 3,
            dt_c4,
            {"error_code": c4_meta.get("error_code"), "oracle_clicks": st_c4.get("clicks")},
        )

        # =====================================================================
        # TOOL 8: win_gui_type (200-char Cyrillic+Latin batched, clear+press_enter, paste+clip preserve, emoji)
        # =====================================================================
        base_200 = f"Привет мир! Тест win-ssh-gui v{expected_version}: быстрая батчевая печать кириллицы и Latin 0123456789! Проверка точности каждого символа без потерь и переключения раскладки клавиатуры Windows 11 ABCXYZ_9876543210"
        text_200 = base_200[:200]
        assert len(text_200) == 200

        dt_t1, ok_t1, t1_meta, _, _ = mcp.call_tool("win_gui_type", {
            "text": text_200,
            "uia_index": int(annot_inp["index"]),
            "annotation_id": annot_id,
            "clear": True,
            "wait_ms": 120,
        })
        st_t1 = _wait_oracle_cond(oracle_state_file, lambda s: s.get("input_len") == 200, timeout_s=2.0)
        t1_exact = (st_t1.get("input_text") == text_200 and st_t1.get("input_len") == 200)
        results["latencies"]["win_gui_type_200_chars"] = {
            "wall_ms": dt_t1,
            "win_exec_ms": t1_meta.get("exec_ms"),
            "wait_ms": 120,
            "chars_expected": 200,
            "chars_actual": st_t1.get("input_len"),
        }
        rec.record(
            "tool_08a_type_200_cyrillic_latin", "win_gui_type",
            ok_t1 and t1_exact, dt_t1,
            {"win_exec_ms": t1_meta.get("exec_ms"), "matched_len": st_t1.get("input_len"), "exact_match": t1_exact},
            "" if (ok_t1 and t1_exact) else f"expected 200 chars, got len={st_t1.get('input_len')} text={str(st_t1.get('input_text', ''))[:60]!r}",
        )

        # 8b. clear=True + new text + press_enter=True
        new_txt = "Cleared & replaced: Новый текст 42!"
        dt_t2, ok_t2, t2_meta, _, _ = mcp.call_tool("win_gui_type", {
            "text": new_txt,
            "clear": True,
            "press_enter": True,
            "wait_ms": 120,
        })
        st_t2 = _wait_oracle_cond(oracle_state_file, lambda s: s.get("input_text") == new_txt and s.get("enter_count", 0) >= 1, timeout_s=1.5)
        t2_ok = ok_t2 and st_t2.get("input_text") == new_txt and st_t2.get("enter_count", 0) == 1
        rec.record(
            "tool_08b_type_clear_and_enter", "win_gui_type",
            t2_ok, dt_t2,
            {"oracle_text": st_t2.get("input_text"), "enter_count": st_t2.get("enter_count")},
            "" if t2_ok else f"got text={st_t2.get('input_text')!r} enter={st_t2.get('enter_count')}",
        )

        # 8c. paste=True (Cyrillic + Latin + Emoji) + clipboard preservation
        sentinel_clip = "SENTINEL_CLIP_PRESERVE_2026_Кириллица_🔒"
        _, ok_set_s, _, _, _ = mcp.call_tool("win_gui_clipboard", {"mode": "set", "text": sentinel_clip})
        paste_txt = "Pasted текст 🚀🔥✅ Latin 2026!"
        dt_t3, ok_t3, t3_meta, _, _ = mcp.call_tool("win_gui_type", {
            "text": paste_txt,
            "clear": True,
            "paste": True,
            "paste_delay_ms": 200,
            "wait_ms": 120,
        })
        st_t3 = _wait_oracle_cond(oracle_state_file, lambda s: s.get("input_text") == paste_txt, timeout_s=1.5)
        _, ok_get_s, get_s_meta, _, _ = mcp.call_tool("win_gui_clipboard", {"mode": "get"})
        clip_preserved = ok_get_s and get_s_meta.get("text") == sentinel_clip
        t3_ok = ok_set_s and ok_t3 and st_t3.get("input_text") == paste_txt and clip_preserved
        rec.record(
            "tool_08c_type_paste_emoji_and_preserve_clip", "win_gui_type",
            t3_ok, dt_t3,
            {"oracle_text": st_t3.get("input_text"), "clipboard_preserved": clip_preserved, "clipboard_after": get_s_meta.get("text")},
            "" if t3_ok else f"oracle_text={st_t3.get('input_text')!r} clip_preserved={clip_preserved} clip_after={get_s_meta.get('text')!r}",
        )

        # 8d. Direct SendInput surrogate-pair emoji test
        emoji_direct = "EmojiDirect 🚀✅ Привет"
        dt_t4, ok_t4, t4_meta, _, _ = mcp.call_tool("win_gui_type", {
            "text": emoji_direct,
            "clear": True,
            "paste": False,
            "wait_ms": 120,
        })
        st_t4 = _wait_oracle_cond(oracle_state_file, lambda s: s.get("input_text") == emoji_direct, timeout_s=1.5)
        t4_ok = ok_t4 and st_t4.get("input_text") == emoji_direct
        rec.record(
            "tool_08d_type_sendinput_emoji", "win_gui_type",
            t4_ok, dt_t4,
            {"expected": emoji_direct, "oracle_text": st_t4.get("input_text")},
            "" if t4_ok else f"expected={emoji_direct!r} got={st_t4.get('input_text')!r}",
        )

        # =====================================================================
        # TOOL 9: win_gui_key (Ctrl+A + Backspace clears field; invalid "Ctrl+" rejected)
        # =====================================================================
        dt_k1, ok_k1, k1_meta, _, _ = mcp.call_tool("win_gui_key", {"combo": "Ctrl+A", "wait_ms": 80})
        dt_k2, ok_k2, k2_meta, _, _ = mcp.call_tool("win_gui_key", {"combo": "Backspace", "wait_ms": 120})
        st_k = _wait_oracle_cond(oracle_state_file, lambda s: s.get("input_text") == "", timeout_s=1.5)
        dt_k3, ok_k3, k3_meta, _, _ = mcp.call_tool("win_gui_key", {"combo": "Ctrl+", "wait_ms": 50})
        k_pass = ok_k1 and ok_k2 and st_k.get("input_text") == "" and (not ok_k3)
        rec.record(
            "tool_09_key_clear_and_reject_invalid", "win_gui_key",
            k_pass, dt_k1 + dt_k2 + dt_k3,
            {"oracle_text_after_clear": st_k.get("input_text"), "invalid_combo_rejected": not ok_k3, "invalid_error": k3_meta.get("error")},
            "" if k_pass else f"text={st_k.get('input_text')!r} invalid_ok={ok_k3}",
        )

        # =====================================================================
        # TOOL 10: win_gui_drag (drag OracleSlider right, verify value increased + LMB released)
        # =====================================================================
        st_pre_drag = _read_oracle_state(oracle_state_file)
        s_rect = el_sld["rect"]
        # Use UIA slider bounding rect: thumb at Value=10/100 is at ~10% of inner track
        drag_x1 = int(s_rect[0] + 14 + (s_rect[2] - 28) * 0.10)
        drag_y = int(s_rect[1] + s_rect[3] // 2)
        drag_x2 = int(s_rect[0] + 14 + (s_rect[2] - 28) * 0.85)
        dt_d, ok_d, d_meta, _, _ = mcp.call_tool("win_gui_drag", {
            "x1": drag_x1, "y1": drag_y,
            "x2": drag_x2, "y2": drag_y,
            "steps": 16, "step_ms": 15, "wait_ms": 180,
        })
        st_drag = _wait_oracle_cond(oracle_state_file, lambda s: s.get("slider_value", 0) > 10 and s.get("left_mouse_down") is False, timeout_s=1.5)
        drag_ok = (
            ok_d
            and st_drag.get("slider_value", 0) > 50
            and st_drag.get("left_mouse_down") is False
            and st_drag.get("slider_mouse_ups", 0) >= 1
        )
        rec.record(
            "tool_10_drag_slider", "win_gui_drag",
            drag_ok, dt_d,
            {
                "drag_from_to": [[drag_x1, drag_y], [drag_x2, drag_y]],
                "oracle_thumb_before": st_pre_drag.get("slider_thumb_center"),
                "slider_before": st_pre_drag.get("slider_value"),
                "slider_after": st_drag.get("slider_value"),
                "slider_changes": st_drag.get("slider_changes"),
                "mouse_downs": st_drag.get("slider_mouse_downs"),
                "mouse_ups": st_drag.get("slider_mouse_ups"),
                "left_mouse_down_after": st_drag.get("left_mouse_down"),
            },
            "" if drag_ok else f"slider_after={st_drag.get('slider_value')} lmb_down={st_drag.get('left_mouse_down')} ups={st_drag.get('slider_mouse_ups')}",
        )

        # =====================================================================
        # TOOL 11: win_gui_scroll (scroll OracleList down -> verify TopIndex increased)
        # =====================================================================
        st_pre_scr = _read_oracle_state(oracle_state_file)
        if el_itm is not None:
            scr_x, scr_y = el_itm["center"]
        else:
            # Fallback below slider inside OracleList region
            scr_x = int(s_rect[0] + s_rect[2] // 2)
            scr_y = int(s_rect[1] + s_rect[3] + 80)
        dt_sc, ok_sc, sc_meta, _, _ = mcp.call_tool("win_gui_scroll", {"x": scr_x, "y": scr_y, "delta": -720, "wait_ms": 180})
        st_scr = _wait_oracle_cond(oracle_state_file, lambda s: s.get("list_top_index", 0) > 0, timeout_s=1.5)
        scr_ok = ok_sc and st_pre_scr.get("list_top_index") == 0 and st_scr.get("list_top_index", 0) > 0 and st_scr.get("list_wheel_events", 0) >= 1
        rec.record(
            "tool_11_scroll_listbox", "win_gui_scroll",
            scr_ok, dt_sc,
            {
                "scroll_xy": [scr_x, scr_y],
                "top_index_before": st_pre_scr.get("list_top_index"),
                "top_index_after": st_scr.get("list_top_index"),
                "wheel_events": st_scr.get("list_wheel_events"),
            },
            "" if scr_ok else f"before={st_pre_scr.get('list_top_index')} after={st_scr.get('list_top_index')} wheel={st_scr.get('list_wheel_events')}",
        )

        # =====================================================================
        # TOOL 12: win_gui_clipboard (set + get round-trip + bad mode rejected)
        # =====================================================================
        clip_rt = f"WinSshGui v{expected_version} Clipboard Тест 🚀 2026"
        dt_cb1, ok_cb1, cb1_meta, _, _ = mcp.call_tool("win_gui_clipboard", {"mode": "set", "text": clip_rt})
        dt_cb2, ok_cb2, cb2_meta, _, _ = mcp.call_tool("win_gui_clipboard", {"mode": "get"})
        dt_cb3, ok_cb3, cb3_meta, _, _ = mcp.call_tool("win_gui_clipboard", {"mode": "explode"})
        cb_ok = ok_cb1 and ok_cb2 and cb2_meta.get("text") == clip_rt and (not ok_cb3) and ("Invalid" in str(cb3_meta.get("error", "")))
        rec.record(
            "tool_12_clipboard_roundtrip_and_invalid", "win_gui_clipboard",
            cb_ok, dt_cb1 + dt_cb2,
            {"roundtrip_match": cb2_meta.get("text") == clip_rt, "bad_mode_rejected": not ok_cb3, "bad_mode_error": cb3_meta.get("error")},
            "" if cb_ok else f"get={cb2_meta.get('text')!r} bad={cb3_meta}",
        )

        # =====================================================================
        # TOOL 13: win_gui_wait_for (window_title, uia_text, async frame_change, negative wait_timeout)
        # =====================================================================
        dt_w1, ok_w1, w1_meta, _, _ = mcp.call_tool("win_gui_wait_for", {"window_title": "WinSshGui-E2E-Oracle", "timeout_ms": 2000, "poll_ms": 100})
        w1_ok = ok_w1 and w1_meta.get("matched") is True and "WinSshGui-E2E-Oracle" in str(((w1_meta.get("match") or {}).get("window") or {}).get("title", ""))
        rec.record("tool_13a_wait_for_window_title", "win_gui_wait_for", w1_ok, dt_w1, {"elapsed_ms": w1_meta.get("elapsed_ms"), "match": w1_meta.get("match")})

        dt_w2, ok_w2, w2_meta, _, _ = mcp.call_tool("win_gui_wait_for", {"uia_text": "Clicks: 3", "timeout_ms": 2000, "poll_ms": 100})
        w2_ok = ok_w2 and w2_meta.get("matched") is True and ((w2_meta.get("match") or {}).get("uia_element") or {}).get("name") == "Clicks: 3"
        rec.record("tool_13b_wait_for_uia_text", "win_gui_wait_for", w2_ok, dt_w2, {"elapsed_ms": w2_meta.get("elapsed_ms"), "match": w2_meta.get("match")})

        # Async frame_change: click OraclePulseBtn (wait_ms=0), which flips a 310x210 panel Black->Yellow after 450ms!
        el_pulse = next((e for e in elems if e.get("id") == "OraclePulseBtn" or e.get("name") == "OraclePulseBtn"), None)
        assert el_pulse is not None, "OraclePulseBtn not found in UIA"
        px, py = el_pulse["center"]
        _, ok_pclick, _, _, _ = mcp.call_tool("win_gui_click", {"x": px, "y": py, "wait_ms": 0})
        dt_w3, ok_w3, w3_meta, _, _ = mcp.call_tool("win_gui_wait_for", {
            "frame_change": True,
            "capture_active_window": True,
            "timeout_ms": 3000,
            "poll_ms": 80,
        })
        st_pulse = _read_oracle_state(oracle_state_file)
        w3_m = w3_meta.get("match") or {}
        w3_ok = (
            ok_pclick and ok_w3 and w3_meta.get("matched") is True
            and bool(w3_m.get("from_frame_hash")) and bool(w3_m.get("frame_hash"))
            and w3_m.get("from_frame_hash") != w3_m.get("frame_hash")
            and st_pulse.get("pulse_count", 0) >= 1 and st_pulse.get("pulse_color") == "yellow"
        )
        rec.record(
            "tool_13c_wait_for_frame_change", "win_gui_wait_for", w3_ok, dt_w3,
            {"elapsed_ms": w3_meta.get("elapsed_ms"), "from_hash": w3_m.get("from_frame_hash"), "to_hash": w3_m.get("frame_hash"), "oracle_pulse_color": st_pulse.get("pulse_color")},
            "" if w3_ok else f"w3_meta={w3_meta} oracle_pulse={st_pulse.get('pulse_color')}",
        )

        dt_w4, ok_w4, w4_meta, _, _ = mcp.call_tool("win_gui_wait_for", {"window_title": "NoSuchWindow_E2E_99999", "timeout_ms": 500, "poll_ms": 100})
        w4_ok = (not ok_w4) and w4_meta.get("error_code") == "wait_timeout" and w4_meta.get("matched") is False and int(w4_meta.get("elapsed_ms", 0)) >= 450
        rec.record(
            "tool_13d_wait_for_timeout", "win_gui_wait_for", w4_ok, dt_w4,
            {"error_code": w4_meta.get("error_code"), "elapsed_ms": w4_meta.get("elapsed_ms")},
            "" if w4_ok else f"Expected wait_timeout, got {w4_meta}",
        )

        # =====================================================================
        # TOOL 14: win_gui_batch (multi-step click + type + want_shot=True; shutdown & --disable-tools blocked)
        # =====================================================================
        batch_text = "BatchStepOK_2026_Привет!"
        dt_b1, ok_b1, b1_meta, b1_img, _ = mcp.call_tool("win_gui_batch", {
            "steps": [
                {"action": "click", "x": btn_cx, "y": btn_cy, "wait_ms": 80},
                {"action": "click", "x": inp_cx, "y": inp_cy, "wait_ms": 60},
                {"action": "type", "text": batch_text, "clear": True, "wait_ms": 120},
            ],
            "want_shot": True,
            "shot_active_window": True,
            "shot_max_width": 1280,
        })
        st_b1 = _wait_oracle_cond(oracle_state_file, lambda s: s.get("clicks") == 4 and s.get("input_text") == batch_text, timeout_s=1.5)
        b1_raw = base64.b64decode(b1_img["data"]) if b1_img else b""
        b1_ok = (
            ok_b1 and b1_meta.get("steps_done") == 3
            and b1_img is not None and b1_raw.startswith(b"\xff\xd8\xff")
            and st_b1.get("clicks") == 4 and st_b1.get("input_text") == batch_text
        )
        results["latencies"]["win_gui_batch_3step_want_shot"] = {"wall_ms": dt_b1, "win_exec_ms": b1_meta.get("exec_ms"), "shot_bytes": len(b1_raw)}
        rec.record(
            "tool_14a_batch_click_type_want_shot", "win_gui_batch", b1_ok, dt_b1,
            {"steps_done": b1_meta.get("steps_done"), "shot_bytes": len(b1_raw), "oracle_clicks": st_b1.get("clicks"), "oracle_text": st_b1.get("input_text")},
            "" if b1_ok else f"steps={b1_meta.get('steps_done')} clicks={st_b1.get('clicks')} text={st_b1.get('input_text')!r}",
        )

        # 14b. shutdown blocked inside batch (both MCP layer AND C# listener layer!)
        dt_b2, ok_b2, b2_meta, _, _ = mcp.call_tool("win_gui_batch", {"steps": [{"action": "shutdown"}]})
        raw_shut = _tcp_raw_exchange(gui_port, [{"token": token_str, "action": "batch", "steps": [{"action": "shutdown"}]}])[0]
        _, ok_alive, _, _, _ = mcp.call_tool("win_gui_ping")
        b2_ok = (
            (not ok_b2) and b2_meta.get("error_code") == "tool_disabled"
            and (not raw_shut.get("ok")) and raw_shut.get("error_code") == "invalid_argument"
            and ok_alive
        )
        rec.record(
            "tool_14b_batch_blocks_shutdown", "win_gui_batch", b2_ok, dt_b2,
            {"mcp_error_code": b2_meta.get("error_code"), "listener_error_code": raw_shut.get("error_code"), "listener_still_alive": ok_alive},
        )

        # 14c. --disable-tools enforcement (direct + batch) via second live MCP JSON-RPC process
        mcp_policy = McpJsonRpcClient(
            mcp_path,
            ["--local", "--gui-port", str(gui_port), "--token-file", str(token_file), "--disable-tools", "win_gui_clipboard,win_gui_key"],
        )
        mcp_policy.request("initialize", {"protocolVersion": "2025-03-26"})
        mcp_policy.notify("notifications/initialized")
        _, pol_list = mcp_policy.request("tools/list")
        pol_names = {t["name"] for t in (pol_list.get("result") or {}).get("tools") or []}
        dt_p1, ok_p1, p1_meta, _, _ = mcp_policy.call_tool("win_gui_clipboard", {"mode": "get"})
        dt_p2, ok_p2, p2_meta, _, _ = mcp_policy.call_tool("win_gui_batch", {"steps": [{"action": "clipboard", "mode": "get"}]})
        dt_p3, ok_p3, p3_meta, _, _ = mcp_policy.call_tool("win_gui_batch", {"steps": [{"action": "key", "combo": "Esc"}]})
        pol_ok = (
            len(pol_names) == 12
            and "win_gui_clipboard" not in pol_names and "win_gui_key" not in pol_names
            and (not ok_p1) and p1_meta.get("error_code") == "tool_disabled"
            and (not ok_p2) and p2_meta.get("error_code") == "tool_disabled"
            and (not ok_p3) and p3_meta.get("error_code") == "tool_disabled"
        )
        rec.record(
            "tool_14c_policy_disable_tools", "win_gui_batch", pol_ok, dt_p1 + dt_p2 + dt_p3,
            {"active_tools": len(pol_names), "direct_cb_code": p1_meta.get("error_code"), "batch_cb_code": p2_meta.get("error_code"), "batch_key_code": p3_meta.get("error_code")},
        )
        mcp_policy.close()
        mcp_policy = None

        # =====================================================================
        # NEGATIVE & SECURITY CHECKS
        # =====================================================================
        # S1. point_off_screen
        dt_n1, ok_n1, n1_meta, _, _ = mcp.call_tool("win_gui_click", {"x": 99999, "y": 99999, "wait_ms": 50})
        rec.record(
            "sec_01_point_off_screen", "security",
            (not ok_n1) and n1_meta.get("error_code") == "point_off_screen", dt_n1,
            {"error_code": n1_meta.get("error_code"), "error": n1_meta.get("error")},
        )

        # S2. Unauthorized (legacy bad token, v2 bad HMAC proof, and CLI mutual-auth untrusted_listener)
        t0 = time.perf_counter()
        unauth_v1 = _tcp_raw_exchange(gui_port, [{"action": "ping", "token": "bad_token_0000000000000000000000"}])[0]
        unauth_v2 = _tcp_raw_exchange(gui_port, [
            {"action": "auth_challenge", "nonce": "0123456789abcdef0123456789abcdef", "keep_alive": True},
            {"action": "auth", "proof": "0" * 64, "keep_alive": True},
        ])
        wrong_tok_file = tmpdir / "wrong.token"
        wrong_tok_file.write_text("f" * 48 + "\n", encoding="utf-8")
        _, _, cli_untrusted = run_cli_cmd(cli_path, ["--local", "--gui-port", str(gui_port), "--token-file", str(wrong_tok_file), "ping"])
        dt_n2 = round((time.perf_counter() - t0) * 1000.0, 2)
        unauth_ok = (
            (not unauth_v1.get("ok")) and unauth_v1.get("error") == "Unauthorized"
            and len(unauth_v2) == 2 and (not unauth_v2[1].get("ok")) and unauth_v2[1].get("error") == "Unauthorized"
            and (not cli_untrusted.get("ok")) and cli_untrusted.get("error_code") == "untrusted_listener"
        )
        rec.record(
            "sec_02_unauthorized_and_mutual_hmac", "security", unauth_ok, dt_n2,
            {"v1_bad_token": unauth_v1.get("error"), "v2_bad_proof": unauth_v2[1].get("error") if len(unauth_v2) > 1 else None, "cli_wrong_tok_code": cli_untrusted.get("error_code")},
            "" if unauth_ok else f"v1={unauth_v1} v2={unauth_v2} cli={cli_untrusted}",
        )

        # S3. nested_batch (MCP + C# listener)
        dt_n3, ok_n3, n3_meta, _, _ = mcp.call_tool("win_gui_batch", {"steps": [{"action": "batch", "steps": [{"action": "ping"}]}]})
        raw_nest = _tcp_raw_exchange(gui_port, [{"token": token_str, "action": "batch", "steps": [{"action": "batch", "steps": [{"action": "ping"}]}]}])[0]
        rec.record(
            "sec_03_nested_batch", "security",
            (not ok_n3) and n3_meta.get("error_code") == "nested_batch" and (not raw_nest.get("ok")) and raw_nest.get("error_code") == "nested_batch",
            dt_n3,
            {"mcp_error_code": n3_meta.get("error_code"), "listener_error_code": raw_nest.get("error_code")},
        )

        # S4. bool("false") strict rejection
        dt_b_f1, ok_bf1, bf1_meta, _, _ = mcp.call_tool("win_gui_click", {"x": btn_cx, "y": btn_cy, "right": "false"})
        dt_b_f2, ok_bf2, bf2_meta, _, _ = mcp.call_tool("win_gui_shot", {"png": "false"})
        dt_b_f3, ok_bf3, bf3_meta, _, _ = mcp.call_tool("win_gui_type", {"text": "x", "clear": "false"})
        bf_ok = (
            (not ok_bf1) and "Invalid arguments" in str(bf1_meta.get("error", ""))
            and (not ok_bf2) and "Invalid arguments" in str(bf2_meta.get("error", ""))
            and (not ok_bf3) and "Invalid arguments" in str(bf3_meta.get("error", ""))
        )
        rec.record(
            "sec_04_bool_false_string_rejected", "security", bf_ok, dt_b_f1 + dt_b_f2 + dt_b_f3,
            {"click_err": bf1_meta.get("error"), "shot_err": bf2_meta.get("error"), "type_err": bf3_meta.get("error")},
        )

        # S5. stale_layout guardrail prevents click
        dt_n5, ok_n5, n5_meta, _, _ = mcp.call_tool("win_gui_click", {"x": btn_cx, "y": btn_cy, "expected_layout_hash": "000000000000"})
        st_n5 = _read_oracle_state(oracle_state_file)
        rec.record(
            "sec_05_stale_layout_guard", "security",
            (not ok_n5) and n5_meta.get("error_code") == "stale_layout" and st_n5.get("clicks") == 4,
            dt_n5,
            {"error_code": n5_meta.get("error_code"), "oracle_clicks_unchanged": st_n5.get("clicks") == 4},
        )

        # =====================================================================
        # DIRECT CLI VERIFICATION (--local --gui-port 18803)
        # =====================================================================
        cli_shot_file = tmpdir / "cli_shot.jpg"
        cli_base = ["--local", "--gui-port", str(gui_port), "--token-file", str(token_file), "--local-dir", str(tmpdir), "--exe-name", listener_exe.name]
        dt_doc, rc_doc, doc_data = run_cli_cmd(cli_path, cli_base + ["doctor"])
        dt_cp, rc_cp, cp_data = run_cli_cmd(cli_path, cli_base + ["ping"])
        dt_cs, rc_cs, cs_data = run_cli_cmd(cli_path, cli_base + ["shot", "--active-window", "--annotate", "-o", str(cli_shot_file)])
        cli_shot_valid = cli_shot_file.is_file() and cli_shot_file.read_bytes().startswith(b"\xff\xd8\xff")
        cli_ok = (
            rc_doc == 0 and doc_data.get("ok") is True and doc_data.get("ping_ok") is True
            and rc_cp == 0 and cp_data.get("ok") is True and cp_data.get("version") == expected_version
            and rc_cs == 0 and cs_data.get("ok") is True and cs_data.get("annotated") is True and cli_shot_valid
        )
        rec.record(
            "cli_local_doctor_ping_shot", "cli", cli_ok, dt_doc + dt_cp + dt_cs,
            {"doctor_ms": dt_doc, "ping_ms": dt_cp, "shot_annotate_ms": dt_cs, "shot_bytes": cli_shot_file.stat().st_size if cli_shot_file.is_file() else 0},
            "" if cli_ok else f"doc={doc_data} ping={cp_data} shot={cs_data}",
        )

        # =====================================================================
        # RESOURCE / HANDLE LEAK STRESS BURST (10x shot+annotate + uia + clipboard + status)
        # =====================================================================
        t0_burst = time.perf_counter()
        burst_ok = True
        for i in range(10):
            _, ok_a, _, _, _ = mcp.call_tool("win_gui_shot", {"active_window": True, "annotate": True})
            _, ok_b, _, _, _ = mcp.call_tool("win_gui_uia", {"max": 60, "depth": 8})
            _, ok_c, _, _, _ = mcp.call_tool("win_gui_clipboard", {"mode": "get"})
            _, ok_d, _, _, _ = mcp.call_tool("win_gui_status")
            if not (ok_a and ok_b and ok_c and ok_d):
                burst_ok = False
        burst_ms = round((time.perf_counter() - t0_burst) * 1000.0, 2)
        time.sleep(0.25)
        st_after = _read_oracle_state(oracle_state_file)
        _, _, pa_meta, _, _ = mcp.call_tool("win_gui_ping")
        results["resources"]["after_all"] = dict(st_after.get("listener_stats") or {})
        results["resources"]["after_all"]["ping_ram_mb"] = pa_meta.get("ram_mb")

        warm = results["resources"]["after_warmup"]
        aft = results["resources"]["after_all"]
        bef = results["resources"]["before_all"]
        delta_warm = {
            "ram_mb": round((aft.get("ping_ram_mb") or 0) - (warm.get("ping_ram_mb") or 0), 2),
            "private_mb": round((aft.get("private_mb") or 0) - (warm.get("private_mb") or 0), 2),
            "handles": int((aft.get("handles") or 0) - (warm.get("handles") or 0)),
            "gdi_objects": int((aft.get("gdi_objects") or 0) - (warm.get("gdi_objects") or 0)),
            "user_objects": int((aft.get("user_objects") or 0) - (warm.get("user_objects") or 0)),
            "threads": int((aft.get("threads") or 0) - (warm.get("threads") or 0)),
        }
        delta_total = {
            "ram_mb": round((aft.get("ping_ram_mb") or 0) - (bef.get("ping_ram_mb") or 0), 2),
            "handles": int((aft.get("handles") or 0) - (bef.get("handles") or 0)),
            "gdi_objects": int((aft.get("gdi_objects") or 0) - (bef.get("gdi_objects") or 0)),
            "user_objects": int((aft.get("user_objects") or 0) - (bef.get("user_objects") or 0)),
        }
        results["resources"]["delta_after_warmup"] = delta_warm
        results["resources"]["delta_from_start"] = delta_total
        leak_ok = (
            burst_ok
            and delta_warm["gdi_objects"] <= 5
            and delta_warm["user_objects"] <= 5
            and delta_warm["handles"] <= 50
            and delta_warm["ram_mb"] <= 35.0
        )
        rec.record(
            "resource_leak_stability_40ops", "resources", leak_ok, burst_ms,
            {"before_all": bef, "after_warmup": warm, "after_all": aft, "delta_after_warmup": delta_warm, "delta_from_start": delta_total},
            "" if leak_ok else f"Resource growth exceeded threshold: {delta_warm}",
        )

        # =====================================================================
        # FINAL TOOL CHECK: win_gui_focus(state="close") closes Oracle cleanly!
        # =====================================================================
        dt_cl, ok_cl, cl_meta, _, _ = mcp.call_tool("win_gui_focus", {"query": "WinSshGui-E2E-Oracle", "state": "close"})
        st_cl = _wait_oracle_cond(oracle_state_file, lambda s: s.get("closed") is True, timeout_s=2.0)
        # Also verify via win_gui_status that the Oracle window is actually gone
        _, ok_st_after, st_after_meta, _, _ = mcp.call_tool("win_gui_status")
        oracle_still_listed = any("WinSshGui-E2E-Oracle" in str(w.get("title", "")) for w in (st_after_meta.get("windows") or []))
        close_pass = ok_cl and st_cl.get("closed") is True and ok_st_after and (not oracle_still_listed)
        rec.record(
            "tool_03d_focus_close_oracle", "win_gui_focus",
            close_pass, dt_cl,
            {"oracle_closed": st_cl.get("closed"), "oracle_still_listed": oracle_still_listed, "focused_resp": cl_meta.get("focused")},
            "" if close_pass else f"close ok={ok_cl} closed={st_cl.get('closed')} still_listed={oracle_still_listed}",
        )

    finally:
        # Restore original user clipboard before shutting down listener
        if orig_clipboard is not None and mcp is not None:
            try:
                mcp.call_tool("win_gui_clipboard", {"mode": "set", "text": orig_clipboard})
            except Exception:
                pass
        if mcp_policy is not None:
            mcp_policy.close()
        if mcp is not None:
            mcp.close()

        # Gracefully shut down isolated 18803 listener
        if token_file.is_file():
            try:
                tok = token_file.read_text(encoding="utf-8-sig").strip()
                _tcp_raw_exchange(gui_port, [{"token": tok, "action": "shutdown"}], timeout=2.0)
                time.sleep(0.3)
            except Exception:
                pass

        if listener_proc is not None:
            try:
                listener_proc.terminate()
                listener_proc.wait(timeout=2.0)
            except Exception:
                pass
        if oracle_proc is not None:
            try:
                oracle_proc.terminate()
                oracle_proc.wait(timeout=2.0)
            except Exception:
                pass

        _stop_process_by_pid(oracle_pid)
        _stop_process_by_pid(listener_pid)
        _stop_process_by_path(oracle_exe)
        _stop_process_by_path(listener_exe)

        if created_listener_task:
            _unregister_task(listener_task)
        if created_oracle_task:
            _unregister_task(oracle_task)

        for _ in range(5):
            try:
                shutil.rmtree(tmpdir, ignore_errors=False)
                break
            except Exception:
                time.sleep(0.2)
        shutil.rmtree(tmpdir, ignore_errors=True)

    results["checks"] = rec.checks
    results["summary"] = {
        "passed": sum(1 for c in rec.checks if c["status"] == "PASS"),
        "failed": sum(1 for c in rec.checks if c["status"] == "FAIL"),
        "total": len(rec.checks),
    }
    return results


def run_ssh_suite(repo_root: Path, config_path: str = "") -> dict:
    """Non-destructive live SSH latency check against configured remote listener."""
    cli_path = repo_root / "cli" / "win-ssh-gui"
    mcp_path = repo_root / "mcp" / "win_ssh_gui_mcp.py"
    rec = BenchRecorder()

    mcp_args = ["--config", config_path] if config_path else []
    cli_args = ["--config", config_path] if config_path else []

    results = {
        "mode": "ssh",
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "config": config_path or str(Path.home() / ".config" / "win-ssh-gui" / "config.json"),
        "latencies": {},
        "checks": [],
    }

    mcp = McpJsonRpcClient(mcp_path, mcp_args)
    try:
        mcp.request("initialize", {"protocolVersion": "2025-03-26"})
        mcp.notify("notifications/initialized")

        # Persistent SSH -W keep-alive via MCP JSON-RPC
        cold_ping_ms, ok_cold, cold_meta, _, _ = mcp.call_tool("win_gui_ping")
        live_pid_before = cold_meta.get("pid")
        live_port = cold_meta.get("port")
        results["live_listener_before"] = {
            "pid": live_pid_before,
            "port": live_port,
            "version": cold_meta.get("version"),
            "ram_mb": cold_meta.get("ram_mb"),
        }

        warm_pings = []
        warm_ping_execs = []
        ok_p = ok_cold
        for _ in range(5):
            dt, ok, meta, _, _ = mcp.call_tool("win_gui_ping")
            warm_pings.append(dt)
            warm_ping_execs.append(meta.get("exec_ms", 0))
            ok_p = ok_p and ok and meta.get("pid") == live_pid_before
        results["latencies"]["ssh_persistent_ping"] = summarize_latencies(warm_pings)
        results["latencies"]["ssh_persistent_ping"]["cold_first_ms"] = cold_ping_ms
        results["latencies"]["ssh_persistent_ping"]["win_exec_ms_p50"] = percentile(warm_ping_execs, 50)
        rec.record("ssh_persistent_ping_5x", "ssh_mode", ok_p, results["latencies"]["ssh_persistent_ping"]["p50_ms"], results["latencies"]["ssh_persistent_ping"])

        stat_times = []
        ok_st = True
        for _ in range(3):
            dt, ok, meta, _, _ = mcp.call_tool("win_gui_status")
            stat_times.append(dt)
            ok_st = ok_st and ok and bool(meta.get("monitors"))
        results["latencies"]["ssh_persistent_status"] = summarize_latencies(stat_times)
        rec.record("ssh_persistent_status_3x", "ssh_mode", ok_st, results["latencies"]["ssh_persistent_status"]["p50_ms"], results["latencies"]["ssh_persistent_status"])

        shot_times = []
        shot_bytes = 0
        ok_sh = True
        for _ in range(3):
            dt, ok, meta, img, _ = mcp.call_tool("win_gui_shot", {"active_window": True, "max_width": 1280})
            shot_times.append(dt)
            if img and img.get("data"):
                raw = base64.b64decode(img["data"])
                shot_bytes = len(raw)
                ok_sh = ok_sh and ok and raw.startswith(b"\xff\xd8\xff")
            else:
                ok_sh = False
        results["latencies"]["ssh_persistent_shot_active_window"] = summarize_latencies(shot_times)
        results["latencies"]["ssh_persistent_shot_active_window"]["bytes"] = shot_bytes
        rec.record("ssh_persistent_shot_active_window_3x", "ssh_mode", ok_sh, results["latencies"]["ssh_persistent_shot_active_window"]["p50_ms"], results["latencies"]["ssh_persistent_shot_active_window"])

        # Compare one-shot CLI over OpenSSH ControlMaster
        cli_pings = []
        cli_ok = True
        for _ in range(3):
            dt, rc, data = run_cli_cmd(cli_path, cli_args + ["ping"])
            cli_pings.append(dt)
            cli_ok = cli_ok and rc == 0 and data.get("ok") is True and data.get("pid") == live_pid_before
        results["latencies"]["ssh_cli_oneshot_ping"] = summarize_latencies(cli_pings)

        with tempfile.TemporaryDirectory() as tmpd:
            tmp_jpg = str(Path(tmpd) / "ssh_active.jpg")
            cli_shots = []
            for _ in range(2):
                dt, rc, data = run_cli_cmd(cli_path, cli_args + ["shot", "--active-window", "--max-width", "1280", "-o", tmp_jpg])
                cli_shots.append(dt)
                cli_ok = cli_ok and rc == 0 and data.get("ok") is True and Path(tmp_jpg).is_file()
            results["latencies"]["ssh_cli_oneshot_shot_active_window"] = summarize_latencies(cli_shots)

        _, ok_end, end_meta, _, _ = mcp.call_tool("win_gui_ping")
        results["live_listener_after"] = {
            "pid": end_meta.get("pid"),
            "port": end_meta.get("port"),
            "ram_mb": end_meta.get("ram_mb"),
        }
        rec.record(
            "ssh_cli_oneshot_and_live_intact", "ssh_mode",
            cli_ok and ok_end and end_meta.get("pid") == live_pid_before,
            results["latencies"]["ssh_cli_oneshot_ping"]["p50_ms"],
            {
                "cli_ping": results["latencies"]["ssh_cli_oneshot_ping"],
                "cli_shot": results["latencies"]["ssh_cli_oneshot_shot_active_window"],
                "live_pid_unchanged": end_meta.get("pid") == live_pid_before,
            },
        )
    finally:
        mcp.close()

    results["checks"] = rec.checks
    results["summary"] = {
        "passed": sum(1 for c in rec.checks if c["status"] == "PASS"),
        "failed": sum(1 for c in rec.checks if c["status"] == "FAIL"),
        "total": len(rec.checks),
    }
    return results


def _load_ssh_cfg(config_path: str) -> dict:
    p = Path(config_path) if config_path else (Path.home() / ".config" / "win-ssh-gui" / "config.json")
    cfg = json.loads(p.read_text(encoding="utf-8-sig")) if p.is_file() else {}
    return {
        "host": os.environ.get("WIN_SSH_GUI_HOST") or cfg.get("host") or "user@127.0.0.1",
        "ssh_port": str(os.environ.get("WIN_SSH_GUI_SSH_PORT") or cfg.get("ssh_port") or "22"),
        "key": os.environ.get("WIN_SSH_GUI_KEY") or cfg.get("key") or "",
    }


def _ssh_base_args(cfg: dict, for_scp: bool = False, ctrl_path: str = "") -> list:
    args = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=8"]
    if ctrl_path and os.name != "nt":
        args += ["-o", "ControlMaster=auto", "-o", f"ControlPath={ctrl_path}", "-o", "ControlPersist=60"]
    if cfg.get("key"):
        args += ["-i", os.path.expanduser(cfg["key"])]
    args += ["-P" if for_scp else "-p", str(cfg.get("ssh_port", "22"))]
    return args


def run_orchestrate_ssh(repo_root: Path, gui_port: int, config_path: str) -> dict:
    """Stage repo onto remote Windows host via SSH, execute --mode local on Windows, clean up, and run --mode ssh."""
    cfg = _load_ssh_cfg(config_path)
    host = cfg["host"]
    run_id = time.strftime("%Y%m%d%H%M%S", time.gmtime()) + f"-p{gui_port}"
    remote_rel = f"wsg-e2e-stage-{run_id}"
    ctrl_dir = Path(tempfile.mkdtemp(prefix="wsgcm-", dir="/tmp" if Path("/tmp").is_dir() else None))
    os.chmod(ctrl_dir, 0o700)
    ctrl_path = str(ctrl_dir / "s")

    def ssh_ps(ps: str, timeout: int = 30) -> subprocess.CompletedProcess:
        enc = base64.b64encode(ps.encode("utf-16le")).decode("ascii")
        return subprocess.run(
            ["ssh"] + _ssh_base_args(cfg, ctrl_path=ctrl_path) + [host, f"powershell -NoProfile -EncodedCommand {enc}"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
        )

    # Stage under %USERPROFILE%\AppData\Local\Temp\<remote_rel> so scp uses drive-letter-free relative paths
    r_prep = ssh_ps(f"""
$ErrorActionPreference = 'Stop'
$base = Join-Path (Join-Path $env:USERPROFILE 'AppData\\Local\\Temp') '{remote_rel}'
New-Item -ItemType Directory -Force -Path (Join-Path $base 'cli') | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $base 'mcp') | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $base 'windows') | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $base 'scripts') | Out-Null
Write-Output $base
""")
    if r_prep.returncode != 0:
        shutil.rmtree(ctrl_dir, ignore_errors=True)
        raise RuntimeError(f"Failed to prepare remote Windows stage: {r_prep.stderr or r_prep.stdout}")
    remote_win_base = r_prep.stdout.strip().splitlines()[-1].strip()
    remote_scp_base = f"AppData/Local/Temp/{remote_rel}"

    local_results = None
    remote_stdout = ""
    remote_stderr = ""
    cleanup_line = ""
    try:
        files_to_stage = [
            (repo_root / "cli" / "win-ssh-gui", f"{remote_scp_base}/cli/win-ssh-gui"),
            (repo_root / "mcp" / "win_ssh_gui_mcp.py", f"{remote_scp_base}/mcp/win_ssh_gui_mcp.py"),
            (repo_root / "windows" / "win-ssh-gui.cs", f"{remote_scp_base}/windows/win-ssh-gui.cs"),
            (Path(__file__).resolve(), f"{remote_scp_base}/scripts/bench_e2e.py"),
        ]
        for src, dst in files_to_stage:
            subprocess.run(
                ["scp", "-q"] + _ssh_base_args(cfg, for_scp=True, ctrl_path=ctrl_path) + [str(src), f"{host}:{dst}"],
                check=True, timeout=20,
            )

        remote_json = f"{remote_win_base}\\local_results.json"
        remote_script = f"{remote_win_base}\\scripts\\bench_e2e.py"
        print(f"=== Running Windows --mode local suite on {host} (isolated port {gui_port}) ===", flush=True)
        run_ps = f"""
$env:PYTHONIOENCODING = 'utf-8'
python "{remote_script}" --mode local --gui-port {gui_port} --json-out "{remote_json}"
exit $LASTEXITCODE
"""
        r_run = ssh_ps(run_ps, timeout=240)
        remote_stdout = r_run.stdout
        remote_stderr = r_run.stderr
        print(remote_stdout, end="", flush=True)
        if remote_stderr.strip():
            print("[REMOTE STDERR]", remote_stderr.strip(), file=sys.stderr, flush=True)

        with tempfile.TemporaryDirectory() as td:
            fetched = Path(td) / "local_results.json"
            dl = subprocess.run(
                ["scp", "-q"] + _ssh_base_args(cfg, for_scp=True, ctrl_path=ctrl_path) + [f"{host}:{remote_scp_base}/local_results.json", str(fetched)],
                capture_output=True, text=True, timeout=20,
            )
            if dl.returncode == 0 and fetched.is_file():
                local_results = json.loads(fetched.read_text(encoding="utf-8"))
            else:
                local_results = {"error": f"Remote suite did not produce local_results.json (rc={r_run.returncode})", "summary": {"passed": 0, "failed": 1, "total": 1}}
    finally:
        # Clean up staged dir and verify zero leftover benchmark Scheduled Tasks or test processes
        cleanup_ps = f"""
$ErrorActionPreference = 'SilentlyContinue'
Unregister-ScheduledTask -TaskName 'WinSshGuiE2EBenchListener{gui_port}' -Confirm:$false
Unregister-ScheduledTask -TaskName 'WinSshGuiE2EBenchOracle{gui_port}' -Confirm:$false
Get-Process | Where-Object {{ $_.Path -like '*wsg-e2e*' }} | Stop-Process -Force
Start-Sleep -Milliseconds 300
Remove-Item -LiteralPath '{remote_win_base}' -Recurse -Force
$leftTasks = @(Get-ScheduledTask | Where-Object {{ $_.TaskName -like 'WinSshGuiE2EBench*' }}).Count
$leftDir = Test-Path -LiteralPath '{remote_win_base}'
Write-Output ("CLEANUP_VERIFY tasks=" + $leftTasks + " stage_exists=" + $leftDir)
"""
        try:
            r_clean = ssh_ps(cleanup_ps, timeout=25)
            cleanup_line = r_clean.stdout.strip()
        except Exception as exc:
            cleanup_line = f"CLEANUP_ERR {exc}"
        print(f"=== Remote cleanup: {cleanup_line} ===", flush=True)
        try:
            subprocess.run(["ssh", "-O", "exit"] + _ssh_base_args(cfg, ctrl_path=ctrl_path) + [host], capture_output=True, timeout=5)
        except Exception:
            pass
        shutil.rmtree(ctrl_dir, ignore_errors=True)

    print("=== Running live non-destructive SSH suite ===", flush=True)
    ssh_results = run_ssh_suite(repo_root, config_path=config_path)

    return {
        "version_tested": detect_repo_version(repo_root),
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "local_suite": local_results,
        "ssh_suite": ssh_results,
        "remote_cleanup": cleanup_line,
        "remote_stdout": remote_stdout,
        "remote_stderr": remote_stderr,
    }


def main() -> int:
    p = argparse.ArgumentParser(description="End-to-end state-oracle benchmark for win-ssh-gui")
    p.add_argument("--mode", choices=["local", "ssh", "orchestrate-ssh"], default="local" if os.name == "nt" else "orchestrate-ssh")
    p.add_argument("--gui-port", type=int, default=18803, help="Isolated port for --mode local listener (default 18803)")
    p.add_argument("--expect-version", default="", help="Expected win-ssh-gui version (defaults to repo VERSION)")
    p.add_argument("--config", default="", help="Config path for SSH mode")
    p.add_argument("--json-out", default="", help="Write raw JSON results to this file")
    p.add_argument("--log-file", default="", help="Write full human-readable log + raw JSON to this file")
    args = p.parse_args()

    if args.mode == "local":
        data = run_local_suite(gui_port=args.gui_port, repo_root=REPO_ROOT, expected_version=args.expect_version)
        failed = (data.get("summary") or {}).get("failed", 0)
    elif args.mode == "ssh":
        data = run_ssh_suite(repo_root=REPO_ROOT, config_path=args.config)
        failed = (data.get("summary") or {}).get("failed", 0)
    else:
        data = run_orchestrate_ssh(repo_root=REPO_ROOT, gui_port=args.gui_port, config_path=args.config)
        f1 = ((data.get("local_suite") or {}).get("summary") or {}).get("failed", 1)
        f2 = ((data.get("ssh_suite") or {}).get("summary") or {}).get("failed", 1)
        failed = f1 + f2

    if args.json_out:
        out_p = Path(args.json_out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.log_file:
        log_p = Path(args.log_file)
        log_p.parent.mkdir(parents=True, exist_ok=True)
        ver = data.get("version_tested") or data.get("expected_version") or detect_repo_version(REPO_ROOT)
        lines = [
            f"=== win-ssh-gui v{ver} E2E State-Oracle Benchmark ({data.get('timestamp_utc')}) ===",
            "",
        ]
        if args.mode == "orchestrate-ssh":
            lines.append("--- REMOTE WINDOWS LOCAL SUITE OUTPUT ---")
            lines.append(data.get("remote_stdout", "").rstrip())
            if data.get("remote_stderr", "").strip():
                lines.append("--- REMOTE STDERR ---")
                lines.append(data.get("remote_stderr", "").rstrip())
            lines.append(f"--- REMOTE CLEANUP: {data.get('remote_cleanup', '')} ---")
            lines.append("")
            lines.append("--- LIVE SSH SUITE CHECKS ---")
            for c in (data.get("ssh_suite") or {}).get("checks") or []:
                lines.append(f"[{c['status']}] {c['id']} ({c['tool']}) {c['elapsed_ms']:.1f}ms {c.get('error', '')}".rstrip())
            lines.append("")
            lines.append("--- RAW JSON RESULTS ---")
            clean_json = dict(data)
            clean_json.pop("remote_stdout", None)
            clean_json.pop("remote_stderr", None)
            lines.append(json.dumps(clean_json, ensure_ascii=False, indent=2))
        else:
            lines.append(json.dumps(data, ensure_ascii=False, indent=2))
        log_p.write_text("\n".join(lines) + "\n", encoding="utf-8")

    print("\n=== BENCHMARK COMPLETE ===", flush=True)
    if args.mode == "orchestrate-ssh":
        ls = (data.get("local_suite") or {}).get("summary")
        ss = (data.get("ssh_suite") or {}).get("summary")
        print(f"LOCAL SUITE: {ls} | SSH SUITE: {ss}", flush=True)
    else:
        print(f"SUMMARY: {data.get('summary')}", flush=True)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
