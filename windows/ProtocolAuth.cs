using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Net.Sockets;
using System.Security.AccessControl;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;

namespace WinSshGui
{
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

    internal sealed class ReqDedupCache
    {
        internal sealed class Entry
        {
            public string Key, Json;
            public int Sz;
            public long Touch;
            public DateTime Exp;
            public bool Comp;
            public readonly ManualResetEventSlim Done = new ManualResetEventSlim(false);
        }

        private const int MAX_ENTRIES = 64;
        private const int TTL_SECONDS = 60;
        private const int MAX_CACHE_BYTES = 16 * 1024 * 1024;
        private readonly object _lock = new object();
        private readonly Dictionary<string, Entry> _map = new Dictionary<string, Entry>(StringComparer.Ordinal);
        private int _totB = 0;
        private long _tick = 0;

        private void RemoveLocked(Entry e)
        {
            if (e != null && _map.Remove(e.Key))
            {
                _totB -= e.Sz;
                if (_totB < 0) _totB = 0;
            }
        }

        private void EvictLocked(DateTime now)
        {
            List<Entry> expired = null;
            foreach (Entry e in _map.Values)
            {
                if (e.Comp && now >= e.Exp)
                {
                    if (expired == null) expired = new List<Entry>();
                    expired.Add(e);
                }
            }
            if (expired != null) for (int i = 0; i < expired.Count; i++) RemoveLocked(expired[i]);

            while (_map.Count > MAX_ENTRIES || (_map.Count > 1 && _totB > MAX_CACHE_BYTES))
            {
                Entry victim = null;
                foreach (Entry e in _map.Values)
                    if (e.Comp && (victim == null || e.Touch < victim.Touch)) victim = e;
                if (victim == null) break;
                RemoveLocked(victim);
            }
        }

