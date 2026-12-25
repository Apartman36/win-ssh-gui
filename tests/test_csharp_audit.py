"""Static audit of modular windows/*.cs for v4.0.0 features, packaging & C# 5 compatibility."""
import json
import os
import py_compile
import re
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
WINDOWS_DIR = REPO_ROOT / "windows"
EXPECTED_CS_FILES = (
    "CaptureAndSoM.cs",
    "InputSend.cs",
    "Program.cs",
    "ProtocolAuth.cs",
    "UiaTree.cs",
    "WindowManager.cs",
)


def load_csharp_sources() -> dict:
    """Return {filename: source_text} for all windows/*.cs files in sorted order."""
    files = sorted(WINDOWS_DIR.glob("*.cs"))
    return {p.name: p.read_text(encoding="utf-8") for p in files}


def strip_strings_and_comments(src: str) -> str:
    """Remove string literals and line/block comments for syntax pattern scanning."""
    pattern = re.compile(
        r'//.*?$|/\*.*?\*/|@"(?:""|[^"])*"|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'',
        re.MULTILINE | re.DOTALL,
    )
    return pattern.sub(" ", src)


class TestCSharpV20Audit(unittest.TestCase):
    def setUp(self):
        self.cs_files = load_csharp_sources()
        self.src = "\n".join(self.cs_files.values())
        self.code = strip_strings_and_comments(self.src)

    def test_modular_csharp_and_mcp_file_layout(self):
        self.assertEqual(tuple(self.cs_files.keys()), EXPECTED_CS_FILES)
        self.assertFalse((WINDOWS_DIR / "win-ssh-gui.cs").exists(), "Legacy monolith windows/win-ssh-gui.cs should be removed")
        mcp_pkg = REPO_ROOT / "win_ssh_gui" / "mcp"
        for mod_name in ("__init__.py", "schemas.py", "coord_space.py", "targets.py", "uia_cache.py", "handlers.py", "server.py"):
            mod_path = mcp_pkg / mod_name
            self.assertTrue(mod_path.is_file(), f"Missing {mod_path}")
            with tempfile.TemporaryDirectory() as td:
                py_compile.compile(str(mod_path), cfile=os.path.join(td, mod_name + "c"), doraise=True)

    def test_version_sync_and_manifest_in(self):
        pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        pkg_init = (REPO_ROOT / "win_ssh_gui" / "__init__.py").read_text(encoding="utf-8")
        cli_src = (REPO_ROOT / "cli" / "win-ssh-gui").read_text(encoding="utf-8")
        mcp_schemas = (REPO_ROOT / "win_ssh_gui" / "mcp" / "schemas.py").read_text(encoding="utf-8")
        manifest = (REPO_ROOT / "MANIFEST.in").read_text(encoding="utf-8")

        self.assertIn('version = "4.0.0"', pyproject)
        self.assertIn('__version__ = "4.0.0"', pkg_init)
        self.assertIn('VERSION = "4.0.0"', cli_src)
        self.assertIn('VERSION = "4.0.0"', mcp_schemas)
        self.assertIn('private const string VERSION = "4.0.0";', self.src)

        for req_line in ("cli/win-ssh-gui", "mcp/win_ssh_gui_mcp.py", "windows/*.cs"):
            self.assertIn(req_line, manifest)

    def test_v20_required_apis_and_features_present(self):
        required_tokens = [
            'private const string VERSION = "4.0.0";',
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
            "IUIAutomation2",
            "ClsidCUIAutomation8",
            "put_ConnectionTimeout",
            "put_TransactionTimeout",
            "LeafControlTypeIds",
            "IsHungAppWindow",
            '"target_hung"',
            "GetProcessIntegrityRid",
            '"target_elevated"',
            "GetGUIThreadInfo",
            '"caret_rect"',
            "PrintWindow",
            "PW_RENDERFULLCONTENT",
            '"window_minimized"',
            "CreateDIBSection",
            "StretchBlt",
            "STRETCH_HALFTONE",
            "DibSurface",
            "SetThreadExecutionState",
            "0x01000u",
            "0x0020u",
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
            '"request_too_large"',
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
            "GetCursorPos",
            "CheckCursorNotInterrupted",
            '"user_interrupted"',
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
        for fname, fsrc in self.cs_files.items():
            lines = fsrc.splitlines()
            for lineno, line in enumerate(lines, 1):
                stripped = line.strip()
                if stripped.startswith(("[DllImport", "[PreserveSig]", "public ", "private ", "internal ", "int ", "void ", "bool ")):
                    continue
                # Skip multi-line method parameter signature continuations (next line is "{")
                if lineno < len(lines) and lines[lineno].strip() == "{":
                    continue
                if lineno >= 2 and re.match(r'^(?:public|private|internal)\s+static\s+', lines[lineno - 2].strip()):
                    continue
                if re.search(r'\bout\s+(?:string|bool|int|uint|List<)', stripped) and "(" not in stripped and ";" not in stripped:
                    continue
                m = re.search(r'\bout\s+(?:var|int|uint|bool|string|long|double|Guid|IntPtr|Rectangle|RECT|MSG)\s+\w+', stripped)
                self.assertIsNone(m, f"{fname}:{lineno} uses C# 7 inline out variable declaration: {stripped}")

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
        for fname, fsrc in self.cs_files.items():
            fcode = strip_strings_and_comments(fsrc)
            for open_ch, close_ch, name in (("{", "}", "brace"), ("(", ")", "paren"), ("[", "]", "bracket")):
                depth = 0
                for ch in fcode:
                    if ch == open_ch:
                        depth += 1
                    elif ch == close_ch:
                        depth -= 1
                        self.assertGreaterEqual(depth, 0, f"Unmatched closing {name} in {fname}")
                self.assertEqual(depth, 0, f"Unclosed opening {name} in {fname}")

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

    def test_focus_window_fallback_uses_unassigned_vk_via_checked_sendvkcombo(self):
        m = re.search(r'public static void FocusWindowPreserveState\(IntPtr hwnd\)\s*\{(.*?)\n        \}', self.src, re.DOTALL)
        self.assertIsNotNone(m)
        body = m.group(1)
        self.assertIn("SendVkCombo(new ushort[] { 0xE8 })", body)
        self.assertNotIn("0x12", body, "Must not send VK_MENU (Alt) which activates Win32 menu bars")
        self.assertNotIn("SendInput(", body)

    def test_setup_py_fail_hard_and_manifest_sync(self):
        setup_src = (REPO_ROOT / "setup.py").read_text(encoding="utf-8")
        manifest = (REPO_ROOT / "MANIFEST.in").read_text(encoding="utf-8")
        for req in ("cli/win-ssh-gui", "mcp/win_ssh_gui_mcp.py"):
            self.assertIn(req, manifest)
            self.assertIn(Path(req).name, setup_src)
        self.assertIn("windows/*.cs", manifest)
        for cs_name in EXPECTED_CS_FILES:
            self.assertIn(cs_name, setup_src)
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
        self.assertNotIn("RunUiaWalkManaged", self.src, "Legacy WPF UIA fallback must be removed in v3.0.0")
        self.assertNotIn("System.Windows.Automation", self.src, "WPF UIAutomationClient dependency must be removed in v3.0.0")

        m_com = re.search(r'private static bool TryRunUiaWalkCom\([^)]+\)\s*\{(.*?)\n        \}', self.src, re.DOTALL)
        self.assertIsNotNone(m_com)
        body_c = m_com.group(1)
        self.assertIn("if (!isPassword)", body_c)
        self.assertIn("seenIds.Add(ridKey)", body_c)
        self.assertIn("LeafControlTypeIds.Contains(ctId)", body_c)
        self.assertIn("put_ConnectionTimeout", body_c)
        self.assertIn("put_TransactionTimeout", body_c)

    def test_com_uia_vtable_slots_exact_count_and_no_interface_inheritance(self):
        # IUIAutomation2 must NOT inherit IUIAutomation in C# ComImport (must declare all 61 slots 3..63 flat)
        self.assertNotIn("interface IUIAutomation2 :", self.src)
        m2 = re.search(r'internal interface IUIAutomation2\s*\{(.*?)\}', self.src, re.DOTALL)
        self.assertIsNotNone(m2)
        methods_2 = re.findall(r'\b(?:void|int)\s+\w+\s*\(', m2.group(1))
        self.assertEqual(len(methods_2), 61, f"IUIAutomation2 must declare exact 61 vtable slots (3..63), got {len(methods_2)}")

        mel = re.search(r'internal interface IUIAutomationElement\s*\{(.*?)\}', self.src, re.DOTALL)
        self.assertIsNotNone(mel)
        methods_el = re.findall(r'\b(?:void|int)\s+\w+\s*\(', mel.group(1))
        self.assertEqual(len(methods_el), 17, f"IUIAutomationElement must declare exact 17 vtable slots (3..19), got {len(methods_el)}")

    def test_no_null_error_codes_in_fail_calls_and_preauth_deadline_enforced(self):
        self.assertNotIn("Fail(resp, null,", self.code, "All Fail() calls must specify a non-null structured error_code")
        self.assertIn("Stopwatch authSw = Stopwatch.StartNew();", self.src)
        self.assertIn('aex.ErrorCode == "request_too_large"', self.src)

    def test_community_and_agent_ergonomics_files_exist(self):
        for rel in ("llms.txt", "CONTRIBUTING.md", ".github/SECURITY.md", ".github/ISSUE_TEMPLATE/bug_report.yml", ".github/dependabot.yml"):
            self.assertTrue((REPO_ROOT / rel).is_file(), f"Missing {rel}")

    def test_execution_state_pulse_never_sets_es_continuous(self):
        self.assertNotIn("0x80000000", self.code, "Must not hold ES_CONTINUOUS persistently")
        self.assertNotIn("ES_CONTINUOUS", self.code, "Must not hold ES_CONTINUOUS persistently")

    def test_v21_dib_surface_disposed_and_caret_visibility_guarded(self):
        self.assertIn("_capSurface.Dispose();", self.src)
        self.assertIn("_winSurface.Dispose();", self.src)
        self.assertIn("Win32.SetStretchBltMode", self.src)
        self.assertIn("Win32.SetBrushOrgEx", self.src)
        self.assertIn("Win32.IsWindow(gti.hwndCaret) && Win32.IsWindowVisible(gti.hwndCaret)", self.src)
        self.assertIn("Win32.CheckTargetWindowAccess", self.src)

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
        with tempfile.TemporaryDirectory() as td:
            py_compile.compile(str(bench), cfile=os.path.join(td, "bench_e2e.pyc"), doraise=True)
        txt = bench.read_text(encoding="utf-8")
        for forbidden in ("/home/anton", "sarychev", "hoh-laptop", "id_ed25519_laptop"):
            self.assertNotIn(forbidden, txt.lower(), f"Personal string {forbidden!r} found in scripts/bench_e2e.py")

    def test_wait_for_active_window_not_confused_with_shot_and_unauthed_error_closes(self):
        self.assertIn('GetStr(req, "action", "") != "wait_for" && GetBool(req, "active_window")', self.src)
        self.assertIn("if (!keepAlive || !sessionAuthed) closeAfter = true;", self.src)

    def test_v250_req_dedup_cache_and_deduplicated_replay(self):
        for tok in (
            "class ReqDedupCache",
            "TryBegin(string reqId",
            "Complete(Entry entry",
            "Abort(Entry entry",
            "MarkDeduplicatedJson",
            '\\"deduplicated\\":true',
            'action != "shutdown"',
            "_reqDedup.TryBegin",
            "_reqDedup.Complete",
            "_reqDedup.Abort",
        ):
            with self.subTest(token=tok):
                self.assertIn(tok, self.src)

    def test_v250_v2_only_default_and_allow_v1_opt_in(self):
        self.assertIn("private static bool _allowV1 = false;", self.src)
        self.assertIn('args[i] == "--allow-v1"', self.src)
        self.assertIn('args[i] == "--require-v2"', self.src)
        self.assertIn("else if (!sessionAuthed && !_allowV1)", self.src)
        self.assertIn('MakeFail("unauthorized",', self.src)

    def test_v250_expect_process_ambiguous_close_and_clipboard_private(self):
        for tok in (
            "PerformPointHitCheck",
            "CheckExpectProcessOnHwnd",
            '"expect_process"',
            '"wrong_target"',
            '"ambiguous_match"',
            '"candidates"',
            "IsClipboardMarkedPrivate",
            "ExcludeClipboardContentFromMonitorProcessing",
            '"clipboard_private"',
            "SetClipboardTextNoHistory",
            "CanIncludeInClipboardHistory",
            "CanUploadToCloudClipboard",
        ):
            with self.subTest(token=tok):
                self.assertIn(tok, self.src)

    def test_v250_winevent_hook_enum_display_monitors_and_dense_frame_hash(self):
        for tok in (
            "SetWinEventHook",
            "UnhookWinEvent",
            "EVENT_SYSTEM_FOREGROUND",
            "EVENT_OBJECT_NAMECHANGE",
            "WINEVENT_OUTOFCONTEXT",
            "AcquireWindowEventWaiter",
            "ReleaseWindowEventWaiter",
            "EnumDisplayMonitors",
            "MonitorEnumProc",
            "Win32.GdiFlush()",
            "ComputeFrameHash(DibSurface surf)",
            "CUIAutomation8",
            "IsHungAppWindow",
            '"target_elevated"',
            "PrintWindow",
        ):
            with self.subTest(token=tok):
                self.assertIn(tok, self.src)

    def test_v260_global_expect_target_and_batch_propagation(self):
        for tok in (
            "VerifyTargetExpectations",
            '"expect_pid"',
            '"expect_hwnd"',
            '"expected_pid"',
            '"expected_hwnd"',
            '"active_hwnd"',
            "IsTargetGuardedAction",
            "batchExpProc",
            "batchExpPid",
            "batchExpHwnd",
            "PerformPointHitCheck(dragX1, dragY1, req, resp)",
            "PerformPointHitCheck(scrollX, scrollY, req, resp)",
        ):
            with self.subTest(token=tok):
                self.assertIn(tok, self.src)

    def test_v260_wait_for_in_batch_unlocks_input_lock_and_clamps_timeout(self):
        for tok in (
            "MAX_BATCH_WAIT_STEP_MS = 15000",
            "MAX_BATCH_WAIT_TOTAL_MS = 60000",
            'action != "batch"',
            "Monitor.Exit(_inputLock); batchLockHeld = false;",
            "Win32.HasExpCur = false;",
            "if (batchLockHeld) Monitor.Exit(_inputLock);",
            "AttachPostAction(req, resp, batchDepth);",
        ):
            with self.subTest(token=tok):
                self.assertIn(tok, self.src)

    def test_v260_structured_window_selectors_and_redos_safe_regex(self):
        for tok in (
            "using System.Text.RegularExpressions;",
            "class WindowSelector",
            "CompileTitleRegex",
            "RegexOptions.IgnoreCase",
            "TimeSpan.FromMilliseconds(200)",
            "RegexMatchTimeoutException",
            "ParseWindowSelector",
            '"title_regex"',
            '"exclude_title"',
        ):
            with self.subTest(token=tok):
                self.assertIn(tok, self.src)

    def test_v260_clipboard_verified_len_and_uia_accelerator_access_keys(self):
        for tok in (
            "SetClipboardVerified",
            '"clipboard_len"',
            '"verified"',
            "30006, 30007",
            '"accelerator_key"',
            '"access_key"',
            "Thread.Sleep(5);",
        ):
            with self.subTest(token=tok):
                self.assertIn(tok, self.src)

    def test_v300_zero_wpf_refs_user_kill_switch_and_security_workflows(self):
        for rel in ("cli/win-ssh-gui", ".github/workflows/ci.yml", "scripts/bench_e2e.py"):
            txt = (REPO_ROOT / rel).read_text(encoding="utf-8")
            for wpf_dll in ("UIAutomationClient.dll", "UIAutomationTypes.dll", "WindowsBase.dll"):
                self.assertNotIn(wpf_dll, txt, f"{wpf_dll} must be removed from {rel}")

        for tok in (
            "USER_INTERRUPT_PX = 40",
            "GetCursorPos",
            "RecordExpectedCursor",
            "CheckCursorNotInterrupted",
            "HasExpCur",
            '"user_interrupted"',
            '"delta_px"',
            '"threshold_px"',
        ):
            with self.subTest(kill_switch=tok):
                self.assertIn(tok, self.src)

        self.assertTrue((REPO_ROOT / "SKILL.md").is_file(), "Root SKILL.md must exist")
        codeql = (REPO_ROOT / ".github" / "workflows" / "codeql.yml").read_text(encoding="utf-8")
        self.assertIn("security-events: write", codeql)
        self.assertIn("github/codeql-action", codeql)
        scorecard = (REPO_ROOT / ".github" / "workflows" / "scorecard.yml").read_text(encoding="utf-8")
        self.assertIn("ossf/scorecard-action", scorecard)
        self.assertIn("security-events: write", scorecard)

    def test_v310_mcp_registry_server_json_readme_marker_and_publish_workflow(self):
        srv_path = REPO_ROOT / "server.json"
        self.assertTrue(srv_path.is_file(), "Root server.json must exist")
        srv = json.loads(srv_path.read_text(encoding="utf-8"))
        self.assertEqual(srv["$schema"], "https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json")
        self.assertEqual(srv["name"], "io.github.Apartman36/win-ssh-gui")
        self.assertEqual(srv["title"], "win-ssh-gui")
        self.assertEqual(srv["version"], "4.0.0")
        self.assertTrue(1 <= len(srv["description"]) <= 100)
        self.assertEqual(srv["repository"], {"url": "https://github.com/Apartman36/win-ssh-gui", "source": "github"})
        self.assertIsInstance(srv.get("packages"), list)
        self.assertEqual(len(srv["packages"]), 1)
        pkg = srv["packages"][0]
        self.assertEqual(pkg["registryType"], "pypi")
        self.assertEqual(pkg["registryBaseUrl"], "https://pypi.org")
        self.assertEqual(pkg["identifier"], "win-ssh-gui")
        self.assertEqual(pkg["version"], "4.0.0")
        self.assertEqual(pkg["runtimeHint"], "uvx")
        self.assertEqual(pkg["transport"], {"type": "stdio"})

        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("<!-- mcp-name: io.github.Apartman36/win-ssh-gui -->", readme)
        self.assertIn(
            "[![OpenSSF Best Practices](https://www.bestpractices.dev/projects/18632/badge)](https://www.bestpractices.dev/en/projects/18632)",
            readme,
        )

        pub = (REPO_ROOT / ".github" / "workflows" / "publish-pypi.yml").read_text(encoding="utf-8")
        for tok in (
            "publish-mcp-registry:",
            "needs: publish",
            "id-token: write",
            "mcp-publisher validate server.json",
            "mcp-publisher login github-oidc",
            "mcp-publisher publish",
        ):
            self.assertIn(tok, pub, f"Missing {tok!r} in publish-pypi.yml")

        with tempfile.TemporaryDirectory() as td:
            py_compile.compile(str(REPO_ROOT / "win_ssh_gui" / "recipes.py"), cfile=os.path.join(td, "recipes.pyc"), doraise=True)

    def test_docker_hygiene_ci_checkout_and_doc_sync(self):
        pub = (REPO_ROOT / ".github" / "workflows" / "publish-pypi.yml").read_text(encoding="utf-8")
        self.assertGreaterEqual(
            pub.count("persist-credentials: false"),
            pub.count("uses: actions/checkout@"),
            "Every actions/checkout in publish-pypi.yml should set persist-credentials: false",
        )

        dockerignore = (REPO_ROOT / ".dockerignore").read_text(encoding="utf-8")
        lines = [line.strip() for line in dockerignore.splitlines() if line.strip() and not line.strip().startswith("#")]
        self.assertIn(".git", lines)
        self.assertIn(".github/*", lines)
        self.assertIn("!.github/requirements-docker.txt", lines)
        self.assertIn("assets/", lines)
        self.assertIn("tests/", lines)

        dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("USER appuser", dockerfile)
        self.assertNotIn("chown -R appuser", dockerfile, "Dockerfile should keep editable /app read-only for appuser")

        cs_src = self.src
        m_entries = re.search(r"private const int MAX_ENTRIES\s*=\s*(\d+);", cs_src)
        self.assertIsNotNone(m_entries, "Missing ReqDedupCache MAX_ENTRIES constant in windows/*.cs")
        max_entries_str = f"{m_entries.group(1)} entries"
        spec = (REPO_ROOT / "docs" / "SPEC.md").read_text(encoding="utf-8")
        sec = (REPO_ROOT / "docs" / "SECURITY.md").read_text(encoding="utf-8")
        self.assertIn(max_entries_str, spec, f"docs/SPEC.md ReqDedupCache count should match {max_entries_str!r}")
        self.assertIn(max_entries_str, sec, f"docs/SECURITY.md ReqDedupCache count should match {max_entries_str!r}")
        self.assertNotIn("Chebyshev", spec, "docs/SPEC.md should document Euclidean cursor kill-switch distance")
        self.assertIn("Euclidean", spec)

    def test_csharp_clipboard_privacy_bitmap_dispose_bg_annot_and_action_norm(self):
        # 1. SetClipboardTextNoHistory sets ExcludeClipboardContentFromMonitorProcessing when excludeMonitor is true
        m_nohist = re.search(
            r"public static void SetClipboardTextNoHistory\(string text, bool excludeMonitor\)\s*\{.*?\n        \}",
            self.src,
            re.DOTALL,
        )
        self.assertIsNotNone(m_nohist, "Missing SetClipboardTextNoHistory(string text, bool excludeMonitor)")
        self.assertIn("ExcludeClipboardContentFromMonitorProcessing", m_nohist.group(0))
        self.assertIn("CanIncludeInClipboardHistory", m_nohist.group(0))
        self.assertIn("CanUploadToCloudClipboard", m_nohist.group(0))

        # 2. OP_CLIP_SET uses SetClipboardTextNoHistory(toSet, false) (no Win+V/Cloud leak, keeps clipboard get working)
        m_clip_set = re.search(r"case OP_CLIP_SET:.*?break;", self.src, re.DOTALL)
        self.assertIsNotNone(m_clip_set, "Missing OP_CLIP_SET case")
        self.assertIn("SetClipboardTextNoHistory(toSet, false)", m_clip_set.group(0))

        # 3. CaptureClipboardOnSta disposes s.ClonedImage on clipboard write exception
        m_cap_clip = re.search(r"private static ClipboardSnapshot CaptureClipboardOnSta\(.*?\n        \}", self.src, re.DOTALL)
        self.assertIsNotNone(m_cap_clip, "Missing CaptureClipboardOnSta")
        self.assertIn("SetClipboardTextNoHistory(textToSet, true)", m_cap_clip.group(0))
        self.assertIn("s.ClonedImage.Dispose()", m_cap_clip.group(0))

        # 4. Background PrintWindow annotate does not overwrite foreground _annotMap cache
        self.assertIn("bool cacheAnnot = (bgWin == null || bgWin.Hwnd == Win32.GetForegroundWindow());", self.src)
        self.assertIn("if (cacheAnnot) resp[\"annotation_id\"] = annotationId;", self.src)

        # 5. HandleClientWorker and Dispatch both normalize action for shutdown dedup, closeAfter & CaptureIntoResp
        self.assertIn('action = GetStr(req, "action", "").Trim().ToLowerInvariant();', self.src)
        m_disp = re.search(r"private static Dictionary<string, object> Dispatch\(.*?\n        \}", self.src, re.DOTALL)
        self.assertIsNotNone(m_disp, "Missing Dispatch method")
        self.assertIn('string action = GetStr(req, "action", "").Trim().ToLowerInvariant();', m_disp.group(0))
        self.assertIn('req["action"] = action;', m_disp.group(0))

    def test_v320_wait_for_window_closed_support(self):
        m_wait = re.search(
            r"private static void HandleWaitFor\(.*?\n        \}",
            self.src,
            re.DOTALL,
        )
        self.assertIsNotNone(m_wait, "Missing HandleWaitFor method")
        body = m_wait.group(0)
        for tok in (
            'GetStr(req, "window_closed", "")',
            "WindowSelector closedSel =",
            "(closedSel != null)",
            'matchInfo["window_closed"] = winClosed',
        ):
            self.assertIn(tok, body, f"Missing {tok!r} in HandleWaitFor")

    def test_scorecard_fuzzing_and_signed_release_controls(self):
        for rel in (
            "fuzz/fuzz_parsers.py",
            ".clusterfuzzlite/project.yaml",
            ".clusterfuzzlite/Dockerfile",
            ".clusterfuzzlite/build.sh",
            ".github/workflows/cifuzz.yml",
        ):
            self.assertTrue((REPO_ROOT / rel).is_file(), f"Missing {rel}")

        fuzz_src = (REPO_ROOT / "fuzz" / "fuzz_parsers.py").read_text(encoding="utf-8")
        self.assertIn("import atheris", fuzz_src)
        with tempfile.TemporaryDirectory() as td:
            py_compile.compile(str(REPO_ROOT / "fuzz" / "fuzz_parsers.py"), cfile=os.path.join(td, "fuzz_parsers.pyc"), doraise=True)

        cfl_df = (REPO_ROOT / ".clusterfuzzlite" / "Dockerfile").read_text(encoding="utf-8")
        self.assertRegex(cfl_df, r"^FROM\s+gcr\.io/oss-fuzz-base/base-builder-python@sha256:[0-9a-f]{64}\b")

        for wf in (REPO_ROOT / ".github" / "workflows").glob("*.yml"):
            txt = wf.read_text(encoding="utf-8")
            self.assertRegex(txt, r"(?m)^permissions:\s*\n\s+contents:\s*read\b", f"Missing read-only top-level permissions in {wf.name}")
            for m in re.finditer(r"uses:\s*([^\s#]+)", txt):
                self.assertRegex(m.group(1), r"^[^@]+@[0-9a-f]{40}$", f"Unpinned action in {wf.name}: {m.group(1)}")

        pub = (REPO_ROOT / ".github" / "workflows" / "publish-pypi.yml").read_text(encoding="utf-8")
        for tok in ("sigstore/cosign-installer@", "actions/attest-build-provenance@", "cosign sign-blob", ".sigstore.json", ".intoto.jsonl"):
            self.assertIn(tok, pub, f"Missing {tok!r} in publish-pypi.yml")

    def test_v330_key_combo_alias_fallback_in_csharp(self):
        m_key = re.search(r'case "key":(.*?)case "clipboard":', self.src, re.DOTALL)
        self.assertIsNotNone(m_key, "Missing case \"key\": block")
        body = m_key.group(1)
        for tok in (
            'string comboRaw = GetStr(req, "combo", "");',
            'if (string.IsNullOrWhiteSpace(comboRaw)) comboRaw = GetStr(req, "key", "");',
            'if (string.IsNullOrWhiteSpace(comboRaw)) comboRaw = GetStr(req, "keys", "");',
            "ParseComboTokens(comboRaw)",
        ):
            self.assertIn(tok, body, f"Missing {tok!r} in C# case \"key\"")

    def test_v331_winui3_unicode_pacing_and_message_sync(self):
        self.assertIn("SendMessageTimeout(", self.src)
        m_flush = re.search(
            r"private static void FlushInputBatch\([^)]+\)\s*\{.*?\n        \}",
            self.src,
            re.DOTALL,
        )
        self.assertIsNotNone(m_flush, "Missing FlushInputBatch method")
        flush_body = m_flush.group(0)
        self.assertIn("Thread.Sleep(5);", flush_body)
        self.assertIn("SendMessageTimeout(syncHwnd, 0u, IntPtr.Zero, IntPtr.Zero, 2u, 100u, out r);", flush_body)

        m_send = re.search(
            r"public static void SendUnicodeText\(string text\)\s*\{.*?\n        \}",
            self.src,
            re.DOTALL,
        )
        self.assertIsNotNone(m_send, "Missing SendUnicodeText method")
        send_body = m_send.group(0)
        for tok in (
            "GetGUIThreadInfo(0u, ref gti)",
            "RichEditD2DPT",
            "InputSite",
            "CoreWindow",
            "Xaml",
            "WinUI",
            "|Notepad|",
            "maxChunk = 2",
            "syncHwnd = foc",
            "char.IsHighSurrogate(c)",
        ):
            self.assertIn(tok, send_body, f"Missing {tok!r} in SendUnicodeText")

    def test_v331_som_inset_badges_and_high_contrast_halo(self):
        m_ann = re.search(
            r"private static List<Dictionary<string, object>> AnnotateBitmapWithUia\(.*?\n        \}",
            self.src,
            re.DOTALL,
        )
        self.assertIsNotNone(m_ann, "Missing AnnotateBitmapWithUia method")
        body = m_ann.group(0)
        self.assertNotIn("dy - bh", body, "SoM badges must be inset inside elemRect, not drawn above into neighbor row")
        for tok in (
            "haloPen",
            "int ix = (dw >= bw + 6) ? 3 : ((dw >= bw + 4) ? 2 : 0);",
            "int iy = (dh >= bh + 6) ? 3 : ((dh >= bh + 4) ? 2 : 0);",
            "Math.Max(1, Math.Min(outW - bw - 2, dx + ix))",
            "Math.Max(1, Math.Min(outH - bh - 2, dy + iy))",
            "g.DrawRectangle(haloPen, bx - 1, by - 1, bw + 2, bh + 2);",
            "g.DrawRectangle(whitePen, bx, by, bw, bh);",
        ):
            self.assertIn(tok, body, f"Missing {tok!r} in AnnotateBitmapWithUia")

    def test_v340_chromium_lazy_axtree_retry_and_som_priority_cap(self):
        m_uia = re.search(
            r"private static List<Dictionary<string, object>> GetUiaElements\(.*?\n        \}",
            self.src,
            re.DOTALL,
        )
        self.assertIsNotNone(m_uia, "Missing GetUiaElements method")
        uia_body = m_uia.group(0)
        for tok in (
            "for (int attempt = 0; attempt < 2; attempt++)",
            "res.Count > 8",
            'rl == "Document"',
            '"Chrome_WidgetWin_1"',
            '"|chrome|msedge|electron|code|"',
            "Thread.Sleep(150);",
        ):
            self.assertIn(tok, uia_body, f"Missing {tok!r} in GetUiaElements")

        m_ann = re.search(
            r"private static List<Dictionary<string, object>> AnnotateBitmapWithUia\(.*?\n        \}",
            self.src,
            re.DOTALL,
        )
        self.assertIsNotNone(m_ann, "Missing AnnotateBitmapWithUia method")
        ann_body = m_ann.group(0)
        self.assertIn("for (int pass = 0; pass < 2 && nextIdx < maxN; pass++)", ann_body)
        self.assertIn('"Text"', ann_body)
        self.assertIn('GetInt(req, "annotate_max", 60)', self.src)

    def test_v340_fail_closed_drag_non_editable_type_warning_and_open_windows_hint(self):
        m_drag = re.search(r'case "drag":(.*?)case "scroll":', self.src, re.DOTALL)
        self.assertIsNotNone(m_drag, 'Missing case "drag": block')
        drag_body = m_drag.group(1)
        for tok in (
            'ReqInt(req, "x1", out dragX1)',
            'ReqInt(req, "y1", out dragY1)',
            'ReqInt(req, "x2", out dragX2)',
            'ReqInt(req, "y2", out dragY2)',
            'Fail(resp, "invalid_argument"',
        ):
            self.assertIn(tok, drag_body, f"Missing {tok!r} in case drag")
        self.assertNotIn('GetInt(req, "x1", 0)', drag_body)

        m_type = re.search(r'case "type":(.*?)case "key":', self.src, re.DOTALL)
        self.assertIsNotNone(m_type, 'Missing case "type": block')
        type_body = m_type.group(1)
        self.assertIn('resp["warning"] = "uia_index matched non-editable role=" + mRole;', type_body)
        self.assertIn('"|edit|document|combobox|spinner|"', type_body)

        m_focus = re.search(r'case "focus":(.*?)case "click":', self.src, re.DOTALL)
        self.assertIsNotNone(m_focus, 'Missing case "focus": block')
        self.assertIn('resp["open_windows"] = OpenWins();', m_focus.group(1))
        self.assertIn('else if (aex.ErrorCode == "window_not_found") { resp["open_windows"] = OpenWins(); }', self.src)
        self.assertIn("Win32.EnumerateTopLevelWindows(null, 5, true)", self.src)


if __name__ == "__main__":
    unittest.main()
