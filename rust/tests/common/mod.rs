//! Test doubles shared by `tests/cli.rs` and `tests/mcp.rs`.
//!
//! `MockListener` is a port of `MockLocalListener` from `tests/test_cli.py`: a loopback NDJSON
//! server speaking the v2 mutual-HMAC handshake, with the same knobs (rogue proof, legacy v1,
//! max requests per connection, req_id dedup, v2 required). It records every raw message so a
//! test can assert on the *bytes on the wire*, not on what the client claims to have sent.

#![allow(dead_code)]

use std::collections::HashMap;
use std::io::{BufRead, BufReader, Write};
use std::net::{TcpListener, TcpStream};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::thread::JoinHandle;

use hmac::{Hmac, Mac};
use serde_json::{Value, json};
use sha2::Sha256;

pub const TOKEN: &str = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";

pub fn hmac_hex(secret: &str, msg: &str) -> String {
    let mut mac = Hmac::<Sha256>::new_from_slice(secret.as_bytes()).unwrap();
    mac.update(msg.as_bytes());
    mac.finalize()
        .into_bytes()
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}

type Handler = Arc<dyn Fn(&Value) -> Value + Send + Sync>;

pub struct MockListener {
    pub port: u16,
    expected_token: String,
    handler: Option<Handler>,
    rogue_proof: bool,
    legacy_v1: bool,
    max_reqs_per_conn: usize,
    dedup: bool,
    require_v2: bool,
    close_immediately: bool,
    pub received: Arc<Mutex<Vec<Value>>>,
    pub raw_messages: Arc<Mutex<Vec<Value>>>,
    pub accept_count: Arc<AtomicUsize>,
    stop: Arc<AtomicBool>,
    thread: Option<JoinHandle<()>>,
}

impl MockListener {
    pub fn new(token: &str) -> Self {
        Self {
            port: 0,
            expected_token: token.to_string(),
            handler: None,
            rogue_proof: false,
            legacy_v1: false,
            max_reqs_per_conn: 0,
            dedup: false,
            require_v2: false,
            close_immediately: false,
            received: Arc::new(Mutex::new(Vec::new())),
            raw_messages: Arc::new(Mutex::new(Vec::new())),
            accept_count: Arc::new(AtomicUsize::new(0)),
            stop: Arc::new(AtomicBool::new(false)),
            thread: None,
        }
    }

    pub fn handler(mut self, f: impl Fn(&Value) -> Value + Send + Sync + 'static) -> Self {
        self.handler = Some(Arc::new(f));
        self
    }

    pub fn rogue_proof(mut self) -> Self {
        self.rogue_proof = true;
        self
    }

    pub fn legacy_v1(mut self) -> Self {
        self.legacy_v1 = true;
        self
    }

    pub fn max_reqs_per_conn(mut self, n: usize) -> Self {
        self.max_reqs_per_conn = n;
        self
    }

    pub fn dedup(mut self) -> Self {
        self.dedup = true;
        self
    }

    pub fn require_v2(mut self) -> Self {
        self.require_v2 = true;
        self
    }

    /// Accept, answer with a blank line and hang up — the "listener died" shape.
    pub fn close_immediately(mut self) -> Self {
        self.close_immediately = true;
        self
    }

