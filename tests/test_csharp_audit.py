"""Static audit of windows/win-ssh-gui.cs for v1.3.0 features & C# 5 (.NET 4.x csc.exe) compatibility."""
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


class TestCSharpV13Audit(unittest.TestCase):
    def setUp(self):
        self.src = CS_PATH.read_text(encoding="utf-8")
        self.code = strip_strings_and_comments(self.src)

    def test_v13_version_and_required_apis_present(self):
        required_tokens = [
            'private const string VERSION = "1.3.0";',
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
        ]
        for tok in required_tokens:
            with self.subTest(token=tok):
                self.assertIn(tok, self.src)

    def test_no_csharp6_plus_interpolated_strings(self):
        self.assertIsNone(re.search(r'(?<!@)\$"', self.src), "C# 6 $ string interpolation found")
        self.assertIsNone(re.search(r'\$@"|@\$"', self.src), "C# 6/8 $@ verbatim interpolation found")

    def test_no_csharp6_plus_null_conditional_or_nameof(self):
        self.assertIsNone(re.search(r'\?\.|\?\[', self.code), "C# 6 null-conditional operator (?./?[) found")
        self.assertIsNone(re.search(r'\bnameof\s*\(', self.code), "C# 6 nameof() operator found")

    def test_no_csharp7_inline_out_var_declarations(self):
        # Match `out <type> <ident>` inside calls (not inside method/extern parameter lists).
        # Parameter lists have `(` or `,` before `out`, whereas in method declarations
        # we check lines that don't start with access modifiers or interface method signatures.
        for lineno, line in enumerate(self.src.splitlines(), 1):
            stripped = line.strip()
            if stripped.startswith(("[DllImport", "public ", "private ", "internal ", "int ", "void ", "bool ")):
                continue
            m = re.search(r'\bout\s+(?:var|int|uint|bool|string|long|double|Guid|IntPtr)\s+\w+', stripped)
            self.assertIsNone(m, f"Line {lineno} uses C# 7 inline out variable declaration: {stripped}")

    def test_no_csharp8_using_declarations(self):
        self.assertIsNone(
            re.search(r'\busing\s+(?:var|[A-Z]\w*)\s+\w+\s*=', self.code),
            "C# 8 using declaration (without parentheses) found",
        )

    def test_balanced_braces(self):
        depth = 0
        for ch in self.code:
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                self.assertGreaterEqual(depth, 0, "Unmatched closing brace")
        self.assertEqual(depth, 0, "Unclosed opening brace")


if __name__ == "__main__":
    unittest.main()
