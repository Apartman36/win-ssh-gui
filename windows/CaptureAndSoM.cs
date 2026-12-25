using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;

namespace WinSshGui
{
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

    internal static partial class Win32
    {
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

        [StructLayout(LayoutKind.Sequential)] public struct BITMAPINFOHEADER { public uint biSize; public int biWidth, biHeight; public ushort biPlanes, biBitCount; public uint biCompression, i1; public int i2, i3; public uint i4, i5; }
        [StructLayout(LayoutKind.Sequential)] public struct BITMAPINFO { public BITMAPINFOHEADER bmiHeader; public uint c; }

        public const int STRETCH_HALFTONE = 4;
        public const uint PW_RENDERFULLCONTENT = 0x00000002u;
    }

    internal static partial class Program
    {
        private static readonly object _captureLock = new object();
        private static readonly object _aLock = new object();
        private static readonly DibSurface _capSurface = new DibSurface();
        private static readonly DibSurface _winSurface = new DibSurface();
        private static string _annotId;
        private static IntPtr _aHwnd;
        private static string _aLay;
        private static DateTime _aTime;
        private static Dictionary<int, Dictionary<string, object>> _annotMap;
        private static readonly ImageCodecInfo JpgEnc;
        private static Font _bFont;

        private static Rectangle ResolveCaptureBounds(int mon, bool virt, bool actWin, Rectangle? reg)
        {
            Win32.EnsureThreadDpiAware();
            Rectangle vs = Win32.GetVirtualScreenBounds();
            if (reg.HasValue)
            {
                Rectangle clipped = Rectangle.Intersect(reg.Value, vs);
                if (clipped.Width <= 0 || clipped.Height <= 0)
                    throw new AgentException("invalid_region", "Invalid region", 0, 0);
                return clipped;
            }
            if (actWin)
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
            if (virt)
            {
                if (vs.Width <= 0 || vs.Height <= 0) throw new AgentException("invalid_monitor", "No monitors", mon, 0);
                return vs;
            }
            if (mon == -1)
            {
                Rectangle pb;
                if (!TryGetPrimaryBounds(out pb)) throw new AgentException("invalid_monitor", "No monitors", -1, 0);
                return pb;
            }
            List<MonitorEntry> mons = Win32.EnumerateMonitors();
            if (mon < 0 || mon >= mons.Count)
                throw new AgentException("invalid_monitor", "Invalid monitor", mon, mons.Count);
            return mons[mon].Bounds;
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
            List<Dictionary<string, object>> uia, IntPtr fg, string lh, bool upd, int maxN, out string aid)
        {
            aid = RandHex(4);
            var indexed = new List<Dictionary<string, object>>();
            var byIndex = new Dictionary<int, Dictionary<string, object>>();
            int outW = outBmp.Width;
            int outH = outBmp.Height;
            if (_bFont == null)
                _bFont = new Font(FontFamily.GenericSansSerif, 9f, FontStyle.Bold, GraphicsUnit.Point);
            Font badgeFont = _bFont;

            using (Graphics g = Graphics.FromImage(outBmp))
            using (SolidBrush whiteBrush = new SolidBrush(Color.White))
            using (Pen whitePen = new Pen(Color.White, 1f))
            using (Pen haloPen = new Pen(Color.FromArgb(-16777216), 1f))
            {
                g.SmoothingMode = SmoothingMode.HighSpeed;
                g.TextRenderingHint = System.Drawing.Text.TextRenderingHint.AntiAliasGridFit;

                int nextIdx = 0;
                for (int pass = 0; pass < 2 && nextIdx < maxN; pass++)
                for (int i = 0; i < uia.Count && nextIdx < maxN; i++)
                {
                    Dictionary<string, object> el = uia[i];
                    bool isTxt = string.Equals(GetStr(el, "role", ""), "Text", StringComparison.OrdinalIgnoreCase);
                    if ((pass == 0) == isTxt) continue;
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

            if (upd)
            {
                lock (_aLock)
                {
                    _annotId = aid; _aHwnd = fg; _aLay = lh; _aTime = DateTime.UtcNow; _annotMap = byIndex;
                }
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
            bool isShotAction = (GetStr(req, "action", "") == "shot");
            WindowSelector winSel = isShotAction ? ParseWindowSelector(req, "window", true) : null;
            string ifChangedFrom = GetStr(req, "if_changed_from", "").Trim();
            bool annotate = GetBool(req, "annotate") || GetBool(req, "shot_annotate");

            WindowInfo bgWin = null;
            if (winSel != null && winSel.HasPos)
            {
                List<WindowInfo> matchedWins = Win32.EnumerateTopLevelWindows(winSel, 0, false);
                if (matchedWins.Count == 0)
                    throw new AgentException("window_not_found", "Window not found", 0, 0);
                bgWin = matchedWins[0];
                foreach (WindowInfo cand in matchedWins)
                {
                    if (!cand.Clk && StaWorker.IsWindowOnCurrentDesktop(cand.Hwnd)) { bgWin = cand; break; }
                }
                if (Win32.IsIconic(bgWin.Hwnd))
                    throw new AgentException("window_minimized", "Window minimized", 0, 0);
                if (Win32.IsHungAppWindow(bgWin.Hwnd))
                    throw new AgentException("target_hung", "Target hung", 0, 0);
            }
            else if (winSel != null && !string.IsNullOrEmpty(winSel.Excl))
            {
                throw new AgentException("invalid_argument", "exclude_title needs selector", 0, 0);
            }

            List<Dictionary<string, object>> uiaForAnnotate = null;
            IntPtr targetHwndForAnnotate = IntPtr.Zero;
            int annotMax = Math.Max(1, Math.Min(300, GetInt(req, "annotate_max", 60)));
            if (annotate)
            {
                targetHwndForAnnotate = (bgWin != null) ? bgWin.Hwnd : Win32.GetForegroundWindow();
                bool tmpTrunc, tmpTimedOut;
                uiaForAnnotate = GetUiaElements(targetHwndForAnnotate, Math.Min(300, annotMax + 40), GetInt(req, "annotate_depth", 8), GetInt(req, "annotate_timeout_ms", 2000), out tmpTrunc, out tmpTimedOut);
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
                        {"process", bgWin.Proc}, {"pid", (int)bgWin.Pid}, {"title", bgWin.Title},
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
                        List<Dictionary<string, object>> elems = AnnotateBitmapWithUia(outBmp, b, sx, sy, uiaForAnnotate, targetHwndForAnnotate, ComputeLayoutHash(), cacheAnnot, annotMax, out annotationId);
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
                                outBmp.Save(ms, JpgEnc, ep);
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

        private static bool TryResolveAnnotatedElement(int idx, string eaid, out Dictionary<string, object> m, out string ec, out string em)
        {
            m = null; ec = null; em = null;
            string aid, alayout; IntPtr ahwnd; DateTime atime; Dictionary<int, Dictionary<string, object>> amap;
            lock (_aLock) { aid = _annotId; ahwnd = _aHwnd; alayout = _aLay; atime = _aTime; amap = _annotMap; }

            if (amap == null || (DateTime.UtcNow - atime).TotalSeconds > 60.0)
            { ec = "stale_element"; em = "Stale annotation"; return false; }
            if (!string.IsNullOrEmpty(eaid) && !string.Equals(eaid.Trim(), aid, StringComparison.OrdinalIgnoreCase))
            { ec = "stale_element"; em = "Stale annotation"; return false; }
            if (ahwnd != IntPtr.Zero && Win32.GetForegroundWindow() != ahwnd)
            { ec = "stale_element"; em = "Window changed"; return false; }
            if (!string.Equals(ComputeLayoutHash(), alayout, StringComparison.OrdinalIgnoreCase))
            { ec = "stale_layout"; em = "Layout changed"; return false; }
            if (!amap.TryGetValue(idx, out m) || m == null)
            { ec = "element_not_found"; em = "Element not found: " + idx; return false; }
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

        private static void AttachPostAction(Dictionary<string, object> req, Dictionary<string, object> resp, int batchDepth)
        {
            bool wantShot = GetBool(req, "want_shot");
            if (batchDepth > 0 && !wantShot) return;
            if (wantShot) CaptureIntoResp(req, resp, null);
            resp["screen"] = GetScreenInfo();
            AttachCurSession(resp);
            resp["layout_hash"] = ComputeLayoutHash();
        }
    }
}
