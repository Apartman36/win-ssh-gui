//! Keep-alive NDJSON client for the Windows listener: loopback TCP (`--local`) or `ssh -W`.
//!
//! Mirrors `PersistentClient` from the Python CLI: v2 mutual HMAC-SHA256 handshake, opt-in v1
//! plaintext fallback, one reconnect on a dead *reused* connection before the first response
//! byte, and never a retry after a read timeout (the action may already be running).

use std::io::{Read, Write};
use std::net::{Shutdown, TcpStream};
#[cfg(unix)]
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
#[cfg(unix)]
use std::sync::OnceLock;
use std::sync::mpsc::{Receiver, sync_channel};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use hmac::{Hmac, Mac};
use serde_json::{Value, json};
use sha2::Sha256;

use crate::config::{Config, expanduser, hex, is_windows, local_token_path, parse_bool_str};

pub const MAX_RESP_BYTES: usize = 32 * 1024 * 1024;

/// One variant per outcome the caller acts on differently — kept distinct on purpose:
/// [`ClientError::Timeout`] means "sent, outcome unknown" (never retried), [`ClientError::Refused`]
/// means "not sent" (safe to autostart/retry).
#[derive(Debug, Clone, PartialEq)]
pub enum ClientError {
    UntrustedListener(String),
    Unauthorized(String),
    Timeout(String),
    Value(String),
    Refused(String),
    Eof(String),
    Os(String),
    Other(String),
}

impl ClientError {
    pub fn message(&self) -> &str {
        match self {
            ClientError::UntrustedListener(m)
            | ClientError::Unauthorized(m)
            | ClientError::Timeout(m)
            | ClientError::Value(m)
            | ClientError::Refused(m)
            | ClientError::Eof(m)
            | ClientError::Os(m)
            | ClientError::Other(m) => m,
        }
    }
}

pub fn hmac_hex(secret: &str, message: &str) -> String {
    let mut mac =
        Hmac::<Sha256>::new_from_slice(secret.as_bytes()).expect("HMAC accepts any key length");
    mac.update(message.as_bytes());
    hex(&mac.finalize().into_bytes(), 64)
}

/// Constant-time comparison for equal-length strings (the `hmac.compare_digest` counterpart).
pub fn compare_digest(a: &str, b: &str) -> bool {
    a.len() == b.len()
        && a.bytes()
            .zip(b.bytes())
            .fold(0u8, |acc, (x, y)| acc | (x ^ y))
            == 0
}

/// 16 random bytes as 32 lowercase hex chars — the shape of `secrets.token_hex(16)` / uuid4 hex.
pub fn random_hex32() -> String {
    hex(uuid::Uuid::new_v4().as_bytes(), 32)
}

pub fn is_v1_fallback_allowed(cfg: &Config) -> bool {
    cfg.allow_v1_fallback
        || parse_bool_str(
            std::env::var("WIN_SSH_GUI_ALLOW_V1_FALLBACK")
                .ok()
                .as_deref(),
            false,
        )
        || parse_bool_str(
            std::env::var("WIN_SSH_GUI_LEGACY_AUTH").ok().as_deref(),
            false,
        )
}

/// Python's `str(obj.get(key) or "")`: null / missing / empty → "", strings verbatim.
pub fn json_str(v: &Value, key: &str) -> String {
    match v.get(key) {
        Some(Value::String(s)) => s.clone(),
        Some(Value::Null) | None => String::new(),
        Some(other) => other.to_string(),
    }
}

fn endpoint_key(cfg: &Config) -> String {
    if cfg.local {
        return format!("local|{}|{}", cfg.gui_port, local_token_path(cfg).display());
    }
    format!(
        "ssh|{}|{}|{}|{}|{}|{}",
        cfg.host, cfg.ssh_port, cfg.key, cfg.gui_port, cfg.remote_dir, cfg.token_name
    )
}

// --- ssh options -------------------------------------------------------------------------

#[cfg(unix)]
fn current_uid() -> u32 {
    use std::os::unix::fs::MetadataExt;
    std::fs::metadata(crate::config::home_dir())
        .map(|m| m.uid())
        .unwrap_or(0)
}

