//! Request dispatch, token handling, timeouts and the subcommands that are not arg parsing.
//!
//! Mirrors `send_request` / `send_request_local` / `cmd_*` from the Python CLI. Retries are
//! bounded by construction: every recursive call passes `retry_autostart = false`, so each
//! request autostarts/refreshes at most once.

use std::collections::HashSet;
use std::io::{Read, Write};
use std::net::TcpStream;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::{LazyLock, Mutex};
use std::time::{Duration, Instant};

use base64::Engine;
use serde_json::{Map, Value, json};

use crate::client::{Client, ClientError, hide_window, json_str, send_local_v2_shutdown};
use crate::config::{Config, expanduser, home_dir, is_windows, local_exe_path, local_token_path};

pub const VERSION: &str = "3.0.0";

static AUTO_INIT_DONE: LazyLock<Mutex<HashSet<(String, u16, String)>>> =
    LazyLock::new(|| Mutex::new(HashSet::new()));

// --- small helpers -----------------------------------------------------------------------

pub fn safe_int(v: Option<&Value>, default: i64) -> i64 {
    match v {
        Some(Value::Number(n)) => n
            .as_i64()
            .unwrap_or_else(|| n.as_f64().map(|f| f as i64).unwrap_or(default)),
        Some(Value::String(s)) => s.trim().parse().unwrap_or(default),
        _ => default,
    }
}

fn clamp_wait_ms(val: Option<&Value>, default: i64) -> i64 {
    15000.min(0.max(safe_int(val, default)))
}

pub fn calc_action_timeout(wait_ms: i64, extra_ms: i64) -> i64 {
    20.max((clamp_wait_ms(Some(&json!(wait_ms)), 0) + 0.max(extra_ms)) / 1000 + 15)
}

fn step_int(st: &Value, key: &str, default: i64) -> i64 {
    safe_int(st.get(key), default)
}

fn text_len(st: &Value) -> usize {
    st.get("text")
        .map(|v| v.to_string())
        .unwrap_or_default()
        .chars()
        .count()
}

/// Upper bound on a batch's wall-clock time, with the listener's own clamps applied per step.
pub fn estimate_batch_timeout(steps: &[Value]) -> i64 {
    let mut total_ms = 0;
    let mut wait_budget_ms = 0;
    for st in steps {
        if !st.is_object() {
            continue;
        }
        match json_str(st, "action").as_str() {
            "sleep" => total_ms += clamp_wait_ms(st.get("ms"), 300),
            "wait_for" => {
                let step_wait = 15000.min(200.max(step_int(st, "timeout_ms", 5000)));
                let used = step_wait.min(0.max(60000 - wait_budget_ms));
                wait_budget_ms += used;
                total_ms += used + 500;
            }
            "uia" => total_ms += 10000.min(200.max(step_int(st, "timeout_ms", 2500))) + 500,
            "click_uia" => {
                total_ms += 10000.min(200.max(step_int(st, "timeout_ms", 2500)))
                    + clamp_wait_ms(st.get("wait_ms"), 350)
                    + 500
            }
            "drag" => {
                let steps_n = 100.min(2.max(step_int(st, "steps", 12)));
                let step_ms = 200.min(5.max(step_int(st, "step_ms", 15)));
                total_ms += steps_n * step_ms + clamp_wait_ms(st.get("wait_ms"), 250) + 250;
            }
            "type" => {
                if st.get("paste").and_then(Value::as_bool).unwrap_or(false) {
                    let paste_delay = 1000.min(50.max(step_int(st, "paste_delay_ms", 150)));
                    total_ms += paste_delay + clamp_wait_ms(st.get("wait_ms"), 150) + 200;
                } else {
                    total_ms +=
                        text_len(st) as i64 * 3 + clamp_wait_ms(st.get("wait_ms"), 150) + 150;
                }
            }
            _ => total_ms += clamp_wait_ms(st.get("wait_ms"), 350) + 200,
        }
    }
    20.max(total_ms / 1000 + 15)
}

fn tcp_port_open(port: u16, timeout: Duration) -> bool {
    std::net::SocketAddr::from(([127, 0, 0, 1], port))
        .pipe(|addr| TcpStream::connect_timeout(&addr, timeout).and_then(|s| s.set_nodelay(true)))
        .is_ok()
}

trait Pipe: Sized {
    fn pipe<T>(self, f: impl FnOnce(Self) -> T) -> T {
        f(self)
    }
}
impl<T> Pipe for T {}

// --- filesystem safety -------------------------------------------------------------------

/// Symlink, junction or any other reparse point.
pub fn is_reparse_or_symlink(path: &Path) -> bool {
    let Ok(st) = std::fs::symlink_metadata(path) else {
        return false;
    };
    let ft = st.file_type();
    ft.is_symlink()
}

fn normcase(p: &Path) -> String {
    let s = p.to_string_lossy().into_owned();
    if is_windows() { s.to_lowercase() } else { s }
}

/// Refuse symlinks/junctions on the target path and on the parent directories we own.
pub fn ensure_path_no_reparse_points(path: &Path) -> Result<(), String> {
    if is_reparse_or_symlink(path) {
        return Err(format!(
            "Refusing symlink/junction path: {}",
            path.display()
        ));
    }
    let mut stop_roots = HashSet::new();
    stop_roots.insert(normcase(&home_dir()));
    stop_roots.insert(normcase(&std::env::temp_dir()));
    if let Ok(lad) = std::env::var("LOCALAPPDATA")
        && !lad.is_empty()
    {
        stop_roots.insert(normcase(Path::new(&lad)));
    }
    let mut cur = path.parent();
    let mut checked = 0;
    while let Some(dir) = cur {
        if dir.parent() == Some(dir) || checked >= 16 {
            break;
        }
        if stop_roots.contains(&normcase(dir)) {
            break;
        }
        if is_reparse_or_symlink(dir) {
            return Err(format!(
                "Refusing symlink/junction parent directory: {}",
                dir.display()
            ));
        }
        cur = dir.parent();
        checked += 1;
    }
    Ok(())
}

/// Atomic 0600 write via a temp file in the same directory, then rename over the target.
pub fn write_private_file(path: &Path, data: &[u8], chmod_parent: bool) -> std::io::Result<()> {
    ensure_path_no_reparse_points(path).map_err(std::io::Error::other)?;
    let parent = path.parent().unwrap_or(Path::new("."));
    std::fs::create_dir_all(parent)?;
    if chmod_parent {
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let _ = std::fs::set_permissions(parent, std::fs::Permissions::from_mode(0o700));
        }
    }
    let tmp = parent.join(format!(
        ".{}.{}.tmp",
        path.file_name()
            .map(|n| n.to_string_lossy().into_owned())
            .unwrap_or_default(),
        crate::client::random_hex32()
    ));
    let res = (|| -> std::io::Result<()> {
        let mut opts = std::fs::OpenOptions::new();
        opts.write(true).create_new(true);
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            opts.mode(0o600);
        }
        let mut f = opts.open(&tmp)?;
        f.write_all(data)?;
        drop(f);
        ensure_path_no_reparse_points(path).map_err(std::io::Error::other)?;
        std::fs::rename(&tmp, path)
    })();
    if res.is_err() {
        let _ = std::fs::remove_file(&tmp);
    }
    res
}

