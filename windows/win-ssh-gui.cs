using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Globalization;
using System.IO;
using System.Linq;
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

    internal sealed class InputBlockedException : Exception
    {
        public readonly uint InputsSent;
        public readonly uint InputsExpected;

        public InputBlockedException(uint sent, uint expected)
            : base("SendInput was blocked (possible UIPI/UAC or secure desktop)")
        {
            InputsSent = sent;
            InputsExpected = expected;
        }
    }

    internal sealed class InvalidMonitorException : Exception
    {
        public readonly int MonitorIndex;
        public readonly int MonitorCount;

        public InvalidMonitorException(int monitorIndex, int monitorCount)
            : base(monitorCount > 0
                ? ("Monitor index out of range: " + monitorIndex + " (available: 0.." + (monitorCount - 1) + ")")
                : ("No monitors available (requested monitor: " + monitorIndex + ")"))
        {
            MonitorIndex = monitorIndex;
            MonitorCount = monitorCount;
        }
    }

    internal sealed class InvalidShotBoundsException : Exception
    {
        public readonly string ErrorCode;

        public InvalidShotBoundsException(string errorCode, string message)
            : base(message)
        {
            ErrorCode = errorCode;
        }
    }

    internal sealed class WindowInfo
    {
        public IntPtr Hwnd;
        public uint Pid;
        public string ProcessName;
        public string Title;
    }

    internal static class Win32
    {
        public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
        [DllImport("kernel32.dll", SetLastError = true)] public static extern bool ProcessIdToSessionId(uint dwProcessId, out uint pSessionId);
        [DllImport("kernel32.dll")] public static extern uint WTSGetActiveConsoleSessionId();
        [DllImport("user32.dll")] public static extern bool SetProcessDpiAwarenessContext(IntPtr dpiFlag);
        [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
        [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowText(IntPtr hWnd, StringBuilder lpString, int nMaxCount);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowTextLength(IntPtr hWnd);
        [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
        [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
        [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);
        [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
        [DllImport("user32.dll")] public static extern void SwitchToThisWindow(IntPtr hWnd, bool fAltTab);
        [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
        [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr hWnd);
        [DllImport("user32.dll")] public static extern bool IsZoomed(IntPtr hWnd);
        [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);
        [DllImport("dwmapi.dll")] public static extern int DwmGetWindowAttribute(IntPtr hwnd, int dwAttribute, out RECT pvAttribute, int cbAttribute);
        [DllImport("user32.dll", SetLastError = true)] public static extern bool SetWindowPos(IntPtr hWnd, IntPtr hWndInsertAfter, int X, int Y, int cx, int cy, uint uFlags);
        [DllImport("user32.dll", SetLastError = true)] public static extern bool PostMessage(IntPtr hWnd, uint Msg, IntPtr wParam, IntPtr lParam);
        [DllImport("user32.dll")] public static extern bool SetCursorPos(int X, int Y);
        [DllImport("user32.dll")] public static extern uint SendInput(uint nInputs, INPUT[] pInputs, int cbSize);
        [DllImport("user32.dll")] public static extern IntPtr MonitorFromPoint(POINT pt, uint dwFlags);
        [DllImport("shcore.dll")] public static extern int GetDpiForMonitor(IntPtr hmonitor, int dpiType, out uint dpiX, out uint dpiY);

        [StructLayout(LayoutKind.Sequential)]
        public struct POINT
        {
            public int X;
            public int Y;
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct RECT
        {
            public int Left;
            public int Top;
            public int Right;
            public int Bottom;
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct INPUT
        {
            public uint type;
            public InputUnion u;
        }

        [StructLayout(LayoutKind.Explicit)]
        public struct InputUnion
        {
            [FieldOffset(0)] public MOUSEINPUT mi;
            [FieldOffset(0)] public KEYBDINPUT ki;
            [FieldOffset(0)] public HARDWAREINPUT hi;
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct MOUSEINPUT
        {
            public int dx;
            public int dy;
            public uint mouseData;
            public uint dwFlags;
            public uint time;
            public IntPtr dwExtraInfo;
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct KEYBDINPUT
        {
            public ushort wVk;
            public ushort wScan;
            public uint dwFlags;
            public uint time;
            public IntPtr dwExtraInfo;
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct HARDWAREINPUT
        {
            public uint uMsg;
            public ushort wParamL;
            public ushort wParamH;
        }

        public const uint INPUT_MOUSE = 0;
        public const uint INPUT_KEYBOARD = 1;
        public const uint MOUSEEVENTF_LEFTDOWN = 0x0002;
        public const uint MOUSEEVENTF_LEFTUP = 0x0004;
        public const uint MOUSEEVENTF_RIGHTDOWN = 0x0008;
        public const uint MOUSEEVENTF_RIGHTUP = 0x0010;
        public const uint MOUSEEVENTF_WHEEL = 0x0800;
        public const uint KEYEVENTF_EXTENDEDKEY = 0x0001;
        public const uint KEYEVENTF_KEYUP = 0x0002;
        public const uint KEYEVENTF_UNICODE = 0x0004;
        public const int SW_MAXIMIZE = 3;
        public const int SW_MINIMIZE = 6;
        public const int SW_RESTORE = 9;
        public const uint SWP_NOZORDER = 0x0004;
        public const uint WM_CLOSE = 0x0010;
        public const int DWMWA_EXTENDED_FRAME_BOUNDS = 9;
        public const uint MONITOR_DEFAULTTONEAREST = 2;
        public const int MDT_EFFECTIVE_DPI = 0;
        private static readonly Guid ClsidVirtualDesktopManager = new Guid("aa509086-5ca9-4c25-8f95-589d3c07b48a");

        private static readonly HashSet<ushort> ExtendedVks = new HashSet<ushort>
        {
            0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B, 0x5C, 0x2C
        };

        public static void EnablePerMonitorV2()
        {
            try
            {
                if (!SetProcessDpiAwarenessContext(new IntPtr(-4)))
                    SetProcessDPIAware();
            }
            catch
            {
                try { SetProcessDPIAware(); } catch { }
            }
        }

        public static void FocusWindowPreserveState(IntPtr hwnd)
        {
            if (IsIconic(hwnd))
            {
                ShowWindow(hwnd, SW_RESTORE);
            }
            SwitchToThisWindow(hwnd, true);
            SetForegroundWindow(hwnd);
        }

        private static void SendInputsChecked(INPUT[] inputs)
        {
            if (inputs == null || inputs.Length == 0) return;
            uint expected = (uint)inputs.Length;
            uint sent = SendInput(expected, inputs, Marshal.SizeOf(typeof(INPUT)));
            if (sent < expected)
            {
                throw new InputBlockedException(sent, expected);
            }
        }

        public static void MouseClick(int x, int y, bool rightButton, bool doubleClick)
        {
            SetCursorPos(x, y);
            Thread.Sleep(35);
            uint down = rightButton ? MOUSEEVENTF_RIGHTDOWN : MOUSEEVENTF_LEFTDOWN;
            uint up = rightButton ? MOUSEEVENTF_RIGHTUP : MOUSEEVENTF_LEFTUP;
            int times = doubleClick ? 2 : 1;
            for (int i = 0; i < times; i++)
            {
                INPUT[] inp = new INPUT[2];
                inp[0].type = INPUT_MOUSE; inp[0].u.mi.dwFlags = down;
                inp[1].type = INPUT_MOUSE; inp[1].u.mi.dwFlags = up;
                SendInputsChecked(inp);
                if (i == 0 && doubleClick) Thread.Sleep(55);
            }
        }

        public static void MouseDrag(int x1, int y1, int x2, int y2, int steps, int stepMs, bool rightButton)
        {
            steps = Math.Max(2, Math.Min(100, steps));
            stepMs = Math.Max(5, Math.Min(200, stepMs));
            uint down = rightButton ? MOUSEEVENTF_RIGHTDOWN : MOUSEEVENTF_LEFTDOWN;
            uint up = rightButton ? MOUSEEVENTF_RIGHTUP : MOUSEEVENTF_LEFTUP;

            SetCursorPos(x1, y1);
            Thread.Sleep(40);
            INPUT[] d = new INPUT[1];
            d[0].type = INPUT_MOUSE; d[0].u.mi.dwFlags = down;
            SendInputsChecked(d);
            Thread.Sleep(30);

            for (int i = 1; i <= steps; i++)
            {
                int cx = x1 + (int)Math.Round((x2 - x1) * (i / (double)steps));
                int cy = y1 + (int)Math.Round((y2 - y1) * (i / (double)steps));
                SetCursorPos(cx, cy);
                Thread.Sleep(stepMs);
            }

            INPUT[] u = new INPUT[1];
            u[0].type = INPUT_MOUSE; u[0].u.mi.dwFlags = up;
            SendInputsChecked(u);
        }

        public static void MouseScroll(int x, int y, int delta)
        {
            SetCursorPos(x, y);
            Thread.Sleep(35);
            INPUT[] inp = new INPUT[1];
            inp[0].type = INPUT_MOUSE;
            inp[0].u.mi.dwFlags = MOUSEEVENTF_WHEEL;
            inp[0].u.mi.mouseData = unchecked((uint)delta);
            SendInputsChecked(inp);
        }

        public static void SendUnicodeText(string text)
        {
            if (string.IsNullOrEmpty(text)) return;
            for (int i = 0; i < text.Length; i++)
            {
                char c = text[i];
                if (c == '\r') continue;
                if (c == '\n') { SendVkCombo(new ushort[] { 0x0D }); continue; }
                if (c == '\t') { SendVkCombo(new ushort[] { 0x09 }); continue; }

                if (char.IsHighSurrogate(c) && i + 1 < text.Length && char.IsLowSurrogate(text[i + 1]))
                {
                    char low = text[++i];
                    INPUT[] pair = new INPUT[4];
                    pair[0].type = INPUT_KEYBOARD; pair[0].u.ki.wScan = (ushort)c; pair[0].u.ki.dwFlags = KEYEVENTF_UNICODE;
                    pair[1].type = INPUT_KEYBOARD; pair[1].u.ki.wScan = (ushort)low; pair[1].u.ki.dwFlags = KEYEVENTF_UNICODE;
                    pair[2].type = INPUT_KEYBOARD; pair[2].u.ki.wScan = (ushort)c; pair[2].u.ki.dwFlags = KEYEVENTF_UNICODE | KEYEVENTF_KEYUP;
                    pair[3].type = INPUT_KEYBOARD; pair[3].u.ki.wScan = (ushort)low; pair[3].u.ki.dwFlags = KEYEVENTF_UNICODE | KEYEVENTF_KEYUP;
                    SendInputsChecked(pair);
                    Thread.Sleep(5);
                    continue;
                }

                INPUT[] inp = new INPUT[2];
                inp[0].type = INPUT_KEYBOARD; inp[0].u.ki.wScan = (ushort)c; inp[0].u.ki.dwFlags = KEYEVENTF_UNICODE;
                inp[1].type = INPUT_KEYBOARD; inp[1].u.ki.wScan = (ushort)c; inp[1].u.ki.dwFlags = KEYEVENTF_UNICODE | KEYEVENTF_KEYUP;
                SendInputsChecked(inp);
                Thread.Sleep(4);
            }
        }

        public static void SendVkCombo(ushort[] vks)
        {
            if (vks == null || vks.Length == 0) return;
            int n = vks.Length;
            INPUT[] inp = new INPUT[n * 2];
            for (int i = 0; i < n; i++)
            {
                uint ext = ExtendedVks.Contains(vks[i]) ? KEYEVENTF_EXTENDEDKEY : 0u;
                inp[i].type = INPUT_KEYBOARD;
                inp[i].u.ki.wVk = vks[i];
                inp[i].u.ki.dwFlags = ext;
            }
            for (int i = 0; i < n; i++)
            {
                ushort vk = vks[n - 1 - i];
                uint ext = ExtendedVks.Contains(vk) ? KEYEVENTF_EXTENDEDKEY : 0u;
                inp[n + i].type = INPUT_KEYBOARD;
                inp[n + i].u.ki.wVk = vk;
                inp[n + i].u.ki.dwFlags = ext | KEYEVENTF_KEYUP;
            }
            SendInputsChecked(inp);
        }

        public static List<WindowInfo> FindMatchingWindows(string query)
        {
            var pidNames = new Dictionary<uint, string>();
            var fallbackMainWindows = new List<WindowInfo>();
            Process[] procs = Process.GetProcesses();
            try
            {
                foreach (Process p in procs)
                {
                    try
                    {
                        uint pid = unchecked((uint)p.Id);
                        string pname = p.ProcessName ?? "";
                        pidNames[pid] = pname;
                        IntPtr mh = p.MainWindowHandle;
                        if (mh != IntPtr.Zero)
                        {
                            string mtitle = p.MainWindowTitle ?? "";
                            if (pname.IndexOf(query, StringComparison.OrdinalIgnoreCase) >= 0 ||
                                mtitle.IndexOf(query, StringComparison.OrdinalIgnoreCase) >= 0)
                            {
                                fallbackMainWindows.Add(new WindowInfo
                                {
                                    Hwnd = mh,
                                    Pid = pid,
                                    ProcessName = pname,
                                    Title = mtitle
                                });
                            }
                        }
                    }
                    catch (Win32Exception) { }
                    catch (InvalidOperationException) { }
                    catch (NotSupportedException) { }
                }
            }
            finally
            {
                foreach (Process p in procs) { try { p.Dispose(); } catch (Exception) { } }
            }

            var matches = new List<WindowInfo>();
            var seenHwnds = new HashSet<IntPtr>();
            EnumWindowsProc cb = delegate(IntPtr hWnd, IntPtr lParam)
            {
                if (hWnd == IntPtr.Zero || !IsWindowVisible(hWnd)) return true;
                int len = GetWindowTextLength(hWnd);
                string title = "";
                if (len > 0)
                {
                    StringBuilder sb = new StringBuilder(len + 1);
                    GetWindowText(hWnd, sb, sb.Capacity);
                    title = sb.ToString();
                }
                if (string.IsNullOrEmpty(title)) return true;

                uint pid;
                GetWindowThreadProcessId(hWnd, out pid);
                string pname;
                if (!pidNames.TryGetValue(pid, out pname)) pname = "";

                if (pname.IndexOf(query, StringComparison.OrdinalIgnoreCase) >= 0 ||
                    title.IndexOf(query, StringComparison.OrdinalIgnoreCase) >= 0)
                {
                    if (seenHwnds.Add(hWnd))
                    {
                        matches.Add(new WindowInfo
                        {
                            Hwnd = hWnd,
                            Pid = pid,
                            ProcessName = pname,
                            Title = title
                        });
                    }
                }
                return true;
            };
            EnumWindows(cb, IntPtr.Zero);
            GC.KeepAlive(cb);

            foreach (WindowInfo fb in fallbackMainWindows)
            {
                if (seenHwnds.Add(fb.Hwnd))
                {
                    matches.Add(fb);
                }
            }
            return matches;
        }

        public static string GetForegroundTitle()
        {
            IntPtr h = GetForegroundWindow();
            if (h == IntPtr.Zero) return "";
            StringBuilder sb = new StringBuilder(512);
            GetWindowText(h, sb, sb.Capacity);
            return sb.ToString();
        }

        public static uint GetForegroundPid()
        {
            IntPtr h = GetForegroundWindow();
            if (h == IntPtr.Zero) return 0;
            uint pid;
            GetWindowThreadProcessId(h, out pid);
            return pid;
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
                IntPtr hMon = MonitorFromPoint(pt, MONITOR_DEFAULTTONEAREST);
                if (hMon != IntPtr.Zero)
                {
                    uint x;
                    uint y;
                    if (GetDpiForMonitor(hMon, MDT_EFFECTIVE_DPI, out x, out y) == 0 && x > 0 && y > 0)
                    {
                        dpiX = x;
                        dpiY = y;
                    }
                }
            }
            catch (Exception) { }
        }

        public static bool TryGetWindowRect(IntPtr hwnd, out Rectangle rect)
        {
            rect = Rectangle.Empty;
            if (hwnd == IntPtr.Zero) return false;
            RECT r;
            try
            {
                if (DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, out r, Marshal.SizeOf(typeof(RECT))) == 0)
                {
                    int dw = r.Right - r.Left;
                    int dh = r.Bottom - r.Top;
                    if (dw > 0 && dh > 0)
                    {
                        rect = new Rectangle(r.Left, r.Top, dw, dh);
                        return true;
                    }
                }
            }
            catch (Exception) { }
            try
            {
                if (GetWindowRect(hwnd, out r))
                {
                    int w = r.Right - r.Left;
                    int h = r.Bottom - r.Top;
                    if (w > 0 && h > 0)
                    {
                        rect = new Rectangle(r.Left, r.Top, w, h);
                        return true;
                    }
                }
            }
            catch (Exception) { }
            return false;
        }

        public static bool IsWindowOnCurrentDesktop(IntPtr hwnd)
        {
            if (hwnd == IntPtr.Zero) return true;
            object obj = null;
            try
            {
                Type t = Type.GetTypeFromCLSID(ClsidVirtualDesktopManager);
                if (t == null) return true;
                obj = Activator.CreateInstance(t);
                IVirtualDesktopManager vdm = obj as IVirtualDesktopManager;
                if (vdm == null) return true;
                bool onCurrent;
                int hr = vdm.IsWindowOnCurrentVirtualDesktop(hwnd, out onCurrent);
                if (hr == 0) return onCurrent;
                return true;
            }
            catch (Exception)
            {
                return true;
            }
            finally
            {
                if (obj != null)
                {
                    try
                    {
                        if (Marshal.IsComObject(obj)) Marshal.ReleaseComObject(obj);
                    }
                    catch (Exception) { }
                }
            }
        }
    }

    internal static class Program
    {
        private const string VERSION = "1.5.0";
        private const int MAX_REQ_BYTES = 1024 * 1024;
        private const int MAX_BATCH_STEPS = 100;
        private const int MAX_CONCURRENT_CLIENTS = 16;
        private const int READ_DEADLINE_MS = 5000;
        private static int _port = 18799;
        private static string _tokenPath;
        private static byte[] _tokenBytes;
        private static volatile bool _running = true;
        private static volatile TcpListener _listener;
        private static int _activeClients = 0;
        private static readonly SemaphoreSlim _clientSlots = new SemaphoreSlim(MAX_CONCURRENT_CLIENTS, MAX_CONCURRENT_CLIENTS);
        private static readonly object _inputLock = new object();
        private static readonly int CurrentPid;
        private static readonly int CurrentSessionId;
        private static readonly ImageCodecInfo JpegCodec = ImageCodecInfo.GetImageEncoders().First(c => c.FormatID == ImageFormat.Jpeg.Guid);

        private static JavaScriptSerializer CreateJsonSerializer()
        {
            return new JavaScriptSerializer { MaxJsonLength = 32 * 1024 * 1024 };
        }

        static Program()
        {
            using (Process me = Process.GetCurrentProcess())
            {
                CurrentPid = me.Id;
                int fallbackSid = me.SessionId;
                try
                {
                    uint sid;
                    if (Win32.ProcessIdToSessionId(unchecked((uint)CurrentPid), out sid))
                        CurrentSessionId = unchecked((int)sid);
                    else
                        CurrentSessionId = fallbackSid;
                }
                catch (Exception)
                {
                    CurrentSessionId = fallbackSid;
                }
            }
        }

        private sealed class MonitorSignature : IComparable<MonitorSignature>
        {
            public int X;
            public int Y;
            public int Width;
            public int Height;
            public int Primary;
            public uint DpiX;
            public uint DpiY;

            public int CompareTo(MonitorSignature other)
            {
                if (other == null) return 1;
                int c = X.CompareTo(other.X);
                if (c != 0) return c;
                c = Y.CompareTo(other.Y);
                if (c != 0) return c;
                c = Width.CompareTo(other.Width);
                if (c != 0) return c;
                c = Height.CompareTo(other.Height);
                if (c != 0) return c;
                c = other.Primary.CompareTo(Primary);
                if (c != 0) return c;
                c = DpiX.CompareTo(other.DpiX);
                if (c != 0) return c;
                return DpiY.CompareTo(other.DpiY);
            }
        }

        private static readonly Dictionary<string, ushort> VkMap = new Dictionary<string, ushort>(StringComparer.OrdinalIgnoreCase)
        {
            {"enter",0x0D},{"return",0x0D},{"esc",0x1B},{"escape",0x1B},{"tab",0x09},
            {"backspace",0x08},{"delete",0x2E},{"del",0x2E},{"insert",0x2D},{"ins",0x2D},
            {"space",0x20},{"printscreen",0x2C},{"prtsc",0x2C},
            {"up",0x26},{"down",0x28},{"left",0x25},{"right",0x27},
            {"home",0x24},{"end",0x23},{"pgup",0x21},{"pgdn",0x22},
            {"ctrl",0x11},{"control",0x11},{"alt",0x12},{"shift",0x10},{"win",0x5B},
            {"f1",0x70},{"f2",0x71},{"f3",0x72},{"f4",0x73},{"f5",0x74},{"f6",0x75},
            {"f7",0x76},{"f8",0x77},{"f9",0x78},{"f10",0x79},{"f11",0x7A},{"f12",0x7B},
            {",",0xBC},{".",0xBE},{"/",0xBF},{"-",0xBD},{"=",0xBB},{"plus",0xBB},{"+",0xBB},
            {";",0xBA},{"'",0xDE},{"[",0xDB},{"]",0xDD},{"\\",0xDC},{"`",0xC0}
        };

        private static readonly HashSet<string> InteractiveTypes = new HashSet<string>
        {
            "ControlType.Button","ControlType.Edit","ControlType.CheckBox",
            "ControlType.RadioButton","ControlType.MenuItem","ControlType.TabItem",
            "ControlType.Hyperlink","ControlType.ListItem","ControlType.ComboBox",
            "ControlType.TreeItem","ControlType.Document","ControlType.Text"
        };

        [STAThread]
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
                    if (int.TryParse(args[++i], out parsed) && parsed >= 1 && parsed <= 65535)
                        _port = parsed;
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

                string tokDir = Path.GetDirectoryName(_tokenPath);
                if (!string.IsNullOrEmpty(tokDir))
                {
                    EnsureTokenDirectorySecure(tokDir);
                }
                EnsureNotReparsePoint(_tokenPath);

                string token = "";
                if (File.Exists(_tokenPath))
                {
                    HardenTokenAcl(_tokenPath);
                    token = File.ReadAllText(_tokenPath, Encoding.UTF8).Trim();
                }

                if (string.IsNullOrEmpty(token) || token.Length < 16)
                {
                    byte[] buf = new byte[24];
                    using (RandomNumberGenerator rng = RandomNumberGenerator.Create()) rng.GetBytes(buf);
                    token = BitConverter.ToString(buf).Replace("-", "").ToLowerInvariant();
                    WriteTokenSecurely(_tokenPath, token);
                }
                _tokenBytes = Encoding.UTF8.GetBytes(token);

                TcpListener listener = new TcpListener(IPAddress.Loopback, _port);
                _listener = listener;
                listener.Start();

                while (_running)
                {
                    TcpClient accepted;
                    try
                    {
                        accepted = listener.AcceptTcpClient();
                    }
                    catch (SocketException)
                    {
                        if (!_running) break;
                        Thread.Sleep(50);
                        continue;
                    }
                    catch (ObjectDisposedException)
                    {
                        if (!_running) break;
                        Thread.Sleep(50);
                        continue;
                    }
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
                    try
                    {
                        ThreadPool.QueueUserWorkItem(HandleClientWorker, accepted);
                    }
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
            }
        }

        private static void StopListenerSafe()
        {
            TcpListener l = _listener;
            if (l != null)
            {
                try { l.Stop(); }
                catch (SocketException) { }
                catch (ObjectDisposedException) { }
            }
        }

        private static void RejectBusyClient(TcpClient client)
        {
            try
            {
                client.SendTimeout = 200;
                using (NetworkStream ns = client.GetStream())
                {
                    byte[] msg = Encoding.UTF8.GetBytes("{\"ok\":false,\"error_code\":\"server_busy\",\"error\":\"Too many concurrent connections\"}\n");
                    ns.Write(msg, 0, msg.Length);
                    ns.Flush();
                }
            }
            catch (Exception) { }
            finally
            {
                try { client.Close(); } catch (Exception) { }
            }
        }

        private static void HandleClientWorker(object state)
        {
            TcpClient client = (TcpClient)state;
            try
            {
                client.ReceiveTimeout = READ_DEADLINE_MS;
                client.SendTimeout = 20000;
                HandleClient(client);
            }
            catch (SocketException) { }
            catch (IOException) { }
            catch (Exception) { }
            finally
            {
                try { client.Close(); } catch (Exception) { }
                Interlocked.Decrement(ref _activeClients);
                _clientSlots.Release();
                if (!_running) StopListenerSafe();
            }
        }

        private static DirectorySecurity BuildOwnerOnlyDirectorySecurity()
        {
            DirectorySecurity sec = new DirectorySecurity();
            sec.SetAccessRuleProtection(true, false);
            using (WindowsIdentity id = WindowsIdentity.GetCurrent())
            {
                SecurityIdentifier me = id.User;
                if (me == null)
                    throw new InvalidOperationException("Cannot resolve current Windows user SID for directory ACL");
                SecurityIdentifier sys = new SecurityIdentifier(WellKnownSidType.LocalSystemSid, null);
                sec.AddAccessRule(new FileSystemAccessRule(
                    me,
                    FileSystemRights.FullControl,
                    InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit,
                    PropagationFlags.None,
                    AccessControlType.Allow));
                sec.AddAccessRule(new FileSystemAccessRule(
                    sys,
                    FileSystemRights.FullControl,
                    InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit,
                    PropagationFlags.None,
                    AccessControlType.Allow));
            }
            return sec;
        }

        private static void EnsureNotReparsePoint(string path)
        {
            if (string.IsNullOrEmpty(path)) return;
            if (File.Exists(path) || Directory.Exists(path))
            {
                FileAttributes attrs = File.GetAttributes(path);
                if ((attrs & FileAttributes.ReparsePoint) != 0)
                    throw new UnauthorizedAccessException("Refusing symlink/reparse point: " + path);
            }
        }

        private static bool IsSharedProfileDir(string dirPath)
        {
            string norm = Path.GetFullPath(dirPath).TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
            string leaf = Path.GetFileName(norm);
            if (string.Equals(leaf, ".ssh", StringComparison.OrdinalIgnoreCase)) return true;
            string userProfile = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            string localAppData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            string tempDir = Path.GetTempPath().TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
            if (!string.IsNullOrEmpty(userProfile) && string.Equals(norm, Path.GetFullPath(userProfile).TrimEnd('\\', '/'), StringComparison.OrdinalIgnoreCase)) return true;
            if (!string.IsNullOrEmpty(localAppData) && string.Equals(norm, Path.GetFullPath(localAppData).TrimEnd('\\', '/'), StringComparison.OrdinalIgnoreCase)) return true;
            if (!string.IsNullOrEmpty(tempDir) && string.Equals(norm, Path.GetFullPath(tempDir).TrimEnd('\\', '/'), StringComparison.OrdinalIgnoreCase)) return true;
            return false;
        }

        private static void EnsureTokenDirectorySecure(string dirPath)
        {
            if (Directory.Exists(dirPath))
            {
                EnsureNotReparsePoint(dirPath);
                if (!IsSharedProfileDir(dirPath))
                {
                    Directory.SetAccessControl(dirPath, BuildOwnerOnlyDirectorySecurity());
                }
            }
            else
            {
                DirectorySecurity dsec = BuildOwnerOnlyDirectorySecurity();
                Directory.CreateDirectory(dirPath, dsec);
                EnsureNotReparsePoint(dirPath);
            }
        }

        private static FileSecurity BuildOwnerOnlyFileSecurity()
        {
            FileSecurity sec = new FileSecurity();
            sec.SetAccessRuleProtection(true, false);
            using (WindowsIdentity id = WindowsIdentity.GetCurrent())
            {
                SecurityIdentifier me = id.User;
                if (me == null)
                    throw new InvalidOperationException("Cannot resolve current Windows user SID for token ACL");
                SecurityIdentifier sys = new SecurityIdentifier(WellKnownSidType.LocalSystemSid, null);
                sec.AddAccessRule(new FileSystemAccessRule(me, FileSystemRights.FullControl, AccessControlType.Allow));
                sec.AddAccessRule(new FileSystemAccessRule(sys, FileSystemRights.FullControl, AccessControlType.Allow));
            }
            return sec;
        }

        private static void HardenTokenAcl(string path)
        {
            EnsureNotReparsePoint(path);
            FileSecurity sec = BuildOwnerOnlyFileSecurity();
            File.SetAccessControl(path, sec);
        }

        private static void WriteTokenSecurely(string path, string token)
        {
            EnsureNotReparsePoint(path);
            FileSecurity sec = BuildOwnerOnlyFileSecurity();
            string tmpPath = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                using (File.Create(tmpPath, 4096, FileOptions.None, sec))
                {
                }
                HardenTokenAcl(tmpPath);

                byte[] data = new UTF8Encoding(false).GetBytes(token);
                using (FileStream fs = new FileStream(tmpPath, FileMode.Open, FileAccess.Write, FileShare.None))
                {
                    fs.Write(data, 0, data.Length);
                    fs.Flush(true);
                }

                EnsureNotReparsePoint(path);
                if (File.Exists(path)) File.Delete(path);
                File.Move(tmpPath, path);
                HardenTokenAcl(path);
            }
            catch
            {
                try { if (File.Exists(tmpPath)) File.Delete(tmpPath); } catch (Exception) { }
                throw;
            }
        }

        private static bool FixedTimeTokenEquals(string candidate)
        {
            if (string.IsNullOrEmpty(candidate) || _tokenBytes == null) return false;
            byte[] cand = Encoding.UTF8.GetBytes(candidate);
            if (cand.Length != _tokenBytes.Length) return false;
            int diff = 0;
            for (int i = 0; i < cand.Length; i++) diff |= (cand[i] ^ _tokenBytes[i]);
            return diff == 0;
        }

        private static string ReadBoundedLine(NetworkStream ns, int deadlineMs)
        {
            Stopwatch sw = Stopwatch.StartNew();
            using (MemoryStream ms = new MemoryStream())
            {
                byte[] buf = new byte[4096];
                while (ms.Length < MAX_REQ_BYTES)
                {
                    int remaining = deadlineMs - (int)sw.ElapsedMilliseconds;
                    if (remaining <= 0)
                        throw new TimeoutException("Request read timed out (" + deadlineMs + " ms deadline)");
                    ns.ReadTimeout = remaining;
                    int n;
                    try
                    {
                        n = ns.Read(buf, 0, Math.Min(buf.Length, MAX_REQ_BYTES - (int)ms.Length));
                    }
                    catch (IOException ex)
                    {
                        if (sw.ElapsedMilliseconds >= deadlineMs)
                            throw new TimeoutException("Request read timed out (" + deadlineMs + " ms deadline)");
                        SocketException sex = ex.InnerException as SocketException;
                        if (sex != null && sex.SocketErrorCode == SocketError.TimedOut)
                            throw new TimeoutException("Request read timed out (" + deadlineMs + " ms deadline)");
                        throw;
                    }
                    if (n <= 0) break;
                    int nl = Array.IndexOf(buf, (byte)'\n', 0, n);
                    if (nl >= 0)
                    {
                        ms.Write(buf, 0, nl);
                        return Encoding.UTF8.GetString(ms.ToArray()).TrimEnd('\r');
                    }
                    ms.Write(buf, 0, n);
                    if (sw.ElapsedMilliseconds >= deadlineMs)
                        throw new TimeoutException("Request read timed out (" + deadlineMs + " ms deadline)");
                }
                if (ms.Length >= MAX_REQ_BYTES) throw new InvalidOperationException("Request exceeds 1 MB limit");
                return Encoding.UTF8.GetString(ms.ToArray()).TrimEnd('\r');
            }
        }

        private static void HandleClient(TcpClient client)
        {
            JavaScriptSerializer json = CreateJsonSerializer();
            using (NetworkStream ns = client.GetStream())
            using (StreamWriter writer = new StreamWriter(ns, new UTF8Encoding(false)) { AutoFlush = true })
            {
                Dictionary<string, object> resp;
                try
                {
                    string line = ReadBoundedLine(ns, READ_DEADLINE_MS);
                    if (string.IsNullOrWhiteSpace(line)) return;
                    var req = json.Deserialize<Dictionary<string, object>>(line);
                    if (req == null || !FixedTimeTokenEquals(GetStr(req, "token", "")))
                    {
                        resp = new Dictionary<string, object> { { "ok", false }, { "error", "Unauthorized" } };
                    }
                    else
                    {
                        resp = Dispatch(req, 0);
                    }
                }
                catch (TimeoutException tex)
                {
                    resp = new Dictionary<string, object> { { "ok", false }, { "error_code", "read_timeout" }, { "error", tex.Message } };
                }
                catch (Exception ex)
                {
                    resp = new Dictionary<string, object> { { "ok", false }, { "error", ex.Message } };
                }
                string outJson;
                try
                {
                    outJson = json.Serialize(resp);
                }
                catch (Exception ex)
                {
                    outJson = json.Serialize(new Dictionary<string, object> { { "ok", false }, { "error", "Serialization error: " + ex.Message } });
                }
                writer.WriteLine(outJson);
            }
        }

        private static bool IsLocked()
        {
            Process[] procs = null;
            try
            {
                procs = Process.GetProcessesByName("LogonUI");
                foreach (Process p in procs)
                {
                    try { if (p.SessionId == CurrentSessionId) return true; }
                    catch (Win32Exception) { return true; }
                    catch (InvalidOperationException) { return true; }
                    catch (Exception) { return true; }
                }
                return false;
            }
            catch (Win32Exception) { return true; }
            catch (InvalidOperationException) { return true; }
            catch (Exception) { return true; }
            finally
            {
                if (procs != null) foreach (Process p in procs) { try { p.Dispose(); } catch (Exception) { } }
            }
        }

        private static void GetSessionState(out int sessionId, out bool isActiveConsole)
        {
            uint sid = unchecked((uint)CurrentSessionId);
            try
            {
                uint resolved;
                if (Win32.ProcessIdToSessionId(unchecked((uint)CurrentPid), out resolved))
                    sid = resolved;
            }
            catch (Exception) { }

            uint activeConsole = 0xFFFFFFFFu;
            try
            {
                activeConsole = Win32.WTSGetActiveConsoleSessionId();
            }
            catch (Exception) { }

            sessionId = unchecked((int)sid);
            isActiveConsole = (activeConsole != 0xFFFFFFFFu && activeConsole == sid);
        }

        private static string ComputeLayoutHash()
        {
            Rectangle vs = SystemInformation.VirtualScreen;
            Screen[] screens = Screen.AllScreens;
            List<MonitorSignature> sigs = new List<MonitorSignature>(screens.Length);
            for (int i = 0; i < screens.Length; i++)
            {
                Rectangle b = screens[i].Bounds;
                uint dpiX;
                uint dpiY;
                Win32.GetMonitorDpi(b, out dpiX, out dpiY);
                sigs.Add(new MonitorSignature
                {
                    X = b.X,
                    Y = b.Y,
                    Width = b.Width,
                    Height = b.Height,
                    Primary = screens[i].Primary ? 1 : 0,
                    DpiX = dpiX,
                    DpiY = dpiY
                });
            }
            sigs.Sort();

            StringBuilder sb = new StringBuilder();
            sb.AppendFormat(CultureInfo.InvariantCulture, "vs:{0},{1},{2},{3}|", vs.X, vs.Y, vs.Width, vs.Height);
            for (int i = 0; i < sigs.Count; i++)
            {
                if (i > 0) sb.Append(';');
                MonitorSignature m = sigs[i];
                sb.AppendFormat(
                    CultureInfo.InvariantCulture,
                    "m:{0},{1},{2},{3},{4},{5},{6}",
                    m.X, m.Y, m.Width, m.Height, m.Primary, m.DpiX, m.DpiY);
            }

            byte[] data = Encoding.UTF8.GetBytes(sb.ToString());
            using (SHA256 sha = SHA256.Create())
            {
                byte[] hash = sha.ComputeHash(data);
                return BitConverter.ToString(hash, 0, 6).Replace("-", "").ToLowerInvariant();
            }
        }

        private static List<Dictionary<string, object>> GetMonitors()
        {
            var list = new List<Dictionary<string, object>>();
            Screen[] screens = Screen.AllScreens;
            for (int i = 0; i < screens.Length; i++)
            {
                Rectangle b = screens[i].Bounds;
                uint dpiX;
                uint dpiY;
                Win32.GetMonitorDpi(b, out dpiX, out dpiY);
                list.Add(new Dictionary<string, object>
                {
                    {"index", i}, {"primary", screens[i].Primary},
                    {"x", b.X}, {"y", b.Y}, {"width", b.Width}, {"height", b.Height},
                    {"dpi_x", (int)dpiX}, {"dpi_y", (int)dpiY},
                    {"device", screens[i].DeviceName}
                });
            }
            return list;
        }

        private static Dictionary<string, object> GetScreenInfo()
        {
            Rectangle b = Screen.PrimaryScreen.Bounds;
            IntPtr hwnd = Win32.GetForegroundWindow();
            string title = Win32.GetForegroundTitle();
            uint pid = Win32.GetForegroundPid();
            string procName = "";
            if (pid > 0)
            {
                try { using (Process pr = Process.GetProcessById((int)pid)) { procName = pr.ProcessName; } }
                catch (ArgumentException) { }
                catch (InvalidOperationException) { }
                catch (Win32Exception) { }
            }
            return new Dictionary<string, object>
            {
                {"width", b.Width}, {"height", b.Height},
                {"active_window", title}, {"active_process", procName},
                {"active_pid", pid},
                {"active_maximized", hwnd != IntPtr.Zero && Win32.IsZoomed(hwnd)},
                {"active_window_on_current_desktop", Win32.IsWindowOnCurrentDesktop(hwnd)}
            };
        }

        private static bool TryParseRectArray(Dictionary<string, object> req, string key, out Rectangle? rect, out string parseError)
        {
            rect = null;
            parseError = null;
            object raw;
            if (req == null || !req.TryGetValue(key, out raw) || raw == null)
                return true;

            System.Collections.ArrayList arr = raw as System.Collections.ArrayList;
            if (arr == null || arr.Count != 4)
            {
                parseError = key + " must be a 4-integer array [x, y, width, height]";
                return false;
            }
            try
            {
                int rx = Convert.ToInt32(arr[0], CultureInfo.InvariantCulture);
                int ry = Convert.ToInt32(arr[1], CultureInfo.InvariantCulture);
                int rw = Convert.ToInt32(arr[2], CultureInfo.InvariantCulture);
                int rh = Convert.ToInt32(arr[3], CultureInfo.InvariantCulture);
                if (rw <= 0 || rh <= 0)
                {
                    parseError = key + " width and height must be positive";
                    return false;
                }
                rect = new Rectangle(rx, ry, rw, rh);
                return true;
            }
            catch (FormatException) { parseError = key + " must contain 4 integers"; return false; }
            catch (InvalidCastException) { parseError = key + " must contain 4 integers"; return false; }
            catch (OverflowException) { parseError = key + " contains out-of-range integers"; return false; }
        }

        private static Dictionary<string, object> CaptureScreenBase64(string format, long quality, int monitorIndex, bool virtualScreen, int maxWidth, bool activeWindow, Rectangle? region)
        {
            quality = Math.Max(1L, Math.Min(100L, quality));
            Rectangle vs = SystemInformation.VirtualScreen;
            Rectangle b;
            if (region.HasValue)
            {
                Rectangle clipped = Rectangle.Intersect(region.Value, vs);
                if (clipped.Width <= 0 || clipped.Height <= 0)
                {
                    throw new InvalidShotBoundsException("invalid_region", "Requested region is empty or outside virtual screen");
                }
                b = clipped;
            }
            else if (activeWindow)
            {
                IntPtr fg = Win32.GetForegroundWindow();
                if (fg == IntPtr.Zero || Win32.IsIconic(fg))
                {
                    throw new InvalidShotBoundsException("invalid_window_rect", "No non-minimized foreground window to capture");
                }
                Rectangle wr;
                if (!Win32.TryGetWindowRect(fg, out wr))
                {
                    throw new InvalidShotBoundsException("invalid_window_rect", "Failed to determine foreground window bounds");
                }
                Rectangle clipped = Rectangle.Intersect(wr, vs);
                if (clipped.Width <= 0 || clipped.Height <= 0)
                {
                    throw new InvalidShotBoundsException("invalid_window_rect", "Foreground window bounds are outside virtual screen");
                }
                b = clipped;
            }
            else if (virtualScreen)
            {
                b = vs;
            }
            else if (monitorIndex == -1)
            {
                b = Screen.PrimaryScreen.Bounds;
            }
            else
            {
                Screen[] screens = Screen.AllScreens;
                if (monitorIndex < 0 || monitorIndex >= screens.Length)
                {
                    throw new InvalidMonitorException(monitorIndex, screens.Length);
                }
                b = screens[monitorIndex].Bounds;
            }

            using (Bitmap rawBmp = new Bitmap(b.Width, b.Height, PixelFormat.Format24bppRgb))
            {
                using (Graphics g = Graphics.FromImage(rawBmp))
                {
                    g.CopyFromScreen(b.Location, Point.Empty, b.Size);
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
                        rg.InterpolationMode = InterpolationMode.HighQualityBicubic;
                        rg.CompositingQuality = CompositingQuality.HighSpeed;
                        rg.DrawImage(rawBmp, 0, 0, outW, outH);
                    }
                    outBmp = resizedBmp;
                }

                try
                {
                    using (MemoryStream ms = new MemoryStream())
                    {
                        bool usePng = string.Equals(format, "png", StringComparison.OrdinalIgnoreCase);
                        if (usePng)
                        {
                            outBmp.Save(ms, ImageFormat.Png);
                        }
                        else
                        {
                            using (EncoderParameters ep = new EncoderParameters(1))
                            using (EncoderParameter qp = new EncoderParameter(System.Drawing.Imaging.Encoder.Quality, quality))
                            {
                                ep.Param[0] = qp;
                                outBmp.Save(ms, JpegCodec, ep);
                            }
                        }
                        byte[] bytes = ms.ToArray();
                        return new Dictionary<string, object>
                        {
                            {"format", usePng ? "png" : "jpeg"}, {"bytes", bytes.Length},
                            {"x", b.X}, {"y", b.Y},
                            {"width", outW}, {"height", outH},
                            {"orig_width", b.Width}, {"orig_height", b.Height},
                            {"scale_x", Math.Round(b.Width / (double)outW, 4)},
                            {"scale_y", Math.Round(b.Height / (double)outH, 4)},
                            {"data_b64", Convert.ToBase64String(bytes)}
                        };
                    }
                }
                finally
                {
                    if (resizedBmp != null) resizedBmp.Dispose();
                }
            }
        }

        private static string RunClipboardSta(bool isSet, string textToSet)
        {
            string result = "";
            Exception err = null;
            Thread t = new Thread(() =>
            {
                try
                {
                    if (isSet)
                    {
                        if (string.IsNullOrEmpty(textToSet))
                            Clipboard.Clear();
                        else
                            Clipboard.SetText(textToSet, TextDataFormat.UnicodeText);
                        result = "ok";
                    }
                    else
                    {
                        result = Clipboard.ContainsText() ? Clipboard.GetText(TextDataFormat.UnicodeText) : "";
                    }
                }
                catch (Exception ex) { err = ex; }
            });
            t.IsBackground = true;
            t.SetApartmentState(ApartmentState.STA);
            t.Start();
            if (!t.Join(3000)) throw new TimeoutException("Clipboard STA operation timed out");
            if (err != null) throw err;
            return result;
        }

        private static void RunClipboardSaveAndSet(string textToSet, out bool hadPrevText, out string prevText)
        {
            bool savedHas = false;
            string savedVal = "";
            Exception err = null;
            Thread t = new Thread(() =>
            {
                try
                {
                    if (Clipboard.ContainsText())
                    {
                        savedHas = true;
                        savedVal = Clipboard.GetText(TextDataFormat.UnicodeText);
                    }
                    if (string.IsNullOrEmpty(textToSet))
                        Clipboard.Clear();
                    else
                        Clipboard.SetText(textToSet, TextDataFormat.UnicodeText);
                }
                catch (Exception ex) { err = ex; }
            });
            t.IsBackground = true;
            t.SetApartmentState(ApartmentState.STA);
            t.Start();
            if (!t.Join(3000)) throw new TimeoutException("Clipboard STA operation timed out");
            if (err != null) throw err;
            hadPrevText = savedHas;
            prevText = savedVal;
        }

        private static List<Dictionary<string, object>> GetUiaElements(int maxItems, int maxDepth, int timeoutMs, out bool truncated, out bool timedOut)
        {
            truncated = false;
            timedOut = false;
            maxItems = Math.Max(1, Math.Min(300, maxItems));
            maxDepth = Math.Max(1, Math.Min(16, maxDepth));
            timeoutMs = Math.Max(200, Math.Min(10000, timeoutMs));
            var results = new List<Dictionary<string, object>>();
            IntPtr hwnd = Win32.GetForegroundWindow();
            if (hwnd == IntPtr.Zero) return results;

            Stopwatch uiaSw = Stopwatch.StartNew();
            AutomationElement root = AutomationElement.FromHandle(hwnd);
            if (root == null) return results;

            TreeWalker walker = TreeWalker.ControlViewWalker;
            var queue = new Queue<Tuple<AutomationElement, int>>();
            queue.Enqueue(Tuple.Create(root, 0));
            int visited = 0;

            while (queue.Count > 0 && results.Count < maxItems && visited < 800)
            {
                if (uiaSw.ElapsedMilliseconds >= timeoutMs)
                {
                    timedOut = true;
                    truncated = true;
                    break;
                }
                var item = queue.Dequeue();
                AutomationElement el = item.Item1;
                int depth = item.Item2;
                visited++;
                try
                {
                    var cur = el.Current;
                    string ct = cur.ControlType.ProgrammaticName;
                    string name = (cur.Name ?? "").Trim();
                    string aid = (cur.AutomationId ?? "").Trim();
                    System.Windows.Rect rect = cur.BoundingRectangle;

                    bool validRect = !cur.IsOffscreen && !rect.IsEmpty &&
                        !double.IsNaN(rect.X) && !double.IsInfinity(rect.X) &&
                        !double.IsNaN(rect.Y) && !double.IsInfinity(rect.Y) &&
                        !double.IsNaN(rect.Width) && !double.IsInfinity(rect.Width) &&
                        !double.IsNaN(rect.Height) && !double.IsInfinity(rect.Height) &&
                        rect.Width >= 4 && rect.Height >= 4;

                    if (validRect)
                    {
                        if (InteractiveTypes.Contains(ct) && (name.Length > 0 || aid.Length > 0 || ct == "ControlType.Edit"))
                        {
                            if (name.Length > 120)
                            {
                                name = name.Substring(0, 120);
                                truncated = true;
                            }
                            int cx = (int)Math.Round(rect.X + rect.Width / 2.0);
                            int cy = (int)Math.Round(rect.Y + rect.Height / 2.0);
                            results.Add(new Dictionary<string, object>
                            {
                                {"role", ct.Replace("ControlType.", "")},
                                {"name", name}, {"id", aid},
                                {"rect", new int[] { (int)rect.X, (int)rect.Y, (int)rect.Width, (int)rect.Height }},
                                {"center", new int[] { cx, cy }}
                            });
                        }
                    }
                }
                catch (ElementNotAvailableException) { }
                catch (COMException) { }
                catch (InvalidOperationException) { }

                if (uiaSw.ElapsedMilliseconds >= timeoutMs)
                {
                    timedOut = true;
                    truncated = true;
                    break;
                }

                if (depth < maxDepth)
                {
                    try
                    {
                        AutomationElement child = walker.GetFirstChild(el);
                        int cCount = 0;
                        while (child != null && cCount < 80)
                        {
                            if (uiaSw.ElapsedMilliseconds >= timeoutMs)
                            {
                                timedOut = true;
                                truncated = true;
                                break;
                            }
                            queue.Enqueue(Tuple.Create(child, depth + 1));
                            child = walker.GetNextSibling(child);
                            cCount++;
                        }
                        if (child != null) truncated = true;
                    }
                    catch (ElementNotAvailableException) { }
                    catch (COMException) { }
                    catch (InvalidOperationException) { }
                }
            }
            if (queue.Count > 0) truncated = true;
            return results;
        }

        private static Dictionary<string, object> SelectBestUiaMatch(List<Dictionary<string, object>> elems, string query, string roleFilter)
        {
            Dictionary<string, object> best = null;
            int bestScore = int.MaxValue;
            bool hasRoleFilter = !string.IsNullOrEmpty(roleFilter);

            foreach (Dictionary<string, object> el in elems)
            {
                string elRole = GetStr(el, "role", "");
                if (hasRoleFilter && !string.Equals(elRole, roleFilter, StringComparison.OrdinalIgnoreCase))
                    continue;

                string elName = GetStr(el, "name", "");
                string elId = GetStr(el, "id", "");

                bool exact = string.Equals(elName, query, StringComparison.OrdinalIgnoreCase) ||
                             string.Equals(elId, query, StringComparison.OrdinalIgnoreCase);
                bool sub = exact ||
                           elName.IndexOf(query, StringComparison.OrdinalIgnoreCase) >= 0 ||
                           elId.IndexOf(query, StringComparison.OrdinalIgnoreCase) >= 0;
                if (!sub) continue;

                bool isText = string.Equals(elRole, "Text", StringComparison.OrdinalIgnoreCase);
                int score;
                if (exact && !isText) score = 1;
                else if (exact && isText) score = 2;
                else if (!exact && !isText) score = 3;
                else score = 4;

                if (score < bestScore)
                {
                    bestScore = score;
                    best = el;
                    if (bestScore == 1) break;
                }
            }
            return best;
        }

        private static int ClampWait(Dictionary<string, object> req, string key, int defVal)
        {
            return Math.Max(0, Math.Min(15000, GetInt(req, key, defVal)));
        }

        private static bool RequiresInputLock(string action)
        {
            return action == "click" || action == "click_uia" || action == "drag" ||
                   action == "scroll" || action == "type" || action == "key" ||
                   action == "focus" || action == "batch" || action == "clipboard";
        }

        private static Dictionary<string, object> Dispatch(Dictionary<string, object> req, int batchDepth)
        {
            string action = GetStr(req, "action", "");
            if (RequiresInputLock(action))
            {
                lock (_inputLock)
                {
                    return DispatchCore(req, batchDepth, action);
                }
            }
            return DispatchCore(req, batchDepth, action);
        }

        private static Dictionary<string, object> DispatchCore(Dictionary<string, object> req, int batchDepth, string action)
        {
            Stopwatch sw = Stopwatch.StartNew();
            bool locked = IsLocked();
            int sessionId;
            bool isActiveConsole;
            GetSessionState(out sessionId, out isActiveConsole);

            var resp = new Dictionary<string, object>
            {
                {"ok", true}, {"action", action}, {"locked", locked}
            };

            if (action == "ping")
            {
                using (Process me = Process.GetCurrentProcess())
                {
                    resp["version"] = VERSION;
                    resp["port"] = _port;
                    resp["pid"] = me.Id;
                    resp["ram_mb"] = Math.Round(me.WorkingSet64 / (1024.0 * 1024.0), 1);
                }
                resp["session_id"] = sessionId;
                resp["is_active_console"] = isActiveConsole;
                resp["layout_hash"] = ComputeLayoutHash();
                resp["exec_ms"] = sw.ElapsedMilliseconds;
                return resp;
            }
            if (action == "shutdown")
            {
                _running = false;
                resp["exec_ms"] = sw.ElapsedMilliseconds;
                return resp;
            }

            bool requiresUnlocked = action == "click" || action == "click_uia" || action == "drag" ||
                                    action == "scroll" || action == "type" || action == "key" ||
                                    action == "focus" || action == "batch" || action == "clipboard" ||
                                    action == "shot" || action == "uia";
            if (locked && requiresUnlocked)
            {
                resp["ok"] = false;
                resp["error"] = "Screen is locked (LogonUI active)";
                resp["session_id"] = sessionId;
                resp["is_active_console"] = isActiveConsole;
                resp["exec_ms"] = sw.ElapsedMilliseconds;
                return resp;
            }

            bool isMutating = action == "click" || action == "click_uia" || action == "drag" ||
                              action == "scroll" || action == "type" || action == "key" ||
                              action == "focus" || action == "batch";
            string expectedLayout = GetStr(req, "expected_layout_hash", "").Trim();
            bool requireActiveConsole = GetBool(req, "require_active_console");
            if (isMutating)
            {
                if (requireActiveConsole && !isActiveConsole)
                {
                    resp["ok"] = false;
                    resp["error_code"] = "inactive_session";
                    resp["error"] = "Agent session is not the active console";
                    resp["session_id"] = sessionId;
                    resp["is_active_console"] = false;
                    resp["exec_ms"] = sw.ElapsedMilliseconds;
                    return resp;
                }
                if (!string.IsNullOrEmpty(expectedLayout))
                {
                    string currentLayout = ComputeLayoutHash();
                    if (!string.Equals(expectedLayout, currentLayout, StringComparison.OrdinalIgnoreCase))
                    {
                        resp["ok"] = false;
                        resp["error_code"] = "stale_layout";
                        resp["error"] = "Desktop layout changed since screenshot";
                        resp["expected_layout_hash"] = expectedLayout;
                        resp["layout_hash"] = currentLayout;
                        resp["session_id"] = sessionId;
                        resp["is_active_console"] = isActiveConsole;
                        resp["exec_ms"] = sw.ElapsedMilliseconds;
                        return resp;
                    }
                }
            }

            try
            {
                switch (action)
                {
                    case "status":
                        resp["version"] = VERSION;
                        resp["session_id"] = sessionId;
                        resp["is_active_console"] = isActiveConsole;
                        resp["layout_hash"] = ComputeLayoutHash();
                        Dictionary<string, object> statusScreen = GetScreenInfo();
                        resp["screen"] = statusScreen;
                        resp["active_window_on_current_desktop"] = statusScreen["active_window_on_current_desktop"];
                        resp["monitors"] = GetMonitors();
                        var wins = new List<Dictionary<string, object>>();
                        Process[] allProcs = Process.GetProcesses();
                        try
                        {
                            foreach (Process p in allProcs)
                            {
                                try
                                {
                                    if (p.MainWindowHandle != IntPtr.Zero && !string.IsNullOrEmpty(p.MainWindowTitle))
                                    {
                                        var wEntry = new Dictionary<string, object>
                                        {
                                            {"process", p.ProcessName}, {"pid", p.Id}, {"title", p.MainWindowTitle},
                                            {"maximized", Win32.IsZoomed(p.MainWindowHandle)},
                                            {"minimized", Win32.IsIconic(p.MainWindowHandle)}
                                        };
                                        Rectangle wRect;
                                        if (Win32.TryGetWindowRect(p.MainWindowHandle, out wRect))
                                        {
                                            wEntry["rect"] = new int[] { wRect.X, wRect.Y, wRect.Width, wRect.Height };
                                        }
                                        wins.Add(wEntry);
                                        if (wins.Count >= 30) break;
                                    }
                                }
                                catch { }
                            }
                        }
                        finally { foreach (Process p in allProcs) { try { p.Dispose(); } catch { } } }
                        resp["windows"] = wins;
                        break;

                    case "shot":
                        Rectangle? shotRegion;
                        string regionErr;
                        if (!TryParseRectArray(req, "region", out shotRegion, out regionErr))
                        {
                            resp["ok"] = false;
                            resp["error_code"] = "invalid_region";
                            resp["error"] = regionErr;
                            break;
                        }
                        resp["image"] = CaptureScreenBase64(
                            GetStr(req, "format", "jpeg"), GetInt(req, "quality", 82),
                            GetInt(req, "monitor", -1), GetBool(req, "virtual_screen"),
                            GetInt(req, "max_width", 0), GetBool(req, "active_window"), shotRegion);
                        resp["screen"] = GetScreenInfo();
                        resp["session_id"] = sessionId;
                        resp["is_active_console"] = isActiveConsole;
                        resp["layout_hash"] = ComputeLayoutHash();
                        break;

                    case "uia":
                        bool uiaTruncated;
                        bool uiaTimedOut;
                        resp["elements"] = GetUiaElements(
                            GetInt(req, "max", 60),
                            GetInt(req, "depth", 8),
                            GetInt(req, "timeout_ms", 2500),
                            out uiaTruncated,
                            out uiaTimedOut);
                        resp["truncated"] = uiaTruncated;
                        resp["timed_out"] = uiaTimedOut;
                        resp["screen"] = GetScreenInfo();
                        break;

                    case "focus":
                        string q = GetStr(req, "query", "").Trim();
                        if (string.IsNullOrEmpty(q))
                        {
                            resp["ok"] = false;
                            resp["error"] = "Focus query must not be empty";
                            break;
                        }
                        string fState = GetStr(req, "state", "focus").Trim().ToLowerInvariant();
                        if (string.IsNullOrEmpty(fState)) fState = "focus";
                        if (fState != "focus" && fState != "maximize" && fState != "minimize" && fState != "restore" && fState != "close")
                        {
                            resp["ok"] = false;
                            resp["error"] = "Invalid focus state: " + fState;
                            break;
                        }
                        Rectangle? fRect;
                        string fRectErr;
                        if (!TryParseRectArray(req, "rect", out fRect, out fRectErr))
                        {
                            resp["ok"] = false;
                            resp["error"] = fRectErr;
                            break;
                        }
                        List<WindowInfo> matchedWins = Win32.FindMatchingWindows(q);
                        if (matchedWins.Count == 0)
                        {
                            resp["ok"] = false;
                            resp["error"] = "Window not found: " + q;
                            break;
                        }
                        WindowInfo targetWin = matchedWins[0];
                        foreach (WindowInfo cand in matchedWins)
                        {
                            if (Win32.IsWindowOnCurrentDesktop(cand.Hwnd))
                            {
                                targetWin = cand;
                                break;
                            }
                        }
                        if (fState == "close")
                        {
                            bool posted = Win32.PostMessage(targetWin.Hwnd, Win32.WM_CLOSE, IntPtr.Zero, IntPtr.Zero);
                            if (!posted)
                            {
                                resp["ok"] = false;
                                resp["error_code"] = "input_blocked";
                                resp["error"] = "Failed to post WM_CLOSE (possible UIPI/UAC)";
                                break;
                            }
                            Thread.Sleep(150);
                            resp["state"] = fState;
                            resp["focused"] = new Dictionary<string, object>
                            {
                                {"process", targetWin.ProcessName}, {"pid", (int)targetWin.Pid},
                                {"title", targetWin.Title}
                            };
                            resp["matched_count"] = matchedWins.Count;
                            resp["screen"] = GetScreenInfo();
                            break;
                        }
                        if (fState == "minimize")
                        {
                            Win32.ShowWindow(targetWin.Hwnd, Win32.SW_MINIMIZE);
                            Thread.Sleep(150);
                            resp["state"] = fState;
                            resp["focused"] = new Dictionary<string, object>
                            {
                                {"process", targetWin.ProcessName}, {"pid", (int)targetWin.Pid},
                                {"title", targetWin.Title},
                                {"maximized", Win32.IsZoomed(targetWin.Hwnd)},
                                {"minimized", Win32.IsIconic(targetWin.Hwnd)}
                            };
                            resp["focused_verified"] = false;
                            resp["matched_count"] = matchedWins.Count;
                            resp["screen"] = GetScreenInfo();
                            break;
                        }
                        if (fState == "restore" || fRect.HasValue)
                        {
                            if (Win32.IsZoomed(targetWin.Hwnd) || Win32.IsIconic(targetWin.Hwnd))
                            {
                                Win32.ShowWindow(targetWin.Hwnd, Win32.SW_RESTORE);
                            }
                        }
                        Win32.FocusWindowPreserveState(targetWin.Hwnd);
                        if (fRect.HasValue)
                        {
                            Win32.SetWindowPos(
                                targetWin.Hwnd,
                                IntPtr.Zero,
                                fRect.Value.X,
                                fRect.Value.Y,
                                fRect.Value.Width,
                                fRect.Value.Height,
                                Win32.SWP_NOZORDER);
                        }
                        if (fState == "maximize")
                        {
                            Win32.ShowWindow(targetWin.Hwnd, Win32.SW_MAXIMIZE);
                        }
                        Thread.Sleep(200);
                        bool focusedVerified = (Win32.GetForegroundWindow() == targetWin.Hwnd);
                        var focusedObj = new Dictionary<string, object>
                        {
                            {"process", targetWin.ProcessName}, {"pid", (int)targetWin.Pid},
                            {"title", targetWin.Title},
                            {"maximized", Win32.IsZoomed(targetWin.Hwnd)},
                            {"minimized", Win32.IsIconic(targetWin.Hwnd)}
                        };
                        Rectangle afterRect;
                        if (Win32.TryGetWindowRect(targetWin.Hwnd, out afterRect))
                        {
                            focusedObj["rect"] = new int[] { afterRect.X, afterRect.Y, afterRect.Width, afterRect.Height };
                        }
                        resp["state"] = fState;
                        resp["focused"] = focusedObj;
                        resp["focused_verified"] = focusedVerified;
                        resp["matched_count"] = matchedWins.Count;
                        resp["screen"] = GetScreenInfo();
                        break;

                    case "click":
                        Win32.MouseClick(GetInt(req, "x", 0), GetInt(req, "y", 0), GetBool(req, "right"), GetBool(req, "double"));
                        Thread.Sleep(ClampWait(req, "wait_ms", 350));
                        AttachPostAction(req, resp);
                        break;

                    case "click_uia":
                        string uq = GetStr(req, "query", "").Trim();
                        if (string.IsNullOrEmpty(uq))
                        {
                            resp["ok"] = false;
                            resp["error"] = "click_uia query must not be empty";
                            break;
                        }
                        string roleFilter = GetStr(req, "role", "").Trim();
                        bool clickUiaTruncated;
                        bool clickUiaTimedOut;
                        List<Dictionary<string, object>> uiaElems = GetUiaElements(
                            GetInt(req, "max", 80),
                            GetInt(req, "depth", 8),
                            GetInt(req, "timeout_ms", 2500),
                            out clickUiaTruncated,
                            out clickUiaTimedOut);
                        Dictionary<string, object> matchedEl = SelectBestUiaMatch(uiaElems, uq, roleFilter);
                        if (matchedEl == null)
                        {
                            resp["ok"] = false;
                            resp["error"] = "UIA element not found: " + uq;
                            resp["scanned"] = uiaElems.Count;
                            resp["truncated"] = clickUiaTruncated;
                            resp["timed_out"] = clickUiaTimedOut;
                            break;
                        }
                        int[] center = matchedEl["center"] as int[];
                        if (center == null || center.Length < 2)
                        {
                            resp["ok"] = false;
                            resp["error"] = "UIA element missing center coordinates: " + uq;
                            break;
                        }
                        Win32.MouseClick(center[0], center[1], GetBool(req, "right"), GetBool(req, "double"));
                        Thread.Sleep(ClampWait(req, "wait_ms", 350));
                        resp["matched"] = matchedEl;
                        if (clickUiaTimedOut) resp["timed_out"] = true;
                        AttachPostAction(req, resp);
                        break;

                    case "drag":
                        Win32.MouseDrag(
                            GetInt(req, "x1", 0), GetInt(req, "y1", 0), GetInt(req, "x2", 0), GetInt(req, "y2", 0),
                            GetInt(req, "steps", 12), GetInt(req, "step_ms", 15), GetBool(req, "right"));
                        Thread.Sleep(ClampWait(req, "wait_ms", 250));
                        AttachPostAction(req, resp);
                        break;

                    case "scroll":
                        Win32.MouseScroll(GetInt(req, "x", 0), GetInt(req, "y", 0), GetInt(req, "delta", -600));
                        Thread.Sleep(ClampWait(req, "wait_ms", 300));
                        AttachPostAction(req, resp);
                        break;

                    case "type":
                        string typeText = GetStr(req, "text", "");
                        if (GetBool(req, "clear"))
                        {
                            Win32.SendVkCombo(new ushort[] { 0x11, 0x41 });
                            Thread.Sleep(40);
                            Win32.SendVkCombo(new ushort[] { 0x08 });
                            Thread.Sleep(40);
                        }
                        if (GetBool(req, "paste") && !string.IsNullOrEmpty(typeText))
                        {
                            bool hadPrevClip = false;
                            string prevClip = "";
                            RunClipboardSaveAndSet(typeText, out hadPrevClip, out prevClip);
                            try
                            {
                                Win32.SendVkCombo(new ushort[] { 0x11, 0x56 });
                                Thread.Sleep(80);
                            }
                            finally
                            {
                                try
                                {
                                    RunClipboardSta(true, hadPrevClip ? prevClip : "");
                                }
                                catch (Exception) { }
                            }
                        }
                        else
                        {
                            Win32.SendUnicodeText(typeText);
                        }
                        if (GetBool(req, "press_enter"))
                        {
                            Thread.Sleep(40);
                            Win32.SendVkCombo(new ushort[] { 0x0D });
                        }
                        Thread.Sleep(ClampWait(req, "wait_ms", 150));
                        AttachPostAction(req, resp);
                        break;

                    case "key":
                        SendComboString(GetStr(req, "combo", ""));
                        Thread.Sleep(ClampWait(req, "wait_ms", 200));
                        AttachPostAction(req, resp);
                        break;

                    case "clipboard":
                        string mode = GetStr(req, "mode", "get");
                        if (string.Equals(mode, "set", StringComparison.OrdinalIgnoreCase))
                        {
                            RunClipboardSta(true, GetStr(req, "text", ""));
                            resp["mode"] = "set";
                        }
                        else
                        {
                            resp["mode"] = "get";
                            resp["text"] = RunClipboardSta(false, null);
                        }
                        break;

                    case "sleep":
                        Thread.Sleep(ClampWait(req, "ms", 300));
                        break;

                    case "batch":
                        if (batchDepth >= 2)
                        {
                            resp["ok"] = false;
                            resp["error"] = "Batch recursion depth limit exceeded";
                            break;
                        }
                        var stepsObj = req.ContainsKey("steps") ? req["steps"] as System.Collections.ArrayList : null;
                        if (stepsObj == null)
                        {
                            resp["ok"] = false;
                            resp["error"] = "Batch requires a 'steps' array";
                            break;
                        }
                        if (stepsObj.Count > MAX_BATCH_STEPS)
                        {
                            resp["ok"] = false;
                            resp["error"] = "Batch exceeds max steps (" + MAX_BATCH_STEPS + ")";
                            break;
                        }
                        int completedSteps = 0;
                        bool lastStepHadShot = false;
                        for (int stepIdx = 0; stepIdx < stepsObj.Count; stepIdx++)
                        {
                            if (!_running) break;
                            var stepReq = stepsObj[stepIdx] as Dictionary<string, object>;
                            if (stepReq == null)
                            {
                                resp["ok"] = false;
                                resp["error"] = "Batch step must be a JSON object";
                                resp["failed_step_index"] = stepIdx;
                                resp["completed_steps"] = completedSteps;
                                break;
                            }

                            var effectiveStep = new Dictionary<string, object>(stepReq);
                            if (requireActiveConsole)
                                effectiveStep["require_active_console"] = true;

                            if (!string.IsNullOrEmpty(expectedLayout))
                            {
                                string childExpected = GetStr(effectiveStep, "expected_layout_hash", "").Trim();
                                if (string.IsNullOrEmpty(childExpected))
                                {
                                    effectiveStep["expected_layout_hash"] = expectedLayout;
                                }
                                else if (!string.Equals(childExpected, expectedLayout, StringComparison.OrdinalIgnoreCase))
                                {
                                    string curLayout = ComputeLayoutHash();
                                    if (!string.Equals(expectedLayout, curLayout, StringComparison.OrdinalIgnoreCase))
                                    {
                                        resp["ok"] = false;
                                        resp["error_code"] = "stale_layout";
                                        resp["error"] = "Desktop layout changed since screenshot";
                                        resp["expected_layout_hash"] = expectedLayout;
                                        resp["layout_hash"] = curLayout;
                                        resp["failed_step_index"] = stepIdx;
                                        resp["completed_steps"] = completedSteps;
                                        break;
                                    }
                                }
                            }

                            var r = Dispatch(effectiveStep, batchDepth + 1);
                            if (!(bool)r["ok"])
                            {
                                resp["ok"] = false;
                                resp["error"] = r.ContainsKey("error") ? r["error"] : "Batch step failed";
                                resp["failed_step_index"] = stepIdx;
                                resp["completed_steps"] = completedSteps;
                                if (r.ContainsKey("error_code")) resp["error_code"] = r["error_code"];
                                if (r.ContainsKey("expected_layout_hash")) resp["expected_layout_hash"] = r["expected_layout_hash"];
                                if (r.ContainsKey("layout_hash")) resp["layout_hash"] = r["layout_hash"];
                                if (r.ContainsKey("inputs_sent")) resp["inputs_sent"] = r["inputs_sent"];
                                if (r.ContainsKey("inputs_expected")) resp["inputs_expected"] = r["inputs_expected"];
                                if (r.ContainsKey("monitor")) resp["monitor"] = r["monitor"];
                                if (r.ContainsKey("monitor_count")) resp["monitor_count"] = r["monitor_count"];
                                break;
                            }

                            completedSteps++;
                            lastStepHadShot = r.ContainsKey("image");
                            if (lastStepHadShot) resp["image"] = r["image"];
                            if (r.ContainsKey("elements"))
                            {
                                resp["elements"] = r["elements"];
                                if (r.ContainsKey("truncated")) resp["truncated"] = r["truncated"];
                            }
                            if (r.ContainsKey("text") && GetStr(effectiveStep, "action", "") == "clipboard")
                                resp["clipboard_text"] = r["text"];
                        }
                        resp["steps_done"] = completedSteps;
                        resp["completed_steps"] = completedSteps;
                        if ((bool)resp["ok"] && GetBool(req, "want_shot") && !lastStepHadShot)
                        {
                            AttachPostAction(req, resp);
                        }
                        else
                        {
                            resp["screen"] = GetScreenInfo();
                            int postSessionId;
                            bool postActiveConsole;
                            GetSessionState(out postSessionId, out postActiveConsole);
                            resp["session_id"] = postSessionId;
                            resp["is_active_console"] = postActiveConsole;
                            if (!resp.ContainsKey("layout_hash")) resp["layout_hash"] = ComputeLayoutHash();
                        }
                        break;

                    default:
                        resp["ok"] = false;
                        resp["error"] = "Unknown action: " + action;
                        break;
                }
            }
            catch (InputBlockedException ibex)
            {
                resp["ok"] = false;
                resp["error_code"] = "input_blocked";
                resp["error"] = ibex.Message;
                resp["inputs_sent"] = (int)ibex.InputsSent;
                resp["inputs_expected"] = (int)ibex.InputsExpected;
                resp["session_id"] = sessionId;
                resp["is_active_console"] = isActiveConsole;
            }
            catch (InvalidMonitorException imex)
            {
                resp["ok"] = false;
                resp["error_code"] = "invalid_monitor";
                resp["error"] = imex.Message;
                resp["monitor"] = imex.MonitorIndex;
                resp["monitor_count"] = imex.MonitorCount;
                resp["session_id"] = sessionId;
                resp["is_active_console"] = isActiveConsole;
            }
            catch (InvalidShotBoundsException sbex)
            {
                resp["ok"] = false;
                resp["error_code"] = sbex.ErrorCode;
                resp["error"] = sbex.Message;
                resp["session_id"] = sessionId;
                resp["is_active_console"] = isActiveConsole;
            }

            resp["exec_ms"] = sw.ElapsedMilliseconds;
            return resp;
        }

        private static List<string> ParseComboTokens(string combo)
        {
            var tokens = new List<string>();
            if (string.IsNullOrWhiteSpace(combo)) return tokens;
            string trimmed = combo.Trim();
            if (trimmed == "+")
            {
                tokens.Add("+");
                return tokens;
            }

            int i = 0;
            int len = trimmed.Length;
            while (i < len)
            {
                while (i < len && char.IsWhiteSpace(trimmed[i])) i++;
                if (i >= len) break;

                if (trimmed[i] == '+')
                {
                    tokens.Add("+");
                    i++;
                    while (i < len && char.IsWhiteSpace(trimmed[i])) i++;
                    if (i < len && trimmed[i] == '+') i++;
                    continue;
                }

                int nextPlus = trimmed.IndexOf('+', i);
                if (nextPlus < 0)
                {
                    string tail = trimmed.Substring(i).Trim();
                    if (tail.Length > 0) tokens.Add(tail);
                    break;
                }

                string part = trimmed.Substring(i, nextPlus - i).Trim();
                if (part.Length > 0) tokens.Add(part);
                i = nextPlus + 1;
            }
            return tokens;
        }

        private static void SendComboString(string combo)
        {
            List<string> parts = ParseComboTokens(combo);
            var vks = new List<ushort>();
            foreach (string pt in parts)
            {
                if (pt.Length == 0) continue;
                ushort vk;
                if (VkMap.TryGetValue(pt, out vk))
                    vks.Add(vk);
                else if (pt.Length == 1 && ((pt[0] >= 'a' && pt[0] <= 'z') || (pt[0] >= 'A' && pt[0] <= 'Z') || (pt[0] >= '0' && pt[0] <= '9')))
                    vks.Add((ushort)char.ToUpperInvariant(pt[0]));
                else
                    throw new ArgumentException("Unknown key: " + pt);
            }
            if (vks.Count > 0) Win32.SendVkCombo(vks.ToArray());
        }

        private static void AttachPostAction(Dictionary<string, object> req, Dictionary<string, object> resp)
        {
            if (GetBool(req, "want_shot"))
                resp["image"] = CaptureScreenBase64(
                    GetStr(req, "format", "jpeg"), GetInt(req, "quality", 82),
                    GetInt(req, "monitor", -1), GetBool(req, "virtual_screen"),
                    GetInt(req, "max_width", 0), GetBool(req, "active_window"), null);
            resp["screen"] = GetScreenInfo();
            int sessionId;
            bool isActiveConsole;
            GetSessionState(out sessionId, out isActiveConsole);
            resp["session_id"] = sessionId;
            resp["is_active_console"] = isActiveConsole;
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
                try { return Convert.ToInt32(v, CultureInfo.InvariantCulture); }
                catch (FormatException) { }
                catch (InvalidCastException) { }
                catch (OverflowException) { }
            }
            return def;
        }

        private static bool GetBool(Dictionary<string, object> d, string k)
        {
            object v;
            if (d != null && d.TryGetValue(k, out v) && v != null)
            {
                try { return Convert.ToBoolean(v, CultureInfo.InvariantCulture); }
                catch (FormatException) { }
                catch (InvalidCastException) { }
            }
            return false;
        }
    }
}
