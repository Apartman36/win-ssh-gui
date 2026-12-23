//! `win-ssh-gui` — the CLI. Mirrors `build_parser()` / `main()` of the Python script: the same
//! 18 subcommands, the same payload fields, the same exit codes (0 ok, 1 listener error, 2 usage).

use std::path::PathBuf;
use std::process::ExitCode;

use clap::{ArgAction, Parser, Subcommand, ValueEnum};
use serde_json::{Value, json};
use win_ssh_gui::client::Client;
use win_ssh_gui::commands::{self, calc_action_timeout, estimate_batch_timeout};
use win_ssh_gui::config::{Config, Overrides, parse_rect_arg};

#[derive(Parser)]
#[command(
    name = "win-ssh-gui",
    version,
    about = "Lightweight native Windows GUI automation (local or over SSH)",
    // argparse's `parents=[shared]`: connection flags are accepted before or after the subcommand,
    // and the last occurrence wins.
    args_override_self = true
)]
struct Cli {
    /// Direct loopback TCP mode on Windows (zero SSH; or set WIN_SSH_GUI_LOCAL=1)
    #[arg(long, global = true, action = ArgAction::Set, num_args = 0..=1, require_equals = true, default_missing_value = "true")]
    local: Option<bool>,

    /// Local install dir in --local mode (default %LOCALAPPDATA%\win-ssh-gui)
    #[arg(long, global = true)]
    local_dir: Option<String>,

    /// Explicit local token file path in --local mode
    #[arg(long, global = true)]
    token_file: Option<String>,

    /// Explicitly allow legacy v1 plaintext token fallback (unsafe; default off; or set WIN_SSH_GUI_ALLOW_V1_FALLBACK=1)
    #[arg(long, global = true, action = ArgAction::Set, num_args = 0..=1, require_equals = true, default_missing_value = "true")]
    allow_v1_fallback: Option<bool>,

    /// Path to JSON config (default ~/.config/win-ssh-gui/config.json)
    #[arg(long, global = true)]
    config: Option<String>,

    /// SSH target, e.g. user@127.0.0.1
    #[arg(long, global = true)]
    host: Option<String>,

    /// SSH port (default 22)
    #[arg(long, global = true)]
    ssh_port: Option<String>,

    /// SSH private key path
    #[arg(long, global = true)]
    key: Option<String>,

    /// Loopback listener port on Windows (default 18799)
    #[arg(long, global = true)]
    gui_port: Option<i64>,

    /// Windows Scheduled Task name (default WinSshGui)
    #[arg(long, global = true)]
    task_name: Option<String>,

    /// Remote dir under %USERPROFILE% (default .ssh)
    #[arg(long, global = true)]
    remote_dir: Option<String>,

    /// Listener executable name (default win-ssh-gui.exe)
    #[arg(long, global = true)]
    exe_name: Option<String>,

    /// Token filename (default win-ssh-gui.token)
    #[arg(long, global = true)]
    token_name: Option<String>,

    /// Local cached token path (SSH mode)
    #[arg(long, global = true)]
    token_cache: Option<String>,

    #[command(subcommand)]
    cmd: Cmd,
}

impl Cli {
    fn overrides(&self) -> Overrides {
        let s = |v: &Option<String>| v.clone().unwrap_or_default();
        Overrides {
            config: s(&self.config),
            local: self.local,
            auto_init: None,
            allow_v1_fallback: self.allow_v1_fallback,
            local_dir: s(&self.local_dir),
            token_file: s(&self.token_file),
            host: s(&self.host),
            ssh_port: s(&self.ssh_port),
            key: s(&self.key),
            gui_port: self.gui_port,
            task_name: s(&self.task_name),
            remote_dir: s(&self.remote_dir),
            exe_name: s(&self.exe_name),
            token_name: s(&self.token_name),
            token_cache: s(&self.token_cache),
        }
    }
}

/// Shared flag groups (the `add_*_args` helpers).
#[derive(clap::Args, Default)]
struct GuardArgs {
    /// Fail closed (stale_layout) if monitor/DPI layout_hash changed since screenshot
    #[arg(long, default_value_t = String::new())]
    expect_layout: String,

    /// Fail closed (inactive_session) if agent session is not the active Windows console
    #[arg(long)]
    require_active_console: bool,
}

#[derive(clap::Args, Default)]
struct ExpectTargetArgs {
    /// Fail closed (wrong_target) if target window process does not match
    #[arg(long, default_value_t = String::new())]
    expect_process: String,

    /// Fail closed (wrong_target) if target window PID does not match
    #[arg(long, default_value_t = 0)]
    expect_pid: i64,

    /// Fail closed (wrong_target) if target window HWND does not match
    #[arg(long, default_value_t = 0)]
    expect_hwnd: i64,
}

