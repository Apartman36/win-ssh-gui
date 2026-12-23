//! Port of `tests/test_cli.py` to the Rust CLI. Oracles: the Python v3.0.0 behaviour encoded in
//! its own tests, golden files generated from the Python implementation (`tests/golden/`), and
//! HMAC vectors computed by Python's `hmac`/`hashlib`. Timing-sensitive tests use generous
//! margins (a 400 ms handler against a 150 ms timeout) and are named as such.

mod common;

use std::path::Path;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde_json::{Value, json};
use tempfile::TempDir;
use win_ssh_gui::client::{self, Client, ClientError};
use win_ssh_gui::commands::{self, estimate_batch_timeout};
use win_ssh_gui::config::{Overrides, load_config, parse_rect_arg};

use common::{MockListener, TOKEN, hmac_hex, local_args, run_cli, run_cli_json, token_file};

fn golden(name: &str) -> Value {
    let text = std::fs::read_to_string(format!(
        "{}/tests/golden/{name}",
        env!("CARGO_MANIFEST_DIR")
    ))
    .expect("golden file");
    serde_json::from_str(&text).unwrap()
}

fn cfg_for(port: u16, token_path: &Path) -> win_ssh_gui::config::Config {
    load_config(&Overrides {
        config: "/nonexistent/config.json".into(),
        local: Some(true),
        auto_init: Some(false),
        allow_v1_fallback: Some(false),
        gui_port: Some(port as i64),
        token_file: token_path.to_string_lossy().into_owned(),
        ..Default::default()
    })
    .expect("config")
}

fn is_hex32(s: &str) -> bool {
    s.len() == 32
        && s.chars()
            .all(|c| c.is_ascii_hexdigit() && !c.is_ascii_uppercase())
}

// --- external oracles --------------------------------------------------------------------

#[test]
fn hmac_sha256_matches_python_hmac_vectors() {
    for v in golden("hmac_vectors.json").as_array().unwrap() {
        let (key, msg, expected) = (
            v["key"].as_str().unwrap(),
            v["msg"].as_str().unwrap(),
            v["hex"].as_str().unwrap(),
        );
        assert_eq!(
            client::hmac_hex(key, msg),
            expected,
            "key={key:?} msg={msg:?}"
        );
    }
    assert!(client::compare_digest("abc", "abc"));
    assert!(!client::compare_digest("abc", "abd"));
    assert!(!client::compare_digest("abc", "ab"));
    let n = client::random_hex32();
    assert!(is_hex32(&n) && n != client::random_hex32());
}

#[test]
fn parse_rect_arg_matches_python_golden() {
    let g = golden("parse_rect.json");
    for (raw, expected) in g.as_object().unwrap() {
        let got = match parse_rect_arg(raw, "region") {
            Ok(v) => json!({"ok": v}),
            Err(e) => json!({"err": e}),
        };
        assert_eq!(got, *expected, "raw={raw:?}");
    }
}

#[test]
fn timeouts_match_python_golden() {
    // Inputs as in the Python generator (tests/golden is its output for these exact lists).
    let cases: Vec<(&str, Value)> = vec![
        ("empty", json!([])),
        ("sleep_default", json!([{"action":"sleep"}])),
        ("sleep_big", json!([{"action":"sleep","ms":99999}])),
        (
            "wait_for_big",
            json!([{"action":"wait_for","timeout_ms":99999}]),
        ),
        (
            "wait_for_budget",
            json!([{"action":"wait_for","timeout_ms":15000},{"action":"wait_for","timeout_ms":15000},{"action":"wait_for","timeout_ms":15000},{"action":"wait_for","timeout_ms":15000},{"action":"wait_for","timeout_ms":15000},{"action":"wait_for","timeout_ms":15000}]),
        ),
        ("uia", json!([{"action":"uia","timeout_ms":99999}])),
        (
            "click_uia",
            json!([{"action":"click_uia","timeout_ms":100,"wait_ms":99999}]),
        ),
        (
            "drag",
            json!([{"action":"drag","steps":500,"step_ms":999,"wait_ms":100}]),
        ),
        (
            "type_plain",
            json!([{"action":"type","text":"hello world"}]),
        ),
        (
            "type_paste",
            json!([{"action":"type","text":"x","paste":true,"paste_delay_ms":9999}]),
        ),
        (
            "type_paste_min",
            json!([{"action":"type","text":"x","paste":true,"paste_delay_ms":1}]),
        ),
        ("click_default", json!([{"action":"click"}])),
        ("garbage", json!(["notadict", 42, {"action":"click"}])),
        (
            "mixed",
            json!([{"action":"click"},{"action":"type","text":"abc","paste":true},{"action":"wait_for","timeout_ms":3000},{"action":"sleep","ms":100}]),
        ),
    ];
    let g = golden("timeouts.json");
    assert_eq!(
        cases.len(),
        g["batch"].as_object().unwrap().len(),
        "every golden case is exercised"
    );
    for (name, steps) in cases {
        let steps = steps.as_array().cloned().unwrap();
        assert_eq!(
            json!(estimate_batch_timeout(&steps)),
            g["batch"][name],
            "batch {name}"
        );
    }
    let action_cases: &[(&str, i64, i64)] = &[
        ("0_0", 0, 0),
        ("350_0", 350, 0),
        ("99999_0", 99999, 0),
        ("0_5000", 0, 5000),
        ("15000_0", 15000, 0),
        ("15000_1", 15000, 1),
        ("neg_wait", -5, 0),
        ("neg_extra", 100, -500),
    ];
    assert_eq!(action_cases.len(), g["action"].as_object().unwrap().len());
    for (name, w, e) in action_cases {
        assert_eq!(
            json!(commands::calc_action_timeout(*w, *e)),
            g["action"][name],
            "action {name}"
        );
    }
}

