using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Imaging;
using System.Globalization;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;

namespace WinSshGui
{
    internal static partial class Program
    {
        private const string VERSION = "4.0.0";
        private const int MAX_BATCH_STEPS = 100;
        private const int MAX_BATCH_WAIT_STEP_MS = 15000;
        private const int MAX_BATCH_WAIT_TOTAL_MS = 60000;
        private const int MAX_CONCURRENT_CLIENTS = 32;
        private const int READ_DEADLINE_MS = 5000;
        private const int KEEP_ALIVE_IDLE_MS = 60000;
        private static int _port = 18799;
        private static string _tokP;
        private static volatile bool _running = true;
        private static volatile TcpListener _listener;
        private static int _actCli = 0;
        private static readonly SemaphoreSlim _cSlots = new SemaphoreSlim(MAX_CONCURRENT_CLIENTS, MAX_CONCURRENT_CLIENTS);
        private static readonly object _inputLock = new object();
        private static readonly int CurPid;
        private static readonly int CurSid;

        static Program()
        {
            ImageCodecInfo[] encs = ImageCodecInfo.GetImageEncoders();
            for (int i = 0; i < encs.Length; i++)
            {
                if (encs[i].FormatID == ImageFormat.Jpeg.Guid) { JpgEnc = encs[i]; break; }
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
                CurPid = me.Id;
                int fallbackSid = me.SessionId;
                try
                {
                    uint sid;
                    CurSid = Win32.ProcessIdToSessionId(unchecked((uint)CurPid), out sid) ? unchecked((int)sid) : fallbackSid;
                }
                catch (Exception) { CurSid = fallbackSid; }
            }
        }

        [MTAThread]
        public static void Main(string[] args)
        {
            try { if (!Win32.SetProcessDpiAwarenessContext(new IntPtr(-4))) Win32.SetProcessDPIAware(); }
            catch { try { Win32.SetProcessDPIAware(); } catch { } }

            string sshDir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".ssh");
            _tokP = Path.Combine(sshDir, "win-ssh-gui.token");