#[derive(clap::Args, Default)]
struct WindowSelectorArgs {
    /// Match exact window process name (case-insensitive, optional .exe)
    #[arg(long, default_value_t = String::new())]
    process: String,

    /// Match window title with case-insensitive regex (200 ms timeout)
    #[arg(long, default_value_t = String::new())]
    title_regex: String,

    /// Exclude windows whose title contains substring (case-insensitive)
    #[arg(long, default_value_t = String::new())]
    exclude_title: String,

    /// Match exact top-level window HWND
    #[arg(long, default_value_t = 0)]
    hwnd: i64,
}

#[derive(clap::Args, Default)]
struct PostShotArgs {
    /// Save post-action screenshot to this path
    #[arg(long, default_value_t = String::new())]
    shot: String,

    /// Use PNG for post-action screenshot
    #[arg(long)]
    png: bool,

    /// JPEG quality for post-action screenshot
    #[arg(long, default_value_t = 82)]
    quality: i64,

    /// Downscale post-action screenshot to max width in px
    #[arg(long, default_value_t = 0)]
    max_width: i64,

    /// Overlay Set-of-Marks UIA badges on post-action screenshot
    #[arg(long)]
    shot_annotate: bool,
}

#[derive(ValueEnum, Clone)]
enum FocusState {
    Focus,
    Maximize,
    Minimize,
    Restore,
    Close,
}

#[derive(ValueEnum, Clone)]
enum ClipMode {
    Get,
    Set,
}

#[derive(ValueEnum, Clone)]
enum McpClient {
    Antigravity,
    Claude,
    Codex,
    Cursor,
    Json,
}

fn default_shot_output() -> PathBuf {
    std::env::temp_dir().join("win-ssh-gui-shot.jpg")
}

#[derive(Subcommand)]
enum Cmd {
    /// Compile C# listener with csc.exe (locally with --local or remotely over SSH), register AtLogOn task, and verify
    Init {
        #[arg(long, default_value_t = String::new())]
        /// Path to win-ssh-gui.cs
        source: String,
        /// Skip AtLogOn Scheduled Task registration in --local mode
        #[arg(long)]
        no_task: bool,
    },

    /// Diagnose local or SSH setup, csc.exe, token, and listener health
    Doctor,

    /// Print copy-paste MCP config snippet (read-only)
    McpConfig {
        #[arg(long, value_enum, default_value_t = McpClient::Json)]
        client: McpClient,
    },

    /// Check listener version, PID, and RAM usage
    Ping,

    /// Check lock status, screen info, monitors, and top windows
    Status,

    /// Capture DPI-aware screenshot (JPEG default)
    #[command(allow_negative_numbers = true)]
    Shot {
        #[arg(short = 'o', long = "output")]
        output: Option<PathBuf>,
        #[arg(long)]
        png: bool,
        #[arg(long, default_value_t = 82)]
        quality: i64,
        #[arg(long, default_value_t = -1)]
        monitor: i64,
        #[arg(long)]
        virtual_screen: bool,
        /// Capture only the foreground window bounds
        #[arg(long)]
        active_window: bool,
        /// Capture a background/occluded window by process/title substring via PrintWindow (no focus change)
        #[arg(long, default_value_t = String::new())]
        window: String,
        #[command(flatten)]
        win_sel: WindowSelectorArgs,
        /// Capture explicit physical rect 'x,y,width,height'
        #[arg(long, default_value_t = String::new())]
        region: String,
        /// Downscale screenshot to max width in px (e.g. 1280 for faster LLM vision; 0 = native)
        #[arg(long, default_value_t = 0)]
        max_width: i64,
        /// Overlay high-contrast Set-of-Marks UIA badges [1..N] and return clickable element indices
        #[arg(long)]
        annotate: bool,
        #[arg(long, default_value_t = 60)]
        /// Max UIA elements to annotate (default 60)
        annotate_max: i64,
        /// Skip encoding if frame_hash matches this previous 16-hex hash
        #[arg(long, default_value_t = String::new())]
        if_changed_from: String,
    },

    /// Dump Windows UI Automation tree of foreground window
    Uia {
        #[arg(long, default_value_t = 60)]
        max: i64,
        #[arg(long, default_value_t = 8)]
        depth: i64,
        /// Wall-clock UIA walk budget in ms (200..10000)
        #[arg(long, default_value_t = 2500)]
        timeout_ms: i64,
    },