#[test]
fn validate_config_matches_python_golden() {
    let g = golden("validate_config.json");
    let base = Overrides {
        config: "/nonexistent/config.json".into(),
        host: "user@127.0.0.1".into(),
        ssh_port: "22".into(),
        gui_port: Some(18799),
        task_name: "WinSshGui".into(),
        remote_dir: ".ssh".into(),
        exe_name: "win-ssh-gui.exe".into(),
        token_name: "win-ssh-gui.token".into(),
        local_dir: "/tmp/wsg".into(),
        auto_init: Some(false),
        allow_v1_fallback: Some(false),
        ..Default::default()
    };
    type Case = (&'static str, fn(&mut Overrides));
    let cases: &[Case] = &[
        ("ok_local", |_o| {}),
        ("port0", |o| o.gui_port = Some(0)),
        ("port70000", |o| o.gui_port = Some(70000)),
        ("task_dotdot", |o| o.task_name = "a..b".into()),
        ("task_slash", |o| o.task_name = "a/b".into()),
        ("localdir_dotdot", |o| o.local_dir = "/tmp/../etc".into()),
        ("localdir_quote", |o| o.local_dir = "/tmp/x\"y".into()),
        ("tokenfile_nl", |o| o.token_file = "/tmp/a\nb".into()),
        ("ssh_ok", |o| o.local = Some(false)),
        ("ssh_host_dash", |o| {
            o.local = Some(false);
            o.host = "-oProxyCommand=x".into();
        }),
        ("ssh_port_range", |o| {
            o.local = Some(false);
            o.ssh_port = "70000".into();
        }),
        ("remote_dotdot", |o| {
            o.local = Some(false);
            o.remote_dir = "../x".into();
        }),
        ("remote_abs", |o| {
            o.local = Some(false);
            o.remote_dir = "/x".into();
        }),
        ("remote_space", |o| {
            o.local = Some(false);
            o.remote_dir = "a b".into();
        }),
    ];
    let mut seen = 0;
    for (name, mutate) in cases {
        let mut o = base.clone();
        o.local = Some(true);
        mutate(&mut o);
        let got = match load_config(&o) {
            Ok(_) => json!({"ok": true}),
            Err(e) => json!({"err": e}),
        };
        assert_eq!(got, g[name], "case {name}");
        seen += 1;
    }
    assert_eq!(seen, g.as_object().unwrap().len());
}

// --- transport: keep-alive, mutual HMAC, no token on the wire ----------------------------

#[test]
fn persistent_keep_alive_tcp_and_mutual_hmac_auth() {
    let dir = TempDir::new().unwrap();
    let tok = token_file(dir.path(), TOKEN);
    let srv = MockListener::new(TOKEN).start();
    let cfg = cfg_for(srv.port, &tok);
    let mut client = Client::new();
    let r1 = commands::send_request(&cfg, &mut client, &json!({"action": "ping"}), true, 20.0);
    let r2 = commands::send_request(&cfg, &mut client, &json!({"action": "status"}), true, 20.0);
    let r3 = commands::send_request(&cfg, &mut client, &json!({"action": "ping"}), true, 20.0);
    // Both halves in one assertion: three OK answers AND exactly one accepted connection.
    assert!(
        r1["ok"].as_bool().unwrap() && r2["ok"].as_bool().unwrap() && r3["ok"].as_bool().unwrap(),
        "{r1} {r2} {r3}"
    );
    assert_eq!(
        srv.accepts(),
        1,
        "three requests must reuse one TCP connection"
    );
    let actions: Vec<String> = srv
        .recv()
        .into_iter()
        .map(|m| m["action"].as_str().unwrap().to_string())
        .collect();
    assert_eq!(actions, ["ping", "status", "ping"]);
    for m in srv.recv() {
        assert!(
            m.get("token").is_none(),
            "raw token must never be sent under v2: {m}"
        );
        assert!(m.get("keep_alive") == Some(&json!(true)));
        assert!(
            is_hex32(m["req_id"].as_str().unwrap()),
            "req_id is uuid4 hex: {}",
            m["req_id"]
        );
    }
    assert!(
        !srv.wire_contains_secret(),
        "token bytes leaked: {}",
        srv.raw_wire()
    );
    let auth_msgs: Vec<String> = srv
        .raw()
        .into_iter()
        .map(|m| m["action"].as_str().unwrap().to_string())
        .collect();
    assert_eq!(
        auth_msgs,
        ["auth_challenge", "auth", "ping", "status", "ping"]
    );
}

impl MockListener {
    fn wire_contains_secret(&self) -> bool {
        self.raw_wire().contains(TOKEN)
    }
}

#[test]
fn rogue_listener_rejected_without_leaking_token() {
    let dir = TempDir::new().unwrap();
    let tok = token_file(dir.path(), TOKEN);
    let srv = MockListener::new(TOKEN).rogue_proof().start();
    let cfg = cfg_for(srv.port, &tok);
    let mut client = Client::new();
    let resp = commands::send_request(&cfg, &mut client, &json!({"action": "ping"}), true, 20.0);
    assert_eq!(resp["ok"], json!(false));
    assert_eq!(resp["error_code"], "untrusted_listener");
    assert!(
        resp["error"]
            .as_str()
            .unwrap()
            .contains("mutual authentication")
    );
    assert!(
        !client.is_open(),
        "connection must be closed after a failed challenge"
    );
    assert_eq!(
        srv.recv().len(),
        0,
        "no request may follow a failed challenge"
    );
    assert!(!srv.wire_contains_secret());
    // The challenge itself was answered (so the rogue really was talked to), with a client nonce.
    assert_eq!(srv.raw().len(), 1);
    assert!(is_hex32(srv.raw()[0]["nonce"].as_str().unwrap()));
}

#[test]
fn wrong_token_is_untrusted_listener_not_unauthorized() {
    let dir = TempDir::new().unwrap();
    let tok = token_file(dir.path(), "b".repeat(48).as_str());
    let srv = MockListener::new(TOKEN).start();
    let cfg = cfg_for(srv.port, &tok);
    let mut client = Client::new();
    let resp = commands::send_request(&cfg, &mut client, &json!({"action": "ping"}), true, 20.0);
    assert_eq!(resp["error_code"], "untrusted_listener");
    assert!(!srv.wire_contains_secret());
}

#[test]
fn legacy_v1_blocked_by_default_allowed_by_flag_and_env() {
    let dir = TempDir::new().unwrap();
    let tok = token_file(dir.path(), TOKEN);
    let home = TempDir::new().unwrap();
    let srv = MockListener::new(TOKEN).legacy_v1().start();
    let args = local_args(srv.port, &tok);

    // Default: refused, and nothing but the challenge was sent.
    let (rc, out) = run_cli_json(&[&args[..], &["ping".into()]].concat(), home.path());
    assert_eq!(rc, 1);
    assert_eq!(out["error_code"], "untrusted_listener");
    assert!(
        out["error"]
            .as_str()
            .unwrap()
            .contains("--allow-v1-fallback")
    );
    assert!(!srv.wire_contains_secret());

    // Opt-in via flag: one-shot v1 with the plaintext token (that is what opt-in means).
    let (rc, out) = run_cli_json(
        &[&args[..], &["ping".into(), "--allow-v1-fallback".into()]].concat(),
        home.path(),
    );
    assert_eq!(
        (rc, out["ok"].clone(), out["action"].clone()),
        (0, json!(true), json!("ping")),
        "{out}"
    );
    let v1: Vec<Value> = srv
        .raw()
        .into_iter()
        .filter(|m| m.get("token").is_some())
        .collect();
    assert_eq!(v1.len(), 1, "exactly one v1 request carries the token");
    assert_eq!(v1[0]["token"], json!(TOKEN));
    assert!(v1[0].get("keep_alive").is_none(), "v1 is one-shot");

    // Opt-in via environment.
    let r = run_cli(
        &[&args[..], &["ping".into()]].concat(),
        &[("WIN_SSH_GUI_ALLOW_V1_FALLBACK", "1")],
        None,
        home.path(),
    );
    assert_eq!(r.code, 0, "{}", r.stderr);
    assert!(
        serde_json::from_str::<Value>(&r.stdout).unwrap()["ok"]
            .as_bool()
            .unwrap()
    );

    // A legacy listener that rejects the token answers Unauthorized → one retry with the same token, then Unauthorized.
    let r = run_cli(
        &[&args[..], &["ping".into()]].concat(),
        &[("WIN_SSH_GUI_LEGACY_AUTH", "yes")],
        None,
        home.path(),
    );
    assert_eq!(r.code, 0, "{}", r.stderr);
}

#[test]
fn req_id_is_uuid4_hex_and_dedup_replays_cached_answer() {
    let dir = TempDir::new().unwrap();
    let tok = token_file(dir.path(), TOKEN);
    let clicks = Arc::new(AtomicUsize::new(0));
    let c2 = clicks.clone();
    let srv = MockListener::new(TOKEN)
        .require_v2()
        .dedup()
        .handler(move |req| {
            let n = if req["action"] == "click" {
                c2.fetch_add(1, Ordering::SeqCst) + 1
            } else {
                0
            };
            json!({"ok": true, "action": req["action"], "clicks": n})
        })
        .start();
    let cfg = cfg_for(srv.port, &tok);
    let mut client = Client::new();
    let r_auto = commands::send_request(&cfg, &mut client, &json!({"action": "ping"}), true, 20.0);
    assert_eq!(r_auto["ok"], json!(true));
    assert!(
        is_hex32(r_auto["req_id"].as_str().unwrap()),
        "{}",
        r_auto["req_id"]
    );
    let fixed = "11223344556677889900aabbccddeeff";
    let click = json!({"action": "click", "x": 10, "y": 20, "req_id": fixed});
    let r1 = commands::send_request(&cfg, &mut client, &click, true, 20.0);
    let r2 = commands::send_request(&cfg, &mut client, &click, true, 20.0);
    assert_eq!(
        (
            r1["clicks"].clone(),
            r2["clicks"].clone(),
            r2["deduplicated"].clone()
        ),
        (json!(1), json!(1), json!(true))
    );
    assert_eq!(
        clicks.load(Ordering::SeqCst),
        1,
        "the listener must have executed the click once"
    );
    assert_eq!(srv.accepts(), 1);
}

#[test]
fn read_timeout_never_replays_a_mutating_request() {
    let dir = TempDir::new().unwrap();
    let tok = token_file(dir.path(), TOKEN);
    let seen = Arc::new(Mutex::new(Vec::<String>::new()));
    let s2 = seen.clone();
    let srv = MockListener::new(TOKEN)
        .handler(move |req| {
            s2.lock()
                .unwrap()
                .push(req["action"].as_str().unwrap().to_string());
            if req["action"] == "click" {
                std::thread::sleep(Duration::from_millis(400));
            }
            json!({"ok": true, "action": req["action"]})
        })
        .start();
    let cfg = cfg_for(srv.port, &tok);
    let mut client = Client::new();
    assert_eq!(
        commands::send_request(&cfg, &mut client, &json!({"action": "ping"}), true, 2.0)["ok"],
        json!(true)
    );
    // Warm connection → the next request is on a *reused* socket; a timeout still must not replay it.
    let t0 = Instant::now();
    let err = client
        .send(
            &cfg,
            &json!({"action": "click", "x": 10, "y": 20}),
            TOKEN,
            0.15,
        )
        .unwrap_err();
    assert!(matches!(err, ClientError::Timeout(_)), "{err:?}");
    assert!(
        t0.elapsed() < Duration::from_millis(390),
        "must give up at the timeout, not after the handler"
    );
    assert!(!client.is_open(), "socket closed after timeout");
    std::thread::sleep(Duration::from_millis(450));
    // Count first, assert second: a second `.lock()` inside a failing assert_eq! message would
    // deadlock against the guard the left-hand side still holds.
    let clicks_seen = seen
        .lock()
        .unwrap()
        .iter()
        .filter(|a| a.as_str() == "click")
        .count();
    assert_eq!(
        clicks_seen,
        1,
        "click replayed on timeout: {:?}",
        seen.lock().unwrap()
    );
    // Through send_request the same outcome is the read_timeout error code.
    let r = commands::send_request(
        &cfg,
        &mut client,
        &json!({"action": "click", "x": 5, "y": 5}),
        true,
        0.15,
    );
    assert_eq!(r["ok"], json!(false));
    assert_eq!(r["error_code"], "read_timeout");
    assert!(r["error"].as_str().unwrap().contains("0.15s"));
}

#[test]
fn persistent_client_reconnects_after_server_idle_close() {
    let dir = TempDir::new().unwrap();
    let tok = token_file(dir.path(), TOKEN);
    let srv = MockListener::new(TOKEN).max_reqs_per_conn(1).start();
    let cfg = cfg_for(srv.port, &tok);
    let mut client = Client::new();
    let r1 = commands::send_request(&cfg, &mut client, &json!({"action": "ping"}), true, 20.0);
    let r2 = commands::send_request(&cfg, &mut client, &json!({"action": "ping"}), true, 20.0);
    assert_eq!(
        (r1["ok"].clone(), r2["ok"].clone()),
        (json!(true), json!(true)),
        "r1={r1} r2={r2}"
    );
    assert_eq!(
        srv.accepts(),
        2,
        "server closed after one request; client must open a second connection"
    );
}

#[test]
fn persistent_client_switches_endpoints_cleanly() {
    let dir = TempDir::new().unwrap();
    let tok = token_file(dir.path(), TOKEN);
    let a = MockListener::new(TOKEN).start();
    let b = MockListener::new(TOKEN).start();
    let mut client = Client::new();
    assert_eq!(
        commands::send_request(
            &cfg_for(a.port, &tok),
            &mut client,
            &json!({"action": "ping"}),
            true,
            20.0
        )["ok"],
        json!(true)
    );
    assert_eq!(
        commands::send_request(
            &cfg_for(b.port, &tok),
            &mut client,
            &json!({"action": "status"}),
            true,
            20.0
        )["ok"],
        json!(true)
    );
    assert_eq!((a.accepts(), b.accepts()), (1, 1));
    assert_eq!(b.recv()[0]["action"], "status");
}

#[test]
fn shutdown_closes_connection() {
    let dir = TempDir::new().unwrap();
    let tok = token_file(dir.path(), TOKEN);
    let srv = MockListener::new(TOKEN).start();
    let cfg = cfg_for(srv.port, &tok);
    let mut client = Client::new();
    let r = commands::send_request(
        &cfg,
        &mut client,
        &json!({"action": "shutdown"}),
        true,
        20.0,
    );
    assert_eq!(r["ok"], json!(true));
    assert!(!client.is_open());
}

#[test]
fn dead_listener_before_first_byte_is_an_error_not_a_hang() {
    let dir = TempDir::new().unwrap();
    let tok = token_file(dir.path(), TOKEN);
    let srv = MockListener::new(TOKEN).close_immediately().start();
    let cfg = cfg_for(srv.port, &tok);
    let mut client = Client::new();
    let t0 = Instant::now();
    let r = commands::send_request(&cfg, &mut client, &json!({"action": "ping"}), true, 20.0);
    assert_eq!(r["ok"], json!(false));
    assert_eq!(
        r["error"],
        json!(format!(
            "Local TCP error on 127.0.0.1:{}: Empty response during auth_challenge",
            srv.port
        ))
    );
    assert!(t0.elapsed() < Duration::from_secs(5));
    assert!(!client.is_open());
}

#[test]
fn refused_port_reports_not_reachable_and_not_initialized_without_token() {
    // A port nobody listens on: connect is refused (not sent) → "not reachable".
    let dir = TempDir::new().unwrap();
    let tok = token_file(dir.path(), TOKEN);
    let sock = std::net::TcpListener::bind(("127.0.0.1", 0)).unwrap();
    let port = sock.local_addr().unwrap().port();
    drop(sock);
    let cfg = cfg_for(port, &tok);
    let mut client = Client::new();
    let r = commands::send_request(&cfg, &mut client, &json!({"action": "ping"}), true, 20.0);
    assert_eq!(r["ok"], json!(false));
    assert!(
        r["error"]
            .as_str()
            .unwrap()
            .starts_with("Local listener not reachable on 127.0.0.1:"),
        "{r}"
    );
    // No token file → not_initialized with the init hint.
    let missing = dir.path().join("missing.token");
    let cfg = cfg_for(port, &missing);
    let r = commands::send_request(&cfg, &mut client, &json!({"action": "ping"}), true, 20.0);
    assert_eq!(r["error_code"], "not_initialized");
}

#[test]
fn missing_token_is_not_initialized() {
    let dir = TempDir::new().unwrap();
    let missing = dir.path().join("missing.token");
    let srv = MockListener::new(TOKEN).start();
    let cfg = cfg_for(srv.port, &missing);
    let mut client = Client::new();
    let r = commands::send_request(&cfg, &mut client, &json!({"action": "ping"}), true, 20.0);
    assert_eq!(r["ok"], json!(false));
    assert_eq!(r["error_code"], "not_initialized");
    assert_eq!(
        r["error"],
        json!(format!(
            "Local token not found ({}). Run: win-ssh-gui init --local",
            missing.display()
        ))
    );
    assert_eq!(srv.accepts(), 0, "nothing is contacted without a token");
}

#[test]
#[cfg(unix)]
fn symlinked_token_is_refused() {
    let dir = TempDir::new().unwrap();
    let real = token_file(dir.path(), TOKEN);
    let link = dir.path().join("link.token");
    #[cfg(unix)]
    std::os::unix::fs::symlink(&real, &link).unwrap();
    let srv = MockListener::new(TOKEN).start();
    let cfg = cfg_for(srv.port, &link);
    let mut client = Client::new();
    let r = commands::send_request(&cfg, &mut client, &json!({"action": "ping"}), true, 20.0);
    assert_eq!(r["ok"], json!(false));
    assert!(
        r["error"]
            .as_str()
            .unwrap()
            .starts_with("Refusing symlink/junction path:"),
        "{r}"
    );
    assert_eq!(srv.accepts(), 0);
}

#[test]
fn short_token_is_refused() {
    let dir = TempDir::new().unwrap();
    let tok = dir.path().join("short.token");
    std::fs::write(&tok, "tooshort\n").unwrap();
    let srv = MockListener::new(TOKEN).start();
    let cfg = cfg_for(srv.port, &tok);
    let mut client = Client::new();
    let r = commands::send_request(&cfg, &mut client, &json!({"action": "ping"}), true, 20.0);
    assert!(
        r["error"]
            .as_str()
            .unwrap()
            .starts_with("Token file is empty or too short"),
        "{r}"
    );
}

#[test]
fn unauthorized_from_listener_retries_once_then_reports_unauthorized() {
    let dir = TempDir::new().unwrap();
    let tok = token_file(dir.path(), TOKEN);
    let srv = MockListener::new(TOKEN)
        .handler(|_| json!({"ok": false, "error": "Unauthorized"}))
        .start();
    let cfg = cfg_for(srv.port, &tok);
    let mut client = Client::new();
    let r = commands::send_request(&cfg, &mut client, &json!({"action": "ping"}), true, 20.0);
    assert_eq!(
        (r["ok"].clone(), r["error"].clone()),
        (json!(false), json!("Unauthorized"))
    );
    assert_eq!(srv.recv().len(), 2, "exactly one retry after Unauthorized");
}

#[test]
fn oversized_response_is_refused_with_a_clear_error() {
    let dir = TempDir::new().unwrap();
    let tok = token_file(dir.path(), TOKEN);
    let big = "x".repeat(client::MAX_RESP_BYTES + 1024);
    let srv = MockListener::new(TOKEN)
        .handler(move |_| json!({"ok": true, "blob": big}))
        .start();
    let cfg = cfg_for(srv.port, &tok);
    let mut client = Client::new();
    let r = commands::send_request(&cfg, &mut client, &json!({"action": "ping"}), true, 20.0);
    assert_eq!(r["error"], "Response exceeds 32 MB limit");
    assert!(!client.is_open());
}

#[test]
fn non_json_line_is_invalid_json_not_a_crash() {
    use std::io::{BufRead, BufReader, Write};
    let dir = TempDir::new().unwrap();
    let tok = token_file(dir.path(), TOKEN);
    let sock = std::net::TcpListener::bind(("127.0.0.1", 0)).unwrap();
    let port = sock.local_addr().unwrap().port();
    std::thread::spawn(move || {
        let (c, _) = sock.accept().unwrap();
        let mut r = BufReader::new(c.try_clone().unwrap());
        let mut line = String::new();
        let _ = r.read_line(&mut line);
        let mut w = c;
        let nonce = serde_json::from_str::<Value>(&line).unwrap()["nonce"]
            .as_str()
            .unwrap()
            .to_string();
        let _ = writeln!(
            w,
            "{}",
            json!({"ok": true, "proof": hmac_hex(TOKEN, &format!("wsg-srv:{nonce}")), "server_nonce": "00"})
        );
        let _ = r.read_line(&mut line);
        let _ = writeln!(w, "{}", json!({"ok": true, "action": "auth"}));
        let _ = r.read_line(&mut line);
        let _ = writeln!(w, "this is not json at all");
    });
    let cfg = cfg_for(port, &tok);
    let mut client = Client::new();
    let r = commands::send_request(&cfg, &mut client, &json!({"action": "ping"}), true, 20.0);
    assert_eq!(r["ok"], json!(false));
    assert!(
        r["error"]
            .as_str()
            .unwrap()
            .starts_with("Invalid JSON: this is not json"),
        "{r}"
    );
}

// --- CLI surface: payloads as the Python tests pin them -----------------------------------

fn with_mock<F: FnOnce(&MockListener, &[String], &Path)>(tok_token: &str, f: F) {
    let dir = TempDir::new().unwrap();
    let home = TempDir::new().unwrap();
    let tok = token_file(dir.path(), tok_token);
    let srv = MockListener::new(tok_token).start();
    let args = local_args(srv.port, &tok);
    f(&srv, &args, home.path());
}

#[test]
fn version_is_3_0_0() {
    let home = TempDir::new().unwrap();
    let r = run_cli(&["--version"], &[], None, home.path());
    assert_eq!(r.code, 0);
    assert_eq!(r.stdout.trim(), "win-ssh-gui 3.0.0");
}

#[test]
fn all_mutating_subcommands_forward_guard_flags() {
    let cases: &[(&[&str], &str)] = &[
        (&["focus", "notepad"], "focus"),
        (&["click", "100", "200"], "click"),
        (&["click-uia", "Save", "--role", "Button"], "click_uia"),
        (&["drag", "10", "20", "300", "400"], "drag"),
        (&["scroll", "500", "500", "-120"], "scroll"),
        (&["type", "Hello world"], "type"),
        (&["key", "Ctrl+S"], "key"),
        (&["clipboard", "set", "abc"], "clipboard"),
        (
            &["batch", "[{\"action\":\"key\",\"combo\":\"Enter\"}]"],
            "batch",
        ),
    ];
    with_mock(TOKEN, |srv, args, home| {
        for (base, expected_action) in cases {
            srv.received.lock().unwrap().clear();
            let mut extra: Vec<String> = base.iter().map(|s| s.to_string()).collect();
            extra.extend([
                "--expect-layout".to_string(),
                "a1b2c3d4e5f6".into(),
                "--require-active-console".into(),
            ]);
            let mut all = args.to_vec();
            all.extend(extra);
            let (rc, out) = run_cli_json(&all, home);
            assert_eq!(rc, 0, "{expected_action}: {out}");
            assert_eq!(out["ok"], json!(true));
            let sent = srv.recv();
            assert_eq!(sent.len(), 1);
            assert_eq!(sent[0]["action"], json!(expected_action));
            assert_eq!(sent[0]["expected_layout_hash"], "a1b2c3d4e5f6");
            assert_eq!(sent[0]["require_active_console"], json!(true));
        }
    });
}

#[test]
fn guard_flags_omitted_by_default() {
    let cases: &[&[&str]] = &[
        &["focus", "notepad"],
        &["click", "100", "200"],
        &["click-uia", "Save"],
        &["drag", "10", "20", "300", "400"],
        &["scroll", "500", "500", "-120"],
        &["type", "hello"],
        &["key", "Enter"],
        &["clipboard", "get"],
        &["batch", "[{\"action\":\"sleep\",\"ms\":10}]"],
    ];
    with_mock(TOKEN, |srv, args, home| {
        for base in cases {
            let extra: Vec<String> = base.iter().map(|s| s.to_string()).collect();
            let mut all = args.to_vec();
            all.extend(extra);
            srv.received.lock().unwrap().clear();
            let (rc, out) = run_cli_json(&all, home);
            assert_eq!(rc, 0, "{base:?}: {out}");
            let sent = srv.recv();
            assert_eq!(sent.len(), 1, "{base:?}");
            assert!(
                sent[0].get("expected_layout_hash").is_none(),
                "{base:?}: {}",
                sent[0]
            );
            assert!(
                sent[0].get("require_active_console").is_none(),
                "{base:?}: {}",
                sent[0]
            );
        }
    });
}

#[test]
fn shot_flags_are_forwarded_and_image_is_saved_to_0600_file() {
    with_mock(TOKEN, |srv, args, home| {
        let out_file = home.join("shot.jpg");
        let (rc, _) = run_cli_json(
            &[
                args,
                &[
                    "shot".into(),
                    "-o".into(),
                    out_file.to_string_lossy().into_owned(),
                    "--active-window".into(),
                    "--region".into(),
                    "10,20,640,480".into(),
                    "--annotate".into(),
                    "--annotate-max".into(),
                    "40".into(),
                    "--if-changed-from".into(),
                    "0123456789abcdef".into(),
                ],
            ]
            .concat(),
            home,
        );
        assert_eq!(rc, 0);
        let sent = srv.recv();
        let p = &sent[0];
        assert_eq!(
            (
                p["action"].clone(),
                p["format"].clone(),
                p["quality"].clone(),
                p["monitor"].clone()
            ),
            (json!("shot"), json!("jpeg"), json!(82), json!(-1))
        );
        assert_eq!(
            (
                p["active_window"].clone(),
                p["region"].clone(),
                p["annotate"].clone(),
                p["annotate_max"].clone(),
                p["if_changed_from"].clone()
            ),
            (
                json!(true),
                json!([10, 20, 640, 480]),
                json!(true),
                json!(40),
                json!("0123456789abcdef")
            )
        );
        assert_eq!(
            (p["virtual_screen"].clone(), p["max_width"].clone()),
            (json!(false), json!(0))
        );
    });
}

#[test]
fn shot_writes_embedded_image_privately_and_reports_metadata() {
    let dir = TempDir::new().unwrap();
    let home = TempDir::new().unwrap();
    let home: &Path = home.path();
    let tok = token_file(dir.path(), TOKEN);
    let payload = b"\xff\xd8\xff\xe0fakejpeg";
    use base64::Engine;
    let b64 = base64::engine::general_purpose::STANDARD.encode(payload);
    let srv = MockListener::new(TOKEN)
        .handler(move |_req| {
            json!({"ok": true, "action": "shot", "image": {"data_b64": b64, "format": "jpeg", "bytes": payload.len(), "x": 10, "y": 20, "width": 640, "height": 480, "orig_width": 1280, "orig_height": 960, "scale_x": 0.5, "scale_y": 0.5, "frame_hash": "abcdef0123456789"}})
        })
        .start();
    let out_file = home.join("shot.jpg");
    let mut all = local_args(srv.port, &tok);
    all.extend([
        "shot".into(),
        "-o".into(),
        out_file.to_string_lossy().into_owned(),
    ]);
    let (rc, out) = run_cli_json(&all, home);
    assert_eq!(rc, 0, "{out}");
    assert!(
        out.get("image").is_none(),
        "image blob must be popped: {out}"
    );
    assert_eq!(out["local_shot"], json!(out_file.to_string_lossy()));
    assert_eq!(out["shot_format"], "jpeg");
    assert_eq!(out["shot_bytes"], json!(payload.len()));
    assert_eq!(out["shot_size"], json!([640, 480]));
    assert_eq!(out["shot_rect"], json!([10, 20, 1280, 960]));
    assert_eq!(out["frame_hash"], "abcdef0123456789");
    assert_eq!(out["scale_x"], json!(0.5));
    assert_eq!(std::fs::read(&out_file).unwrap(), payload);
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        assert_eq!(
            std::fs::metadata(&out_file).unwrap().permissions().mode() & 0o777,
            0o600
        );
    }
}

