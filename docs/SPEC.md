# Protocol, CLI & MCP Specification (`win-ssh-gui` v2.0.1)

## 1. Transport Architecture

`win-ssh-gui` supports two persistent keep-alive transports to the exact same Windows loopback listener:

```
Local Windows / VM Agent (--local)         Remote Linux/macOS/Windows Agent (SSH)
   │  Keep-alive TCP 127.0.0.1:<gui_port>     │  Persistent ssh -T -W 127.0.0.1:<gui_port> <ssh_host>
   │  (TCP_NODELAY, ~1.1 ms median ping)      ▼
   │                                       OpenSSH Server on Windows (Session 0)
   └─────────────────────────┬────────────────┘
                             ▼
               TCP 127.0.0.1:<gui_port> (ExclusiveAddressUse + v2 Mutual HMAC-SHA256 Auth)
                             │
                             ▼
                win-ssh-gui.exe (Interactive Session 1+, RunLevel Limited, [MTAThread] + StaWorker)
                (63.5 KB C# .exe via csc.exe /warn:4, ~8 MB idle RAM)
```

- **Framing:** Newline-delimited UTF-8 JSON (`\n` terminated) with `TCP_NODELAY` and single-buffer writes. Legacy v1.x clients get 1 request -> close; v2.0+ clients opt into `"keep_alive": true` (60 s idle timeout between requests, 5 s strict slowloris per-line deadline once bytes arrive, 1 MB request cap, truncated EOF rejected as `truncated_request`). Both local TCP and SSH pipe clients enforce a strict **32 MB** response cap.
- **Concurrency:** Accepted sockets run on `ThreadPool` workers (up to 32 concurrent connections; overflow returns `server_busy`). `_inputLock` serializes mutating GUI actions (`click`, `drag`, `scroll`, `type`, `key`, `focus`, `batch`, `clipboard`; top-level `click_uia` walks UIA outside `_inputLock` before locking for click). `_captureLock` prevents concurrent 4K bitmap LOH spikes, `_uiaGate` caps concurrent UIA walks at 2, and a dedicated persistent `StaWorker` thread (`MsgWaitForMultipleObjectsEx` pump) handles all `Clipboard` and cached `IVirtualDesktopManager` COM calls.
- **Authentication (v2 Mutual HMAC-SHA256):**
  1. Client sends `{"action":"auth_challenge","nonce":"<32-hex>","keep_alive":true}` (no secret sent).
  2. Server proves token ownership with `proof = HMAC-SHA256(token, "wsg-srv:" + nonce)` and fresh `server_nonce`.
  3. Client verifies `proof` locally (aborting with `untrusted_listener` if mismatched — token is never revealed to a rogue port-squatter) and replies `{"action":"auth","proof":HMAC-SHA256(token,"wsg-cli:"+server_nonce),"keep_alive":true}`.
  4. Once authenticated, subsequent requests on the persistent stream require no plaintext token. Inline `"token"` remains supported for v1.x backward compatibility (SSH auto-fallback; local mode blocks downgrade unless `WIN_SSH_GUI_LEGACY_AUTH=1`).
- **Coordinate System:** Process-level `PER_MONITOR_AWARE_V2` plus per-thread `SetThreadDpiAwarenessContext` guards guarantee strict 1:1 physical pixels across screen rects, screenshots, UIA bounds, window rects, and `SendInput`. All synthetic inputs carry `dwExtraInfo = 0x57534732`.

---

## 2. CLI Commands (`win-ssh-gui`)

Global/shared connection flags (`--local`, `--gui-port`, `--local-dir`, `--token-file`, `--config`) may be passed either before or after any subcommand.

- `init [--local] [--no-task] [--source <path>]`: Compiles `win-ssh-gui.cs` via `csc.exe /warn:4 /optimize` (< 64 KB), registers an interactive `AtLogOn` task (unless `--no-task`), starts the listener, and verifies `ping`.
- `doctor [--local]`: Outputs JSON diagnostics (OS, Python, `csc.exe`/WPF or `ssh`/`scp`, `.exe` size, token symlink/junction check, `ping` latency, session & lock state).
- `mcp-config [--local] [--client antigravity|claude|codex|cursor|json]`: Read-only generator with properly quoted shell/Windows CLI snippets.
- `ping`, `status`, `shot`, `uia`, `wait-for`, `focus`, `click`, `click-uia`, `drag`, `scroll`, `type`, `key`, `clipboard`, `batch`, `shutdown`.

---

## 3. Request Actions (JSON Protocol)

### `ping`
Health check returning `version`, `pid`, `port`, `ram_mb` (via fast `K32GetProcessMemoryInfo`), `session_id`, `is_active_console`, 12-char `layout_hash`, and `exec_ms`.