    /// Wait for window, active window, UIA text, or frame change within bounded timeout
    #[command(allow_negative_numbers = true)]
    WaitFor {
        /// Wait until any visible window title/process matches substring
        #[arg(long, default_value_t = String::new())]
        window_title: String,
        /// Wait until foreground window title/process matches substring
        #[arg(long, default_value_t = String::new())]
        active_window: String,
        #[command(flatten)]
        win_sel: WindowSelectorArgs,
        /// Wait until foreground UIA tree contains matching element
        #[arg(long, default_value_t = String::new())]
        uia_text: String,
        /// Optional UIA role filter when using --uia-text
        #[arg(long, default_value_t = String::new())]
        role: String,
        /// Wait until screen luma frame_hash changes
        #[arg(long)]
        frame_change: bool,
        /// Optional baseline frame_hash for --frame-change
        #[arg(long, default_value_t = String::new())]
        from_frame_hash: String,
        #[arg(long, default_value_t = -1)]
        monitor: i64,
        #[arg(long)]
        virtual_screen: bool,
        #[arg(long)]
        capture_active_window: bool,
        /// Optional capture rect 'x,y,width,height' for --frame-change
        #[arg(long, default_value_t = String::new())]
        region: String,
        /// Wait timeout in ms (200..30000)
        #[arg(long, default_value_t = 5000)]
        timeout_ms: i64,
        /// Poll interval in ms (50..2000)
        #[arg(long, default_value_t = 200)]
        poll_ms: i64,
        #[command(flatten)]
        post_shot: PostShotArgs,
    },

    /// Focus or manage a window by query or structured selector
    #[command(allow_negative_numbers = true)]
    Focus {
        /// Optional case-insensitive process name or title substring
        query: Option<String>,
        #[command(flatten)]
        win_sel: WindowSelectorArgs,
        #[arg(long, value_enum, default_value_t = FocusState::Focus)]
        state: FocusState,
        /// Optional move/resize physical rect 'x,y,width,height'
        #[arg(long, default_value_t = String::new())]
        rect: String,
        #[command(flatten)]
        post_shot: PostShotArgs,
        #[command(flatten)]
        guard: GuardArgs,
    },

    /// Click at physical (x, y) or annotated --uia-index via SendInput
    #[command(allow_negative_numbers = true)]
    Click {
        x: Option<i64>,
        y: Option<i64>,
        /// Click annotated element [N] from shot --annotate
        #[arg(long, default_value_t = 0)]
        uia_index: i64,
        /// Optional annotation_id guard from shot --annotate
        #[arg(long, default_value_t = String::new())]
        annotation_id: String,
        #[arg(long)]
        right: bool,
        #[arg(long)]
        double: bool,
        /// Middle mouse button click
        #[arg(long)]
        middle: bool,
        #[command(flatten)]
        expect: ExpectTargetArgs,
        #[arg(long, default_value_t = 350)]
        wait_ms: i64,
        #[command(flatten)]
        post_shot: PostShotArgs,
        #[command(flatten)]
        guard: GuardArgs,
    },

    /// Find element by name/id in foreground UIA tree and click its center
    #[command(allow_negative_numbers = true)]
    ClickUia {
        /// Case-insensitive substring matching element name or AutomationId
        query: String,
        /// Optional UIA role filter (e.g. Button, Edit, MenuItem)
        #[arg(long, default_value_t = String::new())]
        role: String,
        #[arg(long)]
        right: bool,
        #[arg(long)]
        double: bool,
        #[arg(long)]
        middle: bool,
        #[command(flatten)]
        expect: ExpectTargetArgs,
        #[arg(long, default_value_t = 350)]
        wait_ms: i64,
        #[arg(long, default_value_t = 80)]
        max: i64,
        #[arg(long, default_value_t = 8)]
        depth: i64,
        /// Wall-clock UIA walk budget in ms (200..10000)
        #[arg(long, default_value_t = 2500)]
        timeout_ms: i64,
        #[command(flatten)]
        post_shot: PostShotArgs,
        #[command(flatten)]
        guard: GuardArgs,
    },

    /// Drag mouse smoothly from (x1, y1) to (x2, y2)
    #[command(allow_negative_numbers = true)]
    Drag {
        x1: i64,
        y1: i64,
        x2: i64,
        y2: i64,
        #[arg(long, default_value_t = 12)]
        steps: i64,
        #[arg(long, default_value_t = 15)]
        step_ms: i64,
        #[arg(long)]
        right: bool,
        #[command(flatten)]
        expect: ExpectTargetArgs,
        #[arg(long, default_value_t = 250)]
        wait_ms: i64,
        #[command(flatten)]
        post_shot: PostShotArgs,
        #[command(flatten)]
        guard: GuardArgs,
    },

