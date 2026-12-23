//! Configuration loading and validation.
//!
//! Mirrors `load_config` / `validate_config` from `cli/win-ssh-gui`: every field is picked
//! CLI > environment > config file > default, then validated with the same safety rules
//! (safe names, port ranges, no path traversal).

use std::path::{Path, PathBuf};

use serde_json::{Map, Value};

pub const DEFAULT_GUI_PORT: u16 = 18799;

/// Values the command line (or the MCP server's own flags) can override. `None` / `""` means
/// "not given", so the next precedence level applies.
#[derive(Default, Debug, Clone)]
pub struct Overrides {
    pub config: String,
    pub local: Option<bool>,
    pub auto_init: Option<bool>,
    pub allow_v1_fallback: Option<bool>,
    pub local_dir: String,
    pub token_file: String,
    pub host: String,
    pub ssh_port: String,
    pub key: String,
    pub gui_port: Option<i64>,
    pub task_name: String,
    pub remote_dir: String,
    pub exe_name: String,
    pub token_name: String,
    pub token_cache: String,
}

#[derive(Debug, Clone)]
pub struct Config {
    pub local: bool,
    pub auto_init: bool,
    pub allow_v1_fallback: bool,
    pub local_dir: String,
    pub token_file: String,
    pub host: String,
    pub ssh_port: u16,
    pub key: String,
    pub gui_port: u16,
    pub task_name: String,
    pub remote_dir: String,
    pub exe_name: String,
    pub token_name: String,
    pub token_cache: String,
    pub control_persist: String,
}

pub fn is_windows() -> bool {
    cfg!(windows)
}

pub fn home_dir() -> PathBuf {
    let key = if is_windows() { "USERPROFILE" } else { "HOME" };
    std::env::var_os(key)
        .filter(|h| !h.is_empty())
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("."))
}

pub fn default_config_path() -> PathBuf {
    home_dir()
        .join(".config")
        .join("win-ssh-gui")
        .join("config.json")
}

pub fn default_local_dir() -> String {
    match std::env::var("LOCALAPPDATA") {
        Ok(v) if !v.is_empty() => Path::new(&v)
            .join("win-ssh-gui")
            .to_string_lossy()
            .into_owned(),
        _ => home_dir()
            .join(".win-ssh-gui")
            .to_string_lossy()
            .into_owned(),
    }
}

pub fn default_token_cache_path(
    host: &str,
    ssh_port: u16,
    gui_port: u16,
    remote_dir: &str,
    token_name: &str,
) -> String {
    let key = format!("{host}|{ssh_port}|{gui_port}|{remote_dir}|{token_name}");
    let digest = hex(&sha256(key.as_bytes()), 16);
    home_dir()
        .join(".config")
        .join("win-ssh-gui")
        .join("tokens")
        .join(format!("{digest}.token"))
        .to_string_lossy()
        .into_owned()
}

/// `~` expansion, the way Python's `os.path.expanduser` is used on the config fields.
pub fn expanduser(p: &str) -> PathBuf {
    if let Some(rest) = p.strip_prefix("~/").or_else(|| p.strip_prefix("~\\")) {
        return home_dir().join(rest);
    }
    if p == "~" {
        return home_dir();
    }
    PathBuf::from(p)
}

pub fn local_exe_path(cfg: &Config) -> PathBuf {
    expanduser(&cfg.local_dir).join(&cfg.exe_name)
}

pub fn local_token_path(cfg: &Config) -> PathBuf {
    if !cfg.token_file.is_empty() {
        return expanduser(&cfg.token_file);
    }
    expanduser(&cfg.local_dir).join(&cfg.token_name)
}

/// Python's `repr()` for a str, as the CLI's error messages quote values (`{val!r}`):
/// single quotes unless the text holds a single quote and no double quote; control chars escaped.
pub fn py_repr(s: &str) -> String {
    let (q, alt) = if s.contains('\'') && !s.contains('"') {
        ('"', '\'')
    } else {
        ('\'', '"')
    };
    let mut out = String::with_capacity(s.len() + 2);
    out.push(q);
    for c in s.chars() {
        match c {
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\0' => out.push_str("\\0"),
            c if c == q => {
                out.push('\\');
                out.push(c);
            }
            c => out.push(c),
        }
    }
    let _ = alt;
    out.push(q);
    out
}

