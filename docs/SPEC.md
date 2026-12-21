# Protocol & CLI Specification (`win-ssh-gui` v1.0.0)

## 1. Transport Architecture

```
Linux / macOS Agent (CLI or MCP)
   │  ssh -T -o ControlMaster=auto -W 127.0.0.1:<gui_port> <ssh_host>
   ▼
OpenSSH Server on Windows (Session 0) ──► TCP 127.0.0.1:<gui_port>
                                              │
                                              ▼
                                 win-ssh-gui.exe (Interactive Session 1+)
                                 (27 KB C# .exe via csc.exe, ~8 MB idle RAM)
```

- **Framing:** Newline-delimited UTF-8 JSON (`\n` terminated), 1 request → 1 response per TCP stream.
- **Authentication:** Every request MUST include `"token": "<48-char hex>"` matching `%USERPROFILE%\.ssh\win-ssh-gui.token`.
- **Self-healing:** If the TCP port does not answer (e.g., listener stopped), the CLI runs `schtasks /Run /TN <task_name>`, waits 700 ms, and retries once automatically.
- **Coordinate System:** `SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)` is enabled at startup so all screen rectangles, screenshots, UIA bounds, and `SendInput` coordinates are strictly 1:1 physical pixels.

---

## 2. Request Actions

### `ping`
Health check returning version, PID, port, current WorkingSet RAM (`ram_mb`), and `exec_ms`.
```json
{"token":"...","action":"ping"}
```

### `status`
Returns lock-screen state (`locked`), active window info (`screen`), all connected displays (`monitors`), and up to 30 visible top-level windows (`windows`).

### `shot`
Captures the primary monitor (`monitor: -1`), a specific monitor (`monitor: 0, 1, ...`), or the full multi-monitor desktop (`virtual_screen: true`). Set `max_width` (e.g. `1280`) to downscale on Windows before encoding (`0` = native 1:1).
```json
{"token":"...","action":"shot","format":"jpeg","quality":82,"monitor":-1,"virtual_screen":false,"max_width":1280}
```
Response includes `image`: `{format, bytes, x, y, width, height, orig_width, orig_height, scale_x, scale_y, data_b64}`.

### `uia`
Walks the foreground window's Windows UI Automation (`ControlViewWalker`) tree and returns interactive elements (`Button`, `Edit`, `CheckBox`, `RadioButton`, `MenuItem`, `TabItem`, `Hyperlink`, `ListItem`, `ComboBox`, `TreeItem`, `Document`, `Text`).
```json
{"token":"...","action":"uia","max":60,"depth":8}
```
Each element contains `{role, name, id, rect:[x,y,w,h], center:[cx,cy]}`.

### `focus`
Focuses the first visible window whose process name or title matches `query` (case-insensitive substring). Preserves maximized window state (`IsIconic` → `SW_RESTORE` only when minimized).
```json
{"token":"...","action":"focus","query":"chrome"}
```

### `click`
Moves cursor to physical `(x, y)` and injects mouse down/up via Win32 `SendInput`.
```json
{"token":"...","action":"click","x":800,"y":290,"right":false,"double":false,"wait_ms":350,"want_shot":false}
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
Presses a key or modifier combination (`+`-separated): `Ctrl+K`, `Ctrl+Shift+T`, `Alt+F4`, `Win+Up`, `Enter`, `Esc`, `Tab`, `F1`–`F12`.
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
Executes an ordered array of actions in a single SSH round-trip. Stops on the first error. The CLI automatically calculates the SSH timeout from the sum of `wait_ms` and `sleep` steps.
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

## 3. Error Codes & Guarantees

- `Unauthorized`: missing or mismatched token (CLI auto-refreshes token once from remote host).
- `Screen is locked (LogonUI active)`: mutating/capture actions are refused when `LogonUI.exe` is active so agents never click blindly.
- `Window not found: <query>`: no visible top-level window matched `focus`.