/// Create or verify a user-owned, non-symlink directory with 0o700 permissions.
#[cfg(unix)]
fn ensure_secure_socket_dir(base: &std::path::Path) -> bool {
    use std::os::unix::fs::{MetadataExt, PermissionsExt};
    let ok = |p: &std::path::Path| -> bool {
        match std::fs::symlink_metadata(p) {
            Ok(st) => {
                let ft = st.file_type();
                ft.is_dir()
                    && !ft.is_symlink()
                    && st.uid() == current_uid()
                    && (st.permissions().mode() & 0o077) == 0
            }
            Err(_) => false,
        }
    };
    if std::fs::create_dir_all(base).is_err() || !ok(base) {
        return false;
    }
    let _ = std::fs::set_permissions(base, std::fs::Permissions::from_mode(0o700));
    ok(base)
}

#[cfg(unix)]
static FALLBACK_SOCK_DIR: OnceLock<PathBuf> = OnceLock::new();

/// `%C` is OpenSSH's own hash of (host, port, user) — one control socket per destination.
#[cfg(unix)]
pub fn control_socket_path() -> String {
    if let Ok(xdg) = std::env::var("XDG_RUNTIME_DIR")
        && !xdg.is_empty()
    {
        let base = PathBuf::from(&xdg).join("wsg");
        if ensure_secure_socket_dir(&base) {
            return base.join("%C").to_string_lossy().into_owned();
        }
    }
    let tmp = std::env::temp_dir().join(format!("wsg-{}", current_uid()));
    if ensure_secure_socket_dir(&tmp) {
        return tmp.join("%C").to_string_lossy().into_owned();
    }
    if let Some(dir) = FALLBACK_SOCK_DIR.get()
        && ensure_secure_socket_dir(dir)
    {
        return dir.join("%C").to_string_lossy().into_owned();
    }
    let dir = std::env::temp_dir().join(format!("wsg-{}-{}", current_uid(), random_hex32()));
    let _ = std::fs::create_dir(&dir);
    use std::os::unix::fs::PermissionsExt;
    let _ = std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o700));
    let _ = FALLBACK_SOCK_DIR.set(dir.clone());
    dir.join("%C").to_string_lossy().into_owned()
}

pub fn ssh_opts(cfg: &Config, for_scp: bool) -> Vec<String> {
    let mut opts = vec![
        "-o".to_string(),
        "BatchMode=yes".to_string(),
        "-o".to_string(),
        "ConnectTimeout=6".to_string(),
    ];
    if !is_windows() {
        #[cfg(unix)]
        {
            opts.push("-o".into());
            opts.push("ControlMaster=auto".into());
            opts.push("-o".into());
            opts.push(format!("ControlPath={}", control_socket_path()));
            opts.push("-o".into());
            opts.push(format!("ControlPersist={}", cfg.control_persist));
        }
    }
    if !cfg.key.is_empty() {
        opts.push("-i".into());
        opts.push(expanduser(&cfg.key).to_string_lossy().into_owned());
    }
    opts.push(if for_scp { "-P" } else { "-p" }.into());
    opts.push(cfg.ssh_port.to_string());
    opts
}

/// `CREATE_NO_WINDOW` everywhere; `DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP` when detaching.
pub fn hide_window(cmd: &mut Command, detached: bool) {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        const DETACHED_PROCESS: u32 = 0x0000_0008;
        const CREATE_NEW_PROCESS_GROUP: u32 = 0x0000_0200;
        let mut flags = CREATE_NO_WINDOW;
        if detached {
            flags |= DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP;
        }
        cmd.creation_flags(flags);
    }
    #[cfg(not(windows))]
    let _ = (cmd, detached);
}

// --- transports --------------------------------------------------------------------------

/// Pumps a child's stderr into a bounded tail buffer so the pipe never deadlocks the child.
struct StderrDrainer {
    buf: Arc<Mutex<Vec<u8>>>,
}