fn read_utf8_bom(path: &Path) -> std::io::Result<String> {
    let bytes = std::fs::read(path)?;
    let text = String::from_utf8_lossy(&bytes).into_owned();
    Ok(text
        .strip_prefix('\u{feff}')
        .map(str::to_string)
        .unwrap_or(text))
}

fn read_regular_token_file(path: &Path) -> Result<String, TokenError> {
    ensure_path_no_reparse_points(path).map_err(TokenError::Other)?;
    match std::fs::metadata(path) {
        Ok(m) if m.is_file() => {}
        _ => {
            return Err(TokenError::NotFound(format!(
                "Local token file not found: {}",
                path.display()
            )));
        }
    }
    let tok = read_utf8_bom(path)
        .map_err(|e| TokenError::Other(e.to_string()))?
        .trim()
        .to_string();
    if tok.chars().count() < 16 {
        return Err(TokenError::Other(format!(
            "Token file is empty or too short: {}",
            path.display()
        )));
    }
    Ok(tok)
}

#[derive(Debug)]
pub enum TokenError {
    NotFound(String),
    Other(String),
}

impl std::fmt::Display for TokenError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            TokenError::NotFound(m) | TokenError::Other(m) => write!(f, "{m}"),
        }
    }
}

pub fn fetch_local_token(cfg: &Config) -> Result<String, TokenError> {
    let primary = local_token_path(cfg);
    if primary.exists() || is_reparse_or_symlink(&primary) {
        return read_regular_token_file(&primary);
    }
    if cfg.token_file.is_empty() {
        let ssh_fallback = home_dir().join(".ssh").join(&cfg.token_name);
        if ssh_fallback.exists() || is_reparse_or_symlink(&ssh_fallback) {
            return read_regular_token_file(&ssh_fallback);
        }
    }
    Err(TokenError::NotFound(format!(
        "Local token file not found: {}",
        primary.display()
    )))
}

fn run_ssh(cfg: &Config, remote_cmd: &str, timeout: u64) -> std::io::Result<std::process::Output> {
    let mut cmd = Command::new("ssh");
    cmd.args(ssh_opts_for(cfg, false))
        .arg("--")
        .arg(&cfg.host)
        .arg(remote_cmd);
    hide_window(&mut cmd, false);
    run_with_timeout(cmd, Duration::from_secs(timeout))
}

fn ssh_opts_for(cfg: &Config, for_scp: bool) -> Vec<String> {
    crate::client::ssh_opts(cfg, for_scp)
}

/// `subprocess.run(timeout=…)`: kill on expiry and report it as `TimedOut`.
pub fn run_with_timeout(
    mut cmd: Command,
    timeout: Duration,
) -> std::io::Result<std::process::Output> {
    cmd.stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .stdin(Stdio::null());
    let started = Instant::now();
    let mut child = cmd.spawn()?;
    let out = child.stdout.take();
    let err = child.stderr.take();
    let out_t = out.map(|s| std::thread::spawn(move || read_all(s)));
    let err_t = err.map(|s| std::thread::spawn(move || read_all(s)));
    loop {
        match child.try_wait()? {
            Some(status) => {
                let stdout = out_t
                    .map(|t| t.join().unwrap_or_default())
                    .unwrap_or_default();
                let stderr = err_t
                    .map(|t| t.join().unwrap_or_default())
                    .unwrap_or_default();
                return Ok(std::process::Output {
                    status,
                    stdout,
                    stderr,
                });
            }
            None if started.elapsed() > timeout => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(std::io::Error::new(
                    std::io::ErrorKind::TimedOut,
                    format!(
                        "Command '{}' timed out after {} seconds",
                        cmd.get_program().to_string_lossy(),
                        timeout.as_secs()
                    ),
                ));
            }
            None => std::thread::sleep(Duration::from_millis(20)),
        }
    }
}

fn read_all<R: std::io::Read>(mut r: R) -> Vec<u8> {
    let mut buf = Vec::new();
    let _ = r.read_to_end(&mut buf);
    buf
}

fn ps_encoded(script: &str) -> String {
    let utf16le: Vec<u8> = script.encode_utf16().flat_map(u16::to_le_bytes).collect();
    base64::engine::general_purpose::STANDARD.encode(utf16le)
}

fn run_powershell_encoded(script: &str, timeout: u64) -> std::io::Result<std::process::Output> {
    let mut cmd = Command::new("powershell");
    cmd.args(["-NoProfile", "-EncodedCommand", &ps_encoded(script)]);
    hide_window(&mut cmd, false);
    run_with_timeout(cmd, Duration::from_secs(timeout))
}

/// SSH mode: cached token file, refreshed over `ssh … powershell Get-Content` when missing or stale.
pub fn fetch_token(cfg: &Config, refresh: bool) -> Result<String, String> {
    if cfg.local {
        return fetch_local_token(cfg).map_err(|e| e.to_string());
    }
    let cache_path = expanduser(&cfg.token_cache);
    if is_reparse_or_symlink(&cache_path) {
        return Err(format!(
            "Refusing symlink/junction token cache: {}",
            cache_path.display()
        ));
    }
    if !refresh
        && cache_path.exists()
        && let Ok(tok) = read_regular_token_file(&cache_path)
    {
        return Ok(tok);
    }
    let rdir = cfg.remote_dir.replace('/', "\\");
    let ps = format!(
        "$p = Join-Path (Join-Path $env:USERPROFILE '{rdir}') '{}'; if (Test-Path $p) {{ Get-Content $p -Raw -Encoding UTF8 }}",
        cfg.token_name
    );
    let res = run_ssh(
        cfg,
        &format!("powershell -NoProfile -EncodedCommand {}", ps_encoded(&ps)),
        12,
    )
    .map_err(|e| e.to_string())?;
    let tok = String::from_utf8_lossy(&res.stdout).trim().to_string();
    if tok.chars().count() < 16 {
        return Err(format!(
            "Failed to read remote token from {rdir}\\{}",
            cfg.token_name
        ));
    }
    write_private_file(&cache_path, format!("{tok}\n").as_bytes(), true)
        .map_err(|e| e.to_string())?;
    Ok(tok)
}

