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

    // Verified COM vtable slots against C:\Windows\System32\UIAutomationCore.dll type library
    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("352ffba8-0973-437c-a61f-f64cafd81df9")]
    internal interface IUIAutomationCondition { }

    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("14314595-b4bc-4055-95f2-58f2e42c9855")]
    internal interface IUIAutomationElementArray
    {
        [PreserveSig] int get_Length(out int length);
        [PreserveSig] int GetElement(int index, out IUIAutomationElement element);
    }

    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("b32a92b5-bc25-4078-9c08-d7ee95c48e03")]
    internal interface IUIAutomationCacheRequest
    {
        [PreserveSig] int AddProperty(int propertyId);
        [PreserveSig] int AddPattern(int patternId);
        [PreserveSig] int Clone(out IUIAutomationCacheRequest clonedRequest);
        [PreserveSig] int get_TreeScope(out int scope);
        [PreserveSig] int put_TreeScope(int scope);
        [PreserveSig] int get_TreeFilter(out IUIAutomationCondition filter);
        [PreserveSig] int put_TreeFilter(IUIAutomationCondition filter);
        [PreserveSig] int get_AutomationElementMode(out int mode);
        [PreserveSig] int put_AutomationElementMode(int mode);
    }

    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("d22108aa-8ac5-49a5-837b-37bbb3d7591e")]
    internal interface IUIAutomationElement
    {
        void _S03(); void _S04(); void _S05(); void _S06(); void _S07();
        [PreserveSig] int FindAllBuildCache(int scope, IUIAutomationCondition condition, IUIAutomationCacheRequest cacheRequest, out IUIAutomationElementArray found);
        [PreserveSig] int BuildUpdatedCache(IUIAutomationCacheRequest cacheRequest, out IUIAutomationElement updatedElement);
        void _S10(); void _S11(); void _S12();
        [PreserveSig] int GetCachedPropertyValueEx(int propertyId, int ignoreDefaultValue, [MarshalAs(UnmanagedType.Struct)] out object retVal);
        void _S14(); void _S15(); void _S16(); void _S17(); void _S18();
        [PreserveSig] int GetCachedChildren(out IUIAutomationElementArray children);
    }

    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("34723aff-0c9d-49d0-9896-7ab52df8cd8a")]
    internal interface IUIAutomation2
    {
        void _S03(); void _S04(); void _S05(); void _S06(); void _S07(); void _S08(); void _S09();
        [PreserveSig] int ElementFromHandleBuildCache(IntPtr hwnd, IUIAutomationCacheRequest cacheRequest, out IUIAutomationElement element);
        void _S11(); void _S12(); void _S13(); void _S14(); void _S15(); void _S16(); void _S17();
        [PreserveSig] int get_ControlViewCondition(out IUIAutomationCondition condition);
        void _S19();
        [PreserveSig] int CreateCacheRequest(out IUIAutomationCacheRequest cacheRequest);
        void _S21(); void _S22(); void _S23(); void _S24(); void _S25(); void _S26(); void _S27(); void _S28();
        void _S29(); void _S30(); void _S31(); void _S32(); void _S33(); void _S34(); void _S35(); void _S36();
        void _S37(); void _S38(); void _S39(); void _S40(); void _S41(); void _S42(); void _S43(); void _S44();
        void _S45(); void _S46(); void _S47(); void _S48(); void _S49(); void _S50(); void _S51(); void _S52();
        [PreserveSig] int CheckNotSupported([MarshalAs(UnmanagedType.Struct)] object value, out int isNotSupported);
        void _S54(); void _S55(); void _S56(); void _S57(); void _S58(); void _S59();
        [PreserveSig] int get_ConnectionTimeout(out uint timeout);
        [PreserveSig] int put_ConnectionTimeout(uint timeout);
        [PreserveSig] int get_TransactionTimeout(out uint timeout);
        [PreserveSig] int put_TransactionTimeout(uint timeout);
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
            if (w <= 0 || h <= 0) throw new ArgumentException("Invalid DIB dimensions");
            if (Hdc != IntPtr.Zero && HBitmap != IntPtr.Zero && Bits != IntPtr.Zero && Width == w && Height == h)
                return;
            Dispose();

            IntPtr memDc = Win32.CreateCompatibleDC(IntPtr.Zero);
            if (memDc == IntPtr.Zero) throw new InvalidOperationException("CreateCompatibleDC failed");

            Win32.BITMAPINFO bmi = new Win32.BITMAPINFO();
            bmi.bmiHeader.biSize = (uint)Marshal.SizeOf(typeof(Win32.BITMAPINFOHEADER));
            bmi.bmiHeader.biWidth = w;
            bmi.bmiHeader.biHeight = -h; // top-down 32bpp BGRA
            bmi.bmiHeader.biPlanes = 1;
            bmi.bmiHeader.biBitCount = 32;
            bmi.bmiHeader.biCompression = 0u; // BI_RGB

            IntPtr bits;
            IntPtr hBmp = Win32.CreateDIBSection(memDc, ref bmi, 0u, out bits, IntPtr.Zero, 0u);
            if (hBmp == IntPtr.Zero || bits == IntPtr.Zero)
            {
                if (hBmp != IntPtr.Zero) Win32.DeleteObject(hBmp);
                Win32.DeleteDC(memDc);
                throw new InvalidOperationException("CreateDIBSection failed");
            }

            IntPtr old = Win32.SelectObject(memDc, hBmp);
            if (old == IntPtr.Zero)
            {
                Win32.DeleteObject(hBmp);
                Win32.DeleteDC(memDc);
                throw new InvalidOperationException("SelectObject failed");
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
                if (OldBitmap != IntPtr.Zero) { try { Win32.SelectObject(Hdc, OldBitmap); } catch (Exception) { } }
                if (HBitmap != IntPtr.Zero) { try { Win32.DeleteObject(HBitmap); } catch (Exception) { } }
                try { Win32.DeleteDC(Hdc); } catch (Exception) { }
            }
            else if (HBitmap != IntPtr.Zero)
            {
                try { Win32.DeleteObject(HBitmap); } catch (Exception) { }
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
                    throw new AgentException("invalid_argument", "title_regex timed out (ReDoS protection)", 0, 0);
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
            public string Key;
            public string JsonPayload;
            public int ByteSize;
            public DateTime ExpiresUtc;
            public bool Completed;
            public readonly ManualResetEventSlim Done = new ManualResetEventSlim(false);
        }

        private const int MAX_ENTRIES = 64;
        private const int TTL_SECONDS = 60;
        private const int MAX_CACHE_BYTES = 16 * 1024 * 1024;
        private readonly object _lock = new object();
        private readonly LinkedList<Entry> _lru = new LinkedList<Entry>();
        private readonly Dictionary<string, LinkedListNode<Entry>> _map = new Dictionary<string, LinkedListNode<Entry>>(StringComparer.Ordinal);
        private int _totalBytes = 0;

        private void RemoveNodeLocked(LinkedListNode<Entry> node)
        {
            if (node == null) return;
            _lru.Remove(node);
            _map.Remove(node.Value.Key);
            _totalBytes -= node.Value.ByteSize;
            if (_totalBytes < 0) _totalBytes = 0;
        }

        private void PurgeExpiredLocked(DateTime now)
        {
            LinkedListNode<Entry> cur = _lru.Last;
            while (cur != null)
            {
                LinkedListNode<Entry> prev = cur.Previous;
                if (cur.Value.Completed && now >= cur.Value.ExpiresUtc)
                    RemoveNodeLocked(cur);
                cur = prev;
            }
        }

        private void EvictLocked()
        {
            while (_lru.Count > MAX_ENTRIES || (_lru.Count > 1 && _totalBytes > MAX_CACHE_BYTES))
            {
                LinkedListNode<Entry> victim = _lru.Last;
                while (victim != null && !victim.Value.Completed) victim = victim.Previous;
                if (victim == null) break;
                RemoveNodeLocked(victim);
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
                    PurgeExpiredLocked(now);
                    LinkedListNode<Entry> node;
                    if (_map.TryGetValue(reqId, out node))
                    {
                        _lru.Remove(node);
                        _lru.AddFirst(node);
                        if (node.Value.Completed)
                        {
                            cachedJson = node.Value.JsonPayload;
                            return true;
                        }
                        inFlight = node.Value;
                    }
                    else
                    {
                        Entry fresh = new Entry { Key = reqId, ExpiresUtc = now.AddSeconds(TTL_SECONDS) };
                        LinkedListNode<Entry> freshNode = new LinkedListNode<Entry>(fresh);
                        _lru.AddFirst(freshNode);
                        _map[reqId] = freshNode;
                        EvictLocked();
                        ownedEntry = fresh;
                        return false;
                    }
                }
                if (inFlight != null)
                {
                    if (!inFlight.Done.Wait(30000))
                        throw new TimeoutException("Timed out waiting for in-flight duplicate req_id");
                    lock (_lock)
                    {
                        if (inFlight.Completed && inFlight.JsonPayload != null)
                        {
                            cachedJson = inFlight.JsonPayload;
                            return true;
                        }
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
                entry.ExpiresUtc = DateTime.UtcNow.AddSeconds(TTL_SECONDS);
                entry.Completed = true;
                _totalBytes += entry.ByteSize;
                EvictLocked();
                entry.Done.Set();
            }
        }

        public void Abort(Entry entry)
        {
            if (entry == null) return;
            lock (_lock)
            {
                LinkedListNode<Entry> node;
                if (_map.TryGetValue(entry.Key, out node) && ReferenceEquals(node.Value, entry))
                    RemoveNodeLocked(node);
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
                Stopwatch callSw = !returnNullOnIdleTimeout ? Stopwatch.StartNew() : null;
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
                            if (ms.Length + chunkLen > maxBytes) throw new AgentException("request_too_large", "Request exceeds 1 MB limit", maxBytes, 0);
                            ms.Write(_buf, _pos, chunkLen);
                            _pos = nl + 1;
                            if (_pos >= _len) { _pos = 0; _len = 0; }
                            return Encoding.UTF8.GetString(ms.GetBuffer(), 0, (int)ms.Length).TrimEnd('\r');
                        }
                        if (ms.Length + avail > maxBytes) throw new AgentException("request_too_large", "Request exceeds 1 MB limit", maxBytes, 0);
                        ms.Write(_buf, _pos, avail);
                        _pos = 0;
                        _len = 0;
                    }

                    int waitMs;
                    if (callSw != null)
                    {
                        waitMs = lineDeadlineMs - (int)callSw.ElapsedMilliseconds;
                        if (waitMs <= 0) throw new TimeoutException("Request read timed out");
                    }
                    else
                    {
                        waitMs = (lineSw == null) ? idleTimeoutMs : (lineDeadlineMs - (int)lineSw.ElapsedMilliseconds);
                        if (lineSw != null && waitMs <= 0) throw new TimeoutException("Request read timed out");
                    }

                    ns.ReadTimeout = waitMs;
                    int n;
                    try { n = ns.Read(_buf, 0, _buf.Length); }
                    catch (IOException ex)
                    {
                        SocketException sex = ex.InnerException as SocketException;
                        bool isTimeout = (sex != null && sex.SocketErrorCode == SocketError.TimedOut);
                        if (lineSw == null && callSw == null && isTimeout && returnNullOnIdleTimeout) return null;
                        if (isTimeout || (callSw != null && callSw.ElapsedMilliseconds >= lineDeadlineMs) || (lineSw != null && lineSw.ElapsedMilliseconds >= lineDeadlineMs))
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

        private static void EnsureWinEventsHookedOnSta()
        {
            if (_hookFg == IntPtr.Zero)
                _hookFg = Win32.SetWinEventHook(Win32.EVENT_SYSTEM_FOREGROUND, Win32.EVENT_SYSTEM_FOREGROUND, IntPtr.Zero, _winEventCb, 0u, 0u, Win32.WINEVENT_OUTOFCONTEXT);
            if (_hookName == IntPtr.Zero)
                _hookName = Win32.SetWinEventHook(Win32.EVENT_OBJECT_NAMECHANGE, Win32.EVENT_OBJECT_NAMECHANGE, IntPtr.Zero, _winEventCb, 0u, 0u, Win32.WINEVENT_OUTOFCONTEXT);
        }

        private static void UnhookWinEventsOnSta()
        {
            if (_hookFg != IntPtr.Zero) { try { Win32.UnhookWinEvent(_hookFg); } catch (Exception) { } _hookFg = IntPtr.Zero; }
            if (_hookName != IntPtr.Zero) { try { Win32.UnhookWinEvent(_hookName); } catch (Exception) { } _hookName = IntPtr.Zero; }
        }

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

            if (string.IsNullOrEmpty(textToSet)) Clipboard.Clear();
            else Win32.SetClipboardTextNoHistory(textToSet);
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
                if (snap.WasPrivate)
                {
                    dobj.SetData("ExcludeClipboardContentFromMonitorProcessing", new MemoryStream(new byte[4]));
                    dobj.SetData("CanIncludeInClipboardHistory", new MemoryStream(new byte[4]));
                    dobj.SetData("CanUploadToCloudClipboard", new MemoryStream(new byte[4]));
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
            if (item.Op == OP_VDM_CHECK)
            {
                item.Result = CheckVdmOnSta(item.Hwnd);
            }
            else if (item.Op == OP_CLIP_GET)
            {
                if (Win32.IsClipboardMarkedPrivate())
                    throw new AgentException("clipboard_private", "Clipboard content is marked private (ExcludeClipboardContentFromMonitorProcessing)", 0, 0);
                item.Result = Clipboard.ContainsText() ? Clipboard.GetText(TextDataFormat.UnicodeText) : "";
            }
            else if (item.Op == OP_CLIP_SET)
            {
                string toSet = item.Text ?? "";
                if (toSet.Length == 0) Clipboard.Clear();
                else Clipboard.SetText(toSet, TextDataFormat.UnicodeText);
                string readBack = Clipboard.ContainsText() ? Clipboard.GetText(TextDataFormat.UnicodeText) : "";
                item.Result = string.Equals(readBack, toSet, StringComparison.Ordinal);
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
            else if (item.Op == OP_HOOK_ACQUIRE)
            {
                EnsureWinEventsHookedOnSta();
            }
            else if (item.Op == OP_HOOK_RELEASE)
            {
                if (Interlocked.CompareExchange(ref _hookRefCount, 0, 0) <= 0)
                    UnhookWinEventsOnSta();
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
            UnhookWinEventsOnSta();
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

        public static string GetClipboardText()
        {
            WorkItem w = Submit(new WorkItem { Op = OP_CLIP_GET }, 3000);
            return (w.Result as string) ?? "";
        }

        public static bool SetClipboardVerified(string text)
        {
            WorkItem w = Submit(new WorkItem { Op = OP_CLIP_SET, Text = text }, 3000);
            return w.Result is bool && (bool)w.Result;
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

        public static void AcquireWindowEventWaiter()
        {
            Interlocked.Increment(ref _hookRefCount);
            try { Submit(new WorkItem { Op = OP_HOOK_ACQUIRE }, 1000); }
            catch (Exception) { }
        }

        public static void ReleaseWindowEventWaiter()
        {
            if (Interlocked.Decrement(ref _hookRefCount) <= 0)
            {
                Interlocked.CompareExchange(ref _hookRefCount, 0, -1);
                if (_thread != null && !_stopped)
                {
                    lock (_queueLock) { _queue.Enqueue(new WorkItem { Op = OP_HOOK_RELEASE }); }
                    try { _wake.Set(); } catch (Exception) { }
                }
            }
        }

        public static long GetWindowEventSeq()
        {
            lock (_winEventLock) { return _winEventSeq; }
        }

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
        public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
        public delegate bool MonitorEnumProc(IntPtr hMonitor, IntPtr hdcMonitor, ref RECT lprcMonitor, IntPtr dwData);
        public delegate void WinEventDelegate(IntPtr hWinEventHook, uint eventType, IntPtr hwnd, int idObject, int idChild, uint dwEventThread, uint dwmsEventTime);
        [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
        [DllImport("kernel32.dll")] public static extern IntPtr GetCurrentProcess();
        [DllImport("kernel32.dll", SetLastError = true)] public static extern bool K32GetProcessMemoryInfo(IntPtr Process, out PROCESS_MEMORY_COUNTERS ppsmemCounters, uint cb);
        [DllImport("kernel32.dll", SetLastError = true)] public static extern bool ProcessIdToSessionId(uint dwProcessId, out uint pSessionId);
        [DllImport("kernel32.dll")] public static extern uint WTSGetActiveConsoleSessionId();
        [DllImport("kernel32.dll", SetLastError = true)] public static extern IntPtr OpenProcess(uint dwDesiredAccess, bool bInheritHandle, uint dwProcessId);
        [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)] public static extern bool QueryFullProcessImageName(IntPtr hProcess, uint dwFlags, StringBuilder lpExeName, ref uint lpdwSize);
        [DllImport("kernel32.dll", SetLastError = true)] public static extern bool CloseHandle(IntPtr hObject);
        [DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint esFlags);
        [DllImport("kernel32.dll", SetLastError = true)] public static extern IntPtr GlobalAlloc(uint uFlags, UIntPtr dwBytes);
        [DllImport("kernel32.dll", SetLastError = true)] public static extern IntPtr GlobalLock(IntPtr hMem);
        [DllImport("kernel32.dll", SetLastError = true)] public static extern bool GlobalUnlock(IntPtr hMem);
        [DllImport("kernel32.dll", SetLastError = true)] public static extern IntPtr GlobalFree(IntPtr hMem);
        [DllImport("advapi32.dll", SetLastError = true)] public static extern bool OpenProcessToken(IntPtr ProcessHandle, uint DesiredAccess, out IntPtr TokenHandle);
        [DllImport("advapi32.dll", SetLastError = true)] public static extern bool GetTokenInformation(IntPtr TokenHandle, int TokenInformationClass, IntPtr TokenInformation, uint TokenInformationLength, out uint ReturnLength);
        [DllImport("advapi32.dll")] public static extern IntPtr GetSidSubAuthorityCount(IntPtr pSid);
        [DllImport("advapi32.dll")] public static extern IntPtr GetSidSubAuthority(IntPtr pSid, uint nSubAuthority);
        [DllImport("user32.dll")] public static extern bool SetProcessDpiAwarenessContext(IntPtr dpiFlag);
        [DllImport("user32.dll")] public static extern IntPtr SetThreadDpiAwarenessContext(IntPtr dpiFlag);
        [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
        [DllImport("user32.dll", SetLastError = true)] public static extern IntPtr OpenInputDesktop(uint dwFlags, bool fInherit, uint dwDesiredAccess);
        [DllImport("user32.dll", SetLastError = true)] public static extern bool CloseDesktop(IntPtr hDesktop);
        [DllImport("user32.dll", SetLastError = true, CharSet = CharSet.Unicode)] public static extern bool GetUserObjectInformation(IntPtr hObj, int nIndex, byte[] pvInfo, uint nLength, out uint lpnLengthNeeded);
        [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
        [DllImport("user32.dll")] public static extern IntPtr GetWindow(IntPtr hWnd, uint uCmd);
        [DllImport("user32.dll")] public static extern IntPtr GetAncestor(IntPtr hwnd, uint gaFlags);
        [DllImport("user32.dll")] public static extern IntPtr WindowFromPoint(POINT pt);
        [DllImport("user32.dll")] public static extern bool IsWindow(IntPtr hWnd);
        [DllImport("user32.dll")] public static extern bool IsHungAppWindow(IntPtr hWnd);
        [DllImport("user32.dll")] public static extern bool GetGUIThreadInfo(uint idThread, ref GUITHREADINFO lpgui);
        [DllImport("user32.dll")] public static extern bool ClientToScreen(IntPtr hWnd, ref POINT lpPoint);
        [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr hwnd, IntPtr hdcBlt, uint nFlags);
        [DllImport("user32.dll")] public static extern IntPtr GetDC(IntPtr hWnd);
        [DllImport("user32.dll")] public static extern int ReleaseDC(IntPtr hWnd, IntPtr hDC);
        [DllImport("gdi32.dll")] public static extern IntPtr CreateCompatibleDC(IntPtr hdc);
        [DllImport("gdi32.dll")] public static extern bool DeleteDC(IntPtr hdc);
        [DllImport("gdi32.dll")] public static extern IntPtr SelectObject(IntPtr hdc, IntPtr h);
        [DllImport("gdi32.dll")] public static extern bool DeleteObject(IntPtr ho);
        [DllImport("gdi32.dll")] public static extern IntPtr CreateDIBSection(IntPtr hdc, [In] ref BITMAPINFO pbmi, uint usage, out IntPtr ppvBits, IntPtr hSection, uint offset);
        [DllImport("gdi32.dll")] public static extern bool BitBlt(IntPtr hdc, int x, int y, int cx, int cy, IntPtr hdcSrc, int x1, int y1, uint rop);
        [DllImport("gdi32.dll")] public static extern int SetStretchBltMode(IntPtr hdc, int mode);
        [DllImport("gdi32.dll")] public static extern bool SetBrushOrgEx(IntPtr hdc, int x, int y, IntPtr lppt);
        [DllImport("gdi32.dll")] public static extern bool StretchBlt(IntPtr hdcDest, int xDest, int yDest, int wDest, int hDest, IntPtr hdcSrc, int xSrc, int ySrc, int wSrc, int hSrc, uint rop);
        [DllImport("gdi32.dll")] public static extern bool GdiFlush();
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowText(IntPtr hWnd, StringBuilder lpString, int nMaxCount);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowTextLength(IntPtr hWnd);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetClassName(IntPtr hWnd, StringBuilder lpClassName, int nMaxCount);
        [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
        [DllImport("user32.dll")] public static extern bool EnumDisplayMonitors(IntPtr hdc, IntPtr lprcClip, MonitorEnumProc lpfnEnum, IntPtr dwData);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern bool GetMonitorInfo(IntPtr hMonitor, ref MONITORINFOEX lpmi);
        [DllImport("user32.dll")] public static extern int GetSystemMetrics(int nIndex);
        [DllImport("user32.dll")] public static extern IntPtr SetWinEventHook(uint eventMin, uint eventMax, IntPtr hmodWinEventProc, WinEventDelegate lpfnWinEventProc, uint idProcess, uint idThread, uint dwFlags);
        [DllImport("user32.dll")] public static extern bool UnhookWinEvent(IntPtr hWinEventHook);
        [DllImport("user32.dll", SetLastError = true)] public static extern bool OpenClipboard(IntPtr hWndNewOwner);
        [DllImport("user32.dll", SetLastError = true)] public static extern bool EmptyClipboard();
        [DllImport("user32.dll", SetLastError = true)] public static extern IntPtr SetClipboardData(uint uFormat, IntPtr hMem);
        [DllImport("user32.dll", SetLastError = true)] public static extern bool CloseClipboard();
        [DllImport("user32.dll", SetLastError = true, CharSet = CharSet.Unicode)] public static extern uint RegisterClipboardFormat(string lpszFormat);
        [DllImport("user32.dll")] public static extern bool IsClipboardFormatAvailable(uint format);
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
        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)] public struct MONITORINFOEX { public uint cbSize; public RECT rcMonitor; public RECT rcWork; public uint dwFlags; [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] public string szDevice; }
        [StructLayout(LayoutKind.Sequential)] public struct GUITHREADINFO { public uint cbSize; public uint flags; public IntPtr hwndActive; public IntPtr hwndFocus; public IntPtr hwndCapture; public IntPtr hwndMenuOwner; public IntPtr hwndMoveSize; public IntPtr hwndCaret; public RECT rcCaret; }
        [StructLayout(LayoutKind.Sequential)] public struct BITMAPINFOHEADER { public uint biSize; public int biWidth; public int biHeight; public ushort biPlanes; public ushort biBitCount; public uint biCompression; public uint biSizeImage; public int biXPelsPerMeter; public int biYPelsPerMeter; public uint biClrUsed; public uint biClrImportant; }
        [StructLayout(LayoutKind.Sequential)] public struct BITMAPINFO { public BITMAPINFOHEADER bmiHeader; public uint bmiColors; }
        [StructLayout(LayoutKind.Sequential)] public struct INPUT { public uint type; public InputUnion u; }
        [StructLayout(LayoutKind.Explicit)] public struct InputUnion { [FieldOffset(0)] public MOUSEINPUT mi; [FieldOffset(0)] public KEYBDINPUT ki; [FieldOffset(0)] public HARDWAREINPUT hi; }
        [StructLayout(LayoutKind.Sequential)] public struct MOUSEINPUT { public int dx; public int dy; public uint mouseData; public uint dwFlags; public uint time; public IntPtr dwExtraInfo; }
        [StructLayout(LayoutKind.Sequential)] public struct KEYBDINPUT { public ushort wVk; public ushort wScan; public uint dwFlags; public uint time; public IntPtr dwExtraInfo; }
        [StructLayout(LayoutKind.Sequential)] public struct HARDWAREINPUT { public uint uMsg; public ushort wParamL; public ushort wParamH; }

        public const int DWMWA_CLOAKED = 14;
        public const uint MONITOR_DEFAULTTONULL = 0;
        public const uint GA_ROOT = 2u;
        public const uint GW_OWNER = 4u;
        public const uint GW_ENABLEDPOPUP = 6u;
        public const uint SRCCOPY = 0x00CC0020u;
        public const int STRETCH_HALFTONE = 4;
        public const uint PW_RENDERFULLCONTENT = 0x00000002u;
        public const uint ES_SYSTEM_REQUIRED = 0x00000001u;
        public const uint ES_DISPLAY_REQUIRED = 0x00000002u;
        public const uint GUI_CARETBLINKING = 0x00000001u;
        public const uint GUI_INMENUMODE = 0x00000004u;
        public const uint GUI_POPUPMENUMODE = 0x00000010u;
        public const uint EVENT_SYSTEM_FOREGROUND = 0x0003u;
        public const uint EVENT_OBJECT_NAMECHANGE = 0x800Cu;
        public const uint WINEVENT_OUTOFCONTEXT = 0x0000u;
        public const uint CF_UNICODETEXT = 13u;
        public const uint GMEM_MOVEABLE = 0x0002u;
        public const uint MOUSEEVENTF_MOVE = 0x0001u;
        public const uint MOUSEEVENTF_VIRTUALDESK = 0x4000u;
        public const uint MOUSEEVENTF_ABSOLUTE = 0x8000u;
        public static readonly IntPtr ExtraInfoTag = new IntPtr(0x57534732);
        public static readonly Guid ClsidVirtualDesktopManager = new Guid("aa509086-5ca9-4c25-8f95-589d3c07b48a");
        public static readonly Guid ClsidCUIAutomation8 = new Guid("e22ad333-b25f-460c-83d0-0581107395c9");
        public static readonly int SelfIntegrityRid = InitSelfIntegrityRid();

        private static int InitSelfIntegrityRid()
        {
            int rid = GetProcessIntegrityRid(unchecked((uint)Process.GetCurrentProcess().Id));
            return rid > 0 ? rid : 0x2000;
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
                if (hTok != IntPtr.Zero) { try { CloseHandle(hTok); } catch (Exception) { } }
                try { CloseHandle(hProc); } catch (Exception) { }
            }
        }

        public static void CheckTargetWindowAccess(IntPtr hwnd, bool checkHung)
        {
            if (hwnd == IntPtr.Zero) return;
            IntPtr root = GetAncestor(hwnd, GA_ROOT);
            if (root == IntPtr.Zero) root = hwnd;
            if (checkHung && IsHungAppWindow(root))
                throw new AgentException("target_hung", "Target window is not responding", 0, 0);
            uint pid = GetWindowPid(root);
            if (pid == 0 || pid == unchecked((uint)Process.GetCurrentProcess().Id)) return;
            int targetIl = GetProcessIntegrityRid(pid);
            if (targetIl > SelfIntegrityRid)
                throw new AgentException("target_elevated", "Target window is running with higher privileges (UIPI/Admin)", targetIl, SelfIntegrityRid);
        }

        public static bool IsClipboardMarkedPrivate()
        {
            uint cfExclude = RegisterClipboardFormat("ExcludeClipboardContentFromMonitorProcessing");
            return cfExclude != 0u && IsClipboardFormatAvailable(cfExclude);
        }

        private static IntPtr AllocHGlobalBytes(byte[] data)
        {
            IntPtr hMem = GlobalAlloc(GMEM_MOVEABLE, (UIntPtr)data.Length);
            if (hMem == IntPtr.Zero) throw new InvalidOperationException("GlobalAlloc failed");
            IntPtr ptr = GlobalLock(hMem);
            if (ptr == IntPtr.Zero)
            {
                GlobalFree(hMem);
                throw new InvalidOperationException("GlobalLock failed");
            }
            try { Marshal.Copy(data, 0, ptr, data.Length); }
            finally { GlobalUnlock(hMem); }
            return hMem;
        }

        private static void SetClipboardBytesChecked(uint fmt, byte[] data)
        {
            IntPtr hMem = AllocHGlobalBytes(data);
            if (SetClipboardData(fmt, hMem) == IntPtr.Zero)
            {
                GlobalFree(hMem);
                throw new InvalidOperationException("SetClipboardData failed for format " + fmt);
            }
        }

        public static void SetClipboardTextNoHistory(string text)
        {
            bool opened = false;
            for (int attempt = 0; attempt < 10; attempt++)
            {
                if (OpenClipboard(IntPtr.Zero)) { opened = true; break; }
                Thread.Sleep(15);
            }
            if (!opened) throw new InvalidOperationException("OpenClipboard failed");
            try
            {
                if (!EmptyClipboard()) throw new InvalidOperationException("EmptyClipboard failed");
                byte[] utf16 = Encoding.Unicode.GetBytes((text ?? "") + "\0");
                SetClipboardBytesChecked(CF_UNICODETEXT, utf16);
                byte[] zeroDword = new byte[4];
                uint cfHist = RegisterClipboardFormat("CanIncludeInClipboardHistory");
                if (cfHist != 0u) SetClipboardBytesChecked(cfHist, zeroDword);
                uint cfCloud = RegisterClipboardFormat("CanUploadToCloudClipboard");
                if (cfCloud != 0u) SetClipboardBytesChecked(cfCloud, zeroDword);
            }
            finally
            {
                CloseClipboard();
            }
        }

        public static void CheckPointTargetAccess(int x, int y)
        {
            POINT pt;
            pt.X = x;
            pt.Y = y;
            IntPtr hwnd = WindowFromPoint(pt);
            if (hwnd != IntPtr.Zero) CheckTargetWindowAccess(hwnd, true);
        }

        public static void PulseExecutionState()
        {
            try { SetThreadExecutionState(ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED); }
            catch (Exception) { }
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

        private static bool TryToVirtualDeskNormalized(int x, int y, out int normX, out int normY)
        {
            Rectangle vs = GetVirtualScreenBounds();
            if (vs.Width <= 0 || vs.Height <= 0) { normX = 0; normY = 0; return false; }
            double fx = (((x - vs.X) + 0.5) * 65536.0) / vs.Width;
            double fy = (((y - vs.Y) + 0.5) * 65536.0) / vs.Height;
            normX = Math.Max(0, Math.Min(65535, (int)Math.Floor(fx)));
            normY = Math.Max(0, Math.Min(65535, (int)Math.Floor(fy)));
            return true;
        }

        public static void MouseClick(int x, int y, bool rightButton, bool doubleClick, bool middleButton)
        {
            ValidatePointOnMonitor(x, y);
            CheckPointTargetAccess(x, y);
            uint down = middleButton ? 0x0020u : (rightButton ? 0x0008u : 0x0002u);
            uint up = middleButton ? 0x0040u : (rightButton ? 0x0010u : 0x0004u);
            int normX, normY;
            bool useAtomicMove = TryToVirtualDeskNormalized(x, y, out normX, out normY);
            if (!useAtomicMove)
            {
                SetCursorChecked(x, y);
                Thread.Sleep(25);
            }
            uint moveFlags = MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK;
            int times = doubleClick ? 2 : 1;
            for (int i = 0; i < times; i++)
            {
                if (useAtomicMove)
                {
                    INPUT[] inp = new INPUT[3];
                    inp[0].type = 0; inp[0].u.mi.dx = normX; inp[0].u.mi.dy = normY; inp[0].u.mi.dwFlags = moveFlags; inp[0].u.mi.dwExtraInfo = ExtraInfoTag;
                    inp[1].type = 0; inp[1].u.mi.dwFlags = down; inp[1].u.mi.dwExtraInfo = ExtraInfoTag;
                    inp[2].type = 0; inp[2].u.mi.dwFlags = up; inp[2].u.mi.dwExtraInfo = ExtraInfoTag;
                    SendInputsChecked(inp);
                }
                else
                {
                    INPUT[] inp = new INPUT[2];
                    inp[0].type = 0; inp[0].u.mi.dwFlags = down; inp[0].u.mi.dwExtraInfo = ExtraInfoTag;
                    inp[1].type = 0; inp[1].u.mi.dwFlags = up; inp[1].u.mi.dwExtraInfo = ExtraInfoTag;
                    SendInputsChecked(inp);
                }
                if (i == 0 && doubleClick) Thread.Sleep(55);
            }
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

        public static void MouseScroll(int x, int y, int delta, int deltaX)
        {
            ValidatePointOnMonitor(x, y);
            CheckPointTargetAccess(x, y);
            SetCursorChecked(x, y);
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
                        Thread.Sleep(5);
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
                    if (i + 1 < text.Length) Thread.Sleep(5);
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
            POINT pt;
            pt.X = x;
            pt.Y = y;
            rawHwnd = WindowFromPoint(pt);
            rootHwnd = (rawHwnd != IntPtr.Zero) ? GetAncestor(rawHwnd, GA_ROOT) : IntPtr.Zero;
            if (rootHwnd == IntPtr.Zero) rootHwnd = rawHwnd;
            pid = GetWindowPid(rootHwnd);
            processName = GetProcessNameFast(pid, null);
            return MakeHitDict(rootHwnd, pid, processName);
        }

        private sealed class PopupEnumState
        {
            public IntPtr FgHwnd;
            public IntPtr MenuOwner;
            public uint FgPid;
            public uint OwnerPid;
            public bool IncludeGlobalMenus;
            public bool MenuActive;
            public readonly HashSet<IntPtr> Seen = new HashSet<IntPtr>();
            public readonly List<IntPtr> Popups = new List<IntPtr>();

            public bool Callback(IntPtr hWnd, IntPtr lParam)
            {
                if (Popups.Count >= 8) return false;
                if (hWnd == IntPtr.Zero || Seen.Contains(hWnd) || !IsWindowVisible(hWnd)) return true;
                string cls = GetWindowClassName(hWnd);
                bool isMenuCls = (cls == "#32768");
                bool isPopupCls = cls.Length > 0 && "|DropDown|ComboLBox|PopupHost|Xaml_WindowedPopupClass|Chrome_WidgetWin_2|".IndexOf("|" + cls + "|", StringComparison.Ordinal) >= 0;
                if (!isMenuCls && !isPopupCls && !(IncludeGlobalMenus && MenuActive)) return true;

                IntPtr owner = GetWindow(hWnd, GW_OWNER);
                bool ownedByTarget = (owner != IntPtr.Zero && (owner == FgHwnd || (IncludeGlobalMenus && MenuOwner != IntPtr.Zero && owner == MenuOwner)));
                uint hPid = (isMenuCls && IncludeGlobalMenus) ? 0u : GetWindowPid(hWnd);
                bool samePid = (hPid != 0u && (hPid == FgPid || (IncludeGlobalMenus && OwnerPid != 0u && hPid == OwnerPid)));

                bool match = (IncludeGlobalMenus && isMenuCls) ||
                    (isMenuCls && (ownedByTarget || samePid)) ||
                    (isPopupCls && (ownedByTarget || samePid)) ||
                    (IncludeGlobalMenus && MenuActive && ownedByTarget);
                if (!match) return true;
                if (IsHungAppWindow(hWnd) || GetWindowCloakedState(hWnd) != 0) return true;

                if (Seen.Add(hWnd)) Popups.Add(hWnd);
                return Popups.Count < 8;
            }
        }

        public static List<IntPtr> FindVisiblePopupMenuWindows(IntPtr fgHwnd, bool includeGlobalMenus)
        {
            PopupEnumState st = new PopupEnumState
            {
                FgHwnd = fgHwnd,
                FgPid = GetWindowPid(fgHwnd),
                IncludeGlobalMenus = includeGlobalMenus
            };
            if (fgHwnd != IntPtr.Zero) st.Seen.Add(fgHwnd);

            try
            {
                GUITHREADINFO gti = new GUITHREADINFO();
                gti.cbSize = (uint)Marshal.SizeOf(typeof(GUITHREADINFO));
                if (GetGUIThreadInfo(0u, ref gti))
                {
                    st.MenuActive = (gti.flags & (GUI_INMENUMODE | GUI_POPUPMENUMODE)) != 0u;
                    st.MenuOwner = gti.hwndMenuOwner;
                    st.OwnerPid = (st.MenuOwner != IntPtr.Zero) ? GetWindowPid(st.MenuOwner) : 0u;
                    if (includeGlobalMenus && st.MenuActive && st.MenuOwner != IntPtr.Zero && IsWindowVisible(st.MenuOwner) && !IsHungAppWindow(st.MenuOwner) && st.Seen.Add(st.MenuOwner))
                        st.Popups.Add(st.MenuOwner);
                    if (includeGlobalMenus && gti.hwndCapture != IntPtr.Zero)
                    {
                        IntPtr capRoot = GetAncestor(gti.hwndCapture, GA_ROOT);
                        if (capRoot == IntPtr.Zero) capRoot = gti.hwndCapture;
                        if (capRoot != IntPtr.Zero && IsWindowVisible(capRoot) && !IsHungAppWindow(capRoot) &&
                            string.Equals(GetWindowClassName(capRoot), "#32768", StringComparison.Ordinal) && st.Seen.Add(capRoot))
                            st.Popups.Add(capRoot);
                    }
                }
            }
            catch (Exception) { }

            if (fgHwnd != IntPtr.Zero)
            {
                IntPtr enabledPopup = GetWindow(fgHwnd, GW_ENABLEDPOPUP);
                if (enabledPopup != IntPtr.Zero && IsWindowVisible(enabledPopup) && !IsHungAppWindow(enabledPopup) && st.Seen.Add(enabledPopup))
                    st.Popups.Add(enabledPopup);
            }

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
            if (!got) { try { got = (GetWindowRect(hwnd, out r) && r.Right > r.Left && r.Bottom > r.Top); } catch (Exception) { } }
            if (got) { rect = new Rectangle(r.Left, r.Top, r.Right - r.Left, r.Bottom - r.Top); return true; }
            return false;
        }
    }

    internal static class Program
    {
        private const string VERSION = "2.6.0";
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
        private static readonly HashSet<string> InteractiveTypes;
        private static readonly HashSet<string> LeafTypes;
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
            InteractiveControlTypeIds = new Dictionary<int, string>();
            string[] ctNames = "Button,CheckBox,ComboBox,Edit,Hyperlink,ListItem,MenuItem,RadioButton,Slider,Spinner,TabItem,Text,TreeItem,DataItem,Document,SplitButton,HeaderItem".Split(',');
            int[] ctIds = new int[] { 50000, 50002, 50003, 50004, 50005, 50007, 50011, 50013, 50015, 50016, 50019, 50020, 50024, 50029, 50030, 50031, 50035 };
            for (int i = 0; i < ctNames.Length; i++) { InteractiveTypes.Add("ControlType." + ctNames[i]); InteractiveControlTypeIds[ctIds[i]] = ctNames[i]; }

            LeafTypes = new HashSet<string>();
            string[] leafNames = "Button,CheckBox,Edit,Hyperlink,Image,ProgressBar,RadioButton,ScrollBar,Slider,Text,Separator".Split(',');
            for (int i = 0; i < leafNames.Length; i++) LeafTypes.Add("ControlType." + leafNames[i]);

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

        private static readonly string[] ErrorHintRows = (
            "locked|0|Desktop locked/UAC; ask user.\n" +
            "target_elevated|0|Elevated UIPI target; ask user.\n" +
            "input_blocked|0|Blocked by UIPI/UAC; ask user.\n" +
            "target_hung|1|Window hung; wait or switch.\n" +
            "stale_layout|1|Layout changed; refresh status/shot.\n" +
            "stale_element|1|Snapshot stale; re-capture annotate shot.\n" +
            "inactive_session|0|Not active console; ask user.\n" +
            "point_off_screen|0|Point outside monitors.\n" +
            "window_not_found|1|Window missing; check status.\n" +
            "window_minimized|1|Window minimized; restore first.\n" +
            "ambiguous_match|0|Multiple close matches; narrow selector.\n" +
            "wrong_target|1|Target mismatch; inspect hit or re-focus.\n" +
            "clipboard_private|0|Private clipboard refused.\n" +
            "element_not_found|1|Element missing; inspect uia/shot.\n" +
            "wait_timeout|1|Wait timed out; inspect shot.\n" +
            "capture_failed|1|Capture failed; retry.\n" +
            "unauthorized|0|Auth failed; use v2 HMAC.\n" +
            "server_busy|1|Busy; retry.\n" +
            "read_timeout|1|Read timeout; retry."
        ).Split('\n');

        private static string GetErrorHint(string code, out bool retryable)
        {
            retryable = false;
            if (!string.IsNullOrEmpty(code))
            {
                string prefix = code + "|";
                for (int i = 0; i < ErrorHintRows.Length; i++)
                {
                    if (ErrorHintRows[i].StartsWith(prefix, StringComparison.Ordinal))
                    {
                        retryable = ErrorHintRows[i][prefix.Length] == '1';
                        return ErrorHintRows[i].Substring(prefix.Length + 2);
                    }
                }
            }
            return "Check parameters or retry.";
        }

        private static void Fail(Dictionary<string, object> resp, string code, string msg)
        {
            string effCode = string.IsNullOrEmpty(code) ? "internal_error" : code;
            resp["ok"] = false;
            resp["error_code"] = effCode;
            resp["error"] = msg;
            bool retryable;
            string hint = GetErrorHint(effCode, out retryable);
            if (!string.IsNullOrEmpty(hint)) resp["hint"] = hint;
            resp["retryable"] = retryable;
        }

        private static void AttachSession(Dictionary<string, object> resp, int sessionId, bool isActiveConsole)
        {
            resp["session_id"] = sessionId;
            resp["is_active_console"] = isActiveConsole;
        }

        private static Dictionary<string, object> MakeFocusedDict(WindowInfo w, bool withState)
        {
            var d = new Dictionary<string, object> { { "process", w.ProcessName }, { "pid", (int)w.Pid }, { "title", w.Title }, { "hwnd", w.Hwnd.ToInt64() } };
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

        private static void RejectBusyClient(TcpClient client)
        {
            try
            {
                client.NoDelay = true;
                client.SendTimeout = 200;
                using (NetworkStream ns = client.GetStream())
                {
                    byte[] msg = Utf8NoBom.GetBytes("{\"ok\":false,\"error_code\":\"server_busy\",\"error\":\"Too many concurrent connections\",\"hint\":\"Listener was busy; retry the call.\",\"retryable\":true}\n");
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

        private static string SerializeResponse(JavaScriptSerializer json, Dictionary<string, object> resp)
        {
            try { return json.Serialize(resp); }
            catch (Exception ex)
            {
                return json.Serialize(new Dictionary<string, object>
                {
                    { "ok", false }, { "error_code", "internal_error" },
                    { "error", "Serialization error: " + ex.Message },
                    { "hint", "Unexpected serialization error; inspect response fields." },
                    { "retryable", false }
                });
            }
        }

        private static void WriteRawJsonLine(NetworkStream ns, string outJson)
        {
            byte[] outBytes = Utf8NoBom.GetBytes(outJson + "\n");
            ns.Write(outBytes, 0, outBytes.Length);
        }

        private static void WriteJsonResponse(NetworkStream ns, JavaScriptSerializer json, Dictionary<string, object> resp)
        {
            WriteRawJsonLine(ns, SerializeResponse(json, resp));
        }

        private static string MarkDeduplicatedJson(string cachedJson)
        {
            if (string.IsNullOrEmpty(cachedJson)) return cachedJson;
            string s = cachedJson.Trim();
            if (s.Length >= 2 && s[0] == '{' && s[s.Length - 1] == '}')
                return s.Substring(0, s.Length - 1) + ",\"deduplicated\":true}";
            return s;
        }

        private static void HandleClient(TcpClient client)
        {
            JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = 32 * 1024 * 1024 };
            BufferedLineReader reader = new BufferedLineReader();
            bool sessionAuthed = false;
            bool keepAlive = false;
            string pendingServerNonce = null;
            int challengeCount = 0;
            int preAuthEmptyLines = 0;
            Stopwatch authSw = Stopwatch.StartNew();

            using (NetworkStream ns = client.GetStream())
            {
                while (_running)
                {
                    bool allowIdleClose = (keepAlive && sessionAuthed);
                    int idleTimeout;
                    int lineDeadline = READ_DEADLINE_MS;
                    if (allowIdleClose)
                    {
                        idleTimeout = KEEP_ALIVE_IDLE_MS;
                    }
                    else
                    {
                        int remAuth = READ_DEADLINE_MS - (int)authSw.ElapsedMilliseconds;
                        if (remAuth <= 0)
                        {
                            var toResp = new Dictionary<string, object>();
                            Fail(toResp, "read_timeout", "Authentication deadline exceeded");
                            WriteJsonResponse(ns, json, toResp);
                            break;
                        }
                        idleTimeout = remAuth;
                        lineDeadline = remAuth;
                    }
                    Dictionary<string, object> resp = null;
                    string rawJsonToWrite = null;
                    string action = "";
                    bool closeAfter = false;

                    try
                    {
                        string line = reader.ReadLine(ns, MAX_REQ_BYTES, idleTimeout, lineDeadline, allowIdleClose);
                        if (line == null) break;
                        if (string.IsNullOrWhiteSpace(line))
                        {
                            if (!sessionAuthed)
                            {
                                preAuthEmptyLines++;
                                if (preAuthEmptyLines > 32)
                                {
                                    resp = new Dictionary<string, object>();
                                    Fail(resp, "invalid_argument", "Too many empty lines before authentication");
                                    WriteJsonResponse(ns, json, resp);
                                    break;
                                }
                            }
                            continue;
                        }

                        Dictionary<string, object> req;
                        try { req = json.Deserialize<Dictionary<string, object>>(line); }
                        catch (Exception jex)
                        {
                            resp = new Dictionary<string, object>();
                            Fail(resp, "invalid_argument", "Invalid JSON request: " + jex.Message);
                            if (!keepAlive || !sessionAuthed) closeAfter = true;
                            req = null;
                        }

                        if (req == null && resp == null)
                        {
                            resp = new Dictionary<string, object>();
                            Fail(resp, "invalid_argument", "Invalid JSON request");
                            closeAfter = true;
                        }
                        else if (req != null)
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
                                    resp = new Dictionary<string, object>();
                                    Fail(resp, "unauthorized", "Unauthorized");
                                    closeAfter = true;
                                }
                            }
                            else if (!sessionAuthed && !_allowV1)
                            {
                                resp = new Dictionary<string, object>();
                                Fail(resp, "unauthorized", "v2 mutual HMAC authentication required (use auth_challenge/auth or start listener with --allow-v1)");
                                closeAfter = true;
                            }
                            else if (!sessionAuthed && (_tokenBytes == null || !FixedTimeBytesEquals(Utf8NoBom.GetBytes(GetStr(req, "token", "")), _tokenBytes)))
                            {
                                resp = new Dictionary<string, object>();
                                Fail(resp, "unauthorized", "Unauthorized");
                                closeAfter = true;
                            }
                            else
                            {
                                if (keepAlive) sessionAuthed = true;
                                string reqId = GetStr(req, "req_id", "").Trim();
                                bool useDedup = (action != "shutdown" && reqId.Length > 0 && reqId.Length <= 128);
                                if (useDedup)
                                {
                                    ReqDedupCache.Entry dedupEntry;
                                    string cachedJson;
                                    if (_reqDedup.TryBegin(reqId, out dedupEntry, out cachedJson))
                                    {
                                        rawJsonToWrite = MarkDeduplicatedJson(cachedJson);
                                    }
                                    else
                                    {
                                        try
                                        {
                                            resp = Dispatch(req, 0);
                                            resp["req_id"] = reqId;
                                            rawJsonToWrite = SerializeResponse(json, resp);
                                            _reqDedup.Complete(dedupEntry, rawJsonToWrite);
                                            dedupEntry = null;
                                        }
                                        finally
                                        {
                                            if (dedupEntry != null) _reqDedup.Abort(dedupEntry);
                                        }
                                    }
                                }
                                else
                                {
                                    resp = Dispatch(req, 0);
                                    if (action == "shutdown") closeAfter = true;
                                }
                            }
                        }
                    }
                    catch (AgentException aex)
                    {
                        resp = new Dictionary<string, object>();
                        Fail(resp, aex.ErrorCode, aex.Message);
                        if (aex.ErrorCode == "request_too_large" || !keepAlive || !sessionAuthed) closeAfter = true;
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
                        resp = new Dictionary<string, object>();
                        Fail(resp, "internal_error", ex.Message);
                        if (!keepAlive || !sessionAuthed) closeAfter = true;
                    }

                    if (rawJsonToWrite != null) WriteRawJsonLine(ns, rawJsonToWrite);
                    else if (resp != null) WriteJsonResponse(ns, json, resp);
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
            Rectangle vs = Win32.GetVirtualScreenBounds();
            List<MonitorEntry> mons = Win32.EnumerateMonitors();
            int[][] sigs = new int[mons.Count][];
            for (int i = 0; i < mons.Count; i++)
            {
                MonitorEntry m = mons[i];
                Rectangle b = m.Bounds;
                sigs[i] = new int[] { b.X, b.Y, b.Width, b.Height, m.Primary ? -1 : 0, (int)m.DpiX, (int)m.DpiY };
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
            try
            {
                Win32.GUITHREADINFO gti = new Win32.GUITHREADINFO();
                gti.cbSize = (uint)Marshal.SizeOf(typeof(Win32.GUITHREADINFO));
                if (Win32.GetGUIThreadInfo(0u, ref gti))
                {
                    bool inMenu = (gti.flags & Win32.GUI_INMENUMODE) != 0u;
                    bool inPopup = (gti.flags & Win32.GUI_POPUPMENUMODE) != 0u;
                    info["in_menu_mode"] = inMenu;
                    info["in_popup_menu"] = inPopup;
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
                            Win32.POINT cPt;
                            cPt.X = gti.rcCaret.Left;
                            cPt.Y = gti.rcCaret.Top;
                            if (Win32.ClientToScreen(gti.hwndCaret, ref cPt))
                            {
                                info["caret_rect"] = new int[] { cPt.X, cPt.Y, Math.Max(1, cw), ch };
                                info["caret_blinking"] = (gti.flags & Win32.GUI_CARETBLINKING) != 0u;
                            }
                        }
                    }
                }
            }
            catch (Exception) { }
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
            Rectangle vs = Win32.GetVirtualScreenBounds();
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
            List<MonitorEntry> mons = Win32.EnumerateMonitors();
            if (monitorIndex < 0 || monitorIndex >= mons.Count)
                throw new AgentException("invalid_monitor", "Monitor index out of range: " + monitorIndex, monitorIndex, mons.Count);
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

        private static void CaptureScreenToSurface(Rectangle b, int outW, int outH, DibSurface dst)
        {
            dst.Ensure(outW, outH);
            IntPtr screenDc = Win32.GetDC(IntPtr.Zero);
            if (screenDc == IntPtr.Zero)
                throw new AgentException("capture_failed", "GetDC(NULL) failed", 0, 0);
            try
            {
                bool ok;
                if (outW == b.Width && outH == b.Height)
                {
                    ok = Win32.BitBlt(dst.Hdc, 0, 0, outW, outH, screenDc, b.X, b.Y, Win32.SRCCOPY);
                }
                else
                {
                    Win32.SetStretchBltMode(dst.Hdc, Win32.STRETCH_HALFTONE);
                    Win32.SetBrushOrgEx(dst.Hdc, 0, 0, IntPtr.Zero);
                    ok = Win32.StretchBlt(dst.Hdc, 0, 0, outW, outH, screenDc, b.X, b.Y, b.Width, b.Height, Win32.SRCCOPY);
                }
                if (!ok)
                    throw new AgentException("capture_failed", "Screen BitBlt/StretchBlt failed", 0, 0);
                Win32.GdiFlush();
            }
            finally
            {
                Win32.ReleaseDC(IntPtr.Zero, screenDc);
            }
        }

        private static string CaptureQuickFrameHash(int monitorIndex, bool virtualScreen, bool activeWindow, Rectangle? region, int maxWidth)
        {
            lock (_captureLock)
            {
                Rectangle b = ResolveCaptureBounds(monitorIndex, virtualScreen, activeWindow, region);
                int outW = b.Width;
                int outH = b.Height;
                if (maxWidth >= 64 && b.Width > maxWidth)
                {
                    outW = maxWidth;
                    outH = Math.Max(1, (int)Math.Round(b.Height * (maxWidth / (double)b.Width)));
                }
                CaptureScreenToSurface(b, outW, outH, _capSurface);
                return ComputeFrameHash(_capSurface);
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

        private static Regex CompileTitleRegex(string pattern)
        {
            if (string.IsNullOrEmpty(pattern)) return null;
            if (pattern.Length > 512)
                throw new AgentException("invalid_argument", "title_regex exceeds 512 character limit", 0, 0);
            try { return new Regex(pattern, RegexOptions.IgnoreCase, TimeSpan.FromMilliseconds(200)); }
            catch (ArgumentException ex)
            {
                throw new AgentException("invalid_argument", "Invalid title_regex: " + ex.Message, 0, 0);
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
                    throw new AgentException("window_not_found", "Window not found for selector", 0, 0);
                bgWin = matchedWins[0];
                foreach (WindowInfo cand in matchedWins)
                {
                    if (!cand.Cloaked && StaWorker.IsWindowOnCurrentDesktop(cand.Hwnd)) { bgWin = cand; break; }
                }
                if (Win32.IsIconic(bgWin.Hwnd))
                    throw new AgentException("window_minimized", "Cannot capture minimized window with PrintWindow: " + bgWin.Title, 0, 0);
                if (Win32.IsHungAppWindow(bgWin.Hwnd))
                    throw new AgentException("target_hung", "Target window is not responding: " + bgWin.Title, 0, 0);
            }
            else if (winSel != null && !string.IsNullOrEmpty(winSel.ExcludeTitle))
            {
                throw new AgentException("invalid_argument", "exclude_title requires window, process, title_regex, or hwnd", 0, 0);
            }

            List<Dictionary<string, object>> uiaForAnnotate = null;
            IntPtr targetHwndForAnnotate = IntPtr.Zero;
            if (annotate)
            {
                targetHwndForAnnotate = (bgWin != null) ? bgWin.Hwnd : Win32.GetForegroundWindow();
                bool tmpTrunc, tmpTimedOut;
                string tmpBackend;
                uiaForAnnotate = GetUiaElements(targetHwndForAnnotate, GetInt(req, "annotate_max", 60), GetInt(req, "annotate_depth", 8), GetInt(req, "annotate_timeout_ms", 2000), out tmpTrunc, out tmpTimedOut, out tmpBackend);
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
                        throw new AgentException("invalid_window_rect", "Unable to read bounds for window: " + bgWin.Title, 0, 0);
                    int ww = rawWr.Right - rawWr.Left;
                    int wh = rawWr.Bottom - rawWr.Top;
                    b = new Rectangle(rawWr.Left, rawWr.Top, ww, wh);
                    _winSurface.Ensure(ww, wh);
                    bool printed = Win32.PrintWindow(bgWin.Hwnd, _winSurface.Hdc, Win32.PW_RENDERFULLCONTENT);
                    if (!printed) printed = Win32.PrintWindow(bgWin.Hwnd, _winSurface.Hdc, 0u);
                    if (!printed)
                        throw new AgentException("capture_failed", "PrintWindow failed for window: " + bgWin.Title, 0, 0);

                    outW = ww;
                    outH = wh;
                    if (maxWidth >= 64 && ww > maxWidth)
                    {
                        outW = maxWidth;
                        outH = Math.Max(1, (int)Math.Round(wh * (maxWidth / (double)ww)));
                        _capSurface.Ensure(outW, outH);
                        Win32.SetStretchBltMode(_capSurface.Hdc, Win32.STRETCH_HALFTONE);
                        Win32.SetBrushOrgEx(_capSurface.Hdc, 0, 0, IntPtr.Zero);
                        Win32.StretchBlt(_capSurface.Hdc, 0, 0, outW, outH, _winSurface.Hdc, 0, 0, ww, wh, Win32.SRCCOPY);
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
                    outW = b.Width;
                    outH = b.Height;
                    if (maxWidth >= 64 && b.Width > maxWidth)
                    {
                        outW = maxWidth;
                        outH = Math.Max(1, (int)Math.Round(b.Height * (maxWidth / (double)b.Width)));
                    }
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
                        string annotationId;
                        List<Dictionary<string, object>> elems = AnnotateBitmapWithUia(outBmp, b, sx, sy, uiaForAnnotate, targetHwndForAnnotate, ComputeLayoutHash(), out annotationId);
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
            public int MaxItems, MaxDepth, TimeoutMs;
            public readonly object ResLock = new object();
            public readonly List<Dictionary<string, object>> Results = new List<Dictionary<string, object>>();
            public bool Truncated, TimedOut;
            public string Backend = "com_uia8";
            public int CancelFlag;
            public readonly ManualResetEventSlim Done = new ManualResetEventSlim(false);
        }

        private static void ReleaseComSafe(object obj)
        {
            if (obj != null)
            {
                try { if (Marshal.IsComObject(obj)) Marshal.ReleaseComObject(obj); }
                catch (Exception) { }
            }
        }

        private static bool IsValidUiaRect(double x, double y, double w, double h)
        {
            return !double.IsNaN(x) && !double.IsInfinity(x) &&
                !double.IsNaN(y) && !double.IsInfinity(y) &&
                !double.IsNaN(w) && !double.IsInfinity(w) &&
                !double.IsNaN(h) && !double.IsInfinity(h) &&
                w >= 4.0 && h >= 4.0;
        }

        private static Dictionary<string, object> BuildUiaEntry(
            string role, string name, string aid, bool enabled,
            double x, double y, double w, double h,
            string valStr, string accKey, string acsKey)
        {
            name = TruncateSafe(name, 120);
            var entry = new Dictionary<string, object>
            {
                {"role", role}, {"name", name}, {"id", aid},
                {"enabled", enabled},
                {"rect", new int[] { (int)x, (int)y, (int)w, (int)h }},
                {"center", new int[] { (int)Math.Round(x + w / 2.0), (int)Math.Round(y + h / 2.0) }}
            };
            if (!string.IsNullOrEmpty(valStr) && !string.Equals(valStr, name, StringComparison.Ordinal))
                entry["value"] = TruncateSafe(valStr, 80);
            if (!string.IsNullOrEmpty(accKey)) entry["accelerator_key"] = TruncateSafe(accKey, 40);
            if (!string.IsNullOrEmpty(acsKey)) entry["access_key"] = TruncateSafe(acsKey, 40);
            return entry;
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
                cr.put_AutomationElementMode(1); // AutomationElementMode_Full
                int[] propIds = new int[] { 30000, 30001, 30003, 30005, 30006, 30007, 30010, 30011, 30019, 30022, 30045 };
                for (int i = 0; i < propIds.Length; i++) cr.AddProperty(propIds[i]);

                var seenIds = new HashSet<string>();
                if (job.PopupHwnds != null)
                {
                    for (int pi = 0; pi < job.PopupHwnds.Count; pi++)
                    {
                        if (Interlocked.CompareExchange(ref job.CancelFlag, 0, 0) != 0 || uiaSw.ElapsedMilliseconds >= job.TimeoutMs)
                        {
                            job.TimedOut = true; job.Truncated = true; break;
                        }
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
                    if (rootHr == unchecked((int)0x80131505) || uiaSw.ElapsedMilliseconds >= rpcTo - 30)
                    {
                        job.TimedOut = true; job.Truncated = true;
                    }
                    return true;
                }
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
                            string ridKey = FormatRuntimeId(ridObj);
                            if (ridKey != null && !seenIds.Add(ridKey)) skipNode = true;
                        }

                        if (!skipNode)
                        {
                            object ctObj;
                            if (TryGetComCachedProp(uia, el, 30003, out ctObj))
                                ctId = Convert.ToInt32(ctObj, CultureInfo.InvariantCulture);

                            string roleName;
                            if (InteractiveControlTypeIds.TryGetValue(ctId, out roleName))
                            {
                                object offObj;
                                bool isOffscreen = TryGetComCachedProp(uia, el, 30022, out offObj) && (offObj is bool) && (bool)offObj;
                                object rectObj;
                                double[] rArr = TryGetComCachedProp(uia, el, 30001, out rectObj) ? (rectObj as double[]) : null;
                                bool validRect = !isOffscreen && rArr != null && rArr.Length >= 4 && IsValidUiaRect(rArr[0], rArr[1], rArr[2], rArr[3]);

                                if (validRect)
                                {
                                    object nameObj, aidObj, enObj, pwdObj;
                                    string name = TryGetComCachedProp(uia, el, 30005, out nameObj) ? (nameObj.ToString() ?? "").Trim() : "";
                                    string aid = TryGetComCachedProp(uia, el, 30011, out aidObj) ? (aidObj.ToString() ?? "").Trim() : "";
                                    if (name.Length > 0 || aid.Length > 0 || ctId == 50004)
                                    {
                                        bool isEnabled = !TryGetComCachedProp(uia, el, 30010, out enObj) || !(enObj is bool) || (bool)enObj;
                                        bool isPassword = TryGetComCachedProp(uia, el, 30019, out pwdObj) && (pwdObj is bool) && (bool)pwdObj;
                                        string valStr = null;
                                        if (!isPassword)
                                        {
                                            object valObj;
                                            if (TryGetComCachedProp(uia, el, 30045, out valObj))
                                                valStr = (valObj.ToString() ?? "").Trim();
                                        }
                                        object accObj, akeyObj;
                                        string accStr = TryGetComCachedProp(uia, el, 30006, out accObj) ? (accObj.ToString() ?? "").Trim() : null;
                                        string akeyStr = TryGetComCachedProp(uia, el, 30007, out akeyObj) ? (akeyObj.ToString() ?? "").Trim() : null;
                                        var entry = BuildUiaEntry(roleName, name, aid, isEnabled, rArr[0], rArr[1], rArr[2], rArr[3], valStr, accStr, akeyStr);
                                        lock (job.ResLock)
                                        {
                                            if (job.Results.Count < job.MaxItems) { entry["index"] = job.Results.Count + 1; job.Results.Add(entry); }
                                        }
                                    }
                                }
                            }
                        }

                        if (!skipNode && depth < job.MaxDepth && !LeafControlTypeIds.Contains(ctId))
                        {
                            if (Interlocked.CompareExchange(ref job.CancelFlag, 0, 0) != 0 || uiaSw.ElapsedMilliseconds >= job.TimeoutMs)
                            {
                                job.TimedOut = true; job.Truncated = true;
                            }
                            else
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
                                                if (Interlocked.CompareExchange(ref job.CancelFlag, 0, 0) != 0 || uiaSw.ElapsedMilliseconds >= job.TimeoutMs)
                                                {
                                                    job.TimedOut = true; job.Truncated = true; break;
                                                }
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
                    }
                    catch (Exception) { }
                    finally
                    {
                        ReleaseComSafe(el);
                    }
                }
                if (queue.Count > 0) job.Truncated = true;
                job.Backend = "com_uia8";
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

        private static void RunUiaWalkManaged(UiaWalkJob job, Stopwatch uiaSw)
        {
            job.Backend = "managed_uia2";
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
            cr.Add(AutomationElement.AcceleratorKeyProperty);
            cr.Add(AutomationElement.AccessKeyProperty);
            cr.Add(ValuePattern.ValueProperty);

            var queue = new Queue<UiaNode>();
            var seenIds = new HashSet<string>();
            if (job.PopupHwnds != null)
            {
                for (int pi = 0; pi < job.PopupHwnds.Count; pi++)
                {
                    if (Interlocked.CompareExchange(ref job.CancelFlag, 0, 0) != 0 || uiaSw.ElapsedMilliseconds >= job.TimeoutMs)
                    {
                        job.TimedOut = true; job.Truncated = true; break;
                    }
                    IntPtr pHwnd = job.PopupHwnds[pi];
                    if (pHwnd == IntPtr.Zero || Win32.IsHungAppWindow(pHwnd)) continue;
                    try
                    {
                        AutomationElement pRoot;
                        using (cr.Activate()) { pRoot = AutomationElement.FromHandle(pHwnd); }
                        if (pRoot != null) queue.Enqueue(new UiaNode { El = pRoot, Depth = 0, Cached = true });
                    }
                    catch (Exception) { }
                }
            }
            AutomationElement root = null;
            try
            {
                using (cr.Activate()) { root = AutomationElement.FromHandle(job.Hwnd); }
            }
            catch (Exception) { }
            if (root != null) queue.Enqueue(new UiaNode { El = root, Depth = 0, Cached = true });
            if (queue.Count == 0) return;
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
                string ct = "";

                try
                {
                    string ridKey = FormatRuntimeId(el.GetCachedPropertyValue(AutomationElement.RuntimeIdProperty, true));
                    if (ridKey != null && !seenIds.Add(ridKey)) continue;

                    AutomationElement.AutomationElementInformation cur = el.Cached;
                    ControlType ctObj = cur.ControlType;
                    ct = ctObj != null ? ctObj.ProgrammaticName : "";
                    string name = (cur.Name ?? "").Trim();
                    string aid = (cur.AutomationId ?? "").Trim();
                    System.Windows.Rect rect = cur.BoundingRectangle;

                    bool validRect = !cur.IsOffscreen && !rect.IsEmpty && IsValidUiaRect(rect.X, rect.Y, rect.Width, rect.Height);

                    if (validRect && InteractiveTypes.Contains(ct) && (name.Length > 0 || aid.Length > 0 || ct == "ControlType.Edit"))
                    {
                        string valStr = null;
                        if (!cur.IsPassword)
                        {
                            object valObj = el.GetCachedPropertyValue(ValuePattern.ValueProperty, true);
                            if (valObj != null && valObj != AutomationElement.NotSupported)
                                valStr = valObj.ToString().Trim();
                        }
                        var entry = BuildUiaEntry(
                            ct.Replace("ControlType.", ""), name, aid, cur.IsEnabled,
                            rect.X, rect.Y, rect.Width, rect.Height,
                            valStr, (cur.AcceleratorKey ?? "").Trim(), (cur.AccessKey ?? "").Trim());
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

                if (depth < job.MaxDepth && !LeafTypes.Contains(ct))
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

        private static void RunUiaWalkWorker(object state)
        {
            UiaWalkJob job = (UiaWalkJob)state;
            try
            {
                Win32.EnsureThreadDpiAware();
                Stopwatch uiaSw = Stopwatch.StartNew();
                if (!TryRunUiaWalkCom(job, uiaSw))
                    RunUiaWalkManaged(job, uiaSw);
            }
            catch (Exception) { }
            finally
            {
                job.Done.Set();
                _uiaGate.Release();
            }
        }

        private static List<Dictionary<string, object>> GetUiaElements(IntPtr targetHwnd, int maxItems, int maxDepth, int timeoutMs, out bool truncated, out bool timedOut, out string backend)
        {
            truncated = false;
            timedOut = false;
            backend = "com_uia8";
            maxItems = Math.Max(1, Math.Min(300, maxItems));
            maxDepth = Math.Max(1, Math.Min(16, maxDepth));
            timeoutMs = Math.Max(200, Math.Min(10000, timeoutMs));

            IntPtr fgNow = Win32.GetForegroundWindow();
            bool isFgWalk = (targetHwnd == IntPtr.Zero || targetHwnd == fgNow);
            IntPtr hwnd = (targetHwnd != IntPtr.Zero) ? targetHwnd : fgNow;
            if (hwnd == IntPtr.Zero) return new List<Dictionary<string, object>>();
            IntPtr rootHwnd = Win32.GetAncestor(hwnd, Win32.GA_ROOT);
            if (rootHwnd == IntPtr.Zero) rootHwnd = hwnd;
            if (Win32.IsHungAppWindow(rootHwnd) || Win32.IsHungAppWindow(hwnd))
                throw new AgentException("target_hung", "Target foreground window is not responding", 0, 0);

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
            backend = job.Backend;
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

        private static bool VerifyTargetExpectations(IntPtr rootHwnd, IntPtr rawHwnd, uint hitPid, string hitProc, Dictionary<string, object> req, Dictionary<string, object> resp, string targetDesc)
        {
            string expectProc = GetStr(req, "expect_process", "").Trim();
            int expectPid = GetInt(req, "expect_pid", 0);
            long expectHwnd = GetLong(req, "expect_hwnd", 0L);
            if (expectPid < 0 || expectHwnd < 0L)
                throw new AgentException("invalid_argument", "expect_pid and expect_hwnd must be >= 0", 0, 0);
            if (!string.IsNullOrEmpty(expectProc) &&
                !string.Equals(NormalizeProcessName(hitProc), NormalizeProcessName(expectProc), StringComparison.OrdinalIgnoreCase))
            {
                resp["expected_process"] = expectProc;
                Fail(resp, "wrong_target", targetDesc + " is process '" + hitProc + "' (pid=" + hitPid + ") instead of expected '" + expectProc + "'");
                return false;
            }
            if (expectPid > 0 && (int)hitPid != expectPid)
            {
                resp["expected_pid"] = expectPid;
                Fail(resp, "wrong_target", targetDesc + " is pid " + hitPid + " ('" + hitProc + "') instead of expected pid " + expectPid);
                return false;
            }
            if (expectHwnd > 0L && rootHwnd.ToInt64() != expectHwnd && rawHwnd.ToInt64() != expectHwnd)
            {
                resp["expected_hwnd"] = expectHwnd;
                Fail(resp, "wrong_target", targetDesc + " is hwnd " + rootHwnd.ToInt64() + " ('" + hitProc + "') instead of expected hwnd " + expectHwnd);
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
            return VerifyTargetExpectations(rootHwnd, rawHwnd, hitPid, hitProc, req, resp, "Point (" + x + ", " + y + ")");
        }

        private static bool CheckExpectProcessOnHwnd(IntPtr hwnd, Dictionary<string, object> req, Dictionary<string, object> resp)
        {
            string expectProc = GetStr(req, "expect_process", "").Trim();
            int expectPid = GetInt(req, "expect_pid", 0);
            long expectHwnd = GetLong(req, "expect_hwnd", 0L);
            if (string.IsNullOrEmpty(expectProc) && expectPid == 0 && expectHwnd == 0L) return true;
            IntPtr root = (hwnd != IntPtr.Zero) ? Win32.GetAncestor(hwnd, Win32.GA_ROOT) : IntPtr.Zero;
            if (root == IntPtr.Zero) root = hwnd;
            uint hitPid = Win32.GetWindowPid(root);
            string hitProc = Win32.GetProcessNameFast(hitPid, null);
            resp["hit"] = Win32.MakeHitDict(root, hitPid, hitProc);
            return VerifyTargetExpectations(root, hwnd, hitPid, hitProc, req, resp, "Foreground window");
        }

        private static bool TryResolveAnnotatedCenter(Dictionary<string, object> req, Dictionary<string, object> resp, out int cx, out int cy)
        {
            cx = 0; cy = 0;
            Dictionary<string, object> el; string ec, em;
            if (!TryResolveAnnotatedElement(GetInt(req, "uia_index", 0), GetStr(req, "annotation_id", ""), out el, out ec, out em))
            { Fail(resp, ec, em); return false; }
            if (!TryComputeCenterFromElement(el, out cx, out cy))
            { Fail(resp, "element_not_found", "Annotated element missing center"); return false; }
            resp["matched"] = el;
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
            return action != "batch" && !(action == "click_uia" && batchDepth == 0) && IsMutatingAction(action);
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

        private static void HandleWaitFor(Dictionary<string, object> req, Dictionary<string, object> resp, Stopwatch sw, int batchDepth)
        {
            string winTitle = GetStr(req, "window_title", "").Trim();
            string activeWin = GetStr(req, "active_window", "").Trim();
            WindowSelector baseSel = ParseWindowSelector(req, null, false);
            bool hasStructWin = baseSel.HasPositiveFilter;
            string uiaText = GetStr(req, "uia_text", "").Trim();
            string roleFilter = GetStr(req, "role", "").Trim();
            bool frameChange = GetBool(req, "frame_change");
            string fromHash = GetStr(req, "from_frame_hash", "").Trim();

            if (string.IsNullOrEmpty(winTitle) && string.IsNullOrEmpty(activeWin) && !hasStructWin && string.IsNullOrEmpty(uiaText) && !frameChange)
            {
                Fail(resp, "invalid_argument", "wait_for requires at least one condition");
                return;
            }

            WindowSelector winSel = null;
            if (!string.IsNullOrEmpty(winTitle) || (hasStructWin && string.IsNullOrEmpty(activeWin)))
            {
                winSel = new WindowSelector { Query = winTitle, Process = baseSel.Process, TitleRegex = baseSel.TitleRegex, ExcludeTitle = baseSel.ExcludeTitle, Hwnd = baseSel.Hwnd };
            }
            WindowSelector activeSel = null;
            if (!string.IsNullOrEmpty(activeWin))
            {
                activeSel = new WindowSelector { Query = activeWin, Process = baseSel.Process, TitleRegex = baseSel.TitleRegex, ExcludeTitle = baseSel.ExcludeTitle, Hwnd = baseSel.Hwnd };
            }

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

            bool useWinEvents = (winSel != null) || (activeSel != null);
            if (useWinEvents) StaWorker.AcquireWindowEventWaiter();
            try
            {
                while (_running)
                {
                    if (IsLocked()) { resp["locked"] = true; Fail(resp, "locked", "Screen is locked or on secure desktop"); return; }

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
                    if (allMatched && !string.IsNullOrEmpty(uiaText))
                    {
                        bool t1, t2;
                        string uBackend;
                        Dictionary<string, object> found = SelectBestUiaMatch(GetUiaElements(IntPtr.Zero, uiaMax, uiaDepth, Math.Max(200, Math.Min(2000, timeoutMs - (int)sw.ElapsedMilliseconds)), out t1, out t2, out uBackend), uiaText, roleFilter);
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
                Fail(resp, "locked", "Screen is locked or on secure desktop");
                AttachSession(resp, sessionId, isActiveConsole); resp["exec_ms"] = sw.ElapsedMilliseconds;
                return resp;
            }

            if (isMutating || action == "wait_for") Win32.PulseExecutionState();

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
                        string uiaBackend;
                        resp["elements"] = GetUiaElements(IntPtr.Zero, GetInt(req, "max", 60), GetInt(req, "depth", 8), GetInt(req, "timeout_ms", 2500), out uiaTruncated, out uiaTimedOut, out uiaBackend);
                        resp["truncated"] = uiaTruncated; resp["timed_out"] = uiaTimedOut; resp["uia_backend"] = uiaBackend; resp["screen"] = GetScreenInfo();
                        break;

                    case "wait_for":
                        HandleWaitFor(req, resp, sw, batchDepth);
                        break;

                    case "focus":
                        WindowSelector focusSel = ParseWindowSelector(req, "query", false);
                        if (!focusSel.HasPositiveFilter) { Fail(resp, "invalid_argument", "Focus requires query, process, title_regex, or hwnd"); break; }
                        string fState = GetStr(req, "state", "focus").Trim().ToLowerInvariant();
                        if (string.IsNullOrEmpty(fState)) fState = "focus";
                        if (fState != "focus" && fState != "maximize" && fState != "minimize" && fState != "restore" && fState != "close")
                        { Fail(resp, "invalid_argument", "Invalid focus state: " + fState); break; }
                        Rectangle? fRect; string fRectErr;
                        if (!TryParseRectArray(req, "rect", out fRect, out fRectErr)) { Fail(resp, "invalid_argument", fRectErr); break; }
                        List<WindowInfo> matchedWins = Win32.EnumerateTopLevelWindows(focusSel, 0, false);
                        if (matchedWins.Count == 0) { Fail(resp, "window_not_found", "Window not found for focus selector"); break; }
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
                                Fail(resp, "ambiguous_match", "Refusing to close: " + matchedWins.Count + " windows matched focus selector");
                                resp["matched_count"] = matchedWins.Count;
                                resp["candidates"] = candidates;
                                break;
                            }
                            Win32.CheckTargetWindowAccess(targetWin.Hwnd, true);
                            if (!Win32.PostMessage(targetWin.Hwnd, 0x0010u, IntPtr.Zero, IntPtr.Zero))
                            { Fail(resp, "input_blocked", "Failed to post WM_CLOSE (possible UIPI/UAC)"); break; }
                            Thread.Sleep(150);
                            resp["state"] = fState; resp["focused"] = MakeFocusedDict(targetWin, false);
                            resp["matched_count"] = matchedWins.Count;
                            AttachPostAction(req, resp, batchDepth);
                            break;
                        }
                        if (Win32.IsHungAppWindow(targetWin.Hwnd))
                        { Fail(resp, "target_hung", "Target window is not responding: " + targetWin.Title); break; }
                        if (fRect.HasValue) Win32.CheckTargetWindowAccess(targetWin.Hwnd, true);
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
                        if (!PerformPointHitCheck(clickX, clickY, req, resp)) break;
                        Win32.MouseClick(clickX, clickY, GetBool(req, "right"), GetBool(req, "double"), GetBool(req, "middle"));
                        Thread.Sleep(ClampWait(req, "wait_ms", 350));
                        AttachPostAction(req, resp, batchDepth);
                        break;

                    case "click_uia":
                        string uq = GetStr(req, "query", "").Trim();
                        if (string.IsNullOrEmpty(uq)) { Fail(resp, "invalid_argument", "click_uia query must not be empty"); break; }
                        IntPtr fgBeforeWalk = Win32.GetForegroundWindow();
                        uint fgBeforePid = Win32.GetWindowPid(fgBeforeWalk);
                        bool cTrunc, cTimed;
                        string cBackend;
                        List<Dictionary<string, object>> uiaElems = GetUiaElements(fgBeforeWalk, GetInt(req, "max", 80), GetInt(req, "depth", 8), GetInt(req, "timeout_ms", 2500), out cTrunc, out cTimed, out cBackend);
                        Dictionary<string, object> matchedEl = SelectBestUiaMatch(uiaElems, uq, GetStr(req, "role", "").Trim());
                        if (matchedEl == null)
                        {
                            Fail(resp, "element_not_found", "UIA element not found: " + uq);
                            resp["scanned"] = uiaElems.Count; resp["truncated"] = cTrunc; resp["timed_out"] = cTimed;
                            break;
                        }
                        bool lockTaken = false;
                        try
                        {
                            if (batchDepth == 0)
                            {
                                Monitor.Enter(_inputLock, ref lockTaken);
                                if (IsLocked()) { resp["locked"] = true; Fail(resp, "locked", "Screen is locked or on secure desktop"); break; }
                                int curSid; bool curActive; GetSessionState(out curSid, out curActive);
                                if (!CheckMutatingGuardrails(req, resp, curSid, curActive, sw)) return resp;
                            }
                            IntPtr fgNowClick = Win32.GetForegroundWindow();
                            if (fgBeforeWalk != IntPtr.Zero && fgNowClick != fgBeforeWalk && Win32.GetWindowPid(fgNowClick) != fgBeforePid)
                            {
                                Fail(resp, "stale_element", "Foreground window changed during click_uia");
                                break;
                            }
                            int uiaCx, uiaCy;
                            if (!TryComputeCenterFromElement(matchedEl, out uiaCx, out uiaCy))
                            { Fail(resp, "element_not_found", "UIA element missing center: " + uq); break; }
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
                        if (!CheckExpectProcessOnHwnd(Win32.GetForegroundWindow(), req, resp)) break;
                        Win32.CheckTargetWindowAccess(Win32.GetForegroundWindow(), true);
                        SendComboString(GetStr(req, "combo", ""));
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
                        else { Fail(resp, "invalid_argument", "Invalid clipboard mode: " + mode); }
                        break;

                    case "sleep":
                        Thread.Sleep(ClampWait(req, "ms", 300));
                        break;

                    case "batch":
                        if (batchDepth >= 1) { Fail(resp, "nested_batch", "Nested batch actions are not allowed"); break; }
                        var stepsObj = req.ContainsKey("steps") ? req["steps"] as System.Collections.ArrayList : null;
                        if (stepsObj == null) { Fail(resp, "invalid_argument", "Batch requires a 'steps' array"); break; }
                        if (stepsObj.Count > MAX_BATCH_STEPS) { Fail(resp, "invalid_argument", "Batch exceeds max steps (" + MAX_BATCH_STEPS + ")"); break; }
                        string batchExpProc = GetStr(req, "expect_process", "").Trim();
                        int batchExpPid = GetInt(req, "expect_pid", 0);
                        long batchExpHwnd = GetLong(req, "expect_hwnd", 0L);
                        if (batchExpPid < 0 || batchExpHwnd < 0L)
                        { Fail(resp, "invalid_argument", "expect_pid and expect_hwnd must be >= 0"); break; }
                        int completedSteps = 0;
                        bool lastStepHadShot = false;
                        int batchWaitRemMs = MAX_BATCH_WAIT_TOTAL_MS;
                        bool batchLockHeld = false;
                        try
                        {
                            for (int stepIdx = 0; stepIdx < stepsObj.Count; stepIdx++)
                            {
                                if (!_running) break;
                                var stepReq = stepsObj[stepIdx] as Dictionary<string, object>;
                                if (stepReq == null)
                                { Fail(resp, "invalid_argument", "Batch step must be a JSON object"); resp["failed_step_index"] = stepIdx; resp["completed_steps"] = completedSteps; break; }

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
                                            Fail(resp, "stale_layout", "Desktop layout changed since screenshot");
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
                                        Fail(resp, "wait_timeout", "Batch wait_for timeout budget exceeded (" + MAX_BATCH_WAIT_TOTAL_MS + " ms)");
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
                                    resp["error"] = r.ContainsKey("error") ? r["error"] : "Batch step failed";
                                    resp["failed_step_index"] = stepIdx; resp["completed_steps"] = completedSteps;
                                    string[] copyKeys = "error_code,hint,retryable,expected_layout_hash,layout_hash,inputs_sent,inputs_expected,monitor,monitor_count,timed_out,candidates,matched_count,hit,expected_process,expected_pid,expected_hwnd,target_integrity,agent_integrity,matched,elapsed_ms".Split(',');
                                    for (int k = 0; k < copyKeys.Length; k++)
                                        if (r.ContainsKey(copyKeys[k])) resp[copyKeys[k]] = r[copyKeys[k]];
                                    break;
                                }

                                completedSteps++;
                                lastStepHadShot = r.ContainsKey("image");
                                string[] okCopy = "image,frame_hash,annotation_id,timed_out,match".Split(',');
                                for (int k = 0; k < okCopy.Length; k++)
                                    if (r.ContainsKey(okCopy[k])) resp[okCopy[k]] = r[okCopy[k]];
                                if (r.ContainsKey("elements")) { resp["elements"] = r["elements"]; if (r.ContainsKey("truncated")) resp["truncated"] = r["truncated"]; }
                                if (stepAct == "clipboard")
                                {
                                    if (r.ContainsKey("text")) resp["clipboard_text"] = r["text"];
                                    if (r.ContainsKey("clipboard_len")) resp["clipboard_len"] = r["clipboard_len"];
                                    if (r.ContainsKey("verified")) resp["verified"] = r["verified"];
                                }
                            }
                        }
                        finally { if (batchLockHeld) Monitor.Exit(_inputLock); }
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