            for (int i = 0; i < args.Length; i++)
            {
                if (args[i] == "--port" && i + 1 < args.Length)
                {
                    int parsed;
                    if (int.TryParse(args[++i], out parsed) && parsed >= 1 && parsed <= 65535) _port = parsed;
                }
                else if (args[i] == "--token-file" && i + 1 < args.Length)
                {
                    _tokP = args[++i];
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
                    string tokDir = Path.GetDirectoryName(_tokP);
                    if (!string.IsNullOrEmpty(tokDir)) EnsureTokenDirectorySecure(tokDir);
                    EnsurePathSafeNoReparsePoints(_tokP);

                    string token = "";
                    if (File.Exists(_tokP))
                    {
                        HardenTokenAcl(_tokP);
                        token = File.ReadAllText(_tokP, Encoding.UTF8).Trim().TrimStart('\uFEFF');
                    }
                    if (string.IsNullOrEmpty(token) || token.Length < 16)
                    {
                        token = RandHex(24);
                        WriteTokenSecurely(_tokP, token);
                    }
                    _tokB = Utf8.GetBytes(token);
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

                    if (!_cSlots.Wait(0))
                    {
                        try
                        {
                            accepted.NoDelay = true; accepted.SendTimeout = 200;
                            using (NetworkStream ns = accepted.GetStream())
                            {
                                byte[] msg = Utf8.GetBytes("{\"ok\":false,\"error_code\":\"server_busy\",\"error\":\"Server busy\"}\n");
                                ns.Write(msg, 0, msg.Length); ns.Flush();
                            }
                        }
                        catch (Exception) { }
                        finally { try { accepted.Close(); } catch (Exception) { } }
                        continue;
                    }

                    Interlocked.Increment(ref _actCli);
                    try { ThreadPool.QueueUserWorkItem(HandleClientWorker, accepted); }
                    catch (Exception)
                    {
                        try { accepted.Close(); } catch (Exception) { }
                        Interlocked.Decrement(ref _actCli);
                        _cSlots.Release();
                    }
                }

                StopListenerSafe();
                int shutdownWaitMs = 0;
                while (Interlocked.CompareExchange(ref _actCli, 0, 0) > 0 && shutdownWaitMs < 2000)
                {
                    Thread.Sleep(25);
                    shutdownWaitMs += 25;
                }
                StaWorker.Stop();
                lock (_captureLock)
                {
                    _capSurface.Dispose();
                    _winSurface.Dispose();
                    if (_bFont != null) { try { _bFont.Dispose(); } catch (Exception) { } _bFont = null; }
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
                                        resp = new Dictionary<string, object> { {"ok", true}, {"action", "auth_challenge"}, {"protocol", 2}, {"proof", ComputeHmacHex(_tokB, "wsg-srv:" + clientNonce)}, {"server_nonce", pendingServerNonce} };
                                    }
                                }
                                else if (action == "auth")
                                {
                                    string expectedNonce = pendingServerNonce; pendingServerNonce = null;
                                    string cliProof = GetStr(req, "proof", "").Trim().ToLowerInvariant();
                                    if (!string.IsNullOrEmpty(expectedNonce) && !string.IsNullOrEmpty(cliProof) &&
                                        FixedTimeBytesEquals(Utf8.GetBytes(cliProof), Utf8.GetBytes(ComputeHmacHex(_tokB, "wsg-cli:" + expectedNonce))))
                                    {
                                        sessionAuthed = true; keepAlive = true;
                                        resp = new Dictionary<string, object> { { "ok", true }, { "action", "auth" }, { "authenticated", true }, { "protocol", 2 }, { "version", VERSION } };
                                    }
                                    else { resp = MakeFail("unauthorized", "Unauthorized"); closeAfter = true; }
                                }
                                else if (!sessionAuthed && !_allowV1) { resp = MakeFail("unauthorized", "v2 auth required"); closeAfter = true; }
                                else if (!sessionAuthed && (_tokB == null || !FixedTimeBytesEquals(Utf8.GetBytes(GetStr(req, "token", "")), _tokB))) { resp = MakeFail("unauthorized", "Unauthorized"); closeAfter = true; }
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
                Interlocked.Decrement(ref _actCli);
                _cSlots.Release();
                if (!_running) StopListenerSafe();
            }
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