    pub fn start(mut self) -> Self {
        let sock = TcpListener::bind(("127.0.0.1", 0)).expect("bind mock");
        self.port = sock.local_addr().unwrap().port();
        let stop = self.stop.clone();
        let accept_count = self.accept_count.clone();
        let (raw, received) = (self.raw_messages.clone(), self.received.clone());
        let expected_token = self.expected_token.clone();
        let handler = self.handler.clone();
        let (rogue, legacy, max_reqs, dedup, require_v2, close_now) = (
            self.rogue_proof,
            self.legacy_v1,
            self.max_reqs_per_conn,
            self.dedup,
            self.require_v2,
            self.close_immediately,
        );
        let dedup_cache: Arc<Mutex<HashMap<String, Value>>> = Arc::new(Mutex::new(HashMap::new()));
        self.thread = Some(std::thread::spawn(move || {
            sock.set_nonblocking(true).ok();
            while !stop.load(Ordering::SeqCst) {
                match sock.accept() {
                    Ok((conn, _)) => {
                        accept_count.fetch_add(1, Ordering::SeqCst);
                        if close_now {
                            let _ = conn.peer_write_blank_and_close();
                            continue;
                        }
                        // One thread per connection: a slow handler on one socket must not hide a
                        // replayed request arriving on the next one (that is the P0 test's whole point).
                        let (raw, received, expected_token, handler, dedup_cache) = (
                            raw.clone(),
                            received.clone(),
                            expected_token.clone(),
                            handler.clone(),
                            dedup_cache.clone(),
                        );
                        std::thread::spawn(move || {
                            // The cache mutex is locked only around cache touches — never for the
                            // connection's lifetime, or a slow handler on socket A would stall socket B.
                            handle_conn(
                                conn,
                                &expected_token,
                                handler.as_ref(),
                                rogue,
                                legacy,
                                max_reqs,
                                dedup,
                                require_v2,
                                &raw,
                                &received,
                                &dedup_cache,
                            );
                        });
                    }
                    Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => {
                        std::thread::sleep(std::time::Duration::from_millis(5))
                    }
                    Err(_) => break,
                }
            }
        }));
        self
    }

    pub fn recv(&self) -> Vec<Value> {
        self.received.lock().unwrap().clone()
    }

    pub fn raw(&self) -> Vec<Value> {
        self.raw_messages.lock().unwrap().clone()
    }

    pub fn accepts(&self) -> usize {
        self.accept_count.load(Ordering::SeqCst)
    }

    /// Every raw message as compact JSON — the wire view, for "token never sent" assertions.
    pub fn raw_wire(&self) -> String {
        self.raw()
            .iter()
            .map(|m| serde_json::to_string(m).unwrap())
            .collect::<Vec<_>>()
            .join("\n")
    }
}

impl Drop for MockListener {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::SeqCst);
        if let Some(t) = self.thread.take() {
            let _ = t.join();
        }
    }
}

