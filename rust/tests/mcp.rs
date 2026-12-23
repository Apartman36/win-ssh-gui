//! Port of `tests/test_mcp.py` to the Rust MCP server binary. The tool schemas are checked
//! byte-for-byte against `tests/golden/tools.json`, generated from the Python v3.0.0 adapter.

mod common;

use serde_json::{Value, json};
use tempfile::TempDir;
use win_ssh_gui::mcp;

use common::{MockListener, TOKEN, local_args, rpc, run_mcp, text_of, tool_call};

fn golden_tools() -> Value {
    serde_json::from_str(
        &std::fs::read_to_string(format!(
            "{}/tests/golden/tools.json",
            env!("CARGO_MANIFEST_DIR")
        ))
        .unwrap(),
    )
    .unwrap()
}

struct Env {
    _dir: TempDir,
    home: TempDir,
    srv: MockListener,
    args: Vec<String>,
}

fn env(srv: MockListener) -> Env {
    let dir = TempDir::new().unwrap();
    let home = TempDir::new().unwrap();
    let tok = common::token_file(dir.path(), TOKEN);
    let args = local_args(srv.port, &tok);
    Env {
        _dir: dir,
        home,
        srv,
        args,
    }
}

impl Env {
    fn with(&self, extra: &[&str], lines: &[Value]) -> Vec<Value> {
        let mut args = self.args.clone();
        args.extend(extra.iter().map(|s| s.to_string()));
        run_mcp(&args, &[], lines, self.home.path())
    }
    fn names(&self, extra: &[&str]) -> Vec<String> {
        let replies = self.with(extra, &[rpc(1, "tools/list", json!({}))]);
        replies[0]["result"]["tools"]
            .as_array()
            .unwrap()
            .iter()
            .map(|t| t["name"].as_str().unwrap().to_string())
            .collect()
    }
    fn init_line() -> Value {
        rpc(
            0,
            "initialize",
            json!({"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "0"}}),
        )
    }
}

#[test]
fn tool_schemas_are_byte_identical_to_the_python_adapter() {
    let expected = golden_tools();
    let got = Value::Array(mcp::tools());
    assert_eq!(got, expected);
    // Compact size too — the README quotes "~3.8K tokens / 15,249 chars" for this exact payload.
    let (a, b) = (
        serde_json::to_string(&got).unwrap(),
        serde_json::to_string(&expected).unwrap(),
    );
    assert_eq!(a.len(), b.len());
    assert_eq!(mcp::tools().len(), 14);
    assert_eq!(
        mcp::SERVER_INSTRUCTIONS,
        std::fs::read_to_string(format!(
            "{}/tests/golden/server_instructions.txt",
            env!("CARGO_MANIFEST_DIR")
        ))
        .unwrap()
    );
    assert_eq!(mcp::ERROR_HINTS.len(), 31);
}

#[test]
fn initialize_negotiates_protocol_version_and_describes_server() {
    let e = env(MockListener::new(TOKEN).start());
    let replies = e.with(
        &[],
        &[
            Env::init_line(),
            rpc(1, "initialize", json!({"protocolVersion": "1999-01-01"})),
            rpc(2, "initialize", json!({})),
            rpc(3, "ping", json!({})),
        ],
    );
    assert_eq!(replies.len(), 4);
    assert_eq!(replies[0]["result"]["protocolVersion"], "2025-06-18");
    assert_eq!(
        replies[1]["result"]["protocolVersion"], "2025-11-25",
        "unknown version → newest supported"
    );
    assert_eq!(replies[2]["result"]["protocolVersion"], "2025-11-25");
    assert_eq!(replies[0]["result"]["capabilities"], json!({"tools": {}}));
    assert_eq!(
        replies[0]["result"]["serverInfo"],
        json!({"name": "win-ssh-gui", "version": "3.0.0"})
    );
    assert_eq!(
        replies[0]["result"]["instructions"],
        mcp::SERVER_INSTRUCTIONS
    );
    assert_eq!(replies[3]["result"], json!({}));
    assert!(replies.iter().all(|r| r["jsonrpc"] == "2.0"));
}

#[test]
fn protocol_errors_match_the_python_codes() {
    let e = env(MockListener::new(TOKEN).start());
    let replies = run_mcp(
        &e.args,
        &[],
        &[
            json!({"jsonrpc": "2.0", "id": 1, "method": 5}),
            rpc(2, "nope/method", json!({})),
            json!({"jsonrpc": "2.0", "method": "ping"}),
            json!(5),
            rpc(4, "tools/call", json!("not an object")),
            rpc(5, "tools/call", json!({"name": "win_gui_nothing"})),
            rpc(
                6,
                "tools/call",
                json!({"name": "win_gui_ping", "arguments": [1]}),
            ),
        ],
        e.home.path(),
    );
    let codes: Vec<i64> = replies
        .iter()
        .map(|r| r["error"]["code"].as_i64().unwrap())
        .collect();
    assert_eq!(codes, [-32600, -32601, -32700, -32602, -32602, -32602]);
    assert!(
        replies[2]["error"]["message"]
            .as_str()
            .unwrap()
            .starts_with("Parse error")
    );
    assert!(
        replies[3]["error"]["message"]
            .as_str()
            .unwrap()
            .starts_with("Invalid params")
    );
    assert_eq!(replies[0]["id"], json!(1));
    // Notifications and requests without an id are silently ignored.
    let replies = e.with(
        &[],
        &[
            json!({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            json!({"jsonrpc": "2.0", "method": "ping"}),
            rpc(7, "ping", json!({})),
        ],
    );
    assert_eq!(replies.len(), 1);
    assert_eq!(replies[0]["id"], json!(7));
}

#[test]
fn tools_list_full_core_read_only_and_disabled() {
    let e = env(MockListener::new(TOKEN).start());
    let full = e.names(&[]);
    assert_eq!(full.len(), 14);
    assert_eq!(
        full[..5],
        [
            "win_gui_ping",
            "win_gui_status",
            "win_gui_shot",
            "win_gui_uia",
            "win_gui_wait_for"
        ]
    );

    let core = e.names(&["--profile", "core"]);
    // Order follows TOOLS, not the membership set — as in Python's list comprehension.
    assert_eq!(
        core,
        [
            "win_gui_status",
            "win_gui_shot",
            "win_gui_focus",
            "win_gui_click",
            "win_gui_type",
            "win_gui_key",
            "win_gui_batch"
        ]
    );
    // argparse's choices=("full","core") rejects "FULL" too
    let mut args = e.args.clone();
    args.push("--profile".into());
    args.push("nope".into());
    let out = std::process::Command::new(env!("CARGO_BIN_EXE_win-ssh-gui-mcp"))
        .args(&args)
        .env_clear()
        .env("HOME", e.home.path())
        .output()
        .unwrap();
    assert!(!out.status.success());
    assert!(String::from_utf8_lossy(&out.stderr).contains("invalid value"));

    let ro = e.names(&["--read-only"]);
    assert_eq!(
        ro,
        [
            "win_gui_ping",
            "win_gui_status",
            "win_gui_shot",
            "win_gui_uia",
            "win_gui_wait_for"
        ]
    );
    let disabled = e.names(&[
        "--disable-tools",
        "win_gui_clipboard, win_gui_drag,,win_gui_ping",
    ]);
    assert_eq!(disabled.len(), 11);
    assert!(
        !disabled.contains(&"win_gui_clipboard".to_string())
            && !disabled.contains(&"win_gui_drag".to_string())
            && !disabled.contains(&"win_gui_ping".to_string())
    );

    // The same policy through the environment.
    let replies = run_mcp(
        &e.args,
        &[("WIN_SSH_GUI_PROFILE", "core")],
        &[rpc(1, "tools/list", json!({}))],
        e.home.path(),
    );
    assert_eq!(replies[0]["result"]["tools"].as_array().unwrap().len(), 7);
    let replies = run_mcp(
        &e.args,
        &[("WIN_SSH_GUI_READ_ONLY", "1")],
        &[rpc(1, "tools/list", json!({}))],
        e.home.path(),
    );
    assert_eq!(replies[0]["result"]["tools"].as_array().unwrap().len(), 5);
    // Flags beat the environment: --profile full with WIN_SSH_GUI_PROFILE=core stays full.
    let replies = run_mcp(
        &[
            e.args.clone(),
            vec!["--profile".to_string(), "full".to_string()],
        ]
        .concat(),
        &[("WIN_SSH_GUI_PROFILE", "core")],
        &[rpc(1, "tools/list", json!({}))],
        e.home.path(),
    );
    assert_eq!(replies[0]["result"]["tools"].as_array().unwrap().len(), 14);
}

#[test]
fn ping_status_uia_clipboard_return_structured_content() {
    let e = env(MockListener::new(TOKEN).start());
    let replies = e.with(
        &[],
        &[
            tool_call(1, "win_gui_ping", json!({})),
            tool_call(2, "win_gui_status", json!({})),
            tool_call(
                3,
                "win_gui_uia",
                json!({"max": 10, "depth": 3, "timeout_ms": 900}),
            ),
            tool_call(4, "win_gui_clipboard", json!({"mode": "set", "text": "hi"})),
        ],
    );
    assert!(
        replies
            .iter()
            .all(|r| r["result"]["isError"] == json!(false)),
        "{replies:?}"
    );
    for r in &replies {
        assert_eq!(r["result"]["content"][0]["type"], "text");
        assert_eq!(
            r["result"]["structuredContent"],
            text_of(r),
            "structuredContent mirrors the text block"
        );
    }
    assert_eq!(text_of(&replies[0])["ok"], json!(true));
    let sent = e.srv.recv();
    let actions: Vec<&str> = sent.iter().map(|m| m["action"].as_str().unwrap()).collect();
    assert_eq!(actions, ["ping", "status", "uia", "clipboard"]);
    assert_eq!(sent[2]["timeout_ms"], json!(900));
    assert_eq!(sent[3]["text"], "hi");
    assert_eq!(
        e.srv.accepts(),
        1,
        "one keep-alive connection serves the whole session"
    );
}

#[test]
fn shot_returns_image_block_and_never_structured_content() {
    use base64::Engine;
    let b64 = base64::engine::general_purpose::STANDARD.encode(b"\x89PNG fake");
    let e = env(MockListener::new(TOKEN)
        .handler({
            let b64 = b64.clone();
            move |_| json!({"ok": true, "action": "shot", "image": {"data_b64": b64, "format": "png", "bytes": 11, "x": 0, "y": 0, "width": 1280, "height": 720, "orig_width": 2560, "orig_height": 1440, "scale_x": 0.5, "scale_y": 0.5, "frame_hash": "0123456789abcdef"}})
        })
        .start());
    let replies = e.with(&[], &[tool_call(1, "win_gui_shot", json!({"png": true, "annotate": true, "annotate_max": 20, "region": [1, 2, 300, 200], "monitor": 1, "quality": 50}))]);
    let result = &replies[0]["result"];
    assert_eq!(result["isError"], json!(false));
    assert!(result.get("structuredContent").is_none());
    let content = result["content"].as_array().unwrap();
    assert_eq!(content.len(), 2);
    assert_eq!(
        content[1],
        json!({"type": "image", "data": b64, "mimeType": "image/png"})
    );
    let meta = serde_json::from_str::<Value>(content[0]["text"].as_str().unwrap()).unwrap();
    assert_eq!(meta["shot_rect"], json!([0, 0, 2560, 1440]));
    assert_eq!(meta["shot_size"], json!([1280, 720]));
    assert_eq!(meta["shot_orig_size"], json!([2560, 1440]));
    assert_eq!((meta["x"].clone(), meta["y"].clone()), (json!(0), json!(0)));
    assert_eq!(meta["frame_hash"], "0123456789abcdef");
    assert!(meta.get("image").is_none());
    let sent = e.srv.recv();
    assert_eq!(
        (
            sent[0]["format"].clone(),
            sent[0]["annotate"].clone(),
            sent[0]["annotate_max"].clone()
        ),
        (json!("png"), json!(true), json!(20))
    );
    assert_eq!(
        (
            sent[0]["region"].clone(),
            sent[0]["monitor"].clone(),
            sent[0]["quality"].clone(),
            sent[0]["max_width"].clone()
        ),
        (json!([1, 2, 300, 200]), json!(1), json!(50), json!(1280))
    );
}

#[test]
fn mutating_tool_payload_shapes() {
    let e = env(MockListener::new(TOKEN).start());
    let replies = e.with(&[], &[
        tool_call(1, "win_gui_click", json!({"x": 10, "y": 20, "right": true, "wait_ms": 500, "want_shot": true, "shot_max_width": 640, "expected_layout_hash": "abc"})),
        tool_call(2, "win_gui_click", json!({"uia_index": 3, "annotation_id": "id7", "middle": true})),
        tool_call(3, "win_gui_type", json!({"text": "hello", "uia_index": 2, "clear": true, "paste": true, "press_enter": true, "expect_process": "notepad.exe", "paste_delay_ms": 300})),
        tool_call(4, "win_gui_key", json!({"combo": "Ctrl+S"})),
        tool_call(5, "win_gui_drag", json!({"x1": 1, "y1": 2, "x2": 3, "y2": 4, "steps": 40, "step_ms": 10, "right": true})),
        tool_call(6, "win_gui_scroll", json!({"x": 5, "y": 6, "delta_x": 240})),
        tool_call(7, "win_gui_scroll", json!({"x": 5, "y": 6})),
        tool_call(8, "win_gui_focus", json!({"query": "notepad", "state": "maximize", "rect": [0, 0, 1280, 720], "process": "notepad.exe", "hwnd": 99})),
        tool_call(9, "win_gui_wait_for", json!({"window_title": "Notepad", "uia_text": "Save", "role": "Button", "frame_change": true, "from_frame_hash": "ab", "max_width": 800, "virtual_screen": true, "capture_active_window": true, "region": [0, 0, 10, 10], "timeout_ms": 3000, "poll_ms": 100})),
        tool_call(10, "win_gui_batch", json!({"steps": [{"action": "key", "combo": "Enter"}, {"action": "sleep", "ms": 10}], "expect_pid": 42, "expect_hwnd": 77})),
    ]);
    assert!(
        replies
            .iter()
            .all(|r| r["result"]["isError"] == json!(false)),
        "{replies:?}"
    );
    let sent = e.srv.recv();
    let actions: Vec<&str> = sent.iter().map(|m| m["action"].as_str().unwrap()).collect();
    assert_eq!(
        actions,
        [
            "click", "click", "type", "key", "drag", "scroll", "scroll", "focus", "wait_for",
            "batch"
        ]
    );
    let c = &sent[0];
    assert_eq!(
        (
            c["x"].clone(),
            c["y"].clone(),
            c["right"].clone(),
            c["double"].clone(),
            c["wait_ms"].clone()
        ),
        (json!(10), json!(20), json!(true), json!(false), json!(500))
    );
    assert_eq!(
        (
            c["want_shot"].clone(),
            c["format"].clone(),
            c["quality"].clone(),
            c["max_width"].clone()
        ),
        (json!(true), json!("jpeg"), json!(82), json!(640))
    );
    assert_eq!(c["expected_layout_hash"], "abc");
    assert!(c.get("uia_index").is_none());
    let c = &sent[1];
    assert_eq!(
        (
            c["uia_index"].clone(),
            c["annotation_id"].clone(),
            c["middle"].clone(),
            c["wait_ms"].clone()
        ),
        (json!(3), json!("id7"), json!(true), json!(350))
    );
    assert!(c.get("x").is_none());
    let c = &sent[2];
    assert_eq!(
        (
            c["uia_index"].clone(),
            c["clear"].clone(),
            c["paste"].clone(),
            c["press_enter"].clone(),
            c["expect_process"].clone(),
            c["paste_delay_ms"].clone()
        ),
        (
            json!(2),
            json!(true),
            json!(true),
            json!(true),
            json!("notepad.exe"),
            json!(300)
        )
    );
    let c = &sent[4];
    assert_eq!(
        (
            c["steps"].clone(),
            c["step_ms"].clone(),
            c["right"].clone(),
            c["wait_ms"].clone()
        ),
        (json!(40), json!(10), json!(true), json!(250))
    );
    assert_eq!(
        (sent[5]["delta"].clone(), sent[5]["delta_x"].clone()),
        (json!(0), json!(240))
    );
    assert_eq!(
        (sent[6]["delta"].clone(), sent[6]["wait_ms"].clone()),
        (json!(-600), json!(300))
    );
    assert!(sent[6].get("delta_x").is_none());
    let c = &sent[7];
    assert_eq!(
        (
            c["query"].clone(),
            c["state"].clone(),
            c["rect"].clone(),
            c["process"].clone(),
            c["hwnd"].clone()
        ),
        (
            json!("notepad"),
            json!("maximize"),
            json!([0, 0, 1280, 720]),
            json!("notepad.exe"),
            json!(99)
        )
    );
    let c = &sent[8];
    assert_eq!(
        (
            c["window_title"].clone(),
            c["uia_text"].clone(),
            c["role"].clone(),
            c["frame_change"].clone(),
            c["from_frame_hash"].clone(),
            c["max_width"].clone(),
            c["virtual_screen"].clone(),
            c["capture_active_window"].clone(),
            c["region"].clone(),
            c["timeout_ms"].clone(),
            c["poll_ms"].clone()
        ),
        (
            json!("Notepad"),
            json!("Save"),
            json!("Button"),
            json!(true),
            json!("ab"),
            json!(800),
            json!(true),
            json!(true),
            json!([0, 0, 10, 10]),
            json!(3000),
            json!(100)
        )
    );
    let c = &sent[9];
    assert_eq!(
        (
            c["steps"].as_array().unwrap().len(),
            c["expect_pid"].clone(),
            c["expect_hwnd"].clone()
        ),
        (2, json!(42), json!(77))
    );
}

#[test]
fn invalid_arguments_table() {
    let e = env(MockListener::new(TOKEN).start());
    let cases: Vec<(&str, Value)> = vec![
        ("win_gui_click", json!({"y": 1})),
        ("win_gui_click", json!({"x": "5", "y": 1})),
        ("win_gui_click", json!({"x": 1.5, "y": 1})),
        ("win_gui_click", json!({"x": 1, "y": 1, "uia_index": -1})),
        ("win_gui_click", json!({"x": 1, "y": 1, "right": "yes"})),
        ("win_gui_click", json!({"x": 1, "y": 1, "expect_pid": -1})),
        ("win_gui_type", json!({})),
        ("win_gui_type", json!({"text": 5})),
        ("win_gui_focus", json!({})),
        ("win_gui_focus", json!({"query": null})),
        ("win_gui_focus", json!({"query": "x", "state": "explode"})),
        (
            "win_gui_focus",
            json!({"query": "x", "rect": [0, 0, 0, 10]}),
        ),
        ("win_gui_focus", json!({"query": "x", "rect": [0, 0, 10]})),
        ("win_gui_focus", json!({"hwnd": -5})),
        ("win_gui_wait_for", json!({})),
        (
            "win_gui_wait_for",
            json!({"frame_change": true, "region": [1, 2, 3, "4"]}),
        ),
        ("win_gui_shot", json!({"exclude_title": "x"})),
        ("win_gui_shot", json!({"region": [1, 2, 3, -4]})),
        ("win_gui_clipboard", json!({"text": "x"})),
        ("win_gui_clipboard", json!({"mode": "wipe"})),
        ("win_gui_clipboard", json!({"mode": "set"})),
        ("win_gui_clipboard", json!({"mode": 1})),
        ("win_gui_drag", json!({"x1": 1})),
        (
            "win_gui_drag",
            json!({"x1": 1, "y1": 1, "x2": 1, "y2": "a"}),
        ),
        ("win_gui_scroll", json!({"x": 1})),
        ("win_gui_batch", json!({"steps": {"a": 1}})),
        ("win_gui_batch", json!({"steps": []})),
        (
            "win_gui_batch",
            json!({"steps": vec![json!({"action": "key"}); 101]}),
        ),
        ("win_gui_batch", json!({"steps": ["x"]})),
        ("win_gui_batch", json!({"steps": [{}]})),
        // (a step with only an action is valid at this layer — the listener validates step params)
        ("win_gui_batch", json!({"steps": [{"action": "launch"}]})),
        (
            "win_gui_click_uia",
            json!({"query": "x", "expect_hwnd": -1}),
        ),
    ];
    let lines: Vec<Value> = cases
        .iter()
        .enumerate()
        .map(|(i, (name, args))| tool_call(i as u64 + 100, name, args.clone()))
        .collect();
    let replies = e.with(&[], &lines);
    assert_eq!(replies.len(), cases.len());
    assert_eq!(
        e.srv.accepts(),
        0,
        "invalid arguments never reach the listener"
    );
    for (r, (name, args)) in replies.iter().zip(&cases) {
        let result = &r["result"];
        assert_eq!(result["isError"], json!(true), "{name} {args}");
        let payload = text_of(r);
        assert_eq!(
            payload["error_code"], "invalid_argument",
            "{name} {args}: {payload}"
        );
        assert!(
            payload["error"]
                .as_str()
                .unwrap()
                .starts_with("Invalid arguments: "),
            "{name} {args}"
        );
        assert_eq!(payload["retryable"], json!(false));
        assert_eq!(
            payload["hint"],
            "Check parameter types, ranges, and required fields in the tool inputSchema."
        );
    }
    // A few exact messages, so the wording does not drift from the Python adapter either.
    let pick = |i: u64| {
        text_of(&replies[(i - 100) as usize])["error"]
            .as_str()
            .unwrap()
            .to_string()
    };
    assert_eq!(pick(100), "Invalid arguments: 'x'");
    assert_eq!(pick(101), "Invalid arguments: x must be an integer");
    assert_eq!(pick(102), "Invalid arguments: x must be an integer");
    assert_eq!(pick(103), "Invalid arguments: uia_index must be >= 0");
    assert_eq!(pick(104), "Invalid arguments: right must be a boolean");
    assert_eq!(
        pick(105),
        "Invalid arguments: expect_pid and expect_hwnd must be >= 0"
    );
    assert_eq!(pick(106), "Invalid arguments: text must be a string");
    assert_eq!(
        pick(108),
        "Invalid arguments: focus requires at least one of query, process, title_regex, or hwnd"
    );
    assert_eq!(pick(109), "Invalid arguments: query must be a string");
    assert_eq!(
        pick(110),
        "Invalid arguments: Invalid focus state: 'explode'"
    );
    assert_eq!(
        pick(111),
        "Invalid arguments: rect width and height must be positive"
    );
    assert_eq!(
        pick(112),
        "Invalid arguments: rect must be an array of 4 integers [x, y, width, height]"
    );
    assert_eq!(pick(113), "Invalid arguments: hwnd must be >= 0");
    assert_eq!(
        pick(114),
        "Invalid arguments: wait_for requires at least one of window_title, active_window, process, title_regex, hwnd, uia_text, or frame_change=true"
    );
    assert_eq!(
        pick(115),
        "Invalid arguments: region must contain 4 integers"
    );
    assert_eq!(
        pick(116),
        "Invalid arguments: exclude_title requires window, process, title_regex, or hwnd"
    );
    assert_eq!(
        pick(117),
        "Invalid arguments: region width and height must be positive"
    );
    assert_eq!(pick(118), "Invalid arguments: mode must be a string");
    assert_eq!(pick(119), "Invalid arguments: Invalid clipboard mode: wipe");
    assert_eq!(pick(120), "Invalid arguments: text must be a string");
    assert_eq!(pick(121), "Invalid arguments: mode must be a string");
    assert_eq!(pick(122), "Invalid arguments: 'y1'");
    assert_eq!(pick(123), "Invalid arguments: y2 must be an integer");
    assert_eq!(pick(124), "Invalid arguments: 'y'");
    assert_eq!(pick(125), "Invalid arguments: steps must be a list");
    assert_eq!(
        pick(126),
        "Invalid arguments: steps must contain between 1 and 100 items"
    );
    assert_eq!(
        pick(127),
        "Invalid arguments: steps must contain between 1 and 100 items"
    );
    assert_eq!(
        pick(128),
        "Invalid arguments: batch step 0 must be an object"
    );
    assert_eq!(
        pick(129),
        "Invalid arguments: batch step 0 requires a string action"
    );
    assert_eq!(
        pick(130),
        "Invalid arguments: Unknown batch step action at index 0: 'launch'"
    );
    assert_eq!(
        pick(131),
        "Invalid arguments: expect_pid and expect_hwnd must be >= 0"
    );

    // An empty click_uia query is refused by the CLI helper, with its own wording.
    let replies = e.with(
        &[],
        &[tool_call(1, "win_gui_click_uia", json!({"query": "  "}))],
    );
    let payload = text_of(&replies[0]);
    assert_eq!(
        (payload["error_code"].clone(), payload["error"].clone()),
        (
            json!("invalid_argument"),
            json!("click_uia query must not be empty")
        )
    );
    assert_eq!(payload["retryable"], json!(false));
    assert_eq!(
        e.srv.accepts(),
        0,
        "nothing reached the listener in this test"
    );
}

#[test]
fn batch_policy_nested_shutdown_and_disabled_steps() {
    let e = env(MockListener::new(TOKEN).start());
    let replies = e.with(
        &[],
        &[
            tool_call(
                1,
                "win_gui_batch",
                json!({"steps": [{"action": "batch", "steps": []}]}),
            ),
            tool_call(
                2,
                "win_gui_batch",
                json!({"steps": [{"action": " SHUTDOWN "}]}),
            ),
            tool_call(
                3,
                "win_gui_batch",
                json!({"steps": [{"action": "sleep", "ms": 10}, {"action": "Ping"}]}),
            ),
        ],
    );
    let pick = |i: u64| text_of(&replies[(i - 1) as usize]);
    assert_eq!(pick(1)["error_code"], "nested_batch");
    assert_eq!(
        pick(1)["hint"],
        "Nested batch steps are forbidden; flatten actions into one top-level steps array."
    );
    assert_eq!(pick(2)["error_code"], "tool_disabled");
    assert!(pick(2)["error"].as_str().unwrap().contains("shutdown"));
    assert_eq!(replies[2]["result"]["isError"], json!(false));
    assert_eq!(
        e.srv.recv()[0]["steps"],
        json!([{"action": "sleep", "ms": 10}, {"action": "Ping"}]),
        "steps are forwarded verbatim"
    );

    // --read-only: every mutating tool is refused at the tool level, before any step is looked at.
    let replies = e.with(
        &["--read-only"],
        &[
            tool_call(1, "win_gui_click", json!({"x": 1, "y": 2})),
            tool_call(2, "win_gui_type", json!({"text": "x", "uia_index": 1})),
            tool_call(
                3,
                "win_gui_batch",
                json!({"steps": [{"action": "click", "x": 1, "y": 2}]}),
            ),
            tool_call(4, "win_gui_ping", json!({})),
        ],
    );
    let codes: Vec<Value> = replies
        .iter()
        .map(|r| text_of(r)["error_code"].clone())
        .collect();
    assert_eq!(
        codes,
        [
            json!("tool_disabled"),
            json!("tool_disabled"),
            json!("tool_disabled"),
            json!(Value::Null)
        ]
    );
    assert!(
        text_of(&replies[1])["error"]
            .as_str()
            .unwrap()
            .contains("Tool disabled by server policy: win_gui_type"),
        "the tool itself is checked first"
    );
    assert!(
        text_of(&replies[2])["error"]
            .as_str()
            .unwrap()
            .contains("Tool disabled by server policy: win_gui_batch")
    );
    assert_eq!(e.srv.recv().len(), 2, "only the pings reached the listener");

    // --disable-tools win_gui_type: batch itself is enabled, its `type` step is refused at the step level.
    let replies = e.with(
        &["--disable-tools", "win_gui_type"],
        &[
            tool_call(
                1,
                "win_gui_batch",
                json!({"steps": [{"action": "type", "text": "x"}]}),
            ),
            tool_call(
                2,
                "win_gui_batch",
                json!({"steps": [{"action": "sleep", "ms": 5}]}),
            ),
        ],
    );
    assert_eq!(text_of(&replies[0])["error_code"], "tool_disabled");
    assert!(text_of(&replies[0])["error"].as_str().unwrap().contains(
        "Batch step action 'type' blocked because tool 'win_gui_type' is disabled by server policy"
    ));
    assert_eq!(
        replies[1]["result"]["isError"],
        json!(false),
        "sleep needs no tool"
    );

    // --disable-tools win_gui_click blocks type-with-uia_index even when type itself is enabled.
    let replies = e.with(
        &["--disable-tools", "win_gui_click"],
        &[
            tool_call(1, "win_gui_type", json!({"text": "x", "uia_index": 1})),
            tool_call(
                2,
                "win_gui_batch",
                json!({"steps": [{"action": "type", "text": "x", "uia_index": 1}]}),
            ),
            tool_call(
                3,
                "win_gui_batch",
                json!({"steps": [{"action": "type", "text": "x", "uia_index": 0}]}),
            ),
        ],
    );
    assert_eq!(text_of(&replies[0])["error_code"], "tool_disabled");
    assert!(
        text_of(&replies[0])["error"]
            .as_str()
            .unwrap()
            .contains("win_gui_type with uia_index blocked because win_gui_click is disabled")
    );
    assert_eq!(text_of(&replies[1])["error_code"], "tool_disabled");
    assert!(
        text_of(&replies[1])["error"]
            .as_str()
            .unwrap()
            .contains("Batch step 'type' with uia_index blocked because win_gui_click is disabled")
    );
    assert_eq!(
        replies[2]["result"]["isError"],
        json!(false),
        "type without a click is still allowed"
    );
    assert_eq!(e.srv.recv().last().unwrap()["action"], "batch");
    let replies = e.with(
        &["--disable-tools", "win_gui_click"],
        &[tool_call(1, "win_gui_type", json!({"text": "x"}))],
    );
    assert_eq!(replies[0]["result"]["isError"], json!(false));
}

#[test]
fn require_active_console_flag_and_guard_args_are_forwarded() {
    let e = env(MockListener::new(TOKEN).start());
    e.with(
        &["--require-active-console"],
        &[
            tool_call(1, "win_gui_click", json!({"x": 1, "y": 2})),
            tool_call(
                2,
                "win_gui_key",
                json!({"combo": "Enter", "require_active_console": false}),
            ),
            tool_call(3, "win_gui_clipboard", json!({"mode": "get"})),
            tool_call(4, "win_gui_status", json!({})),
        ],
    );
    let sent = e.srv.recv();
    assert_eq!(
        sent[0]["require_active_console"],
        json!(true),
        "forced by the server flag"
    );
    assert_eq!(
        sent[1]["require_active_console"],
        json!(true),
        "a per-call false cannot undo the flag"
    );
    assert_eq!(sent[2]["require_active_console"], json!(true));
    assert!(
        sent[3].get("require_active_console").is_none(),
        "read-only tools carry no guard"
    );
    let replies = e.with(&[], &[
        tool_call(1, "win_gui_click", json!({"x": 1, "y": 2, "expected_layout_hash": " h1 ", "require_active_console": true})),
        tool_call(2, "win_gui_click", json!({"x": 1, "y": 2, "require_active_console": false})),
    ]);
    assert!(
        replies
            .iter()
            .all(|r| r["result"]["isError"] == json!(false))
    );
    let all = e.srv.recv();
    let sent = &all[all.len() - 2..];
    assert_eq!(sent[0]["expected_layout_hash"], "h1");
    assert_eq!(sent[0]["require_active_console"], json!(true));
    assert!(
        sent[1].get("expected_layout_hash").is_none()
            && sent[1].get("require_active_console").is_none()
    );
    let _replies = run_mcp(
        &e.args,
        &[("WIN_SSH_GUI_REQUIRE_ACTIVE_CONSOLE", "on")],
        &[tool_call(1, "win_gui_click", json!({"x": 1, "y": 2}))],
        e.home.path(),
    );
    assert_eq!(
        e.srv.recv().last().unwrap()["require_active_console"],
        json!(true),
        "and through the environment"
    );
}

#[test]
fn listener_errors_get_hints_and_retryable_flags() {
    let e = env(MockListener::new(TOKEN)
        .handler(|req| match req["action"].as_str().unwrap() {
            "status" => json!({"ok": false, "error_code": "stale_layout"}),
            "ping" => json!({"ok": false, "locked": true, "error": "Desktop is locked"}),
            "uia" => json!({"ok": false, "error": "something odd"}),
            _ => json!({"ok": false, "error_code": "user_interrupted", "hint": "custom hint"}),
        })
        .start());
    let replies = e.with(
        &[],
        &[
            tool_call(1, "win_gui_status", json!({})),
            tool_call(2, "win_gui_ping", json!({})),
            tool_call(3, "win_gui_uia", json!({})),
            tool_call(4, "win_gui_click", json!({"x": 1, "y": 2})),
        ],
    );
    let pick = |i: u64| text_of(&replies[(i - 1) as usize]);
    assert!(
        replies
            .iter()
            .all(|r| r["result"]["isError"] == json!(true))
    );
    assert!(
        replies
            .iter()
            .all(|r| r["result"].get("structuredContent").is_none())
    );
    assert_eq!(
        (
            pick(1)["hint"]
                .as_str()
                .unwrap()
                .contains("refresh layout_hash"),
            pick(1)["retryable"].clone()
        ),
        (true, json!(true))
    );
    assert_eq!(
        pick(2)["error_code"],
        "locked",
        "locked=true without a code gets the locked code and hint"
    );
    assert_eq!(pick(2)["retryable"], json!(false));
    assert_eq!(
        pick(3)["error_code"],
        "internal_error",
        "no code → internal_error, and its own hint"
    );
    assert_eq!(
        pick(3)["hint"],
        "Unexpected server error; inspect error details and call win_gui_ping to check listener health."
    );
    assert_eq!(
        pick(4)["hint"],
        "custom hint",
        "a listener-provided hint is kept"
    );
    assert_eq!(pick(4)["retryable"], json!(false));
}

#[test]
fn click_uia_tool_uses_the_cli_fallback_and_returns_content_without_structured_output() {
    let e = env(MockListener::new(TOKEN)
        .handler(|req| match req["action"].as_str().unwrap() {
            "click_uia" => json!({"ok": false, "error": "Unknown action: click_uia"}),
            "uia" => json!({"ok": true, "elements": [{"role": "Button", "name": "OK", "id": "okBtn", "center": [7, 8]}]}),
            _ => json!({"ok": true, "action": req["action"]}),
        })
        .start());
    let replies = e.with(&[], &[tool_call(1, "win_gui_click_uia", json!({"query": "ok", "role": "Button", "want_shot": true, "shot_png": true, "shot_max_width": 500}))]);
    let result = &replies[0]["result"];
    assert_eq!(result["isError"], json!(false));
    assert!(
        result.get("structuredContent").is_none(),
        "click_uia can carry a shot → no outputSchema"
    );
    let payload = text_of(&replies[0]);
    assert_eq!(payload["action"], "click_uia");
    assert_eq!(payload["matched"]["id"], "okBtn");
    let sent = e.srv.recv();
    assert_eq!(
        sent.iter()
            .map(|m| m["action"].as_str().unwrap())
            .collect::<Vec<_>>(),
        ["click_uia", "uia", "click"]
    );
    assert_eq!(
        (
            sent[0]["max_width"].clone(),
            sent[0]["want_shot"].clone(),
            sent[0]["format"].clone()
        ),
        (json!(500), json!(true), json!("png"))
    );
    assert_eq!(
        (
            sent[2]["x"].clone(),
            sent[2]["y"].clone(),
            sent[2]["want_shot"].clone(),
            sent[2]["format"].clone()
        ),
        (json!(7), json!(8), json!(true), json!("png"))
    );
    assert!(
        sent[2].get("max_width").is_none(),
        "the fallback click is the CLI's click payload"
    );
}

#[test]
fn auto_init_runs_once_per_endpoint_and_only_on_listener_absent_answers() {
    // Linux cannot run `init --local`, so the attempt fails and the original answer is returned —
    // but exactly one attempt per (port, dir, token_file), and only for the "absent" answers.
    let dir = TempDir::new().unwrap();
    let tok = common::token_file(dir.path(), TOKEN);
    let sock = std::net::TcpListener::bind(("127.0.0.1", 0)).unwrap();
    let port = sock.local_addr().unwrap().port();
    drop(sock);
    let mut cfg = win_ssh_gui::config::load_config(&win_ssh_gui::config::Overrides {
        config: "/nonexistent/config.json".into(),
        local: Some(true),
        auto_init: Some(true),
        allow_v1_fallback: Some(false),
        gui_port: Some(port as i64),
        token_file: tok.to_string_lossy().into_owned(),
        local_dir: dir.path().to_string_lossy().into_owned(),
        ..Default::default()
    })
    .unwrap();
    let mut client = win_ssh_gui::client::Client::new();
    let mut calls = 0;
    let mut seen_auto_init = Vec::new();
    let resp = win_ssh_gui::mcp::call_with_auto_init(&cfg, &mut client, |c, cl| {
        calls += 1;
        seen_auto_init.push(c.auto_init);
        win_ssh_gui::commands::send_request(c, cl, &json!({"action": "ping"}), false, 5.0)
    });
    assert!(
        resp["error"]
            .as_str()
            .unwrap()
            .starts_with("Local listener not reachable"),
        "{resp}"
    );
    assert_eq!(
        (calls, seen_auto_init.clone()),
        (1, vec![false]),
        "auto_init is off inside the attempt"
    );
    assert!(!client.is_open());

    // not_initialized also triggers; a real error (locked) does not.
    cfg.token_file = dir
        .path()
        .join("missing.token")
        .to_string_lossy()
        .into_owned();
    let resp = win_ssh_gui::mcp::call_with_auto_init(&cfg, &mut client, |c, cl| {
        calls += 1;
        win_ssh_gui::commands::send_request(c, cl, &json!({"action": "ping"}), false, 5.0)
    });
    assert_eq!(resp["error_code"], "not_initialized");
    assert_eq!(calls, 2);
    let resp = win_ssh_gui::mcp::call_with_auto_init(&cfg, &mut client, |_, _| {
        calls += 1;
        json!({"ok": false, "error_code": "locked"})
    });
    assert_eq!(resp["error_code"], "locked");
    assert_eq!(calls, 3);
}

#[test]
fn mcp_binary_version_flag() {
    let out = std::process::Command::new(env!("CARGO_BIN_EXE_win-ssh-gui-mcp"))
        .arg("--version")
        .env_clear()
        .env("HOME", "/tmp")
        .output()
        .unwrap();
    assert_eq!(
        String::from_utf8_lossy(&out.stdout).trim(),
        "win-ssh-gui-mcp 3.0.0"
    );
}
