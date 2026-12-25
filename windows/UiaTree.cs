using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Threading;

namespace WinSshGui
{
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
        void a(); void b(); void c();
        [PreserveSig] int put_TreeScope(int s);
        void d();
        [PreserveSig] int put_TreeFilter(IUIAutomationCondition f);
        void e();
        [PreserveSig] int put_AutomationElementMode(int m);
    }

    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("d22108aa-8ac5-49a5-837b-37bbb3d7591e")]
    internal interface IUIAutomationElement
    {
        void a(); void b(); void c(); void d(); void e(); void f();
        [PreserveSig] int BuildUpdatedCache(IUIAutomationCacheRequest cr, out IUIAutomationElement r);
        void g(); void h(); void i();
        [PreserveSig] int GetCachedPropertyValueEx(int id, int ign, [MarshalAs(UnmanagedType.Struct)] out object v);
        void j(); void k(); void l(); void m(); void n();
        [PreserveSig] int GetCachedChildren(out IUIAutomationElementArray r);
    }

    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("34723aff-0c9d-49d0-9896-7ab52df8cd8a")]
    internal interface IUIAutomation2
    {
        void a(); void b(); void c(); void d(); void e(); void f(); void g();
        [PreserveSig] int ElementFromHandleBuildCache(IntPtr h, IUIAutomationCacheRequest cr, out IUIAutomationElement el);
        void h(); void i(); void j(); void k(); void l(); void m(); void n();
        [PreserveSig] int get_ControlViewCondition(out IUIAutomationCondition c);
        void o();
        [PreserveSig] int CreateCacheRequest(out IUIAutomationCacheRequest cr);
        void p(); void q(); void r(); void s(); void t(); void u(); void v(); void w();
        void x(); void y(); void z(); void A(); void B(); void C(); void D(); void E();
        void F(); void G(); void H(); void I(); void J(); void K(); void L(); void M();
        void N(); void O(); void P(); void Q(); void R(); void S(); void T(); void U();
        [PreserveSig] int CheckNotSupported([MarshalAs(UnmanagedType.Struct)] object v, out int r);
        void V(); void W(); void X(); void Y(); void Z(); void _0(); void _1();
        [PreserveSig] int put_ConnectionTimeout(uint t);
        void _2();
        [PreserveSig] int put_TransactionTimeout(uint t);
    }

    internal static partial class Win32
    {
        public static readonly Guid ClsidCUIAutomation8 = new Guid("e22ad333-b25f-460c-83d0-0581107395c9");
    }

    internal static partial class Program
    {
        private static readonly SemaphoreSlim _uiaGate = new SemaphoreSlim(2, 2);
        private static readonly Dictionary<int, string> InteractiveControlTypeIds;
        private static readonly HashSet<int> LeafControlTypeIds;

        private sealed class UiaComNode
        {
            public IUIAutomationElement El;
            public int Depth;
            public bool Cached;
        }

        private sealed class UiaWalkJob
        {
            public IntPtr Hwnd;
            public List<IntPtr> Pops;
            public int MaxN, MaxD, ToMs, Canc;
            public readonly object Lk = new object();
            public readonly List<Dictionary<string, object>> Res = new List<Dictionary<string, object>>();
            public bool Tr, To;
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
            if (Interlocked.CompareExchange(ref job.Canc, 0, 0) != 0 || uiaSw.ElapsedMilliseconds >= job.ToMs)
            {
                job.To = true; job.Tr = true;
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

                uint rpcTo = (uint)Math.Max(200, Math.Min(500, job.ToMs));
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
                if (job.Pops != null)
                {
                    for (int pi = 0; pi < job.Pops.Count; pi++)
                    {
                        if (IsUiaExpired(job, uiaSw)) break;
                        IntPtr pHwnd = job.Pops[pi];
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
                    if (rootHr == unchecked((int)0x80131505) || uiaSw.ElapsedMilliseconds >= rpcTo - 30) { job.To = true; job.Tr = true; }
                    return true;
                }
                int visited = 0;

                while (queue.Count > 0 && visited < 800)
                {
                    int curCount;
                    lock (job.Lk) { curCount = job.Res.Count; }
                    if (curCount >= job.MaxN) { job.Tr = true; break; }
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
                                        lock (job.Lk)
                                        {
                                            if (job.Res.Count < job.MaxN) { entry["index"] = job.Res.Count + 1; job.Res.Add(entry); }
                                        }
                                    }
                                }
                            }
                        }

                        if (!skipNode && depth < job.MaxD && !LeafControlTypeIds.Contains(ctId) && !IsUiaExpired(job, uiaSw))
                        {
                            IUIAutomationElement srcEl = el;
                            IUIAutomationElement updatedEl = null;
                            IUIAutomationElementArray kids = null;
                            try
                            {
                                if (!childrenCached)
                                {
                                    int updHr = el.BuildUpdatedCache(cr, out updatedEl);
                                    if (updHr == unchecked((int)0x80131505)) { job.To = true; job.Tr = true; }
                                    srcEl = (updHr == 0) ? updatedEl : null;
                                }
                                if (srcEl != null && srcEl.GetCachedChildren(out kids) == 0 && kids != null)
                                {
                                    int kLen;
                                    if (kids.get_Length(out kLen) == 0 && kLen > 0)
                                    {
                                        int lim = Math.Min(kLen, 80);
                                        if (kLen > 80) job.Tr = true;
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
                if (queue.Count > 0) job.Tr = true;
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

        private static List<Dictionary<string, object>> GetUiaElements(IntPtr th, int maxN, int maxD, int toMs, out bool tr, out bool to)
        {
            tr = false;
            to = false;
            maxN = Math.Max(1, Math.Min(300, maxN));
            maxD = Math.Max(1, Math.Min(16, maxD));
            toMs = Math.Max(200, Math.Min(10000, toMs));

            IntPtr fgNow = Win32.GetForegroundWindow();
            bool isFgWalk = (th == IntPtr.Zero || th == fgNow);
            IntPtr hwnd = (th != IntPtr.Zero) ? th : fgNow;
            if (hwnd == IntPtr.Zero) return new List<Dictionary<string, object>>();
            IntPtr rootHwnd = Win32.GetRootHwnd(hwnd);
            if (Win32.IsHungAppWindow(rootHwnd) || Win32.IsHungAppWindow(hwnd))
                throw new AgentException("target_hung", "Target hung", 0, 0);

            List<IntPtr> popupHwnds = Win32.FindVisiblePopupMenuWindows(rootHwnd, isFgWalk);
            Stopwatch totalSw = Stopwatch.StartNew();
            List<Dictionary<string, object>> res = null;

            for (int attempt = 0; attempt < 2; attempt++)
            {
                int bud = (attempt == 0) ? toMs : (toMs - (int)totalSw.ElapsedMilliseconds);
                if (bud < 200) break;
                if (!_uiaGate.Wait(Math.Min(bud, 1000)))
                {
                    if (attempt == 0) { to = true; tr = true; return new List<Dictionary<string, object>>(); }
                    break;
                }
                UiaWalkJob job = new UiaWalkJob { Hwnd = hwnd, Pops = popupHwnds, MaxN = maxN, MaxD = maxD, ToMs = bud };
                ThreadPool.QueueUserWorkItem(RunUiaWalkWorker, job);
                bool aTimed, aTrunc;
                if (!job.Done.Wait(bud)) { Interlocked.Exchange(ref job.Canc, 1); aTimed = true; aTrunc = true; }
                else { aTimed = job.To; aTrunc = job.Tr; }
                List<Dictionary<string, object>> cur;
                lock (job.Lk) { cur = new List<Dictionary<string, object>>(job.Res); }
                if (attempt == 0) { res = cur; tr = aTrunc; to = aTimed; }
                else { if (cur.Count > res.Count) { res = cur; tr = aTrunc; to = aTimed; } break; }
                if (to || res.Count > 8) break;
                bool hasDom = false;
                for (int i = 0; i < res.Count; i++)
                {
                    string rl = GetStr(res[i], "role", "");
                    if (rl == "Document" || rl == "Hyperlink") { hasDom = true; break; }
                }
                if (hasDom) break;
                string cls = Win32.GetWindowClassName(rootHwnd);
                string proc = NormalizeProcessName(Win32.GetProcessNameFast(Win32.GetWindowPid(rootHwnd), null)).ToLowerInvariant();
                if (!string.Equals(cls, "Chrome_WidgetWin_1", StringComparison.OrdinalIgnoreCase) &&
                    "|chrome|msedge|electron|code|".IndexOf("|" + proc + "|", StringComparison.Ordinal) < 0) break;
                if (toMs - (int)totalSw.ElapsedMilliseconds - 150 < 200) break;
                Thread.Sleep(150);
            }
            return res ?? new List<Dictionary<string, object>>();
        }

        private static Dictionary<string, object> SelectBestUiaMatch(List<Dictionary<string, object>> els, string q, string rf)
        {
            Dictionary<string, object> best = null;
            int bestScore = int.MaxValue;
            bool hasRoleFilter = !string.IsNullOrEmpty(rf);

            foreach (Dictionary<string, object> el in els)
            {
                string elRole = GetStr(el, "role", "");
                if (hasRoleFilter && !string.Equals(elRole, rf, StringComparison.OrdinalIgnoreCase)) continue;
                string elName = GetStr(el, "name", "");
                string elId = GetStr(el, "id", "");
                bool exact = string.Equals(elName, q, StringComparison.OrdinalIgnoreCase) || string.Equals(elId, q, StringComparison.OrdinalIgnoreCase);
                bool sub = exact || elName.IndexOf(q, StringComparison.OrdinalIgnoreCase) >= 0 || elId.IndexOf(q, StringComparison.OrdinalIgnoreCase) >= 0;
                if (!sub) continue;

                bool isText = string.Equals(elRole, "Text", StringComparison.OrdinalIgnoreCase);
                int score = exact ? (isText ? 2 : 1) : (isText ? 4 : 3);
                if (score < bestScore) { bestScore = score; best = el; if (bestScore == 1) break; }
            }
            return best;
        }

        private static void HandleWaitFor(Dictionary<string, object> req, Dictionary<string, object> resp, Stopwatch sw, int batchDepth)
        {
            string winTitle = GetStr(req, "window_title", "").Trim();
            string activeWin = GetStr(req, "active_window", "").Trim();
            string winClosed = GetStr(req, "window_closed", "").Trim();
            WindowSelector baseSel = ParseWindowSelector(req, null, false);
            bool hasStructWin = baseSel.HasPos;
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
    }
}