impl StderrDrainer {
    fn spawn(mut stderr: std::process::ChildStderr) -> Self {
        let buf = Arc::new(Mutex::new(Vec::new()));
        let b2 = buf.clone();
        // Ends when the child's stderr pipe closes (exit or kill).
        std::thread::spawn(move || {
            let mut chunk = [0u8; 8192];
            loop {
                match stderr.read(&mut chunk) {
                    Ok(0) | Err(_) => break,
                    Ok(n) => {
                        let mut b = b2.lock().unwrap();
                        b.extend_from_slice(&chunk[..n]);
                        if b.len() > 65536 {
                            let cut = b.len() - 65536;
                            b.drain(..cut);
                        }
                    }
                }
            }
        });
        Self { buf }
    }
    fn collect(&self) -> String {
        String::from_utf8_lossy(&self.buf.lock().unwrap())
            .trim()
            .to_string()
    }
}

/// Buffered bytes with a scan offset, so the newline search is linear in the new bytes, not in
/// the whole buffer (a 32 MB screenshot line arrives in 64 KB chunks).
#[derive(Default)]
struct LineBuf {
    data: Vec<u8>,
    scanned: usize,
}

impl LineBuf {
    /// Pop the first line including its `\n`, if one has arrived.
    fn take_line(&mut self) -> Option<Vec<u8>> {
        let nl = self.data[self.scanned..]
            .iter()
            .position(|&b| b == b'\n')
            .map(|i| i + self.scanned);
        match nl {
            Some(nl) => {
                let line = self.data[..=nl].to_vec();
                self.data.drain(..=nl);
                self.scanned = 0;
                Some(line)
            }
            None => {
                self.scanned = self.data.len();
                None
            }
        }
    }
}

#[derive(Default)]
enum Transport {
    #[default]
    None,
    Local(TcpStream, LineBuf),
    Ssh {
        child: Child,
        rx: Receiver<Vec<u8>>,
        buf: LineBuf,
        eof: bool,
        stderr: StderrDrainer,
    },
}

fn is_timeout(e: &std::io::Error) -> bool {
    matches!(
        e.kind(),
        std::io::ErrorKind::WouldBlock | std::io::ErrorKind::TimedOut
    )
}

/// Pumps a child's stdout into a bounded channel. Ends when the pipe closes; a dropped receiver
/// makes `send` fail and ends it too.
fn spawn_stdout_reader<R: Read + Send + 'static>(mut stdout: R) -> Receiver<Vec<u8>> {
    let (tx, rx) = sync_channel::<Vec<u8>>(64);
    std::thread::spawn(move || {
        let mut chunk = [0u8; 65536];
        loop {
            match stdout.read(&mut chunk) {
                Ok(0) | Err(_) => break,
                Ok(n) => {
                    if tx.send(chunk[..n].to_vec()).is_err() {
                        break;
                    }
                }
            }
        }
    });
    rx
}

impl Transport {
    fn is_ssh(&self) -> bool {
        matches!(self, Transport::Ssh { .. })
    }

    fn write_raw(&mut self, raw: &[u8]) -> std::io::Result<()> {
        match self {
            Transport::Local(sock, _) => sock.write_all(raw),
            Transport::Ssh { child, .. } => match child.stdin.as_mut() {
                Some(stdin) => stdin.write_all(raw).and_then(|_| stdin.flush()),
                None => Err(std::io::Error::other("ssh stdin closed")),
            },
            Transport::None => Err(std::io::Error::other("transport closed")),
        }
    }

    /// Write one line and read one line back; write failures are `Os`.
    fn roundtrip(&mut self, raw: &[u8], timeout: f64) -> Result<Vec<u8>, ClientError> {
        self.write_raw(raw)
            .map_err(|e| ClientError::Os(e.to_string()))?;
        self.read_line(timeout)
    }

    fn buf(&mut self) -> &mut LineBuf {
        match self {
            Transport::Local(_, buf) | Transport::Ssh { buf, .. } => buf,
            Transport::None => unreachable!("transport opened before read"),
        }
    }

