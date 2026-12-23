# win-ssh-gui — Rust CLI + MCP server

Native port of `cli/win-ssh-gui` and `mcp/win_ssh_gui_mcp.py`. The C# listener is untouched: the
binaries speak the same NDJSON protocol (v2 mutual HMAC-SHA256, `req_id` dedup, opt-in v1 fallback)
to the same `win-ssh-gui.exe` on `127.0.0.1:18799`, local or through `ssh -W`.

```
cargo build --release          # target/release/win-ssh-gui, target/release/win-ssh-gui-mcp (~0.9 MB each)
cargo test                     # 52 tests against a mock listener speaking the same protocol
cargo check --target x86_64-pc-windows-msvc --all-targets   # the Windows-only paths
```

Same flags, same JSON, same exit codes as the Python versions; the 14 tool schemas are checked
byte-for-byte against a dump of the Python adapter's (`tests/golden/`). The Windows-only `init`
paths (csc.exe, scheduled task, PowerShell) are ported but only compile-checked from Linux.