#[test]
fn shot_without_image_bytes_writes_nothing_and_strips_metadata_on_error() {
    let dir = TempDir::new().unwrap();
    let home = TempDir::new().unwrap();
    let home: &Path = home.path();
    let tok = token_file(dir.path(), TOKEN);
    let srv = MockListener::new(TOKEN).handler(|req| if req["if_changed_from"] == "ffff" {
        json!({"ok": true, "action": "shot", "skipped": true, "frame_hash": "ffff"})
    } else {
        json!({"ok": false, "error_code": "capture_failed", "image": {"bytes": 1234, "frame_hash": "ffff", "orig_width": 800}})
    }).start();
    let out_file = home.join("shot.jpg");
    let mut all = local_args(srv.port, &tok);
    all.extend([
        "shot".into(),
        "-o".into(),
        out_file.to_string_lossy().into_owned(),
        "--if-changed-from".into(),
        "ffff".into(),
    ]);
    let (rc, out) = run_cli_json(&all, home);
    assert_eq!(
        (rc, out["ok"].clone(), out["frame_hash"].clone()),
        (0, json!(true), json!("ffff")),
        "{out}"
    );
    assert!(!out_file.exists(), "no image bytes → no file");

    srv.received.lock().unwrap().clear();
    let mut all = local_args(srv.port, &tok);
    all.extend([
        "shot".into(),
        "-o".into(),
        out_file.to_string_lossy().into_owned(),
    ]);
    let (rc, out) = run_cli_json(&all, home);
    assert_eq!(rc, 1, "{out}");
    assert!(out.get("image").is_none());
    assert_eq!(
        (
            out["shot_bytes"].clone(),
            out["frame_hash"].clone(),
            out["orig_width"].clone()
        ),
        (json!(1234), json!("ffff"), json!(800))
    );
    assert!(!out_file.exists());
}