    /// One NDJSON line (with its `\n`), or whatever remains at EOF. Oversize → [`ClientError::Value`].
    fn read_line(&mut self, timeout: f64) -> Result<Vec<u8>, ClientError> {
        let deadline = Instant::now() + Duration::from_secs_f64(timeout.max(0.0));
        let timed_out = || ClientError::Timeout(format!("Request timed out after {timeout:.0}s"));
        loop {
            if let Some(line) = self.buf().take_line() {
                return Ok(line);
            }
            let eof = match self {
                Transport::Ssh { eof, .. } => *eof,
                _ => false,
            };
            if eof {
                return Ok(std::mem::take(&mut self.buf().data));
            }
            let remaining = (deadline - Instant::now()).as_secs_f64();
            if remaining <= 0.0 {
                return Err(timed_out());
            }
            match self {
                Transport::Local(sock, buf) => {
                    sock.set_read_timeout(Some(Duration::from_secs_f64(remaining)))
                        .ok();
                    let mut chunk = [0u8; 65536];
                    let n = match sock.read(&mut chunk) {
                        Ok(n) => n,
                        Err(e) if is_timeout(&e) => return Err(timed_out()),
                        Err(e) => return Err(ClientError::Os(e.to_string())),
                    };
                    if n == 0 {
                        return Ok(std::mem::take(&mut buf.data));
                    }
                    buf.data.extend_from_slice(&chunk[..n]);
                }
                Transport::Ssh { rx, buf, eof, .. } => {
                    match rx.recv_timeout(Duration::from_secs_f64(remaining.min(0.25))) {
                        Ok(chunk) => buf.data.extend_from_slice(&chunk),
                        Err(std::sync::mpsc::RecvTimeoutError::Timeout) => continue,
                        Err(std::sync::mpsc::RecvTimeoutError::Disconnected) => {
                            *eof = true;
                            continue;
                        }
                    }
                }
                Transport::None => unreachable!("transport opened before read"),
            }
            if self.buf().data.len() > MAX_RESP_BYTES {
                return Err(ClientError::Value(format!(
                    "Response exceeds {} MB limit",
                    MAX_RESP_BYTES / (1024 * 1024)
                )));
            }
        }
    }

    fn has_partial(&self) -> bool {
        match self {
            Transport::Local(_, buf) | Transport::Ssh { buf, .. } => !buf.data.is_empty(),
            Transport::None => false,
        }
    }

    fn alive(&mut self) -> bool {
        match self {
            Transport::Local(..) => true,
            Transport::Ssh { child, .. } => child.try_wait().ok().flatten().is_none(),
            Transport::None => false,
        }
    }

    /// Kills the ssh child and reaps it; the stdout/stderr pump threads end with the closed pipes.
    fn close(&mut self) {
        if let Transport::Ssh { child, .. } = self {
            let _ = child.stdin.take();
            let _ = child.kill();
            let _ = child.wait();
        }
        *self = Transport::None;
    }

    /// Stops the ssh child if it is still running and returns what it wrote to stderr.
    fn collect_ssh_stderr(&mut self) -> String {
        if let Transport::Ssh { child, stderr, .. } = self {
            if child.try_wait().ok().flatten().is_none() {
                let _ = child.kill();
                let _ = child.wait();
            }
            std::thread::sleep(Duration::from_millis(50));
            return stderr.collect();
        }
        String::new()
    }
}

fn first_line(raw: &[u8]) -> String {
    let text = String::from_utf8_lossy(raw);
    text.lines()
        .map(str::trim)
        .find(|l| !l.is_empty())
        .unwrap_or("")
        .to_string()
}

fn parse_json_line(line: &str) -> Result<Value, ClientError> {
    serde_json::from_str(line).map_err(|e| ClientError::Value(format!("Invalid JSON ({e})")))
}

fn invalid_json(line: &str) -> Value {
    let head: String = line.chars().take(200).collect();
    json!({"ok": false, "error": format!("Invalid JSON: {head}")})
}

#[derive(Default)]
pub struct Client {
    endpoint_key: Option<String>,
    transport: Transport,
    authed: bool,
    legacy_v1: bool,
}

impl Drop for Client {
    fn drop(&mut self) {
        self.close();
    }
}

enum AfterReconnect {
    Line(Vec<u8>),
    ViaV1,
}

impl Client {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn close(&mut self) {
        self.transport.close();
        self.authed = false;
        self.legacy_v1 = false;
        self.endpoint_key = None;
    }

    pub fn is_open(&self) -> bool {
        !matches!(self.transport, Transport::None)
    }

