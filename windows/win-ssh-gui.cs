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
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;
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

    // Verified COM vtable slots against C:\Windows\System32\UIAutomationCore.dll type library
    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("352ffba8-0973-437c-a61f-f64cafd81df9")]
    internal interface IUIAutomationCondition { }

    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("14314595-b4bc-4055-95f2-58f2e42c9855")]
    internal interface IUIAutomationElementArray
    {
        [PreserveSig] int get_Length(out int n);
        [PreserveSig] int GetElement(int i, out IUIAutomationElement el);
    }

    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("b32a92b5-bc25-4078-9c08-d7ee95c48e03")]
    internal interface IUIAutomationCacheRequest
    {
        [PreserveSig] int AddProperty(int id);
        void _C1(); void _C2(); void _C3();
        [PreserveSig] int put_TreeScope(int s);
        void _C5();
        [PreserveSig] int put_TreeFilter(IUIAutomationCondition f);
        void _C7();
        [PreserveSig] int put_AutomationElementMode(int m);
    }

    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("d22108aa-8ac5-49a5-837b-37bbb3d7591e")]
    internal interface IUIAutomationElement
    {
        void _S03(); void _S04(); void _S05(); void _S06(); void _S07(); void _S08();
        [PreserveSig] int BuildUpdatedCache(IUIAutomationCacheRequest cr, out IUIAutomationElement r);
        void _S10(); void _S11(); void _S12();
        [PreserveSig] int GetCachedPropertyValueEx(int id, int ign, [MarshalAs(UnmanagedType.Struct)] out object v);
        void _S14(); void _S15(); void _S16(); void _S17(); void _S18();
        [PreserveSig] int GetCachedChildren(out IUIAutomationElementArray r);
    }

    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("34723aff-0c9d-49d0-9896-7ab52df8cd8a")]
    internal interface IUIAutomation2
    {
        void _S03(); void _S04(); void _S05(); void _S06(); void _S07(); void _S08(); void _S09();
        [PreserveSig] int ElementFromHandleBuildCache(IntPtr h, IUIAutomationCacheRequest cr, out IUIAutomationElement el);
        void _S11(); void _S12(); void _S13(); void _S14(); void _S15(); void _S16(); void _S17();
        [PreserveSig] int get_ControlViewCondition(out IUIAutomationCondition c);
        void _S19();
        [PreserveSig] int CreateCacheRequest(out IUIAutomationCacheRequest cr);
        void _S21(); void _S22(); void _S23(); void _S24(); void _S25(); void _S26(); void _S27(); void _S28();
        void _S29(); void _S30(); void _S31(); void _S32(); void _S33(); void _S34(); void _S35(); void _S36();
        void _S37(); void _S38(); void _S39(); void _S40(); void _S41(); void _S42(); void _S43(); void _S44();
        void _S45(); void _S46(); void _S47(); void _S48(); void _S49(); void _S50(); void _S51(); void _S52();
        [PreserveSig] int CheckNotSupported([MarshalAs(UnmanagedType.Struct)] object v, out int r);
        void _S54(); void _S55(); void _S56(); void _S57(); void _S58(); void _S59(); void _S60();
        [PreserveSig] int put_ConnectionTimeout(uint t);
        void _S62();
        [PreserveSig] int put_TransactionTimeout(uint t);
    }

    internal sealed class DibSurface : IDisposable
    {
        public IntPtr Hdc;
        public IntPtr HBitmap;
        public IntPtr OldBitmap;
        public IntPtr Bits;
        public int Width;
        public int Height;
        public int Stride;
        public byte[] HashBuf;

        public void Ensure(int w, int h)
        {
            if (w <= 0 || h <= 0) throw new ArgumentException("Bad DIB");
            if (Hdc != IntPtr.Zero && HBitmap != IntPtr.Zero && Bits != IntPtr.Zero && Width == w && Height == h)
                return;
            Dispose();

            IntPtr memDc = Win32.CreateCompatibleDC(IntPtr.Zero);
            if (memDc == IntPtr.Zero) throw new InvalidOperationException("DIB failed");

            Win32.BITMAPINFO bmi = new Win32.BITMAPINFO();
            bmi.bmiHeader.biSize = (uint)Marshal.SizeOf(typeof(Win32.BITMAPINFOHEADER));
            bmi.bmiHeader.biWidth = w;
            bmi.bmiHeader.biHeight = -h; // top-down 32bpp BGRA
            bmi.bmiHeader.biPlanes = 1;
            bmi.bmiHeader.biBitCount = 32;
            bmi.bmiHeader.biCompression = 0u; // BI_RGB

            IntPtr bits;
            IntPtr hBmp = Win32.CreateDIBSection(memDc, ref bmi, 0u, out bits, IntPtr.Zero, 0u);
            IntPtr old = (hBmp != IntPtr.Zero && bits != IntPtr.Zero) ? Win32.SelectObject(memDc, hBmp) : IntPtr.Zero;
            if (old == IntPtr.Zero)
            {
                if (hBmp != IntPtr.Zero) Win32.DeleteObject(hBmp);
                Win32.DeleteDC(memDc);
                throw new InvalidOperationException("DIB failed");
            }

            Hdc = memDc;
            HBitmap = hBmp;
            OldBitmap = old;
            Bits = bits;
            Width = w;
            Height = h;
            Stride = w * 4;
            int totalBytes = Stride * h;
            if (HashBuf == null || HashBuf.Length < totalBytes || (HashBuf.Length > totalBytes * 4 && HashBuf.Length > 8 * 1024 * 1024))
                HashBuf = new byte[totalBytes];
        }

        public void Dispose()
        {
            if (Hdc != IntPtr.Zero)
            {
                if (OldBitmap != IntPtr.Zero) Win32.SelectObject(Hdc, OldBitmap);
                if (HBitmap != IntPtr.Zero) Win32.DeleteObject(HBitmap);
                Win32.DeleteDC(Hdc);
            }
            else if (HBitmap != IntPtr.Zero)
            {
                Win32.DeleteObject(HBitmap);
            }
            Hdc = IntPtr.Zero;
            HBitmap = IntPtr.Zero;
            OldBitmap = IntPtr.Zero;
            Bits = IntPtr.Zero;
            Width = 0;
            Height = 0;
            Stride = 0;
            HashBuf = null;
        }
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

    internal sealed class WindowSelector
    {
        public string Query;
        public string Process;
        public Regex TitleRegex;
        public string ExcludeTitle;
        public long Hwnd;

        public bool HasPositiveFilter
        {
            get { return !string.IsNullOrEmpty(Query) || !string.IsNullOrEmpty(Process) || TitleRegex != null || Hwnd != 0L; }
        }

        public WindowSelector WithQuery(string q)
        {
            return new WindowSelector { Query = q, Process = Process, TitleRegex = TitleRegex, ExcludeTitle = ExcludeTitle, Hwnd = Hwnd };
        }

        public bool Matches(IntPtr hWnd, string pname, string title)
        {
            if (Hwnd != 0L && hWnd.ToInt64() != Hwnd) return false;
            if (!string.IsNullOrEmpty(Process) &&
                !string.Equals(Program.NormalizeProcessName(pname), Program.NormalizeProcessName(Process), StringComparison.OrdinalIgnoreCase))
                return false;
            if (!string.IsNullOrEmpty(Query) &&
                pname.IndexOf(Query, StringComparison.OrdinalIgnoreCase) < 0 &&
                title.IndexOf(Query, StringComparison.OrdinalIgnoreCase) < 0)
                return false;
            if (!string.IsNullOrEmpty(ExcludeTitle) &&
                title.IndexOf(ExcludeTitle, StringComparison.OrdinalIgnoreCase) >= 0)
                return false;
            if (TitleRegex != null)
            {
                try { if (!TitleRegex.IsMatch(title)) return false; }
                catch (RegexMatchTimeoutException)
                {
                    throw new AgentException("invalid_argument", "title_regex timeout", 0, 0);
                }
            }
            return true;
        }
    }

    internal sealed class MonitorEntry
    {
        public IntPtr HMonitor;
        public Rectangle Bounds;
        public bool Primary;
        public string DeviceName;
        public uint DpiX;
        public uint DpiY;
    }

    internal sealed class ClipboardSnapshot
    {
        public bool WasEmpty;
        public bool WasPrivate;
        public string Text;
        public string Rtf;
        public string Html;
        public Bitmap ClonedImage;
        public StringCollection FileDrop;
    }

    internal sealed class ReqDedupCache
    {
        internal sealed class Entry
        {
            public string Key, JsonPayload;
            public int ByteSize;
            public long Touch;
            public DateTime ExpiresUtc;
            public bool Completed;
            public readonly ManualResetEventSlim Done = new ManualResetEventSlim(false);
        }

        private const int MAX_ENTRIES = 64;
        private const int TTL_SECONDS = 60;
        private const int MAX_CACHE_BYTES = 16 * 1024 * 1024;
        private readonly object _lock = new object();
        private readonly Dictionary<string, Entry> _map = new Dictionary<string, Entry>(StringComparer.Ordinal);
        private int _totalBytes = 0;
        private long _tick = 0;

        private void RemoveLocked(Entry e)
        {
            if (e != null && _map.Remove(e.Key))
            {
                _totalBytes -= e.ByteSize;
                if (_totalBytes < 0) _totalBytes = 0;
            }
        }

        private void EvictLocked(DateTime now)
        {
            List<Entry> expired = null;
            foreach (Entry e in _map.Values)
            {
                if (e.Completed && now >= e.ExpiresUtc)
                {
                    if (expired == null) expired = new List<Entry>();
                    expired.Add(e);
                }
            }
            if (expired != null) for (int i = 0; i < expired.Count; i++) RemoveLocked(expired[i]);

            while (_map.Count > MAX_ENTRIES || (_map.Count > 1 && _totalBytes > MAX_CACHE_BYTES))
            {
                Entry victim = null;
                foreach (Entry e in _map.Values)
                    if (e.Completed && (victim == null || e.Touch < victim.Touch)) victim = e;
                if (victim == null) break;
                RemoveLocked(victim);
            }
        }

        public bool TryBegin(string reqId, out Entry ownedEntry, out string cachedJson)
        {
            ownedEntry = null;
            cachedJson = null;
            while (true)
            {
                Entry inFlight = null;
                lock (_lock)
                {
                    DateTime now = DateTime.UtcNow;
                    EvictLocked(now);
                    Entry cur;
                    if (_map.TryGetValue(reqId, out cur))
                    {
                        cur.Touch = ++_tick;
                        if (cur.Completed) { cachedJson = cur.JsonPayload; return true; }
                        inFlight = cur;
                    }
                    else
                    {
                        Entry fresh = new Entry { Key = reqId, Touch = ++_tick, ExpiresUtc = now.AddSeconds(TTL_SECONDS) };
                        _map[reqId] = fresh;
                        EvictLocked(now);
                        ownedEntry = fresh;
                        return false;
                    }
                }
                if (inFlight != null)
                {
                    if (!inFlight.Done.Wait(30000)) throw new TimeoutException("Dedup wait timeout");
                    lock (_lock)
                    {
                        if (inFlight.Completed && inFlight.JsonPayload != null) { cachedJson = inFlight.JsonPayload; return true; }
                    }
                }
            }
        }

        public void Complete(Entry entry, string jsonPayload)
        {
            if (entry == null) return;
            lock (_lock)
            {
                entry.JsonPayload = jsonPayload;
                entry.ByteSize = jsonPayload != null ? jsonPayload.Length * 2 : 0;
                entry.Touch = ++_tick;
                entry.ExpiresUtc = DateTime.UtcNow.AddSeconds(TTL_SECONDS);
                entry.Completed = true;
                _totalBytes += entry.ByteSize;
                EvictLocked(DateTime.UtcNow);
                entry.Done.Set();
            }
        }

        public void Abort(Entry entry)
        {
            if (entry == null) return;
            lock (_lock)
            {
                Entry cur;
                if (_map.TryGetValue(entry.Key, out cur) && ReferenceEquals(cur, entry)) RemoveLocked(cur);
                entry.Done.Set();
            }
        }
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
                Stopwatch sw = !returnNullOnIdleTimeout ? Stopwatch.StartNew() : null;
                while (true)
                {
                    if (_pos < _len)
                    {
                        if (sw == null) sw = Stopwatch.StartNew();
                        int avail = _len - _pos;
                        int nl = Array.IndexOf(_buf, (byte)'\n', _pos, avail);
                        int copyLen = (nl >= 0) ? (nl - _pos) : avail;
                        if (ms.Length + copyLen > maxBytes) throw new AgentException("request_too_large", "Request > 1 MB", maxBytes, 0);
                        ms.Write(_buf, _pos, copyLen);
                        if (nl >= 0)
                        {
                            _pos = nl + 1;
                            if (_pos >= _len) { _pos = 0; _len = 0; }
                            return Encoding.UTF8.GetString(ms.GetBuffer(), 0, (int)ms.Length).TrimEnd('\r');
                        }
                        _pos = 0;
                        _len = 0;
                    }

                    int waitMs = (sw == null) ? idleTimeoutMs : (lineDeadlineMs - (int)sw.ElapsedMilliseconds);
                    if (sw != null && waitMs <= 0) throw new TimeoutException("Read timeout");

                    ns.ReadTimeout = waitMs;
                    int n;
                    try { n = ns.Read(_buf, 0, _buf.Length); }
                    catch (IOException ex)
                    {
                        SocketException sex = ex.InnerException as SocketException;
                        bool isTo = (sex != null && sex.SocketErrorCode == SocketError.TimedOut);
                        if (sw == null && isTo && returnNullOnIdleTimeout) return null;
                        if (isTo || (sw != null && sw.ElapsedMilliseconds >= lineDeadlineMs)) throw new TimeoutException("Read timeout");
                        throw;
                    }

                    if (n <= 0)
                    {
                        if (ms.Length == 0) return null;
                        throw new InvalidDataException("Truncated request");
                    }
                    _pos = 0; _len = n;
                    if (sw == null) sw = Stopwatch.StartNew();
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
        private const int OP_HOOK_ACQUIRE = 6;
        private const int OP_HOOK_RELEASE = 7;

        private static readonly object _initLock = new object();
        private static readonly object _queueLock = new object();
        private static readonly object _winEventLock = new object();
        private static readonly Queue<WorkItem> _queue = new Queue<WorkItem>();
        private static readonly AutoResetEvent _wake = new AutoResetEvent(false);
        private static readonly Win32.WinEventDelegate _winEventCb = OnWinEvent;
        private static Thread _thread;
        private static volatile bool _stopped = false;
        private static object _vdmObj;
        private static IVirtualDesktopManager _vdm;
        private static bool _vdmUnavailable = false;
        private static IntPtr _hookFg = IntPtr.Zero;
        private static IntPtr _hookName = IntPtr.Zero;
        private static int _hookRefCount = 0;
        private static long _winEventSeq = 0;

        private static void OnWinEvent(IntPtr hWinEventHook, uint eventType, IntPtr hwnd, int idObject, int idChild, uint dwEventThread, uint dwmsEventTime)
        {
            if (eventType == Win32.EVENT_OBJECT_NAMECHANGE && (idObject != 0 || idChild != 0 || hwnd == IntPtr.Zero))
                return;
            lock (_winEventLock)
            {
                _winEventSeq++;
                Monitor.PulseAll(_winEventLock);
            }
        }

        private static void UnhookWinEventsOnSta()
        {
            if (_hookFg != IntPtr.Zero) { Win32.UnhookWinEvent(_hookFg); _hookFg = IntPtr.Zero; }
            if (_hookName != IntPtr.Zero) { Win32.UnhookWinEvent(_hookName); _hookName = IntPtr.Zero; }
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
                    if (_vdm == null) { Program.ReleaseComSafe(_vdmObj); _vdmObj = null; _vdmUnavailable = true; return true; }
                }
                catch (Exception) { Program.ReleaseComSafe(_vdmObj); _vdmObj = null; _vdm = null; _vdmUnavailable = true; return true; }
            }
            if (_vdm == null) return true;
            try
            {
                bool onCurrent;
                return _vdm.IsWindowOnCurrentVirtualDesktop(hwnd, out onCurrent) == 0 ? onCurrent : true;
            }
            catch (Exception) { Program.ReleaseComSafe(_vdmObj); _vdmObj = null; _vdm = null; return true; }
        }

        private static string TryGetClipText(TextDataFormat fmt)
        {
            try { return Clipboard.ContainsText(fmt) ? Clipboard.GetText(fmt) : null; }
            catch (Exception) { return null; }
        }

        private static ClipboardSnapshot CaptureClipboardOnSta(string textToSet, out uint seqAfter)
        {
            ClipboardSnapshot s = new ClipboardSnapshot();
            s.WasPrivate = Win32.IsClipboardMarkedPrivate();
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

            try
            {
                if (string.IsNullOrEmpty(textToSet)) Clipboard.Clear();
                else Win32.SetClipboardTextNoHistory(textToSet, true);
                seqAfter = Win32.GetClipboardSequenceNumber();
            }
            catch (Exception)
            {
                if (s.ClonedImage != null) { try { s.ClonedImage.Dispose(); } catch (Exception) { } s.ClonedImage = null; }
                throw;
            }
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
                if (snap.WasPrivate)
                {
                    foreach (string k in new string[] { "ExcludeClipboardContentFromMonitorProcessing", "CanIncludeInClipboardHistory", "CanUploadToCloudClipboard" })
                        dobj.SetData(k, new MemoryStream(new byte[4]));
                }
                Clipboard.SetDataObject(dobj, true);
            }
            else if (snap.WasEmpty)
            {
                Clipboard.Clear();
            }
        }

        private static void ExecuteItem(WorkItem item)
        {
            switch (item.Op)
            {
                case OP_VDM_CHECK: item.Result = CheckVdmOnSta(item.Hwnd); break;
                case OP_CLIP_GET:
                    if (Win32.IsClipboardMarkedPrivate()) throw new AgentException("clipboard_private", "Clipboard private", 0, 0);
                    item.Result = Clipboard.ContainsText() ? Clipboard.GetText(TextDataFormat.UnicodeText) : "";
                    break;
                case OP_CLIP_SET:
                    string toSet = item.Text ?? "";
                    if (toSet.Length == 0) Clipboard.Clear();
                    else Win32.SetClipboardTextNoHistory(toSet, false);
                    item.Result = string.Equals(Clipboard.ContainsText() ? Clipboard.GetText(TextDataFormat.UnicodeText) : "", toSet, StringComparison.Ordinal);
                    break;
                case OP_CLIP_SAVE_SET:
                    uint seq;
                    item.Result = CaptureClipboardOnSta(item.Text, out seq);
                    item.Seq = seq;
                    break;
                case OP_CLIP_RESTORE: RestoreClipboardOnSta(item.Snap, item.Seq); break;
                case OP_HOOK_ACQUIRE:
                    if (_hookFg == IntPtr.Zero) _hookFg = Win32.SetWinEventHook(Win32.EVENT_SYSTEM_FOREGROUND, Win32.EVENT_SYSTEM_FOREGROUND, IntPtr.Zero, _winEventCb, 0u, 0u, Win32.WINEVENT_OUTOFCONTEXT);
                    if (_hookName == IntPtr.Zero) _hookName = Win32.SetWinEventHook(Win32.EVENT_OBJECT_NAMECHANGE, Win32.EVENT_OBJECT_NAMECHANGE, IntPtr.Zero, _winEventCb, 0u, 0u, Win32.WINEVENT_OUTOFCONTEXT);
                    break;
                case OP_HOOK_RELEASE:
                    if (Interlocked.CompareExchange(ref _hookRefCount, 0, 0) <= 0) UnhookWinEventsOnSta();
                    break;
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
                    lock (_queueLock) { if (_queue.Count > 0) item = _queue.Dequeue(); }
                    if (item == null) break;
                    try { ExecuteItem(item); }
                    catch (Exception ex) { item.Error = ex; }
                    finally { item.Done.Set(); }
                    PumpMessages();
                }
                if (_stopped) break;
                Win32.MsgWaitForMultipleObjectsEx(1, handles, 200, 0x04FF, 0x0004);
            }
            UnhookWinEventsOnSta();
            Program.ReleaseComSafe(_vdmObj); _vdmObj = null; _vdm = null;
        }

        private static WorkItem Submit(WorkItem item, int timeoutMs)
        {
            if (_thread == null)
            {
                lock (_initLock)
                {
                    if (_thread == null)
                    {
                        Thread t = new Thread(RunLoop);
                        t.IsBackground = true;
                        t.SetApartmentState(ApartmentState.STA);
                        t.Start();
                        _thread = t;
                    }
                }
            }
            lock (_queueLock) { _queue.Enqueue(item); }
            _wake.Set();
            if (!item.Done.Wait(timeoutMs)) throw new TimeoutException("STA timeout");
            if (item.Error != null) throw item.Error;
            return item;
        }

        public static bool IsWindowOnCurrentDesktop(IntPtr hwnd)
        {
            if (hwnd == IntPtr.Zero || _vdmUnavailable) return true;
            try { WorkItem w = Submit(new WorkItem { Op = OP_VDM_CHECK, Hwnd = hwnd }, 1500); return w.Result is bool ? (bool)w.Result : true; }
            catch (Exception) { return true; }
        }

        public static string GetClipboardText() { return (Submit(new WorkItem { Op = OP_CLIP_GET }, 3000).Result as string) ?? ""; }
        public static bool SetClipboardVerified(string text) { object r = Submit(new WorkItem { Op = OP_CLIP_SET, Text = text }, 3000).Result; return r is bool && (bool)r; }
        public static ClipboardSnapshot SaveAndSetClipboard(string text, out uint seqAfter) { WorkItem w = Submit(new WorkItem { Op = OP_CLIP_SAVE_SET, Text = text }, 3000); seqAfter = w.Seq; return (ClipboardSnapshot)w.Result; }
        public static void RestoreClipboardIfUnchanged(ClipboardSnapshot snap, uint expectedSeq) { if (snap == null) return; try { Submit(new WorkItem { Op = OP_CLIP_RESTORE, Snap = snap, Seq = expectedSeq }, 3000); } catch (Exception) { } }
        public static void AcquireWindowEventWaiter() { Interlocked.Increment(ref _hookRefCount); try { Submit(new WorkItem { Op = OP_HOOK_ACQUIRE }, 1000); } catch (Exception) { } }
        public static void ReleaseWindowEventWaiter()
        {
            if (Interlocked.Decrement(ref _hookRefCount) <= 0)
            {
                Interlocked.CompareExchange(ref _hookRefCount, 0, -1);
                if (_thread != null && !_stopped) { lock (_queueLock) { _queue.Enqueue(new WorkItem { Op = OP_HOOK_RELEASE }); } try { _wake.Set(); } catch (Exception) { } }
            }
        }
        public static long GetWindowEventSeq() { lock (_winEventLock) { return _winEventSeq; } }

        public static bool WaitWindowEventChange(long lastSeq, int timeoutMs)
        {
            if (timeoutMs <= 0) return false;
            lock (_winEventLock)
            {
                if (_winEventSeq != lastSeq) return true;
                Monitor.Wait(_winEventLock, timeoutMs);
                return _winEventSeq != lastSeq;
            }
        }
    }

    internal static class Win32
    {
        public delegate bool EnumWindowsProc(IntPtr h, IntPtr lp);
        public delegate bool MonitorEnumProc(IntPtr h, IntPtr dc, ref RECT r, IntPtr lp);
        public delegate void WinEventDelegate(IntPtr h, uint ev, IntPtr w, int obj, int ch, uint tid, uint t);
        [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
        [DllImport("kernel32.dll")] public static extern IntPtr GetCurrentProcess();
        [DllImport("kernel32.dll")] public static extern bool K32GetProcessMemoryInfo(IntPtr p, out PROCESS_MEMORY_COUNTERS c, uint cb);
        [DllImport("kernel32.dll")] public static extern bool ProcessIdToSessionId(uint pid, out uint sid);
        [DllImport("kernel32.dll")] public static extern uint WTSGetActiveConsoleSessionId();
        [DllImport("kernel32.dll", SetLastError = true)] public static extern IntPtr OpenProcess(uint a, bool inh, uint pid);
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode)] public static extern bool QueryFullProcessImageName(IntPtr p, uint f, StringBuilder sb, ref uint n);
        [DllImport("kernel32.dll")] public static extern bool CloseHandle(IntPtr h);
        [DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint f);
        [DllImport("advapi32.dll", SetLastError = true)] public static extern bool OpenProcessToken(IntPtr p, uint a, out IntPtr t);
        [DllImport("advapi32.dll")] public static extern bool GetTokenInformation(IntPtr t, int c, IntPtr b, uint n, out uint r);
        [DllImport("advapi32.dll")] public static extern IntPtr GetSidSubAuthorityCount(IntPtr s);
        [DllImport("advapi32.dll")] public static extern IntPtr GetSidSubAuthority(IntPtr s, uint i);
        [DllImport("user32.dll")] public static extern bool SetProcessDpiAwarenessContext(IntPtr f);
        [DllImport("user32.dll")] public static extern IntPtr SetThreadDpiAwarenessContext(IntPtr f);
        [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
        [DllImport("user32.dll")] public static extern IntPtr OpenInputDesktop(uint f, bool inh, uint a);
        [DllImport("user32.dll")] public static extern bool CloseDesktop(IntPtr h);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern bool GetUserObjectInformation(IntPtr h, int i, byte[] b, uint n, out uint r);
        [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
        [DllImport("user32.dll")] public static extern IntPtr GetWindow(IntPtr h, uint c);
        [DllImport("user32.dll")] public static extern IntPtr GetAncestor(IntPtr h, uint f);
        [DllImport("user32.dll")] public static extern IntPtr WindowFromPoint(POINT pt);
        [DllImport("user32.dll")] public static extern bool IsWindow(IntPtr h);
        [DllImport("user32.dll")] public static extern bool IsHungAppWindow(IntPtr h);
        [DllImport("user32.dll")] public static extern bool GetGUIThreadInfo(uint tid, ref GUITHREADINFO g);
        [DllImport("user32.dll")] public static extern bool ClientToScreen(IntPtr h, ref POINT pt);
        [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr h, IntPtr dc, uint f);
        [DllImport("user32.dll")] public static extern IntPtr GetDC(IntPtr h);
        [DllImport("user32.dll")] public static extern int ReleaseDC(IntPtr h, IntPtr dc);
        [DllImport("gdi32.dll")] public static extern IntPtr CreateCompatibleDC(IntPtr dc);
        [DllImport("gdi32.dll")] public static extern bool DeleteDC(IntPtr dc);
        [DllImport("gdi32.dll")] public static extern IntPtr SelectObject(IntPtr dc, IntPtr h);
        [DllImport("gdi32.dll")] public static extern bool DeleteObject(IntPtr h);
        [DllImport("gdi32.dll")] public static extern IntPtr CreateDIBSection(IntPtr dc, [In] ref BITMAPINFO b, uint u, out IntPtr bits, IntPtr s, uint o);
        [DllImport("gdi32.dll")] public static extern bool BitBlt(IntPtr dc, int x, int y, int w, int h, IntPtr sdc, int sx, int sy, uint r);
        [DllImport("gdi32.dll")] public static extern int SetStretchBltMode(IntPtr dc, int m);
        [DllImport("gdi32.dll")] public static extern bool SetBrushOrgEx(IntPtr dc, int x, int y, IntPtr p);
        [DllImport("gdi32.dll")] public static extern bool StretchBlt(IntPtr dc, int x, int y, int w, int h, IntPtr sdc, int sx, int sy, int sw, int sh, uint r);
        [DllImport("gdi32.dll")] public static extern bool GdiFlush();
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowText(IntPtr h, StringBuilder sb, int n);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowTextLength(IntPtr h);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetClassName(IntPtr h, StringBuilder sb, int n);
        [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc cb, IntPtr lp);
        [DllImport("user32.dll")] public static extern bool EnumDisplayMonitors(IntPtr dc, IntPtr r, MonitorEnumProc cb, IntPtr lp);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern bool GetMonitorInfo(IntPtr h, ref MONITORINFOEX m);
        [DllImport("user32.dll")] public static extern int GetSystemMetrics(int i);
        [DllImport("user32.dll")] public static extern IntPtr SetWinEventHook(uint mn, uint mx, IntPtr mod, WinEventDelegate cb, uint pid, uint tid, uint f);
        [DllImport("user32.dll")] public static extern bool UnhookWinEvent(IntPtr h);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern uint RegisterClipboardFormat(string s);
        [DllImport("user32.dll")] public static extern bool IsClipboardFormatAvailable(uint f);
        [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
        [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
        [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
        [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr h);
        [DllImport("user32.dll")] public static extern bool AttachThreadInput(uint a, uint b, bool f);
        [DllImport("user32.dll")] public static extern bool AllowSetForegroundWindow(int pid);
        [DllImport("user32.dll")] public static extern void SwitchToThisWindow(IntPtr h, bool f);
        [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int c);
        [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
        [DllImport("user32.dll")] public static extern bool IsZoomed(IntPtr h);
        [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
        [DllImport("dwmapi.dll")] public static extern int DwmGetWindowAttribute(IntPtr h, int a, out RECT r, int n);
        [DllImport("dwmapi.dll")] public static extern int DwmGetWindowAttribute(IntPtr h, int a, out int v, int n);
        [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr h, IntPtr ins, int x, int y, int w, int cy, uint f);
        [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, uint m, IntPtr wp, IntPtr lp);
        [DllImport("user32.dll")] public static extern IntPtr SendMessageTimeout(IntPtr h, uint m, IntPtr wp, IntPtr lp, uint f, uint to, out IntPtr r);
        [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
        [DllImport("user32.dll")] public static extern bool GetCursorPos(out POINT pt);
        [DllImport("user32.dll")] public static extern uint SendInput(uint n, INPUT[] p, int cb);
        [DllImport("user32.dll")] public static extern uint MapVirtualKey(uint c, uint t);
        [DllImport("user32.dll")] public static extern uint GetClipboardSequenceNumber();
        [DllImport("user32.dll")] public static extern IntPtr MonitorFromPoint(POINT pt, uint f);
        [DllImport("shcore.dll")] public static extern int GetDpiForMonitor(IntPtr h, int t, out uint dx, out uint dy);
        [DllImport("user32.dll")] public static extern uint MsgWaitForMultipleObjectsEx(uint n, IntPtr[] p, uint ms, uint m, uint f);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern bool PeekMessage(out MSG m, IntPtr h, uint mn, uint mx, uint rm);
        [DllImport("user32.dll")] public static extern bool TranslateMessage(ref MSG m);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern IntPtr DispatchMessage(ref MSG m);

        [StructLayout(LayoutKind.Sequential)]
        public struct PROCESS_MEMORY_COUNTERS
        {
            public uint cb, pf;
            public UIntPtr pws, WorkingSetSize, p1, p2, p3, p4, p5, p6;
        }

        [StructLayout(LayoutKind.Sequential)] public struct POINT { public int X, Y; }
        [StructLayout(LayoutKind.Sequential)] public struct MSG { public IntPtr h; public uint m; public IntPtr wp, lp; public uint t; public POINT pt; }
        [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)] public struct MONITORINFOEX { public uint cbSize; public RECT rcMonitor, rcWork; public uint dwFlags; [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] public string szDevice; }
        [StructLayout(LayoutKind.Sequential)] public struct GUITHREADINFO { public uint cbSize, flags; public IntPtr hwndActive, hwndFocus, hwndCapture, hwndMenuOwner, hwndMoveSize, hwndCaret; public RECT rcCaret; }
        [StructLayout(LayoutKind.Sequential)] public struct BITMAPINFOHEADER { public uint biSize; public int biWidth, biHeight; public ushort biPlanes, biBitCount; public uint biCompression, i1; public int i2, i3; public uint i4, i5; }
        [StructLayout(LayoutKind.Sequential)] public struct BITMAPINFO { public BITMAPINFOHEADER bmiHeader; public uint c; }
        [StructLayout(LayoutKind.Sequential)] public struct INPUT { public uint type; public InputUnion u; }
        [StructLayout(LayoutKind.Explicit)] public struct InputUnion { [FieldOffset(0)] public MOUSEINPUT mi; [FieldOffset(0)] public KEYBDINPUT ki; [FieldOffset(0)] public HARDWAREINPUT hi; }
        [StructLayout(LayoutKind.Sequential)] public struct MOUSEINPUT { public int dx, dy; public uint mouseData, dwFlags, time; public IntPtr dwExtraInfo; }
        [StructLayout(LayoutKind.Sequential)] public struct KEYBDINPUT { public ushort wVk, wScan; public uint dwFlags, time; public IntPtr dwExtraInfo; }
        [StructLayout(LayoutKind.Sequential)] public struct HARDWAREINPUT { public uint m; public ushort l, h; }

        public const int DWMWA_CLOAKED = 14;
        public const uint MONITOR_DEFAULTTONULL = 0;
        public const uint GW_ENABLEDPOPUP = 6u;
        public const int STRETCH_HALFTONE = 4;
        public const uint PW_RENDERFULLCONTENT = 0x00000002u;
        public const uint EVENT_SYSTEM_FOREGROUND = 0x0003u;
        public const uint EVENT_OBJECT_NAMECHANGE = 0x800Cu;
        public const uint WINEVENT_OUTOFCONTEXT = 0x0000u;
        public static readonly IntPtr ExtraInfoTag = new IntPtr(0x57534732);
        public const int USER_INTERRUPT_PX = 40;
        [ThreadStatic] internal static bool HasExpCur;
        [ThreadStatic] internal static int ExpCurX, ExpCurY;

        public static void RecordExpectedCursor(int x, int y) { HasExpCur = true; ExpCurX = x; ExpCurY = y; }

        public static void CheckCursorNotInterrupted(int expX, int expY)
        {
            EnsureThreadDpiAware();
            POINT cur;
            if (!GetCursorPos(out cur)) return;
            long dx = (long)cur.X - expX;
            long dy = (long)cur.Y - expY;
            long distSq = dx * dx + dy * dy;
            if (distSq > (long)USER_INTERRUPT_PX * USER_INTERRUPT_PX)
            {
                int dist = (int)Math.Round(Math.Sqrt(distSq));
                throw new AgentException("user_interrupted", "Cursor moved " + dist + "px", dist, USER_INTERRUPT_PX);
            }
        }
        public static readonly Guid ClsidVirtualDesktopManager = new Guid("aa509086-5ca9-4c25-8f95-589d3c07b48a");
        public static readonly Guid ClsidCUIAutomation8 = new Guid("e22ad333-b25f-460c-83d0-0581107395c9");
        public static readonly int SelfIntegrityRid;

        static Win32()
        {
            int rid = GetProcessIntegrityRid(unchecked((uint)Process.GetCurrentProcess().Id));
            SelfIntegrityRid = rid > 0 ? rid : 0x2000;
        }

        public static int GetProcessIntegrityRid(uint pid)
        {
            if (pid == 0) return -1;
            IntPtr hProc = OpenProcess(0x1000u, false, pid);
            if (hProc == IntPtr.Zero)
            {
                int openErr = Marshal.GetLastWin32Error();
                return openErr == 5 ? 0x3000 : -1;
            }
            IntPtr hTok = IntPtr.Zero;
            IntPtr buf = IntPtr.Zero;
            try
            {
                if (!OpenProcessToken(hProc, 0x0008u, out hTok))
                {
                    int err = Marshal.GetLastWin32Error();
                    return err == 5 ? 0x3000 : -1;
                }
                uint len;
                GetTokenInformation(hTok, 25, IntPtr.Zero, 0, out len);
                if (len == 0) return -1;
                buf = Marshal.AllocHGlobal((int)len);
                if (!GetTokenInformation(hTok, 25, buf, len, out len)) return -1;
                IntPtr pSid = Marshal.ReadIntPtr(buf);
                if (pSid == IntPtr.Zero) return -1;
                IntPtr pCnt = GetSidSubAuthorityCount(pSid);
                if (pCnt == IntPtr.Zero) return -1;
                byte cnt = Marshal.ReadByte(pCnt);
                if (cnt == 0) return -1;
                IntPtr pRid = GetSidSubAuthority(pSid, (uint)(cnt - 1));
                return pRid != IntPtr.Zero ? Marshal.ReadInt32(pRid) : -1;
            }
            catch (Exception) { return -1; }
            finally
            {
                if (buf != IntPtr.Zero) Marshal.FreeHGlobal(buf);
                if (hTok != IntPtr.Zero) CloseHandle(hTok);
                CloseHandle(hProc);
            }
        }

        public static IntPtr GetRootHwnd(IntPtr h)
        {
            if (h == IntPtr.Zero) return IntPtr.Zero;
            IntPtr r = GetAncestor(h, 2u /* GA_ROOT */);
            return r != IntPtr.Zero ? r : h;
        }

        public static void CheckTargetWindowAccess(IntPtr hwnd, bool checkHung)
        {
            if (hwnd == IntPtr.Zero) return;
            IntPtr root = GetRootHwnd(hwnd);
            if (checkHung && IsHungAppWindow(root))
                throw new AgentException("target_hung", "Target hung", 0, 0);
            uint pid = GetWindowPid(root);
            if (pid == 0 || pid == unchecked((uint)Process.GetCurrentProcess().Id)) return;
            int targetIl = GetProcessIntegrityRid(pid);
            if (targetIl > SelfIntegrityRid)
                throw new AgentException("target_elevated", "Target elevated", targetIl, SelfIntegrityRid);
        }

        public static bool IsClipboardMarkedPrivate()
        {
            uint cfExclude = RegisterClipboardFormat("ExcludeClipboardContentFromMonitorProcessing");
            return cfExclude != 0u && IsClipboardFormatAvailable(cfExclude);
        }

        public static void SetClipboardTextNoHistory(string text, bool excludeMonitor)
        {
            DataObject dobj = new DataObject();
            dobj.SetText(text ?? "", TextDataFormat.UnicodeText);
            if (excludeMonitor) dobj.SetData("ExcludeClipboardContentFromMonitorProcessing", new MemoryStream(new byte[4]));
            dobj.SetData("CanIncludeInClipboardHistory", new MemoryStream(new byte[4]));
            dobj.SetData("CanUploadToCloudClipboard", new MemoryStream(new byte[4]));
            Clipboard.SetDataObject(dobj, true, 5, 25);
        }

        public static void CheckPointTargetAccess(int x, int y)
        {
            POINT pt; pt.X = x; pt.Y = y;
            IntPtr hwnd = WindowFromPoint(pt);
            if (hwnd != IntPtr.Zero) CheckTargetWindowAccess(hwnd, true);
        }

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
                throw new AgentException("point_off_screen", "Off screen", x, y);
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
            uint fgTid = (fg != IntPtr.Zero && !IsHungAppWindow(fg)) ? GetWindowThreadProcessId(fg, out p) : 0u;
            uint tgtTid = !IsHungAppWindow(hwnd) ? GetWindowThreadProcessId(hwnd, out p) : 0u;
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

            // Unassigned VK 0xE8 refreshes foreground-lock input state without activating Win32 menu bars
            try { SendVkCombo(new ushort[] { 0xE8 }); AllowSetForegroundWindow(-1); BringWindowToTop(hwnd); SetForegroundWindow(hwnd); }
            catch (Exception) { }
        }

        private static void SendInputsChecked(INPUT[] inputs)
        {
            if (inputs == null || inputs.Length == 0) return;
            uint expected = (uint)inputs.Length;
            uint sent = SendInput(expected, inputs, Marshal.SizeOf(typeof(INPUT)));
            if (sent < expected)
                throw new AgentException("input_blocked", "SendInput blocked", (int)sent, (int)expected);
        }

        private static INPUT MakeMouseInput(int dx, int dy, uint flags, uint mouseData)
        {
            INPUT i = new INPUT();
            i.type = 0; i.u.mi.dx = dx; i.u.mi.dy = dy; i.u.mi.dwFlags = flags; i.u.mi.mouseData = mouseData; i.u.mi.dwExtraInfo = ExtraInfoTag;
            return i;
        }

        private static void SendMouseEvent(uint flags, uint mouseData)
        {
            SendInputsChecked(new INPUT[] { MakeMouseInput(0, 0, flags, mouseData) });
        }

        private static void SetCursorChecked(int x, int y)
        {
            if (!SetCursorPos(x, y))
                throw new AgentException("input_blocked", "SetCursorPos failed", 0, 1);
        }

        public static void MouseClick(int x, int y, bool rightButton, bool doubleClick, bool middleButton)
        {
            ValidatePointOnMonitor(x, y);
            CheckPointTargetAccess(x, y);
            uint down = middleButton ? 0x0020u : (rightButton ? 0x0008u : 0x0002u);
            uint up = middleButton ? 0x0040u : (rightButton ? 0x0010u : 0x0004u);
            Rectangle vs = GetVirtualScreenBounds();
            bool atomic = vs.Width > 0 && vs.Height > 0;
            int nx = atomic ? Math.Max(0, Math.Min(65535, (int)Math.Floor((((x - vs.X) + 0.5) * 65536.0) / vs.Width))) : 0;
            int ny = atomic ? Math.Max(0, Math.Min(65535, (int)Math.Floor((((y - vs.Y) + 0.5) * 65536.0) / vs.Height))) : 0;
            if (!atomic) { SetCursorChecked(x, y); Thread.Sleep(25); }
            uint mf = 0xC001u; // MOUSEEVENTF_MOVE | ABSOLUTE | VIRTUALDESK
            int times = doubleClick ? 2 : 1;
            for (int i = 0; i < times; i++)
            {
                SendInputsChecked(atomic
                    ? new INPUT[] { MakeMouseInput(nx, ny, mf, 0), MakeMouseInput(0, 0, down, 0), MakeMouseInput(0, 0, up, 0) }
                    : new INPUT[] { MakeMouseInput(0, 0, down, 0), MakeMouseInput(0, 0, up, 0) });
                if (i == 0 && doubleClick) Thread.Sleep(55);
            }
            RecordExpectedCursor(x, y);
        }

        public static void MouseDrag(int x1, int y1, int x2, int y2, int steps, int stepMs, bool rightButton)
        {
            ValidatePointOnMonitor(x1, y1);
            ValidatePointOnMonitor(x2, y2);
            CheckPointTargetAccess(x1, y1);
            steps = Math.Max(2, Math.Min(100, steps));
            stepMs = Math.Max(5, Math.Min(200, stepMs));
            uint down = rightButton ? 0x0008u : 0x0002u;
            uint up = rightButton ? 0x0010u : 0x0004u;

            SetCursorChecked(x1, y1);
            int expX = x1;
            int expY = y1;
            RecordExpectedCursor(expX, expY);
            Thread.Sleep(35);
            CheckCursorNotInterrupted(expX, expY);
            SendMouseEvent(down, 0);
            bool released = false;
            try
            {
                Thread.Sleep(25);
                for (int i = 1; i <= steps; i++)
                {
                    CheckCursorNotInterrupted(expX, expY);
                    int nx = x1 + (int)Math.Round((x2 - x1) * (i / (double)steps));
                    int ny = y1 + (int)Math.Round((y2 - y1) * (i / (double)steps));
                    SetCursorChecked(nx, ny);
                    expX = nx;
                    expY = ny;
                    RecordExpectedCursor(expX, expY);
                    Thread.Sleep(stepMs);
                }
                CheckCursorNotInterrupted(expX, expY);
                SendMouseEvent(up, 0);
                released = true;
            }
            finally
            {
                if (!released) { try { SendMouseEvent(up, 0); } catch (Exception) { } }
            }
        }

        public static void MouseScroll(int x, int y, int delta, int deltaX)
        {
            ValidatePointOnMonitor(x, y);
            CheckPointTargetAccess(x, y);
            SetCursorChecked(x, y);
            RecordExpectedCursor(x, y);
            Thread.Sleep(25);
            if (delta != 0) SendMouseEvent(0x0800u, unchecked((uint)delta));
            if (deltaX != 0) SendMouseEvent(0x01000u, unchecked((uint)deltaX));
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

        private static void FlushInputBatch(List<INPUT> batch, IntPtr syncHwnd, bool sleepAfter)
        {
            if (batch.Count == 0) return;
            SendInputsChecked(batch.ToArray());
            batch.Clear();
            if (sleepAfter)
            {
                Thread.Sleep(5);
                if (syncHwnd != IntPtr.Zero) { IntPtr r; SendMessageTimeout(syncHwnd, 0u, IntPtr.Zero, IntPtr.Zero, 2u, 100u, out r); }
            }
        }

        public static void SendUnicodeText(string text)
        {
            if (string.IsNullOrEmpty(text)) return;
            GUITHREADINFO gti = new GUITHREADINFO();
            gti.cbSize = (uint)Marshal.SizeOf(typeof(GUITHREADINFO));
            IntPtr fg = GetForegroundWindow();
            IntPtr foc = (GetGUIThreadInfo(0u, ref gti) && gti.hwndFocus != IntPtr.Zero) ? gti.hwndFocus : fg;
            string cls = "|" + GetWindowClassName(foc) + "|" + GetWindowClassName(fg) + "|";
            int maxChunk = 128;
            IntPtr syncHwnd = IntPtr.Zero;
            foreach (string k in "RichEditD2DPT,InputSite,CoreWindow,Xaml,WinUI,ApplicationFrame,|Notepad|".Split(','))
                if (cls.IndexOf(k, StringComparison.OrdinalIgnoreCase) >= 0) { maxChunk = 2; syncHwnd = foc; break; }
            List<INPUT> batch = new List<INPUT>(maxChunk);
            for (int i = 0; i < text.Length; i++)
            {
                char c = text[i];
                if (c == '\r' && i + 1 < text.Length && text[i + 1] == '\n') continue;
                if (c == '\n' || c == '\r' || c == '\t')
                {
                    ushort vk = (c == '\t') ? (ushort)0x09 : (ushort)0x0D;
                    batch.Add(MakeVkInput(vk, false));
                    batch.Add(MakeVkInput(vk, true));
                }
                else
                {
                    bool surr = char.IsHighSurrogate(c) && i + 1 < text.Length && char.IsLowSurrogate(text[i + 1]);
                    if (surr && batch.Count + 4 > maxChunk) FlushInputBatch(batch, syncHwnd, true);
                    batch.Add(MakeUnicodeInput(c, false)); batch.Add(MakeUnicodeInput(c, true));
                    if (surr) { char low = text[++i]; batch.Add(MakeUnicodeInput(low, false)); batch.Add(MakeUnicodeInput(low, true)); }
                }
                if (batch.Count >= maxChunk) FlushInputBatch(batch, syncHwnd, i + 1 < text.Length);
            }
            FlushInputBatch(batch, syncHwnd, false);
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
                finally { CloseHandle(hProc); }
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
            public WindowSelector Sel;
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

                if (Sel == null || Sel.Matches(hWnd, pname, title))
                {
                    Results.Add(new WindowInfo { Hwnd = hWnd, Pid = pid, ProcessName = pname, Title = title, Cloaked = cloaked != 0 });
                    if (Limit > 0 && Results.Count >= Limit) return false;
                }
                return true;
            }
        }

        public static List<WindowInfo> EnumerateTopLevelWindows(WindowSelector sel, int limit, bool skipAllCloaked)
        {
            if (sel != null && sel.Hwnd != 0L)
            {
                var single = new List<WindowInfo>();
                IntPtr h = new IntPtr(sel.Hwnd);
                if (IsWindow(h) && IsWindowVisible(h))
                {
                    int cloaked = GetWindowCloakedState(h);
                    if (!(skipAllCloaked && cloaked != 0) && !(!skipAllCloaked && (cloaked & 1) != 0))
                    {
                        string title = GetWindowTitle(h);
                        uint pid = GetWindowPid(h);
                        string pname = GetProcessNameFast(pid, null);
                        if (sel.Matches(h, pname, title))
                            single.Add(new WindowInfo { Hwnd = h, Pid = pid, ProcessName = pname, Title = title, Cloaked = cloaked != 0 });
                    }
                }
                return single;
            }
            EnumState st = new EnumState { Sel = sel, Limit = limit, SkipAllCloaked = skipAllCloaked };
            EnumWindowsProc cb = st.Callback;
            EnumWindows(cb, IntPtr.Zero);
            GC.KeepAlive(cb);
            return st.Results;
        }

        public static string GetWindowClassName(IntPtr hwnd)
        {
            if (hwnd == IntPtr.Zero) return "";
            StringBuilder sb = new StringBuilder(64);
            int n = GetClassName(hwnd, sb, sb.Capacity);
            return n > 0 ? sb.ToString(0, n) : "";
        }

        public static Dictionary<string, object> MakeHitDict(IntPtr rootHwnd, uint pid, string processName)
        {
            return new Dictionary<string, object>
            {
                { "process", processName },
                { "pid", (int)pid },
                { "title", GetWindowTitle(rootHwnd) },
                { "hwnd", rootHwnd.ToInt64() }
            };
        }

        public static Dictionary<string, object> GetHitInfoAtPoint(int x, int y, out IntPtr rootHwnd, out IntPtr rawHwnd, out uint pid, out string processName)
        {
            POINT pt; pt.X = x; pt.Y = y;
            rawHwnd = WindowFromPoint(pt);
            rootHwnd = GetRootHwnd(rawHwnd);
            pid = GetWindowPid(rootHwnd);
            processName = GetProcessNameFast(pid, null);
            return MakeHitDict(rootHwnd, pid, processName);
        }

        private sealed class PopupEnumState
        {
            public IntPtr FgHwnd, MenuOwner;
            public uint FgPid, OwnerPid;
            public bool IncludeGlobalMenus, MenuActive;
            public readonly HashSet<IntPtr> Seen = new HashSet<IntPtr>();
            public readonly List<IntPtr> Popups = new List<IntPtr>();

            public void TryAdd(IntPtr h)
            {
                if (h != IntPtr.Zero && IsWindowVisible(h) && !IsHungAppWindow(h) && Seen.Add(h)) Popups.Add(h);
            }

            public bool Callback(IntPtr hWnd, IntPtr lParam)
            {
                if (Popups.Count >= 8) return false;
                if (hWnd == IntPtr.Zero || Seen.Contains(hWnd) || !IsWindowVisible(hWnd)) return true;
                string cls = GetWindowClassName(hWnd);
                bool isMenuCls = (cls == "#32768");
                bool isPopupCls = cls.Length > 0 && "|DropDown|ComboLBox|PopupHost|Xaml_WindowedPopupClass|Chrome_WidgetWin_2|".IndexOf("|" + cls + "|", StringComparison.Ordinal) >= 0;
                if (!isMenuCls && !isPopupCls && !(IncludeGlobalMenus && MenuActive)) return true;

                IntPtr owner = GetWindow(hWnd, 4u /* GW_OWNER */);
                bool ownedByTarget = (owner != IntPtr.Zero && (owner == FgHwnd || (IncludeGlobalMenus && MenuOwner != IntPtr.Zero && owner == MenuOwner)));
                uint hPid = (isMenuCls && IncludeGlobalMenus) ? 0u : GetWindowPid(hWnd);
                bool samePid = (hPid != 0u && (hPid == FgPid || (IncludeGlobalMenus && OwnerPid != 0u && hPid == OwnerPid)));

                bool match = (IncludeGlobalMenus && isMenuCls) || ((isMenuCls || isPopupCls) && (ownedByTarget || samePid)) || (IncludeGlobalMenus && MenuActive && ownedByTarget);
                if (!match || IsHungAppWindow(hWnd) || GetWindowCloakedState(hWnd) != 0) return true;

                if (Seen.Add(hWnd)) Popups.Add(hWnd);
                return Popups.Count < 8;
            }
        }

        public static List<IntPtr> FindVisiblePopupMenuWindows(IntPtr fgHwnd, bool includeGlobalMenus)
        {
            PopupEnumState st = new PopupEnumState { FgHwnd = fgHwnd, FgPid = GetWindowPid(fgHwnd), IncludeGlobalMenus = includeGlobalMenus };
            if (fgHwnd != IntPtr.Zero) st.Seen.Add(fgHwnd);

            GUITHREADINFO gti = new GUITHREADINFO();
            gti.cbSize = (uint)Marshal.SizeOf(typeof(GUITHREADINFO));
            if (GetGUIThreadInfo(0u, ref gti))
            {
                st.MenuActive = (gti.flags & 0x0014u /* GUI_INMENUMODE | GUI_POPUPMENUMODE */) != 0u;
                st.MenuOwner = gti.hwndMenuOwner;
                st.OwnerPid = (st.MenuOwner != IntPtr.Zero) ? GetWindowPid(st.MenuOwner) : 0u;
                if (includeGlobalMenus && st.MenuActive) st.TryAdd(st.MenuOwner);
                if (includeGlobalMenus && gti.hwndCapture != IntPtr.Zero)
                {
                    IntPtr capRoot = GetRootHwnd(gti.hwndCapture);
                    if (string.Equals(GetWindowClassName(capRoot), "#32768", StringComparison.Ordinal)) st.TryAdd(capRoot);
                }
            }

            if (fgHwnd != IntPtr.Zero) st.TryAdd(GetWindow(fgHwnd, GW_ENABLEDPOPUP));

            EnumWindowsProc cb = st.Callback;
            EnumWindows(cb, IntPtr.Zero);
            GC.KeepAlive(cb);
            return st.Popups;
        }

        public static Rectangle GetVirtualScreenBounds()
        {
            EnsureThreadDpiAware();
            int vx = GetSystemMetrics(76);
            int vy = GetSystemMetrics(77);
            int vw = GetSystemMetrics(78);
            int vh = GetSystemMetrics(79);
            if (vw > 0 && vh > 0) return new Rectangle(vx, vy, vw, vh);
            return Rectangle.Empty;
        }

        private sealed class MonitorEnumState
        {
            public readonly List<MonitorEntry> Monitors = new List<MonitorEntry>();

            public bool Callback(IntPtr hMonitor, IntPtr hdcMonitor, ref RECT lprcMonitor, IntPtr dwData)
            {
                if (hMonitor == IntPtr.Zero) return true;
                MONITORINFOEX mi = new MONITORINFOEX();
                mi.cbSize = (uint)Marshal.SizeOf(typeof(MONITORINFOEX));
                if (!GetMonitorInfo(hMonitor, ref mi)) return true;
                int w = mi.rcMonitor.Right - mi.rcMonitor.Left;
                int h = mi.rcMonitor.Bottom - mi.rcMonitor.Top;
                if (w <= 0 || h <= 0) return true;

                uint dpiX = 96u;
                uint dpiY = 96u;
                try
                {
                    uint dx, dy;
                    if (GetDpiForMonitor(hMonitor, 0, out dx, out dy) == 0 && dx > 0u && dy > 0u) { dpiX = dx; dpiY = dy; }
                }
                catch (Exception) { }

                Monitors.Add(new MonitorEntry
                {
                    HMonitor = hMonitor,
                    Bounds = new Rectangle(mi.rcMonitor.Left, mi.rcMonitor.Top, w, h),
                    Primary = (mi.dwFlags & 1u) != 0u,
                    DeviceName = mi.szDevice ?? "",
                    DpiX = dpiX,
                    DpiY = dpiY
                });
                return true;
            }
        }

        public static List<MonitorEntry> EnumerateMonitors()
        {
            EnsureThreadDpiAware();
            MonitorEnumState st = new MonitorEnumState();
            MonitorEnumProc cb = st.Callback;
            EnumDisplayMonitors(IntPtr.Zero, IntPtr.Zero, cb, IntPtr.Zero);
            GC.KeepAlive(cb);
            return st.Monitors;
        }

        public static bool TryGetWindowRect(IntPtr hwnd, out Rectangle rect)
        {
            rect = Rectangle.Empty;
            if (hwnd == IntPtr.Zero) return false;
            RECT r = new RECT();
            bool got = false;
            try { got = (DwmGetWindowAttribute(hwnd, 9, out r, Marshal.SizeOf(typeof(RECT))) == 0 && r.Right > r.Left && r.Bottom > r.Top); } catch (Exception) { }
            if (!got) got = (GetWindowRect(hwnd, out r) && r.Right > r.Left && r.Bottom > r.Top);
            if (got) { rect = new Rectangle(r.Left, r.Top, r.Right - r.Left, r.Bottom - r.Top); return true; }
            return false;
        }
    }

    internal static class Program
    {
        private const string VERSION = "3.3.1";
        private const int MAX_REQ_BYTES = 1024 * 1024;
        private const int MAX_BATCH_STEPS = 100;
        private const int MAX_BATCH_WAIT_STEP_MS = 15000;
        private const int MAX_BATCH_WAIT_TOTAL_MS = 60000;
        private const int MAX_CONCURRENT_CLIENTS = 32;
        private const int READ_DEADLINE_MS = 5000;
        private const int KEEP_ALIVE_IDLE_MS = 60000;
        private static int _port = 18799;
        private static string _tokenPath;
        private static bool _allowV1 = false;
        private static byte[] _tokenBytes;
        private static volatile bool _running = true;
        private static volatile TcpListener _listener;
        private static int _activeClients = 0;
        private static readonly SemaphoreSlim _clientSlots = new SemaphoreSlim(MAX_CONCURRENT_CLIENTS, MAX_CONCURRENT_CLIENTS);
        private static readonly SemaphoreSlim _uiaGate = new SemaphoreSlim(2, 2);
        private static readonly ReqDedupCache _reqDedup = new ReqDedupCache();
        private static readonly object _inputLock = new object();
        private static readonly object _captureLock = new object();
        private static readonly object _annotationLock = new object();
        private static readonly DibSurface _capSurface = new DibSurface();
        private static readonly DibSurface _winSurface = new DibSurface();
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
        private static readonly Dictionary<int, string> InteractiveControlTypeIds;
        private static readonly HashSet<int> LeafControlTypeIds;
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
                "0D:enter,return|1B:esc,escape|09:tab|08:backspace,back|2E:delete,del|2D:insert,ins|20:space|" +
                "2C:printscreen,prtsc,snapshot|26:up|28:down|25:left|27:right|24:home|23:end|" +
                "21:pgup,pageup,page_up|22:pgdn,pagedown,page_down|14:capslock,caps|90:numlock|91:scrolllock|13:pause,break|" +
                "11:ctrl,control|A2:lctrl|A3:rctrl|12:alt|A4:lalt|A5:ralt|10:shift|A0:lshift|A1:rshift|" +
                "5B:win,lwin|5C:rwin|5D:apps,menu,contextmenu|6A:multiply|6B:add|6D:subtract|6E:decimal|6F:divide|" +
                "AD:volumemute|AE:volumedown|AF:volumeup|B0:medianext|B1:mediaprev|B2:mediastop|B3:mediaplaypause|" +
                "A6:browserback|A7:browserforward|A8:browserrefresh|BE:.|BF:/|BD:-|BB:plus,+,=|BA:;|DE:'|DB:[|DD:]|DC:\\|C0:`";
            foreach (string grp in vkSpec.Split('|'))
            {
                ushort code = ushort.Parse(grp.Substring(0, 2), NumberStyles.HexNumber, CultureInfo.InvariantCulture);
                foreach (string nm in grp.Substring(3).Split(',')) VkMap[nm] = code;
            }
            VkMap[","] = 0xBC;

            InteractiveControlTypeIds = new Dictionary<int, string>();
            string[] ctNames = "Button,CheckBox,ComboBox,Edit,Hyperlink,ListItem,MenuItem,RadioButton,Slider,Spinner,TabItem,Text,TreeItem,DataItem,Document,SplitButton,HeaderItem".Split(',');
            int[] ctIds = new int[] { 50000, 50002, 50003, 50004, 50005, 50007, 50011, 50013, 50015, 50016, 50019, 50020, 50024, 50029, 50030, 50031, 50035 };
            for (int i = 0; i < ctNames.Length; i++) InteractiveControlTypeIds[ctIds[i]] = ctNames[i];

            LeafControlTypeIds = new HashSet<int>(new int[] { 50000, 50002, 50004, 50005, 50006, 50012, 50013, 50014, 50015, 50020, 50038 });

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
            resp["error_code"] = string.IsNullOrEmpty(code) ? "internal_error" : code;
            resp["error"] = msg;
        }

        private static void AttachSession(Dictionary<string, object> resp, int sessionId, bool isActiveConsole)
        {
            resp["session_id"] = sessionId;
            resp["is_active_console"] = isActiveConsole;
        }

        private static void AttachCurSession(Dictionary<string, object> resp)
        {
            int sid; bool act;
            GetSessionState(out sid, out act);
            AttachSession(resp, sid, act);
        }

        private static Dictionary<string, object> MakeFocusedDict(WindowInfo w, bool withState)
        {
            var d = Win32.MakeHitDict(w.Hwnd, w.Pid, w.ProcessName);
            d["title"] = w.Title;
            if (withState) { d["maximized"] = Win32.IsZoomed(w.Hwnd); d["minimized"] = Win32.IsIconic(w.Hwnd); }
            return d;
        }

        private static Dictionary<string, object> MakeFail(string code, string msg)
        {
            var d = new Dictionary<string, object>();
            Fail(d, code, msg);
            return d;
        }

        [MTAThread]
        public static void Main(string[] args)
        {
            try { if (!Win32.SetProcessDpiAwarenessContext(new IntPtr(-4))) Win32.SetProcessDPIAware(); }
            catch { try { Win32.SetProcessDPIAware(); } catch { } }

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
                else if (args[i] == "--allow-v1")
                {
                    _allowV1 = true;
                }
                else if (args[i] == "--require-v2")
                {
                    _allowV1 = false;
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
                        token = RandHex(24);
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
                        try
                        {
                            accepted.NoDelay = true; accepted.SendTimeout = 200;
                            using (NetworkStream ns = accepted.GetStream())
                            {
                                byte[] msg = Utf8NoBom.GetBytes("{\"ok\":false,\"error_code\":\"server_busy\",\"error\":\"Server busy\"}\n");
                                ns.Write(msg, 0, msg.Length); ns.Flush();
                            }
                        }
                        catch (Exception) { }
                        finally { try { accepted.Close(); } catch (Exception) { } }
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
                lock (_captureLock)
                {
                    _capSurface.Dispose();
                    _winSurface.Dispose();
                    if (_badgeFont != null) { try { _badgeFont.Dispose(); } catch (Exception) { } _badgeFont = null; }
                }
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

        private static void HandleClientWorker(object state)
        {
            TcpClient client = (TcpClient)state;
            try
            {
                client.NoDelay = true;
                client.ReceiveTimeout = READ_DEADLINE_MS;
                client.SendTimeout = 20000;
                JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = 32 * 1024 * 1024 };
                BufferedLineReader reader = new BufferedLineReader();
                bool sessionAuthed = false, keepAlive = false;
                string pendingServerNonce = null;
                int challengeCount = 0, preAuthEmptyLines = 0;
                Stopwatch authSw = Stopwatch.StartNew();

                using (NetworkStream ns = client.GetStream())
                {
                    while (_running)
                    {
                        bool allowIdleClose = (keepAlive && sessionAuthed);
                        int idleTimeout, lineDeadline = READ_DEADLINE_MS;
                        if (allowIdleClose) idleTimeout = KEEP_ALIVE_IDLE_MS;
                        else
                        {
                            int remAuth = READ_DEADLINE_MS - (int)authSw.ElapsedMilliseconds;
                            if (remAuth <= 0) { WriteRawJsonLine(ns, SerializeResponse(json, MakeFail("read_timeout", "Auth timeout"))); break; }
                            idleTimeout = remAuth; lineDeadline = remAuth;
                        }
                        Dictionary<string, object> resp = null;
                        string rawJsonToWrite = null, action = "";
                        bool closeAfter = false;
                        try
                        {
                            string line = reader.ReadLine(ns, MAX_REQ_BYTES, idleTimeout, lineDeadline, allowIdleClose);
                            if (line == null) break;
                            if (string.IsNullOrWhiteSpace(line))
                            {
                                if (!sessionAuthed && ++preAuthEmptyLines > 32) { WriteRawJsonLine(ns, SerializeResponse(json, MakeFail("invalid_argument", "Too many empty lines"))); break; }
                                continue;
                            }
                            Dictionary<string, object> req;
                            try { req = json.Deserialize<Dictionary<string, object>>(line); }
                            catch (Exception jex) { resp = MakeFail("invalid_argument", "Invalid JSON: " + jex.Message); if (!keepAlive || !sessionAuthed) closeAfter = true; req = null; }
                            if (req == null && resp == null) { resp = MakeFail("invalid_argument", "Invalid JSON"); closeAfter = true; }
                            else if (req != null)
                            {
                                action = GetStr(req, "action", "").Trim().ToLowerInvariant();
                                if (GetBool(req, "keep_alive")) keepAlive = true;
                                if (action == "auth_challenge")
                                {
                                    string clientNonce = GetStr(req, "nonce", "").Trim();
                                    if (++challengeCount > 2 || clientNonce.Length < 16 || clientNonce.Length > 128) { resp = MakeFail("invalid_argument", "Invalid nonce"); closeAfter = true; }
                                    else
                                    {
                                        pendingServerNonce = RandHex(16);
                                        resp = new Dictionary<string, object> { {"ok", true}, {"action", "auth_challenge"}, {"protocol", 2}, {"proof", ComputeHmacHex(_tokenBytes, "wsg-srv:" + clientNonce)}, {"server_nonce", pendingServerNonce} };
                                    }
                                }
                                else if (action == "auth")
                                {
                                    string expectedNonce = pendingServerNonce; pendingServerNonce = null;
                                    string cliProof = GetStr(req, "proof", "").Trim().ToLowerInvariant();
                                    if (!string.IsNullOrEmpty(expectedNonce) && !string.IsNullOrEmpty(cliProof) &&
                                        FixedTimeBytesEquals(Utf8NoBom.GetBytes(cliProof), Utf8NoBom.GetBytes(ComputeHmacHex(_tokenBytes, "wsg-cli:" + expectedNonce))))
                                    {
                                        sessionAuthed = true; keepAlive = true;
                                        resp = new Dictionary<string, object> { { "ok", true }, { "action", "auth" }, { "authenticated", true }, { "protocol", 2 }, { "version", VERSION } };
                                    }
                                    else { resp = MakeFail("unauthorized", "Unauthorized"); closeAfter = true; }
                                }
                                else if (!sessionAuthed && !_allowV1) { resp = MakeFail("unauthorized", "v2 auth required"); closeAfter = true; }
                                else if (!sessionAuthed && (_tokenBytes == null || !FixedTimeBytesEquals(Utf8NoBom.GetBytes(GetStr(req, "token", "")), _tokenBytes))) { resp = MakeFail("unauthorized", "Unauthorized"); closeAfter = true; }
                                else
                                {
                                    if (keepAlive) sessionAuthed = true;
                                    string reqId = GetStr(req, "req_id", "").Trim();
                                    if (action != "shutdown" && reqId.Length > 0 && reqId.Length <= 128)
                                    {
                                        ReqDedupCache.Entry dedupEntry; string cachedJson;
                                        if (_reqDedup.TryBegin(reqId, out dedupEntry, out cachedJson)) rawJsonToWrite = MarkDeduplicatedJson(cachedJson);
                                        else
                                        {
                                            try
                                            {
                                                resp = Dispatch(req, 0); resp["req_id"] = reqId;
                                                rawJsonToWrite = SerializeResponse(json, resp);
                                                _reqDedup.Complete(dedupEntry, rawJsonToWrite); dedupEntry = null;
                                            }
                                            finally { if (dedupEntry != null) _reqDedup.Abort(dedupEntry); }
                                        }
                                    }
                                    else { resp = Dispatch(req, 0); if (action == "shutdown") closeAfter = true; }
                                }
                            }
                        }
                        catch (AgentException aex) { resp = MakeFail(aex.ErrorCode, aex.Message); if (aex.ErrorCode == "request_too_large" || !keepAlive || !sessionAuthed) closeAfter = true; }
                        catch (TimeoutException tex) { resp = MakeFail("read_timeout", tex.Message); closeAfter = true; }
                        catch (InvalidDataException idex) { resp = MakeFail("truncated_request", idex.Message); closeAfter = true; }
                        catch (Exception ex) { resp = MakeFail("internal_error", ex.Message); if (!keepAlive || !sessionAuthed) closeAfter = true; }
                        if (rawJsonToWrite != null) WriteRawJsonLine(ns, rawJsonToWrite);
                        else if (resp != null) WriteRawJsonLine(ns, SerializeResponse(json, resp));
                        if (closeAfter || (!keepAlive && action != "auth_challenge")) break;
                    }
                }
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
                if (me == null) throw new InvalidOperationException("No user SID");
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
                    throw new UnauthorizedAccessException("Reparse point: " + cur);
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

        private static string ToHex(byte[] buf, int count)
        {
            return BitConverter.ToString(buf, 0, count).Replace("-", "").ToLowerInvariant();
        }

        private static string RandHex(int nBytes)
        {
            byte[] buf = new byte[nBytes];
            using (RandomNumberGenerator rng = RandomNumberGenerator.Create()) rng.GetBytes(buf);
            return ToHex(buf, nBytes);
        }

        private static string ComputeHmacHex(byte[] key, string message)
        {
            using (HMACSHA256 hmac = new HMACSHA256(key))
            {
                byte[] digest = hmac.ComputeHash(Utf8NoBom.GetBytes(message));
                return ToHex(digest, digest.Length);
            }
        }

        private static string SerializeResponse(JavaScriptSerializer json, Dictionary<string, object> resp)
        {
            try { return json.Serialize(resp); }
            catch (Exception ex)
            {
                return json.Serialize(new Dictionary<string, object>
                {
                    { "ok", false }, { "error_code", "internal_error" },
                    { "error", "Serialize: " + ex.Message }
                });
            }
        }

        private static void WriteRawJsonLine(NetworkStream ns, string outJson)
        {
            byte[] outBytes = Utf8NoBom.GetBytes(outJson + "\n");
            ns.Write(outBytes, 0, outBytes.Length);
        }

        private static string MarkDeduplicatedJson(string cachedJson)
        {
            if (string.IsNullOrEmpty(cachedJson)) return cachedJson;
            string s = cachedJson.Trim();
            if (s.Length >= 2 && s[0] == '{' && s[s.Length - 1] == '}')
                return s.Substring(0, s.Length - 1) + ",\"deduplicated\":true}";
            return s;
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
                if (hDesk != IntPtr.Zero) Win32.CloseDesktop(hDesk);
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
            List<MonitorEntry> mons = Win32.EnumerateMonitors();
            for (int i = 0; i < mons.Count; i++)
                if (mons[i].Primary && mons[i].Bounds.Width > 0 && mons[i].Bounds.Height > 0) { bounds = mons[i].Bounds; return true; }
            for (int i = 0; i < mons.Count; i++)
                if (mons[i].Bounds.Width > 0 && mons[i].Bounds.Height > 0) { bounds = mons[i].Bounds; return true; }
            Rectangle vs = Win32.GetVirtualScreenBounds();
            if (vs.Width > 0 && vs.Height > 0) { bounds = vs; return true; }
            bounds = Rectangle.Empty;
            return false;
        }

        private static int CompareMon(MonitorEntry a, MonitorEntry b)
        {
            int c;
            if ((c = a.Bounds.X.CompareTo(b.Bounds.X)) != 0) return c;
            if ((c = a.Bounds.Y.CompareTo(b.Bounds.Y)) != 0) return c;
            if ((c = a.Bounds.Width.CompareTo(b.Bounds.Width)) != 0) return c;
            if ((c = a.Bounds.Height.CompareTo(b.Bounds.Height)) != 0) return c;
            if ((c = (a.Primary ? -1 : 0).CompareTo(b.Primary ? -1 : 0)) != 0) return c;
            if ((c = a.DpiX.CompareTo(b.DpiX)) != 0) return c;
            return a.DpiY.CompareTo(b.DpiY);
        }

        private static string ComputeLayoutHash()
        {
            Win32.EnsureThreadDpiAware();
            Rectangle vs = Win32.GetVirtualScreenBounds();
            List<MonitorEntry> mons = Win32.EnumerateMonitors();
            mons.Sort(CompareMon);
            StringBuilder sb = new StringBuilder();
            sb.AppendFormat(CultureInfo.InvariantCulture, "vs:{0},{1},{2},{3}|", vs.X, vs.Y, vs.Width, vs.Height);
            for (int i = 0; i < mons.Count; i++)
            {
                if (i > 0) sb.Append(';');
                MonitorEntry m = mons[i];
                sb.AppendFormat(CultureInfo.InvariantCulture, "m:{0},{1},{2},{3},{4},{5},{6}", m.Bounds.X, m.Bounds.Y, m.Bounds.Width, m.Bounds.Height, m.Primary ? 1 : 0, (int)m.DpiX, (int)m.DpiY);
            }
            using (SHA256 sha = SHA256.Create())
                return ToHex(sha.ComputeHash(Utf8NoBom.GetBytes(sb.ToString())), 6);
        }

        private static List<Dictionary<string, object>> GetMonitors()
        {
            List<MonitorEntry> mons = Win32.EnumerateMonitors();
            var list = new List<Dictionary<string, object>>(mons.Count);
            for (int i = 0; i < mons.Count; i++)
            {
                MonitorEntry m = mons[i];
                Rectangle b = m.Bounds;
                list.Add(new Dictionary<string, object>
                {
                    {"index", i}, {"primary", m.Primary},
                    {"x", b.X}, {"y", b.Y}, {"width", b.Width}, {"height", b.Height},
                    {"dpi_x", (int)m.DpiX}, {"dpi_y", (int)m.DpiY}, {"device", m.DeviceName}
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
                {"active_hwnd", hwnd.ToInt64()},
                {"active_maximized", hwnd != IntPtr.Zero && Win32.IsZoomed(hwnd)},
                {"active_window_on_current_desktop", StaWorker.IsWindowOnCurrentDesktop(hwnd)}
            };
            if (hwnd != IntPtr.Zero)
            {
                IntPtr popup = Win32.GetWindow(hwnd, Win32.GW_ENABLEDPOPUP);
                if (popup != IntPtr.Zero && popup != hwnd && Win32.IsWindowVisible(popup))
                    info["modal_popup"] = new Dictionary<string, object> { { "title", Win32.GetWindowTitle(popup) }, { "hwnd", popup.ToInt64() } };
            }
            Win32.GUITHREADINFO gti = new Win32.GUITHREADINFO();
            gti.cbSize = (uint)Marshal.SizeOf(typeof(Win32.GUITHREADINFO));
            if (Win32.GetGUIThreadInfo(0u, ref gti))
            {
                info["in_menu_mode"] = (gti.flags & 0x0004u) != 0u;
                info["in_popup_menu"] = (gti.flags & 0x0010u) != 0u;
                if (gti.hwndMenuOwner != IntPtr.Zero && Win32.IsWindow(gti.hwndMenuOwner))
                    info["menu_owner_hwnd"] = gti.hwndMenuOwner.ToInt64();
                if (gti.hwndFocus != IntPtr.Zero && Win32.IsWindow(gti.hwndFocus))
                    info["focused_control_hwnd"] = gti.hwndFocus.ToInt64();
                if (gti.hwndCaret != IntPtr.Zero && Win32.IsWindow(gti.hwndCaret) && Win32.IsWindowVisible(gti.hwndCaret))
                {
                    int cw = gti.rcCaret.Right - gti.rcCaret.Left;
                    int ch = gti.rcCaret.Bottom - gti.rcCaret.Top;
                    if (cw >= 0 && ch > 0)
                    {
                        Win32.POINT cPt; cPt.X = gti.rcCaret.Left; cPt.Y = gti.rcCaret.Top;
                        if (Win32.ClientToScreen(gti.hwndCaret, ref cPt))
                        {
                            info["caret_rect"] = new int[] { cPt.X, cPt.Y, Math.Max(1, cw), ch };
                            info["caret_blinking"] = (gti.flags & 0x0001u) != 0u;
                        }
                    }
                }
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
            if (arr == null || arr.Count != 4) { parseError = "Invalid " + key; return false; }
            try
            {
                int rx = Convert.ToInt32(arr[0], CultureInfo.InvariantCulture);
                int ry = Convert.ToInt32(arr[1], CultureInfo.InvariantCulture);
                int rw = Convert.ToInt32(arr[2], CultureInfo.InvariantCulture);
                int rh = Convert.ToInt32(arr[3], CultureInfo.InvariantCulture);
                if (rw <= 0 || rh <= 0) { parseError = "Invalid " + key; return false; }
                rect = new Rectangle(rx, ry, rw, rh);
                return true;
            }
            catch (Exception) { parseError = "Invalid " + key; return false; }
        }

        private static Rectangle ResolveCaptureBounds(int monitorIndex, bool virtualScreen, bool activeWindow, Rectangle? region)
        {
            Win32.EnsureThreadDpiAware();
            Rectangle vs = Win32.GetVirtualScreenBounds();
            if (region.HasValue)
            {
                Rectangle clipped = Rectangle.Intersect(region.Value, vs);
                if (clipped.Width <= 0 || clipped.Height <= 0)
                    throw new AgentException("invalid_region", "Invalid region", 0, 0);
                return clipped;
            }
            if (activeWindow)
            {
                IntPtr fg = Win32.GetForegroundWindow();
                Rectangle wr;
                if (fg == IntPtr.Zero || Win32.IsIconic(fg) || !Win32.TryGetWindowRect(fg, out wr))
                    throw new AgentException("invalid_window_rect", "Invalid window rect", 0, 0);
                Rectangle clipped = Rectangle.Intersect(wr, vs);
                if (clipped.Width <= 0 || clipped.Height <= 0)
                    throw new AgentException("invalid_window_rect", "Invalid window rect", 0, 0);
                return clipped;
            }
            if (virtualScreen)
            {
                if (vs.Width <= 0 || vs.Height <= 0) throw new AgentException("invalid_monitor", "No monitors", monitorIndex, 0);
                return vs;
            }
            if (monitorIndex == -1)
            {
                Rectangle pb;
                if (!TryGetPrimaryBounds(out pb)) throw new AgentException("invalid_monitor", "No monitors", -1, 0);
                return pb;
            }
            List<MonitorEntry> mons = Win32.EnumerateMonitors();
            if (monitorIndex < 0 || monitorIndex >= mons.Count)
                throw new AgentException("invalid_monitor", "Invalid monitor", monitorIndex, mons.Count);
            return mons[monitorIndex].Bounds;
        }

        private static string ComputeFrameHash(DibSurface surf)
        {
            Win32.GdiFlush();
            int w = surf.Width;
            int h = surf.Height;
            int total = surf.Stride * h;
            byte[] buf = surf.HashBuf;
            Marshal.Copy(surf.Bits, buf, 0, total);
            ulong hash = 14695981039346656037UL;
            hash ^= (uint)w; hash *= 1099511628211UL;
            hash ^= (uint)h; hash *= 1099511628211UL;
            int end8 = total - 7;
            int i = 0;
            for (; i < end8; i += 8)
            {
                ulong p0 = ((ulong)buf[i + 2] << 16) | ((ulong)buf[i + 1] << 8) | buf[i];
                ulong p1 = ((ulong)buf[i + 6] << 16) | ((ulong)buf[i + 5] << 8) | buf[i + 4];
                hash ^= (p0 | (p1 << 24));
                hash *= 1099511628211UL;
            }
            for (; i + 3 < total; i += 4)
            {
                ulong p = ((ulong)buf[i + 2] << 16) | ((ulong)buf[i + 1] << 8) | buf[i];
                hash ^= p;
                hash *= 1099511628211UL;
            }
            hash ^= (hash >> 33);
            hash *= 0xff51afd7ed558ccdUL;
            hash ^= (hash >> 33);
            return hash.ToString("x16", CultureInfo.InvariantCulture);
        }

        private static bool BlitSurface(IntPtr dstHdc, int outW, int outH, IntPtr srcHdc, int sx, int sy, int sw, int sh)
        {
            if (outW == sw && outH == sh)
                return Win32.BitBlt(dstHdc, 0, 0, outW, outH, srcHdc, sx, sy, 0x00CC0020u /* SRCCOPY */);
            Win32.SetStretchBltMode(dstHdc, Win32.STRETCH_HALFTONE);
            Win32.SetBrushOrgEx(dstHdc, 0, 0, IntPtr.Zero);
            return Win32.StretchBlt(dstHdc, 0, 0, outW, outH, srcHdc, sx, sy, sw, sh, 0x00CC0020u /* SRCCOPY */);
        }

        private static void CaptureScreenToSurface(Rectangle b, int outW, int outH, DibSurface dst)
        {
            dst.Ensure(outW, outH);
            IntPtr screenDc = Win32.GetDC(IntPtr.Zero);
            if (screenDc == IntPtr.Zero) throw new AgentException("capture_failed", "Capture failed", 0, 0);
            try
            {
                if (!BlitSurface(dst.Hdc, outW, outH, screenDc, b.X, b.Y, b.Width, b.Height))
                    throw new AgentException("capture_failed", "Capture failed", 0, 0);
                Win32.GdiFlush();
            }
            finally { Win32.ReleaseDC(IntPtr.Zero, screenDc); }
        }

        private static void CalcScaledSize(int w, int h, int maxW, out int outW, out int outH)
        {
            outW = w; outH = h;
            if (maxW >= 64 && w > maxW) { outW = maxW; outH = Math.Max(1, (int)Math.Round(h * (maxW / (double)w))); }
        }

        private static string CaptureQuickFrameHash(int mon, bool virt, bool actWin, Rectangle? region, int maxW)
        {
            lock (_captureLock)
            {
                Rectangle b = ResolveCaptureBounds(mon, virt, actWin, region);
                int outW, outH;
                CalcScaledSize(b.Width, b.Height, maxW, out outW, out outH);
                CaptureScreenToSurface(b, outW, outH, _capSurface);
                return ComputeFrameHash(_capSurface);
            }
        }

        private static List<Dictionary<string, object>> AnnotateBitmapWithUia(
            Bitmap outBmp, Rectangle bounds, double sx, double sy,
            List<Dictionary<string, object>> uiaElems, IntPtr fgHwnd, string layoutHash, bool updateCache, out string annotId)
        {
            annotId = RandHex(4);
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
            using (Pen haloPen = new Pen(Color.FromArgb(-16777216), 1f))
            {
                g.SmoothingMode = SmoothingMode.HighSpeed;
                g.TextRenderingHint = System.Drawing.Text.TextRenderingHint.AntiAliasGridFit;

                int nextIdx = 0;
                for (int i = 0; i < uiaElems.Count; i++)
                {
                    Dictionary<string, object> el = uiaElems[i];
                    int[] r = el["rect"] as int[];
                    if (r == null || r.Length < 4) continue;
                    Rectangle inter = Rectangle.Intersect(new Rectangle(r[0], r[1], r[2], r[3]), bounds);
                    if (inter.Width < 4 || inter.Height < 4) continue;

                    string rl = "|" + GetStr(el, "role", "").ToLowerInvariant() + "|";
                    if (rl == "|document|" && inter.Width > bounds.Width * 0.85 && inter.Height > bounds.Height * 0.85)
                        continue;

                    int idx = ++nextIdx;
                    var copy = new Dictionary<string, object>(el);
                    copy["index"] = idx;
                    indexed.Add(copy);
                    byIndex[idx] = copy;

                    int dx = Math.Max(0, Math.Min(outW - 2, (int)Math.Round((inter.X - bounds.X) / sx)));
                    int dy = Math.Max(0, Math.Min(outH - 2, (int)Math.Round((inter.Y - bounds.Y) / sy)));
                    int dw = Math.Max(4, Math.Min(outW - dx - 1, (int)Math.Round(inter.Width / sx)));
                    int dh = Math.Max(4, Math.Min(outH - dy - 1, (int)Math.Round(inter.Height / sy)));

                    Color col = Color.FromArgb(unchecked((int)0xFF000000u) | (
                        "|button|splitbutton|".IndexOf(rl, StringComparison.Ordinal) >= 0 ? 0xE53935
                        : "|edit|combobox|document|".IndexOf(rl, StringComparison.Ordinal) >= 0 ? 0x1E88E5
                        : "|hyperlink|menuitem|tabitem|".IndexOf(rl, StringComparison.Ordinal) >= 0 ? 0x2E7D32
                        : "|checkbox|radiobutton|slider|spinner|".IndexOf(rl, StringComparison.Ordinal) >= 0 ? 0xF57C00 : 0x8E24AA));
                    using (Pen boxPen = new Pen(col, 2f))
                    using (SolidBrush badgeBg = new SolidBrush(col))
                    {
                        g.DrawRectangle(boxPen, dx, dy, dw, dh);
                        string lbl = idx.ToString(CultureInfo.InvariantCulture);
                        SizeF sz = g.MeasureString(lbl, badgeFont);
                        int bw = (int)Math.Ceiling(sz.Width) + 4;
                        int bh = (int)Math.Ceiling(sz.Height);
                        int ix = (dw >= bw + 6) ? 3 : ((dw >= bw + 4) ? 2 : 0);
                        int iy = (dh >= bh + 6) ? 3 : ((dh >= bh + 4) ? 2 : 0);
                        int bx = Math.Max(1, Math.Min(outW - bw - 2, dx + ix));
                        int by = Math.Max(1, Math.Min(outH - bh - 2, dy + iy));
                        g.DrawRectangle(haloPen, bx - 1, by - 1, bw + 2, bh + 2);
                        g.FillRectangle(badgeBg, bx, by, bw, bh);
                        g.DrawRectangle(whitePen, bx, by, bw, bh);
                        g.DrawString(lbl, badgeFont, whiteBrush, bx + 2, by);
                    }
                }
            }

            if (updateCache)
            {
                lock (_annotationLock)
                {
                    _annotId = annotId; _annotHwnd = fgHwnd; _annotLayout = layoutHash; _annotTime = DateTime.UtcNow; _annotMap = byIndex;
                }
            }
            return indexed;
        }

        private static Regex CompileTitleRegex(string pattern)
        {
            if (string.IsNullOrEmpty(pattern)) return null;
            if (pattern.Length > 512)
                throw new AgentException("invalid_argument", "title_regex too long", 0, 0);
            try { return new Regex(pattern, RegexOptions.IgnoreCase, TimeSpan.FromMilliseconds(200)); }
            catch (ArgumentException ex)
            {
                throw new AgentException("invalid_argument", "Invalid regex: " + ex.Message, 0, 0);
            }
        }

        private static WindowSelector ParseWindowSelector(Dictionary<string, object> req, string queryKey, bool allowDictOnQueryKey)
        {
            var sel = new WindowSelector();
            Dictionary<string, object> sub = null;
            object rawQ;
            if (!string.IsNullOrEmpty(queryKey) && req != null && req.TryGetValue(queryKey, out rawQ) && rawQ != null)
            {
                if (allowDictOnQueryKey && rawQ is Dictionary<string, object>)
                    sub = (Dictionary<string, object>)rawQ;
                else
                    sel.Query = rawQ.ToString().Trim();
            }
            if (sub != null)
            {
                sel.Query = GetStr(sub, "query", "").Trim();
                sel.Process = GetStr(sub, "process", "").Trim();
                sel.ExcludeTitle = GetStr(sub, "exclude_title", "").Trim();
                sel.Hwnd = GetLong(sub, "hwnd", 0L);
                string subRx = GetStr(sub, "title_regex", "").Trim();
                if (!string.IsNullOrEmpty(subRx)) sel.TitleRegex = CompileTitleRegex(subRx);
            }
            string topProc = GetStr(req, "process", "").Trim();
            if (!string.IsNullOrEmpty(topProc)) sel.Process = topProc;
            string topExcl = GetStr(req, "exclude_title", "").Trim();
            if (!string.IsNullOrEmpty(topExcl)) sel.ExcludeTitle = topExcl;
            long topHwnd = GetLong(req, "hwnd", 0L);
            if (topHwnd < 0L || sel.Hwnd < 0L)
                throw new AgentException("invalid_argument", "hwnd must be >= 0", 0, 0);
            if (topHwnd > 0L) sel.Hwnd = topHwnd;
            string topRx = GetStr(req, "title_regex", "").Trim();
            if (!string.IsNullOrEmpty(topRx)) sel.TitleRegex = CompileTitleRegex(topRx);
            return sel;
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
            bool isShotAction = (GetStr(req, "action", "") == "shot");
            WindowSelector winSel = isShotAction ? ParseWindowSelector(req, "window", true) : null;
            string ifChangedFrom = GetStr(req, "if_changed_from", "").Trim();
            bool annotate = GetBool(req, "annotate") || GetBool(req, "shot_annotate");

            WindowInfo bgWin = null;
            if (winSel != null && winSel.HasPositiveFilter)
            {
                List<WindowInfo> matchedWins = Win32.EnumerateTopLevelWindows(winSel, 0, false);
                if (matchedWins.Count == 0)
                    throw new AgentException("window_not_found", "Window not found", 0, 0);
                bgWin = matchedWins[0];
                foreach (WindowInfo cand in matchedWins)
                {
                    if (!cand.Cloaked && StaWorker.IsWindowOnCurrentDesktop(cand.Hwnd)) { bgWin = cand; break; }
                }
                if (Win32.IsIconic(bgWin.Hwnd))
                    throw new AgentException("window_minimized", "Window minimized", 0, 0);
                if (Win32.IsHungAppWindow(bgWin.Hwnd))
                    throw new AgentException("target_hung", "Target hung", 0, 0);
            }
            else if (winSel != null && !string.IsNullOrEmpty(winSel.ExcludeTitle))
            {
                throw new AgentException("invalid_argument", "exclude_title needs selector", 0, 0);
            }

            List<Dictionary<string, object>> uiaForAnnotate = null;
            IntPtr targetHwndForAnnotate = IntPtr.Zero;
            if (annotate)
            {
                targetHwndForAnnotate = (bgWin != null) ? bgWin.Hwnd : Win32.GetForegroundWindow();
                bool tmpTrunc, tmpTimedOut;
                uiaForAnnotate = GetUiaElements(targetHwndForAnnotate, GetInt(req, "annotate_max", 60), GetInt(req, "annotate_depth", 8), GetInt(req, "annotate_timeout_ms", 2000), out tmpTrunc, out tmpTimedOut);
            }

            lock (_captureLock)
            {
                Rectangle b;
                int outW, outH;
                DibSurface targetSurf = _capSurface;

                if (bgWin != null)
                {
                    Win32.EnsureThreadDpiAware();
                    Win32.RECT rawWr;
                    if (!Win32.GetWindowRect(bgWin.Hwnd, out rawWr) || rawWr.Right <= rawWr.Left || rawWr.Bottom <= rawWr.Top)
                        throw new AgentException("invalid_window_rect", "Invalid window rect", 0, 0);
                    int ww = rawWr.Right - rawWr.Left;
                    int wh = rawWr.Bottom - rawWr.Top;
                    b = new Rectangle(rawWr.Left, rawWr.Top, ww, wh);
                    _winSurface.Ensure(ww, wh);
                    bool printed = Win32.PrintWindow(bgWin.Hwnd, _winSurface.Hdc, Win32.PW_RENDERFULLCONTENT);
                    if (!printed) printed = Win32.PrintWindow(bgWin.Hwnd, _winSurface.Hdc, 0u);
                    if (!printed)
                        throw new AgentException("capture_failed", "PrintWindow failed", 0, 0);

                    CalcScaledSize(ww, wh, maxWidth, out outW, out outH);
                    if (outW != ww || outH != wh)
                    {
                        _capSurface.Ensure(outW, outH);
                        BlitSurface(_capSurface.Hdc, outW, outH, _winSurface.Hdc, 0, 0, ww, wh);
                        targetSurf = _capSurface;
                    }
                    else
                    {
                        targetSurf = _winSurface;
                    }
                    resp["captured_window"] = new Dictionary<string, object>
                    {
                        {"process", bgWin.ProcessName}, {"pid", (int)bgWin.Pid}, {"title", bgWin.Title},
                        {"hwnd", bgWin.Hwnd.ToInt64()}, {"background", true}
                    };
                }
                else
                {
                    b = ResolveCaptureBounds(monitorIndex, virtualScreen, activeWindow, region);
                    CalcScaledSize(b.Width, b.Height, maxWidth, out outW, out outH);
                    CaptureScreenToSurface(b, outW, outH, _capSurface);
                    targetSurf = _capSurface;
                }

                string frameHash = ComputeFrameHash(targetSurf);
                resp["frame_hash"] = frameHash;
                if (!string.IsNullOrEmpty(ifChangedFrom) && string.Equals(frameHash, ifChangedFrom, StringComparison.OrdinalIgnoreCase))
                {
                    resp["unchanged"] = true;
                    return;
                }

                double sx = b.Width / (double)outW;
                double sy = b.Height / (double)outH;
                using (Bitmap outBmp = new Bitmap(outW, outH, targetSurf.Stride, PixelFormat.Format32bppRgb, targetSurf.Bits))
                {
                    if (annotate && uiaForAnnotate != null)
                    {
                        bool cacheAnnot = (bgWin == null || bgWin.Hwnd == Win32.GetForegroundWindow());
                        string annotationId;
                        List<Dictionary<string, object>> elems = AnnotateBitmapWithUia(outBmp, b, sx, sy, uiaForAnnotate, targetHwndForAnnotate, ComputeLayoutHash(), cacheAnnot, out annotationId);
                        resp["annotated"] = true;
                        if (cacheAnnot) resp["annotation_id"] = annotationId;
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
            }
        }

        private static string TruncateSafe(string s, int maxLen)
        {
            if (string.IsNullOrEmpty(s) || s.Length <= maxLen) return s;
            if (maxLen > 0 && char.IsHighSurrogate(s[maxLen - 1])) maxLen--;
            return s.Substring(0, maxLen);
        }

        private sealed class UiaComNode
        {
            public IUIAutomationElement El;
            public int Depth;
            public bool Cached;
        }

        private sealed class UiaWalkJob
        {
            public IntPtr Hwnd;
            public List<IntPtr> PopupHwnds;
            public int MaxItems, MaxDepth, TimeoutMs, CancelFlag;
            public readonly object ResLock = new object();
            public readonly List<Dictionary<string, object>> Results = new List<Dictionary<string, object>>();
            public bool Truncated, TimedOut;
            public readonly ManualResetEventSlim Done = new ManualResetEventSlim(false);
        }

        internal static void ReleaseComSafe(object obj)
        {
            if (obj != null)
            {
                try { if (Marshal.IsComObject(obj)) Marshal.ReleaseComObject(obj); }
                catch (Exception) { }
            }
        }

        private static bool TryGetComCachedProp(IUIAutomation2 uia, IUIAutomationElement el, int propId, out object val)
        {
            val = null;
            try
            {
                object raw;
                if (el.GetCachedPropertyValueEx(propId, 1, out raw) != 0 || raw == null) return false;
                int isNs;
                if (uia.CheckNotSupported(raw, out isNs) == 0 && isNs != 0) return false;
                val = raw;
                return true;
            }
            catch (Exception) { return false; }
        }

        private static bool IsUiaExpired(UiaWalkJob job, Stopwatch uiaSw)
        {
            if (Interlocked.CompareExchange(ref job.CancelFlag, 0, 0) != 0 || uiaSw.ElapsedMilliseconds >= job.TimeoutMs)
            {
                job.TimedOut = true; job.Truncated = true;
                return true;
            }
            return false;
        }

        private static string GetComStr(IUIAutomation2 uia, IUIAutomationElement el, int propId, string defVal)
        {
            object o;
            return TryGetComCachedProp(uia, el, propId, out o) ? (o.ToString() ?? "").Trim() : defVal;
        }

        private static bool GetComBool(IUIAutomation2 uia, IUIAutomationElement el, int propId, bool defVal)
        {
            object o;
            return (TryGetComCachedProp(uia, el, propId, out o) && (o is bool)) ? (bool)o : defVal;
        }

        private static bool TryRunUiaWalkCom(UiaWalkJob job, Stopwatch uiaSw)
        {
            object rawUia = null;
            IUIAutomation2 uia = null;
            IUIAutomationCacheRequest cr = null;
            IUIAutomationCondition ctrlCond = null;
            var queue = new Queue<UiaComNode>();

            try
            {
                Type t = Type.GetTypeFromCLSID(Win32.ClsidCUIAutomation8);
                if (t == null) return false;
                rawUia = Activator.CreateInstance(t);
                uia = rawUia as IUIAutomation2;
                if (uia == null) return false;

                uint rpcTo = (uint)Math.Max(200, Math.Min(500, job.TimeoutMs));
                uia.put_ConnectionTimeout(rpcTo);
                uia.put_TransactionTimeout(rpcTo);

                if (uia.CreateCacheRequest(out cr) != 0 || cr == null) return false;
                if (uia.get_ControlViewCondition(out ctrlCond) != 0 || ctrlCond == null) return false;

                cr.put_TreeScope(3); // TreeScope_Element | TreeScope_Children (never Subtree)
                cr.put_TreeFilter(ctrlCond);
                cr.put_AutomationElementMode(1);
                int[] propIds = new int[] { 30000, 30001, 30003, 30005, 30006, 30007, 30010, 30011, 30019, 30022, 30045 };
                for (int i = 0; i < propIds.Length; i++) cr.AddProperty(propIds[i]);

                var seenIds = new HashSet<string>();
                if (job.PopupHwnds != null)
                {
                    for (int pi = 0; pi < job.PopupHwnds.Count; pi++)
                    {
                        if (IsUiaExpired(job, uiaSw)) break;
                        IntPtr pHwnd = job.PopupHwnds[pi];
                        if (pHwnd == IntPtr.Zero || Win32.IsHungAppWindow(pHwnd)) continue;
                        IUIAutomationElement pRoot;
                        if (uia.ElementFromHandleBuildCache(pHwnd, cr, out pRoot) == 0 && pRoot != null)
                            queue.Enqueue(new UiaComNode { El = pRoot, Depth = 0, Cached = true });
                    }
                }

                IUIAutomationElement root;
                int rootHr = uia.ElementFromHandleBuildCache(job.Hwnd, cr, out root);
                if (rootHr == 0 && root != null)
                {
                    queue.Enqueue(new UiaComNode { El = root, Depth = 0, Cached = true });
                }
                else if (queue.Count == 0)
                {
                    if (rootHr == unchecked((int)0x80131505) || uiaSw.ElapsedMilliseconds >= rpcTo - 30) { job.TimedOut = true; job.Truncated = true; }
                    return true;
                }
                int visited = 0;

                while (queue.Count > 0 && visited < 800)
                {
                    int curCount;
                    lock (job.ResLock) { curCount = job.Results.Count; }
                    if (curCount >= job.MaxItems) { job.Truncated = true; break; }
                    if (IsUiaExpired(job, uiaSw)) break;

                    UiaComNode item = queue.Dequeue();
                    IUIAutomationElement el = item.El;
                    int depth = item.Depth;
                    bool childrenCached = item.Cached;
                    visited++;
                    int ctId = 0;
                    bool skipNode = false;

                    try
                    {
                        object ridObj;
                        if (TryGetComCachedProp(uia, el, 30000, out ridObj))
                        {
                            int[] rid = ridObj as int[];
                            if (rid != null && rid.Length > 0)
                            {
                                string ridKey = string.Join(".", rid);
                                if (!seenIds.Add(ridKey)) skipNode = true;
                            }
                        }

                        if (!skipNode)
                        {
                            object ctObj;
                            if (TryGetComCachedProp(uia, el, 30003, out ctObj))
                                ctId = Convert.ToInt32(ctObj, CultureInfo.InvariantCulture);

                            string roleName;
                            if (InteractiveControlTypeIds.TryGetValue(ctId, out roleName))
                            {
                                bool isOffscreen = GetComBool(uia, el, 30022, false);
                                object rectObj;
                                double[] rArr = TryGetComCachedProp(uia, el, 30001, out rectObj) ? (rectObj as double[]) : null;
                                double rSum = (rArr != null && rArr.Length >= 4) ? (rArr[0] + rArr[1] + rArr[2] + rArr[3]) : double.NaN;
                                if (!isOffscreen && !double.IsNaN(rSum) && !double.IsInfinity(rSum) && rArr[2] >= 4.0 && rArr[3] >= 4.0)
                                {
                                    string name = GetComStr(uia, el, 30005, "");
                                    string aid = GetComStr(uia, el, 30011, "");
                                    if (name.Length > 0 || aid.Length > 0 || ctId == 50004)
                                    {
                                        bool isEnabled = GetComBool(uia, el, 30010, true);
                                        bool isPassword = GetComBool(uia, el, 30019, false);
                                        string valStr = null;
                                        if (!isPassword) valStr = GetComStr(uia, el, 30045, null);
                                        string sName = TruncateSafe(name, 120);
                                        var entry = new Dictionary<string, object>
                                        {
                                            {"role", roleName}, {"name", sName}, {"id", aid}, {"enabled", isEnabled},
                                            {"rect", new int[] { (int)rArr[0], (int)rArr[1], (int)rArr[2], (int)rArr[3] }},
                                            {"center", new int[] { (int)Math.Round(rArr[0] + rArr[2] / 2.0), (int)Math.Round(rArr[1] + rArr[3] / 2.0) }}
                                        };
                                        if (!string.IsNullOrEmpty(valStr) && !string.Equals(valStr, sName, StringComparison.Ordinal))
                                            entry["value"] = TruncateSafe(valStr, 80);
                                        string accKey = GetComStr(uia, el, 30006, null);
                                        string acsKey = GetComStr(uia, el, 30007, null);
                                        if (!string.IsNullOrEmpty(accKey)) entry["accelerator_key"] = TruncateSafe(accKey, 40);
                                        if (!string.IsNullOrEmpty(acsKey)) entry["access_key"] = TruncateSafe(acsKey, 40);
                                        lock (job.ResLock)
                                        {
                                            if (job.Results.Count < job.MaxItems) { entry["index"] = job.Results.Count + 1; job.Results.Add(entry); }
                                        }
                                    }
                                }
                            }
                        }

                        if (!skipNode && depth < job.MaxDepth && !LeafControlTypeIds.Contains(ctId) && !IsUiaExpired(job, uiaSw))
                        {
                            IUIAutomationElement srcEl = el;
                            IUIAutomationElement updatedEl = null;
                            IUIAutomationElementArray kids = null;
                            try
                            {
                                if (!childrenCached)
                                {
                                    int updHr = el.BuildUpdatedCache(cr, out updatedEl);
                                    if (updHr == unchecked((int)0x80131505)) { job.TimedOut = true; job.Truncated = true; }
                                    srcEl = (updHr == 0) ? updatedEl : null;
                                }
                                if (srcEl != null && srcEl.GetCachedChildren(out kids) == 0 && kids != null)
                                {
                                    int kLen;
                                    if (kids.get_Length(out kLen) == 0 && kLen > 0)
                                    {
                                        int lim = Math.Min(kLen, 80);
                                        if (kLen > 80) job.Truncated = true;
                                        for (int k = 0; k < lim; k++)
                                        {
                                            if (IsUiaExpired(job, uiaSw)) break;
                                            IUIAutomationElement child;
                                            if (kids.GetElement(k, out child) == 0 && child != null)
                                                queue.Enqueue(new UiaComNode { El = child, Depth = depth + 1, Cached = false });
                                        }
                                    }
                                }
                            }
                            catch (Exception) { }
                            finally
                            {
                                ReleaseComSafe(kids);
                                ReleaseComSafe(updatedEl);
                            }
                        }
                    }
                    catch (Exception) { }
                    finally
                    {
                        ReleaseComSafe(el);
                    }
                }
                if (queue.Count > 0) job.Truncated = true;
                return true;
            }
            catch (Exception) { return false; }
            finally
            {
                while (queue.Count > 0) ReleaseComSafe(queue.Dequeue().El);
                ReleaseComSafe(ctrlCond);
                ReleaseComSafe(cr);
                ReleaseComSafe(rawUia);
            }
        }

        private static void RunUiaWalkWorker(object state)
        {
            UiaWalkJob job = (UiaWalkJob)state;
            try
            {
                Win32.EnsureThreadDpiAware();
                Stopwatch uiaSw = Stopwatch.StartNew();
                TryRunUiaWalkCom(job, uiaSw);
            }
            catch (Exception) { }
            finally
            {
                job.Done.Set();
                _uiaGate.Release();
            }
        }

        private static List<Dictionary<string, object>> GetUiaElements(IntPtr targetHwnd, int maxItems, int maxDepth, int timeoutMs, out bool truncated, out bool timedOut)
        {
            truncated = false;
            timedOut = false;
            maxItems = Math.Max(1, Math.Min(300, maxItems));
            maxDepth = Math.Max(1, Math.Min(16, maxDepth));
            timeoutMs = Math.Max(200, Math.Min(10000, timeoutMs));

            IntPtr fgNow = Win32.GetForegroundWindow();
            bool isFgWalk = (targetHwnd == IntPtr.Zero || targetHwnd == fgNow);
            IntPtr hwnd = (targetHwnd != IntPtr.Zero) ? targetHwnd : fgNow;
            if (hwnd == IntPtr.Zero) return new List<Dictionary<string, object>>();
            IntPtr rootHwnd = Win32.GetRootHwnd(hwnd);
            if (Win32.IsHungAppWindow(rootHwnd) || Win32.IsHungAppWindow(hwnd))
                throw new AgentException("target_hung", "Target hung", 0, 0);

            List<IntPtr> popupHwnds = Win32.FindVisiblePopupMenuWindows(rootHwnd, isFgWalk);

            if (!_uiaGate.Wait(Math.Min(timeoutMs, 1000)))
            {
                timedOut = true; truncated = true;
                return new List<Dictionary<string, object>>();
            }

            UiaWalkJob job = new UiaWalkJob { Hwnd = hwnd, PopupHwnds = popupHwnds, MaxItems = maxItems, MaxDepth = maxDepth, TimeoutMs = timeoutMs };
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
            { errCode = "stale_element"; errMsg = "Stale annotation"; return false; }
            if (!string.IsNullOrEmpty(expectedAnnotationId) && !string.Equals(expectedAnnotationId.Trim(), aid, StringComparison.OrdinalIgnoreCase))
            { errCode = "stale_element"; errMsg = "Stale annotation"; return false; }
            if (ahwnd != IntPtr.Zero && Win32.GetForegroundWindow() != ahwnd)
            { errCode = "stale_element"; errMsg = "Window changed"; return false; }
            if (!string.Equals(ComputeLayoutHash(), alayout, StringComparison.OrdinalIgnoreCase))
            { errCode = "stale_layout"; errMsg = "Layout changed"; return false; }
            if (!amap.TryGetValue(uiaIndex, out matched) || matched == null)
            { errCode = "element_not_found"; errMsg = "Element not found: " + uiaIndex; return false; }
            return true;
        }

        private static bool TryComputeCenterFromElement(Dictionary<string, object> el, out int cx, out int cy)
        {
            cx = 0; cy = 0;
            if (el == null) return false;
            object rectObj;
            if (el.TryGetValue("rect", out rectObj))
            {
                int[] r = rectObj as int[];
                if (r != null && r.Length >= 4 && r[2] > 0 && r[3] > 0)
                {
                    cx = (int)Math.Round(r[0] + r[2] / 2.0);
                    cy = (int)Math.Round(r[1] + r[3] / 2.0);
                    return true;
                }
            }
            object centerObj;
            if (el.TryGetValue("center", out centerObj))
            {
                int[] c = centerObj as int[];
                if (c != null && c.Length >= 2)
                {
                    cx = c[0]; cy = c[1];
                    return true;
                }
            }
            return false;
        }

        internal static string NormalizeProcessName(string name)
        {
            string s = (name ?? "").Trim();
            if (s.EndsWith(".exe", StringComparison.OrdinalIgnoreCase) && s.Length > 4)
                s = s.Substring(0, s.Length - 4);
            return s;
        }

        private static bool VerifyTargetExpectations(IntPtr rootHwnd, IntPtr rawHwnd, uint hitPid, string hitProc, Dictionary<string, object> req, Dictionary<string, object> resp)
        {
            string expectProc = GetStr(req, "expect_process", "").Trim();
            int expectPid = GetInt(req, "expect_pid", 0);
            long expectHwnd = GetLong(req, "expect_hwnd", 0L);
            if (expectPid < 0 || expectHwnd < 0L)
                throw new AgentException("invalid_argument", "Invalid expect_pid/expect_hwnd", 0, 0);
            if (!string.IsNullOrEmpty(expectProc) &&
                !string.Equals(NormalizeProcessName(hitProc), NormalizeProcessName(expectProc), StringComparison.OrdinalIgnoreCase))
            {
                resp["expected_process"] = expectProc;
                Fail(resp, "wrong_target", "Target mismatch");
                return false;
            }
            if (expectPid > 0 && (int)hitPid != expectPid)
            {
                resp["expected_pid"] = expectPid;
                Fail(resp, "wrong_target", "Target mismatch");
                return false;
            }
            if (expectHwnd > 0L && rootHwnd.ToInt64() != expectHwnd && rawHwnd.ToInt64() != expectHwnd)
            {
                resp["expected_hwnd"] = expectHwnd;
                Fail(resp, "wrong_target", "Target mismatch");
                return false;
            }
            return true;
        }

        private static bool PerformPointHitCheck(int x, int y, Dictionary<string, object> req, Dictionary<string, object> resp)
        {
            Win32.ValidatePointOnMonitor(x, y);
            IntPtr rootHwnd, rawHwnd;
            uint hitPid;
            string hitProc;
            resp["hit"] = Win32.GetHitInfoAtPoint(x, y, out rootHwnd, out rawHwnd, out hitPid, out hitProc);
            return VerifyTargetExpectations(rootHwnd, rawHwnd, hitPid, hitProc, req, resp);
        }

        private static bool CheckExpectProcessOnHwnd(IntPtr hwnd, Dictionary<string, object> req, Dictionary<string, object> resp)
        {
            string expectProc = GetStr(req, "expect_process", "").Trim();
            int expectPid = GetInt(req, "expect_pid", 0);
            long expectHwnd = GetLong(req, "expect_hwnd", 0L);
            if (string.IsNullOrEmpty(expectProc) && expectPid == 0 && expectHwnd == 0L) return true;
            IntPtr root = Win32.GetRootHwnd(hwnd);
            uint hitPid = Win32.GetWindowPid(root);
            string hitProc = Win32.GetProcessNameFast(hitPid, null);
            resp["hit"] = Win32.MakeHitDict(root, hitPid, hitProc);
            return VerifyTargetExpectations(root, hwnd, hitPid, hitProc, req, resp);
        }

        private static bool TryResolveAnnotatedCenter(Dictionary<string, object> req, Dictionary<string, object> resp, out int cx, out int cy)
        {
            cx = 0; cy = 0;
            Dictionary<string, object> el; string ec, em;
            if (!TryResolveAnnotatedElement(GetInt(req, "uia_index", 0), GetStr(req, "annotation_id", ""), out el, out ec, out em))
            { Fail(resp, ec, em); return false; }
            if (!TryComputeCenterFromElement(el, out cx, out cy))
            { Fail(resp, "element_not_found", "Missing center"); return false; }
            resp["matched"] = el;
            return true;
        }

        private static int ClampWait(Dictionary<string, object> req, string key, int defVal)
        {
            return Math.Max(0, Math.Min(15000, GetInt(req, key, defVal)));
        }

        private static bool IsMutatingAction(string action)
        {
            return IsTargetGuardedAction(action) || action == "focus" || action == "batch" || action == "clipboard";
        }

        private static bool IsTargetGuardedAction(string action)
        {
            return action == "click" || action == "click_uia" || action == "drag" ||
                   action == "scroll" || action == "type" || action == "key";
        }

        private static bool CheckMutatingGuardrails(Dictionary<string, object> req, Dictionary<string, object> resp, int sessionId, bool isActiveConsole, Stopwatch sw)
        {
            string expectedLayout = GetStr(req, "expected_layout_hash", "").Trim();
            if (GetBool(req, "require_active_console") && !isActiveConsole)
            {
                Fail(resp, "inactive_session", "Inactive session");
                AttachSession(resp, sessionId, false); resp["exec_ms"] = sw.ElapsedMilliseconds;
                return false;
            }
            if (!string.IsNullOrEmpty(expectedLayout))
            {
                string currentLayout = ComputeLayoutHash();
                if (!string.Equals(expectedLayout, currentLayout, StringComparison.OrdinalIgnoreCase))
                {
                    Fail(resp, "stale_layout", "Layout changed");
                    resp["expected_layout_hash"] = expectedLayout; resp["layout_hash"] = currentLayout;
                    AttachSession(resp, sessionId, isActiveConsole); resp["exec_ms"] = sw.ElapsedMilliseconds;
                    return false;
                }
            }
            return true;
        }

        private static Dictionary<string, object> Dispatch(Dictionary<string, object> req, int batchDepth)
        {
            string action = GetStr(req, "action", "").Trim().ToLowerInvariant();
            req["action"] = action;
            if (action != "batch" && !(action == "click_uia" && batchDepth == 0) && IsMutatingAction(action))
            {
                lock (_inputLock) { return DispatchCore(req, batchDepth, action); }
            }
            return DispatchCore(req, batchDepth, action);
        }

        private static void HandleWaitFor(Dictionary<string, object> req, Dictionary<string, object> resp, Stopwatch sw, int batchDepth)
        {
            string winTitle = GetStr(req, "window_title", "").Trim();
            string activeWin = GetStr(req, "active_window", "").Trim();
            string winClosed = GetStr(req, "window_closed", "").Trim();
            WindowSelector baseSel = ParseWindowSelector(req, null, false);
            bool hasStructWin = baseSel.HasPositiveFilter;
            string uiaText = GetStr(req, "uia_text", "").Trim();
            string roleFilter = GetStr(req, "role", "").Trim();
            bool frameChange = GetBool(req, "frame_change");
            string fromHash = GetStr(req, "from_frame_hash", "").Trim();

            if (string.IsNullOrEmpty(winTitle) && string.IsNullOrEmpty(activeWin) && string.IsNullOrEmpty(winClosed) && !hasStructWin && string.IsNullOrEmpty(uiaText) && !frameChange)
            {
                Fail(resp, "invalid_argument", "Missing wait_for condition");
                return;
            }

            WindowSelector winSel = (!string.IsNullOrEmpty(winTitle) || (hasStructWin && string.IsNullOrEmpty(activeWin) && string.IsNullOrEmpty(winClosed))) ? baseSel.WithQuery(winTitle) : null;
            WindowSelector activeSel = !string.IsNullOrEmpty(activeWin) ? baseSel.WithQuery(activeWin) : null;
            WindowSelector closedSel = !string.IsNullOrEmpty(winClosed) ? baseSel.WithQuery(winClosed) : null;

            Rectangle? waitRegion; string regionErr;
            if (!TryParseRectArray(req, "region", out waitRegion, out regionErr))
            {
                Fail(resp, "invalid_region", regionErr);
                return;
            }

            int maxTo = (batchDepth > 0) ? MAX_BATCH_WAIT_STEP_MS : 30000;
            int timeoutMs = Math.Max(200, Math.Min(maxTo, GetInt(req, "timeout_ms", 5000)));
            int pollMs = Math.Max(50, Math.Min(2000, GetInt(req, "poll_ms", 200)));
            int monIdx = GetInt(req, "monitor", -1);
            bool virtScreen = GetBool(req, "virtual_screen");
            bool capActive = GetBool(req, "capture_active_window");
            int waitMaxW = GetInt(req, "max_width", 0);
            int uiaMax = GetInt(req, "max", 60);
            int uiaDepth = GetInt(req, "depth", 8);

            if (frameChange && string.IsNullOrEmpty(fromHash))
                fromHash = CaptureQuickFrameHash(monIdx, virtScreen, capActive, waitRegion, waitMaxW);

            bool useWinEvents = (winSel != null) || (activeSel != null) || (closedSel != null);
            if (useWinEvents) StaWorker.AcquireWindowEventWaiter();
            try
            {
                while (_running)
                {
                    if (IsLocked()) { resp["locked"] = true; Fail(resp, "locked", "Locked"); return; }

                    long evSeq = useWinEvents ? StaWorker.GetWindowEventSeq() : 0L;
                    bool allMatched = true;
                    bool winCondMatched = true;
                    var matchInfo = new Dictionary<string, object>();

                    if (winSel != null)
                    {
                        List<WindowInfo> wins = Win32.EnumerateTopLevelWindows(winSel, 1, true);
                        if (wins.Count == 0) { allMatched = false; winCondMatched = false; }
                        else matchInfo["window"] = MakeFocusedDict(wins[0], false);
                    }
                    if (allMatched && activeSel != null)
                    {
                        IntPtr fg = Win32.GetForegroundWindow();
                        uint fgPid = Win32.GetWindowPid(fg);
                        string fgTitle = Win32.GetWindowTitle(fg);
                        string fgProc = Win32.GetProcessNameFast(fgPid, null);
                        if (fg == IntPtr.Zero || !activeSel.Matches(fg, fgProc, fgTitle))
                        { allMatched = false; winCondMatched = false; }
                        else { matchInfo["active_window"] = fgTitle; matchInfo["active_process"] = fgProc; matchInfo["active_pid"] = (int)fgPid; matchInfo["active_hwnd"] = fg.ToInt64(); }
                    }
                    if (allMatched && closedSel != null)
                    {
                        if (Win32.EnumerateTopLevelWindows(closedSel, 1, true).Count > 0) { allMatched = false; winCondMatched = false; }
                        else matchInfo["window_closed"] = winClosed;
                    }
                    if (allMatched && !string.IsNullOrEmpty(uiaText))
                    {
                        bool t1, t2;
                        Dictionary<string, object> found = SelectBestUiaMatch(GetUiaElements(IntPtr.Zero, uiaMax, uiaDepth, Math.Max(200, Math.Min(2000, timeoutMs - (int)sw.ElapsedMilliseconds)), out t1, out t2), uiaText, roleFilter);
                        if (found == null) allMatched = false;
                        else matchInfo["uia_element"] = found;
                    }
                    if (allMatched && frameChange)
                    {
                        string curHash = CaptureQuickFrameHash(monIdx, virtScreen, capActive, waitRegion, waitMaxW);
                        if (string.Equals(curHash, fromHash, StringComparison.OrdinalIgnoreCase)) allMatched = false;
                        else { matchInfo["from_frame_hash"] = fromHash; matchInfo["frame_hash"] = curHash; }
                    }

                    if (allMatched)
                    {
                        resp["matched"] = true; resp["elapsed_ms"] = sw.ElapsedMilliseconds; resp["match"] = matchInfo;
                        if (useWinEvents) resp["event_driven"] = true;
                        AttachPostAction(req, resp, batchDepth);
                        return;
                    }

                    long elapsed = sw.ElapsedMilliseconds;
                    if (elapsed >= timeoutMs) break;
                    int sleepMs = (int)Math.Min((long)pollMs, timeoutMs - elapsed);
                    if (sleepMs > 0)
                    {
                        if (useWinEvents && (!winCondMatched || (string.IsNullOrEmpty(uiaText) && !frameChange)))
                            StaWorker.WaitWindowEventChange(evSeq, sleepMs);
                        else
                            Thread.Sleep(sleepMs);
                    }
                }
            }
            finally
            {
                if (useWinEvents) StaWorker.ReleaseWindowEventWaiter();
            }

            Fail(resp, "wait_timeout", "Wait timeout");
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
                resp["auth_v2_required"] = !_allowV1;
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
                Fail(resp, "locked", "Locked");
                AttachSession(resp, sessionId, isActiveConsole); resp["exec_ms"] = sw.ElapsedMilliseconds;
                return resp;
            }

            if (isMutating || action == "wait_for") Win32.SetThreadExecutionState(0x00000003u /* ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED */);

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
                            var wEntry = MakeFocusedDict(w, true);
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
                        resp["elements"] = GetUiaElements(IntPtr.Zero, GetInt(req, "max", 60), GetInt(req, "depth", 8), GetInt(req, "timeout_ms", 2500), out uiaTruncated, out uiaTimedOut);
                        resp["truncated"] = uiaTruncated; resp["timed_out"] = uiaTimedOut; resp["uia_backend"] = "com_uia8"; resp["screen"] = GetScreenInfo();
                        break;

                    case "wait_for":
                        HandleWaitFor(req, resp, sw, batchDepth);
                        break;

                    case "focus":
                        WindowSelector focusSel = ParseWindowSelector(req, "query", false);
                        if (!focusSel.HasPositiveFilter) { Fail(resp, "invalid_argument", "Missing focus selector"); break; }
                        string fState = GetStr(req, "state", "focus").Trim().ToLowerInvariant();
                        if (string.IsNullOrEmpty(fState)) fState = "focus";
                        if (fState != "focus" && fState != "maximize" && fState != "minimize" && fState != "restore" && fState != "close")
                        { Fail(resp, "invalid_argument", "Invalid state"); break; }
                        Rectangle? fRect; string fRectErr;
                        if (!TryParseRectArray(req, "rect", out fRect, out fRectErr)) { Fail(resp, "invalid_argument", fRectErr); break; }
                        List<WindowInfo> matchedWins = Win32.EnumerateTopLevelWindows(focusSel, 0, false);
                        if (matchedWins.Count == 0) { Fail(resp, "window_not_found", "Window not found"); break; }
                        WindowInfo targetWin = matchedWins[0];
                        foreach (WindowInfo cand in matchedWins)
                        {
                            if (!cand.Cloaked && StaWorker.IsWindowOnCurrentDesktop(cand.Hwnd)) { targetWin = cand; break; }
                        }
                        if (fState == "close")
                        {
                            if (matchedWins.Count != 1)
                            {
                                var candidates = new List<string>();
                                int candLim = Math.Min(matchedWins.Count, 20);
                                for (int ci = 0; ci < candLim; ci++) candidates.Add(matchedWins[ci].Title);
                                Fail(resp, "ambiguous_match", "Ambiguous close");
                                resp["matched_count"] = matchedWins.Count; resp["candidates"] = candidates;
                                break;
                            }
                            Win32.CheckTargetWindowAccess(targetWin.Hwnd, true);
                            if (!Win32.PostMessage(targetWin.Hwnd, 0x0010u, IntPtr.Zero, IntPtr.Zero))
                            { Fail(resp, "input_blocked", "WM_CLOSE blocked"); break; }
                            Thread.Sleep(150);
                            resp["focused"] = MakeFocusedDict(targetWin, false);
                        }
                        else
                        {
                            if (Win32.IsHungAppWindow(targetWin.Hwnd)) { Fail(resp, "target_hung", "Target hung"); break; }
                            if (fRect.HasValue) Win32.CheckTargetWindowAccess(targetWin.Hwnd, true);
                            if (fState == "minimize")
                            {
                                Win32.ShowWindow(targetWin.Hwnd, 6);
                                Thread.Sleep(150);
                                resp["focused"] = MakeFocusedDict(targetWin, true);
                                resp["focused_verified"] = false;
                            }
                            else
                            {
                                if ((fState == "restore" || fRect.HasValue) && (Win32.IsZoomed(targetWin.Hwnd) || Win32.IsIconic(targetWin.Hwnd)))
                                    Win32.ShowWindow(targetWin.Hwnd, 9);
                                Win32.FocusWindowPreserveState(targetWin.Hwnd);
                                if (fRect.HasValue && !Win32.SetWindowPos(targetWin.Hwnd, IntPtr.Zero, fRect.Value.X, fRect.Value.Y, fRect.Value.Width, fRect.Value.Height, 0x0004u))
                                { Fail(resp, "input_blocked", "SetWindowPos failed"); break; }
                                if (fState == "maximize") Win32.ShowWindow(targetWin.Hwnd, 3);
                                Thread.Sleep(200);
                                var focusedObj = MakeFocusedDict(targetWin, true);
                                Rectangle afterRect;
                                if (Win32.TryGetWindowRect(targetWin.Hwnd, out afterRect))
                                    focusedObj["rect"] = new int[] { afterRect.X, afterRect.Y, afterRect.Width, afterRect.Height };
                                resp["focused"] = focusedObj;
                                resp["focused_verified"] = (Win32.GetForegroundWindow() == targetWin.Hwnd);
                            }
                        }
                        resp["state"] = fState;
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
                        if (!PerformPointHitCheck(clickX, clickY, req, resp)) break;
                        Win32.MouseClick(clickX, clickY, GetBool(req, "right"), GetBool(req, "double"), GetBool(req, "middle"));
                        Thread.Sleep(ClampWait(req, "wait_ms", 350));
                        AttachPostAction(req, resp, batchDepth);
                        break;

                    case "click_uia":
                        string uq = GetStr(req, "query", "").Trim();
                        if (string.IsNullOrEmpty(uq)) { Fail(resp, "invalid_argument", "Empty query"); break; }
                        IntPtr fgBeforeWalk = Win32.GetForegroundWindow();
                        uint fgBeforePid = Win32.GetWindowPid(fgBeforeWalk);
                        bool cTrunc, cTimed;
                        List<Dictionary<string, object>> uiaElems = GetUiaElements(fgBeforeWalk, GetInt(req, "max", 80), GetInt(req, "depth", 8), GetInt(req, "timeout_ms", 2500), out cTrunc, out cTimed);
                        Dictionary<string, object> matchedEl = SelectBestUiaMatch(uiaElems, uq, GetStr(req, "role", "").Trim());
                        if (matchedEl == null)
                        {
                            Fail(resp, "element_not_found", "Not found: " + uq);
                            resp["scanned"] = uiaElems.Count; resp["truncated"] = cTrunc; resp["timed_out"] = cTimed;
                            break;
                        }
                        bool lockTaken = false;
                        try
                        {
                            if (batchDepth == 0)
                            {
                                Monitor.Enter(_inputLock, ref lockTaken);
                                if (IsLocked()) { resp["locked"] = true; Fail(resp, "locked", "Locked"); break; }
                                int curSid; bool curActive; GetSessionState(out curSid, out curActive);
                                if (!CheckMutatingGuardrails(req, resp, curSid, curActive, sw)) return resp;
                            }
                            IntPtr fgNowClick = Win32.GetForegroundWindow();
                            if (fgBeforeWalk != IntPtr.Zero && fgNowClick != fgBeforeWalk && Win32.GetWindowPid(fgNowClick) != fgBeforePid)
                            {
                                Fail(resp, "stale_element", "Window changed");
                                break;
                            }
                            int uiaCx, uiaCy;
                            if (!TryComputeCenterFromElement(matchedEl, out uiaCx, out uiaCy))
                            { Fail(resp, "element_not_found", "Missing center"); break; }
                            if (!PerformPointHitCheck(uiaCx, uiaCy, req, resp)) break;
                            Win32.MouseClick(uiaCx, uiaCy, GetBool(req, "right"), GetBool(req, "double"), GetBool(req, "middle"));
                            Thread.Sleep(ClampWait(req, "wait_ms", 350));
                            resp["matched"] = matchedEl; if (cTimed) resp["timed_out"] = true;
                            AttachPostAction(req, resp, batchDepth);
                        }
                        finally { if (lockTaken) Monitor.Exit(_inputLock); }
                        break;

                    case "drag":
                        int dragX1 = GetInt(req, "x1", 0), dragY1 = GetInt(req, "y1", 0);
                        if (!PerformPointHitCheck(dragX1, dragY1, req, resp)) break;
                        Win32.MouseDrag(dragX1, dragY1, GetInt(req, "x2", 0), GetInt(req, "y2", 0), GetInt(req, "steps", 12), GetInt(req, "step_ms", 15), GetBool(req, "right"));
                        Thread.Sleep(ClampWait(req, "wait_ms", 250));
                        AttachPostAction(req, resp, batchDepth);
                        break;

                    case "scroll":
                        int scrollX = GetInt(req, "x", 0), scrollY = GetInt(req, "y", 0);
                        if (!PerformPointHitCheck(scrollX, scrollY, req, resp)) break;
                        int scrollDy = GetInt(req, "delta", 0);
                        int scrollDx = GetInt(req, "delta_x", 0);
                        if (scrollDy == 0 && scrollDx == 0 && !req.ContainsKey("delta") && !req.ContainsKey("delta_x")) scrollDy = -600;
                        Win32.MouseScroll(scrollX, scrollY, scrollDy, scrollDx);
                        Thread.Sleep(ClampWait(req, "wait_ms", 300));
                        AttachPostAction(req, resp, batchDepth);
                        break;

                    case "type":
                        if (GetInt(req, "uia_index", 0) > 0)
                        {
                            int tx, ty;
                            if (!TryResolveAnnotatedCenter(req, resp, out tx, out ty)) break;
                            if (!PerformPointHitCheck(tx, ty, req, resp)) break;
                            Win32.MouseClick(tx, ty, false, false, false);
                            Thread.Sleep(60);
                        }
                        else if (!CheckExpectProcessOnHwnd(Win32.GetForegroundWindow(), req, resp))
                        {
                            break;
                        }
                        Win32.CheckTargetWindowAccess(Win32.GetForegroundWindow(), true);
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
                        IntPtr fgKey = Win32.GetForegroundWindow();
                        if (!CheckExpectProcessOnHwnd(fgKey, req, resp)) break;
                        Win32.CheckTargetWindowAccess(fgKey, true);
                        string comboRaw = GetStr(req, "combo", "");
                        if (string.IsNullOrWhiteSpace(comboRaw)) comboRaw = GetStr(req, "key", "");
                        if (string.IsNullOrWhiteSpace(comboRaw)) comboRaw = GetStr(req, "keys", "");
                        var vks = new List<ushort>();
                        foreach (string pt in ParseComboTokens(comboRaw))
                        {
                            if (pt.Length == 0) continue;
                            ushort vk = 0;
                            if (!VkMap.TryGetValue(pt, out vk))
                            {
                                int fn;
                                if (pt.Length == 1 && ((pt[0] >= 'a' && pt[0] <= 'z') || (pt[0] >= 'A' && pt[0] <= 'Z') || (pt[0] >= '0' && pt[0] <= '9'))) vk = (ushort)char.ToUpperInvariant(pt[0]);
                                else if ((pt[0] == 'f' || pt[0] == 'F') && pt.Length >= 2 && pt.Length <= 3 && int.TryParse(pt.Substring(1), NumberStyles.None, CultureInfo.InvariantCulture, out fn) && fn >= 1 && fn <= 24) vk = (ushort)(0x6F + fn);
                                else if (pt.Length == 4 && pt.StartsWith("num", StringComparison.OrdinalIgnoreCase) && pt[3] >= '0' && pt[3] <= '9') vk = (ushort)(0x60 + (pt[3] - '0'));
                                else throw new ArgumentException("Unknown key: " + pt);
                            }
                            vks.Add(vk);
                        }
                        if (vks.Count == 0) throw new ArgumentException("Empty combo");
                        Win32.SendVkCombo(vks.ToArray());
                        Thread.Sleep(ClampWait(req, "wait_ms", 200));
                        AttachPostAction(req, resp, batchDepth);
                        break;

                    case "clipboard":
                        string mode = req.ContainsKey("mode") ? GetStr(req, "mode", "").Trim().ToLowerInvariant() : (req.ContainsKey("text") ? "set" : "get");
                        if (mode == "set")
                        {
                            string setText = GetStr(req, "text", "");
                            bool clipOk = StaWorker.SetClipboardVerified(setText);
                            resp["mode"] = "set";
                            resp["clipboard_len"] = setText.Length;
                            resp["verified"] = clipOk;
                        }
                        else if (mode == "get")
                        {
                            string gotText = StaWorker.GetClipboardText();
                            resp["mode"] = "get";
                            resp["text"] = gotText;
                            resp["clipboard_len"] = gotText.Length;
                        }
                        else { Fail(resp, "invalid_argument", "Invalid mode"); }
                        break;

                    case "sleep":
                        Thread.Sleep(ClampWait(req, "ms", 300));
                        break;

                    case "batch":
                        if (batchDepth >= 1) { Fail(resp, "nested_batch", "Nested batch forbidden"); break; }
                        var stepsObj = req.ContainsKey("steps") ? req["steps"] as System.Collections.ArrayList : null;
                        if (stepsObj == null || stepsObj.Count > MAX_BATCH_STEPS) { Fail(resp, "invalid_argument", "Invalid steps"); break; }
                        string batchExpProc = GetStr(req, "expect_process", "").Trim();
                        int batchExpPid = GetInt(req, "expect_pid", 0);
                        long batchExpHwnd = GetLong(req, "expect_hwnd", 0L);
                        if (batchExpPid < 0 || batchExpHwnd < 0L)
                        { Fail(resp, "invalid_argument", "Invalid expect_pid/expect_hwnd"); break; }
                        int completedSteps = 0;
                        bool lastStepHadShot = false;
                        int batchWaitRemMs = MAX_BATCH_WAIT_TOTAL_MS;
                        bool batchLockHeld = false;
                        Win32.EnsureThreadDpiAware();
                        Win32.POINT initPt;
                        if (Win32.GetCursorPos(out initPt)) Win32.RecordExpectedCursor(initPt.X, initPt.Y);
                        else Win32.HasExpCur = false;
                        try
                        {
                            for (int stepIdx = 0; stepIdx < stepsObj.Count; stepIdx++)
                            {
                                if (!_running) break;
                                if (stepIdx > 0 && Win32.HasExpCur)
                                {
                                    try { Win32.CheckCursorNotInterrupted(Win32.ExpCurX, Win32.ExpCurY); }
                                    catch (AgentException kex)
                                    {
                                        Fail(resp, kex.ErrorCode, kex.Message);
                                        resp["delta_px"] = kex.Arg1;
                                        resp["threshold_px"] = kex.Arg2;
                                        resp["failed_step_index"] = stepIdx;
                                        resp["completed_steps"] = completedSteps;
                                        break;
                                    }
                                }
                                var stepReq = stepsObj[stepIdx] as Dictionary<string, object>;
                                if (stepReq == null)
                                { Fail(resp, "invalid_argument", "Invalid step"); resp["failed_step_index"] = stepIdx; resp["completed_steps"] = completedSteps; break; }

                                var effectiveStep = new Dictionary<string, object>(stepReq);
                                string stepAct = GetStr(effectiveStep, "action", "").Trim().ToLowerInvariant();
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
                                            Fail(resp, "stale_layout", "Layout changed");
                                            resp["expected_layout_hash"] = expectedLayout; resp["layout_hash"] = curL;
                                            resp["failed_step_index"] = stepIdx; resp["completed_steps"] = completedSteps;
                                            break;
                                        }
                                    }
                                }
                                if (IsTargetGuardedAction(stepAct))
                                {
                                    if (!string.IsNullOrEmpty(batchExpProc) && !effectiveStep.ContainsKey("expect_process")) effectiveStep["expect_process"] = batchExpProc;
                                    if (batchExpPid > 0 && !effectiveStep.ContainsKey("expect_pid")) effectiveStep["expect_pid"] = batchExpPid;
                                    if (batchExpHwnd > 0L && !effectiveStep.ContainsKey("expect_hwnd")) effectiveStep["expect_hwnd"] = batchExpHwnd;
                                }

                                if (stepAct == "shutdown")
                                {
                                    Fail(resp, "invalid_argument", "shutdown is not allowed inside batch");
                                    resp["failed_step_index"] = stepIdx; resp["completed_steps"] = completedSteps;
                                    break;
                                }

                                if (stepAct == "wait_for")
                                {
                                    if (batchLockHeld) { Monitor.Exit(_inputLock); batchLockHeld = false; }
                                    if (batchWaitRemMs < 200)
                                    {
                                        Fail(resp, "wait_timeout", "Wait budget exceeded");
                                        resp["matched"] = false; resp["failed_step_index"] = stepIdx; resp["completed_steps"] = completedSteps;
                                        break;
                                    }
                                    int reqTo = GetInt(effectiveStep, "timeout_ms", 5000);
                                    effectiveStep["timeout_ms"] = Math.Max(200, Math.Min(Math.Min(MAX_BATCH_WAIT_STEP_MS, batchWaitRemMs), reqTo));
                                }
                                else if (!batchLockHeld)
                                {
                                    Monitor.Enter(_inputLock, ref batchLockHeld);
                                }

                                Stopwatch stepSw = (stepAct == "wait_for") ? Stopwatch.StartNew() : null;
                                var r = Dispatch(effectiveStep, batchDepth + 1);
                                if (stepSw != null) batchWaitRemMs = Math.Max(0, batchWaitRemMs - (int)stepSw.ElapsedMilliseconds);

                                if (!(bool)r["ok"])
                                {
                                    resp["ok"] = false;
                                    resp["error"] = r.ContainsKey("error") ? r["error"] : "Step failed";
                                    resp["failed_step_index"] = stepIdx; resp["completed_steps"] = completedSteps;
                                    foreach (var kv in r)
                                    {
                                        string k = kv.Key;
                                        if (k != "ok" && k != "action" && k != "error" && k != "exec_ms" && k != "session_id" && k != "is_active_console" && k != "locked")
                                            resp[k] = kv.Value;
                                    }
                                    break;
                                }

                                completedSteps++;
                                lastStepHadShot = r.ContainsKey("image");
                                foreach (string k in new string[] { "image", "frame_hash", "annotation_id", "timed_out", "match" })
                                    if (r.ContainsKey(k)) resp[k] = r[k];
                                if (r.ContainsKey("elements")) { resp["elements"] = r["elements"]; if (r.ContainsKey("truncated")) resp["truncated"] = r["truncated"]; }
                                if (stepAct == "clipboard")
                                {
                                    if (r.ContainsKey("text")) resp["clipboard_text"] = r["text"];
                                    if (r.ContainsKey("clipboard_len")) resp["clipboard_len"] = r["clipboard_len"];
                                    if (r.ContainsKey("verified")) resp["verified"] = r["verified"];
                                }
                            }
                        }
                        finally
                        {
                            Win32.HasExpCur = false;
                            if (batchLockHeld) Monitor.Exit(_inputLock);
                        }
                        resp["steps_done"] = completedSteps; resp["completed_steps"] = completedSteps;
                        if ((bool)resp["ok"] && GetBool(req, "want_shot") && !lastStepHadShot)
                        { AttachPostAction(req, resp, 0); }
                        else
                        {
                            resp["screen"] = GetScreenInfo();
                            AttachCurSession(resp);
                            if (!resp.ContainsKey("layout_hash")) resp["layout_hash"] = ComputeLayoutHash();
                        }
                        break;

                    default:
                        Fail(resp, "invalid_argument", "Unknown action: " + action);
                        break;
                }
            }
            catch (AgentException aex)
            {
                Fail(resp, aex.ErrorCode, aex.Message);
                if (aex.ErrorCode == "input_blocked") { resp["inputs_sent"] = aex.Arg1; resp["inputs_expected"] = aex.Arg2; }
                else if (aex.ErrorCode == "invalid_monitor") { resp["monitor"] = aex.Arg1; resp["monitor_count"] = aex.Arg2; }
                else if (aex.ErrorCode == "point_off_screen") { resp["x"] = aex.Arg1; resp["y"] = aex.Arg2; }
                else if (aex.ErrorCode == "target_elevated") { resp["target_integrity"] = aex.Arg1; resp["agent_integrity"] = aex.Arg2; }
                else if (aex.ErrorCode == "user_interrupted") { resp["delta_px"] = aex.Arg1; resp["threshold_px"] = aex.Arg2; }
                AttachSession(resp, sessionId, isActiveConsole);
            }
            catch (ArgumentException argEx)
            {
                Fail(resp, "invalid_argument", argEx.Message);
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

        private static void AttachPostAction(Dictionary<string, object> req, Dictionary<string, object> resp, int batchDepth)
        {
            bool wantShot = GetBool(req, "want_shot");
            if (batchDepth > 0 && !wantShot) return;
            if (wantShot) CaptureIntoResp(req, resp, null);
            resp["screen"] = GetScreenInfo();
            AttachCurSession(resp);
            resp["layout_hash"] = ComputeLayoutHash();
        }

        private static string GetStr(Dictionary<string, object> d, string k, string def)
        {
            object v; return (d != null && d.TryGetValue(k, out v) && v != null) ? v.ToString() : def;
        }

        private static int GetInt(Dictionary<string, object> d, string k, int def)
        {
            return unchecked((int)GetLong(d, k, def));
        }

        private static long GetLong(Dictionary<string, object> d, string k, long def)
        {
            object v;
            if (d != null && d.TryGetValue(k, out v) && v != null)
            {
                try { return Convert.ToInt64(v, CultureInfo.InvariantCulture); } catch (Exception) { }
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