        public bool TryBegin(string reqId, out Entry oe, out string cj)
        {
            oe = null;
            cj = null;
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
                        if (cur.Comp) { cj = cur.Json; return true; }
                        inFlight = cur;
                    }
                    else
                    {
                        Entry fresh = new Entry { Key = reqId, Touch = ++_tick, Exp = now.AddSeconds(TTL_SECONDS) };
                        _map[reqId] = fresh;
                        EvictLocked(now);
                        oe = fresh;
                        return false;
                    }
                }
                if (inFlight != null)
                {
                    if (!inFlight.Done.Wait(30000)) throw new TimeoutException("Dedup wait timeout");
                    lock (_lock)
                    {
                        if (inFlight.Comp && inFlight.Json != null) { cj = inFlight.Json; return true; }
                    }
                }
            }
        }

        public void Complete(Entry entry, string jp)
        {
            if (entry == null) return;
            lock (_lock)
            {
                entry.Json = jp;
                entry.Sz = jp != null ? jp.Length * 2 : 0;
                entry.Touch = ++_tick;
                entry.Exp = DateTime.UtcNow.AddSeconds(TTL_SECONDS);
                entry.Comp = true;
                _totB += entry.Sz;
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

        public string ReadLine(NetworkStream ns, int maxB, int idleMs, int lineMs, bool retNull)
        {
            using (MemoryStream ms = new MemoryStream())
            {
                Stopwatch sw = !retNull ? Stopwatch.StartNew() : null;
                while (true)
                {
                    if (_pos < _len)
                    {
                        if (sw == null) sw = Stopwatch.StartNew();
                        int avail = _len - _pos;
                        int nl = Array.IndexOf(_buf, (byte)'\n', _pos, avail);
                        int copyLen = (nl >= 0) ? (nl - _pos) : avail;
                        if (ms.Length + copyLen > maxB) throw new AgentException("request_too_large", "Request > 1 MB", maxB, 0);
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

                    int waitMs = (sw == null) ? idleMs : (lineMs - (int)sw.ElapsedMilliseconds);
                    if (sw != null && waitMs <= 0) throw new TimeoutException("Read timeout");

                    ns.ReadTimeout = waitMs;
                    int n;
                    try { n = ns.Read(_buf, 0, _buf.Length); }
                    catch (IOException ex)
                    {
                        SocketException sex = ex.InnerException as SocketException;
                        bool isTo = (sex != null && sex.SocketErrorCode == SocketError.TimedOut);
                        if (sw == null && isTo && retNull) return null;
                        if (isTo || (sw != null && sw.ElapsedMilliseconds >= lineMs)) throw new TimeoutException("Read timeout");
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

    internal static partial class Program
    {
        private const int MAX_REQ_BYTES = 1024 * 1024;
        private static bool _allowV1 = false;
        private static byte[] _tokB;
        private static readonly ReqDedupCache _reqDedup = new ReqDedupCache();
        private static readonly UTF8Encoding Utf8 = new UTF8Encoding(false);

        private static void Fail(Dictionary<string, object> resp, string code, string msg)
        {
            resp["ok"] = false;
            resp["error_code"] = string.IsNullOrEmpty(code) ? "internal_error" : code;
            resp["error"] = msg;
        }

        private static Dictionary<string, object> MakeFail(string code, string msg)
        {
            var d = new Dictionary<string, object>();
            Fail(d, code, msg);
            return d;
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

                byte[] data = Utf8.GetBytes(token);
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
                byte[] digest = hmac.ComputeHash(Utf8.GetBytes(message));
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
            byte[] outBytes = Utf8.GetBytes(outJson + "\n");
            ns.Write(outBytes, 0, outBytes.Length);
        }

        private static string MarkDeduplicatedJson(string cj)
        {
            if (string.IsNullOrEmpty(cj)) return cj;
            string s = cj.Trim();
            if (s.Length >= 2 && s[0] == '{' && s[s.Length - 1] == '}')
                return s.Substring(0, s.Length - 1) + ",\"deduplicated\":true}";
            return s;
        }

        private static bool TryParseRectArray(Dictionary<string, object> d, string k, out Rectangle? r, out string err)
        {
            r = null;
            err = null;
            object raw;
            if (d == null || !d.TryGetValue(k, out raw) || raw == null) return true;
            System.Collections.ArrayList arr = raw as System.Collections.ArrayList;
            if (arr == null || arr.Count != 4) { err = "Invalid " + k; return false; }
            try
            {
                int rx = Convert.ToInt32(arr[0], CultureInfo.InvariantCulture);
                int ry = Convert.ToInt32(arr[1], CultureInfo.InvariantCulture);
                int rw = Convert.ToInt32(arr[2], CultureInfo.InvariantCulture);
                int rh = Convert.ToInt32(arr[3], CultureInfo.InvariantCulture);
                if (rw <= 0 || rh <= 0) { err = "Invalid " + k; return false; }
                r = new Rectangle(rx, ry, rw, rh);
                return true;
            }
            catch (Exception) { err = "Invalid " + k; return false; }
        }

        private static string TruncateSafe(string s, int maxLen)
        {
            if (string.IsNullOrEmpty(s) || s.Length <= maxLen) return s;
            if (maxLen > 0 && char.IsHighSurrogate(s[maxLen - 1])) maxLen--;
            return s.Substring(0, maxLen);
        }

        private static int ClampWait(Dictionary<string, object> req, string key, int defVal)
        {
            return Math.Max(0, Math.Min(15000, GetInt(req, key, defVal)));
        }

        private static string GetStr(Dictionary<string, object> d, string k, string def)
        {
            object v; return (d != null && d.TryGetValue(k, out v) && v != null) ? v.ToString() : def;
        }

        private static bool ReqInt(Dictionary<string, object> d, string k, out int v)
        {
            v = 0; object o;
            if (d == null || !d.TryGetValue(k, out o) || o == null) return false;
            if (o is int) { v = (int)o; return true; }
            if (o is long) { long lv = (long)o; if (lv >= int.MinValue && lv <= int.MaxValue) { v = (int)lv; return true; } }
            return false;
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