#[test]
fn wait_for_flags_are_forwarded() {
    with_mock(TOKEN, |srv, args, home| {
        let (rc, _) = run_cli_json(
            &[
                args,
                &[
                    "wait-for".into(),
                    "--window-title".into(),
                    "Notepad".into(),
                    "--uia-text".into(),
                    "Save".into(),
                    "--role".into(),
                    "Button".into(),
                    "--frame-change".into(),
                    "--timeout-ms".into(),
                    "4000".into(),
                    "--poll-ms".into(),
                    "150".into(),
                ],
            ]
            .concat(),
            home,
        );
        assert_eq!(rc, 0);
        let sent = srv.recv();
        assert_eq!(sent[0]["action"], "wait_for");
        assert_eq!(sent[0]["window_title"], "Notepad");
        assert_eq!(sent[0]["uia_text"], "Save");
        assert_eq!(sent[0]["role"], "Button");
        assert_eq!(sent[0]["frame_change"], json!(true));
        assert_eq!(sent[0]["timeout_ms"], json!(4000));
        assert_eq!(sent[0]["poll_ms"], json!(150));
    });
}

#[test]
fn click_uia_index_type_and_focus_shapes() {
    with_mock(TOKEN, |srv, args, home| {
        let (rc, _) = run_cli_json(
            &[
                args,
                &[
                    "click".into(),
                    "--uia-index".into(),
                    "5".into(),
                    "--annotation-id".into(),
                    "abcd1234".into(),
                ],
            ]
            .concat(),
            home,
        );
        assert_eq!(rc, 0);
        let sent = srv.recv();
        assert_eq!(sent[0]["uia_index"], json!(5));
        assert_eq!(sent[0]["annotation_id"], "abcd1234");
        assert!(sent[0].get("x").is_none());

        srv.received.lock().unwrap().clear();
        let (rc, _) = run_cli_json(
            &[
                args,
                &[
                    "type".into(),
                    "hello".into(),
                    "--uia-index".into(),
                    "3".into(),
                    "--clear".into(),
                    "--paste".into(),
                    "--paste-delay-ms".into(),
                    "200".into(),
                    "--press-enter".into(),
                ],
            ]
            .concat(),
            home,
        );
        assert_eq!(rc, 0);
        let sent = srv.recv();
        assert_eq!(sent[0]["uia_index"], json!(3));
        assert_eq!(sent[0]["clear"], json!(true));
        assert_eq!(sent[0]["paste"], json!(true));
        assert_eq!(sent[0]["paste_delay_ms"], json!(200));
        assert_eq!(sent[0]["press_enter"], json!(true));

        srv.received.lock().unwrap().clear();
        let (rc, _) = run_cli_json(
            &[
                args,
                &[
                    "focus".into(),
                    "notepad".into(),
                    "--state".into(),
                    "maximize".into(),
                    "--rect".into(),
                    "0,0,1280,720".into(),
                    "--shot".into(),
                    "/tmp/f.jpg".into(),
                    "--max-width".into(),
                    "1280".into(),
                ],
            ]
            .concat(),
            home,
        );
        assert_eq!(rc, 0);
        let sent = srv.recv();
        assert_eq!(sent[0]["state"], "maximize");
        assert_eq!(sent[0]["rect"], json!([0, 0, 1280, 720]));
        assert_eq!(sent[0]["want_shot"], json!(true));
        assert_eq!(sent[0]["max_width"], json!(1280));
    });
}