pub fn parse_bool(val: Option<&Value>, default: bool) -> bool {
    match val {
        None | Some(Value::Null) => default,
        Some(Value::Bool(b)) => *b,
        Some(Value::String(s)) => parse_bool_str(Some(s), default),
        Some(Value::Number(n)) => parse_bool_str(Some(&n.to_string()), default),
        Some(_) => default,
    }
}

pub fn parse_bool_str(val: Option<&str>, default: bool) -> bool {
    match val {
        None | Some("") => default,
        Some(s) => matches!(
            s.trim().to_ascii_lowercase().as_str(),
            "1" | "true" | "yes" | "on"
        ),
    }
}

fn env_nonempty(key: &str) -> Option<String> {
    std::env::var(key).ok().filter(|v| !v.is_empty())
}

fn value_to_string(v: &Value) -> Option<String> {
    match v {
        Value::String(s) => Some(s.clone()),
        Value::Number(n) => Some(n.to_string()),
        Value::Bool(b) => Some(b.to_string()),
        _ => None,
    }
}

fn pick(
    cli: &str,
    env_key: &str,
    file: &Map<String, Value>,
    cfg_key: &str,
    default: &str,
) -> String {
    if !cli.is_empty() {
        return cli.to_string();
    }
    if let Some(v) = env_nonempty(env_key) {
        return v;
    }
    if let Some(v) = file.get(cfg_key)
        && !v.is_null()
        && v.as_str() != Some("")
        && let Some(s) = value_to_string(v)
    {
        return s;
    }
    default.to_string()
}

fn has_unsafe_chars(s: &str) -> bool {
    s.chars().any(|c| matches!(c, '\0' | '\r' | '\n' | '"'))
}

fn has_dotdot_component(p: &str) -> bool {
    p.split(['/', '\\']).any(|part| part == "..")
}

fn is_safe_name(s: &str) -> bool {
    !s.is_empty()
        && s.chars()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | '-'))
        && s != "."
        && s != ".."
        && !s.contains("..")
}

fn is_safe_reldir(s: &str) -> bool {
    !s.is_empty()
        && s.chars()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | '/' | '\\' | '-'))
}

pub fn validate_config(cfg: &mut Config) -> Result<(), String> {
    if !(1..=65535).contains(&cfg.gui_port) {
        return Err(format!("Port out of range for gui_port: {}", cfg.gui_port));
    }
    for (field, val) in [
        ("task_name", &cfg.task_name),
        ("exe_name", &cfg.exe_name),
        ("token_name", &cfg.token_name),
    ] {
        if !is_safe_name(val) {
            return Err(format!("Unsafe {field}: {}", py_repr(val)));
        }
    }
    if cfg.local {
        let ldir = cfg.local_dir.trim();
        if ldir.is_empty() || has_unsafe_chars(ldir) || has_dotdot_component(ldir) {
            return Err(format!("Unsafe local_dir: {}", py_repr(&cfg.local_dir)));
        }
        let tfile = cfg.token_file.trim();
        if !tfile.is_empty() && (has_unsafe_chars(tfile) || has_dotdot_component(tfile)) {
            return Err(format!("Unsafe token_file: {}", py_repr(&cfg.token_file)));
        }
    } else {
        if cfg.host.is_empty() || cfg.host.starts_with('-') {
            return Err(format!("Invalid SSH host: {}", py_repr(&cfg.host)));
        }
        if !(1..=65535).contains(&cfg.ssh_port) {
            return Err(format!("Port out of range for ssh_port: {}", cfg.ssh_port));
        }
        let rd = &cfg.remote_dir;
        if !is_safe_reldir(rd) || rd.contains("..") || rd.starts_with('/') || rd.starts_with('\\') {
            return Err(format!("Unsafe remote_dir: {}", py_repr(rd)));
        }
    }
    Ok(())
}