### `status`
Returns `locked` (via <0.02 ms `OpenInputDesktop`), `session_id`, `is_active_console`, `layout_hash`, `active_window_on_current_desktop`, `screen` (with optional `modal_popup` from `GW_ENABLEDPOPUP`), `monitors` (with `dpi_x`/`dpi_y`), and up to 30 visible non-cloaked top-level `windows` via single-pass `EnumWindows` + `DWMWA_CLOAKED` + `QueryFullProcessImageName`.

### `shot`
Captures primary monitor (`monitor: -1`), explicit monitor (`0, 1, ...`), full desktop (`virtual_screen: true`), foreground window (`active_window: true`), or explicit physical rectangle (`region: [x, y, width, height]`).
- Fast `Bilinear` downscaling (`max_width`), zero-copy `ms.GetBuffer()` Base64, and 16×16 luma-grid `frame_hash`.
- `if_changed_from: "<16-hex>"`: skips JPEG/PNG encoding and returns `{"ok":true,"unchanged":true,"frame_hash":"..."}` when unchanged.
- `annotate: true` (`annotate_max`, default 60): overlays high-contrast role-colored Set-of-Marks boxes + `[1..N]` badges in memory and returns `annotated: true`, `annotation_id`, and indexed `elements` (60 s server-side TTL cache for 0-ms `uia_index` clicks/typing).
- **Physical `shot_rect` (v2.0+):** `shot_rect` is strictly physical `[x, y, orig_width, orig_height]`, while `shot_size` is the encoded image `[width, height]`.

### `uia`
Walks the foreground window's UI Automation tree using `.NET CacheRequest` (`TreeScope.Element | TreeScope.Children`, never `Subtree`), `RuntimeId` cycle guard, `IsPassword` value redaction, expanded `InteractiveTypes` (`Button`, `Edit`, `CheckBox`, `RadioButton`, `MenuItem`, `TabItem`, `Hyperlink`, `ListItem`, `ComboBox`, `TreeItem`, `Document`, `Text`, `DataItem`, `Slider`, `Spinner`, `SplitButton`, `HeaderItem`), hard outer wall-clock `timeout_ms` (`200..10000`), and `_uiaGate` concurrency cap.

### `wait_for`
Polls on the Windows side **outside `_inputLock`** until all specified conditions match (`window_title`, `active_window`, `uia_text` + optional `role`, `frame_change` + optional `from_frame_hash`/`monitor`/`region`/`capture_active_window`) within `timeout_ms` (`200..30000`, default `5000`) at `poll_ms` (`50..2000`, default `200`). Supports optional `want_shot` on match; fails cleanly with `error_code: "wait_timeout"` on timeout.

### `focus`
Single-pass `EnumWindows` matching process name or title (skipping suspended `DWM_CLOAKED_APP` ghosts, preferring current virtual desktop). Supports `state` (`focus`, `maximize`, `minimize`, `restore`, `close`), optional physical `rect`, fail-closed guardrails, and fused `want_shot`.
- **Windows 11 foreground-lock fallback (`v2.0.1`, `FocusWindowPreserveState`):** verifies `GetForegroundWindow() == hwnd` after `SwitchToThisWindow` + `SetForegroundWindow`. If Windows 11 Foreground Lock blocks activation, safely attaches input threads (`AttachThreadInput` for foreground and target thread IDs with guaranteed `finally` detach), invokes `AllowSetForegroundWindow(-1)` + `BringWindowToTop` + `SetForegroundWindow`, and falls back to a checked `SendVkCombo` (`VK_MENU`) retry only if still blocked. Reports `focused_verified: true|false`.

### `click` / `click_uia`
- `click`: clicks physical `(x, y)` OR annotated `uia_index` (+ optional `annotation_id`, failing with `stale_element` if window/layout/TTL changed). Validates coordinates via `MonitorFromPoint(MONITOR_DEFAULTTONULL)` (`point_off_screen` on dead gaps).
- `click_uia`: walks foreground UIA outside `_inputLock`, ranks candidates, re-checks guardrails inside `_inputLock`, and clicks element center.
- Both support fused `want_shot` (`shot_max_width`, `shot_active_window`, `shot_annotate`).

### `drag` / `scroll`
- `drag`: validates both `(x1, y1)` and `(x2, y2)` via `MonitorFromPoint` and wraps button release in `try/finally` so mouse-up is guaranteed even on error.
- `scroll`: validates `(x, y)` via `MonitorFromPoint` and injects `MOUSEEVENTF_WHEEL`.

