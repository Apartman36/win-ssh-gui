"""Static audit of windows/win-ssh-gui.cs for v2.0.1 features, packaging & C# 5 compatibility."""
import py_compile
import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CS_PATH = REPO_ROOT / "windows" / "win-ssh-gui.cs"


def strip_strings_and_comments(src: str) -> str:
    """Remove string literals and line/block comments for syntax pattern scanning."""
    pattern = re.compile(
        r'//.*?$|/\*.*?\*/|@"(?:""|[^"])*"|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'',
        re.MULTILINE | re.DOTALL,
    )
    return pattern.sub(" ", src)


class TestCSharpV20Audit(unittest.TestCase):
    def setUp(self):
        self.src = CS_PATH.read_text(encoding="utf-8")
        self.code = strip_strings_and_comments(self.src)

    def test_version_sync_and_manifest_in(self):
        pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        pkg_init = (REPO_ROOT / "win_ssh_gui" / "__init__.py").read_text(encoding="utf-8")
        cli_src = (REPO_ROOT / "cli" / "win-ssh-gui").read_text(encoding="utf-8")
        mcp_src = (REPO_ROOT / "mcp" / "win_ssh_gui_mcp.py").read_text(encoding="utf-8")
        manifest = (REPO_ROOT / "MANIFEST.in").read_text(encoding="utf-8")

        self.assertIn('version = "2.0.1"', pyproject)
        self.assertIn('__version__ = "2.0.1"', pkg_init)
        self.assertIn('VERSION = "2.0.1"', cli_src)
        self.assertIn('VERSION = "2.0.1"', mcp_src)
        self.assertIn('private const string VERSION = "2.0.1";', self.src)

        for req_line in ("cli/win-ssh-gui", "mcp/win_ssh_gui_mcp.py", "windows/win-ssh-gui.cs"):
            self.assertIn(req_line, manifest)

    def test_v20_required_apis_and_features_present(self):
        required_tokens = [
            'private const string VERSION = "2.0.1";',
            "[MTAThread]",
            "StaWorker",
            "MsgWaitForMultipleObjectsEx",
            "ExclusiveAddressUse = true",
            "BufferedLineReader",
            "HMACSHA256",
            '"auth_challenge"',
            '"server_nonce"',
            "OpenInputDesktop",
            "CloseDesktop",
            "GetUserObjectInformation",
            "SetThreadDpiAwarenessContext",
            "EnsureThreadDpiAware",
            "DWMWA_CLOAKED",
            "QueryFullProcessImageName",
            "EnumerateTopLevelWindows",
            "CacheRequest",
            "TreeScope.Element | TreeScope.Children",
            "RuntimeIdProperty",
            "IsPasswordProperty",
            "ValuePattern.ValueProperty",
            "MapVirtualKey",
            "GetClipboardSequenceNumber",
            "ClipboardSnapshot",
            "RestoreClipboardIfUnchanged",
            "K32GetProcessMemoryInfo",
            "MonitorFromPoint",
            "MONITOR_DEFAULTTONULL",
            "AgentException",
            '"point_off_screen"',
            "GW_ENABLEDPOPUP",
            '"modal_popup"',
            "InterpolationMode.Bilinear",
            "ms.GetBuffer()",
            "ComputeFrameHash",
            '"frame_hash"',
            '"if_changed_from"',
            "AnnotateBitmapWithUia",
            '"annotation_id"',
            '"uia_index"',
            "TryResolveAnnotatedElement",
            '"stale_element"',
            'case "wait_for":',
            "HandleWaitFor",
            '"wait_timeout"',
            "ExtraInfoTag",
            "EnsurePathSafeNoReparsePoints",
            "File.Replace(tmpPath, path, null, true)",
            "_captureLock",
            "_uiaGate",
            '"nested_batch"',
            "SetCursorChecked",
            "TruncateSafe",
            "char.IsHighSurrogate",
            "SetWindowPos failed",
            "shutdown is not allowed inside batch",
            "client.NoDelay = true",
        ]
        for tok in required_tokens:
            with self.subTest(token=tok):
                self.assertIn(tok, self.src)

    def test_virtual_desktop_manager_preserves_exact_com_vtable_order(self):
        m = re.search(r'internal interface IVirtualDesktopManager\s*\{(.*?)\}', self.src, re.DOTALL)
        self.assertIsNotNone(m, "IVirtualDesktopManager interface not found")
        body = m.group(1)
        idx1 = body.find("IsWindowOnCurrentVirtualDesktop")
        idx2 = body.find("GetWindowDesktopId")
        idx3 = body.find("MoveWindowToDesktop")
        self.assertTrue(0 <= idx1 < idx2 < idx3, "IVirtualDesktopManager COM vtable method order must not be altered")

    def test_no_treescopesubtree_in_uia(self):
        self.assertNotIn("TreeScope.Subtree", self.code, "TreeScope.Subtree can hang Chromium/Electron UIA providers")

    def test_ensure_token_dir_does_not_overwrite_existing_dir_acl(self):
        m = re.search(r'private static void EnsureTokenDirectorySecure\(string dirPath\)\s*\{(.*?)\n        \}', self.src, re.DOTALL)
        self.assertIsNotNone(m, "EnsureTokenDirectorySecure not found")
        body = m.group(1)
        self.assertNotIn("Directory.SetAccessControl", body, "Must not overwrite ACLs of pre-existing directories")
        self.assertIn("Directory.CreateDirectory(dirPath, BuildOwnerOnlyDirectorySecurity())", body)

    def test_listener_starts_before_writing_token(self):
        m = re.search(r'public static void Main\(string\[\] args\)\s*\{(.*?)\n        \}', self.src, re.DOTALL)
        self.assertIsNotNone(m)
        body = m.group(1)
        start_idx = body.find("listener.Start();")
        write_idx = body.find("WriteTokenSecurely(")
        self.assertTrue(0 <= start_idx < write_idx, "listener.Start() must happen before writing/rotating token file")

    def test_no_stathread_on_main(self):
        self.assertNotIn("[STAThread]", self.src, "Main must use [MTAThread] with dedicated StaWorker pump")

    def test_all_sendinput_calls_checked(self):
        calls = re.findall(r'\bSendInput\s*\(', self.code)
        self.assertEqual(len(calls), 2, f"Expected exactly 2 SendInput( occurrences (DllImport + SendInputsChecked), found {len(calls)}")

    def test_is_locked_is_fail_closed_via_open_input_desktop(self):
        m = re.search(r'private static bool IsLocked\(\)\s*\{(.*?)\n        \}', self.src, re.DOTALL)
        self.assertIsNotNone(m, "IsLocked method not found")
        body = m.group(1)
        self.assertIn("OpenInputDesktop", body)
        self.assertIn("GetUserObjectInformation", body)
        self.assertIn("CloseDesktop", body)
        self.assertNotIn("GetProcessesByName", body)
        self.assertGreaterEqual(body.count("return true;"), 5)

    def test_harden_token_acl_does_not_swallow_errors(self):
        m = re.search(r'private static void HardenTokenAcl\(string path\)\s*\{(.*?)\n        \}', self.src, re.DOTALL)
        self.assertIsNotNone(m, "HardenTokenAcl method not found")
        body = m.group(1)
        self.assertNotIn("catch", body, "HardenTokenAcl must not silently swallow ACL exceptions")
        self.assertIn("File.SetAccessControl(path, sec);", body)

    def test_no_shared_mutable_javascript_serializer_field(self):
        self.assertIsNone(
            re.search(r'static\s+readonly\s+JavaScriptSerializer\b', self.code),
            "Shared static JavaScriptSerializer is not thread-safe under ThreadPool concurrency",
        )

    def test_no_csharp6_plus_interpolated_strings(self):
        self.assertIsNone(re.search(r'(?<!@)\$"', self.src), "C# 6 $ string interpolation found")
        self.assertIsNone(re.search(r'\$@"|@\$"', self.src), "C# 6/8 $@ verbatim interpolation found")

    def test_no_csharp6_plus_null_conditional_or_nameof(self):
        self.assertIsNone(re.search(r'\?\.|\?\[', self.code), "C# 6 null-conditional operator (?./?[) found")
        self.assertIsNone(re.search(r'\bnameof\s*\(', self.code), "C# 6 nameof() operator found")

    def test_no_csharp7_inline_out_var_declarations(self):
        lines = self.src.splitlines()
        for lineno, line in enumerate(lines, 1):
            stripped = line.strip()
            if stripped.startswith(("[DllImport", "public ", "private ", "internal ", "int ", "void ", "bool ")):
                continue
            # Skip multi-line method parameter signature continuations (next line is "{")
            if lineno < len(lines) and lines[lineno].strip() == "{":
                continue
            if lineno >= 2 and re.match(r'^(?:public|private|internal)\s+static\s+', lines[lineno - 2].strip()):
                continue
            if re.search(r'\bout\s+(?:string|bool|int|uint|List<)', stripped) and "(" not in stripped and ";" not in stripped:
                continue
            m = re.search(r'\bout\s+(?:var|int|uint|bool|string|long|double|Guid|IntPtr|Rectangle|RECT|MSG)\s+\w+', stripped)
            self.assertIsNone(m, f"Line {lineno} uses C# 7 inline out variable declaration: {stripped}")

    def test_no_csharp8_using_declarations(self):
        self.assertIsNone(
            re.search(r'\busing\s+(?:var|[A-Z]\w*)\s+\w+\s*=', self.code),
            "C# 8 using declaration (without parentheses) found",
        )

    def test_no_csharp6_plus_other_features(self):
        self.assertIsNone(re.search(r'\busing\s+static\b', self.code), "C# 6 using static found")
        self.assertIsNone(re.search(r'\bcatch\s*\([^)]*\)\s*when\s*\(', self.code), "C# 6 catch-when filter found")
        for lineno, line in enumerate(self.src.splitlines(), 1):
            stripped = line.strip()
            if re.match(r'^(?:public|private|internal|protected)\s+(?:static\s+)?[\w<>\[\],.?]+\s+\w+(?:\s*\([^)]*\))?\s*=>', stripped):
                self.fail(f"Line {lineno} uses C# 6+ expression-bodied member: {stripped}")

    def test_no_unused_catch_variables(self):
        for m in re.finditer(r'catch\s*\(\s*[A-Za-z0-9_.]+\s+([A-Za-z_]\w*)\s*\)\s*\{', self.code):
            var_name = m.group(1)
            idx = m.end()
            depth = 1
            while idx < len(self.code) and depth > 0:
                if self.code[idx] == "{":
                    depth += 1
                elif self.code[idx] == "}":
                    depth -= 1
                idx += 1
            body = self.code[m.end():idx - 1]
            self.assertRegex(body, r'\b' + re.escape(var_name) + r'\b', f"Unused catch variable {var_name!r} (CS0168)")

    def test_balanced_delimiters(self):
        for open_ch, close_ch, name in (("{", "}", "brace"), ("(", ")", "paren"), ("[", "]", "bracket")):
            depth = 0
            for ch in self.code:
                if ch == open_ch:
                    depth += 1
                elif ch == close_ch:
                    depth -= 1
                    self.assertGreaterEqual(depth, 0, f"Unmatched closing {name}")
            self.assertEqual(depth, 0, f"Unclosed opening {name}")

    def test_focus_window_preserve_state_has_attach_thread_input_fallback_and_detach(self):
        m = re.search(r'public static void FocusWindowPreserveState\(IntPtr hwnd\)\s*\{(.*?)\n        \}', self.src, re.DOTALL)
        self.assertIsNotNone(m, "FocusWindowPreserveState not found")
        body = m.group(1)
        for tok in (
            "GetCurrentThreadId()",
            "AttachThreadInput(curTid, fgTid, true)",
            "AttachThreadInput(curTid, fgTid, false)",
            "AttachThreadInput(curTid, tgtTid, true)",
            "AttachThreadInput(curTid, tgtTid, false)",
            "BringWindowToTop(hwnd)",
            "AllowSetForegroundWindow(-1)",
            "finally",
            "fgTid != 0u && fgTid != curTid",
        ):
            self.assertIn(tok, body, f"Missing {tok} in FocusWindowPreserveState")

    def test_focus_window_alt_fallback_uses_checked_sendvkcombo(self):
        m = re.search(r'public static void FocusWindowPreserveState\(IntPtr hwnd\)\s*\{(.*?)\n        \}', self.src, re.DOTALL)
        self.assertIsNotNone(m)
        body = m.group(1)
        self.assertIn("SendVkCombo(new ushort[] { 0x12 })", body)
        self.assertNotIn("SendInput(", body)

    def test_setup_py_fail_hard_and_manifest_sync(self):
        setup_src = (REPO_ROOT / "setup.py").read_text(encoding="utf-8")
        manifest = (REPO_ROOT / "MANIFEST.in").read_text(encoding="utf-8")
        for req in ("cli/win-ssh-gui", "mcp/win_ssh_gui_mcp.py", "windows/win-ssh-gui.cs"):
            self.assertIn(req, manifest)
            self.assertIn(Path(req).name, setup_src)
        self.assertIn("FileNotFoundError", setup_src)

    def test_clipboard_paste_checks_sequence_number_and_multiformat(self):
        m = re.search(r'private static void RestoreClipboardOnSta\(ClipboardSnapshot snap, uint expectedSeq\)\s*\{(.*?)\n        \}', self.src, re.DOTALL)
        self.assertIsNotNone(m)
        body = m.group(1)
        self.assertIn("GetClipboardSequenceNumber() != expectedSeq", body)
        for fmt in ("UnicodeText", "Rtf", "Html", "ClonedImage", "FileDrop"):
            self.assertIn(fmt, body)

    def test_mouse_drag_has_finally_release_and_monitor_validation(self):
        m = re.search(r'public static void MouseDrag\([^)]+\)\s*\{(.*?)\n        \}', self.src, re.DOTALL)
        self.assertIsNotNone(m)
        body = m.group(1)
        self.assertIn("ValidatePointOnMonitor(x1, y1)", body)
        self.assertIn("ValidatePointOnMonitor(x2, y2)", body)
        self.assertIn("finally", body)
        self.assertIn("if (!released)", body)

    def test_uia_walk_redacts_password_and_guards_cycles(self):
        m = re.search(r'private static void RunUiaWalkWorker\(object state\)\s*\{(.*?)\n        \}', self.src, re.DOTALL)
        self.assertIsNotNone(m)
        body = m.group(1)
        self.assertIn("if (!cur.IsPassword)", body)
        self.assertIn("seenIds.Add(ridKey)", body)
        self.assertIn("job.CancelFlag", body)

    def test_parse_combo_tokens_rejects_malformed_inputs(self):
        m = re.search(r'private static List<string> ParseComboTokens\(string combo\)\s*\{(.*?)\n        \}', self.src, re.DOTALL)
        self.assertIsNotNone(m)
        body = m.group(1)
        self.assertIn("string.IsNullOrWhiteSpace(combo)", body)
        self.assertIn("if (s[0] == '+')", body)
        self.assertGreaterEqual(body.count("Invalid key combo:"), 5)

    def test_bench_e2e_script_sanitized_and_compilable(self):
        bench = REPO_ROOT / "scripts" / "bench_e2e.py"
        self.assertTrue(bench.is_file(), "scripts/bench_e2e.py must exist")
        py_compile.compile(str(bench), doraise=True)
        txt = bench.read_text(encoding="utf-8")
        for forbidden in ("/home/anton", "sarychev", "hoh-laptop", "id_ed25519_laptop"):
            self.assertNotIn(forbidden, txt.lower(), f"Personal string {forbidden!r} found in scripts/bench_e2e.py")

    def test_wait_for_active_window_not_confused_with_shot_and_unauthed_error_closes(self):
        self.assertIn('GetStr(req, "action", "") != "wait_for" && GetBool(req, "active_window")', self.src)
        self.assertIn("if (!keepAlive || !sessionAuthed) closeAfter = true;", self.src)


if __name__ == "__main__":
    unittest.main()