    fn open_transport(&mut self, cfg: &Config) -> Result<(), ClientError> {
        self.transport.close();
        if cfg.local {
            let addr = format!("127.0.0.1:{}", cfg.gui_port);
            let sock =
                TcpStream::connect(&addr).map_err(|e| ClientError::Refused(e.to_string()))?;
            sock.set_nodelay(true).ok();
            self.transport = Transport::Local(sock, LineBuf::default());
        } else {
            let mut cmd = Command::new("ssh");
            cmd.arg("-T")
                .args(ssh_opts(cfg, false))
                .arg("-W")
                .arg(format!("127.0.0.1:{}", cfg.gui_port))
                .arg("--")
                .arg(&cfg.host)
                .stdin(Stdio::piped())
                .stdout(Stdio::piped())
                .stderr(Stdio::piped());
            hide_window(&mut cmd, false);
            let mut child = cmd
                .spawn()
                .map_err(|e| ClientError::Os(format!("ssh: {e}")))?;
            let rx = spawn_stdout_reader(child.stdout.take().expect("piped stdout"));
            let stderr = StderrDrainer::spawn(child.stderr.take().expect("piped stderr"));
            self.transport = Transport::Ssh {
                child,
                rx,
                buf: LineBuf::default(),
                eof: false,
                stderr,
            };
        }
        self.endpoint_key = Some(endpoint_key(cfg));
        Ok(())
    }

    fn authenticate(&mut self, cfg: &Config, token: &str, timeout: f64) -> Result<(), ClientError> {
        let nonce = random_hex32();
        let chal = format!(
            "{}\n",
            json!({"action": "auth_challenge", "nonce": nonce, "keep_alive": true})
        );
        let raw_chal = match self.transport.roundtrip(chal.as_bytes(), timeout.min(10.0)) {
            Ok(r) => r,
            Err(ClientError::Timeout(_)) => {
                self.close();
                return Err(ClientError::Timeout("auth handshake timed out".into()));
            }
            Err(e) => {
                let detail = if self.transport.is_ssh() {
                    self.transport.collect_ssh_stderr()
                } else {
                    String::new()
                };
                self.close();
                let msg = if detail.is_empty() {
                    e.message().to_string()
                } else {
                    detail
                };
                return Err(ClientError::Refused(msg));
            }
        };
        let line = first_line(&raw_chal);
        if line.is_empty() {
            let detail = if self.transport.is_ssh() {
                self.transport.collect_ssh_stderr()
            } else {
                String::new()
            };
            self.close();
            return Err(if detail.is_empty() {
                ClientError::Eof("Empty response during auth_challenge".into())
            } else {
                ClientError::Refused(detail)
            });
        }
        let chal_resp = match parse_json_line(&line) {
            Ok(v) => v,
            Err(e) => {
                self.close();
                return Err(e);
            }
        };
        let ok = chal_resp
            .get("ok")
            .and_then(Value::as_bool)
            .unwrap_or(false);
        let proof = json_str(&chal_resp, "proof");
        let server_nonce = json_str(&chal_resp, "server_nonce");
        if ok && !proof.is_empty() && !server_nonce.is_empty() {
            let expected_srv = hmac_hex(token, &format!("wsg-srv:{nonce}"));
            if !compare_digest(&proof.to_lowercase(), &expected_srv) {
                self.close();
                return Err(ClientError::UntrustedListener(
                    "Listener failed mutual authentication challenge (possible port conflict or wrong token)".into(),
                ));
            }
            let cli_proof = hmac_hex(token, &format!("wsg-cli:{server_nonce}"));
            let auth_req = format!(
                "{}\n",
                json!({"action": "auth", "proof": cli_proof, "keep_alive": true})
            );
            let raw_auth = match self
                .transport
                .roundtrip(auth_req.as_bytes(), timeout.min(10.0))
            {
                Ok(r) => r,
                Err(e) => {
                    self.close();
                    return Err(e);
                }
            };
            let auth_line = first_line(&raw_auth);
            if auth_line.is_empty() {
                self.close();
                return Err(ClientError::Eof("Empty response during auth".into()));
            }
            let auth_resp = match parse_json_line(&auth_line) {
                Ok(v) => v,
                Err(e) => {
                    self.close();
                    return Err(e);
                }
            };
            if !auth_resp
                .get("ok")
                .and_then(Value::as_bool)
                .unwrap_or(false)
            {
                self.close();
                let err = json_str(&auth_resp, "error");
                return Err(ClientError::Unauthorized(if err.is_empty() {
                    "Unauthorized".into()
                } else {
                    err
                }));
            }
            self.authed = true;
            self.legacy_v1 = false;
            return Ok(());
        }
        let err_msg = json_str(&chal_resp, "error");
        if err_msg == "Unauthorized" {
            if !is_v1_fallback_allowed(cfg) {
                self.close();
                let mode_hint = if cfg.local {
                    "'win-ssh-gui init --local'"
                } else {
                    "'win-ssh-gui init'"
                };
                return Err(ClientError::UntrustedListener(format!(
                    "Listener rejected v2 mutual auth (upgrade via {mode_hint} or pass --allow-v1-fallback / WIN_SSH_GUI_ALLOW_V1_FALLBACK=1)"
                )));
            }
            self.close();
            self.legacy_v1 = true;
            return Ok(());
        }
        self.close();
        Err(ClientError::Other(if err_msg.is_empty() {
            "Mutual auth handshake failed".to_string()
        } else {
            err_msg
        }))
    }