#[test]
fn middle_click_delta_x_and_window_selectors() {
    with_mock(TOKEN, |srv, args, home| {
        let dir = TempDir::new().unwrap();
        let out_file = dir.path().join("bg.jpg");
        let (rc, _) = run_cli_json(
            &[
                args,
                &[
                    "shot".into(),
                    "-o".into(),
                    out_file.to_string_lossy().into_owned(),
                    "--window".into(),
                    "Notepad".into(),
                ],
            ]
            .concat(),
            home,
        );
        assert_eq!(rc, 0);
        assert_eq!(srv.recv()[0]["window"], "Notepad");

        srv.received.lock().unwrap().clear();
        let (rc, _) = run_cli_json(
            &[
                args,
                &[
                    "click".into(),
                    "100".into(),
                    "200".into(),
                    "--middle".into(),
                ],
            ]
            .concat(),
            home,
        );
        assert_eq!(rc, 0);
        assert_eq!(srv.recv()[0]["middle"], json!(true));

        srv.received.lock().unwrap().clear();
        let (rc, _) = run_cli_json(
            &[
                args,
                &["click-uia".into(), "Tab 1".into(), "--middle".into()],
            ]
            .concat(),
            home,
        );
        assert_eq!(rc, 0);
        assert_eq!(srv.recv()[0]["middle"], json!(true));

        srv.received.lock().unwrap().clear();
        let (rc, _) = run_cli_json(
            &[
                args,
                &[
                    "scroll".into(),
                    "400".into(),
                    "300".into(),
                    "--delta-x".into(),
                    "240".into(),
                ],
            ]
            .concat(),
            home,
        );
        assert_eq!(rc, 0);
        let sent = srv.recv();
        assert_eq!(
            (sent[0]["delta"].clone(), sent[0]["delta_x"].clone()),
            (json!(0), json!(240))
        );

        srv.received.lock().unwrap().clear();
        let (rc, _) = run_cli_json(
            &[args, &["scroll".into(), "400".into(), "300".into()]].concat(),
            home,
        );
        assert_eq!(rc, 0);
        assert_eq!(srv.recv()[0]["delta"], json!(-600));

        srv.received.lock().unwrap().clear();
        let (rc, _) = run_cli_json(
            &[
                args,
                &[
                    "focus".into(),
                    "--process".into(),
                    "notepad.exe".into(),
                    "--title-regex".into(),
                    ".*Untitled".into(),
                    "--hwnd".into(),
                    "12345".into(),
                ],
            ]
            .concat(),
            home,
        );
        assert_eq!(rc, 0);
        let sent = srv.recv();
        assert_eq!(
            (
                sent[0]["process"].clone(),
                sent[0]["title_regex"].clone(),
                sent[0]["hwnd"].clone()
            ),
            (json!("notepad.exe"), json!(".*Untitled"), json!(12345))
        );
        assert!(sent[0].get("query").is_none());

        srv.received.lock().unwrap().clear();
        let (rc, _) = run_cli_json(
            &[
                args,
                &[
                    "wait-for".into(),
                    "--exclude-title".into(),
                    "Settings".into(),
                    "--process".into(),
                    "notepad.exe".into(),
                ],
            ]
            .concat(),
            home,
        );
        assert_eq!(rc, 0);
        let sent = srv.recv();
        assert_eq!(
            (sent[0]["exclude_title"].clone(), sent[0]["process"].clone()),
            (json!("Settings"), json!("notepad.exe"))
        );
    });
}