pub fn start_remote_listener(cfg: &Config) -> Result<(), String> {
    let res = run_ssh(cfg, &format!("schtasks /Run /TN \"{}\"", cfg.task_name), 12)
        .map_err(|e| e.to_string())?;
    if !res.status.success() {
        let err = String::from_utf8_lossy(&res.stderr).trim().to_string();
        let out = String::from_utf8_lossy(&res.stdout).trim().to_string();
        let detail = if !err.is_empty() {
            err
        } else if !out.is_empty() {
            out
        } else {
            format!("exit code {}", res.status.code().unwrap_or(-1))
        };
        return Err(format!(
            "Failed to start remote listener task {:?}: {}",
            cfg.task_name, detail
        ));
    }
    std::thread::sleep(Duration::from_millis(700));
    Ok(())
}

pub fn start_local_listener(cfg: &Config) -> Result<(), String> {
    let wait_seconds = 3.5;
    if !is_windows() {
        return Err(format!(
            "Local listener not reachable on 127.0.0.1:{}. Start win-ssh-gui.exe on Windows or run 'win-ssh-gui init --local' inside Windows.",
            cfg.gui_port
        ));
    }
    let exe = local_exe_path(cfg);
    if !exe.is_file() {
        return Err(format!(
            "Local listener executable not found: {}",
            exe.display()
        ));
    }
    let tok = local_token_path(cfg);
    ensure_path_no_reparse_points(&tok)?;
    let mut cmd = Command::new(&exe);
    cmd.arg("--port")
        .arg(cfg.gui_port.to_string())
        .arg("--token-file")
        .arg(&tok)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());
    hide_window(&mut cmd, true);
    cmd.spawn().map_err(|e| e.to_string())?;
    let deadline = Instant::now() + Duration::from_secs_f64(wait_seconds);
    while Instant::now() < deadline {
        let ready = tok.is_file()
            && !is_reparse_or_symlink(&tok)
            && std::fs::metadata(&tok)
                .map(|m| m.len() >= 16)
                .unwrap_or(false)
            && tcp_port_open(cfg.gui_port, Duration::from_millis(200));
        if ready {
            return Ok(());
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    Err(format!(
        "Local listener {} did not become ready on 127.0.0.1:{} within {wait_seconds:.1}s",
        exe.display(),
        cfg.gui_port
    ))
}

pub fn try_auto_init_local_once(cfg: &Config, client: &mut Client) -> i32 {
    let key = (cfg.local_dir.clone(), cfg.gui_port, cfg.token_file.clone());
    let mut done = AUTO_INIT_DONE.lock().unwrap();
    if !done.insert(key) {
        return 1;
    }
    drop(done);
    init_local(cfg, client, "", true, true).0
}

// --- send_request ------------------------------------------------------------------------

/// Python's `f"{timeout}s"`: an int prints bare, a float keeps its decimals.
pub fn fmt_secs(t: f64) -> String {
    if t.fract() == 0.0 {
        format!("{t:.0}")
    } else {
        format!("{t}")
    }
}

fn err_obj(msg: String) -> Value {
    json!({"ok": false, "error": msg})
}

fn err_code(code: &str, msg: String) -> Value {
    json!({"ok": false, "error_code": code, "error": msg})
}

pub fn send_request_local(
    cfg: &Config,
    client: &mut Client,
    payload: &Value,
    retry_autostart: bool,
    timeout: f64,
) -> Value {
    let _ = &payload;
    let payload = ensure_req_id(payload);
    let token = match fetch_local_token(cfg) {
        Ok(t) => t,
        Err(TokenError::Other(e)) => return err_obj(e),
        Err(TokenError::NotFound(msg)) => {
            if retry_autostart && is_windows() {
                let exe = local_exe_path(cfg);
                if exe.is_file() {
                    return match start_local_listener(cfg) {
                        Err(e) => err_obj(e),
                        Ok(()) => send_request_local(cfg, client, &payload, false, timeout),
                    };
                }
                if cfg.auto_init {
                    if try_auto_init_local_once(cfg, client) != 0 {
                        return err_obj("Auto-init failed for local listener".into());
                    }
                    return send_request_local(cfg, client, &payload, false, timeout);
                }
                return err_code(
                    "not_initialized",
                    format!(
                        "Local listener not built yet ({}). Run: win-ssh-gui init --local",
                        exe.display()
                    ),
                );
            }
            let _ = msg;
            return err_code(
                "not_initialized",
                format!(
                    "Local token not found ({}). Run: win-ssh-gui init --local",
                    local_token_path(cfg).display()
                ),
            );
        }
    };
    match client.send(cfg, &payload, &token, timeout) {
        Ok(resp) => {
            maybe_retry_unauthorized(cfg, client, payload, resp, retry_autostart, timeout, true)
        }
        Err(ClientError::UntrustedListener(e)) => {
            if retry_autostart {
                // Re-read token in case the listener just rotated its token file.
                let fresh = fetch_local_token(cfg).unwrap_or_else(|_| token.clone());
                if fresh != token {
                    return send_request_local(cfg, client, &payload, false, timeout);
                }
            }
            err_code("untrusted_listener", e)
        }
        Err(ClientError::Unauthorized(_)) => {
            if retry_autostart {
                return send_request_local(cfg, client, &payload, false, timeout);
            }
            err_obj("Unauthorized".into())
        }
        Err(ClientError::Timeout(_)) => err_code(
            "read_timeout",
            format!("Request timed out after {}s", fmt_secs(timeout)),
        ),
        Err(ClientError::Value(e)) => err_obj(e),
        Err(ClientError::Refused(e)) => {
            if retry_autostart && is_windows() {
                let exe = local_exe_path(cfg);
                if !exe.is_file() {
                    if cfg.auto_init {
                        if try_auto_init_local_once(cfg, client) != 0 {
                            return err_obj("Auto-init failed for local listener".into());
                        }
                        return send_request_local(cfg, client, &payload, false, timeout);
                    }
                    return err_code(
                        "not_initialized",
                        format!(
                            "Local listener not built yet ({}). Run: win-ssh-gui init --local",
                            exe.display()
                        ),
                    );
                }
                return match start_local_listener(cfg) {
                    Err(start_exc) => err_obj(start_exc),
                    Ok(()) => send_request_local(cfg, client, &payload, false, timeout),
                };
            }
            err_obj(format!(
                "Local listener not reachable on 127.0.0.1:{}: {}",
                cfg.gui_port, e
            ))
        }
        Err(ClientError::Eof(e)) | Err(ClientError::Os(e)) => err_obj(format!(
            "Local TCP error on 127.0.0.1:{}: {}",
            cfg.gui_port, e
        )),
        Err(e) => err_obj(e.message().to_string()),
    }
}

fn ensure_req_id(payload: &Value) -> Value {
    if payload.get("req_id").is_some_and(|v| !v.is_null()) {
        return payload.clone();
    }
    let mut p = payload.clone();
    p["req_id"] = json!(crate::client::random_hex32());
    p
}

fn maybe_retry_unauthorized(
    cfg: &Config,
    client: &mut Client,
    payload: Value,
    resp: Value,
    retry_autostart: bool,
    timeout: f64,
    local: bool,
) -> Value {
    let unauthorized = !resp.get("ok").and_then(Value::as_bool).unwrap_or(false)
        && json_str(&resp, "error") == "Unauthorized";
    if !unauthorized || !retry_autostart {
        return resp;
    }
    if local {
        return send_request_local(cfg, client, &payload, false, timeout);
    }
    if let Err(e) = fetch_token(cfg, true) {
        return err_obj(e);
    }
    send_request(cfg, client, &payload, false, timeout)
}

pub fn send_request(
    cfg: &Config,
    client: &mut Client,
    payload: &Value,
    retry_autostart: bool,
    timeout: f64,
) -> Value {
    if cfg.local {
        return send_request_local(cfg, client, payload, retry_autostart, timeout);
    }
    let payload = ensure_req_id(payload);
    let token = match fetch_token(cfg, false) {
        Ok(t) => t,
        Err(e) => return err_obj(e),
    };
    match client.send(cfg, &payload, &token, timeout) {
        Ok(resp) => {
            maybe_retry_unauthorized(cfg, client, payload, resp, retry_autostart, timeout, false)
        }
        Err(ClientError::UntrustedListener(e)) => {
            if retry_autostart {
                if let Err(fexc) = fetch_token(cfg, true) {
                    return err_obj(fexc);
                }
                return send_request(cfg, client, &payload, false, timeout);
            }
            err_code("untrusted_listener", e)
        }
        Err(ClientError::Unauthorized(_)) => {
            if retry_autostart {
                if let Err(fexc) = fetch_token(cfg, true) {
                    return err_obj(fexc);
                }
                return send_request(cfg, client, &payload, false, timeout);
            }
            err_obj("Unauthorized".into())
        }
        Err(ClientError::Timeout(_)) => err_code(
            "read_timeout",
            format!("Request timed out after {}s", fmt_secs(timeout)),
        ),
        Err(ClientError::Value(e)) => err_obj(e),
        Err(ClientError::Refused(e)) | Err(ClientError::Eof(e)) | Err(ClientError::Os(e)) => {
            let err = e;
            let refused = ["connection refused", "connect failed", "open failed"]
                .iter()
                .any(|n| err.to_lowercase().contains(n));
            if retry_autostart && refused {
                return match start_remote_listener(cfg) {
                    Err(start_exc) => err_obj(start_exc),
                    Ok(()) => send_request(cfg, client, &payload, false, timeout),
                };
            }
            err_obj(format!(
                "No response from listener on 127.0.0.1:{}: {}",
                cfg.gui_port, err
            ))
        }
        Err(e) => err_obj(e.message().to_string()),
    }
}

// --- commands ----------------------------------------------------------------------------

pub struct ClickUiaParams {
    pub query: String,
    pub role: String,
    pub right: bool,
    pub double: bool,
    pub middle: bool,
    pub expect_process: String,
    pub expect_pid: i64,
    pub expect_hwnd: i64,
    pub wait_ms: i64,
    pub max_items: i64,
    pub depth: i64,
    pub timeout_ms: i64,
    pub want_shot: bool,
    pub fmt: String,
    pub quality: i64,
    pub max_width: i64,
    pub shot_active_window: bool,
    pub shot_annotate: bool,
    pub expected_layout_hash: String,
    pub require_active_console: bool,
    pub timeout: Option<i64>,
}

pub fn apply_guard_fields(
    payload: &mut Value,
    expected_layout_hash: &str,
    require_active_console: bool,
) {
    let expected = expected_layout_hash.trim();
    if !expected.is_empty() {
        payload["expected_layout_hash"] = json!(expected);
    }
    if require_active_console {
        payload["require_active_console"] = json!(true);
    }
}

pub fn execute_click_uia(cfg: &Config, client: &mut Client, p: &ClickUiaParams) -> Value {
    let clean_query = p.query.trim();
    if clean_query.is_empty() {
        return json!({"ok": false, "action": "click_uia", "error_code": "invalid_argument", "error": "click_uia query must not be empty"});
    }
    if p.expect_pid < 0 || p.expect_hwnd < 0 {
        return json!({"ok": false, "action": "click_uia", "error_code": "invalid_argument", "error": "expect_pid and expect_hwnd must be >= 0"});
    }
    let timeout = p.timeout.map(|t| t as f64).unwrap_or_else(|| {
        calc_action_timeout(p.wait_ms, 10000.min(200.max(p.timeout_ms)) + 500) as f64
    });
    let mut payload = json!({
        "action": "click_uia",
        "query": clean_query,
        "role": p.role,
        "right": p.right,
        "double": p.double,
        "wait_ms": p.wait_ms,
        "max": p.max_items,
        "depth": p.depth,
        "timeout_ms": p.timeout_ms,
        "want_shot": p.want_shot,
        "format": p.fmt,
    });
    if p.middle {
        payload["middle"] = json!(true);
    }
    let exp_proc = p.expect_process.trim();
    if !exp_proc.is_empty() {
        payload["expect_process"] = json!(exp_proc);
    }
    if p.expect_pid > 0 {
        payload["expect_pid"] = json!(p.expect_pid);
    }
    if p.expect_hwnd > 0 {
        payload["expect_hwnd"] = json!(p.expect_hwnd);
    }
    if p.want_shot {
        if p.quality != 82 {
            payload["quality"] = json!(p.quality);
        }
        if p.max_width > 0 {
            payload["max_width"] = json!(p.max_width);
        }
        if p.shot_active_window {
            payload["shot_active_window"] = json!(true);
        }
        if p.shot_annotate {
            payload["annotate"] = json!(true);
        }
    }
    apply_guard_fields(
        &mut payload,
        &p.expected_layout_hash,
        p.require_active_console,
    );
    let resp = send_request(cfg, client, &payload, true, timeout);
    let unknown_action = !resp.get("ok").and_then(Value::as_bool).unwrap_or(false)
        && json_str(&resp, "error") == "Unknown action: click_uia";
    if !unknown_action {
        return resp;
    }
    // Legacy listener (< v2.6): scan the UIA tree client-side and click the best match's centre.
    let uia_resp = send_request(
        cfg,
        client,
        &json!({"action": "uia", "max": p.max_items, "depth": p.depth}),
        true,
        timeout,
    );
    if !uia_resp.get("ok").and_then(Value::as_bool).unwrap_or(false) {
        return uia_resp;
    }
    let q = clean_query.to_lowercase();
    let role_f = p.role.trim().to_lowercase();
    let mut matched: Option<Value> = None;
    let mut best_score = 99;
    let empty = Vec::new();
    let elements = uia_resp
        .get("elements")
        .and_then(Value::as_array)
        .unwrap_or(&empty);
    for el in elements {
        let el_role = json_str(el, "role").to_lowercase();
        if !role_f.is_empty() && el_role != role_f {
            continue;
        }
        let name_l = json_str(el, "name").to_lowercase();
        let id_l = json_str(el, "id").to_lowercase();
        let exact = name_l == q || id_l == q;
        let sub = exact || name_l.contains(&q) || id_l.contains(&q);
        if !sub {
            continue;
        }
        let is_text = el_role == "text";
        let score = match (exact, is_text) {
            (true, false) => 1,
            (true, true) => 2,
            (false, false) => 3,
            (false, true) => 4,
        };
        if score < best_score {
            best_score = score;
            matched = Some(el.clone());
            if best_score == 1 {
                break;
            }
        }
    }
    let center = matched
        .as_ref()
        .and_then(|m| m.get("center"))
        .and_then(Value::as_array)
        .filter(|c| c.len() >= 2)
        .map(|c| (safe_int(c.first(), 0), safe_int(c.get(1), 0)));
    let Some((cx, cy)) = center else {
        return json!({"ok": false, "action": "click_uia", "error": format!("UIA element not found: {}", crate::config::py_repr(clean_query)), "scanned": elements.len()});
    };
    let mut click_payload = json!({
        "action": "click",
        "x": cx,
        "y": cy,
        "right": p.right,
        "double": p.double,
        "wait_ms": p.wait_ms,
        "want_shot": p.want_shot,
        "format": p.fmt,
    });
    if p.middle {
        click_payload["middle"] = json!(true);
    }
    if !exp_proc.is_empty() {
        click_payload["expect_process"] = json!(exp_proc);
    }
    if p.expect_pid > 0 {
        click_payload["expect_pid"] = json!(p.expect_pid);
    }
    if p.expect_hwnd > 0 {
        click_payload["expect_hwnd"] = json!(p.expect_hwnd);
    }
    apply_guard_fields(
        &mut click_payload,
        &p.expected_layout_hash,
        p.require_active_console,
    );
    let mut click_resp = send_request(cfg, client, &click_payload, true, timeout);
    click_resp["action"] = json!("click_uia");
    click_resp["matched"] = matched.unwrap_or(Value::Null);
    click_resp
}

/// Pop the embedded image, write it to `dest` (0600) and leave the shot metadata in the response.
pub fn save_embedded_image(resp: &mut Value, dest: &Path) -> std::io::Result<()> {
    let Some(img) = resp.as_object_mut().and_then(|o| o.remove("image")) else {
        return Ok(());
    };
    let data_b64 = json_str(&img, "data_b64");
    if data_b64.is_empty() {
        return Ok(());
    }
    let bytes = base64::engine::general_purpose::STANDARD
        .decode(data_b64)
        .map_err(|e| std::io::Error::other(e.to_string()))?;
    write_private_file(dest, &bytes, false)?;
    let (img_x, img_y, img_w, img_h) = (
        safe_int(img.get("x"), 0),
        safe_int(img.get("y"), 0),
        safe_int(img.get("width"), 0),
        safe_int(img.get("height"), 0),
    );
    let orig_w = img
        .get("orig_width")
        .map(|v| safe_int(Some(v), 0))
        .unwrap_or(img_w);
    let orig_h = img
        .get("orig_height")
        .map(|v| safe_int(Some(v), 0))
        .unwrap_or(img_h);
    let o = resp.as_object_mut().expect("response object");
    o.insert("local_shot".into(), json!(dest.to_string_lossy()));
    o.insert(
        "shot_format".into(),
        img.get("format").cloned().unwrap_or(Value::Null),
    );
    o.insert(
        "shot_bytes".into(),
        img.get("bytes").cloned().unwrap_or(Value::Null),
    );
    o.insert("shot_size".into(), json!([img_w, img_h]));
    o.insert("shot_rect".into(), json!([img_x, img_y, orig_w, orig_h]));
    for key in [
        "orig_width",
        "orig_height",
        "scale_x",
        "scale_y",
        "frame_hash",
    ] {
        if let Some(v) = img.get(key).filter(|v| !v.is_null()) {
            o.insert(key.into(), v.clone());
        }
    }
    Ok(())
}

/// When no file was written, still surface the image metadata without the base64 blob.
pub fn strip_image_metadata(resp: &mut Value) {
    let Some(o) = resp.as_object_mut() else {
        return;
    };
    let Some(Value::Object(img)) = o.remove("image") else {
        return;
    };
    o.insert(
        "shot_bytes".into(),
        img.get("bytes").cloned().unwrap_or(Value::Null),
    );
    for key in [
        "orig_width",
        "orig_height",
        "scale_x",
        "scale_y",
        "frame_hash",
    ] {
        if let Some(v) = img.get(key).filter(|v| !v.is_null()) {
            o.insert(key.into(), v.clone());
        }
    }
}

fn quote_cli_arg(arg: &str, is_local: bool) -> String {
    if is_local {
        if arg.chars().any(|c| {
            matches!(
                c,
                ' ' | '\t' | '"' | '&' | '|' | ';' | '$' | '`' | '(' | ')'
            )
        }) {
            return format!("\"{}\"", arg.replace('"', "\\\""));
        }
        return arg.to_string();
    }
    if arg.is_empty() {
        return "''".into();
    }
    let needs_quoting = !arg
        .chars()
        .all(|c| c.is_ascii_alphanumeric() || "-_./,:@%^+=?~".contains(c));
    if !needs_quoting {
        return arg.to_string();
    }
    format!("'{}'", arg.replace('\'', "'\\''"))
}

pub fn build_mcp_config_data(cfg: &Config) -> Value {
    let is_local = cfg.local;
    let mut uvx_args = vec![
        "--from".to_string(),
        "win-ssh-gui".to_string(),
        "win-ssh-gui-mcp".to_string(),
    ];
    if is_local {
        uvx_args.extend(["--local".to_string(), "--auto-init".to_string()]);
    }
    if cfg.gui_port != 18799 {
        uvx_args.extend(["--gui-port".to_string(), cfg.gui_port.to_string()]);
    }
    let default_dir = crate::config::default_local_dir();
    if is_local && !cfg.local_dir.is_empty() && cfg.local_dir != default_dir {
        uvx_args.extend(["--local-dir".to_string(), cfg.local_dir.clone()]);
    }
    if is_local && !cfg.token_file.is_empty() {
        uvx_args.extend(["--token-file".to_string(), cfg.token_file.clone()]);
    }
    let toml_str = |s: &str| -> String { serde_json::to_string(&s.replace('\\', "/")).unwrap() };
    let codex_toml = format!(
        "[mcp_servers.win-ssh-gui]\ncommand = \"uvx\"\nargs = [{}]",
        uvx_args
            .iter()
            .map(|a| toml_str(a))
            .collect::<Vec<_>>()
            .join(", ")
    );
    let quoted = uvx_args
        .iter()
        .map(|a| quote_cli_arg(a, is_local))
        .collect::<Vec<_>>()
        .join(" ");
    let claude_cmd = format!("claude mcp add win-ssh-gui -- uvx {quoted}");
    let codex_cmd = format!("codex mcp add win-ssh-gui -- uvx {quoted}");
    let config = json!({"mcpServers": {"win-ssh-gui": {"command": "uvx", "args": uvx_args}}});
    let up = if is_local { "%USERPROFILE%" } else { "~" };
    json!({
        "ok": true,
        "action": "mcp-config",
        "mode": if is_local { "local" } else { "ssh" },
        "clients": {
            "antigravity": {
                "config_path": format!("{up}{}", if is_local { "\\.gemini\\config\\mcp_config.json" } else { "/.gemini/config/mcp_config.json" }),
                "config": config,
            },
            "cursor": {
                "config_path": format!("{up}{}", if is_local { "\\.cursor\\mcp.json" } else { "/.cursor/mcp.json" }),
                "config": config,
            },
            "claude": {
                "config_path": format!("{up}{}", if is_local { "\\.claude.json" } else { "/.claude.json" }),
                "cli_command": claude_cmd,
                "config": config,
            },
            "codex": {
                "config_path": format!("{up}{}", if is_local { "\\.codex\\config.toml" } else { "/.codex/config.toml" }),
                "cli_command": codex_cmd,
                "toml": codex_toml,
            },
        }
    })
}

pub fn cmd_mcp_config(cfg: &Config, client: &str) -> String {
    let data = build_mcp_config_data(cfg);
    let pretty = |v: &Value| serde_json::to_string_pretty(v).unwrap();
    match client {
        "json" => pretty(&data),
        "antigravity" | "cursor" => pretty(&data["clients"][client]["config"]),
        "claude" => data["clients"]["claude"]["cli_command"]
            .as_str()
            .unwrap_or_default()
            .to_string(),
        "codex" => data["clients"]["codex"]["toml"]
            .as_str()
            .unwrap_or_default()
            .to_string(),
        _ => pretty(&data),
    }
}

pub fn cmd_doctor(cfg: &Config, client: &mut Client) -> (i32, String) {
    let local = cfg.local;
    let mut report = Map::new();
    report.insert("ok".into(), json!(false));
    report.insert("action".into(), json!("doctor"));
    report.insert("version".into(), json!(VERSION));
    report.insert("mode".into(), json!(if local { "local" } else { "ssh" }));
    report.insert("os".into(), json!(std::env::consts::OS));
    report.insert("runtime".into(), json!("rust"));
    report.insert("port".into(), json!(cfg.gui_port));
    if local {
        let exe = local_exe_path(cfg);
        let mut tok = local_token_path(cfg);
        let mut token_fallback = false;
        if !tok.is_file() && !is_reparse_or_symlink(&tok) && cfg.token_file.is_empty() {
            let ssh_fb = home_dir().join(".ssh").join(&cfg.token_name);
            if ssh_fb.is_file() || is_reparse_or_symlink(&ssh_fb) {
                tok = ssh_fb;
                token_fallback = true;
            }
        }
        let csc = if is_windows() { find_local_csc() } else { None };
        report.insert("csc_found".into(), json!(csc.is_some()));
        if let Some(p) = &csc {
            report.insert("csc_path".into(), json!(p.to_string_lossy()));
        }
        report.insert("local_dir".into(), json!(cfg.local_dir));
        report.insert("exe_path".into(), json!(exe.to_string_lossy()));
        report.insert("exe_exists".into(), json!(exe.is_file()));
        report.insert(
            "exe_bytes".into(),
            json!(std::fs::metadata(&exe).map(|m| m.len()).unwrap_or(0)),
        );
        report.insert("token_path".into(), json!(tok.to_string_lossy()));
        report.insert("token_exists".into(), json!(tok.is_file()));
        report.insert(
            "token_is_symlink".into(),
            json!(is_reparse_or_symlink(&tok)),
        );
        if token_fallback {
            report.insert("token_fallback".into(), json!(true));
        }
    } else {
        report.insert("host".into(), json!(cfg.host));
        report.insert("ssh_port".into(), json!(cfg.ssh_port));
        report.insert("ssh_found".into(), json!(which("ssh")));
        report.insert("scp_found".into(), json!(which("scp")));
        let cache_p = expanduser(&cfg.token_cache);
        report.insert("token_cache".into(), json!(cache_p.to_string_lossy()));
        report.insert("token_cache_exists".into(), json!(cache_p.is_file()));
    }
    let t0 = Instant::now();
    let ping_resp = send_request(cfg, client, &json!({"action": "ping"}), false, 10.0);
    let elapsed_ms = ((t0.elapsed().as_secs_f64()) * 1000.0 * 10.0).round() / 10.0;
    let ping_ok = ping_resp
        .get("ok")
        .and_then(Value::as_bool)
        .unwrap_or(false);
    report.insert("ping_ok".into(), json!(ping_ok));
    report.insert("ping_ms".into(), json!(elapsed_ms));
    report.insert("ping".into(), ping_resp);
    report.insert("ok".into(), json!(ping_ok));
    (
        if ping_ok { 0 } else { 1 },
        serde_json::to_string_pretty(&Value::Object(report)).unwrap(),
    )
}

fn which(name: &str) -> bool {
    std::env::var_os("PATH")
        .map(|p| std::env::split_paths(&p).any(|d| d.join(name).is_file()))
        .unwrap_or(false)
}

// --- init / listener lifecycle -----------------------------------------------------------

pub fn find_local_csc() -> Option<PathBuf> {
    let windir = std::env::var("WINDIR").unwrap_or_else(|_| "C:\\Windows".into());
    for arch in ["Framework64", "Framework"] {
        let csc = Path::new(&windir)
            .join("Microsoft.NET")
            .join(arch)
            .join("v4.0.30319")
            .join("csc.exe");
        if csc.is_file() {
            return Some(csc);
        }
    }
    None
}

pub fn resolve_cs_source(cs_source: &str) -> Result<PathBuf, String> {
    let src = PathBuf::from(cs_source);
    if !cs_source.is_empty() && src.is_file() {
        return Ok(src);
    }
    let exe_dir = std::env::current_exe()
        .ok()
        .and_then(|p| p.parent().map(Path::to_path_buf));
    let mut candidates = vec![PathBuf::from("windows").join("win-ssh-gui.cs")];
    if let Some(d) = exe_dir {
        candidates.push(d.join("..").join("windows").join("win-ssh-gui.cs"));
        candidates.push(d.join("../../windows/win-ssh-gui.cs"));
    }
    candidates.push(PathBuf::from(cs_source));
    candidates
        .into_iter()
        .find(|c| c.is_file())
        .ok_or_else(|| format!("C# source not found: {cs_source}"))
}

fn powershell_stop_processes_at(exe_path: &Path) {
    let exe_ps = exe_path.to_string_lossy().replace('\'', "''");
    let ps_stop = format!(
        "Get-Process | Where-Object {{ $_.Path -eq '{exe_ps}' }} | Stop-Process -Force -ErrorAction SilentlyContinue"
    );
    let _ = run_powershell_encoded(&ps_stop, 8);
    std::thread::sleep(Duration::from_millis(200));
}

fn register_local_task(cfg: &Config, exe_path: &Path, tok_path: &Path) -> (bool, String) {
    let exe_ps = exe_path.to_string_lossy().replace('\'', "''");
    let tok_ps = tok_path
        .to_string_lossy()
        .replace('"', "")
        .replace('\'', "''");
    let task_ps = cfg.task_name.replace('\'', "''");
    let ps = format!(
        r#"
$ErrorActionPreference = 'Stop'
$act = New-ScheduledTaskAction -Execute '{exe_ps}' -Argument '--port {port} --token-file "{tok_ps}"'
$trg = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$prn = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
$set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName '{task_ps}' -Action $act -Trigger $trg -Principal $prn -Settings $set -Force | Out-Null
"#,
        port = cfg.gui_port
    );
    match run_powershell_encoded(&ps, 15) {
        Ok(res) if res.status.success() => (true, String::new()),
        Ok(res) => {
            let err = String::from_utf8_lossy(&res.stderr).trim().to_string();
            let out = String::from_utf8_lossy(&res.stdout).trim().to_string();
            (
                false,
                if !err.is_empty() {
                    err
                } else if !out.is_empty() {
                    out
                } else {
                    format!("exit code {}", res.status.code().unwrap_or(-1))
                },
            )
        }
        Err(e) => (false, e.to_string()),
    }
}

pub fn try_shutdown_existing_local_listener(cfg: &Config, client: &mut Client) {
    client.close();
    let port = cfg.gui_port;
    if !tcp_port_open(port, Duration::from_millis(200)) {
        return;
    }
    let cand = local_token_path(cfg);
    if let Ok(tok) = read_regular_token_file(&cand) {
        let _ = send_local_v2_shutdown(port, &tok, 2.0);
    }
    let deadline = Instant::now() + Duration::from_millis(1500);
    while Instant::now() < deadline {
        if !tcp_port_open(port, Duration::from_millis(150)) {
            return;
        }
        std::thread::sleep(Duration::from_millis(100));
    }
}

fn emit(result: &Value, quiet: bool) -> (i32, String) {
    let rc = if result.get("ok").and_then(Value::as_bool).unwrap_or(false) {
        0
    } else {
        1
    };
    (
        rc,
        if quiet {
            String::new()
        } else {
            serde_json::to_string_pretty(result).unwrap()
        },
    )
}

/// `init --local`: compile with csc.exe to `.new`, swap in, (optionally) register the AtLogOn task, start, ping.
pub fn init_local(
    cfg: &Config,
    client: &mut Client,
    cs_source: &str,
    no_task: bool,
    quiet: bool,
) -> (i32, String) {
    if !is_windows() {
        return emit(
            &json!({"ok": false, "error": "init --local must be run directly on Windows (omit --local to build remotely over SSH)"}),
            quiet,
        );
    }
    let src = match resolve_cs_source(cs_source) {
        Ok(s) => s,
        Err(e) => return emit(&json!({"ok": false, "error": e}), quiet),
    };
    let Some(csc) = find_local_csc() else {
        return emit(
            &json!({"ok": false, "error": "csc.exe (.NET Framework 4.x) not found under %WINDIR%\\Microsoft.NET"}),
            quiet,
        );
    };
    let local_dir = expanduser(&cfg.local_dir);
    if is_reparse_or_symlink(&local_dir) {
        return emit(
            &json!({"ok": false, "error": format!("Refusing symlink/junction local_dir: {}", local_dir.display())}),
            quiet,
        );
    }
    if let Err(e) = std::fs::create_dir_all(&local_dir) {
        return emit(&json!({"ok": false, "error": e.to_string()}), quiet);
    }
    let exe_path = local_exe_path(cfg);
    let tok_path = local_token_path(cfg);
    if is_reparse_or_symlink(&tok_path) {
        return emit(
            &json!({"ok": false, "error": format!("Refusing symlink/junction token_file: {}", tok_path.display())}),
            quiet,
        );
    }
    if let Some(parent) = tok_path.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    // Compile to a temporary output FIRST so a compile error never kills an existing running listener.
    let tmp_exe = exe_path.with_file_name(format!(
        "{}.new",
        exe_path
            .file_name()
            .map(|n| n.to_string_lossy().into_owned())
            .unwrap_or_default()
    ));
    let mut cmd = Command::new(&csc);
    cmd.args(["/nologo", "/warn:4", "/optimize", "/target:winexe"])
        .arg(format!("/out:{}", tmp_exe.display()))
        .args([
            "/r:System.Windows.Forms.dll",
            "/r:System.Drawing.dll",
            "/r:System.Web.Extensions.dll",
        ])
        .arg(&src);
    hide_window(&mut cmd, false);
    match run_with_timeout(cmd, Duration::from_secs(35)) {
        Ok(res) if !res.status.success() => {
            let _ = std::fs::remove_file(&tmp_exe);
            let err = String::from_utf8_lossy(&res.stderr).trim().to_string();
            let out = String::from_utf8_lossy(&res.stdout).trim().to_string();
            let detail = if !err.is_empty() { err } else { out };
            return emit(
                &json!({"ok": false, "error": format!("csc.exe failed (rc={}): {}", res.status.code().unwrap_or(-1), detail)}),
                quiet,
            );
        }
        Ok(_) => {}
        Err(e) => {
            let _ = std::fs::remove_file(&tmp_exe);
            return emit(&json!({"ok": false, "error": e.to_string()}), quiet);
        }
    }
    try_shutdown_existing_local_listener(cfg, client);
    if exe_path.exists() {
        powershell_stop_processes_at(&exe_path);
    }
    let mut replaced = std::io::Result::Ok(());
    for attempt in 0..5 {
        replaced = std::fs::rename(&tmp_exe, &exe_path);
        if replaced.is_ok() {
            break;
        }
        if replaced
            .as_ref()
            .is_err_and(|e| e.kind() != std::io::ErrorKind::PermissionDenied)
        {
            break;
        }
        if attempt == 4 {
            break;
        }
        std::thread::sleep(Duration::from_millis(200));
    }
    if let Err(e) = replaced {
        return emit(&json!({"ok": false, "error": e.to_string()}), quiet);
    }
    if tok_path.exists() && !is_reparse_or_symlink(&tok_path) {
        let _ = std::fs::remove_file(&tok_path);
    }
    let (mut task_ok, mut task_note) = (
        false,
        if no_task {
            "skipped (--no-task)".to_string()
        } else {
            String::new()
        },
    );
    if !no_task {
        let r = register_local_task(cfg, &exe_path, &tok_path);
        task_ok = r.0;
        task_note = r.1;
    }
    if let Err(e) = start_local_listener(cfg) {
        return emit(&json!({"ok": false, "error": e}), quiet);
    }
    let ping_resp = send_request_local(cfg, client, &json!({"action": "ping"}), false, 10.0);
    let mut result = json!({
        "ok": ping_resp.get("ok").and_then(Value::as_bool).unwrap_or(false),
        "action": "init",
        "mode": "local",
        "exe": exe_path.to_string_lossy(),
        "exe_bytes": std::fs::metadata(&exe_path).map(|m| m.len()).unwrap_or(0),
        "token_file": tok_path.to_string_lossy(),
        "scheduled_task": task_ok,
        "ping": ping_resp,
    });
    if !task_note.is_empty() {
        result["scheduled_task_note"] = json!(task_note);
    }
    emit(&result, quiet)
}

/// `init` over SSH: mkdir, scp the C# source, compile + register + start remotely, fetch a fresh token, ping.
pub fn init_remote(
    cfg: &Config,
    client: &mut Client,
    cs_source: &str,
) -> Result<(i32, String), String> {
    client.close();
    let src = resolve_cs_source(cs_source)?;
    let rdir = cfg.remote_dir.replace('/', "\\");
    let (exe_name, tok_name, port, task) =
        (&cfg.exe_name, &cfg.token_name, cfg.gui_port, &cfg.task_name);
    let ps_mkdir = format!(
        "New-Item -ItemType Directory -Force -Path (Join-Path $env:USERPROFILE '{rdir}') | Out-Null"
    );
    let res = run_ssh(
        cfg,
        &format!(
            "powershell -NoProfile -EncodedCommand {}",
            ps_encoded(&ps_mkdir)
        ),
        12,
    )
    .map_err(|e| e.to_string())?;
    if !res.status.success() {
        return Err(format!(
            "remote mkdir failed (rc={})",
            res.status.code().unwrap_or(-1)
        ));
    }
    let remote_posix_dir = cfg
        .remote_dir
        .replace('\\', "/")
        .trim_matches('/')
        .to_string();
    let remote_cs = format!("{remote_posix_dir}/win-ssh-gui-src.cs");
    let mut scp = Command::new("scp");
    scp.arg("-q")
        .args(ssh_opts_for(cfg, true))
        .arg("--")
        .arg(&src)
        .arg(format!("{}:{}", cfg.host, remote_cs));
    hide_window(&mut scp, false);
    let res = run_with_timeout(scp, Duration::from_secs(15)).map_err(|e| e.to_string())?;
    if !res.status.success() {
        return Err(format!(
            "scp failed (rc={})",
            res.status.code().unwrap_or(-1)
        ));
    }
    let ps_install = format!(
        r#"
$ErrorActionPreference = 'Stop'
$base = Join-Path $env:USERPROFILE '{rdir}'
$cs = Join-Path $base 'win-ssh-gui-src.cs'
$exe = Join-Path $base '{exe_name}'
$exeNew = Join-Path $base '{exe_name}.new'
$tok = Join-Path $base '{tok_name}'
$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path $csc)) {{ $csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319\csc.exe' }}
if (-not (Test-Path $csc)) {{ throw 'csc.exe (.NET Framework 4.x) not found' }}
& $csc /nologo /warn:4 /optimize /target:winexe "/out:$exeNew" `
  /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.Web.Extensions.dll `
  $cs
if ($LASTEXITCODE -ne 0) {{ Remove-Item $exeNew -Force -ErrorAction SilentlyContinue; Remove-Item $cs -Force -ErrorAction SilentlyContinue; throw "csc.exe failed with exit code $LASTEXITCODE" }}
Get-Process | Where-Object {{ $_.Path -eq $exe }} | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Milliseconds 300
for ($i = 0; $i -lt 5; $i++) {{
    try {{ Move-Item -Path $exeNew -Destination $exe -Force; break }}
    catch {{ if ($i -eq 4) {{ throw }}; Start-Sleep -Milliseconds 200 }}
}}
Remove-Item $cs -Force -ErrorAction SilentlyContinue
Remove-Item $tok -Force -ErrorAction SilentlyContinue
$act = New-ScheduledTaskAction -Execute $exe -Argument "--port {port} --token-file `"$tok`""
$trg = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$prn = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
$set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName '{task}' -Action $act -Trigger $trg -Principal $prn -Settings $set -Force | Out-Null
Start-ScheduledTask -TaskName '{task}'
$deadline = (Get-Date).AddSeconds(5)
while ((Get-Date) -lt $deadline) {{
    if ((Test-Path $tok) -and ((Get-Item $tok).Length -ge 16)) {{ break }}
    Start-Sleep -Milliseconds 150
}}
if (-not ((Test-Path $tok) -and ((Get-Item $tok).Length -ge 16))) {{ throw "Listener did not start or write fresh token at $tok" }}
Write-Output ("INIT_OK SIZE=" + (Get-Item $exe).Length)
"#
    );
    let res = run_ssh(
        cfg,
        &format!(
            "powershell -NoProfile -EncodedCommand {}",
            ps_encoded(&ps_install)
        ),
        35,
    )
    .map_err(|e| e.to_string())?;
    if !res.status.success() {
        let err = String::from_utf8_lossy(&res.stderr).trim().to_string();
        let out = String::from_utf8_lossy(&res.stdout).trim().to_string();
        let detail = if !err.is_empty() { err } else { out };
        return Ok((
            1,
            serde_json::to_string_pretty(
                &json!({"ok": false, "error": format!("Remote build failed: {detail}")}),
            )
            .unwrap(),
        ));
    }
    fetch_token(cfg, true)?;
    let ping_resp = send_request(cfg, client, &json!({"action": "ping"}), true, 15.0);
    let ok = ping_resp
        .get("ok")
        .and_then(Value::as_bool)
        .unwrap_or(false);
    Ok((
        if ok { 0 } else { 1 },
        serde_json::to_string_pretty(
            &json!({"ok": ok, "action": "init", "mode": "ssh", "ping": ping_resp}),
        )
        .unwrap(),
    ))
}

pub fn cmd_init(
    cfg: &Config,
    client: &mut Client,
    cs_source: &str,
    no_task: bool,
) -> Result<(i32, String), String> {
    if cfg.local {
        return Ok(init_local(cfg, client, cs_source, no_task, false));
    }
    init_remote(cfg, client, cs_source)
}

/// `--text-file <path|->`: UTF-8 text from a file or stdin so secrets stay out of argv/ps.
pub fn read_text_file_arg(path: &str) -> std::io::Result<String> {
    if path == "-" {
        let mut s = String::new();
        std::io::stdin().read_to_string(&mut s)?;
        return Ok(s);
    }
    read_utf8_bom(&expanduser(path))
}