#[allow(clippy::too_many_arguments)]
fn handle_conn(
    conn: TcpStream,
    expected_token: &str,
    handler: Option<&Handler>,
    rogue: bool,
    legacy: bool,
    max_reqs: usize,
    dedup: bool,
    require_v2: bool,
    raw: &Mutex<Vec<Value>>,
    received: &Mutex<Vec<Value>>,
    dedup_cache: &Mutex<HashMap<String, Value>>,
) {
    let _ = conn.set_read_timeout(Some(std::time::Duration::from_millis(1500)));
    let mut reader = BufReader::new(conn.try_clone().unwrap());
    let mut w = conn;
    let mut authed = false;
    let mut keep_alive = false;
    let mut pending_nonce: Option<String> = None;
    let mut reqs_on_conn = 0usize;
    let mut line = String::new();
    loop {
        line.clear();
        match reader.read_line(&mut line) {
            Ok(0) | Err(_) => return,
            Ok(_) => {}
        }
        let trimmed = line.trim();
        if trimmed.is_empty() {
            continue;
        }
        let req: Value = match serde_json::from_str(trimmed) {
            Ok(v) => v,
            Err(_) => return,
        };
        raw.lock().unwrap().push(req.clone());
        let action = req["action"].as_str().unwrap_or("").to_string();
        if req["keep_alive"].as_bool().unwrap_or(false) {
            keep_alive = true;
        }
        let send = |w: &mut TcpStream, v: &Value| {
            let _ = writeln!(w, "{}", serde_json::to_string(v).unwrap());
        };
        if action == "auth_challenge" && !legacy {
            let c_nonce = req["nonce"].as_str().unwrap_or("").to_string();
            let srv_nonce: String = uuid::Uuid::new_v4().simple().to_string();
            let proof = if rogue {
                "0".repeat(64)
            } else {
                hmac_hex(expected_token, &format!("wsg-srv:{c_nonce}"))
            };
            send(
                &mut w,
                &json!({"ok": true, "action": "auth_challenge", "protocol": 2, "proof": proof, "server_nonce": srv_nonce}),
            );
            pending_nonce = Some(srv_nonce);
            continue;
        }
        if action == "auth" && !legacy {
            let expected_cli = hmac_hex(
                expected_token,
                &format!("wsg-cli:{}", pending_nonce.as_deref().unwrap_or("")),
            );
            pending_nonce = None;
            if constant_time_eq(
                req["proof"].as_str().unwrap_or("").to_lowercase(),
                expected_cli,
            ) {
                authed = true;
                keep_alive = true;
                send(
                    &mut w,
                    &json!({"ok": true, "action": "auth", "authenticated": true, "protocol": 2, "version": "3.0.0"}),
                );
                continue;
            }
            send(
                &mut w,
                &json!({"ok": false, "error_code": "unauthorized", "error": "Unauthorized"}),
            );
            return;
        }
        if !authed && require_v2 {
            send(
                &mut w,
                &json!({"ok": false, "error_code": "unauthorized", "error": "v2 mutual HMAC authentication required"}),
            );
            return;
        }
        if !authed && req["token"].as_str() != Some(expected_token) {
            send(
                &mut w,
                &json!({"ok": false, "error_code": "unauthorized", "error": "Unauthorized"}),
            );
            return;
        }
        let req_id = req["req_id"].as_str().unwrap_or("").trim().to_string();
        let replay = if dedup && action != "shutdown" && !req_id.is_empty() {
            dedup_cache.lock().unwrap().get(&req_id).cloned()
        } else {
            None
        };
        if let Some(mut cached) = replay {
            cached["deduplicated"] = json!(true);
            send(&mut w, &cached);
            reqs_on_conn += 1;
            if !keep_alive || (max_reqs > 0 && reqs_on_conn >= max_reqs) {
                return;
            }
            continue;
        }
        received.lock().unwrap().push(req.clone());
        let resp: Value = match handler {
            Some(h) => h(&req),
            None => json!({
                "ok": true, "action": action, "version": "3.0.0", "port": 0, "pid": std::process::id() as i64,
                "ram_mb": 8.0, "session_id": 1, "is_active_console": true, "layout_hash": "a1b2c3d4e5f6",
            }),
        };
        let mut resp = resp;
        if dedup && action != "shutdown" && !req_id.is_empty() {
            resp["req_id"] = json!(req_id);
            dedup_cache.lock().unwrap().insert(req_id, resp.clone());
        }
        send(&mut w, &resp);
        reqs_on_conn += 1;
        if !keep_alive || action == "shutdown" || (max_reqs > 0 && reqs_on_conn >= max_reqs) {
            return;
        }
    }
}

trait PeerWrite {
    fn peer_write_blank_and_close(&self) -> std::io::Result<()>;
}
impl PeerWrite for TcpStream {
    fn peer_write_blank_and_close(&self) -> std::io::Result<()> {
        let mut c = self.try_clone()?;
        writeln!(c)
    }
}

fn constant_time_eq(a: String, b: String) -> bool {
    a.len() == b.len()
        && a.bytes()
            .zip(b.bytes())
            .fold(0u8, |acc, (x, y)| acc | (x ^ y))
            == 0
}

/// Write a 0600 token file and return its path.
pub fn token_file(dir: &std::path::Path, token: &str) -> std::path::PathBuf {
    let p = dir.join("win-ssh-gui.token");
    std::fs::write(&p, format!("{token}\n")).unwrap();
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(&p, std::fs::Permissions::from_mode(0o600)).unwrap();
    }
    p
}

/// Run the real `win-ssh-gui` binary with a clean environment (`--config /nonexistent/config.json`
/// and a temp HOME so the host's own config/tokens never leak into a test).
pub struct CliRun {
    pub code: i32,
    pub stdout: String,
    pub stderr: String,
}