    /// Scroll mouse wheel vertically and/or horizontally at (x, y)
    #[command(allow_negative_numbers = true)]
    Scroll {
        x: i64,
        y: i64,
        /// Vertical wheel delta (positive=up, negative=down)
        delta: Option<i64>,
        /// Horizontal wheel delta (positive=right, negative=left)
        #[arg(long, default_value_t = 0)]
        delta_x: i64,
        #[command(flatten)]
        expect: ExpectTargetArgs,
        #[arg(long, default_value_t = 300)]
        wait_ms: i64,
        #[command(flatten)]
        post_shot: PostShotArgs,
        #[command(flatten)]
        guard: GuardArgs,
    },

    /// Type Unicode text via batched SendInput (layout-independent) or fast clipboard paste
    #[command(allow_negative_numbers = true)]
    Type {
        /// Unicode text to type (omit when using --text-file)
        text: Option<String>,
        /// Read Unicode text from file path or '-' for stdin (keeps secrets out of argv/ps)
        #[arg(long, default_value_t = String::new())]
        text_file: String,
        /// Click annotated element [N] first before typing
        #[arg(long, default_value_t = 0)]
        uia_index: i64,
        /// Optional annotation_id guard from shot --annotate
        #[arg(long, default_value_t = String::new())]
        annotation_id: String,
        /// Select all (Ctrl+A) and delete before typing
        #[arg(long)]
        clear: bool,
        /// Use Unicode clipboard + Ctrl+V (preserves previous multi-format clipboard)
        #[arg(long)]
        paste: bool,
        /// Wait before restoring clipboard after Ctrl+V (50..1000 ms)
        #[arg(long, default_value_t = 150)]
        paste_delay_ms: i64,
        /// Press Enter after typing
        #[arg(long)]
        press_enter: bool,
        #[command(flatten)]
        expect: ExpectTargetArgs,
        #[arg(long, default_value_t = 150)]
        wait_ms: i64,
        #[command(flatten)]
        post_shot: PostShotArgs,
        #[command(flatten)]
        guard: GuardArgs,
    },

    /// Press key or hotkey combo (e.g. Esc, Enter, Ctrl+K)
    #[command(allow_negative_numbers = true)]
    Key {
        combo: String,
        #[command(flatten)]
        expect: ExpectTargetArgs,
        #[arg(long, default_value_t = 200)]
        wait_ms: i64,
        #[command(flatten)]
        post_shot: PostShotArgs,
        #[command(flatten)]
        guard: GuardArgs,
    },

    /// Read or write Windows clipboard (Unicode)
    Clipboard {
        #[arg(value_enum)]
        mode: ClipMode,
        text: Option<String>,
        /// Read clipboard text for 'set' from file path or '-' for stdin (keeps secrets out of argv/ps)
        #[arg(long, default_value_t = String::new())]
        text_file: String,
        #[command(flatten)]
        guard: GuardArgs,
    },

    /// Run JSON array of steps in a single round-trip with auto-timeout
    #[command(allow_negative_numbers = true)]
    Batch {
        steps_json: String,
        #[command(flatten)]
        expect: ExpectTargetArgs,
        #[command(flatten)]
        post_shot: PostShotArgs,
        #[command(flatten)]
        guard: GuardArgs,
    },

    /// Stop background listener on Windows
    Shutdown,
}

fn usage_error(msg: &str) -> (ExitCode, String) {
    (
        ExitCode::from(2),
        serde_json::to_string_pretty(&json!({"ok": false, "error": msg})).unwrap(),
    )
}

fn arg_error(msg: &str) -> (ExitCode, String) {
    (
        ExitCode::from(2),
        serde_json::to_string_pretty(
            &json!({"ok": false, "error_code": "invalid_argument", "error": msg}),
        )
        .unwrap(),
    )
}

fn apply_expect_target(payload: &mut Value, e: &ExpectTargetArgs) -> Result<(), String> {
    let exp_proc = e.expect_process.trim();
    if e.expect_pid < 0 || e.expect_hwnd < 0 {
        return Err("expect-pid and expect-hwnd must be >= 0".into());
    }
    if !exp_proc.is_empty() {
        payload["expect_process"] = json!(exp_proc);
    }
    if e.expect_pid > 0 {
        payload["expect_pid"] = json!(e.expect_pid);
    }
    if e.expect_hwnd > 0 {
        payload["expect_hwnd"] = json!(e.expect_hwnd);
    }
    Ok(())
}

/// (has a positive selector)
fn apply_window_selector(payload: &mut Value, w: &WindowSelectorArgs) -> Result<bool, String> {
    let proc = w.process.trim();
    let title_rx = w.title_regex.trim();
    let excl = w.exclude_title.trim();
    if w.hwnd < 0 {
        return Err("hwnd must be >= 0".into());
    }
    if !proc.is_empty() {
        payload["process"] = json!(proc);
    }
    if !title_rx.is_empty() {
        payload["title_regex"] = json!(title_rx);
    }
    if !excl.is_empty() {
        payload["exclude_title"] = json!(excl);
    }
    if w.hwnd > 0 {
        payload["hwnd"] = json!(w.hwnd);
    }
    Ok(!proc.is_empty() || !title_rx.is_empty() || w.hwnd > 0)
}