/// Read the JSON config file: a BOM is tolerated, a parse failure is a warning, a non-object is an error.
fn read_config_file(path: &Path) -> Result<Map<String, Value>, String> {
    let bytes = match std::fs::read(path) {
        Ok(b) => b,
        Err(_) => return Ok(Map::new()),
    };
    let text = String::from_utf8_lossy(&bytes);
    let text = text.strip_prefix('\u{feff}').unwrap_or(&text);
    match serde_json::from_str::<Value>(text) {
        Ok(Value::Object(m)) => Ok(m),
        Ok(_) => Err(format!(
            "Config file {} must contain a JSON object",
            path.display()
        )),
        Err(e) => {
            eprintln!("warning: failed to parse {}: {e}", path.display());
            Ok(Map::new())
        }
    }
}

pub fn load_config(o: &Overrides) -> Result<Config, String> {
    let cfg_path = if o.config.is_empty() {
        default_config_path()
    } else {
        PathBuf::from(&o.config)
    };
    let file = read_config_file(&cfg_path)?;

    let is_local = match o.local {
        Some(v) => v,
        None => match env_nonempty("WIN_SSH_GUI_LOCAL") {
            Some(v) => parse_bool_str(Some(&v), false),
            None => match file.get("local") {
                Some(v) if !v.is_null() => parse_bool(Some(v), false),
                _ => false,
            },
        },
    };
    let auto_init = match o.auto_init {
        Some(v) => v,
        None => match env_nonempty("WIN_SSH_GUI_AUTO_INIT") {
            Some(v) => parse_bool_str(Some(&v), false),
            None => parse_bool(file.get("auto_init"), false),
        },
    };
    let allow_v1_fallback = match o.allow_v1_fallback {
        Some(v) => v,
        None => match env_nonempty("WIN_SSH_GUI_ALLOW_V1_FALLBACK") {
            Some(v) => parse_bool_str(Some(&v), false),
            None => match env_nonempty("WIN_SSH_GUI_LEGACY_AUTH") {
                Some(v) => parse_bool_str(Some(&v), false),
                None => match file.get("allow_v1_fallback") {
                    Some(v) if !v.is_null() => parse_bool(Some(v), false),
                    _ => false,
                },
            },
        },
    };

    let gui_port_raw = pick(
        &o.gui_port.map(|i| i.to_string()).unwrap_or_default(),
        "WIN_SSH_GUI_PORT",
        &file,
        "gui_port",
        "18799",
    );
    let gui_port: i64 = gui_port_raw
        .trim()
        .parse()
        .map_err(|_| format!("invalid literal for int() with base 10: {gui_port_raw:?}"))?;
    let host = pick(&o.host, "WIN_SSH_GUI_HOST", &file, "host", "user@127.0.0.1");
    let ssh_port = pick(&o.ssh_port, "WIN_SSH_GUI_SSH_PORT", &file, "ssh_port", "22");
    let remote_dir = pick(
        &o.remote_dir,
        "WIN_SSH_GUI_REMOTE_DIR",
        &file,
        "remote_dir",
        ".ssh",
    );
    let token_name = pick(
        &o.token_name,
        "WIN_SSH_GUI_TOKEN_NAME",
        &file,
        "token_name",
        "win-ssh-gui.token",
    );
    let explicit_token_cache = pick(
        &o.token_cache,
        "WIN_SSH_GUI_TOKEN_CACHE",
        &file,
        "token_cache",
        "",
    );
    let token_cache = if explicit_token_cache.is_empty() {
        default_token_cache_path(
            &host,
            ssh_port.parse().unwrap_or(0),
            gui_port.clamp(0, 65535) as u16,
            &remote_dir,
            &token_name,
        )
    } else {
        explicit_token_cache
    };

    let ssh_port: i64 = ssh_port
        .trim()
        .parse()
        .map_err(|_| format!("invalid literal for int() with base 10: {ssh_port:?}"))?;
    let gui_port: i64 = gui_port;

    let mut cfg = Config {
        local: is_local,
        auto_init,
        allow_v1_fallback,
        local_dir: pick(
            &o.local_dir,
            "WIN_SSH_GUI_LOCAL_DIR",
            &file,
            "local_dir",
            &default_local_dir(),
        ),
        token_file: pick(
            &o.token_file,
            "WIN_SSH_GUI_TOKEN_FILE",
            &file,
            "token_file",
            "",
        ),
        host,
        ssh_port: ssh_port.clamp(0, 65536) as u16,
        key: pick(&o.key, "WIN_SSH_GUI_KEY", &file, "key", ""),
        gui_port: gui_port.clamp(0, 65536) as u16,
        task_name: pick(
            &o.task_name,
            "WIN_SSH_GUI_TASK",
            &file,
            "task_name",
            "WinSshGui",
        ),
        remote_dir,
        exe_name: pick(
            &o.exe_name,
            "WIN_SSH_GUI_EXE_NAME",
            &file,
            "exe_name",
            "win-ssh-gui.exe",
        ),
        token_name,
        token_cache,
        control_persist: pick(
            "",
            "WIN_SSH_GUI_CONTROL_PERSIST",
            &file,
            "control_persist",
            "120",
        ),
    };
    // Port range errors must quote the original value, not the clamped one.
    if !(1..=65535).contains(&gui_port) {
        return Err(format!("Port out of range for gui_port: {gui_port}"));
    }
    if !is_local && !(1..=65535).contains(&ssh_port) {
        return Err(format!("Port out of range for ssh_port: {ssh_port}"));
    }
    validate_config(&mut cfg)?;
    Ok(cfg)
}