    fn v1_request(
        &mut self,
        cfg: &Config,
        payload: &Value,
        req_id: &str,
        token: &str,
        timeout: f64,
    ) -> Result<Value, ClientError> {
        let mut req_v1 = payload.clone();
        req_v1["req_id"] = json!(req_id);
        req_v1["token"] = json!(token);
        if cfg.local {
            return send_local_oneshot_v1(cfg.gui_port, &req_v1, timeout);
        }
        let raw_req = format!("{}\n", serde_json::to_string(&req_v1).unwrap());
        let (raw_line, err, rc) = send_ssh_oneshot(cfg, raw_req.as_bytes(), timeout)?;
        let line = first_line(&raw_line);
        if line.is_empty() {
            return Err(ClientError::Refused(if err.is_empty() {
                format!(
                    "No response (rc={})",
                    rc.map(|r| r.to_string()).unwrap_or_else(|| "None".into())
                )
            } else {
                err
            }));
        }
        parse_json_line(&line)
            .map_err(|_| ClientError::Value(json_str(&invalid_json(&line), "error")))
    }

    /// Send one request. `payload["req_id"]` is honoured, otherwise a fresh uuid4 hex is generated.
    pub fn send(
        &mut self,
        cfg: &Config,
        payload: &Value,
        token: &str,
        timeout: f64,
    ) -> Result<Value, ClientError> {
        let key = endpoint_key(cfg);
        let req_id = payload
            .get("req_id")
            .and_then(Value::as_str)
            .filter(|s| !s.is_empty())
            .map(str::to_string)
            .unwrap_or_else(random_hex32);
        if self.endpoint_key.as_deref() != Some(key.as_str()) {
            self.close();
        }
        if self.legacy_v1 && !is_v1_fallback_allowed(cfg) {
            self.close();
        }
        if self.legacy_v1 {
            return self.v1_request(cfg, payload, &req_id, token, timeout);
        }
        let reused = if self.authed && self.transport.alive() {
            true
        } else {
            self.open_transport(cfg)?;
            self.authenticate(cfg, token, timeout)?;
            if self.legacy_v1 {
                return self.v1_request(cfg, payload, &req_id, token, timeout);
            }
            false
        };
        let mut req = payload.clone();
        req["req_id"] = json!(req_id);
        req["keep_alive"] = json!(true);
        let raw_req = format!("{}\n", serde_json::to_string(&req).unwrap());

        // An empty answer is an EOF *inside* the retry-able branch, exactly as in the Python client.
        let result = self
            .transport
            .roundtrip(raw_req.as_bytes(), timeout)
            .and_then(|raw| {
                if raw.is_empty() {
                    Err(ClientError::Eof("Connection closed by listener".into()))
                } else {
                    Ok(raw)
                }
            });
        let raw_resp = match result {
            Ok(r) => r,
            Err(ClientError::Timeout(m)) => {
                // Never retry after a read timeout: the action may still be running under the listener's input lock.
                self.close();
                return Err(ClientError::Timeout(m));
            }
            Err(e @ (ClientError::Os(_) | ClientError::Eof(_))) => {
                // Reconnect & retry once only on a reused connection that died before any response byte.
                let had_partial = self.transport.has_partial();
                if !reused || had_partial {
                    self.close();
                    return Err(e);
                }
                let retry: Result<AfterReconnect, ClientError> = (|| {
                    self.open_transport(cfg)?;
                    self.authenticate(cfg, token, timeout)?;
                    if self.legacy_v1 {
                        return Ok(AfterReconnect::ViaV1);
                    }
                    self.transport
                        .write_raw(raw_req.as_bytes())
                        .map_err(|e| ClientError::Os(e.to_string()))?;
                    let raw = self.transport.read_line(timeout)?;
                    if raw.is_empty() {
                        return Err(ClientError::Eof("Empty response after reconnect".into()));
                    }
                    Ok(AfterReconnect::Line(raw))
                })();
                match retry {
                    Ok(AfterReconnect::Line(raw)) => raw,
                    Ok(AfterReconnect::ViaV1) => {
                        return self.v1_request(cfg, payload, &req_id, token, timeout);
                    }
                    Err(e) => {
                        self.close();
                        return Err(e);
                    }
                }
            }
            Err(e) => {
                self.close();
                return Err(e);
            }
        };
        let line = first_line(&raw_resp);
        if line.is_empty() {
            self.close();
            return Err(ClientError::Eof("Empty response from listener".into()));
        }
        let resp = match parse_json_line(&line) {
            // A non-object line cannot be `.get`-ed in Python either; report it as invalid JSON.
            Ok(v) if v.is_object() => v,
            Ok(_) => {
                self.close();
                return Ok(invalid_json(&line));
            }
            Err(_) => {
                self.close();
                return Ok(invalid_json(&line));
            }
        };
        if payload.get("action").and_then(Value::as_str) == Some("shutdown") {
            self.close();
        }
        Ok(resp)
    }
}

