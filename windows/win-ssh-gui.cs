using System;
using System.Collections.Generic;
using System.Collections.Specialized;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Globalization;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Automation;
using System.Windows.Forms;

namespace WinSshGui
{
    [ComImport]
    [InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    [Guid("a5cd92ff-29be-454c-8d04-d82879fb3f1b")]
    internal interface IVirtualDesktopManager
    {
        [PreserveSig]
        int IsWindowOnCurrentVirtualDesktop(IntPtr topLevelWindow, [MarshalAs(UnmanagedType.Bool)] out bool onCurrentDesktop);
        [PreserveSig]
        int GetWindowDesktopId(IntPtr topLevelWindow, out Guid desktopId);
        [PreserveSig]
        int MoveWindowToDesktop(IntPtr topLevelWindow, [In] ref Guid desktopId);
    }

    internal sealed class AgentException : Exception
    {
        public readonly string ErrorCode;
        public readonly int Arg1;
        public readonly int Arg2;

        public AgentException(string code, string message, int arg1, int arg2) : base(message)
        {
            ErrorCode = code;
            Arg1 = arg1;
            Arg2 = arg2;
        }
    }

    internal sealed class WindowInfo
    {
        public IntPtr Hwnd;
        public uint Pid;
        public string ProcessName;
        public string Title;
        public bool Cloaked;
    }

    internal sealed class ClipboardSnapshot
    {
        public bool WasEmpty;
        public string Text;
        public string Rtf;
        public string Html;
        public Bitmap ClonedImage;
        public StringCollection FileDrop;
    }

    internal sealed class BufferedLineReader
    {
        private readonly byte[] _buf = new byte[8192];
        private int _pos = 0;
        private int _len = 0;

        public string ReadLine(NetworkStream ns, int maxBytes, int idleTimeoutMs, int lineDeadlineMs, bool returnNullOnIdleTimeout)
        {
            using (MemoryStream ms = new MemoryStream())
            {
                Stopwatch lineSw = null;
                while (true)
                {
                    if (_pos < _len)
                    {
                        if (lineSw == null) lineSw = Stopwatch.StartNew();
                        int avail = _len - _pos;
                        int nl = Array.IndexOf(_buf, (byte)'\n', _pos, avail);
                        if (nl >= 0)
                        {
                            int chunkLen = nl - _pos;
                            if (ms.Length + chunkLen > maxBytes) throw new InvalidOperationException("Request exceeds 1 MB limit");
                            ms.Write(_buf, _pos, chunkLen);
                            _pos = nl + 1;
                            if (_pos >= _len) { _pos = 0; _len = 0; }
                            return Encoding.UTF8.GetString(ms.GetBuffer(), 0, (int)ms.Length).TrimEnd('\r');
                        }
                        if (ms.Length + avail > maxBytes) throw new InvalidOperationException("Request exceeds 1 MB limit");
                        ms.Write(_buf, _pos, avail);
                        _pos = 0;
                        _len = 0;
                    }

                    int waitMs = (lineSw == null) ? idleTimeoutMs : (lineDeadlineMs - (int)lineSw.ElapsedMilliseconds);
                    if (lineSw != null && waitMs <= 0) throw new TimeoutException("Request read timed out");

                    ns.ReadTimeout = waitMs;
                    int n;
                    try { n = ns.Read(_buf, 0, _buf.Length); }
                    catch (IOException ex)
                    {
                        SocketException sex = ex.InnerException as SocketException;
                        bool isTimeout = (sex != null && sex.SocketErrorCode == SocketError.TimedOut);
                        if (lineSw == null && isTimeout && returnNullOnIdleTimeout) return null;
                        if (isTimeout || (lineSw != null && lineSw.ElapsedMilliseconds >= lineDeadlineMs))
                            throw new TimeoutException("Request read timed out");
                        throw;
                    }

                    if (n <= 0)
                    {
                        if (ms.Length == 0) return null;
                        throw new InvalidDataException("Truncated request (EOF before newline)");
                    }

                    _pos = 0;
                    _len = n;
                    if (lineSw == null) lineSw = Stopwatch.StartNew();
                }
            }
        }
    }

    internal static class StaWorker
    {
        private sealed class WorkItem
        {
            public int Op;
            public IntPtr Hwnd;
            public string Text;
            public ClipboardSnapshot Snap;
            public uint Seq;
            public object Result;
            public Exception Error;
            public readonly ManualResetEventSlim Done = new ManualResetEventSlim(false);
        }

        private const int OP_VDM_CHECK = 1;
        private const int OP_CLIP_GET = 2;
        private const int OP_CLIP_SET = 3;
        private const int OP_CLIP_SAVE_SET = 4;
        private const int OP_CLIP_RESTORE = 5;

        private static readonly object _initLock = new object();
        private static readonly object _queueLock = new object();
        private static readonly Queue<WorkItem> _queue = new Queue<WorkItem>();
        private static readonly AutoResetEvent _wake = new AutoResetEvent(false);
        private static Thread _thread;
        private static volatile bool _stopped = false;
        private static object _vdmObj;
        private static IVirtualDesktopManager _vdm;
        private static bool _vdmUnavailable = false;

        private static void EnsureStarted()
        {
            if (_thread != null) return;
            lock (_initLock)
            {
                if (_thread != null) return;
                Thread t = new Thread(RunLoop);
                t.IsBackground = true;
                t.SetApartmentState(ApartmentState.STA);
                t.Start();
                _thread = t;
            }
        }

        public static void Stop()
        {
            _stopped = true;
            try { _wake.Set(); } catch (Exception) { }
        }

        private static void PumpMessages()
        {
            Win32.MSG msg;
            while (Win32.PeekMessage(out msg, IntPtr.Zero, 0, 0, 1))
            {
                Win32.TranslateMessage(ref msg);
                Win32.DispatchMessage(ref msg);
            }
        }

        private static void ReleaseVdm()
        {
            if (_vdmObj != null)
            {
                try { if (Marshal.IsComObject(_vdmObj)) Marshal.ReleaseComObject(_vdmObj); }
                catch (Exception) { }
                _vdmObj = null;
                _vdm = null;
            }
        }

        private static bool CheckVdmOnSta(IntPtr hwnd)
        {
            if (_vdm == null && !_vdmUnavailable)
            {
                try
                {
                    Type t = Type.GetTypeFromCLSID(Win32.ClsidVirtualDesktopManager);
                    if (t == null) { _vdmUnavailable = true; return true; }
                    _vdmObj = Activator.CreateInstance(t);
                    _vdm = _vdmObj as IVirtualDesktopManager;
                    if (_vdm == null) { ReleaseVdm(); _vdmUnavailable = true; return true; }
                }
                catch (Exception) { ReleaseVdm(); _vdmUnavailable = true; return true; }
            }
            if (_vdm == null) return true;
            try
            {
                bool onCurrent;
                int hr = _vdm.IsWindowOnCurrentVirtualDesktop(hwnd, out onCurrent);
                return hr == 0 ? onCurrent : true;
            }
            catch (Exception) { ReleaseVdm(); return true; }
        }

        private static string TryGetClipText(TextDataFormat fmt)
        {
            try { return Clipboard.ContainsText(fmt) ? Clipboard.GetText(fmt) : null; }
            catch (Exception) { return null; }
        }

        private static ClipboardSnapshot CaptureClipboardOnSta(string textToSet, out uint seqAfter)
        {
            ClipboardSnapshot s = new ClipboardSnapshot();
            try
            {
                IDataObject curObj = Clipboard.GetDataObject();
                string[] fmts = curObj != null ? curObj.GetFormats() : null;
                s.WasEmpty = (fmts == null || fmts.Length == 0);
            }
            catch (Exception) { s.WasEmpty = false; }

            s.Text = TryGetClipText(TextDataFormat.UnicodeText);
            s.Rtf = TryGetClipText(TextDataFormat.Rtf);
            s.Html = TryGetClipText(TextDataFormat.Html);
            try { if (Clipboard.ContainsImage()) { using (Image img = Clipboard.GetImage()) { if (img != null) s.ClonedImage = new Bitmap(img); } } } catch (Exception) { }
            try
            {
                if (Clipboard.ContainsFileDropList())
                {
                    StringCollection src = Clipboard.GetFileDropList();
                    if (src != null && src.Count > 0)
                    {
                        s.FileDrop = new StringCollection();
                        foreach (string f in src) s.FileDrop.Add(f);
                    }
                }
            }
            catch (Exception) { }

            if (string.IsNullOrEmpty(textToSet)) Clipboard.Clear();
            else Clipboard.SetText(textToSet, TextDataFormat.UnicodeText);
            seqAfter = Win32.GetClipboardSequenceNumber();
            return s;
        }

        private static void RestoreClipboardOnSta(ClipboardSnapshot snap, uint expectedSeq)
        {
            if (snap == null || Win32.GetClipboardSequenceNumber() != expectedSeq) return;
            bool hasAny = snap.Text != null || snap.Rtf != null || snap.Html != null || snap.ClonedImage != null || (snap.FileDrop != null && snap.FileDrop.Count > 0);
            if (hasAny)
            {
                DataObject dobj = new DataObject();
                if (snap.Text != null) dobj.SetText(snap.Text, TextDataFormat.UnicodeText);
                if (snap.Rtf != null) dobj.SetText(snap.Rtf, TextDataFormat.Rtf);
                if (snap.Html != null) dobj.SetText(snap.Html, TextDataFormat.Html);
                if (snap.ClonedImage != null) dobj.SetImage(snap.ClonedImage);
                if (snap.FileDrop != null && snap.FileDrop.Count > 0) dobj.SetFileDropList(snap.FileDrop);
                Clipboard.SetDataObject(dobj, true);
            }
            else if (snap.WasEmpty)
            {
                Clipboard.Clear();
            }
        }

        private static void ExecuteItem(WorkItem item)
        {
            if (item.Op == OP_VDM_CHECK)
            {
                item.Result = CheckVdmOnSta(item.Hwnd);
            }
            else if (item.Op == OP_CLIP_GET)
            {
                item.Result = Clipboard.ContainsText() ? Clipboard.GetText(TextDataFormat.UnicodeText) : "";
            }
            else if (item.Op == OP_CLIP_SET)
            {
                if (string.IsNullOrEmpty(item.Text)) Clipboard.Clear();
                else Clipboard.SetText(item.Text, TextDataFormat.UnicodeText);
                item.Result = "ok";
            }
            else if (item.Op == OP_CLIP_SAVE_SET)
            {
                uint seq;
                item.Result = CaptureClipboardOnSta(item.Text, out seq);
                item.Seq = seq;
            }
            else if (item.Op == OP_CLIP_RESTORE)
            {
                RestoreClipboardOnSta(item.Snap, item.Seq);
            }
        }

        private static void RunLoop()
        {
            IntPtr[] handles = new IntPtr[] { _wake.SafeWaitHandle.DangerousGetHandle() };
            while (!_stopped)
            {
                PumpMessages();
                while (true)
                {
                    WorkItem item = null;
                    lock (_queueLock)
                    {
                        if (_queue.Count > 0) item = _queue.Dequeue();
                    }
                    if (item == null) break;
                    try { ExecuteItem(item); }
                    catch (Exception ex) { item.Error = ex; }
                    finally { item.Done.Set(); }
                    PumpMessages();
                }
                if (_stopped) break;
                Win32.MsgWaitForMultipleObjectsEx(1, handles, 200, 0x04FF, 0x0004);
            }
            ReleaseVdm();
        }

        private static WorkItem Submit(WorkItem item, int timeoutMs)
        {
            EnsureStarted();
            lock (_queueLock) { _queue.Enqueue(item); }
            _wake.Set();
            if (!item.Done.Wait(timeoutMs))
                throw new TimeoutException("STA operation timed out after " + timeoutMs + " ms");
            if (item.Error != null)
                throw item.Error;
            return item;
        }

        public static bool IsWindowOnCurrentDesktop(IntPtr hwnd)
        {
            if (hwnd == IntPtr.Zero || _vdmUnavailable) return true;
            try
            {
                WorkItem w = Submit(new WorkItem { Op = OP_VDM_CHECK, Hwnd = hwnd }, 1500);
                return w.Result is bool ? (bool)w.Result : true;
            }
            catch (Exception) { return true; }
        }

        public static string RunClipboard(bool isSet, string text)
        {
            WorkItem w = Submit(new WorkItem { Op = isSet ? OP_CLIP_SET : OP_CLIP_GET, Text = text }, 3000);
            return (w.Result as string) ?? "";
        }

        public static ClipboardSnapshot SaveAndSetClipboard(string text, out uint seqAfter)
        {
            WorkItem w = Submit(new WorkItem { Op = OP_CLIP_SAVE_SET, Text = text }, 3000);
            seqAfter = w.Seq;
            return (ClipboardSnapshot)w.Result;
        }

        public static void RestoreClipboardIfUnchanged(ClipboardSnapshot snap, uint expectedSeq)
        {
            if (snap == null) return;
            try { Submit(new WorkItem { Op = OP_CLIP_RESTORE, Snap = snap, Seq = expectedSeq }, 3000); }
            catch (Exception) { }
        }
    }

    internal static class Win32
    {
        public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
        [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
        [DllImport("kernel32.dll")] public static extern IntPtr GetCurrentProcess();
        [DllImport("kernel32.dll", SetLastError = true)] public static extern bool K32GetProcessMemoryInfo(IntPtr Process, out PROCESS_MEMORY_COUNTERS ppsmemCounters, uint cb);
        [DllImport("kernel32.dll", SetLastError = true)] public static extern bool ProcessIdToSessionId(uint dwProcessId, out uint pSessionId);
        [DllImport("kernel32.dll")] public static extern uint WTSGetActiveConsoleSessionId();
        [DllImport("kernel32.dll", SetLastError = true)] public static extern IntPtr OpenProcess(uint dwDesiredAccess, bool bInheritHandle, uint dwProcessId);
        [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)] public static extern bool QueryFullProcessImageName(IntPtr hProcess, uint dwFlags, StringBuilder lpExeName, ref uint lpdwSize);
        [DllImport("kernel32.dll", SetLastError = true)] public static extern bool CloseHandle(IntPtr hObject);
        [DllImport("user32.dll")] public static extern bool SetProcessDpiAwarenessContext(IntPtr dpiFlag);
        [DllImport("user32.dll")] public static extern IntPtr SetThreadDpiAwarenessContext(IntPtr dpiFlag);
        [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
        [DllImport("user32.dll", SetLastError = true)] public static extern IntPtr OpenInputDesktop(uint dwFlags, bool fInherit, uint dwDesiredAccess);
        [DllImport("user32.dll", SetLastError = true)] public static extern bool CloseDesktop(IntPtr hDesktop);
        [DllImport("user32.dll", SetLastError = true, CharSet = CharSet.Unicode)] public static extern bool GetUserObjectInformation(IntPtr hObj, int nIndex, byte[] pvInfo, uint nLength, out uint lpnLengthNeeded);
        [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
        [DllImport("user32.dll")] public static extern IntPtr GetWindow(IntPtr hWnd, uint uCmd);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowText(IntPtr hWnd, StringBuilder lpString, int nMaxCount);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowTextLength(IntPtr hWnd);
        [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
        [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
        [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);
        [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
        [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr hWnd);
        [DllImport("user32.dll")] public static extern bool AttachThreadInput(uint idAttach, uint idAttachTo, bool fAttach);
        [DllImport("user32.dll")] public static extern bool AllowSetForegroundWindow(int dwProcessId);
        [DllImport("user32.dll")] public static extern void SwitchToThisWindow(IntPtr hWnd, bool fAltTab);
        [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
        [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr hWnd);
        [DllImport("user32.dll")] public static extern bool IsZoomed(IntPtr hWnd);
        [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);
        [DllImport("dwmapi.dll")] public static extern int DwmGetWindowAttribute(IntPtr hwnd, int dwAttribute, out RECT pvAttribute, int cbAttribute);
        [DllImport("dwmapi.dll")] public static extern int DwmGetWindowAttribute(IntPtr hwnd, int dwAttribute, out int pvAttribute, int cbAttribute);
        [DllImport("user32.dll", SetLastError = true)] public static extern bool SetWindowPos(IntPtr hWnd, IntPtr hWndInsertAfter, int X, int Y, int cx, int cy, uint uFlags);
        [DllImport("user32.dll", SetLastError = true)] public static extern bool PostMessage(IntPtr hWnd, uint Msg, IntPtr wParam, IntPtr lParam);
        [DllImport("user32.dll")] public static extern bool SetCursorPos(int X, int Y);
        [DllImport("user32.dll")] public static extern uint SendInput(uint nInputs, INPUT[] pInputs, int cbSize);
        [DllImport("user32.dll")] public static extern uint MapVirtualKey(uint uCode, uint uMapType);
        [DllImport("user32.dll")] public static extern uint GetClipboardSequenceNumber();
        [DllImport("user32.dll")] public static extern IntPtr MonitorFromPoint(POINT pt, uint dwFlags);
        [DllImport("shcore.dll")] public static extern int GetDpiForMonitor(IntPtr hmonitor, int dpiType, out uint dpiX, out uint dpiY);
        [DllImport("user32.dll")] public static extern uint MsgWaitForMultipleObjectsEx(uint nCount, IntPtr[] pHandles, uint dwMilliseconds, uint dwWakeMask, uint dwFlags);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern bool PeekMessage(out MSG lpMsg, IntPtr hWnd, uint wMsgFilterMin, uint wMsgFilterMax, uint wRemoveMsg);
        [DllImport("user32.dll")] public static extern bool TranslateMessage(ref MSG lpMsg);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern IntPtr DispatchMessage(ref MSG lpMsg);

        [StructLayout(LayoutKind.Sequential)]
        public struct PROCESS_MEMORY_COUNTERS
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
        }

        [StructLayout(LayoutKind.Sequential)] public struct POINT { public int X; public int Y; }
        [StructLayout(LayoutKind.Sequential)] public struct MSG { public IntPtr hwnd; public uint message; public IntPtr wParam; public IntPtr lParam; public uint time; public POINT pt; }
        [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left; public int Top; public int Right; public int Bottom; }
        [StructLayout(LayoutKind.Sequential)] public struct INPUT { public uint type; public InputUnion u; }
        [StructLayout(LayoutKind.Explicit)] public struct InputUnion { [FieldOffset(0)] public MOUSEINPUT mi; [FieldOffset(0)] public KEYBDINPUT ki; [FieldOffset(0)] public HARDWAREINPUT hi; }
        [StructLayout(LayoutKind.Sequential)] public struct MOUSEINPUT { public int dx; public int dy; public uint mouseData; public uint dwFlags; public uint time; public IntPtr dwExtraInfo; }
        [StructLayout(LayoutKind.Sequential)] public struct KEYBDINPUT { public ushort wVk; public ushort wScan; public uint dwFlags; public uint time; public IntPtr dwExtraInfo; }
        [StructLayout(LayoutKind.Sequential)] public struct HARDWAREINPUT { public uint uMsg; public ushort wParamL; public ushort wParamH; }

        public const int DWMWA_CLOAKED = 14;
        public const uint MONITOR_DEFAULTTONULL = 0;
        public const uint GW_ENABLEDPOPUP = 6;
        public static readonly IntPtr ExtraInfoTag = new IntPtr(0x57534732);
        public static readonly Guid ClsidVirtualDesktopManager = new Guid("aa509086-5ca9-4c25-8f95-589d3c07b48a");

        private static readonly ushort[] ExtendedVks = new ushort[]
        {
            0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2C, 0x2D, 0x2E,
            0x5B, 0x5C, 0x5D, 0x6F, 0x90, 0xA3, 0xA5
        };

        public static double GetSelfRamMb()
        {
            try
            {
                PROCESS_MEMORY_COUNTERS pmc;
                pmc.cb = (uint)Marshal.SizeOf(typeof(PROCESS_MEMORY_COUNTERS));
                if (K32GetProcessMemoryInfo(GetCurrentProcess(), out pmc, pmc.cb))
                    return Math.Round(pmc.WorkingSetSize.ToUInt64() / (1024.0 * 1024.0), 1);
            }
            catch (Exception) { }
            using (Process me = Process.GetCurrentProcess())
                return Math.Round(me.WorkingSet64 / (1024.0 * 1024.0), 1);
        }

        public static void EnablePerMonitorV2()
        {
            try { if (!SetProcessDpiAwarenessContext(new IntPtr(-4))) SetProcessDPIAware(); }
            catch { try { SetProcessDPIAware(); } catch { } }
        }

        public static void EnsureThreadDpiAware()
        {
            try { SetThreadDpiAwarenessContext(new IntPtr(-4)); }
            catch (Exception) { }
        }

        public static void ValidatePointOnMonitor(int x, int y)
        {
            POINT pt;
            pt.X = x;
            pt.Y = y;
            if (MonitorFromPoint(pt, MONITOR_DEFAULTTONULL) == IntPtr.Zero)
                throw new AgentException("point_off_screen", "Point (" + x + ", " + y + ") is outside all active monitors", x, y);
        }

        public static void FocusWindowPreserveState(IntPtr hwnd)
        {
            if (IsIconic(hwnd)) ShowWindow(hwnd, 9);
            SwitchToThisWindow(hwnd, true);
            SetForegroundWindow(hwnd);
            if (GetForegroundWindow() == hwnd) return;

            uint curTid = GetCurrentThreadId();
            IntPtr fg = GetForegroundWindow();
            uint p;
            uint fgTid = fg != IntPtr.Zero ? GetWindowThreadProcessId(fg, out p) : 0u;
            uint tgtTid = GetWindowThreadProcessId(hwnd, out p);
            bool attFg = false, attTgt = false;
            try
            {
                if (fgTid != 0u && fgTid != curTid) attFg = AttachThreadInput(curTid, fgTid, true);
                if (tgtTid != 0u && tgtTid != curTid && tgtTid != fgTid) attTgt = AttachThreadInput(curTid, tgtTid, true);
                AllowSetForegroundWindow(-1);
                BringWindowToTop(hwnd);
                SetForegroundWindow(hwnd);
            }
            finally
            {
                if (attTgt) AttachThreadInput(curTid, tgtTid, false);
                if (attFg) AttachThreadInput(curTid, fgTid, false);
            }
            if (GetForegroundWindow() == hwnd) return;

            try { SendVkCombo(new ushort[] { 0x12 }); AllowSetForegroundWindow(-1); BringWindowToTop(hwnd); SetForegroundWindow(hwnd); }
            catch (Exception) { }
        }

        private static void SendInputsChecked(INPUT[] inputs)
        {
            if (inputs == null || inputs.Length == 0) return;
            uint expected = (uint)inputs.Length;
            uint sent = SendInput(expected, inputs, Marshal.SizeOf(typeof(INPUT)));
            if (sent < expected)
                throw new AgentException("input_blocked", "SendInput was blocked (possible UIPI/UAC or secure desktop)", (int)sent, (int)expected);
        }

        private static void SendMouseEvent(uint flags, uint mouseData)
        {
            INPUT[] inp = new INPUT[1];
            inp[0].type = 0;
            inp[0].u.mi.dwFlags = flags;
            inp[0].u.mi.mouseData = mouseData;
            inp[0].u.mi.dwExtraInfo = ExtraInfoTag;
            SendInputsChecked(inp);
        }

        private static void SetCursorChecked(int x, int y)
        {
            if (!SetCursorPos(x, y))
                throw new AgentException("input_blocked", "SetCursorPos failed (possible UIPI or secure desktop)", 0, 1);
        }

        public static void MouseClick(int x, int y, bool rightButton, bool doubleClick)
        {
            ValidatePointOnMonitor(x, y);
            SetCursorChecked(x, y);
            Thread.Sleep(25);
            uint down = rightButton ? 0x0008u : 0x0002u;
            uint up = rightButton ? 0x0010u : 0x0004u;
            int times = doubleClick ? 2 : 1;
            for (int i = 0; i < times; i++)
            {
                INPUT[] inp = new INPUT[2];
                inp[0].type = 0; inp[0].u.mi.dwFlags = down; inp[0].u.mi.dwExtraInfo = ExtraInfoTag;
                inp[1].type = 0; inp[1].u.mi.dwFlags = up; inp[1].u.mi.dwExtraInfo = ExtraInfoTag;
                SendInputsChecked(inp);
                if (i == 0 && doubleClick) Thread.Sleep(55);
            }
        }

        public static void MouseDrag(int x1, int y1, int x2, int y2, int steps, int stepMs, bool rightButton)
        {
            ValidatePointOnMonitor(x1, y1);
            ValidatePointOnMonitor(x2, y2);
            steps = Math.Max(2, Math.Min(100, steps));
            stepMs = Math.Max(5, Math.Min(200, stepMs));
            uint down = rightButton ? 0x0008u : 0x0002u;
            uint up = rightButton ? 0x0010u : 0x0004u;

            SetCursorChecked(x1, y1);
            Thread.Sleep(35);
            SendMouseEvent(down, 0);
            bool released = false;
            try
            {
                Thread.Sleep(25);
                for (int i = 1; i <= steps; i++)
                {
                    SetCursorChecked(x1 + (int)Math.Round((x2 - x1) * (i / (double)steps)), y1 + (int)Math.Round((y2 - y1) * (i / (double)steps)));
                    Thread.Sleep(stepMs);
                }
                SendMouseEvent(up, 0);
                released = true;
            }
            finally
            {
                if (!released) { try { SendMouseEvent(up, 0); } catch (Exception) { } }
            }
        }

        public static void MouseScroll(int x, int y, int delta)
        {
            ValidatePointOnMonitor(x, y);
            SetCursorChecked(x, y);
            Thread.Sleep(25);
            SendMouseEvent(0x0800u, unchecked((uint)delta));
        }

        private static INPUT MakeVkInput(ushort vk, bool keyUp)
        {
            uint ext = Array.IndexOf(ExtendedVks, vk) >= 0 ? 0x0001u : 0u;
            ushort scan = (ushort)(MapVirtualKey(vk, 0) & 0xFF);
            INPUT inp = new INPUT();
            inp.type = 1;
            inp.u.ki.wVk = vk;
            inp.u.ki.wScan = scan;
            inp.u.ki.dwFlags = ext | (keyUp ? 0x0002u : 0u);
            inp.u.ki.dwExtraInfo = ExtraInfoTag;
            return inp;
        }

        private static INPUT MakeUnicodeInput(char c, bool keyUp)
        {
            INPUT inp = new INPUT();
            inp.type = 1;
            inp.u.ki.wScan = (ushort)c;
            inp.u.ki.dwFlags = 0x0004u | (keyUp ? 0x0002u : 0u);
            inp.u.ki.dwExtraInfo = ExtraInfoTag;
            return inp;
        }

        public static void SendUnicodeText(string text)
        {
            if (string.IsNullOrEmpty(text)) return;
            const int MAX_CHUNK_INPUTS = 128;
            List<INPUT> batch = new List<INPUT>(MAX_CHUNK_INPUTS);

            for (int i = 0; i < text.Length; i++)
            {
                char c = text[i];
                if (c == '\r' && i + 1 < text.Length && text[i + 1] == '\n') continue;

                if (c == '\n' || c == '\r')
                {
                    batch.Add(MakeVkInput(0x0D, false));
                    batch.Add(MakeVkInput(0x0D, true));
                }
                else if (c == '\t')
                {
                    batch.Add(MakeVkInput(0x09, false));
                    batch.Add(MakeVkInput(0x09, true));
                }
                else if (char.IsHighSurrogate(c) && i + 1 < text.Length && char.IsLowSurrogate(text[i + 1]))
                {
                    char low = text[++i];
                    if (batch.Count + 4 > MAX_CHUNK_INPUTS && batch.Count > 0)
                    {
                        SendInputsChecked(batch.ToArray());
                        batch.Clear();
                        Thread.Sleep(0);
                    }
                    batch.Add(MakeUnicodeInput(c, false));
                    batch.Add(MakeUnicodeInput(c, true));
                    batch.Add(MakeUnicodeInput(low, false));
                    batch.Add(MakeUnicodeInput(low, true));
                }
                else
                {
                    batch.Add(MakeUnicodeInput(c, false));
                    batch.Add(MakeUnicodeInput(c, true));
                }

                if (batch.Count >= MAX_CHUNK_INPUTS)
                {
                    SendInputsChecked(batch.ToArray());
                    batch.Clear();
                    if (i + 1 < text.Length) Thread.Sleep(0);
                }
            }

            if (batch.Count > 0) SendInputsChecked(batch.ToArray());
        }

        public static void SendVkCombo(ushort[] vks)
        {
            if (vks == null || vks.Length == 0) return;
            int n = vks.Length;
            INPUT[] inp = new INPUT[n * 2];
            for (int i = 0; i < n; i++) inp[i] = MakeVkInput(vks[i], false);
            for (int i = 0; i < n; i++) inp[n + i] = MakeVkInput(vks[n - 1 - i], true);
            SendInputsChecked(inp);
        }

        public static string GetWindowTitle(IntPtr hwnd)
        {
            if (hwnd == IntPtr.Zero) return "";
            int len = GetWindowTextLength(hwnd);
            if (len <= 0) return "";
            StringBuilder sb = new StringBuilder(Math.Min(len + 1, 513));
            GetWindowText(hwnd, sb, sb.Capacity);
            return sb.ToString();
        }

        public static uint GetWindowPid(IntPtr hwnd)
        {
            if (hwnd == IntPtr.Zero) return 0;
            uint pid;
            GetWindowThreadProcessId(hwnd, out pid);
            return pid;
        }

        public static string GetProcessNameFast(uint pid, Dictionary<uint, string> cache)
        {
            if (pid == 0) return "";
            string cached;
            if (cache != null && cache.TryGetValue(pid, out cached)) return cached;

            string name = "";
            IntPtr hProc = OpenProcess(0x1000u, false, pid);
            if (hProc != IntPtr.Zero)
            {
                try
                {
                    StringBuilder sb = new StringBuilder(512);
                    uint size = (uint)sb.Capacity;
                    if (QueryFullProcessImageName(hProc, 0, sb, ref size) && size > 0)
                        name = Path.GetFileNameWithoutExtension(sb.ToString()) ?? "";
                }
                catch (Exception) { }
                finally { try { CloseHandle(hProc); } catch (Exception) { } }
            }
            if (string.IsNullOrEmpty(name))
            {
                try { using (Process pr = Process.GetProcessById(unchecked((int)pid))) name = pr.ProcessName ?? ""; }
                catch (Exception) { }
            }
            if (cache != null) cache[pid] = name;
            return name;
        }

        public static int GetWindowCloakedState(IntPtr hwnd)
        {
            try
            {
                int cloaked;
                if (DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, out cloaked, Marshal.SizeOf(typeof(int))) == 0)
                    return cloaked;
            }
            catch (Exception) { }
            return 0;
        }

        private sealed class EnumState
        {
            public string Query;
            public int Limit;
            public bool SkipAllCloaked;
            public readonly List<WindowInfo> Results = new List<WindowInfo>();
            public readonly Dictionary<uint, string> PidCache = new Dictionary<uint, string>();

            public bool Callback(IntPtr hWnd, IntPtr lParam)
            {
                if (hWnd == IntPtr.Zero || !IsWindowVisible(hWnd)) return true;
                string title = GetWindowTitle(hWnd);
                if (string.IsNullOrEmpty(title)) return true;
                int cloaked = GetWindowCloakedState(hWnd);
                if (SkipAllCloaked && cloaked != 0) return true;
                if (!SkipAllCloaked && (cloaked & 1) != 0) return true;

                uint pid;
                GetWindowThreadProcessId(hWnd, out pid);
                string pname = GetProcessNameFast(pid, PidCache);

                if (string.IsNullOrEmpty(Query) ||
                    pname.IndexOf(Query, StringComparison.OrdinalIgnoreCase) >= 0 ||
                    title.IndexOf(Query, StringComparison.OrdinalIgnoreCase) >= 0)
                {
                    Results.Add(new WindowInfo { Hwnd = hWnd, Pid = pid, ProcessName = pname, Title = title, Cloaked = cloaked != 0 });
                    if (Limit > 0 && Results.Count >= Limit) return false;
                }
                return true;
            }
        }

        public static List<WindowInfo> EnumerateTopLevelWindows(string query, int limit, bool skipAllCloaked)
        {
            EnumState st = new EnumState { Query = query, Limit = limit, SkipAllCloaked = skipAllCloaked };
            EnumWindowsProc cb = st.Callback;
            EnumWindows(cb, IntPtr.Zero);
            GC.KeepAlive(cb);
            return st.Results;
        }

        public static void GetMonitorDpi(Rectangle bounds, out uint dpiX, out uint dpiY)
        {
            dpiX = 96;
            dpiY = 96;
            try
            {
                POINT pt;
                pt.X = bounds.X + bounds.Width / 2;
                pt.Y = bounds.Y + bounds.Height / 2;
                IntPtr hMon = MonitorFromPoint(pt, 2);
                if (hMon != IntPtr.Zero)
                {
                    uint x, y;
                    if (GetDpiForMonitor(hMon, 0, out x, out y) == 0 && x > 0 && y > 0) { dpiX = x; dpiY = y; }
                }
            }
            catch (Exception) { }
        }

        public static bool TryGetWindowRect(IntPtr hwnd, out Rectangle rect)
        {
            rect = Rectangle.Empty;
            if (hwnd == IntPtr.Zero) return false;
            RECT r = new RECT();
            bool got = false;
            try { got = (DwmGetWindowAttribute(hwnd, 9, out r, Marshal.SizeOf(typeof(RECT))) == 0 && r.Right > r.Left && r.Bottom > r.Top); } catch (Exception) { }
            if (!got) { try { got = (GetWindowRect(hwnd, out r) && r.Right > r.Left && r.Bottom > r.Top); } catch (Exception) { } }
            if (got) { rect = new Rectangle(r.Left, r.Top, r.Right - r.Left, r.Bottom - r.Top); return true; }
            return false;
        }
    }

    internal static class Program
    {
        private const string VERSION = "2.0.1";
        private const int MAX_REQ_BYTES = 1024 * 1024;
        private const int MAX_BATCH_STEPS = 100;
        private const int MAX_CONCURRENT_CLIENTS = 32;
        private const int READ_DEADLINE_MS = 5000;
        private const int KEEP_ALIVE_IDLE_MS = 60000;
        private static int _port = 18799;
        private static string _tokenPath;
        private static byte[] _tokenBytes;
        private static volatile bool _running = true;
        private static volatile TcpListener _listener;
        private static int _activeClients = 0;
        private static readonly SemaphoreSlim _clientSlots = new SemaphoreSlim(MAX_CONCURRENT_CLIENTS, MAX_CONCURRENT_CLIENTS);
        private static readonly SemaphoreSlim _uiaGate = new SemaphoreSlim(2, 2);
        private static readonly object _inputLock = new object();
        private static readonly object _captureLock = new object();
        private static readonly object _annotationLock = new object();
        private static string _annotId;
        private static IntPtr _annotHwnd;
        private static string _annotLayout;
        private static DateTime _annotTime;
        private static Dictionary<int, Dictionary<string, object>> _annotMap;
        private static readonly UTF8Encoding Utf8NoBom = new UTF8Encoding(false);
        private static readonly int CurrentPid;
        private static readonly int CurrentSessionId;
        private static readonly ImageCodecInfo JpegCodec;
        private static readonly Dictionary<string, ushort> VkMap;
        private static readonly HashSet<string> InteractiveTypes;
        private static Font _badgeFont;

        static Program()
        {
            ImageCodecInfo[] encs = ImageCodecInfo.GetImageEncoders();
            for (int i = 0; i < encs.Length; i++)
            {
                if (encs[i].FormatID == ImageFormat.Jpeg.Guid) { JpegCodec = encs[i]; break; }
            }

            VkMap = new Dictionary<string, ushort>(StringComparer.OrdinalIgnoreCase);
            string vkSpec =
                "enter=0D|return=0D|esc=1B|escape=1B|tab=09|backspace=08|back=08|delete=2E|del=2E|insert=2D|ins=2D|" +
                "space=20|printscreen=2C|prtsc=2C|snapshot=2C|up=26|down=28|left=25|right=27|home=24|end=23|" +
                "pgup=21|pageup=21|page_up=21|pgdn=22|pagedown=22|page_down=22|" +
                "capslock=14|caps=14|numlock=90|scrolllock=91|pause=13|break=13|" +
                "ctrl=11|control=11|lctrl=A2|rctrl=A3|alt=12|lalt=A4|ralt=A5|shift=10|lshift=A0|rshift=A1|" +
                "win=5B|lwin=5B|rwin=5C|apps=5D|menu=5D|contextmenu=5D|" +
                "multiply=6A|add=6B|subtract=6D|decimal=6E|divide=6F|" +
                "volumemute=AD|volumedown=AE|volumeup=AF|medianext=B0|mediaprev=B1|mediastop=B2|mediaplaypause=B3|" +
                "browserback=A6|browserforward=A7|browserrefresh=A8|" +
                ",=BC|.=BE|/=BF|-=BD|plus=BB|+=BB|;=BA|'=DE|[=DB|]=DD|\\=DC|`=C0";
            string[] pairs = vkSpec.Split('|');
            for (int i = 0; i < pairs.Length; i++)
            {
                int eq = pairs[i].LastIndexOf('=');
                if (eq > 0)
                    VkMap[pairs[i].Substring(0, eq)] = ushort.Parse(pairs[i].Substring(eq + 1), NumberStyles.HexNumber, CultureInfo.InvariantCulture);
            }
            VkMap["="] = 0xBB;

            InteractiveTypes = new HashSet<string>();
            string[] ctNames = "Button,Edit,CheckBox,RadioButton,MenuItem,TabItem,Hyperlink,ListItem,ComboBox,TreeItem,Document,Text,DataItem,Slider,Spinner,SplitButton,HeaderItem".Split(',');
            for (int i = 0; i < ctNames.Length; i++) InteractiveTypes.Add("ControlType." + ctNames[i]);

            using (Process me = Process.GetCurrentProcess())
            {
                CurrentPid = me.Id;
                int fallbackSid = me.SessionId;
                try
                {
                    uint sid;
                    CurrentSessionId = Win32.ProcessIdToSessionId(unchecked((uint)CurrentPid), out sid) ? unchecked((int)sid) : fallbackSid;
                }
                catch (Exception) { CurrentSessionId = fallbackSid; }
            }
        }

        private static void Fail(Dictionary<string, object> resp, string code, string msg)
        {
            resp["ok"] = false;
            if (!string.IsNullOrEmpty(code)) resp["error_code"] = code;
            resp["error"] = msg;
        }

        private static void AttachSession(Dictionary<string, object> resp, int sessionId, bool isActiveConsole)
        {
            resp["session_id"] = sessionId;
            resp["is_active_console"] = isActiveConsole;
        }

        private static Dictionary<string, object> MakeFocusedDict(WindowInfo w, bool withState)
        {
            var d = new Dictionary<string, object> { { "process", w.ProcessName }, { "pid", (int)w.Pid }, { "title", w.Title } };
            if (withState)
            {
                d["maximized"] = Win32.IsZoomed(w.Hwnd);
                d["minimized"] = Win32.IsIconic(w.Hwnd);
            }
            return d;
        }

        [MTAThread]
        public static void Main(string[] args)
        {
            Win32.EnablePerMonitorV2();

            string sshDir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".ssh");
            _tokenPath = Path.Combine(sshDir, "win-ssh-gui.token");

            for (int i = 0; i < args.Length; i++)
            {
                if (args[i] == "--port" && i + 1 < args.Length)
                {
                    int parsed;
                    if (int.TryParse(args[++i], out parsed) && parsed >= 1 && parsed <= 65535) _port = parsed;
                }
                else if (args[i] == "--token-file" && i + 1 < args.Length)
                {
                    _tokenPath = args[++i];
                }
            }

            bool createdNew;
            using (Mutex mutex = new Mutex(true, "Local\\WinSshGui-Listener-" + _port, out createdNew))
            {
                if (!createdNew) return;

                // Bind listening socket FIRST so port conflicts never touch or overwrite the token file
                TcpListener listener = new TcpListener(IPAddress.Loopback, _port);
                listener.Server.ExclusiveAddressUse = true;
                _listener = listener;
                listener.Start();

                try
                {
                    string tokDir = Path.GetDirectoryName(_tokenPath);
                    if (!string.IsNullOrEmpty(tokDir)) EnsureTokenDirectorySecure(tokDir);
                    EnsurePathSafeNoReparsePoints(_tokenPath);

                    string token = "";
                    if (File.Exists(_tokenPath))
                    {
                        HardenTokenAcl(_tokenPath);
                        token = File.ReadAllText(_tokenPath, Encoding.UTF8).Trim().TrimStart('\uFEFF');
                    }
                    if (string.IsNullOrEmpty(token) || token.Length < 16)
                    {
                        byte[] buf = new byte[24];
                        using (RandomNumberGenerator rng = RandomNumberGenerator.Create()) rng.GetBytes(buf);
                        token = BitConverter.ToString(buf).Replace("-", "").ToLowerInvariant();
                        WriteTokenSecurely(_tokenPath, token);
                    }
                    _tokenBytes = Utf8NoBom.GetBytes(token);
                }
                catch
                {
                    StopListenerSafe();
                    throw;
                }

                while (_running)
                {
                    TcpClient accepted;
                    try { accepted = listener.AcceptTcpClient(); }
                    catch (Exception)
                    {
                        if (!_running) break;
                        Thread.Sleep(50);
                        continue;
                    }

                    if (!_clientSlots.Wait(0))
                    {
                        RejectBusyClient(accepted);
                        continue;
                    }

                    Interlocked.Increment(ref _activeClients);
                    try { ThreadPool.QueueUserWorkItem(HandleClientWorker, accepted); }
                    catch (Exception)
                    {
                        try { accepted.Close(); } catch (Exception) { }
                        Interlocked.Decrement(ref _activeClients);
                        _clientSlots.Release();
                    }
                }

                StopListenerSafe();
                int shutdownWaitMs = 0;
                while (Interlocked.CompareExchange(ref _activeClients, 0, 0) > 0 && shutdownWaitMs < 2000)
                {
                    Thread.Sleep(25);
                    shutdownWaitMs += 25;
                }
                StaWorker.Stop();
            }
        }

        private static void StopListenerSafe()
        {
            TcpListener l = _listener;
            if (l != null)
            {
                try { l.Stop(); } catch (Exception) { }
            }
        }

        private static void RejectBusyClient(TcpClient client)
        {
            try
            {
                client.NoDelay = true;
                client.SendTimeout = 200;
                using (NetworkStream ns = client.GetStream())
                {
                    byte[] msg = Utf8NoBom.GetBytes("{\"ok\":false,\"error_code\":\"server_busy\",\"error\":\"Too many concurrent connections\"}\n");
                    ns.Write(msg, 0, msg.Length);
                    ns.Flush();
                }
            }
            catch (Exception) { }
            finally { try { client.Close(); } catch (Exception) { } }
        }

        private static void HandleClientWorker(object state)
        {
            TcpClient client = (TcpClient)state;
            try
            {
                client.NoDelay = true;
                client.ReceiveTimeout = READ_DEADLINE_MS;
                client.SendTimeout = 20000;
                HandleClient(client);
            }
            catch (Exception) { }
            finally
            {
                try { client.Close(); } catch (Exception) { }
                Interlocked.Decrement(ref _activeClients);
                _clientSlots.Release();
                if (!_running) StopListenerSafe();
            }
        }

        private static void GetOwnerSids(out SecurityIdentifier me, out SecurityIdentifier sys)
        {
            using (WindowsIdentity id = WindowsIdentity.GetCurrent())
            {
                me = id.User;
                if (me == null) throw new InvalidOperationException("Cannot resolve current Windows user SID");
            }
            sys = new SecurityIdentifier(WellKnownSidType.LocalSystemSid, null);
        }

        private static DirectorySecurity BuildOwnerOnlyDirectorySecurity()
        {
            SecurityIdentifier me, sys; GetOwnerSids(out me, out sys);
            DirectorySecurity sec = new DirectorySecurity();
            sec.SetAccessRuleProtection(true, false);
            sec.AddAccessRule(new FileSystemAccessRule(me, FileSystemRights.FullControl, InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit, PropagationFlags.None, AccessControlType.Allow));
            sec.AddAccessRule(new FileSystemAccessRule(sys, FileSystemRights.FullControl, InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit, PropagationFlags.None, AccessControlType.Allow));
            return sec;
        }

        private static void EnsurePathSafeNoReparsePoints(string path)
        {
            if (string.IsNullOrEmpty(path)) return;
            string cur = Path.GetFullPath(path);
            string root = Path.GetPathRoot(cur);
            while (!string.IsNullOrEmpty(cur))
            {
                if (!string.IsNullOrEmpty(root) && string.Equals(cur, root, StringComparison.OrdinalIgnoreCase)) break;
                if ((File.Exists(cur) || Directory.Exists(cur)) && (File.GetAttributes(cur) & FileAttributes.ReparsePoint) != 0)
                    throw new UnauthorizedAccessException("Refusing symlink/reparse point: " + cur);
                string parent = Path.GetDirectoryName(cur);
                if (string.IsNullOrEmpty(parent) || string.Equals(parent, cur, StringComparison.OrdinalIgnoreCase)) break;
                cur = parent;
            }
        }

        private static void EnsureTokenDirectorySecure(string dirPath)
        {
            EnsurePathSafeNoReparsePoints(dirPath);
            if (!Directory.Exists(dirPath))
            {
                Directory.CreateDirectory(dirPath, BuildOwnerOnlyDirectorySecurity());
                EnsurePathSafeNoReparsePoints(dirPath);
            }
        }

        private static FileSecurity BuildOwnerOnlyFileSecurity()
        {
            SecurityIdentifier me, sys; GetOwnerSids(out me, out sys);
            FileSecurity sec = new FileSecurity();
            sec.SetAccessRuleProtection(true, false);
            sec.AddAccessRule(new FileSystemAccessRule(me, FileSystemRights.FullControl, AccessControlType.Allow));
            sec.AddAccessRule(new FileSystemAccessRule(sys, FileSystemRights.FullControl, AccessControlType.Allow));
            return sec;
        }

        private static void HardenTokenAcl(string path)
        {
            EnsurePathSafeNoReparsePoints(path);
            FileSecurity sec = BuildOwnerOnlyFileSecurity();
            File.SetAccessControl(path, sec);
        }

        private static void WriteTokenSecurely(string path, string token)
        {
            EnsurePathSafeNoReparsePoints(path);
            FileSecurity sec = BuildOwnerOnlyFileSecurity();
            string tmpPath = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                using (File.Create(tmpPath, 4096, FileOptions.None, sec)) { }
                HardenTokenAcl(tmpPath);

                byte[] data = Utf8NoBom.GetBytes(token);
                using (FileStream fs = new FileStream(tmpPath, FileMode.Open, FileAccess.Write, FileShare.None))
                {
                    fs.Write(data, 0, data.Length);
                    fs.Flush(true);
                }

                EnsurePathSafeNoReparsePoints(path);
                if (File.Exists(path)) File.Replace(tmpPath, path, null, true);
                else File.Move(tmpPath, path);
                HardenTokenAcl(path);
            }
            catch
            {
                try { if (File.Exists(tmpPath)) File.Delete(tmpPath); } catch (Exception) { }
                throw;
            }
        }

        private static bool FixedTimeBytesEquals(byte[] a, byte[] b)
        {
            if (a == null || b == null || a.Length != b.Length) return false;
            int diff = 0;
            for (int i = 0; i < a.Length; i++) diff |= (a[i] ^ b[i]);
            return diff == 0;
        }

        private static string ComputeHmacHex(byte[] key, string message)
        {
            using (HMACSHA256 hmac = new HMACSHA256(key))
            {
                byte[] digest = hmac.ComputeHash(Utf8NoBom.GetBytes(message));
                return BitConverter.ToString(digest).Replace("-", "").ToLowerInvariant();
            }
        }

        private static string GenerateNonceHex()
        {
            byte[] buf = new byte[16];
            using (RandomNumberGenerator rng = RandomNumberGenerator.Create()) rng.GetBytes(buf);
            return BitConverter.ToString(buf).Replace("-", "").ToLowerInvariant();
        }

        private static void WriteJsonResponse(NetworkStream ns, JavaScriptSerializer json, Dictionary<string, object> resp)
        {
            string outJson;
            try { outJson = json.Serialize(resp); }
            catch (Exception ex) { outJson = json.Serialize(new Dictionary<string, object> { { "ok", false }, { "error", "Serialization error: " + ex.Message } }); }
            byte[] outBytes = Utf8NoBom.GetBytes(outJson + "\n");
            ns.Write(outBytes, 0, outBytes.Length);
        }

        private static void HandleClient(TcpClient client)
        {
            JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = 32 * 1024 * 1024 };
            BufferedLineReader reader = new BufferedLineReader();
            bool sessionAuthed = false;
            bool keepAlive = false;
            string pendingServerNonce = null;
            int challengeCount = 0;

            using (NetworkStream ns = client.GetStream())
            {
                while (_running)
                {
                    bool allowIdleClose = (keepAlive && sessionAuthed);
                    int idleTimeout = allowIdleClose ? KEEP_ALIVE_IDLE_MS : READ_DEADLINE_MS;
                    Dictionary<string, object> resp;
                    string action = "";
                    bool closeAfter = false;

                    try
                    {
                        string line = reader.ReadLine(ns, MAX_REQ_BYTES, idleTimeout, READ_DEADLINE_MS, allowIdleClose);
                        if (line == null) break;
                        if (string.IsNullOrWhiteSpace(line)) continue;

                        var req = json.Deserialize<Dictionary<string, object>>(line);
                        if (req == null)
                        {
                            resp = new Dictionary<string, object> { { "ok", false }, { "error", "Invalid JSON request" } };
                            closeAfter = true;
                        }
                        else
                        {
                            action = GetStr(req, "action", "");
                            if (GetBool(req, "keep_alive")) keepAlive = true;

                            if (action == "auth_challenge")
                            {
                                challengeCount++;
                                string clientNonce = GetStr(req, "nonce", "").Trim();
                                if (challengeCount > 2 || clientNonce.Length < 16 || clientNonce.Length > 128)
                                {
                                    resp = new Dictionary<string, object>();
                                    Fail(resp, "invalid_argument", "auth_challenge requires nonce (16..128 chars)");
                                    closeAfter = true;
                                }
                                else
                                {
                                    pendingServerNonce = GenerateNonceHex();
                                    resp = new Dictionary<string, object>
                                    {
                                        {"ok", true}, {"action", "auth_challenge"}, {"protocol", 2},
                                        {"proof", ComputeHmacHex(_tokenBytes, "wsg-srv:" + clientNonce)},
                                        {"server_nonce", pendingServerNonce}
                                    };
                                }
                            }
                            else if (action == "auth")
                            {
                                string expectedNonce = pendingServerNonce;
                                pendingServerNonce = null;
                                string cliProof = GetStr(req, "proof", "").Trim().ToLowerInvariant();
                                if (!string.IsNullOrEmpty(expectedNonce) && !string.IsNullOrEmpty(cliProof) &&
                                    FixedTimeBytesEquals(Utf8NoBom.GetBytes(cliProof), Utf8NoBom.GetBytes(ComputeHmacHex(_tokenBytes, "wsg-cli:" + expectedNonce))))
                                {
                                    sessionAuthed = true;
                                    keepAlive = true;
                                    resp = new Dictionary<string, object> { { "ok", true }, { "action", "auth" }, { "authenticated", true }, { "protocol", 2 }, { "version", VERSION } };
                                }
                                else
                                {
                                    resp = new Dictionary<string, object> { { "ok", false }, { "error", "Unauthorized" } };
                                    closeAfter = true;
                                }
                            }
                            else if (!sessionAuthed && (_tokenBytes == null || !FixedTimeBytesEquals(Utf8NoBom.GetBytes(GetStr(req, "token", "")), _tokenBytes)))
                            {
                                resp = new Dictionary<string, object> { { "ok", false }, { "error", "Unauthorized" } };
                                closeAfter = true;
                            }
                            else
                            {
                                if (keepAlive) sessionAuthed = true;
                                resp = Dispatch(req, 0);
                                if (action == "shutdown") closeAfter = true;
                            }
                        }
                    }
                    catch (TimeoutException tex)
                    {
                        resp = new Dictionary<string, object>();
                        Fail(resp, "read_timeout", tex.Message);
                        closeAfter = true;
                    }
                    catch (InvalidDataException idex)
                    {
                        resp = new Dictionary<string, object>();
                        Fail(resp, "truncated_request", idex.Message);
                        closeAfter = true;
                    }
                    catch (Exception ex)
                    {
                        resp = new Dictionary<string, object> { { "ok", false }, { "error", ex.Message } };
                        if (!keepAlive || !sessionAuthed) closeAfter = true;
                    }

                    WriteJsonResponse(ns, json, resp);
                    if (closeAfter || (!keepAlive && action != "auth_challenge")) break;
                }
            }
        }

        private static bool IsLocked()
        {
            IntPtr hDesk = IntPtr.Zero;
            try
            {
                hDesk = Win32.OpenInputDesktop(0, false, 0x0001u);
                if (hDesk == IntPtr.Zero) return true;

                byte[] buf = new byte[256];
                uint needed;
                if (!Win32.GetUserObjectInformation(hDesk, 2, buf, (uint)buf.Length, out needed))
                    return true;
                if (needed < 2) return true;

                int byteLen = (int)Math.Min((uint)buf.Length, needed);
                string deskName = Encoding.Unicode.GetString(buf, 0, byteLen).TrimEnd('\0');
                if (!string.Equals(deskName, "Default", StringComparison.OrdinalIgnoreCase))
                    return true;

                return false;
            }
            catch (Exception) { return true; }
            finally
            {
                if (hDesk != IntPtr.Zero) { try { Win32.CloseDesktop(hDesk); } catch (Exception) { } }
            }
        }

        private static void GetSessionState(out int sessionId, out bool isActiveConsole)
        {
            uint sid = unchecked((uint)CurrentSessionId);
            try { uint resolved; if (Win32.ProcessIdToSessionId(unchecked((uint)CurrentPid), out resolved)) sid = resolved; } catch (Exception) { }
            uint activeConsole = 0xFFFFFFFFu;
            try { activeConsole = Win32.WTSGetActiveConsoleSessionId(); } catch (Exception) { }
            sessionId = unchecked((int)sid);
            isActiveConsole = (activeConsole != 0xFFFFFFFFu && activeConsole == sid);
        }

        private static bool TryGetPrimaryBounds(out Rectangle bounds)
        {
            Screen primary = Screen.PrimaryScreen;
            if (primary != null && primary.Bounds.Width > 0 && primary.Bounds.Height > 0) { bounds = primary.Bounds; return true; }
            Screen[] screens = Screen.AllScreens;
            if (screens != null)
            {
                for (int i = 0; i < screens.Length; i++)
                    if (screens[i] != null && screens[i].Bounds.Width > 0 && screens[i].Bounds.Height > 0) { bounds = screens[i].Bounds; return true; }
            }
            Rectangle vs = SystemInformation.VirtualScreen;
            if (vs.Width > 0 && vs.Height > 0) { bounds = vs; return true; }
            bounds = Rectangle.Empty;
            return false;
        }

        private static int CompareIntTuple(int[] a, int[] b)
        {
            for (int i = 0; i < a.Length; i++)
            {
                if (a[i] != b[i]) return a[i] < b[i] ? -1 : 1;
            }
            return 0;
        }

        private static string ComputeLayoutHash()
        {
            Win32.EnsureThreadDpiAware();
            Rectangle vs = SystemInformation.VirtualScreen;
            Screen[] screens = Screen.AllScreens;
            int[][] sigs = new int[screens.Length][];
            for (int i = 0; i < screens.Length; i++)
            {
                Rectangle b = screens[i].Bounds;
                uint dpiX, dpiY;
                Win32.GetMonitorDpi(b, out dpiX, out dpiY);
                sigs[i] = new int[] { b.X, b.Y, b.Width, b.Height, screens[i].Primary ? -1 : 0, (int)dpiX, (int)dpiY };
            }
            for (int i = 1; i < sigs.Length; i++)
            {
                int[] cur = sigs[i];
                int j = i - 1;
                while (j >= 0 && CompareIntTuple(sigs[j], cur) > 0) { sigs[j + 1] = sigs[j]; j--; }
                sigs[j + 1] = cur;
            }

            StringBuilder sb = new StringBuilder();
            sb.AppendFormat(CultureInfo.InvariantCulture, "vs:{0},{1},{2},{3}|", vs.X, vs.Y, vs.Width, vs.Height);
            for (int i = 0; i < sigs.Length; i++)
            {
                if (i > 0) sb.Append(';');
                int[] m = sigs[i];
                sb.AppendFormat(CultureInfo.InvariantCulture, "m:{0},{1},{2},{3},{4},{5},{6}", m[0], m[1], m[2], m[3], -m[4], m[5], m[6]);
            }
            using (SHA256 sha = SHA256.Create())
            {
                byte[] hash = sha.ComputeHash(Utf8NoBom.GetBytes(sb.ToString()));
                return BitConverter.ToString(hash, 0, 6).Replace("-", "").ToLowerInvariant();
            }
        }

        private static List<Dictionary<string, object>> GetMonitors()
        {
            Win32.EnsureThreadDpiAware();
            var list = new List<Dictionary<string, object>>();
            Screen[] screens = Screen.AllScreens;
            for (int i = 0; i < screens.Length; i++)
            {
                Rectangle b = screens[i].Bounds;
                uint dpiX, dpiY;
                Win32.GetMonitorDpi(b, out dpiX, out dpiY);
                list.Add(new Dictionary<string, object>
                {
                    {"index", i}, {"primary", screens[i].Primary},
                    {"x", b.X}, {"y", b.Y}, {"width", b.Width}, {"height", b.Height},
                    {"dpi_x", (int)dpiX}, {"dpi_y", (int)dpiY}, {"device", screens[i].DeviceName}
                });
            }
            return list;
        }

        private static Dictionary<string, object> GetScreenInfo()
        {
            Rectangle b;
            TryGetPrimaryBounds(out b);
            IntPtr hwnd = Win32.GetForegroundWindow();
            uint pid = Win32.GetWindowPid(hwnd);
            var info = new Dictionary<string, object>
            {
                {"width", b.Width}, {"height", b.Height},
                {"active_window", Win32.GetWindowTitle(hwnd)},
                {"active_process", Win32.GetProcessNameFast(pid, null)},
                {"active_pid", pid},
                {"active_maximized", hwnd != IntPtr.Zero && Win32.IsZoomed(hwnd)},
                {"active_window_on_current_desktop", StaWorker.IsWindowOnCurrentDesktop(hwnd)}
            };
            if (hwnd != IntPtr.Zero)
            {
                IntPtr popup = Win32.GetWindow(hwnd, Win32.GW_ENABLEDPOPUP);
                if (popup != IntPtr.Zero && popup != hwnd && Win32.IsWindowVisible(popup))
                    info["modal_popup"] = new Dictionary<string, object> { { "title", Win32.GetWindowTitle(popup) }, { "hwnd", popup.ToInt64() } };
            }
            return info;
        }

        private static bool TryParseRectArray(Dictionary<string, object> req, string key, out Rectangle? rect, out string parseError)
        {
            rect = null;
            parseError = null;
            object raw;
            if (req == null || !req.TryGetValue(key, out raw) || raw == null) return true;
            System.Collections.ArrayList arr = raw as System.Collections.ArrayList;
            if (arr == null || arr.Count != 4) { parseError = key + " must be [x, y, width, height]"; return false; }
            try
            {
                int rx = Convert.ToInt32(arr[0], CultureInfo.InvariantCulture);
                int ry = Convert.ToInt32(arr[1], CultureInfo.InvariantCulture);
                int rw = Convert.ToInt32(arr[2], CultureInfo.InvariantCulture);
                int rh = Convert.ToInt32(arr[3], CultureInfo.InvariantCulture);
                if (rw <= 0 || rh <= 0) { parseError = key + " width and height must be positive"; return false; }
                rect = new Rectangle(rx, ry, rw, rh);
                return true;
            }
            catch (Exception) { parseError = key + " must contain 4 valid integers"; return false; }
        }

        private static Rectangle ResolveCaptureBounds(int monitorIndex, bool virtualScreen, bool activeWindow, Rectangle? region)
        {
            Win32.EnsureThreadDpiAware();
            Rectangle vs = SystemInformation.VirtualScreen;
            if (region.HasValue)
            {
                Rectangle clipped = Rectangle.Intersect(region.Value, vs);
                if (clipped.Width <= 0 || clipped.Height <= 0)
                    throw new AgentException("invalid_region", "Requested region is empty or outside virtual screen", 0, 0);
                return clipped;
            }
            if (activeWindow)
            {
                IntPtr fg = Win32.GetForegroundWindow();
                Rectangle wr;
                if (fg == IntPtr.Zero || Win32.IsIconic(fg) || !Win32.TryGetWindowRect(fg, out wr))
                    throw new AgentException("invalid_window_rect", "No non-minimized foreground window to capture", 0, 0);
                Rectangle clipped = Rectangle.Intersect(wr, vs);
                if (clipped.Width <= 0 || clipped.Height <= 0)
                    throw new AgentException("invalid_window_rect", "Foreground window bounds are outside virtual screen", 0, 0);
                return clipped;
            }
            if (virtualScreen)
            {
                if (vs.Width <= 0 || vs.Height <= 0) throw new AgentException("invalid_monitor", "No monitors available", monitorIndex, 0);
                return vs;
            }
            if (monitorIndex == -1)
            {
                Rectangle pb;
                if (!TryGetPrimaryBounds(out pb)) throw new AgentException("invalid_monitor", "No monitors available", -1, 0);
                return pb;
            }
            Screen[] screens = Screen.AllScreens;
            if (monitorIndex < 0 || monitorIndex >= screens.Length)
                throw new AgentException("invalid_monitor", "Monitor index out of range: " + monitorIndex, monitorIndex, screens.Length);
            return screens[monitorIndex].Bounds;
        }

        private static string ComputeFrameHash(Bitmap bmp)
        {
            int w = bmp.Width;
            int h = bmp.Height;
            BitmapData data = bmp.LockBits(new Rectangle(0, 0, w, h), ImageLockMode.ReadOnly, PixelFormat.Format24bppRgb);
            try
            {
                IntPtr scan0 = data.Scan0;
                int stride = data.Stride;
                ulong hash = 14695981039346656037UL;
                for (int gy = 0; gy < 16; gy++)
                {
                    int py0 = Math.Min(h - 1, Math.Max(0, (int)(((gy + 0.5) * h) / 16.0)));
                    int py1 = Math.Min(h - 1, py0 + 1);
                    for (int gx = 0; gx < 16; gx++)
                    {
                        int px0 = Math.Min(w - 1, Math.Max(0, (int)(((gx + 0.5) * w) / 16.0)));
                        int px1 = Math.Min(w - 1, px0 + 1);
                        int sumY = 0;
                        for (int iy = 0; iy < 2; iy++)
                        {
                            int rowOff = (iy == 0 ? py0 : py1) * stride;
                            for (int ix = 0; ix < 2; ix++)
                            {
                                int off = rowOff + (ix == 0 ? px0 : px1) * 3;
                                sumY += (77 * Marshal.ReadByte(scan0, off + 2) + 150 * Marshal.ReadByte(scan0, off + 1) + 29 * Marshal.ReadByte(scan0, off)) >> 8;
                            }
                        }
                        hash ^= (byte)((sumY >> 2) >> 4);
                        hash *= 1099511628211UL;
                    }
                }
                return hash.ToString("x16", CultureInfo.InvariantCulture);
            }
            finally { bmp.UnlockBits(data); }
        }

        private static string CaptureQuickFrameHash(int monitorIndex, bool virtualScreen, bool activeWindow, Rectangle? region)
        {
            lock (_captureLock)
            {
                Rectangle b = ResolveCaptureBounds(monitorIndex, virtualScreen, activeWindow, region);
                using (Bitmap rawBmp = new Bitmap(b.Width, b.Height, PixelFormat.Format24bppRgb))
                {
                    using (Graphics g = Graphics.FromImage(rawBmp)) g.CopyFromScreen(b.Location, Point.Empty, b.Size);
                    return ComputeFrameHash(rawBmp);
                }
            }
        }

        private static Color GetRoleColor(string role)
        {
            string r = (role ?? "").ToLowerInvariant();
            if (r == "button" || r == "splitbutton") return Color.FromArgb(229, 57, 53);
            if (r == "edit" || r == "combobox" || r == "document") return Color.FromArgb(30, 136, 229);
            if (r == "hyperlink" || r == "menuitem" || r == "tabitem") return Color.FromArgb(46, 125, 50);
            if (r == "checkbox" || r == "radiobutton" || r == "slider" || r == "spinner") return Color.FromArgb(245, 124, 0);
            return Color.FromArgb(142, 36, 170);
        }

        private static List<Dictionary<string, object>> AnnotateBitmapWithUia(
            Bitmap outBmp, Rectangle captureBounds, double scaleX, double scaleY,
            List<Dictionary<string, object>> uiaElems, IntPtr fgHwnd, string layoutHash, out string annotationId)
        {
            annotationId = GenerateNonceHex().Substring(0, 8);
            var indexed = new List<Dictionary<string, object>>();
            var byIndex = new Dictionary<int, Dictionary<string, object>>();
            int outW = outBmp.Width;
            int outH = outBmp.Height;
            if (_badgeFont == null)
                _badgeFont = new Font(FontFamily.GenericSansSerif, 9f, FontStyle.Bold, GraphicsUnit.Point);
            Font badgeFont = _badgeFont;

            using (Graphics g = Graphics.FromImage(outBmp))
            using (SolidBrush whiteBrush = new SolidBrush(Color.White))
            using (Pen whitePen = new Pen(Color.White, 1f))
            {
                g.SmoothingMode = SmoothingMode.HighSpeed;
                g.TextRenderingHint = System.Drawing.Text.TextRenderingHint.AntiAliasGridFit;

                int nextIdx = 1;
                for (int i = 0; i < uiaElems.Count; i++)
                {
                    Dictionary<string, object> el = uiaElems[i];
                    int[] r = el["rect"] as int[];
                    if (r == null || r.Length < 4) continue;
                    Rectangle inter = Rectangle.Intersect(new Rectangle(r[0], r[1], r[2], r[3]), captureBounds);
                    if (inter.Width < 4 || inter.Height < 4) continue;

                    string role = GetStr(el, "role", "");
                    if (string.Equals(role, "Document", StringComparison.OrdinalIgnoreCase) &&
                        inter.Width > captureBounds.Width * 0.85 && inter.Height > captureBounds.Height * 0.85)
                        continue;

                    int idx = nextIdx++;
                    var copy = new Dictionary<string, object>(el);
                    copy["index"] = idx;
                    indexed.Add(copy);
                    byIndex[idx] = copy;

                    int dx = Math.Max(0, Math.Min(outW - 2, (int)Math.Round((inter.X - captureBounds.X) / scaleX)));
                    int dy = Math.Max(0, Math.Min(outH - 2, (int)Math.Round((inter.Y - captureBounds.Y) / scaleY)));
                    int dw = Math.Max(4, Math.Min(outW - dx - 1, (int)Math.Round(inter.Width / scaleX)));
                    int dh = Math.Max(4, Math.Min(outH - dy - 1, (int)Math.Round(inter.Height / scaleY)));

                    Color col = GetRoleColor(role);
                    using (Pen boxPen = new Pen(col, 2f))
                    using (SolidBrush badgeBg = new SolidBrush(col))
                    {
                        g.DrawRectangle(boxPen, dx, dy, dw, dh);
                        string lbl = idx.ToString(CultureInfo.InvariantCulture);
                        SizeF sz = g.MeasureString(lbl, badgeFont);
                        int bw = (int)Math.Ceiling(sz.Width) + 4;
                        int bh = (int)Math.Ceiling(sz.Height);
                        int bx = Math.Max(0, Math.Min(outW - bw - 1, dx));
                        int by = (dy >= bh) ? (dy - bh) : dy;
                        g.FillRectangle(badgeBg, bx, by, bw, bh);
                        g.DrawRectangle(whitePen, bx, by, bw, bh);
                        g.DrawString(lbl, badgeFont, whiteBrush, bx + 2, by);
                    }
                }
            }

            lock (_annotationLock)
            {
                _annotId = annotationId; _annotHwnd = fgHwnd; _annotLayout = layoutHash; _annotTime = DateTime.UtcNow; _annotMap = byIndex;
            }
            return indexed;
        }

        private static void CaptureIntoResp(Dictionary<string, object> req, Dictionary<string, object> resp, Rectangle? region)
        {
            long quality = Math.Max(1L, Math.Min(100L, (long)GetInt(req, "quality", 82)));
            string format = GetStr(req, "format", "jpeg");
            int monitorIndex = GetInt(req, "monitor", -1);
            bool virtualScreen = GetBool(req, "virtual_screen");
            int maxWidth = GetInt(req, "max_width", 0);
            if (maxWidth == 0) maxWidth = GetInt(req, "shot_max_width", 0);
            bool activeWindow = GetBool(req, "shot_active_window") || (GetStr(req, "action", "") != "wait_for" && GetBool(req, "active_window"));
            string ifChangedFrom = GetStr(req, "if_changed_from", "").Trim();
            bool annotate = GetBool(req, "annotate") || GetBool(req, "shot_annotate");

            List<Dictionary<string, object>> uiaForAnnotate = null;
            IntPtr fgHwndForAnnotate = IntPtr.Zero;
            if (annotate)
            {
                fgHwndForAnnotate = Win32.GetForegroundWindow();
                bool tmpTrunc, tmpTimedOut;
                uiaForAnnotate = GetUiaElements(GetInt(req, "annotate_max", 60), GetInt(req, "annotate_depth", 8), GetInt(req, "annotate_timeout_ms", 2000), out tmpTrunc, out tmpTimedOut);
            }

            lock (_captureLock)
            {
                Rectangle b = ResolveCaptureBounds(monitorIndex, virtualScreen, activeWindow, region);
                using (Bitmap rawBmp = new Bitmap(b.Width, b.Height, PixelFormat.Format24bppRgb))
                {
                    using (Graphics g = Graphics.FromImage(rawBmp)) g.CopyFromScreen(b.Location, Point.Empty, b.Size);

                    string frameHash = ComputeFrameHash(rawBmp);
                    resp["frame_hash"] = frameHash;
                    if (!string.IsNullOrEmpty(ifChangedFrom) && string.Equals(frameHash, ifChangedFrom, StringComparison.OrdinalIgnoreCase))
                    {
                        resp["unchanged"] = true;
                        return;
                    }

                    Bitmap outBmp = rawBmp;
                    Bitmap resizedBmp = null;
                    int outW = b.Width;
                    int outH = b.Height;
                    if (maxWidth >= 64 && b.Width > maxWidth)
                    {
                        outW = maxWidth;
                        outH = Math.Max(1, (int)Math.Round(b.Height * (maxWidth / (double)b.Width)));
                        resizedBmp = new Bitmap(outW, outH, PixelFormat.Format24bppRgb);
                        using (Graphics rg = Graphics.FromImage(resizedBmp))
                        {
                            rg.InterpolationMode = InterpolationMode.Bilinear;
                            rg.CompositingMode = CompositingMode.SourceCopy;
                            rg.CompositingQuality = CompositingQuality.HighSpeed;
                            rg.PixelOffsetMode = PixelOffsetMode.HighSpeed;
                            rg.DrawImage(rawBmp, 0, 0, outW, outH);
                        }
                        outBmp = resizedBmp;
                    }

                    try
                    {
                        double sx = b.Width / (double)outW;
                        double sy = b.Height / (double)outH;
                        if (annotate && uiaForAnnotate != null)
                        {
                            string annotationId;
                            List<Dictionary<string, object>> elems = AnnotateBitmapWithUia(outBmp, b, sx, sy, uiaForAnnotate, fgHwndForAnnotate, ComputeLayoutHash(), out annotationId);
                            resp["annotated"] = true;
                            resp["annotation_id"] = annotationId;
                            resp["elements"] = elems;
                        }

                        using (MemoryStream ms = new MemoryStream(65536))
                        {
                            bool usePng = string.Equals(format, "png", StringComparison.OrdinalIgnoreCase);
                            if (usePng) outBmp.Save(ms, ImageFormat.Png);
                            else
                            {
                                using (EncoderParameters ep = new EncoderParameters(1))
                                using (EncoderParameter qp = new EncoderParameter(System.Drawing.Imaging.Encoder.Quality, quality))
                                {
                                    ep.Param[0] = qp;
                                    outBmp.Save(ms, JpegCodec, ep);
                                }
                            }
                            int byteLen = (int)ms.Length;
                            resp["image"] = new Dictionary<string, object>
                            {
                                {"format", usePng ? "png" : "jpeg"}, {"bytes", byteLen},
                                {"x", b.X}, {"y", b.Y}, {"width", outW}, {"height", outH},
                                {"orig_width", b.Width}, {"orig_height", b.Height},
                                {"scale_x", Math.Round(sx, 6)}, {"scale_y", Math.Round(sy, 6)},
                                {"frame_hash", frameHash},
                                {"data_b64", Convert.ToBase64String(ms.GetBuffer(), 0, byteLen)}
                            };
                        }
                    }
                    finally { if (resizedBmp != null) resizedBmp.Dispose(); }
                }
            }
        }

        private static string TruncateSafe(string s, int maxLen)
        {
            if (string.IsNullOrEmpty(s) || s.Length <= maxLen) return s;
            if (maxLen > 0 && char.IsHighSurrogate(s[maxLen - 1])) maxLen--;
            return s.Substring(0, maxLen);
        }

        private static string FormatRuntimeId(object ridObj)
        {
            int[] rid = ridObj as int[];
            if (rid == null || rid.Length == 0) return null;
            StringBuilder sb = new StringBuilder(rid.Length * 6);
            for (int i = 0; i < rid.Length; i++)
            {
                if (i > 0) sb.Append('.');
                sb.Append(rid[i].ToString(CultureInfo.InvariantCulture));
            }
            return sb.ToString();
        }

        private sealed class UiaNode
        {
            public AutomationElement El;
            public int Depth;
            public bool Cached;
        }

        private sealed class UiaWalkJob
        {
            public IntPtr Hwnd;
            public int MaxItems, MaxDepth, TimeoutMs;
            public readonly object ResLock = new object();
            public readonly List<Dictionary<string, object>> Results = new List<Dictionary<string, object>>();
            public bool Truncated, TimedOut;
            public int CancelFlag;
            public readonly ManualResetEventSlim Done = new ManualResetEventSlim(false);
        }

        private static void RunUiaWalkWorker(object state)
        {
            UiaWalkJob job = (UiaWalkJob)state;
            try
            {
                Win32.EnsureThreadDpiAware();
                Stopwatch uiaSw = Stopwatch.StartNew();

                CacheRequest cr = new CacheRequest();
                cr.TreeScope = TreeScope.Element | TreeScope.Children;
                cr.TreeFilter = Automation.ControlViewCondition;
                cr.AutomationElementMode = AutomationElementMode.Full;
                cr.Add(AutomationElement.ControlTypeProperty);
                cr.Add(AutomationElement.NameProperty);
                cr.Add(AutomationElement.AutomationIdProperty);
                cr.Add(AutomationElement.BoundingRectangleProperty);
                cr.Add(AutomationElement.IsOffscreenProperty);
                cr.Add(AutomationElement.IsEnabledProperty);
                cr.Add(AutomationElement.IsPasswordProperty);
                cr.Add(AutomationElement.RuntimeIdProperty);
                cr.Add(ValuePattern.ValueProperty);

                AutomationElement root;
                using (cr.Activate()) { root = AutomationElement.FromHandle(job.Hwnd); }
                if (root == null) return;

                var queue = new Queue<UiaNode>();
                var seenIds = new HashSet<string>();
                queue.Enqueue(new UiaNode { El = root, Depth = 0, Cached = true });
                int visited = 0;

                while (queue.Count > 0 && visited < 800)
                {
                    int curCount;
                    lock (job.ResLock) { curCount = job.Results.Count; }
                    if (curCount >= job.MaxItems) { job.Truncated = true; break; }
                    if (Interlocked.CompareExchange(ref job.CancelFlag, 0, 0) != 0 || uiaSw.ElapsedMilliseconds >= job.TimeoutMs)
                    {
                        job.TimedOut = true; job.Truncated = true; break;
                    }

                    UiaNode item = queue.Dequeue();
                    AutomationElement el = item.El;
                    int depth = item.Depth;
                    bool childrenCached = item.Cached;
                    visited++;

                    try
                    {
                        string ridKey = FormatRuntimeId(el.GetCachedPropertyValue(AutomationElement.RuntimeIdProperty, true));
                        if (ridKey != null && !seenIds.Add(ridKey)) continue;

                        AutomationElement.AutomationElementInformation cur = el.Cached;
                        ControlType ctObj = cur.ControlType;
                        string ct = ctObj != null ? ctObj.ProgrammaticName : "";
                        string name = (cur.Name ?? "").Trim();
                        string aid = (cur.AutomationId ?? "").Trim();
                        System.Windows.Rect rect = cur.BoundingRectangle;

                        bool validRect = !cur.IsOffscreen && !rect.IsEmpty &&
                            !double.IsNaN(rect.X) && !double.IsInfinity(rect.X) &&
                            !double.IsNaN(rect.Y) && !double.IsInfinity(rect.Y) &&
                            !double.IsNaN(rect.Width) && !double.IsInfinity(rect.Width) &&
                            !double.IsNaN(rect.Height) && !double.IsInfinity(rect.Height) &&
                            rect.Width >= 4 && rect.Height >= 4;

                        if (validRect && InteractiveTypes.Contains(ct) && (name.Length > 0 || aid.Length > 0 || ct == "ControlType.Edit"))
                        {
                            name = TruncateSafe(name, 120);
                            var entry = new Dictionary<string, object>
                            {
                                {"role", ct.Replace("ControlType.", "")}, {"name", name}, {"id", aid},
                                {"enabled", cur.IsEnabled},
                                {"rect", new int[] { (int)rect.X, (int)rect.Y, (int)rect.Width, (int)rect.Height }},
                                {"center", new int[] { (int)Math.Round(rect.X + rect.Width / 2.0), (int)Math.Round(rect.Y + rect.Height / 2.0) }}
                            };
                            if (!cur.IsPassword)
                            {
                                object valObj = el.GetCachedPropertyValue(ValuePattern.ValueProperty, true);
                                if (valObj != null && valObj != AutomationElement.NotSupported)
                                {
                                    string valStr = valObj.ToString().Trim();
                                    if (valStr.Length > 0 && !string.Equals(valStr, name, StringComparison.Ordinal))
                                        entry["value"] = TruncateSafe(valStr, 80);
                                }
                            }
                            lock (job.ResLock)
                            {
                                if (job.Results.Count < job.MaxItems) { entry["index"] = job.Results.Count + 1; job.Results.Add(entry); }
                            }
                        }
                    }
                    catch (Exception) { }

                    if (Interlocked.CompareExchange(ref job.CancelFlag, 0, 0) != 0 || uiaSw.ElapsedMilliseconds >= job.TimeoutMs)
                    {
                        job.TimedOut = true; job.Truncated = true; break;
                    }

                    if (depth < job.MaxDepth)
                    {
                        try
                        {
                            AutomationElement srcEl = childrenCached ? el : el.GetUpdatedCache(cr);
                            AutomationElementCollection kids = srcEl != null ? srcEl.CachedChildren : null;
                            if (kids != null)
                            {
                                int lim = Math.Min(kids.Count, 80);
                                if (kids.Count > 80) job.Truncated = true;
                                for (int k = 0; k < lim; k++)
                                {
                                    if (Interlocked.CompareExchange(ref job.CancelFlag, 0, 0) != 0 || uiaSw.ElapsedMilliseconds >= job.TimeoutMs)
                                    {
                                        job.TimedOut = true; job.Truncated = true; break;
                                    }
                                    AutomationElement child = kids[k];
                                    if (child != null) queue.Enqueue(new UiaNode { El = child, Depth = depth + 1, Cached = false });
                                }
                            }
                        }
                        catch (Exception) { }
                    }
                }
                if (queue.Count > 0) job.Truncated = true;
            }
            catch (Exception) { }
            finally
            {
                job.Done.Set();
                _uiaGate.Release();
            }
        }

        private static List<Dictionary<string, object>> GetUiaElements(int maxItems, int maxDepth, int timeoutMs, out bool truncated, out bool timedOut)
        {
            truncated = false;
            timedOut = false;
            maxItems = Math.Max(1, Math.Min(300, maxItems));
            maxDepth = Math.Max(1, Math.Min(16, maxDepth));
            timeoutMs = Math.Max(200, Math.Min(10000, timeoutMs));

            IntPtr hwnd = Win32.GetForegroundWindow();
            if (hwnd == IntPtr.Zero) return new List<Dictionary<string, object>>();

            if (!_uiaGate.Wait(Math.Min(timeoutMs, 1000)))
            {
                timedOut = true; truncated = true;
                return new List<Dictionary<string, object>>();
            }

            UiaWalkJob job = new UiaWalkJob { Hwnd = hwnd, MaxItems = maxItems, MaxDepth = maxDepth, TimeoutMs = timeoutMs };
            ThreadPool.QueueUserWorkItem(RunUiaWalkWorker, job);

            if (!job.Done.Wait(timeoutMs))
            {
                Interlocked.Exchange(ref job.CancelFlag, 1);
                timedOut = true; truncated = true;
            }
            else
            {
                timedOut = job.TimedOut; truncated = job.Truncated;
            }
            lock (job.ResLock) { return new List<Dictionary<string, object>>(job.Results); }
        }

        private static Dictionary<string, object> SelectBestUiaMatch(List<Dictionary<string, object>> elems, string query, string roleFilter)
        {
            Dictionary<string, object> best = null;
            int bestScore = int.MaxValue;
            bool hasRoleFilter = !string.IsNullOrEmpty(roleFilter);

            foreach (Dictionary<string, object> el in elems)
            {
                string elRole = GetStr(el, "role", "");
                if (hasRoleFilter && !string.Equals(elRole, roleFilter, StringComparison.OrdinalIgnoreCase)) continue;
                string elName = GetStr(el, "name", "");
                string elId = GetStr(el, "id", "");
                bool exact = string.Equals(elName, query, StringComparison.OrdinalIgnoreCase) || string.Equals(elId, query, StringComparison.OrdinalIgnoreCase);
                bool sub = exact || elName.IndexOf(query, StringComparison.OrdinalIgnoreCase) >= 0 || elId.IndexOf(query, StringComparison.OrdinalIgnoreCase) >= 0;
                if (!sub) continue;

                bool isText = string.Equals(elRole, "Text", StringComparison.OrdinalIgnoreCase);
                int score = exact ? (isText ? 2 : 1) : (isText ? 4 : 3);
                if (score < bestScore) { bestScore = score; best = el; if (bestScore == 1) break; }
            }
            return best;
        }

        private static bool TryResolveAnnotatedElement(int uiaIndex, string expectedAnnotationId, out Dictionary<string, object> matched, out string errCode, out string errMsg)
        {
            matched = null; errCode = null; errMsg = null;
            string aid, alayout; IntPtr ahwnd; DateTime atime; Dictionary<int, Dictionary<string, object>> amap;
            lock (_annotationLock) { aid = _annotId; ahwnd = _annotHwnd; alayout = _annotLayout; atime = _annotTime; amap = _annotMap; }

            if (amap == null || (DateTime.UtcNow - atime).TotalSeconds > 60.0)
            { errCode = "stale_element"; errMsg = "No recent annotated screenshot snapshot"; return false; }
            if (!string.IsNullOrEmpty(expectedAnnotationId) && !string.Equals(expectedAnnotationId.Trim(), aid, StringComparison.OrdinalIgnoreCase))
            { errCode = "stale_element"; errMsg = "Annotation snapshot ID mismatch"; return false; }
            if (ahwnd != IntPtr.Zero && Win32.GetForegroundWindow() != ahwnd)
            { errCode = "stale_element"; errMsg = "Foreground window changed since annotated screenshot"; return false; }
            if (!string.Equals(ComputeLayoutHash(), alayout, StringComparison.OrdinalIgnoreCase))
            { errCode = "stale_layout"; errMsg = "Desktop layout changed since annotated screenshot"; return false; }
            if (!amap.TryGetValue(uiaIndex, out matched) || matched == null)
            { errCode = "element_not_found"; errMsg = "Annotated UIA element index not found: " + uiaIndex; return false; }
            return true;
        }

        private static bool TryResolveAnnotatedCenter(Dictionary<string, object> req, Dictionary<string, object> resp, out int cx, out int cy)
        {
            cx = 0; cy = 0;
            Dictionary<string, object> el; string ec, em;
            if (!TryResolveAnnotatedElement(GetInt(req, "uia_index", 0), GetStr(req, "annotation_id", ""), out el, out ec, out em))
            { Fail(resp, ec, em); return false; }
            int[] c = el["center"] as int[];
            if (c == null || c.Length < 2) { Fail(resp, null, "Annotated element missing center"); return false; }
            cx = c[0]; cy = c[1]; resp["matched"] = el;
            return true;
        }

        private static int ClampWait(Dictionary<string, object> req, string key, int defVal)
        {
            return Math.Max(0, Math.Min(15000, GetInt(req, key, defVal)));
        }

        private static bool IsMutatingAction(string action)
        {
            return action == "click" || action == "click_uia" || action == "drag" ||
                   action == "scroll" || action == "type" || action == "key" ||
                   action == "focus" || action == "batch" || action == "clipboard";
        }

        private static bool RequiresInputLock(string action, int batchDepth)
        {
            return !(action == "click_uia" && batchDepth == 0) && IsMutatingAction(action);
        }

        private static bool CheckMutatingGuardrails(Dictionary<string, object> req, Dictionary<string, object> resp, int sessionId, bool isActiveConsole, Stopwatch sw)
        {
            string expectedLayout = GetStr(req, "expected_layout_hash", "").Trim();
            if (GetBool(req, "require_active_console") && !isActiveConsole)
            {
                Fail(resp, "inactive_session", "Agent session is not the active console");
                AttachSession(resp, sessionId, false); resp["exec_ms"] = sw.ElapsedMilliseconds;
                return false;
            }
            if (!string.IsNullOrEmpty(expectedLayout))
            {
                string currentLayout = ComputeLayoutHash();
                if (!string.Equals(expectedLayout, currentLayout, StringComparison.OrdinalIgnoreCase))
                {
                    Fail(resp, "stale_layout", "Desktop layout changed since screenshot");
                    resp["expected_layout_hash"] = expectedLayout; resp["layout_hash"] = currentLayout;
                    AttachSession(resp, sessionId, isActiveConsole); resp["exec_ms"] = sw.ElapsedMilliseconds;
                    return false;
                }
            }
            return true;
        }

        private static Dictionary<string, object> Dispatch(Dictionary<string, object> req, int batchDepth)
        {
            string action = GetStr(req, "action", "");
            if (RequiresInputLock(action, batchDepth))
            {
                lock (_inputLock) { return DispatchCore(req, batchDepth, action); }
            }
            return DispatchCore(req, batchDepth, action);
        }

        private static void HandleWaitFor(Dictionary<string, object> req, Dictionary<string, object> resp, Stopwatch sw)
        {
            string winTitle = GetStr(req, "window_title", "").Trim();
            string activeWin = GetStr(req, "active_window", "").Trim();
            string uiaText = GetStr(req, "uia_text", "").Trim();
            string roleFilter = GetStr(req, "role", "").Trim();
            bool frameChange = GetBool(req, "frame_change");
            string fromHash = GetStr(req, "from_frame_hash", "").Trim();

            if (string.IsNullOrEmpty(winTitle) && string.IsNullOrEmpty(activeWin) && string.IsNullOrEmpty(uiaText) && !frameChange)
            {
                Fail(resp, "invalid_argument", "wait_for requires at least one condition");
                return;
            }

            Rectangle? waitRegion; string regionErr;
            if (!TryParseRectArray(req, "region", out waitRegion, out regionErr))
            {
                Fail(resp, "invalid_region", regionErr);
                return;
            }

            int timeoutMs = Math.Max(200, Math.Min(30000, GetInt(req, "timeout_ms", 5000)));
            int pollMs = Math.Max(50, Math.Min(2000, GetInt(req, "poll_ms", 200)));
            int monIdx = GetInt(req, "monitor", -1);
            bool virtScreen = GetBool(req, "virtual_screen");
            bool capActive = GetBool(req, "capture_active_window");
            int uiaMax = GetInt(req, "max", 60);
            int uiaDepth = GetInt(req, "depth", 8);

            if (frameChange && string.IsNullOrEmpty(fromHash))
                fromHash = CaptureQuickFrameHash(monIdx, virtScreen, capActive, waitRegion);

            while (_running)
            {
                if (IsLocked()) { resp["locked"] = true; Fail(resp, null, "Screen is locked or on secure desktop"); return; }

                bool allMatched = true;
                var matchInfo = new Dictionary<string, object>();

                if (!string.IsNullOrEmpty(winTitle))
                {
                    List<WindowInfo> wins = Win32.EnumerateTopLevelWindows(winTitle, 1, true);
                    if (wins.Count == 0) allMatched = false;
                    else matchInfo["window"] = new Dictionary<string, object> { { "process", wins[0].ProcessName }, { "pid", (int)wins[0].Pid }, { "title", wins[0].Title } };
                }
                if (allMatched && !string.IsNullOrEmpty(activeWin))
                {
                    IntPtr fg = Win32.GetForegroundWindow();
                    string fgTitle = Win32.GetWindowTitle(fg);
                    string fgProc = Win32.GetProcessNameFast(Win32.GetWindowPid(fg), null);
                    if (fgTitle.IndexOf(activeWin, StringComparison.OrdinalIgnoreCase) < 0 && fgProc.IndexOf(activeWin, StringComparison.OrdinalIgnoreCase) < 0)
                        allMatched = false;
                    else { matchInfo["active_window"] = fgTitle; matchInfo["active_process"] = fgProc; }
                }
                if (allMatched && !string.IsNullOrEmpty(uiaText))
                {
                    bool t1, t2;
                    Dictionary<string, object> found = SelectBestUiaMatch(GetUiaElements(uiaMax, uiaDepth, Math.Max(200, Math.Min(2000, timeoutMs - (int)sw.ElapsedMilliseconds)), out t1, out t2), uiaText, roleFilter);
                    if (found == null) allMatched = false;
                    else matchInfo["uia_element"] = found;
                }
                if (allMatched && frameChange)
                {
                    string curHash = CaptureQuickFrameHash(monIdx, virtScreen, capActive, waitRegion);
                    if (string.Equals(curHash, fromHash, StringComparison.OrdinalIgnoreCase)) allMatched = false;
                    else { matchInfo["from_frame_hash"] = fromHash; matchInfo["frame_hash"] = curHash; }
                }

                if (allMatched)
                {
                    resp["matched"] = true; resp["elapsed_ms"] = sw.ElapsedMilliseconds; resp["match"] = matchInfo;
                    AttachPostAction(req, resp, 0);
                    return;
                }

                long elapsed = sw.ElapsedMilliseconds;
                if (elapsed >= timeoutMs) break;
                int sleepMs = (int)Math.Min((long)pollMs, timeoutMs - elapsed);
                if (sleepMs > 0) Thread.Sleep(sleepMs);
            }

            Fail(resp, "wait_timeout", "Condition not met within " + timeoutMs + " ms");
            resp["matched"] = false; resp["elapsed_ms"] = sw.ElapsedMilliseconds; resp["screen"] = GetScreenInfo();
        }

        private static Dictionary<string, object> DispatchCore(Dictionary<string, object> req, int batchDepth, string action)
        {
            Stopwatch sw = Stopwatch.StartNew();
            bool locked = IsLocked();
            int sessionId; bool isActiveConsole;
            GetSessionState(out sessionId, out isActiveConsole);

            var resp = new Dictionary<string, object> { { "ok", true }, { "action", action }, { "locked", locked } };

            if (action == "ping")
            {
                resp["version"] = VERSION; resp["port"] = _port; resp["pid"] = CurrentPid;
                resp["ram_mb"] = Win32.GetSelfRamMb();
                AttachSession(resp, sessionId, isActiveConsole);
                resp["layout_hash"] = ComputeLayoutHash(); resp["exec_ms"] = sw.ElapsedMilliseconds;
                return resp;
            }
            if (action == "shutdown")
            {
                _running = false; resp["exec_ms"] = sw.ElapsedMilliseconds; return resp;
            }

            bool isMutating = IsMutatingAction(action);
            if (locked && (isMutating || action == "shot" || action == "uia" || action == "wait_for"))
            {
                Fail(resp, null, "Screen is locked or on secure desktop");
                AttachSession(resp, sessionId, isActiveConsole); resp["exec_ms"] = sw.ElapsedMilliseconds;
                return resp;
            }

            if (isMutating && !(action == "click_uia" && batchDepth == 0))
            {
                if (!CheckMutatingGuardrails(req, resp, sessionId, isActiveConsole, sw)) return resp;
            }

            string expectedLayout = GetStr(req, "expected_layout_hash", "").Trim();
            bool requireActiveConsole = GetBool(req, "require_active_console");

            try
            {
                switch (action)
                {
                    case "status":
                        resp["version"] = VERSION; AttachSession(resp, sessionId, isActiveConsole); resp["layout_hash"] = ComputeLayoutHash();
                        Dictionary<string, object> statusScreen = GetScreenInfo();
                        resp["screen"] = statusScreen;
                        resp["active_window_on_current_desktop"] = statusScreen["active_window_on_current_desktop"];
                        resp["monitors"] = GetMonitors();
                        var wins = new List<Dictionary<string, object>>();
                        List<WindowInfo> topWins = Win32.EnumerateTopLevelWindows(null, 30, true);
                        for (int wi = 0; wi < topWins.Count; wi++)
                        {
                            WindowInfo w = topWins[wi];
                            var wEntry = new Dictionary<string, object>
                            {
                                {"process", w.ProcessName}, {"pid", (int)w.Pid}, {"title", w.Title},
                                {"maximized", Win32.IsZoomed(w.Hwnd)}, {"minimized", Win32.IsIconic(w.Hwnd)}
                            };
                            Rectangle wRect;
                            if (Win32.TryGetWindowRect(w.Hwnd, out wRect))
                                wEntry["rect"] = new int[] { wRect.X, wRect.Y, wRect.Width, wRect.Height };
                            wins.Add(wEntry);
                        }
                        resp["windows"] = wins;
                        break;

                    case "shot":
                        Rectangle? shotRegion; string regionErr;
                        if (!TryParseRectArray(req, "region", out shotRegion, out regionErr))
                        { Fail(resp, "invalid_region", regionErr); break; }
                        CaptureIntoResp(req, resp, shotRegion);
                        resp["screen"] = GetScreenInfo(); AttachSession(resp, sessionId, isActiveConsole); resp["layout_hash"] = ComputeLayoutHash();
                        break;

                    case "uia":
                        bool uiaTruncated, uiaTimedOut;
                        resp["elements"] = GetUiaElements(GetInt(req, "max", 60), GetInt(req, "depth", 8), GetInt(req, "timeout_ms", 2500), out uiaTruncated, out uiaTimedOut);
                        resp["truncated"] = uiaTruncated; resp["timed_out"] = uiaTimedOut; resp["screen"] = GetScreenInfo();
                        break;

                    case "wait_for":
                        HandleWaitFor(req, resp, sw);
                        break;

                    case "focus":
                        string q = GetStr(req, "query", "").Trim();
                        if (string.IsNullOrEmpty(q)) { Fail(resp, null, "Focus query must not be empty"); break; }
                        string fState = GetStr(req, "state", "focus").Trim().ToLowerInvariant();
                        if (string.IsNullOrEmpty(fState)) fState = "focus";
                        if (fState != "focus" && fState != "maximize" && fState != "minimize" && fState != "restore" && fState != "close")
                        { Fail(resp, null, "Invalid focus state: " + fState); break; }
                        Rectangle? fRect; string fRectErr;
                        if (!TryParseRectArray(req, "rect", out fRect, out fRectErr)) { Fail(resp, null, fRectErr); break; }
                        List<WindowInfo> matchedWins = Win32.EnumerateTopLevelWindows(q, 0, false);
                        if (matchedWins.Count == 0) { Fail(resp, null, "Window not found: " + q); break; }
                        WindowInfo targetWin = matchedWins[0];
                        foreach (WindowInfo cand in matchedWins)
                        {
                            if (!cand.Cloaked && StaWorker.IsWindowOnCurrentDesktop(cand.Hwnd)) { targetWin = cand; break; }
                        }
                        if (fState == "close")
                        {
                            if (!Win32.PostMessage(targetWin.Hwnd, 0x0010u, IntPtr.Zero, IntPtr.Zero))
                            { Fail(resp, "input_blocked", "Failed to post WM_CLOSE (possible UIPI/UAC)"); break; }
                            Thread.Sleep(150);
                            resp["state"] = fState; resp["focused"] = MakeFocusedDict(targetWin, false);
                            resp["matched_count"] = matchedWins.Count;
                            AttachPostAction(req, resp, batchDepth);
                            break;
                        }
                        if (fState == "minimize")
                        {
                            Win32.ShowWindow(targetWin.Hwnd, 6);
                            Thread.Sleep(150);
                            resp["state"] = fState; resp["focused"] = MakeFocusedDict(targetWin, true);
                            resp["focused_verified"] = false; resp["matched_count"] = matchedWins.Count;
                            AttachPostAction(req, resp, batchDepth);
                            break;
                        }
                        if ((fState == "restore" || fRect.HasValue) && (Win32.IsZoomed(targetWin.Hwnd) || Win32.IsIconic(targetWin.Hwnd)))
                            Win32.ShowWindow(targetWin.Hwnd, 9);
                        Win32.FocusWindowPreserveState(targetWin.Hwnd);
                        if (fRect.HasValue)
                        {
                            if (!Win32.SetWindowPos(targetWin.Hwnd, IntPtr.Zero, fRect.Value.X, fRect.Value.Y, fRect.Value.Width, fRect.Value.Height, 0x0004u))
                            { Fail(resp, "input_blocked", "SetWindowPos failed (possible UIPI/UAC)"); break; }
                        }
                        if (fState == "maximize") Win32.ShowWindow(targetWin.Hwnd, 3);
                        Thread.Sleep(200);
                        var focusedObj = MakeFocusedDict(targetWin, true);
                        Rectangle afterRect;
                        if (Win32.TryGetWindowRect(targetWin.Hwnd, out afterRect))
                            focusedObj["rect"] = new int[] { afterRect.X, afterRect.Y, afterRect.Width, afterRect.Height };
                        resp["state"] = fState; resp["focused"] = focusedObj;
                        resp["focused_verified"] = (Win32.GetForegroundWindow() == targetWin.Hwnd);
                        resp["matched_count"] = matchedWins.Count;
                        AttachPostAction(req, resp, batchDepth);
                        break;

                    case "click":
                        int clickX, clickY;
                        if (GetInt(req, "uia_index", 0) > 0)
                        {
                            if (!TryResolveAnnotatedCenter(req, resp, out clickX, out clickY)) break;
                        }
                        else { clickX = GetInt(req, "x", 0); clickY = GetInt(req, "y", 0); }
                        Win32.MouseClick(clickX, clickY, GetBool(req, "right"), GetBool(req, "double"));
                        Thread.Sleep(ClampWait(req, "wait_ms", 350));
                        AttachPostAction(req, resp, batchDepth);
                        break;

                    case "click_uia":
                        string uq = GetStr(req, "query", "").Trim();
                        if (string.IsNullOrEmpty(uq)) { Fail(resp, null, "click_uia query must not be empty"); break; }
                        bool cTrunc, cTimed;
                        List<Dictionary<string, object>> uiaElems = GetUiaElements(GetInt(req, "max", 80), GetInt(req, "depth", 8), GetInt(req, "timeout_ms", 2500), out cTrunc, out cTimed);
                        Dictionary<string, object> matchedEl = SelectBestUiaMatch(uiaElems, uq, GetStr(req, "role", "").Trim());
                        if (matchedEl == null)
                        {
                            Fail(resp, null, "UIA element not found: " + uq);
                            resp["scanned"] = uiaElems.Count; resp["truncated"] = cTrunc; resp["timed_out"] = cTimed;
                            break;
                        }
                        int[] center = matchedEl["center"] as int[];
                        if (center == null || center.Length < 2) { Fail(resp, null, "UIA element missing center: " + uq); break; }
                        bool lockTaken = false;
                        try
                        {
                            if (batchDepth == 0)
                            {
                                Monitor.Enter(_inputLock, ref lockTaken);
                                if (IsLocked()) { resp["locked"] = true; Fail(resp, null, "Screen is locked or on secure desktop"); break; }
                                int curSid; bool curActive; GetSessionState(out curSid, out curActive);
                                if (!CheckMutatingGuardrails(req, resp, curSid, curActive, sw)) return resp;
                            }
                            Win32.MouseClick(center[0], center[1], GetBool(req, "right"), GetBool(req, "double"));
                            Thread.Sleep(ClampWait(req, "wait_ms", 350));
                            resp["matched"] = matchedEl; if (cTimed) resp["timed_out"] = true;
                            AttachPostAction(req, resp, batchDepth);
                        }
                        finally { if (lockTaken) Monitor.Exit(_inputLock); }
                        break;

                    case "drag":
                        Win32.MouseDrag(GetInt(req, "x1", 0), GetInt(req, "y1", 0), GetInt(req, "x2", 0), GetInt(req, "y2", 0), GetInt(req, "steps", 12), GetInt(req, "step_ms", 15), GetBool(req, "right"));
                        Thread.Sleep(ClampWait(req, "wait_ms", 250));
                        AttachPostAction(req, resp, batchDepth);
                        break;

                    case "scroll":
                        Win32.MouseScroll(GetInt(req, "x", 0), GetInt(req, "y", 0), GetInt(req, "delta", -600));
                        Thread.Sleep(ClampWait(req, "wait_ms", 300));
                        AttachPostAction(req, resp, batchDepth);
                        break;

                    case "type":
                        if (GetInt(req, "uia_index", 0) > 0)
                        {
                            int tx, ty;
                            if (!TryResolveAnnotatedCenter(req, resp, out tx, out ty)) break;
                            Win32.MouseClick(tx, ty, false, false);
                            Thread.Sleep(60);
                        }
                        string typeText = GetStr(req, "text", "");
                        if (GetBool(req, "clear"))
                        {
                            Win32.SendVkCombo(new ushort[] { 0x11, 0x41 }); Thread.Sleep(40);
                            Win32.SendVkCombo(new ushort[] { 0x08 }); Thread.Sleep(40);
                        }
                        if (GetBool(req, "paste") && !string.IsNullOrEmpty(typeText))
                        {
                            int pasteDelayMs = Math.Max(50, Math.Min(1000, GetInt(req, "paste_delay_ms", 150)));
                            uint seqAfterSet;
                            ClipboardSnapshot snap = StaWorker.SaveAndSetClipboard(typeText, out seqAfterSet);
                            try { Win32.SendVkCombo(new ushort[] { 0x11, 0x56 }); Thread.Sleep(pasteDelayMs); }
                            finally
                            {
                                StaWorker.RestoreClipboardIfUnchanged(snap, seqAfterSet);
                                if (snap != null && snap.ClonedImage != null) { try { snap.ClonedImage.Dispose(); } catch (Exception) { } snap.ClonedImage = null; }
                            }
                        }
                        else { Win32.SendUnicodeText(typeText); }
                        if (GetBool(req, "press_enter")) { Thread.Sleep(40); Win32.SendVkCombo(new ushort[] { 0x0D }); }
                        Thread.Sleep(ClampWait(req, "wait_ms", 150));
                        AttachPostAction(req, resp, batchDepth);
                        break;

                    case "key":
                        SendComboString(GetStr(req, "combo", ""));
                        Thread.Sleep(ClampWait(req, "wait_ms", 200));
                        AttachPostAction(req, resp, batchDepth);
                        break;

                    case "clipboard":
                        string mode = GetStr(req, "mode", "get").Trim().ToLowerInvariant();
                        if (mode == "set") { StaWorker.RunClipboard(true, GetStr(req, "text", "")); resp["mode"] = "set"; }
                        else if (mode == "get") { resp["mode"] = "get"; resp["text"] = StaWorker.RunClipboard(false, null); }
                        else { Fail(resp, "invalid_argument", "Invalid clipboard mode: " + mode); }
                        break;

                    case "sleep":
                        Thread.Sleep(ClampWait(req, "ms", 300));
                        break;

                    case "batch":
                        if (batchDepth >= 1) { Fail(resp, "nested_batch", "Nested batch actions are not allowed"); break; }
                        var stepsObj = req.ContainsKey("steps") ? req["steps"] as System.Collections.ArrayList : null;
                        if (stepsObj == null) { Fail(resp, null, "Batch requires a 'steps' array"); break; }
                        if (stepsObj.Count > MAX_BATCH_STEPS) { Fail(resp, null, "Batch exceeds max steps (" + MAX_BATCH_STEPS + ")"); break; }
                        int completedSteps = 0;
                        bool lastStepHadShot = false;
                        for (int stepIdx = 0; stepIdx < stepsObj.Count; stepIdx++)
                        {
                            if (!_running) break;
                            var stepReq = stepsObj[stepIdx] as Dictionary<string, object>;
                            if (stepReq == null)
                            { Fail(resp, null, "Batch step must be a JSON object"); resp["failed_step_index"] = stepIdx; resp["completed_steps"] = completedSteps; break; }

                            var effectiveStep = new Dictionary<string, object>(stepReq);
                            if (requireActiveConsole) effectiveStep["require_active_console"] = true;
                            if (!string.IsNullOrEmpty(expectedLayout))
                            {
                                string childExp = GetStr(effectiveStep, "expected_layout_hash", "").Trim();
                                if (string.IsNullOrEmpty(childExp)) effectiveStep["expected_layout_hash"] = expectedLayout;
                                else if (!string.Equals(childExp, expectedLayout, StringComparison.OrdinalIgnoreCase))
                                {
                                    string curL = ComputeLayoutHash();
                                    if (!string.Equals(expectedLayout, curL, StringComparison.OrdinalIgnoreCase))
                                    {
                                        Fail(resp, "stale_layout", "Desktop layout changed since screenshot");
                                        resp["expected_layout_hash"] = expectedLayout; resp["layout_hash"] = curL;
                                        resp["failed_step_index"] = stepIdx; resp["completed_steps"] = completedSteps;
                                        break;
                                    }
                                }
                            }

                            if (string.Equals(GetStr(effectiveStep, "action", ""), "shutdown", StringComparison.OrdinalIgnoreCase))
                            {
                                Fail(resp, "invalid_argument", "shutdown is not allowed inside batch");
                                resp["failed_step_index"] = stepIdx; resp["completed_steps"] = completedSteps;
                                break;
                            }

                            var r = Dispatch(effectiveStep, batchDepth + 1);
                            if (!(bool)r["ok"])
                            {
                                resp["ok"] = false;
                                resp["error"] = r.ContainsKey("error") ? r["error"] : "Batch step failed";
                                resp["failed_step_index"] = stepIdx; resp["completed_steps"] = completedSteps;
                                string[] copyKeys = new string[] { "error_code", "expected_layout_hash", "layout_hash", "inputs_sent", "inputs_expected", "monitor", "monitor_count", "timed_out" };
                                for (int k = 0; k < copyKeys.Length; k++)
                                    if (r.ContainsKey(copyKeys[k])) resp[copyKeys[k]] = r[copyKeys[k]];
                                break;
                            }

                            completedSteps++;
                            lastStepHadShot = r.ContainsKey("image");
                            string[] okCopy = new string[] { "image", "frame_hash", "annotation_id", "timed_out" };
                            for (int k = 0; k < okCopy.Length; k++)
                                if (r.ContainsKey(okCopy[k])) resp[okCopy[k]] = r[okCopy[k]];
                            if (r.ContainsKey("elements")) { resp["elements"] = r["elements"]; if (r.ContainsKey("truncated")) resp["truncated"] = r["truncated"]; }
                            if (r.ContainsKey("text") && GetStr(effectiveStep, "action", "") == "clipboard") resp["clipboard_text"] = r["text"];
                        }
                        resp["steps_done"] = completedSteps; resp["completed_steps"] = completedSteps;
                        if ((bool)resp["ok"] && GetBool(req, "want_shot") && !lastStepHadShot)
                        { AttachPostAction(req, resp, 0); }
                        else
                        {
                            resp["screen"] = GetScreenInfo();
                            int postSid; bool postActive; GetSessionState(out postSid, out postActive);
                            AttachSession(resp, postSid, postActive);
                            if (!resp.ContainsKey("layout_hash")) resp["layout_hash"] = ComputeLayoutHash();
                        }
                        break;

                    default:
                        Fail(resp, null, "Unknown action: " + action);
                        break;
                }
            }
            catch (AgentException aex)
            {
                Fail(resp, aex.ErrorCode, aex.Message);
                if (aex.ErrorCode == "input_blocked") { resp["inputs_sent"] = aex.Arg1; resp["inputs_expected"] = aex.Arg2; }
                else if (aex.ErrorCode == "invalid_monitor") { resp["monitor"] = aex.Arg1; resp["monitor_count"] = aex.Arg2; }
                else if (aex.ErrorCode == "point_off_screen") { resp["x"] = aex.Arg1; resp["y"] = aex.Arg2; }
                AttachSession(resp, sessionId, isActiveConsole);
            }

            resp["exec_ms"] = sw.ElapsedMilliseconds;
            return resp;
        }

        private static List<string> ParseComboTokens(string combo)
        {
            if (string.IsNullOrWhiteSpace(combo)) throw new ArgumentException("Invalid key combo: " + combo);
            string s = combo.Trim();
            var tokens = new List<string>();
            if (s == "+") { tokens.Add("+"); return tokens; }
            if (s[0] == '+') throw new ArgumentException("Invalid key combo: " + combo);

            int i = 0; int len = s.Length;
            while (i < len)
            {
                while (i < len && char.IsWhiteSpace(s[i])) i++;
                if (i >= len) throw new ArgumentException("Invalid key combo: " + combo);
                if (s[i] == '+')
                {
                    tokens.Add("+"); i++;
                    while (i < len && char.IsWhiteSpace(s[i])) i++;
                    if (i >= len) break;
                    if (s[i] != '+') throw new ArgumentException("Invalid key combo: " + combo);
                    i++;
                    while (i < len && char.IsWhiteSpace(s[i])) i++;
                    if (i >= len) throw new ArgumentException("Invalid key combo: " + combo);
                    continue;
                }
                int nextPlus = s.IndexOf('+', i);
                if (nextPlus < 0)
                {
                    string tail = s.Substring(i).Trim();
                    if (tail.Length == 0) throw new ArgumentException("Invalid key combo: " + combo);
                    tokens.Add(tail); break;
                }
                string part = s.Substring(i, nextPlus - i).Trim();
                if (part.Length == 0) throw new ArgumentException("Invalid key combo: " + combo);
                tokens.Add(part);
                i = nextPlus + 1;
                while (i < len && char.IsWhiteSpace(s[i])) i++;
                if (i >= len) throw new ArgumentException("Invalid key combo: " + combo);
            }
            return tokens;
        }

        private static bool TryResolveVk(string pt, out ushort vk)
        {
            if (VkMap.TryGetValue(pt, out vk)) return true;
            if (pt.Length == 1 && ((pt[0] >= 'a' && pt[0] <= 'z') || (pt[0] >= 'A' && pt[0] <= 'Z') || (pt[0] >= '0' && pt[0] <= '9')))
            { vk = (ushort)char.ToUpperInvariant(pt[0]); return true; }
            if ((pt[0] == 'f' || pt[0] == 'F') && pt.Length >= 2 && pt.Length <= 3)
            {
                int fn;
                if (int.TryParse(pt.Substring(1), NumberStyles.None, CultureInfo.InvariantCulture, out fn) && fn >= 1 && fn <= 24)
                { vk = (ushort)(0x6F + fn); return true; }
            }
            if (pt.Length == 4 && pt.StartsWith("num", StringComparison.OrdinalIgnoreCase) && pt[3] >= '0' && pt[3] <= '9')
            { vk = (ushort)(0x60 + (pt[3] - '0')); return true; }
            vk = 0; return false;
        }

        private static void SendComboString(string combo)
        {
            List<string> parts = ParseComboTokens(combo);
            var vks = new List<ushort>();
            foreach (string pt in parts)
            {
                if (pt.Length == 0) continue;
                ushort vk;
                if (!TryResolveVk(pt, out vk)) throw new ArgumentException("Unknown key: " + pt);
                vks.Add(vk);
            }
            if (vks.Count == 0) throw new ArgumentException("Key combo resolved to zero keys: " + combo);
            Win32.SendVkCombo(vks.ToArray());
        }

        private static void AttachPostAction(Dictionary<string, object> req, Dictionary<string, object> resp, int batchDepth)
        {
            bool wantShot = GetBool(req, "want_shot");
            if (batchDepth > 0 && !wantShot) return;
            if (wantShot) CaptureIntoResp(req, resp, null);
            resp["screen"] = GetScreenInfo();
            int sessionId; bool isActiveConsole; GetSessionState(out sessionId, out isActiveConsole);
            AttachSession(resp, sessionId, isActiveConsole);
            resp["layout_hash"] = ComputeLayoutHash();
        }

        private static string GetStr(Dictionary<string, object> d, string k, string def)
        {
            object v; return (d != null && d.TryGetValue(k, out v) && v != null) ? v.ToString() : def;
        }

        private static int GetInt(Dictionary<string, object> d, string k, int def)
        {
            object v;
            if (d != null && d.TryGetValue(k, out v) && v != null)
            {
                try { return Convert.ToInt32(v, CultureInfo.InvariantCulture); } catch (Exception) { }
            }
            return def;
        }

        private static bool GetBool(Dictionary<string, object> d, string k)
        {
            object v;
            if (d != null && d.TryGetValue(k, out v) && v != null)
            {
                try { return Convert.ToBoolean(v, CultureInfo.InvariantCulture); } catch (Exception) { }
            }
            return false;
        }
    }
}
