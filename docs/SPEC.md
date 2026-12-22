# Protocol & CLI Specification (`win-ssh-gui` v1.4.0)

## 1. Transport Architecture

```
Linux / macOS Agent (CLI or MCP)
   │  ssh -T -o ControlMaster=auto -W 127.0.0.1:<gui_port> <ssh_host>
   ▼
OpenSSH Server on Windows (Session 0) ──► TCP 127.0.0.1:<gui_port>
                                              │
                                              ▼
                                 win-ssh-gui.exe (Interactive Session 1+)
                                 (~35 KB C# .exe via csc.exe, ~8 MB idle RAM)
```

- **Framing:** Newline-delimited UTF-8 JSON (`\n` terminated), 1 request → 1 response per TCP stream, capped at 1 MB and a 5,000 ms total wall-clock read deadline (`read_timeout`).
- **Concurrency:** Accepted sockets are served on `ThreadPool` workers (up to 16 concurrent connections; excess connections receive `server_busy`). An `_inputLock` serializes only mutating GUI actions (`click`, `click_uia`, `drag`, `scroll`, `type`, `key`, `focus`, `batch`, `clipboard`), keeping `ping`, `status`, and `shutdown` responsive during long batches.
- **Authentication:** Every request MUST include `"token": "<48-char hex>"` matching `%USERPROFILE%\.ssh\win-ssh-gui.token`.
- **Self-healing:** If the TCP port does not answer (e.g., listener stopped), the CLI runs `schtasks /Run /TN <task_name>` (failing with a clear error if `schtasks` returns non-zero), waits 700 ms, and retries once automatically.
- **Coordinate System:** `SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)` is enabled at startup so all screen rectangles, screenshots, UIA bounds, and `SendInput` coordinates are strictly 1:1 physical pixels.

---

## 2. Request Actions

### `ping`
Health check returning `version`, `pid`, `port`, current WorkingSet RAM (`ram_mb`), Windows Terminal Services session (`session_id`, `is_active_console`), deterministic 12-char monitor/DPI `layout_hash`, and `exec_ms`.
```json
{"token":"...","action":"ping"}
```

### `status`
Returns lock-screen state (`locked`), session integrity (`session_id`, `is_active_console`), `layout_hash`, virtual desktop visibility (`active_window_on_current_desktop`), active window info (`screen`), all connected displays (`monitors` including per-monitor `dpi_x`/`dpi_y`), and up to 30 visible top-level windows (`windows`).

### `shot`
Captures the primary monitor (`monitor: -1`), a specific monitor (`monitor: 0, 1, ...`), or the full multi-monitor desktop (`virtual_screen: true`). An out-of-range explicit `monitor` index fails with `error_code: "invalid_monitor"` (`monitor`, `monitor_count`) instead of falling back to primary. Set `max_width` (e.g. `1280`) to downscale on Windows before encoding (`0` = native 1:1).
```json
{"token":"...","action":"shot","format":"jpeg","quality":82,"monitor":-1,"virtual_screen":false,"max_width":1280}
```
Response includes `session_id`, `is_active_console`, `layout_hash`, `screen`, and `image`: `{format, bytes, x, y, width, height, orig_width, orig_height, scale_x, scale_y, data_b64}`. Both the CLI and MCP server preserve `orig_width`, `orig_height`, `scale_x`, `scale_y` (and `shot_rect`, `x`, `y` in MCP) alongside the saved file / MCP image block.

### `uia`
Walks the foreground window's Windows UI Automation (`ControlViewWalker`) tree and returns interactive elements (`Button`, `Edit`, `CheckBox`, `RadioButton`, `MenuItem`, `TabItem`, `Hyperlink`, `ListItem`, `ComboBox`, `TreeItem`, `Document`, `Text`) along with `"truncated": true|false` indicating whether any node (800), child (80), `max`, or name-length (120) cap was hit.
```json
{"token":"...","action":"uia","max":60,"depth":8}
```
Each element contains `{role, name, id, rect:[x,y,w,h], center:[cx,cy]}`.

### `focus`
Enumerates all visible top-level windows via `EnumWindows` (plus `MainWindowHandle` fallback) matching `query` against process name or window title (case-insensitive substring), preferring windows on the current virtual desktop, preserves maximized state (`IsIconic` → `SW_RESTORE` only when minimized), and returns `focused_verified: true|false` (`GetForegroundWindow() == targetHwnd`) and `matched_count`.
```json
{"token":"...","action":"focus","query":"chrome"}
```

### `click`
Moves cursor to physical `(x, y)` and injects mouse down/up via Win32 `SendInput`. All `SendInput` calls verify `sent == expected` and fail with `error_code: "input_blocked"` (`inputs_sent`, `inputs_expected`) if blocked by UIPI/UAC or the secure desktop.
```json
{"token":"...","action":"click","x":800,"y":290,"right":false,"double":false,"wait_ms":350,"want_shot":false,"expected_layout_hash":"a1b2c3d4e5f6","require_active_console":false}
```

### `click_uia`
Queries the foreground Windows UI Automation tree by case-insensitive `query` (matching element `name` or `AutomationId`, with optional `role` filter), ranks candidates (1: exact non-`Text` interactive control, 2: exact `Text`, 3: substring non-`Text`, 4: substring `Text`), and clicks the best match's physical center in a single round-trip.
```json
{"token":"...","action":"click_uia","query":"Save","role":"Button","right":false,"double":false,"wait_ms":350,"max":80,"depth":8,"expected_layout_hash":"a1b2c3d4e5f6","require_active_console":false}
```