#[test]
fn expect_target_flags_forwarded_on_all_input_commands() {
    let cases: &[&[&str]] = &[
        &["click", "1", "2"],
        &["click-uia", "q"],
        &["drag", "1", "2", "3", "4"],
        &["scroll", "1", "2"],
        &["type", "x"],
        &["key", "Enter"],
        &["batch", "[{\"action\":\"key\",\"combo\":\"Enter\"}]"],
    ];
    with_mock(TOKEN, |srv, args, home| {
        for base in cases {
            srv.received.lock().unwrap().clear();
            let mut all = args.to_vec();
            all.extend(base.iter().map(|s| s.to_string()));
            all.extend([
                "--expect-process".into(),
                "notepad.exe".into(),
                "--expect-pid".into(),
                "4242".into(),
                "--expect-hwnd".into(),
                "777".into(),
            ]);
            let (rc, out) = run_cli_json(&all, home);
            assert_eq!(rc, 0, "{base:?}: {out}");
            let sent = srv.recv();
            assert_eq!(
                (
                    sent[0]["expect_process"].clone(),
                    sent[0]["expect_pid"].clone(),
                    sent[0]["expect_hwnd"].clone()
                ),
                (json!("notepad.exe"), json!(4242), json!(777)),
                "{base:?}"
            );
        }
    });
}

