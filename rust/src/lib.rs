//! `win-ssh-gui` — native Rust CLI + stdio MCP server for the unchanged C# Windows listener.
//!
//! Library layout: [`config`] (loading/validation), [`client`] (HMAC keep-alive transport),
//! [`commands`] (request dispatch, tokens, timeouts, subcommands), [`mcp`] (tool schemas,
//! dispatch, JSON-RPC loop).

pub mod client;
pub mod commands;
pub mod config;
pub mod mcp;

pub use commands::VERSION;