### `drag`
Smoothly drags mouse from `(x1, y1)` to `(x2, y2)` in `steps` interpolated increments.
```json
{"token":"...","action":"drag","x1":200,"y1":300,"x2":600,"y2":300,"steps":12,"step_ms":15,"right":false,"wait_ms":250}
```

### `scroll`
Injects `MOUSEEVENTF_WHEEL` at `(x, y)`. Positive `delta` scrolls up; negative scrolls down (typical notch = `120`).
```json
{"token":"...","action":"scroll","x":960,"y":600,"delta":-700,"wait_ms":300}
```

### `type`
Types arbitrary Unicode text via `SendInput` (`KEYEVENTF_UNICODE`) — completely independent of active Windows keyboard layout (EN/RU/DE/emoji).
```json
{"token":"...","action":"type","text":"Hello, world! Café 🚀","wait_ms":150}
```

### `key`
Presses a key or modifier combination (`+`-separated, including literal `+` via `Ctrl++` or `Ctrl+plus`): `Ctrl+K`, `Ctrl+Shift+T`, `Ctrl++`, `Alt+F4`, `Win+Up`, `Enter`, `Esc`, `Tab`, `F1`–`F12`.
```json
{"token":"...","action":"key","combo":"Ctrl+l","wait_ms":120}
```

### `clipboard`
Reads (`mode: "get"`) or writes (`mode: "set"`) Unicode text via a dedicated STA thread.
```json
{"token":"...","action":"clipboard","mode":"set","text":"hello"}
```

### `sleep`
Pauses execution for `ms` milliseconds (useful inside `batch` workflows while waiting for an app or page to render).
```json
{"token":"...","action":"sleep","ms":1500}
```

### `batch`
Executes an ordered array of actions in a single SSH round-trip. Stops on the first error (reporting `failed_step_index` and `completed_steps`) and refreshes `session_id`, `is_active_console`, and `layout_hash` after completion. Supports optional `want_shot` (`format`, `quality`, `max_width`) to attach a final screenshot when the last step did not already capture one (`cli/win-ssh-gui batch '...' --shot out.jpg`). The CLI automatically calculates the SSH timeout from the sum of `wait_ms` and `sleep` steps.
```json
{
  "token": "...",
  "action": "batch",
  "steps": [
    {"action": "focus", "query": "chrome"},
    {"action": "key", "combo": "Ctrl+l", "wait_ms": 100},
    {"action": "type", "text": "https://github.com/trending"},
    {"action": "key", "combo": "Enter", "wait_ms": 3000},
    {"action": "shot", "format": "jpeg", "quality": 82}
  ]
}
```

### `shutdown`
Gracefully stops the background listener.

---

## 3. Fail-Closed Session & Layout Guardrails (`v1.3.0`)

Every mutating action (`click`, `click_uia`, `drag`, `scroll`, `type`, `key`, `batch`) accepts two optional guardrail fields (CLI flags `--expect-layout <hash>` and `--require-active-console`, or matching MCP tool arguments):

- `expected_layout_hash` *(string, optional)*: 12-char lowercase hex SHA-256 of virtual screen bounds + sorted monitor rects, primary flag, and per-monitor DPI (`dpi_x`, `dpi_y`) returned by `shot`, `status`, or `ping`. If the current desktop layout no longer matches, the agent refuses to inject input and returns `error_code: "stale_layout"`.
- `require_active_console` *(boolean, default `false`)*: verifies `WTSGetActiveConsoleSessionId() != 0xFFFFFFFF && activeConsole == sessionId` (resolved via `ProcessIdToSessionId`). If the agent's session is disconnected or switched away from the active console, the agent refuses to inject input and returns `error_code: "inactive_session"`.

For `batch` requests, both guardrails are validated before executing step 0 and enforced across child steps without weakening (a child step cannot disable `require_active_console: true` or clear/bypass a parent `expected_layout_hash`, only keep or tighten them).

```json
{
  "ok": false,
  "action": "click",
  "locked": false,
  "error_code": "stale_layout",
  "error": "Desktop layout changed since screenshot",
  "expected_layout_hash": "a1b2c3d4e5f6",
  "layout_hash": "998877665544",
  "session_id": 1,
  "is_active_console": true,
  "exec_ms": 1
}
```

```json
{
  "ok": false,
  "action": "click",
  "locked": false,
  "error_code": "inactive_session",
  "error": "Agent session is not the active console",
  "session_id": 1,
  "is_active_console": false,
  "exec_ms": 0
}
```

---

## 4. Error Codes & Guarantees

- `Unauthorized`: missing or mismatched token (CLI auto-refreshes token once from remote host).
- `Screen is locked (LogonUI active)`: mutating/capture actions are refused when `LogonUI.exe` is active (or cannot be inspected — fail-closed) so agents never click blindly.
- `input_blocked`: `SendInput` returned fewer events than expected (possible UIPI/UAC or secure desktop); includes `inputs_sent` and `inputs_expected`.
- `invalid_monitor`: explicit `monitor` index was out of range; includes `monitor` and `monitor_count`.
- `read_timeout`: incoming request did not complete within the 5,000 ms wall-clock read deadline.
- `server_busy`: all 16 concurrent connection slots are occupied.
- `stale_layout`: `expected_layout_hash` did not match the current monitor/DPI `layout_hash` — no input injected.
- `inactive_session`: `require_active_console` was `true` while the agent session was not the active Windows console — no input injected.
- `Window not found: <query>`: no visible top-level window matched `focus`.
