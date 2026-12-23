//! `win-ssh-gui-mcp` — stdio MCP server. Mirrors `build_arg_parser()` / `main()` of the Python
//! adapter: the same flags, the same JSON-RPC loop, UTF-8 on stdout unconditionally (Rust never
//! needs the `reconfigure(encoding="utf-8")` dance).

use clap::{ArgAction, Parser};
use win_ssh_gui::mcp::{self, Runtime};

#[derive(Parser)]
#[command(
    name = "win-ssh-gui-mcp",
    version,
    about = "Stdio MCP server for win-ssh-gui"
)]
struct Args {
    /// Direct loopback TCP mode on Windows (zero SSH)
    #[arg(long, action = ArgAction::Set, num_args = 0..=1, require_equals = true, default_missing_value = "true")]
    local: Option<bool>,

    /// In --local mode, auto-run 'init --local --no-task' once on first unresponsive call
    #[arg(long, action = ArgAction::Set, num_args = 0..=1, require_equals = true, default_missing_value = "true")]
    auto_init: Option<bool>,

    /// Tool profile: 'full' (14 tools, default) or 'core' (7 main tools)
    #[arg(long, value_parser = ["full", "core"])]
    profile: Option<String>,

    /// Explicitly allow legacy v1 plaintext token fallback (unsafe; default off)
    #[arg(long, action = ArgAction::Set, num_args = 0..=1, require_equals = true, default_missing_value = "true")]
    allow_v1_fallback: Option<bool>,

    /// Path to win-ssh-gui JSON config
    #[arg(long, default_value_t = String::new())]
    config: String,

    /// Loopback listener port (default 18799)
    #[arg(long)]
    gui_port: Option<i64>,

    /// Local install dir in --local mode
    #[arg(long, default_value_t = String::new())]
    local_dir: String,

    /// Explicit local token file path in --local mode
    #[arg(long, default_value_t = String::new())]
    token_file: String,

    /// Expose only read-only tools (ping, status, shot, uia, wait_for)
    #[arg(long, action = ArgAction::Set, num_args = 0..=1, require_equals = true, default_missing_value = "true")]
    read_only: Option<bool>,

    /// Comma-separated list of MCP tool names to disable
    #[arg(long, default_value_t = String::new())]
    disable_tools: String,

    /// Enforce require_active_console=true on all mutating tools
    #[arg(long, action = ArgAction::Set, num_args = 0..=1, require_equals = true, default_missing_value = "true")]
    require_active_console: Option<bool>,
}

impl Args {
    fn runtime(&self) -> Runtime {
        Runtime {
            local: self.local,
            allow_v1_fallback: self.allow_v1_fallback,
            auto_init: self.auto_init,
            profile: self.profile.clone(),
            config: self.config.clone(),
            gui_port: self.gui_port,
            local_dir: self.local_dir.clone(),
            token_file: self.token_file.clone(),
            read_only: self.read_only,
            disable_tools: if self.disable_tools.is_empty() {
                None
            } else {
                Some(mcp::parse_disabled_tools(&self.disable_tools))
            },
            require_active_console: self.require_active_console,
        }
    }
}

fn main() {
    let args = Args::parse();
    let runtime = args.runtime();
    let stdin = std::io::stdin();
    let mut stdout = std::io::stdout().lock();
    mcp::serve(runtime, stdin.lock(), &mut stdout);
}