/// `sha256` and `hex` live here so config and the HMAC client share one tiny implementation.
pub fn sha256(data: &[u8]) -> [u8; 32] {
    use sha2::{Digest, Sha256};
    let mut h = Sha256::new();
    h.update(data);
    h.finalize().into()
}

pub fn hex(bytes: &[u8], len: usize) -> String {
    const DIGITS: &[u8; 16] = b"0123456789abcdef";
    let mut s = String::with_capacity(bytes.len() * 2);
    for b in bytes {
        s.push(DIGITS[(b >> 4) as usize] as char);
        s.push(DIGITS[(b & 0xf) as usize] as char);
    }
    s.truncate(len);
    s
}

pub fn unhex(s: &str) -> Option<Vec<u8>> {
    if !s.len().is_multiple_of(2) {
        return None;
    }
    (0..s.len() / 2)
        .map(|i| u8::from_str_radix(&s[i * 2..i * 2 + 2], 16).ok())
        .collect()
}

/// `parse_rect_arg`: `[x, y, w, h]` (JSON) or `x,y,w,h`, width and height must be positive.
pub fn parse_rect_arg(raw: &str, name: &str) -> Result<Vec<i64>, String> {
    let s = raw.trim();
    if s.is_empty() {
        return Ok(vec![]);
    }
    let nums: Vec<i64> = if s.starts_with('[') {
        let v: Vec<Value> = serde_json::from_str(s).map_err(|e| e.to_string())?;
        v.iter().map(value_to_i64).collect::<Result<_, _>>()?
    } else {
        let parts: Vec<&str> = s.split(',').map(str::trim).collect();
        if parts.len() != 4 {
            return Err(format!("{name} must be 'x,y,width,height'"));
        }
        parts
            .iter()
            .map(|p| {
                p.parse::<i64>()
                    .map_err(|_| format!("invalid literal for int() with base 10: {}", py_repr(p)))
            })
            .collect::<Result<_, _>>()?
    };
    if nums.len() != 4 {
        return Err(format!("{name} must be [x, y, width, height]"));
    }
    if nums[2] <= 0 || nums[3] <= 0 {
        return Err(format!("{name} width and height must be positive"));
    }
    Ok(nums)
}

fn value_to_i64(v: &Value) -> Result<i64, String> {
    // Python: `int(v)` on the parsed JSON element, so the message quotes the element's own repr.
    let text = match v {
        Value::String(s) => s.clone(),
        other => other.to_string(),
    };
    v.as_i64()
        .ok_or_else(|| format!("invalid literal for int() with base 10: {}", py_repr(&text)))
}
