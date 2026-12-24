"""Unit tests for opt-in --recipes layer (win_ssh_gui/recipes.py + win_gui_recipe MCP tool)."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
MCP_PATH = REPO_ROOT / "mcp" / "win_ssh_gui_mcp.py"


def load_mcp_module():
    spec = importlib.util.spec_from_file_location("win_ssh_gui_mcp_recipes_test", str(MCP_PATH))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestRecipesV310(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.recipes_dir = Path(self.tmp.name) / "recipes"
        self.mcp = load_mcp_module()
        self.mcp.configure_runtime(
            local=True,
            auto_init=False,
            profile="full",
            recipes=True,
            recipes_dir=str(self.recipes_dir),
            read_only=False,
            disable_tools=set(),
            require_active_console=False,
        )

    def tearDown(self):
        if self.mcp._CLI_MOD is not None:
            self.mcp._CLI_MOD.close_persistent_connection()
        self.tmp.cleanup()

    def _call(self, args: dict):
        ok, blocks = self.mcp.dispatch_tool("win_gui_recipe", args)
        return ok, json.loads(blocks[0]["text"])

    def test_default_recipes_disabled_keeps_14_tools_and_budget_under_16500(self):
        self.mcp.configure_runtime(profile="full", recipes=False, read_only=False, disable_tools=set())
        active = self.mcp.get_active_tools()
        self.assertEqual(len(active), 14)
        self.assertNotIn("win_gui_recipe", {t["name"] for t in active})
        ctx_chars = len(json.dumps(active, separators=(",", ":"))) + len(self.mcp.SERVER_INSTRUCTIONS)
        self.assertLessEqual(ctx_chars, 16500)

        ok, meta = self._call({"mode": "list"})
        self.assertFalse(ok)
        self.assertEqual(meta["error_code"], "tool_disabled")

        # JSON-RPC without --recipes rejects win_gui_recipe as unknown tool (-32602)
        reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "win_gui_recipe", "arguments": {"mode": "list"}}}),
        ]) + "\n"
        env = dict(os.environ)
        env.pop("WIN_SSH_GUI_RECIPES", None)
        p = subprocess.run([sys.executable, str(MCP_PATH), "--local"], input=reqs, capture_output=True, text=True, check=True, env=env)
        lines = [json.loads(line) for line in p.stdout.strip().splitlines()]
        self.assertEqual(len(lines[0]["result"]["tools"]), 14)
        self.assertEqual(lines[1]["error"]["code"], -32602)

    def test_recipes_schema_glama_a_and_no_output_schema(self):
        active = self.mcp.get_active_tools()
        self.assertEqual(len(active), 15)
        rt = next(t for t in active if t["name"] == "win_gui_recipe")
        self.assertTrue(rt.get("title"))
        self.assertTrue(40 <= len(rt["description"]) <= 240)
        self.assertNotIn("outputSchema", rt)
        self.assertNotIn("win_gui_recipe", self.mcp.STRUCTURED_OUTPUT_TOOLS)
        for p_name, p_def in rt["inputSchema"]["properties"].items():
            self.assertTrue(p_def.get("description"), f"win_gui_recipe.{p_name} missing description")
        step_props = rt["inputSchema"]["properties"]["steps"]["items"]["properties"]
        self.assertTrue(step_props["action"].get("description"))

        # --profile core --recipes exposes 7 + 1 = 8 tools
        self.mcp.configure_runtime(profile="core", recipes=True, recipes_dir=str(self.recipes_dir), read_only=False, disable_tools=set())
        core_names = {t["name"] for t in self.mcp.get_active_tools()}
        self.assertEqual(len(core_names), 8)
        self.assertIn("win_gui_recipe", core_names)

    def test_crud_dry_run_param_substitution_expect_process_and_live_run(self):
        ok0, m0 = self._call({"mode": "list"})
        self.assertTrue(ok0)
        self.assertEqual(m0["count"], 0)
        self.assertEqual(m0["recipes"], [])

        steps = [
            {"action": "key", "combo": "Ctrl+l"},
            {"action": "type", "text": "{url}?q={query}", "paste": True, "press_enter": True},
            {"action": "wait_for", "title_regex": "^Result{1,3}$", "timeout_ms": 2000},
        ]
        ok_s, m_s = self._call({
            "mode": "save",
            "name": "open-url_v1.0",
            "process": "chrome",
            "description": "Navigate Chrome to URL",
            "params": {"url": "https://example.com", "query": None},
            "steps": steps,
        })
        self.assertTrue(ok_s, m_s)
        self.assertEqual(m_s["step_count"], 3)
        self.assertTrue((self.recipes_dir / "open-url_v1.0.json").is_file())

        ok_l, m_l = self._call({"mode": "list", "process": "CHROME"})
        self.assertTrue(ok_l)
        self.assertEqual(m_l["count"], 1)
        self.assertEqual(m_l["recipes"][0]["name"], "open-url_v1.0")
        ok_l2, m_l2 = self._call({"mode": "list", "process": "notepad"})
        self.assertTrue(ok_l2)
        self.assertEqual(m_l2["count"], 0)

        ok_g, m_g = self._call({"mode": "get", "name": "open-url_v1.0"})
        self.assertTrue(ok_g)
        self.assertEqual(m_g["recipe"]["process"], "chrome")
        self.assertEqual(len(m_g["recipe"]["steps"]), 3)

        # Missing required param fails closed
        ok_miss, m_miss = self._call({"mode": "run", "name": "open-url_v1.0", "dry_run": True})
        self.assertFalse(ok_miss)
        self.assertEqual(m_miss["error_code"], "missing_recipe_param")

        # dry_run compiles params non-recursively, preserves regex {1,3}, forwards expect_process, never calls send_request
        cli = self.mcp._get_cli_module()
        with mock.patch.object(cli, "send_request", side_effect=AssertionError("dry_run must not send")):
            ok_dry, m_dry = self._call({
                "mode": "run",
                "name": "open-url_v1.0",
                "params": {"query": "{url}"},
                "want_shot": True,
                "expected_layout_hash": "a1b2c3d4e5f6",
                "dry_run": True,
            })
        self.assertTrue(ok_dry, m_dry)
        self.assertIs(m_dry["dry_run"], True)
        batch = m_dry["batch"]
        self.assertEqual(batch["action"], "batch")
        self.assertEqual(batch["expect_process"], "chrome")
        self.assertEqual(batch["expected_layout_hash"], "a1b2c3d4e5f6")
        self.assertIs(batch["want_shot"], True)
        # Non-recursive substitution: {query} -> literal "{url}", NOT re-expanded!
        self.assertEqual(batch["steps"][1]["text"], "https://example.com?q={url}")
        self.assertEqual(batch["steps"][2]["title_regex"], "^Result{1,3}$")

        # Live run executes via standard win_gui_batch request path
        sent = []
        with mock.patch.object(cli, "send_request", side_effect=lambda _c, p, **kw: (sent.append(dict(p)), {"ok": True, "action": "batch", "completed_steps": 3})[1]):
            ok_run, m_run = self._call({
                "mode": "run",
                "name": "open-url_v1.0",
                "params": {"url": "https://github.com", "query": "mcp"},
                "want_shot": False,
            })
        self.assertTrue(ok_run, m_run)
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["action"], "batch")
        self.assertEqual(sent[0]["expect_process"], "chrome")
        self.assertEqual(sent[0]["steps"][1]["text"], "https://github.com?q=mcp")

        # Delete and verify not found
        ok_d, m_d = self._call({"mode": "delete", "name": "open-url_v1.0"})
        self.assertTrue(ok_d)
        self.assertIs(m_d["deleted"], True)
        ok_g2, m_g2 = self._call({"mode": "get", "name": "open-url_v1.0"})
        self.assertFalse(ok_g2)
        self.assertEqual(m_g2["error_code"], "recipe_not_found")

    def test_security_invalid_names_path_traversal_and_symlinks_refused(self):
        bad_names = [
            "../evil",
            "..\\evil",
            "/etc/passwd",
            "C:\\Windows\\win.ini",
            ".hidden",
            "-dash",
            "sub/dir",
            "has space",
            "valid_name\n",
            "foo..bar",
            "trailing.",
            "",
            "a" * 65,
            None,
            123,
        ]
        for bad in bad_names:
            with self.subTest(bad_name=bad):
                ok1, m1 = self._call({"mode": "get", "name": bad})
                ok2, m2 = self._call({"mode": "save", "name": bad, "steps": [{"action": "ping"}]})
                ok3, m3 = self._call({"mode": "delete", "name": bad})
                self.assertFalse(ok1 or ok2 or ok3)
                self.assertEqual(m1["error_code"], "invalid_recipe_name")
                self.assertEqual(m2["error_code"], "invalid_recipe_name")
                self.assertEqual(m3["error_code"], "invalid_recipe_name")

        # Symlink file refusal (real symlink on POSIX / enabled Windows, plus deterministic mock check)
        self.recipes_dir.mkdir(parents=True, exist_ok=True)
        outside = Path(self.tmp.name) / "outside.json"
        outside.write_text(json.dumps({"name": "evil", "steps": [{"action": "ping"}]}), encoding="utf-8")
        link_file = self.recipes_dir / "symrec.json"
        symlink_created = False
        try:
            os.symlink(outside, link_file)
            symlink_created = True
        except OSError:
            symlink_created = False

        if symlink_created:
            for mode in ("get", "run", "delete"):
                ok_sym, m_sym = self._call({"mode": mode, "name": "symrec"})
                self.assertFalse(ok_sym)
                self.assertEqual(m_sym["error_code"], "symlink_refused")
            ok_s_sym, m_s_sym = self._call({"mode": "save", "name": "symrec", "steps": [{"action": "ping"}]})
            self.assertFalse(ok_s_sym)
            self.assertEqual(m_s_sym["error_code"], "symlink_refused")
            ok_l_sym, m_l_sym = self._call({"mode": "list"})
            self.assertTrue(ok_l_sym)
            self.assertEqual(m_l_sym["recipes"], [])

            # Symlink recipes_dir itself refused
            link_dir = Path(self.tmp.name) / "link_recipes"
            os.symlink(self.recipes_dir, link_dir)
            self.mcp.configure_runtime(recipes=True, recipes_dir=str(link_dir))
            ok_ld, m_ld = self._call({"mode": "list"})
            self.assertFalse(ok_ld)
            self.assertEqual(m_ld["error_code"], "symlink_refused")
            self.mcp.configure_runtime(recipes=True, recipes_dir=str(self.recipes_dir))

        # Cross-platform deterministic checks for symlink_refused & path_outside_recipes_dir
        recipes_mod = self.mcp._get_recipes_module()
        with mock.patch.object(recipes_mod, "_is_reparse_or_symlink", side_effect=lambda p: p.name == "fake_sym.json"):
            ok_ms, m_ms = self._call({"mode": "get", "name": "fake_sym"})
        self.assertFalse(ok_ms)
        self.assertEqual(m_ms["error_code"], "symlink_refused")

        orig_resolve = Path.resolve

        def escaping_resolve(p):
            if p.name == "escape_me.json":
                return outside.resolve()
            return orig_resolve(p)

        with mock.patch.object(Path, "resolve", escaping_resolve):
            ok_esc, m_esc = self._call({"mode": "get", "name": "escape_me"})
        self.assertFalse(ok_esc)
        self.assertEqual(m_esc["error_code"], "path_outside_recipes_dir")

    def test_forbids_shutdown_nested_batch_nested_recipe_limits_and_oversized(self):
        ok1, m1 = self._call({"mode": "save", "name": "bad1", "steps": [{"action": "shutdown"}]})
        ok2, m2 = self._call({"mode": "save", "name": "bad2", "steps": [{"action": "batch", "steps": []}]})
        ok3, m3 = self._call({"mode": "save", "name": "bad3", "steps": [{"action": "recipe", "mode": "list"}]})
        ok4, m4 = self._call({"mode": "save", "name": "bad4", "steps": [{"action": "ping"}] * 51})
        ok5, m5 = self._call({"mode": "save", "name": "bad5", "steps": [{"action": "type", "text": "A" * 33000}]})
        self.assertFalse(any((ok1, ok2, ok3, ok4, ok5)))
        self.assertEqual(m1["error_code"], "tool_disabled")
        self.assertEqual(m2["error_code"], "nested_batch")
        self.assertEqual(m3["error_code"], "nested_batch")
        self.assertEqual(m4["error_code"], "invalid_argument")
        self.assertEqual(m5["error_code"], "recipe_too_large")

        # Tampered recipe on disk with shutdown is also rejected on get/run
        self.recipes_dir.mkdir(parents=True, exist_ok=True)
        (self.recipes_dir / "tampered.json").write_text(
            json.dumps({"name": "tampered", "steps": [{"action": "shutdown"}]}),
            encoding="utf-8",
        )
        ok_t, m_t = self._call({"mode": "run", "name": "tampered", "dry_run": True})
        self.assertFalse(ok_t)
        self.assertEqual(m_t["error_code"], "tool_disabled")

    def test_enforces_disable_tools_read_only_and_strict_bool_types(self):
        self._call({"mode": "save", "name": "mut_rec", "steps": [{"action": "key", "combo": "Ctrl+S"}]})
        self._call({"mode": "save", "name": "type_uia", "steps": [{"action": "type", "text": "hi", "uia_index": 2}]})
        self._call({"mode": "save", "name": "ro_rec", "steps": [{"action": "status"}, {"action": "sleep", "ms": 10}]})

        # Strict _as_bool rejects string "false" (never bool("false") == True)
        for bad_args in (
            {"mode": "run", "name": "ro_rec", "dry_run": "false"},
            {"mode": "run", "name": "ro_rec", "dry_run": "true"},
            {"mode": "run", "name": "ro_rec", "dry_run": 1},
            {"mode": "run", "name": "ro_rec", "want_shot": "false"},
        ):
            with self.subTest(bad_args=bad_args):
                ok_b, m_b = self._call(bad_args)
                self.assertFalse(ok_b)
                self.assertEqual(m_b["error_code"], "invalid_argument")

        cli = self.mcp._get_cli_module()
        with mock.patch.object(cli, "send_request", side_effect=AssertionError("blocked recipe must not send")):
            # --disable-tools win_gui_key blocks mut_rec
            self.mcp.configure_runtime(recipes=True, recipes_dir=str(self.recipes_dir), disable_tools="win_gui_key", read_only=False)
            ok_dk, m_dk = self._call({"mode": "run", "name": "mut_rec"})
            self.assertFalse(ok_dk)
            self.assertEqual(m_dk["error_code"], "tool_disabled")

            # --disable-tools win_gui_click blocks type(uia_index>0) inside recipe
            self.mcp.configure_runtime(recipes=True, recipes_dir=str(self.recipes_dir), disable_tools="win_gui_click", read_only=False)
            ok_dc, m_dc = self._call({"mode": "run", "name": "type_uia"})
            self.assertFalse(ok_dc)
            self.assertEqual(m_dc["error_code"], "tool_disabled")

            # --disable-tools win_gui_batch blocks executing recipes
            self.mcp.configure_runtime(recipes=True, recipes_dir=str(self.recipes_dir), disable_tools="win_gui_batch", read_only=False)
            ok_db, m_db = self._call({"mode": "run", "name": "ro_rec"})
            self.assertFalse(ok_db)
            self.assertEqual(m_db["error_code"], "tool_disabled")

            # --read-only blocks save, delete, and mutating recipe run
            self.mcp.configure_runtime(recipes=True, recipes_dir=str(self.recipes_dir), disable_tools=set(), read_only=True)
            ok_rs, m_rs = self._call({"mode": "save", "name": "new_one", "steps": [{"action": "status"}]})
            ok_rd, m_rd = self._call({"mode": "delete", "name": "ro_rec"})
            ok_rm, m_rm = self._call({"mode": "run", "name": "mut_rec"})
            self.assertFalse(any((ok_rs, ok_rd, ok_rm)))
            self.assertEqual(m_rs["error_code"], "tool_disabled")
            self.assertEqual(m_rd["error_code"], "tool_disabled")
            self.assertEqual(m_rm["error_code"], "tool_disabled")

            # list and get still work in --read-only
            ok_rl, _ = self._call({"mode": "list"})
            ok_rg, _ = self._call({"mode": "get", "name": "ro_rec"})
            self.assertTrue(ok_rl and ok_rg)

        # Read-only recipe can run in --read-only mode
        sent = []
        with mock.patch.object(cli, "send_request", side_effect=lambda _c, p, **kw: (sent.append(dict(p)), {"ok": True})[1]):
            ok_rro, _ = self._call({"mode": "run", "name": "ro_rec"})
        self.assertTrue(ok_rro)
        self.assertEqual(sent[0]["action"], "batch")

    def test_stdio_jsonrpc_with_flag_and_env_var(self):
        reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                "name": "win_gui_recipe",
                "arguments": {"mode": "save", "name": "hello", "process": "notepad", "steps": [{"action": "type", "text": "{msg}"}]},
            }}),
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
                "name": "win_gui_recipe",
                "arguments": {"mode": "run", "name": "hello", "params": {"msg": "ok"}, "dry_run": True},
            }}),
        ]) + "\n"
        p = subprocess.run(
            [sys.executable, str(MCP_PATH), "--local", "--recipes", "--recipes-dir", str(self.recipes_dir)],
            input=reqs,
            capture_output=True,
            text=True,
            check=True,
        )
        lines = [json.loads(line) for line in p.stdout.strip().splitlines()]
        self.assertEqual(len(lines[1]["result"]["tools"]), 15)
        self.assertFalse(lines[2]["result"]["isError"])
        dry_meta = json.loads(lines[3]["result"]["content"][0]["text"])
        self.assertEqual(dry_meta["batch"]["expect_process"], "notepad")
        self.assertEqual(dry_meta["batch"]["steps"][0]["text"], "ok")

        # Also test WIN_SSH_GUI_RECIPES=1 env var
        env = dict(os.environ)
        env["WIN_SSH_GUI_RECIPES"] = "1"
        env["WIN_SSH_GUI_RECIPES_DIR"] = str(self.recipes_dir)
        p2 = subprocess.run(
            [sys.executable, str(MCP_PATH), "--local"],
            input=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}) + "\n",
            capture_output=True,
            text=True,
            check=True,
            env=env,
        )
        t_names = [t["name"] for t in json.loads(p2.stdout.strip())["result"]["tools"]]
        self.assertEqual(len(t_names), 15)
        self.assertIn("win_gui_recipe", t_names)

    def test_exact_placeholder_preserves_native_types_and_hardening_guards(self):
        # 1. Exact whole-string placeholder preserves int/bool/float; embedded placeholder stays str
        ok_s, _ = self._call({
            "mode": "save",
            "name": "typed_click",
            "steps": [
                {"action": "click", "x": "{x}", "y": "{y}", "double": "{dbl}"},
                {"action": "type", "text": "val={x}:{dbl}", "uia_index": "{idx}"},
                {"action": "type", "text": "{x}\n"},
            ],
            "params": {"x": 100, "y": None, "dbl": False, "idx": 0},
        })
        self.assertTrue(ok_s)
        ok_d, m_d = self._call({
            "mode": "run",
            "name": "typed_click",
            "params": {"x": 420, "y": 310, "dbl": True, "idx": 3},
            "dry_run": True,
        })
        self.assertTrue(ok_d, m_d)
        s0, s1, s2 = m_d["batch"]["steps"]
        self.assertIs(type(s0["x"]), int)
        self.assertEqual(s0["x"], 420)
        self.assertIs(type(s0["y"]), int)
        self.assertEqual(s0["y"], 310)
        self.assertIs(s0["double"], True)
        self.assertEqual(s1["text"], "val=420:true")
        self.assertIs(type(s1["uia_index"]), int)
        self.assertEqual(s1["uia_index"], 3)
        # Trailing newline must NOT match exact placeholder (no silent newline stripping)
        self.assertEqual(s2["text"], "420\n")

        # 2. --disable-tools win_gui_click blocks recipe type with parameterized uia_index
        self.mcp.configure_runtime(recipes=True, recipes_dir=str(self.recipes_dir), disable_tools="win_gui_click", read_only=False)
        ok_blk, m_blk = self._call({
            "mode": "run",
            "name": "typed_click",
            "params": {"x": 10, "y": 20, "idx": 2},
            "dry_run": True,
        })
        self.assertFalse(ok_blk)
        self.assertEqual(m_blk["error_code"], "tool_disabled")

        # --disable-tools win_gui_shot blocks recipe run with want_shot=True
        self.mcp.configure_runtime(recipes=True, recipes_dir=str(self.recipes_dir), disable_tools="win_gui_shot", read_only=False)
        self._call({"mode": "save", "name": "ro_only", "steps": [{"action": "status"}]})
        ok_ws, m_ws = self._call({"mode": "run", "name": "ro_only", "want_shot": True, "dry_run": True})
        self.assertFalse(ok_ws)
        self.assertEqual(m_ws["error_code"], "tool_disabled")

        self.mcp.configure_runtime(recipes=True, recipes_dir=str(self.recipes_dir), disable_tools=set(), read_only=False)

        # 3. Windows reserved device names rejected
        for reserved in ("CON", "nul", "PRN", "AUX", "COM1", "lpt9", "CON.backup"):
            with self.subTest(reserved=reserved):
                ok_r, m_r = self._call({"mode": "save", "name": reserved, "steps": [{"action": "ping"}]})
                self.assertFalse(ok_r)
                self.assertEqual(m_r["error_code"], "invalid_recipe_name")

        # 4. Non-finite float params rejected (NaN / Inf)
        for bad_num in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(bad_num=bad_num):
                ok_f, m_f = self._call({
                    "mode": "save",
                    "name": "nan_test",
                    "steps": [{"action": "ping"}],
                    "params": {"v": bad_num},
                })
                self.assertFalse(ok_f)
                self.assertEqual(m_f["error_code"], "invalid_argument")

        # 5. Memory amplification DoS capped by MAX_COMPILED_RECIPE_BYTES
        ok_amp_s, _ = self._call({
            "mode": "save",
            "name": "amp_test",
            "steps": [{"action": "type", "text": "{p}" * 40} for _ in range(30)],
            "params": {"p": None},
        })
        self.assertTrue(ok_amp_s)
        ok_amp_r, m_amp_r = self._call({
            "mode": "run",
            "name": "amp_test",
            "params": {"p": "A" * 2000},
            "dry_run": True,
        })
        self.assertFalse(ok_amp_r)
        self.assertEqual(m_amp_r["error_code"], "recipe_too_large")

    def test_v320_recipe_supports_coord_space_shot_and_window_closed(self):
        import base64
        ok_s, _ = self._call({
            "mode": "save",
            "name": "shot_click_close",
            "steps": [
                {"action": "click", "x": "{cx}", "y": "{cy}", "coord_space": "shot"},
                {"action": "wait_for", "window_closed": "{dlg}", "timeout_ms": 3000},
            ],
            "params": {"cx": None, "cy": None, "dlg": "Progress"},
        })
        self.assertTrue(ok_s)

        # Without cached shot, dry_run fails closed with no_shot_context
        ok_ns, m_ns = self._call({"mode": "run", "name": "shot_click_close", "params": {"cx": 100, "cy": 50}, "dry_run": True})
        self.assertFalse(ok_ns)
        self.assertEqual(m_ns["error_code"], "no_shot_context")

        # Populate shot cache via win_gui_shot
        cli = self.mcp._get_cli_module()
        b64 = base64.b64encode(b"\xff\xd8\xff\xd9").decode("ascii")
        shot_resp = {
            "ok": True,
            "layout_hash": "rec_lh_320",
            "image": {
                "format": "jpeg", "bytes": 4,
                "x": 100, "y": 50, "width": 640, "height": 360,
                "orig_width": 1280, "orig_height": 720, "scale_x": 2.0, "scale_y": 2.0,
                "data_b64": b64,
            },
        }
        with mock.patch.object(cli, "send_request", return_value=shot_resp):
            ok_sh, _ = self.mcp.dispatch_tool("win_gui_shot", {"max_width": 640})
        self.assertTrue(ok_sh)

        ok_dry, m_dry = self._call({"mode": "run", "name": "shot_click_close", "params": {"cx": 100, "cy": 50}, "dry_run": True})
        self.assertTrue(ok_dry, m_dry)
        batch_payload = m_dry["batch"]
        self.assertEqual(batch_payload["expected_layout_hash"], "rec_lh_320")
        self.assertEqual((batch_payload["steps"][0]["x"], batch_payload["steps"][0]["y"]), (300, 150))
        self.assertNotIn("coord_space", batch_payload["steps"][0])
        self.assertEqual(batch_payload["steps"][1]["window_closed"], "Progress")


if __name__ == "__main__":
    unittest.main()