fn apply_post_shot(payload: &mut Value, p: &PostShotArgs, fmt: &str) {
    if p.shot.is_empty() {
        return;
    }
    payload["want_shot"] = json!(true);
    payload["format"] = json!(fmt);
    if p.quality != 82 {
        payload["quality"] = json!(p.quality);
    }
    if p.max_width > 0 {
        payload["max_width"] = json!(p.max_width);
    }
    if p.shot_annotate {
        payload["annotate"] = json!(true);
    }
}

fn apply_guard(payload: &mut Value, g: &GuardArgs) {
    commands::apply_guard_fields(payload, &g.expect_layout, g.require_active_console);
}

fn text_from_arg(
    text: Option<String>,
    text_file: &str,
    what: &str,
) -> Result<String, (ExitCode, String)> {
    if !text_file.is_empty() && text.is_some() {
        return Err(arg_error(
            "Cannot specify both positional text and --text-file",
        ));
    }
    if !text_file.is_empty() {
        return commands::read_text_file_arg(text_file)
            .map_err(|e| arg_error(&format!("Failed to read --text-file: {e}")));
    }
    text.ok_or_else(|| arg_error(&format!("{what} requires text argument or --text-file")))
}

fn main() -> ExitCode {
    let cli = Cli::parse();
    let (code, out) = run(cli);
    println!("{out}");
    code
}