/// One-shot v1 exchange over loopback: write, half-close, read until the first newline.
pub fn send_local_tcp_raw(port: u16, raw_req: &[u8], timeout: f64) -> Result<Vec<u8>, ClientError> {
    let addr = format!("127.0.0.1:{port}");
    let mut sock = TcpStream::connect(&addr).map_err(|e| ClientError::Refused(e.to_string()))?;
    sock.set_nodelay(true).ok();
    sock.set_read_timeout(Some(Duration::from_secs_f64(timeout.max(0.0))))
        .ok();
    sock.write_all(raw_req)
        .map_err(|e| ClientError::Os(e.to_string()))?;
    let _ = sock.shutdown(Shutdown::Write);
    let mut buf = Vec::new();
    let mut chunk = [0u8; 65536];
    loop {
        let n = match sock.read(&mut chunk) {
            Ok(0) => break,
            Ok(n) => n,
            Err(e) if is_timeout(&e) => {
                return Err(ClientError::Timeout(format!(
                    "Request timed out after {timeout:.0}s"
                )));
            }
            Err(e) => return Err(ClientError::Os(e.to_string())),
        };
        buf.extend_from_slice(&chunk[..n]);
        if buf.len() > MAX_RESP_BYTES {
            return Err(ClientError::Value(format!(
                "Response exceeds {} MB limit",
                MAX_RESP_BYTES / (1024 * 1024)
            )));
        }
        if chunk[..n].contains(&b'\n') {
            break;
        }
    }
    Ok(buf)
}

/// v1 one-shot over loopback, parsed: empty → error object, non-JSON → `Invalid JSON: …`.
pub fn send_local_oneshot_v1(port: u16, req: &Value, timeout: f64) -> Result<Value, ClientError> {
    let raw = format!("{}\n", serde_json::to_string(req).unwrap());
    let raw_resp = send_local_tcp_raw(port, raw.as_bytes(), timeout)?;
    let out = String::from_utf8_lossy(&raw_resp).trim().to_string();
    if out.is_empty() {
        return Ok(
            json!({"ok": false, "error": format!("Empty response from local listener on 127.0.0.1:{port}")}),
        );
    }
    let line = out.lines().next().unwrap_or("").to_string();
    Ok(match parse_json_line(&line) {
        Ok(v) if v.is_object() => v,
        _ => invalid_json(&line),
    })
}

