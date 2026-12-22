# Protocol, CLI & MCP Specification (`win-ssh-gui` v1.5.0)

## 1. Transport Architecture

`win-ssh-gui` supports two transports to the exact same Windows loopback listener:

```
Local Windows / VM Agent (--local)         Remote Linux/macOS/Windows Agent (SSH)
   │  Direct TCP 127.0.0.1:<gui_port>         │  ssh -T -o ControlMaster=auto -W 127.0.0.1:<gui_port> <ssh_host>
   │                                          ▼
   │                                       OpenSSH Server on Windows (Session 0)
   └─────────────────────────┬────────────────┘
                             ▼
               TCP 127.0.0.1:<gui_port> (192-bit token-authenticated)
                             │
                             ▼
                win-ssh-gui.exe (Interactive Session 1+, RunLevel Limited)
                (~48 KB C# .exe via csc.exe, ~8 MB idle RAM)
```

- **Framing:** Newline-delimited UTF-8 JSON (`\n` terminated), 1 request → 1 response per TCP stream. Server caps incoming requests at 1 MB and a 5,000 ms total wall-clock read deadline (`read_timeout`); local TCP client caps responses at 32 MB.
- **Concurrency:** Accepted sockets are served on `ThreadPool` workers (up to 16 concurrent connections; excess connections receive `server_busy`). `_inputLock` serializes only mutating GUI actions (`click`, `click_uia`, `drag`, `scroll`, `type`, `key`, `focus`, `batch`, `clipboard`), keeping `ping`, `status`, and `shutdown` responsive during long batches.
- **Authentication:** Every request MUST include `"token": "<48-char hex>"` matching the owner-only NTFS ACL token file (`%LOCALAPPDATA%\win-ssh-gui\win-ssh-gui.token` in `--local` mode, or `%USERPROFILE%\.ssh\win-ssh-gui.token` in SSH mode; symlinks/reparse points are refused).
- **Self-healing:**
  - In `--local` mode on Windows: if `127.0.0.1:<gui_port>` refuses connection and the compiled `.exe` exists, the client spawns `win-ssh-gui.exe` directly (`DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW`) inheriting the current interactive session and polls until ready. If not yet built, returns `error_code: "not_initialized"` (no silent compilation unless `WIN_SSH_GUI_AUTO_INIT=1`).
  - In SSH mode: runs `schtasks /Run /TN <task_name>`, waits 700 ms, and retries once automatically.
- **Windows ergonomics:** All Windows CLI/MCP subprocesses use `CREATE_NO_WINDOW` (no flashing console popups) and reconfigure `stdin`/`stdout`/`stderr` to UTF-8.
- **Coordinate System:** `SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)` is enabled at startup so all screen rectangles, screenshots, UIA bounds, window rects, and `SendInput` coordinates are strictly 1:1 physical pixels.

---

## 2. CLI Commands (`win-ssh-gui`)

Global/shared connection flags (`--local`, `--gui-port`, `--local-dir`, `--token-file`, `--config`) may be passed either before or after any subcommand.

- `init [--local] [--no-task] [--source <path>]`: Compiles `win-ssh-gui.cs` with built-in `csc.exe` (directly on Windows in `--local` mode without SSH/PowerShell; remotely over SSH otherwise), registers an interactive `AtLogOn` task (unless `--no-task`), starts the listener, and verifies `ping`.
- `doctor [--local]`: Outputs JSON diagnostics (OS, Python, `csc.exe`/WPF or `ssh`/`scp`, `.exe` size, token existence/symlink check, `ping` latency, session & lock state).
- `mcp-config [--local] [--client antigravity|claude|codex|cursor|json]`: Read-only generator printing exact copy-paste MCP config snippets or CLI commands.
- `ping`, `status`, `shot`, `uia`, `focus`, `click`, `click-uia`, `drag`, `scroll`, `type`, `key`, `clipboard`, `batch`, `shutdown`.

---

## 3. Request Actions (JSON Protocol)

### `ping`
Health check returning `version`, `pid`, `port`, `ram_mb`, `session_id`, `is_active_console`, 12-char `layout_hash`, and `exec_ms`.

### `status`
Returns `locked`, `session_id`, `is_active_console`, `layout_hash`, `active_window_on_current_desktop`, `screen`, `monitors` (with `dpi_x`/`dpi_y`), and up to 30 visible top-level `windows` (each with `process`, `pid`, `title`, `maximized`, `minimized`, and physical `rect: [x, y, width, height]`).

### `shot`
Captures:
- Primary monitor (`monitor: -1`, default)
- Specific monitor (`monitor: 0, 1, ...`; out-of-range fails with `error_code: "invalid_monitor"`)
- Full multi-monitor desktop (`virtual_screen: true`)
- Foreground window (`active_window: true`, via `DwmGetWindowAttribute(DWMWA_EXTENDED_FRAME_BOUNDS)` with `GetWindowRect` fallback, clamped to virtual screen; minimized/empty fails with `error_code: "invalid_window_rect"`)
- Explicit physical rectangle (`region: [x, y, width, height]`, clamped to virtual screen; invalid/outside fails with `error_code: "invalid_region"`)

Set `max_width` (e.g. `1280`) to downscale on Windows before encoding (`0` = native 1:1).
```json
{"token":"...","action":"shot","format":"jpeg","quality":82,"active_window":true,"max_width":1280}
```
Response includes `session_id`, `is_active_console`, `layout_hash`, `screen`, and `image`: `{format, bytes, x, y, width, height, orig_width, orig_height, scale_x, scale_y, data_b64}`.