pub fn run_cli<S: AsRef<str>>(
    args: &[S],
    env: &[(&str, &str)],
    stdin: Option<&str>,
    home: &std::path::Path,
) -> CliRun {
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_win-ssh-gui"));
    cmd.arg("--config")
        .arg("/nonexistent/config.json")
        .args(args.iter().map(S::as_ref))
        .env_clear()
        .env("HOME", home)
        .env("PATH", std::env::var("PATH").unwrap_or_default())
        .env("LANG", "C.UTF-8")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    for (k, v) in env {
        cmd.env(k, v);
    }
    let mut child = cmd.spawn().expect("spawn cli");
    if let Some(input) = stdin {
        child
            .stdin
            .take()
            .unwrap()
            .write_all(input.as_bytes())
            .unwrap();
    } else {
        drop(child.stdin.take());
    }
    let out = child.wait_with_output().expect("wait cli");
    CliRun {
        code: out.status.code().unwrap_or(-1),
        stdout: String::from_utf8_lossy(&out.stdout).into_owned(),
        stderr: String::from_utf8_lossy(&out.stderr).into_owned(),
    }
}

pub fn run_cli_json<S: AsRef<str>>(args: &[S], home: &std::path::Path) -> (i32, Value) {
    let r = run_cli(args, &[], None, home);
    (
        r.code,
        serde_json::from_str(r.stdout.trim()).unwrap_or_else(|e| {
            panic!(
                "stdout is not JSON ({e}): {}\nstderr: {}",
                r.stdout, r.stderr
            )
        }),
    )
}

/// Feed the real `win-ssh-gui-mcp` binary the given JSON-RPC lines; return every reply line.
pub fn run_mcp<S: AsRef<str>>(
    args: &[S],
    env: &[(&str, &str)],
    rpc_lines: &[Value],
    home: &std::path::Path,
) -> Vec<Value> {
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_win-ssh-gui-mcp"));
    cmd.args(args.iter().map(S::as_ref))
        .env_clear()
        .env("HOME", home)
        .env("PATH", std::env::var("PATH").unwrap_or_default())
        .env("LANG", "C.UTF-8")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    for (k, v) in env {
        cmd.env(k, v);
    }
    let mut child = cmd.spawn().expect("spawn mcp");
    let mut stdin = child.stdin.take().unwrap();
    let stdout = child.stdout.take().unwrap();
    let reader = std::thread::spawn(move || {
        let mut lines = Vec::new();
        for line in BufReader::new(stdout).lines() {
            let Ok(l) = line else { break };
            if l.trim().is_empty() {
                continue;
            }
            lines.push(
                serde_json::from_str(&l)
                    .unwrap_or_else(|e| panic!("non-JSON reply line ({e}): {l}")),
            );
        }
        lines
    });
    for l in rpc_lines {
        writeln!(stdin, "{}", serde_json::to_string(l).unwrap()).unwrap();
    }
    drop(stdin);
    let out = child.wait_with_output().expect("wait mcp");
    let lines = reader.join().unwrap();
    assert!(
        out.status.success() || out.status.code().is_none(),
        "mcp exited with {:?}: {}",
        out.status.code(),
        String::from_utf8_lossy(&out.stderr)
    );
    lines
}

pub fn rpc(id: u64, method: &str, params: Value) -> Value {
    json!({"jsonrpc": "2.0", "id": id, "method": method, "params": params})
}

pub fn tool_call(id: u64, name: &str, args: Value) -> Value {
    rpc(id, "tools/call", json!({"name": name, "arguments": args}))
}

/// Local-mode CLI args pointing at a mock.
pub fn local_args(port: u16, token_path: &std::path::Path) -> Vec<String> {
    vec![
        "--local".into(),
        "--gui-port".into(),
        port.to_string(),
        "--token-file".into(),
        token_path.to_string_lossy().into_owned(),
    ]
}

pub fn text_of(reply: &Value) -> Value {
    serde_json::from_str(
        reply["result"]["content"][0]["text"]
            .as_str()
            .expect("text block"),
    )
    .expect("text block is JSON")
}