        private static bool CheckMutatingGuardrails(Dictionary<string, object> req, Dictionary<string, object> resp, int sid, bool act, Stopwatch sw)
        {
            string expectedLayout = GetStr(req, "expected_layout_hash", "").Trim();
            if (GetBool(req, "require_active_console") && !act)
            {
                Fail(resp, "inactive_session", "Inactive session");
                AttachSession(resp, sid, false); resp["exec_ms"] = sw.ElapsedMilliseconds;
                return false;
            }
            if (!string.IsNullOrEmpty(expectedLayout))
            {
                string currentLayout = ComputeLayoutHash();
                if (!string.Equals(expectedLayout, currentLayout, StringComparison.OrdinalIgnoreCase))
                {
                    Fail(resp, "stale_layout", "Layout changed");
                    resp["expected_layout_hash"] = expectedLayout; resp["layout_hash"] = currentLayout;
                    AttachSession(resp, sid, act); resp["exec_ms"] = sw.ElapsedMilliseconds;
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

        private static Dictionary<string, object> DispatchCore(Dictionary<string, object> req, int batchDepth, string action)
        {
            Stopwatch sw = Stopwatch.StartNew();
            bool locked = IsLocked();
            int sessionId; bool isActiveConsole;
            GetSessionState(out sessionId, out isActiveConsole);

            var resp = new Dictionary<string, object> { { "ok", true }, { "action", action }, { "locked", locked } };

            if (action == "ping")
            {
                resp["version"] = VERSION; resp["port"] = _port; resp["pid"] = CurPid;
                resp["ram_mb"] = Win32.GetSelfRamMb();
                resp["auth_v2_required"] = !_allowV1;
                AttachSession(resp, sessionId, isActiveConsole);
                resp["active_hwnd"] = Win32.GetForegroundWindow().ToInt64();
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
                        resp["truncated"] = uiaTruncated; resp["timed_out"] = uiaTimedOut; resp["uia_backend"] = "com_uia8"; resp["screen"] = GetScreenInfo(); resp["layout_hash"] = ComputeLayoutHash();
                        break;

                    case "wait_for":
                        HandleWaitFor(req, resp, sw, batchDepth);
                        break;

                    case "focus":
                        WindowSelector focusSel = ParseWindowSelector(req, "query", false);
                        if (!focusSel.HasPos) { Fail(resp, "invalid_argument", "Missing focus selector"); break; }
                        string fState = GetStr(req, "state", "focus").Trim().ToLowerInvariant();
                        if (string.IsNullOrEmpty(fState)) fState = "focus";
                        if (fState != "focus" && fState != "maximize" && fState != "minimize" && fState != "restore" && fState != "close")
                        { Fail(resp, "invalid_argument", "Invalid state"); break; }
                        Rectangle? fRect; string fRectErr;
                        if (!TryParseRectArray(req, "rect", out fRect, out fRectErr)) { Fail(resp, "invalid_argument", fRectErr); break; }
                        List<WindowInfo> matchedWins = Win32.EnumerateTopLevelWindows(focusSel, 0, false);
                        if (matchedWins.Count == 0) { Fail(resp, "window_not_found", "Window not found"); resp["open_windows"] = OpenWins(); break; }
                        WindowInfo targetWin = matchedWins[0];
                        foreach (WindowInfo cand in matchedWins)
                        {
                            if (!cand.Clk && StaWorker.IsWindowOnCurrentDesktop(cand.Hwnd)) { targetWin = cand; break; }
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
                        int dragX1, dragY1, dragX2, dragY2;
                        if (!ReqInt(req, "x1", out dragX1) || !ReqInt(req, "y1", out dragY1) ||
                            !ReqInt(req, "x2", out dragX2) || !ReqInt(req, "y2", out dragY2))
                        { Fail(resp, "invalid_argument", "drag needs x1,y1,x2,y2"); break; }
                        if (!PerformPointHitCheck(dragX1, dragY1, req, resp)) break;
                        Win32.MouseDrag(dragX1, dragY1, dragX2, dragY2, GetInt(req, "steps", 12), GetInt(req, "step_ms", 15), GetBool(req, "right"));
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
                            Dictionary<string, object> mEl = resp["matched"] as Dictionary<string, object>;
                            string mRole = GetStr(mEl, "role", "");
                            if (!string.IsNullOrEmpty(mRole) && "|edit|document|combobox|spinner|".IndexOf("|" + mRole.ToLowerInvariant() + "|", StringComparison.Ordinal) < 0)
                                resp["warning"] = "uia_index matched non-editable role=" + mRole;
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
                        int failedStep = -1;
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
                                        failedStep = stepIdx;
                                        break;
                                    }
                                }
                                var stepReq = stepsObj[stepIdx] as Dictionary<string, object>;
                                if (stepReq == null)
                                { Fail(resp, "invalid_argument", "Invalid step"); failedStep = stepIdx; break; }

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
                                            failedStep = stepIdx;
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
                                    failedStep = stepIdx;
                                    break;
                                }

                                if (stepAct == "wait_for")
                                {
                                    if (batchLockHeld) { Monitor.Exit(_inputLock); batchLockHeld = false; }
                                    if (batchWaitRemMs < 200)
                                    {
                                        Fail(resp, "wait_timeout", "Wait budget exceeded");
                                        resp["matched"] = false;
                                        failedStep = stepIdx;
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
                                    failedStep = stepIdx;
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
                                foreach (string k in new string[] { "image", "frame_hash", "annotation_id", "timed_out", "match", "warning" })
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
                        if (failedStep >= 0) resp["failed_step_index"] = failedStep;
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
                else if (aex.ErrorCode == "window_not_found") { resp["open_windows"] = OpenWins(); }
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
    }
}