### `uia`
Walks the foreground window's Windows UI Automation (`ControlViewWalker`) tree with a strict **wall-clock `timeout_ms` budget** (default `2500`, clamped `200..10000`) plus node (`800`), child (`80`), `max`, and name-length (`120`) caps. Returns `elements`, `truncated`, and `timed_out`.
```json
{"token":"...","action":"uia","max":60,"depth":8,"timeout_ms":2500}
```

### `focus`
Enumerates visible top-level windows (`EnumWindows` + `MainWindowHandle` fallback) matching `query` against process name or title (preferring windows on the current virtual desktop). Supports:
- `state`: `"focus"` (default, preserves maximized state), `"maximize"`, `"minimize"`, `"restore"`, `"close"` (`PostMessage(WM_CLOSE)`, fails with `input_blocked` on UIPI).
- `rect`: optional `[x, y, width, height]` physical target bounds (`SetWindowPos`).
- Guardrails: optional `expected_layout_hash` and `require_active_console`.
```json
{"token":"...","action":"focus","query":"notepad","state":"maximize"}
```

### `click`
Moves cursor to physical `(x, y)` and injects mouse down/up via checked Win32 `SendInput`. Fails with `error_code: "input_blocked"` (`inputs_sent`, `inputs_expected`) on UIPI/UAC.

### `click_uia`
Queries foreground UIA tree (`max`, `depth`, `timeout_ms`) by case-insensitive `query` (name/AutomationId, optional `role`), ranks candidates (exact non-`Text` > exact `Text` > substring non-`Text` > substring `Text`), and clicks the match's physical center in one round-trip.

### `drag`
Smoothly drags mouse from `(x1, y1)` to `(x2, y2)` in `steps` increments (`step_ms`, `right`, `wait_ms`).

### `scroll`
Injects `MOUSEEVENTF_WHEEL` at `(x, y)`. Positive `delta` scrolls up; negative scrolls down.

### `type`
Types arbitrary Unicode text via `SendInput` (`KEYEVENTF_UNICODE`) — independent of active Windows keyboard layout — OR via fast Unicode clipboard paste.
- `clear: true`: sends `Ctrl+A`, sleeps `40 ms`, sends `Backspace`, sleeps `40 ms` before input.
- `paste: true`: saves previous clipboard text (STA), sets Unicode text, sends `Ctrl+V`, sleeps `80 ms`, restores previous text clipboard.
- `press_enter: true`: sleeps `40 ms` and sends `Enter` after input.
```json
{"token":"...","action":"type","text":"Привет 🚀","clear":true,"paste":true,"press_enter":true,"wait_ms":150}
```

### `key`
Presses a key or modifier combo (`+`-separated, including literal `+` via `Ctrl++` or `Ctrl+plus`): `Ctrl+K`, `Ctrl+Shift+T`, `Alt+F4`, `Win+Up`, `Enter`, `Esc`, `Tab`, `F1`–`F12`.

### `clipboard`
Reads (`mode: "get"`) or writes (`mode: "set"`) Unicode text via a dedicated STA thread.

### `sleep`
Pauses execution for `ms` milliseconds (clamped `0..15000`).

### `batch`
Executes an ordered array of actions (up to 100 steps) in a single round-trip with non-weakening guardrails, `failed_step_index`, `completed_steps`, and optional final `want_shot`.

### `shutdown`
Gracefully stops the background listener.

---

## 4. MCP Server Adapter (`win-ssh-gui-mcp`)

Exposes **13 tools** over stdio JSON-RPC 2.0 (`protocolVersion: "2024-11-05"`) with lazy connection (never fails startup when the desktop is locked):

- Server flags / env vars:
  - `--local` / `WIN_SSH_GUI_LOCAL=1`
  - `--config <path>` / `WIN_SSH_GUI_CONFIG`
  - `--gui-port <port>` / `WIN_SSH_GUI_PORT`
  - `--local-dir <dir>` / `WIN_SSH_GUI_LOCAL_DIR`
  - `--token-file <path>` / `WIN_SSH_GUI_TOKEN_FILE`
  - `--read-only` / `WIN_SSH_GUI_READ_ONLY=1` — exposes and allows ONLY `win_gui_ping`, `win_gui_status`, `win_gui_shot`, `win_gui_uia`.
  - `--disable-tools <csv>` / `WIN_SSH_GUI_DISABLE_TOOLS` — hides and rejects named tools with `error_code: "tool_disabled"`.
  - `--require-active-console` / `WIN_SSH_GUI_REQUIRE_ACTIVE_CONSOLE=1` — enforces `require_active_console: true` on all mutating calls.

---

## 5. Error Codes & Guarantees

- `Unauthorized`: missing or mismatched token.
- `not_initialized`: `--local` listener binary/token not built yet (`win-ssh-gui init --local`).
- `tool_disabled`: MCP tool blocked by `--read-only` or `--disable-tools` server policy.
- `Screen is locked (LogonUI active)`: mutating/capture actions refused fail-closed when locked.
- `input_blocked`: `SendInput` or `PostMessage(WM_CLOSE)` blocked by UIPI/UAC or secure desktop.
- `invalid_monitor`, `invalid_region`, `invalid_window_rect`: explicit capture target was invalid or outside virtual screen (no silent fallback).
- `read_timeout` / `server_busy`: slowloris 5 s read deadline exceeded / 16 concurrent slots saturated.
- `stale_layout` / `inactive_session`: fail-closed session/layout guardrail triggered — no input injected.