/// One-shot v1 exchange over `ssh -W`; returns (raw first line, stderr tail, exit code).
pub fn send_ssh_oneshot(
    cfg: &Config,
    raw_req: &[u8],
    timeout: f64,
) -> Result<(Vec<u8>, String, Option<i32>), ClientError> {
    let mut cmd = Command::new("ssh");
    cmd.arg("-T")
        .args(ssh_opts(cfg, false))
        .arg("-W")
        .arg(format!("127.0.0.1:{}", cfg.gui_port))
        .arg("--")
        .arg(&cfg.host)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    hide_window(&mut cmd, false);
    let mut child = cmd
        .spawn()
        .map_err(|e| ClientError::Os(format!("ssh: {e}")))?;
    let rx = spawn_stdout_reader(child.stdout.take().expect("piped stdout"));
    let stderr = StderrDrainer::spawn(child.stderr.take().expect("piped stderr"));
    let mut t = Transport::Ssh {
        child,
        rx,
        buf: LineBuf::default(),
        eof: false,
        stderr,
    };
    let written = t.write_raw(raw_req).map(|_| {
        if let Transport::Ssh { child, .. } = &mut t {
            let _ = child.stdin.take();
        }
    });
    let result = written
        .map_err(|e| ClientError::Os(e.to_string()))
        .and_then(|_| t.read_line(timeout));
    let err = t.collect_ssh_stderr();
    let rc: Option<i32> = if let Transport::Ssh { child, .. } = &mut t {
        child.try_wait().ok().flatten().and_then(|s| s.code())
    } else {
        None
    };
    t.close();
    result.map(|raw| (raw, err, rc))
}

/// Authenticated v2 shutdown on a fresh loopback connection; the raw token never leaves the process.
pub fn send_local_v2_shutdown(port: u16, token: &str, timeout: f64) -> bool {
    let run = || -> Result<bool, ClientError> {
        let addr = format!("127.0.0.1:{port}");
        let sock = TcpStream::connect(&addr).map_err(|_| ClientError::Refused("refused".into()))?;
        sock.set_nodelay(true).ok();
        let mut t = Transport::Local(sock, LineBuf::default());
        let exchange = |t: &mut Transport, obj: Value| -> Result<Value, ClientError> {
            t.write_raw(format!("{}\n", serde_json::to_string(&obj).unwrap()).as_bytes())
                .map_err(|e| ClientError::Os(e.to_string()))?;
            let raw = t.read_line(timeout)?;
            let line = first_line(&raw);
            if line.is_empty() {
                return Ok(Value::Object(Default::default()));
            }
            parse_json_line(&line)
        };
        let nonce = random_hex32();
        let chal = exchange(
            &mut t,
            json!({"action": "auth_challenge", "nonce": nonce, "keep_alive": true}),
        )?;
        let proof = json_str(&chal, "proof");
        let server_nonce = json_str(&chal, "server_nonce");
        if !chal.get("ok").and_then(Value::as_bool).unwrap_or(false)
            || proof.is_empty()
            || server_nonce.is_empty()
        {
            return Ok(false);
        }
        let expected_srv = hmac_hex(token, &format!("wsg-srv:{nonce}"));
        if !compare_digest(&proof.to_lowercase(), &expected_srv) {
            return Ok(false);
        }
        let cli_proof = hmac_hex(token, &format!("wsg-cli:{server_nonce}"));
        let auth_r = exchange(
            &mut t,
            json!({"action": "auth", "proof": cli_proof, "keep_alive": true}),
        )?;
        if !auth_r.get("ok").and_then(Value::as_bool).unwrap_or(false) {
            return Ok(false);
        }
        let shut_r = exchange(
            &mut t,
            json!({"action": "shutdown", "req_id": random_hex32(), "keep_alive": true}),
        )?;
        Ok(shut_r.get("ok").and_then(Value::as_bool).unwrap_or(false))
    };
    matches!(run(), Ok(true))
}
