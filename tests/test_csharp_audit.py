"""Static audit of windows/win-ssh-gui.cs for v1.5.0 features & C# 5 (.NET 4.x csc.exe) compatibility."""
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


class TestCSharpV15Audit(unittest.TestCase):
    def setUp(self):
        self.src = CS_PATH.read_text(encoding="utf-8")
        self.code = strip_strings_and_comments(self.src)

    def test_v15_version_and_required_apis_present(self):
        required_tokens = [
            'private const string VERSION = "1.5.0";',
            "ProcessIdToSessionId",
            "WTSGetActiveConsoleSessionId",
            "GetDpiForMonitor",
            "MonitorFromPoint",
            "a5cd92ff-29be-454c-8d04-d82879fb3f1b",
            "aa509086-5ca9-4c25-8f95-589d3c07b48a",
            "IVirtualDesktopManager",
            "SHA256.Create()",
            "ComputeLayoutHash",
            '"session_id"',
            '"is_active_console"',
            '"layout_hash"',
            '"active_window_on_current_desktop"',
            '"expected_layout_hash"',
            '"require_active_console"',
            '"stale_layout"',
            '"inactive_session"',
            'case "click_uia":',
            # v1.4.0 hardening tokens
            "InputBlockedException",
            "SendInputsChecked",
            '"input_blocked"',
            '"inputs_sent"',
            '"inputs_expected"',
            "SendInput was blocked (possible UIPI/UAC or secure desktop)",
            "ThreadPool.QueueUserWorkItem",
            "SemaphoreSlim",
            "_inputLock",
            "READ_DEADLINE_MS",
            '"read_timeout"',
            "server_busy",
            "CreateJsonSerializer()",
            "InvalidMonitorException",
            '"invalid_monitor"',
            '"monitor_count"',
            "EnumWindows",
            "IsWindowVisible",
            "GetWindowTextLength",
            "FindMatchingWindows",
            '"focused_verified"',
            "WriteTokenSecurely",
            "BuildOwnerOnlyFileSecurity",
            "File.Create(tmpPath, 4096, FileOptions.None, sec)",
            '"truncated"',
            "SelectBestUiaMatch",
            '"failed_step_index"',
            '"completed_steps"',
            "ParseComboTokens",
            '{"+",0xBB}',
            # v1.5.0 feature & security tokens
            "DwmGetWindowAttribute",
            "DWMWA_EXTENDED_FRAME_BOUNDS",
            "GetWindowRect",
            "SetWindowPos",
            "PostMessage",
            "WM_CLOSE",
            "TryGetWindowRect",
            "InvalidShotBoundsException",
            '"invalid_region"',
            '"invalid_window_rect"',
            '"active_window"',
            '"timeout_ms"',
            '"timed_out"',
            "RunClipboardSaveAndSet",
            '"press_enter"',
            "FileAttributes.ReparsePoint",
            "EnsureNotReparsePoint",
            "EnsureTokenDirectorySecure",
            "BuildOwnerOnlyDirectorySecurity",
        ]
        for tok in required_tokens:
            with self.subTest(token=tok):
                self.assertIn(tok, self.src)

    def test_all_sendinput_calls_checked(self):
        calls = re.findall(r'\bSendInput\s*\(', self.code)
        self.assertEqual(len(calls), 2, f"Expected exactly 2 SendInput( occurrences (DllImport + SendInputsChecked), found {len(calls)}")

    def test_is_locked_is_fail_closed(self):
        m = re.search(r'private static bool IsLocked\(\)\s*\{(.*?)\n        \}', self.src, re.DOTALL)
        self.assertIsNotNone(m, "IsLocked method not found")
        body = m.group(1)
        self.assertNotIn("catch (Win32Exception) { }", body)
        self.assertNotIn("catch (Win32Exception) { return false; }", body)
        self.assertNotIn("catch (InvalidOperationException) { }", body)
        self.assertNotIn("catch (InvalidOperationException) { return false; }", body)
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
        for lineno, line in enumerate(self.src.splitlines(), 1):
            stripped = line.strip()
            if stripped.startswith(("[DllImport", "public ", "private ", "internal ", "int ", "void ", "bool ")):
                continue
            m = re.search(r'\bout\s+(?:var|int|uint|bool|string|long|double|Guid|IntPtr|Rectangle|RECT)\s+\w+', stripped)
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


if __name__ == "__main__":
    unittest.main()