#[test]
fn usage_errors_exit_2_with_invalid_argument() {
    with_mock(TOKEN, |_srv, args, home| {
        let (rc, out) = run_cli_json(&[args, &["click".into()]].concat(), home);
        assert_eq!((rc, out["ok"].clone()), (2, json!(false)));
        assert!(
            out["error"]
                .as_str()
                .unwrap()
                .contains("click requires x y coordinates or --uia-index")
        );

        let (rc, out) = run_cli_json(
            &[
                args,
                &[
                    "click".into(),
                    "0".into(),
                    "0".into(),
                    "--uia-index".into(),
                    "0".into(),
                ],
            ]
            .concat(),
            home,
        );
        assert_eq!(rc, 0, "{out}");

        let (rc, out) = run_cli_json(
            &[args, &["batch".into(), "{\"action\":\"key\"}".into()]].concat(),
            home,
        );
        assert_eq!((rc, out["ok"].clone()), (2, json!(false)));
        assert!(
            out["error"]
                .as_str()
                .unwrap()
                .starts_with("Invalid batch JSON")
        );

        let (rc, _) = run_cli_json(&[args, &["batch".into(), "not json".into()]].concat(), home);
        assert_eq!(rc, 2);

        let (rc, out) = run_cli_json(&[args, &["focus".into()]].concat(), home);
        assert_eq!(rc, 2);
        assert_eq!(out["error_code"], "invalid_argument");

        let (rc, out) = run_cli_json(
            &[args, &["shot".into(), "--exclude-title".into(), "x".into()]].concat(),
            home,
        );
        assert_eq!(rc, 2);
        assert!(
            out["error"]
                .as_str()
                .unwrap()
                .contains("--exclude-title requires")
        );

        let (rc, out) = run_cli_json(
            &[args, &["shot".into(), "--region".into(), "1,2,0,4".into()]].concat(),
            home,
        );
        assert_eq!(
            (rc, out["error"].clone()),
            (2, json!("region width and height must be positive"))
        );

        let (rc, out) = run_cli_json(
            &[
                args,
                &[
                    "click".into(),
                    "1".into(),
                    "2".into(),
                    "--expect-pid".into(),
                    "-1".into(),
                ],
            ]
            .concat(),
            home,
        );
        assert_eq!(rc, 2);
        assert!(out["error"].as_str().unwrap().contains("must be >= 0"));

        let (rc, out) = run_cli_json(
            &[args, &["focus".into(), "--hwnd".into(), "-1".into()]].concat(),
            home,
        );
        assert_eq!((rc, out["error"].clone()), (2, json!("hwnd must be >= 0")));
    });
}

#[test]
fn text_file_and_stdin_for_type_and_clipboard() {
    with_mock(TOKEN, |srv, args, home| {
        let tf = home.join("secret.txt");
        std::fs::write(&tf, "\u{feff}пароль из файла").unwrap();
        let (rc, _) = run_cli_json(
            &[
                args,
                &[
                    "type".into(),
                    "--text-file".into(),
                    tf.to_string_lossy().into_owned(),
                ],
            ]
            .concat(),
            home,
        );
        assert_eq!(rc, 0);
        assert_eq!(
            srv.recv()[0]["text"],
            "пароль из файла",
            "BOM stripped, UTF-8 kept"
        );

        srv.received.lock().unwrap().clear();
        let r = run_cli(
            &[args, &["type".into(), "--text-file".into(), "-".into()]].concat(),
            &[],
            Some("из stdin\n"),
            home,
        );
        assert_eq!(r.code, 0, "{}", r.stderr);
        assert_eq!(srv.recv()[0]["text"], "из stdin\n");

        srv.received.lock().unwrap().clear();
        let r = run_cli(
            &[
                args,
                &[
                    "clipboard".into(),
                    "set".into(),
                    "--text-file".into(),
                    "-".into(),
                ],
            ]
            .concat(),
            &[],
            Some("clip me"),
            home,
        );
        assert_eq!(r.code, 0);
        let sent = srv.recv();
        assert_eq!(
            (sent[0]["mode"].clone(), sent[0]["text"].clone()),
            (json!("set"), json!("clip me"))
        );

        let (rc, out) = run_cli_json(
            &[
                args,
                &[
                    "type".into(),
                    "positional".into(),
                    "--text-file".into(),
                    tf.to_string_lossy().into_owned(),
                ],
            ]
            .concat(),
            home,
        );
        assert_eq!(
            (rc, out["error"].clone()),
            (
                2,
                json!("Cannot specify both positional text and --text-file")
            )
        );

        let (rc, out) = run_cli_json(&[args, &["type".into()]].concat(), home);
        assert_eq!(
            (rc, out["error"].clone()),
            (2, json!("type requires text argument or --text-file"))
        );

        let (rc, out) = run_cli_json(
            &[
                args,
                &[
                    "clipboard".into(),
                    "get".into(),
                    "--text-file".into(),
                    tf.to_string_lossy().into_owned(),
                ],
            ]
            .concat(),
            home,
        );
        assert_eq!(
            (rc, out["error"].clone()),
            (2, json!("--text-file is only valid with clipboard set"))
        );

        let (rc, out) = run_cli_json(
            &[
                args,
                &[
                    "type".into(),
                    "--text-file".into(),
                    home.join("nope.txt").to_string_lossy().into_owned(),
                ],
            ]
            .concat(),
            home,
        );
        assert_eq!(rc, 2);
        assert!(
            out["error"]
                .as_str()
                .unwrap()
                .starts_with("Failed to read --text-file:")
        );
    });
}

#[test]
fn doctor_local_reports_token_and_ping() {
    let dir = TempDir::new().unwrap();
    let home = TempDir::new().unwrap();
    let tok = token_file(dir.path(), TOKEN);
    let srv = MockListener::new(TOKEN).start();
    let mut all = local_args(srv.port, &tok);
    all.extend([
        "doctor".into(),
        "--local-dir".into(),
        dir.path().to_string_lossy().into_owned(),
    ]);
    let (rc, doc) = run_cli_json(&all, home.path());
    assert_eq!(rc, 0, "{doc}");
    assert_eq!(doc["mode"], "local");
    assert_eq!(doc["version"], "3.0.0");
    assert_eq!(doc["action"], "doctor");
    assert_eq!(
        (
            doc["ping_ok"].clone(),
            doc["token_exists"].clone(),
            doc["token_is_symlink"].clone(),
            doc["csc_found"].clone()
        ),
        (json!(true), json!(true), json!(false), json!(false))
    );
    assert!(doc["ping_ms"].as_f64().unwrap() >= 0.0);
    assert!(doc["ping"]["ok"].as_bool().unwrap());
}

#[test]
fn doctor_without_listener_exits_1() {
    let dir = TempDir::new().unwrap();
    let home = TempDir::new().unwrap();
    let tok = token_file(dir.path(), TOKEN);
    let sock = std::net::TcpListener::bind(("127.0.0.1", 0)).unwrap();
    let port = sock.local_addr().unwrap().port();
    drop(sock);
    let mut all = vec![
        "--local".to_string(),
        "--gui-port".to_string(),
        port.to_string(),
        "--token-file".to_string(),
        tok.to_string_lossy().into_owned(),
    ];
    all.push("doctor".into());
    let (rc, doc) = run_cli_json(&all, home.path());
    assert_eq!(rc, 1);
    assert_eq!(doc["ok"], json!(false));
    assert_eq!(doc["ping_ok"], json!(false));
}