### `type` / `key`
- `type`: fast batched `SendInput` (`KEYEVENTF_UNICODE`, 64-char chunks, `[hiD, hiU, loD, loU]` UTF-16 surrogates, ~27–61 ms for 200 chars), optional `uia_index` click-before-type, `clear`, `paste` (multi-format `DataObject` preservation + `paste_delay_ms` default 150 ms + `GetClipboardSequenceNumber` restore guard), `press_enter`, and `want_shot`.
- `key`: strict state-machine combo parser (`+`, `Ctrl++`, `Ctrl+Shift++`, `PageUp`, `CapsLock`, `LWin`, `Apps`, `F1`–`F24`, `Num0`–`Num9`, media/browser keys) with `MapVirtualKey` hardware `wScan`.

### `clipboard`
Strictly validates `mode` (`"get"` or `"set"`, else `invalid_argument`), runs on persistent `StaWorker`, and enforces fail-closed `expected_layout_hash` / `require_active_console` guardrails.

### `batch` / `sleep` / `shutdown`
- `batch`: up to 100 steps in one round-trip, non-weakening guardrails, nested `batch` rejected (`nested_batch`), skips redundant `AttachPostAction` on intermediate steps without `want_shot`, supports `wait_for` steps and final `want_shot`.

---

## 4. MCP Server Adapter (`win-ssh-gui-mcp`)

Exposes **14 tools** over stdio JSON-RPC 2.0 (negotiating `2024-11-05` / `2025-03-26` / `2025-06-18`) with strict argument validation, standard MCP `annotations` (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`), persistent keep-alive transport, cached config, and **no `structuredContent`** alongside image blocks (Codex CLI compatible):

- `--read-only` / `WIN_SSH_GUI_READ_ONLY=1`: exposes ONLY the **5 read-only tools** (`win_gui_ping`, `win_gui_status`, `win_gui_shot`, `win_gui_uia`, `win_gui_wait_for`).
- `--disable-tools <csv>` / `WIN_SSH_GUI_DISABLE_TOOLS`: hides and blocks named tools (`tool_disabled`).
- `--require-active-console` / `WIN_SSH_GUI_REQUIRE_ACTIVE_CONSOLE=1`: enforces `require_active_console: true` on all 9 mutating tools (including `win_gui_clipboard`).

---

## 5. Error Codes & Guarantees

- `Unauthorized` / `untrusted_listener`: invalid token or listener failed v2 mutual HMAC authentication challenge (token never sent to rogue listener).
- `not_initialized`: `--local` listener binary/token not built yet (`win-ssh-gui init --local`).
- `tool_disabled`: MCP tool blocked by `--read-only` or `--disable-tools` server policy.
- `Screen is locked or on secure desktop`: `OpenInputDesktop` detected lock screen, UAC `Consent.exe`, secure screensaver, or disconnected session.
- `input_blocked` / `point_off_screen`: `SendInput`/`WM_CLOSE` blocked by UIPI/UAC, or target coordinate lies outside active monitors / in a multi-monitor dead gap.
- `stale_layout` / `inactive_session` / `stale_element` / `element_not_found`: fail-closed state/annotation guardrails triggered before input injection.
- `invalid_monitor` / `invalid_region` / `invalid_window_rect` / `invalid_argument` / `nested_batch`: explicit validation error (no silent fallback).
- `wait_timeout`: `wait_for` condition not met within `timeout_ms`.
- `read_timeout` / `truncated_request` / `server_busy`: slowloris 5 s line deadline exceeded, EOF before newline, or 32 concurrent slots saturated.

---

## 6. Verification & E2E State-Oracle Suite (`scripts/bench_e2e.py`)

`scripts/bench_e2e.py` is a zero-dependency live E2E functional, security, latency, and resource-leak harness supporting `--mode local` (isolated loopback listener, default port `18803`), `--mode ssh` (non-destructive persistent-SSH vs one-shot CLI benchmark), and `--mode orchestrate-ssh` (stage from Linux/macOS onto Windows via SSH, execute `--mode local`, clean up, then run `--mode ssh`).

It compiles an independent WinForms state-oracle window (`WinSshGui-E2E-Oracle`) via `csc.exe` that records real GUI mutations to disk (`clicks`, `input_text`, `slider_value`, `list_top_index`, `focused`, `dwm_rect`, `closed`) and verifies all **14 MCP tools**, CLI commands, security guardrails (`IsPassword` redaction, `point_off_screen`, `Unauthorized`, `untrusted_listener`, `nested_batch`, `stale_layout`, `--disable-tools`), and Win32 GDI/USER/handle stability (`GetGuiResources`, `GetProcessHandleCount`, `K32GetProcessMemoryInfo`).