fn run(cli: Cli) -> (ExitCode, String) {
    let cfg: Config = match win_ssh_gui::config::load_config(&cli.overrides()) {
        Ok(c) => c,
        Err(e) => return usage_error(&e),
    };
    let pretty = |v: &Value| serde_json::to_string_pretty(v).unwrap();
    let mut client = Client::new();

    match cli.cmd {
        Cmd::Init { source, no_task } => {
            return match commands::cmd_init(&cfg, &mut client, &source, no_task) {
                Ok((rc, out)) => (ExitCode::from(rc as u8), out),
                Err(e) => (ExitCode::from(1), pretty(&json!({"ok": false, "error": e}))),
            };
        }
        Cmd::Doctor => {
            let (rc, out) = commands::cmd_doctor(&cfg, &mut client);
            return (ExitCode::from(rc as u8), out);
        }
        Cmd::McpConfig { client } => {
            let name = match client {
                McpClient::Antigravity => "antigravity",
                McpClient::Claude => "claude",
                McpClient::Codex => "codex",
                McpClient::Cursor => "cursor",
                McpClient::Json => "json",
            };
            return (ExitCode::from(0), commands::cmd_mcp_config(&cfg, name));
        }
        _ => {}
    }

    let png = match &cli.cmd {
        Cmd::Shot { png, .. }
        | Cmd::Focus {
            post_shot: PostShotArgs { png, .. },
            ..
        } => *png,
        Cmd::WaitFor {
            post_shot: PostShotArgs { png, .. },
            ..
        } => *png,
        Cmd::Click {
            post_shot: PostShotArgs { png, .. },
            ..
        }
        | Cmd::ClickUia {
            post_shot: PostShotArgs { png, .. },
            ..
        }
        | Cmd::Drag {
            post_shot: PostShotArgs { png, .. },
            ..
        }
        | Cmd::Scroll {
            post_shot: PostShotArgs { png, .. },
            ..
        }
        | Cmd::Type {
            post_shot: PostShotArgs { png, .. },
            ..
        }
        | Cmd::Key {
            post_shot: PostShotArgs { png, .. },
            ..
        }
        | Cmd::Batch {
            post_shot: PostShotArgs { png, .. },
            ..
        } => *png,
        _ => false,
    };
    let fmt = if png { "png" } else { "jpeg" };
    let mut timeout: f64 = 20.0;
    let mut shot_dest: Option<PathBuf> = None;

    let payload: Value = match cli.cmd {
        Cmd::Ping => json!({"action": "ping"}),
        Cmd::Status => json!({"action": "status"}),
        Cmd::Shutdown => json!({"action": "shutdown"}),
        Cmd::Shot {
            output,
            quality,
            monitor,
            virtual_screen,
            active_window,
            window,
            win_sel,
            region,
            max_width,
            annotate,
            annotate_max,
            if_changed_from,
            ..
        } => {
            let mut p = json!({"action": "shot", "format": fmt, "quality": quality, "monitor": monitor, "virtual_screen": virtual_screen, "max_width": max_width});
            if active_window {
                p["active_window"] = json!(true);
            }
            if !window.is_empty() {
                p["window"] = json!(window);
            }
            let has_win_sel = match apply_window_selector(&mut p, &win_sel) {
                Ok(v) => v,
                Err(e) => return arg_error(&e),
            };
            if (window.is_empty() && !has_win_sel) && !win_sel.exclude_title.trim().is_empty() {
                return arg_error(
                    "--exclude-title requires --window, --process, --title-regex, or --hwnd",
                );
            }
            if annotate {
                p["annotate"] = json!(true);
                p["annotate_max"] = json!(annotate_max);
            }
            if !if_changed_from.is_empty() {
                p["if_changed_from"] = json!(if_changed_from);
            }
            if !region.is_empty() {
                match parse_rect_arg(&region, "region") {
                    Ok(r) => p["region"] = json!(r),
                    Err(e) => return usage_error(&e),
                }
            }
            shot_dest = Some(output.unwrap_or_else(default_shot_output));
            p
        }
        Cmd::Uia {
            max,
            depth,
            timeout_ms,
        } => {
            timeout = calc_action_timeout(0, 10000.min(200.max(timeout_ms)) + 500) as f64;
            json!({"action": "uia", "max": max, "depth": depth, "timeout_ms": timeout_ms})
        }
        Cmd::WaitFor {
            window_title,
            active_window,
            win_sel,
            uia_text,
            role,
            frame_change,
            from_frame_hash,
            monitor,
            virtual_screen,
            capture_active_window,
            region,
            timeout_ms,
            poll_ms,
            post_shot,
        } => {
            let mut p = json!({"action": "wait_for", "timeout_ms": timeout_ms, "poll_ms": poll_ms});
            if !window_title.is_empty() {
                p["window_title"] = json!(window_title);
            }
            if !active_window.is_empty() {
                p["active_window"] = json!(active_window);
            }
            if let Err(e) = apply_window_selector(&mut p, &win_sel) {
                return arg_error(&e);
            }
            if !uia_text.is_empty() {
                p["uia_text"] = json!(uia_text);
                if !role.is_empty() {
                    p["role"] = json!(role);
                }
            }
            if frame_change {
                p["frame_change"] = json!(true);
                p["monitor"] = json!(monitor);
                if !from_frame_hash.is_empty() {
                    p["from_frame_hash"] = json!(from_frame_hash);
                }
                if post_shot.max_width > 0 {
                    p["max_width"] = json!(post_shot.max_width);
                }
                if virtual_screen {
                    p["virtual_screen"] = json!(true);
                }
                if capture_active_window {
                    p["capture_active_window"] = json!(true);
                }
                if !region.is_empty() {
                    match parse_rect_arg(&region, "region") {
                        Ok(r) => p["region"] = json!(r),
                        Err(e) => return usage_error(&e),
                    }
                }
            }
            apply_post_shot(&mut p, &post_shot, fmt);
            timeout = (20.max(30000.min(200.max(timeout_ms)) / 1000 + 15)) as f64;
            if !post_shot.shot.is_empty() {
                shot_dest = Some(PathBuf::from(&post_shot.shot));
            }
            p
        }
        Cmd::Focus {
            query,
            win_sel,
            state,
            rect,
            post_shot,
            guard,
        } => {
            let mut p = json!({"action": "focus"});
            let q = query.unwrap_or_default();
            if !q.trim().is_empty() {
                p["query"] = json!(q.trim());
            }
            let has_sel = match apply_window_selector(&mut p, &win_sel) {
                Ok(v) => v,
                Err(e) => return arg_error(&e),
            };
            if q.trim().is_empty() && !has_sel {
                return arg_error("focus requires query, --process, --title-regex, or --hwnd");
            }
            if let Some(st) = match state {
                FocusState::Focus => None,
                FocusState::Maximize => Some("maximize"),
                FocusState::Minimize => Some("minimize"),
                FocusState::Restore => Some("restore"),
                FocusState::Close => Some("close"),
            } {
                p["state"] = json!(st);
            }
            if !rect.is_empty() {
                match parse_rect_arg(&rect, "rect") {
                    Ok(r) => p["rect"] = json!(r),
                    Err(e) => return usage_error(&e),
                }
            }
            apply_post_shot(&mut p, &post_shot, fmt);
            apply_guard(&mut p, &guard);
            if !post_shot.shot.is_empty() {
                shot_dest = Some(PathBuf::from(&post_shot.shot));
            }
            p
        }
        Cmd::Click {
            x,
            y,
            uia_index,
            annotation_id,
            right,
            double,
            middle,
            expect,
            wait_ms,
            post_shot,
            guard,
        } => {
            let mut p = if uia_index > 0 {
                let mut p = json!({"action": "click", "uia_index": uia_index, "right": right, "double": double, "wait_ms": wait_ms, "want_shot": !post_shot.shot.is_empty(), "format": fmt});
                if middle {
                    p["middle"] = json!(true);
                }
                if !annotation_id.is_empty() {
                    p["annotation_id"] = json!(annotation_id);
                }
                p
            } else {
                let (Some(x), Some(y)) = (x, y) else {
                    return usage_error("click requires x y coordinates or --uia-index");
                };
                let mut p = json!({"action": "click", "x": x, "y": y, "right": right, "double": double, "wait_ms": wait_ms, "want_shot": !post_shot.shot.is_empty(), "format": fmt});
                if middle {
                    p["middle"] = json!(true);
                }
                p
            };
            if let Err(e) = apply_expect_target(&mut p, &expect) {
                return arg_error(&e);
            }
            apply_post_shot(&mut p, &post_shot, fmt);
            apply_guard(&mut p, &guard);
            timeout = calc_action_timeout(wait_ms, 0) as f64;
            if !post_shot.shot.is_empty() {
                shot_dest = Some(PathBuf::from(&post_shot.shot));
            }
            p
        }
        Cmd::ClickUia {
            query,
            role,
            right,
            double,
            middle,
            expect,
            wait_ms,
            max,
            depth,
            timeout_ms,
            post_shot,
            guard,
        } => {
            let params = commands::ClickUiaParams {
                query,
                role,
                right,
                double,
                middle,
                expect_process: expect.expect_process,
                expect_pid: expect.expect_pid,
                expect_hwnd: expect.expect_hwnd,
                wait_ms,
                max_items: max,
                depth,
                timeout_ms,
                want_shot: !post_shot.shot.is_empty(),
                fmt: fmt.to_string(),
                quality: post_shot.quality,
                max_width: post_shot.max_width,
                shot_active_window: false,
                shot_annotate: post_shot.shot_annotate,
                expected_layout_hash: guard.expect_layout,
                require_active_console: guard.require_active_console,
                timeout: None,
            };
            if params.expect_pid < 0 || params.expect_hwnd < 0 {
                return arg_error("expect-pid and expect-hwnd must be >= 0");
            }
            let mut resp = commands::execute_click_uia(&cfg, &mut client, &params);
            let ok = resp.get("ok").and_then(Value::as_bool).unwrap_or(false);
            if ok && !post_shot.shot.is_empty() {
                if let Err(e) =
                    commands::save_embedded_image(&mut resp, &PathBuf::from(&post_shot.shot))
                {
                    eprintln!("warning: failed to save screenshot: {e}");
                }
            } else {
                commands::strip_image_metadata(&mut resp);
            }
            return (ExitCode::from(if ok { 0 } else { 1 }), pretty(&resp));
        }
        Cmd::Drag {
            x1,
            y1,
            x2,
            y2,
            steps,
            step_ms,
            right,
            expect,
            wait_ms,
            post_shot,
            guard,
        } => {
            let mut p = json!({"action": "drag", "x1": x1, "y1": y1, "x2": x2, "y2": y2, "steps": steps, "step_ms": step_ms, "right": right, "wait_ms": wait_ms, "want_shot": !post_shot.shot.is_empty(), "format": fmt});
            if let Err(e) = apply_expect_target(&mut p, &expect) {
                return arg_error(&e);
            }
            apply_post_shot(&mut p, &post_shot, fmt);
            apply_guard(&mut p, &guard);
            let drag_ms = 100.min(steps.max(2)) * 200.min(step_ms.max(5)) + 250;
            timeout = calc_action_timeout(wait_ms, drag_ms) as f64;
            if !post_shot.shot.is_empty() {
                shot_dest = Some(PathBuf::from(&post_shot.shot));
            }
            p
        }
        Cmd::Scroll {
            x,
            y,
            delta,
            delta_x,
            expect,
            wait_ms,
            post_shot,
            guard,
        } => {
            let s_delta = delta.unwrap_or(if delta_x != 0 { 0 } else { -600 });
            let mut p = json!({"action": "scroll", "x": x, "y": y, "delta": s_delta, "wait_ms": wait_ms, "want_shot": !post_shot.shot.is_empty(), "format": fmt});
            if delta_x != 0 {
                p["delta_x"] = json!(delta_x);
            }
            if let Err(e) = apply_expect_target(&mut p, &expect) {
                return arg_error(&e);
            }
            apply_post_shot(&mut p, &post_shot, fmt);
            apply_guard(&mut p, &guard);
            timeout = calc_action_timeout(wait_ms, 0) as f64;
            if !post_shot.shot.is_empty() {
                shot_dest = Some(PathBuf::from(&post_shot.shot));
            }
            p
        }
        Cmd::Type {
            text,
            text_file,
            uia_index,
            annotation_id,
            clear,
            paste,
            paste_delay_ms,
            press_enter,
            expect,
            wait_ms,
            post_shot,
            guard,
        } => {
            let type_text = match text_from_arg(text, &text_file, "type") {
                Ok(t) => t,
                Err(e) => return e,
            };
            let mut p = json!({"action": "type", "text": type_text, "wait_ms": wait_ms, "want_shot": !post_shot.shot.is_empty(), "format": fmt});
            if uia_index > 0 {
                p["uia_index"] = json!(uia_index);
                if !annotation_id.is_empty() {
                    p["annotation_id"] = json!(annotation_id);
                }
            }
            if clear {
                p["clear"] = json!(true);
            }
            if paste {
                p["paste"] = json!(true);
                if paste_delay_ms != 150 {
                    p["paste_delay_ms"] = json!(paste_delay_ms);
                }
            }
            if press_enter {
                p["press_enter"] = json!(true);
            }
            if let Err(e) = apply_expect_target(&mut p, &expect) {
                return arg_error(&e);
            }
            apply_post_shot(&mut p, &post_shot, fmt);
            apply_guard(&mut p, &guard);
            let text_len = p["text"].as_str().map(|t| t.chars().count()).unwrap_or(0) as i64;
            timeout = (if paste {
                calc_action_timeout(wait_ms, 1000.min(50.max(paste_delay_ms)) + 200)
            } else {
                calc_action_timeout(wait_ms, text_len * 5 + 200)
            }) as f64;
            if !post_shot.shot.is_empty() {
                shot_dest = Some(PathBuf::from(&post_shot.shot));
            }
            p
        }
        Cmd::Key {
            combo,
            expect,
            wait_ms,
            post_shot,
            guard,
        } => {
            let mut p = json!({"action": "key", "combo": combo, "wait_ms": wait_ms, "want_shot": !post_shot.shot.is_empty(), "format": fmt});
            if let Err(e) = apply_expect_target(&mut p, &expect) {
                return arg_error(&e);
            }
            apply_post_shot(&mut p, &post_shot, fmt);
            apply_guard(&mut p, &guard);
            timeout = calc_action_timeout(wait_ms, 0) as f64;
            if !post_shot.shot.is_empty() {
                shot_dest = Some(PathBuf::from(&post_shot.shot));
            }
            p
        }
        Cmd::Clipboard {
            mode,
            text,
            text_file,
            guard,
        } => {
            let mode = match mode {
                ClipMode::Get => "get",
                ClipMode::Set => "set",
            };
            let clip_text = if mode == "get" {
                if !text_file.is_empty() {
                    return arg_error("--text-file is only valid with clipboard set");
                }
                text.unwrap_or_default()
            } else {
                match text_from_arg(text, &text_file, "clipboard set") {
                    Ok(t) => t,
                    Err(e) => return e,
                }
            };
            let mut p = json!({"action": "clipboard", "mode": mode, "text": clip_text});
            apply_guard(&mut p, &guard);
            p
        }
        Cmd::Batch {
            steps_json,
            expect,
            post_shot,
            guard,
        } => {
            let steps: Vec<Value> = match serde_json::from_str::<Value>(&steps_json) {
                Ok(Value::Array(a)) => a,
                Ok(_) => {
                    return usage_error("Invalid batch JSON: batch steps must be a JSON array");
                }
                Err(e) => return usage_error(&format!("Invalid batch JSON: {e}")),
            };
            let mut p = json!({"action": "batch", "steps": steps});
            if let Err(e) = apply_expect_target(&mut p, &expect) {
                return arg_error(&e);
            }
            apply_post_shot(&mut p, &post_shot, fmt);
            apply_guard(&mut p, &guard);
            timeout =
                estimate_batch_timeout(p["steps"].as_array().map(Vec::as_slice).unwrap_or(&[]))
                    as f64;
            if !post_shot.shot.is_empty() {
                shot_dest = Some(PathBuf::from(&post_shot.shot));
            }
            p
        }
        Cmd::Init { .. } | Cmd::Doctor | Cmd::McpConfig { .. } => unreachable!("handled above"),
    };

    let mut resp = commands::send_request(&cfg, &mut client, &payload, true, timeout);
    let ok = resp.get("ok").and_then(Value::as_bool).unwrap_or(false);
    // Python: `if ok and shot_dest: save; elif "image" in resp: strip to metadata`.
    match (ok, shot_dest.as_ref()) {
        (true, Some(dest)) => {
            if let Err(e) = commands::save_embedded_image(&mut resp, dest) {
                eprintln!("warning: failed to save screenshot: {e}");
            }
        }
        _ => commands::strip_image_metadata(&mut resp),
    }
    (ExitCode::from(if ok { 0 } else { 1 }), pretty(&resp))
}