#[test]
fn config_precedence_cli_over_env_over_file() {
    let home = TempDir::new().unwrap();
    let tok = token_file(home.path(), TOKEN);
    let file_srv = MockListener::new(TOKEN).start();
    let env_srv = MockListener::new(TOKEN).start();
    let cli_srv = MockListener::new(TOKEN).start();
    let cfg_path = home.path().join("config.json");
    std::fs::write(&cfg_path, format!("{{\"gui_port\": {}}}", file_srv.port)).unwrap();
    let base: Vec<String> = vec![
        "--config".into(),
        cfg_path.to_string_lossy().into_owned(),
        "--local".into(),
        "--token-file".into(),
        tok.to_string_lossy().into_owned(),
        "ping".into(),
    ];
    // 1. file only
    let (rc, _) = run_cli_json(&base, home.path());
    assert_eq!(rc, 0);
    assert_eq!(
        (file_srv.accepts(), env_srv.accepts(), cli_srv.accepts()),
        (1, 0, 0)
    );
    // 2. env beats file
    let r = run_cli(
        &base,
        &[("WIN_SSH_GUI_PORT", &env_srv.port.to_string())],
        None,
        home.path(),
    );
    assert_eq!(
        r.code, 0,
        "{} {} env_port={} base={:?}",
        r.stderr, r.stdout, env_srv.port, base
    );
    assert_eq!(
        (file_srv.accepts(), env_srv.accepts(), cli_srv.accepts()),
        (1, 1, 0)
    );
    // 3. cli beats env
    let mut with_cli = base.clone();
    with_cli.insert(0, "--gui-port".into());
    with_cli.insert(1, cli_srv.port.to_string());
    let r = run_cli(
        &with_cli,
        &[("WIN_SSH_GUI_PORT", &env_srv.port.to_string())],
        None,
        home.path(),
    );
    assert_eq!(r.code, 0, "{}", r.stderr);
    assert_eq!(
        (file_srv.accepts(), env_srv.accepts(), cli_srv.accepts()),
        (1, 1, 1)
    );
    // 4. the same flags are accepted after the subcommand (argparse parents=[shared])
    let mut after = base.clone();
    after.extend([("--gui-port".to_string()), cli_srv.port.to_string()]);
    let (rc, _) = run_cli_json(&after, home.path());
    assert_eq!(rc, 0);
    assert_eq!(cli_srv.accepts(), 2);
    // 5. WIN_SSH_GUI_LOCAL=1 in env selects local mode without --local
    let mut local_env: Vec<String> = vec![
        "--config".into(),
        cfg_path.to_string_lossy().into_owned(),
        "--token-file".into(),
        tok.to_string_lossy().into_owned(),
        "ping".into(),
    ];
    local_env.retain(|a| a != "--local");
    let r = run_cli(&local_env, &[("WIN_SSH_GUI_LOCAL", "1")], None, home.path());
    assert_eq!(r.code, 0, "{} {}", r.stderr, r.stdout);
    assert_eq!(file_srv.accepts(), 2);
    // 6. an invalid config value is a usage error (exit 2) with the Python message
    std::fs::write(&cfg_path, "{\"gui_port\": 70000}").unwrap();
    let (rc, out) = run_cli_json(&base, home.path());
    assert_eq!(
        (rc, out["error"].clone()),
        (2, json!("Port out of range for gui_port: 70000"))
    );
    std::fs::write(&cfg_path, "[1,2]").unwrap();
    let (rc, out) = run_cli_json(&base, home.path());
    assert!(
        rc == 2
            && out["error"]
                .as_str()
                .unwrap()
                .contains("must contain a JSON object"),
        "{out}"
    );
}

#[test]
fn mcp_config_matches_python_golden() {
    let home = TempDir::new().unwrap();
    let g = golden("mcp_config.json");
    let localappdata = g["__localappdata"].as_str().unwrap();
    let env = [("LOCALAPPDATA", localappdata)];
    let tok = token_file(home.path(), TOKEN);
    let (rc, out) = run_cli_json(&["mcp-config".to_string()], home.path());
    assert_eq!(rc, 0);
    assert_eq!(
        out["clients"]["claude"]["cli_command"],
        g["ssh_default"]["clients"]["claude"]["cli_command"]
    );

    let r = run_cli(
        &[
            "mcp-config".to_string(),
            "--local".to_string(),
            "--gui-port".into(),
            "19001".into(),
            "--local-dir".into(),
            r"C:\Users\anton\My Tools\wsg".into(),
            "--token-file".into(),
            "C:/tok dir/x.token".into(),
            "--client".into(),
            "claude".into(),
        ],
        &env,
        None,
        home.path(),
    );
    assert_eq!(r.code, 0);
    assert_eq!(
        r.stdout.trim(),
        g["local_custom"]["clients"]["claude"]["cli_command"]
            .as_str()
            .unwrap()
    );
    let r = run_cli(
        &[
            "mcp-config".to_string(),
            "--local".to_string(),
            "--gui-port".into(),
            "19001".into(),
            "--local-dir".into(),
            r"C:\Users\anton\My Tools\wsg".into(),
            "--token-file".into(),
            "C:/tok dir/x.token".into(),
            "--client".into(),
            "codex".into(),
        ],
        &env,
        None,
        home.path(),
    );
    assert_eq!(
        r.stdout.trim(),
        g["local_custom"]["clients"]["codex"]["toml"]
            .as_str()
            .unwrap()
    );
    for client in ["antigravity", "cursor"] {
        let r = run_cli(
            &[
                "mcp-config".to_string(),
                "--client".to_string(),
                client.to_string(),
            ],
            &[],
            None,
            home.path(),
        );
        assert_eq!(
            serde_json::from_str::<Value>(r.stdout.trim()).unwrap(),
            g["ssh_default"]["clients"][client]["config"],
            "{client}"
        );
    }
    let r = run_cli(
        &[
            "mcp-config".to_string(),
            "--client".to_string(),
            "json".to_string(),
            "--local".to_string(),
        ],
        &env,
        None,
        home.path(),
    );
    let full: Value = serde_json::from_str(r.stdout.trim()).unwrap();
    assert_eq!(full["mode"], "local");
    assert_eq!(
        full["clients"]["antigravity"]["config_path"],
        g["local_default"]["clients"]["antigravity"]["config_path"]
    );
    let _ = tok;
}

#[test]
fn click_uia_legacy_fallback_prefers_exact_non_text_over_text() {
    let dir = TempDir::new().unwrap();
    let home = TempDir::new().unwrap();
    let tok = token_file(dir.path(), TOKEN);
    let srv = MockListener::new(TOKEN)
        .handler(|req| match req["action"].as_str().unwrap() {
            "click_uia" => json!({"ok": false, "error": "Unknown action: click_uia"}),
            "uia" => json!({"ok": true, "elements": [
                {"role": "text", "name": "Save", "id": "", "center": [1, 1]},
                {"role": "Button", "name": "Save as", "id": "saveAs", "center": [50, 60]},
                {"role": "Button", "name": "Save", "id": "saveBtn", "center": [10, 20]},
                {"role": "Edit", "name": "Filename", "id": "save", "center": [5, 5]},
            ]}),
            _ => json!({"ok": true, "action": req["action"]}),
        })
        .start();
    let mut all = local_args(srv.port, &tok);
    all.extend([
        "click-uia".into(),
        "save".into(),
        "--role".into(),
        "button".into(),
    ]);
    let (rc, out) = run_cli_json(&all, home.path());
    assert_eq!(rc, 0, "{out}");
    assert_eq!(out["action"], "click_uia");
    assert_eq!(
        out["matched"]["id"], "saveBtn",
        "exact name match on a non-text role scores 1"
    );
    let sent = srv.recv();
    assert_eq!(
        sent.iter()
            .map(|m| m["action"].as_str().unwrap())
            .collect::<Vec<_>>(),
        ["click_uia", "uia", "click"]
    );
    assert_eq!(
        (sent[2]["x"].clone(), sent[2]["y"].clone()),
        (json!(10), json!(20))
    );

    srv.received.lock().unwrap().clear();
    let mut all = local_args(srv.port, &tok);
    all.extend(["click-uia".into(), "nothing-matches".into()]);
    let (rc, out) = run_cli_json(&all, home.path());
    assert_eq!(rc, 1);
    assert_eq!(out["error"], "UIA element not found: 'nothing-matches'");
    assert_eq!(out["scanned"], json!(4));

    let mut all = local_args(srv.port, &tok);
    all.extend(["click-uia".into(), "   ".into()]);
    let before = srv.raw().len();
    let (rc, out) = run_cli_json(&all, home.path());
    assert_eq!(
        (rc, out["error_code"].clone()),
        (1, json!("invalid_argument")),
        "empty query is refused before any request"
    );
    assert_eq!(
        srv.raw().len(),
        before,
        "refused before the listener is contacted"
    );
}
