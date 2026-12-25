# Protocol, CLI & MCP Specification (`win-ssh-gui` v4.0.0)

## 1. Transport Architecture

`win-ssh-gui` supports two persistent keep-alive transports to the same Windows loopback listener:

```
Local Windows / VM Agent (--local)         Remote Linux/macOS/Windows Agent (SSH)
   │  Keep-alive TCP 127.0.0.1:<gui_port>     │  Persistent ssh -T -W 127.0.0.1:<gui_port> <ssh_host>
   │  (TCP_NODELAY, ~0.6 ms median ping)      ▼
   │                                       OpenSSH Server on Windows (Session 0)
   └─────────────────────────┬────────────────┘
                             ▼
               TCP 127.0.0.1:<gui_port> (ExclusiveAddressUse + v2-only Mutual HMAC-SHA256)
                             │
                             ▼
                win-ssh-gui.exe (Interactive Session 1+, RunLevel Limited, [MTAThread] + StaWorker)
                (85.5 KB / 87,552 B C# .exe via csc.exe /warn:4 /warnaserror, 0 third-party pip deps, ~24 MB bridge RSS)
```

- **Framing:** Newline-delimited UTF-8 JSON (`\n` terminated) with `TCP_NODELAY` and single-buffer writes. Authenticated v2 connections use `"keep_alive": true` (60 s idle timeout between requests, 5 s strict slowloris per-line deadline once bytes arrive, 1 MB request cap, truncated EOF rejected as `truncated_request`). Both local TCP and SSH pipe clients enforce a **32 MB** response cap.
- **Concurrency:** Accepted sockets run on `ThreadPool` workers (up to 32 concurrent connections; overflow returns `server_busy`). `_inputLock` serializes mutating GUI actions (`click`, `drag`, `scroll`, `type`, `key`, `focus`, `clipboard`; top-level `click_uia` walks UIA outside `_inputLock` before locking for click, and `batch` releases `_inputLock` during `wait_for` steps). `_captureLock` serializes reuse of the two cached 32bpp `DibSurface` buffers (`_capSurface`, `_winSurface`), `_uiaGate` caps concurrent UIA walks at 2, and a dedicated persistent `StaWorker` thread (`MsgWaitForMultipleObjectsEx` pump) handles all `Clipboard`, cached `IVirtualDesktopManager` COM calls, and `SetWinEventHook` callbacks.
- **Authentication (v2-only Mutual HMAC-SHA256 by default):**
  1. Client sends `{"action":"auth_challenge","nonce":"<32-hex>","keep_alive":true}` (zero secrets sent).
  2. Server proves token ownership with `proof = HMAC-SHA256(token, "wsg-srv:" + nonce)` and fresh `server_nonce`.
  3. Client verifies `proof` locally (aborting with `untrusted_listener` if mismatched so the secret is never revealed to a rogue port-squatter) and replies `{"action":"auth","proof":HMAC-SHA256(token,"wsg-cli:"+server_nonce),"keep_alive":true}`.
  4. Once authenticated, subsequent requests on the persistent stream require no plaintext token.
  5. **Strict default:** Both the listener (`_allowV1 = false`) and clients (`allow_v1_fallback = False`) reject plaintext v1 `"token"` authentication by default (`unauthorized` / `untrusted_listener`) in both `--local` and SSH modes. Legacy v1 fallback requires explicit opt-in (`--allow-v1` on `win-ssh-gui.exe`; `--allow-v1-fallback` or `WIN_SSH_GUI_ALLOW_V1_FALLBACK=1` on CLI/MCP).
- **Exactly-once `req_id` deduplication & non-retry timeouts:**
  - CLI/MCP clients attach a 32-hex UUID4 `req_id` to every request.
  - The listener maintains a bounded LRU/TTL `ReqDedupCache` (64 entries / 16 MB / 60 s TTL, skipping `shutdown`). Duplicate in-flight requests await completion; completed replays return the cached response with `"deduplicated": true` without re-running side effects.
  - `PersistentClient` never retries after `TimeoutError` (which surfaces as `error_code: "read_timeout"`), preventing accidental double clicks/types when a slow action is still executing under `_inputLock`.
- **Coordinate System:** Process-level `PER_MONITOR_AWARE_V2` plus per-thread `SetThreadDpiAwarenessContext` guards guarantee strict 1:1 physical pixels across screen rects, screenshots, UIA bounds, window rects, and `SendInput`. All synthetic inputs carry `dwExtraInfo = 0x57534732`.
- **Physical User Kill-Switch:** `batch` and `drag` track the last expected physical cursor position via thread-local state (`GetCursorPos`). If the cursor shifts by **`> 40 px`** (Euclidean distance `sqrt(dx² + dy²)`) between `batch` steps or between `drag` interpolation steps, the listener aborts fail-closed (releasing held mouse buttons in `finally`) and returns `error_code: "user_interrupted"`, `delta_px`, `threshold_px` (`40`), and `failed_step_index` / `completed_steps` for batches.

---

## 2. CLI Commands (`win-ssh-gui`)

Global/shared connection flags (`--local`, `--gui-port`, `--local-dir`, `--token-file`, `--config`, `--allow-v1-fallback`) may be passed either before or after any subcommand.

- `init [--local] [--no-task] [--source <path>]`: Compiles modular `windows/*.cs` via `csc.exe /warn:4 /optimize` (**85.5 KB / `87,552` B**, zero WPF assembly refs, compiled to `.new` before swapping so build errors never kill a running listener), registers an interactive `AtLogOn` task (unless `--no-task`), starts the listener, and verifies `ping`.
- `doctor [--local]`: Outputs JSON diagnostics (OS, Python, `csc.exe` or `ssh`/`scp`, `.exe` size, token symlink/junction check, `ping` latency, session & lock state).
- `mcp-config [--local] [--client antigravity|claude|codex|cursor|json]`: Read-only generator emitting PyPI `uvx --from win-ssh-gui win-ssh-gui-mcp` configs (adding `--local --auto-init` in local mode) with properly quoted shell/Windows CLI snippets.
- `ping`, `status`, `shot`, `uia`, `wait-for`, `focus`, `click`, `click-uia`, `drag`, `scroll`, `type`, `key`, `clipboard`, `batch`, `shutdown`.
- Secret-safe text input: `type --text-file <path|->` and `clipboard set --text-file <path|->` read UTF-8 text from a file or `stdin` (`-`) instead of command-line arguments.

---

## 3. Request Actions (JSON Protocol)

### `ping`
Health check returning `version`, `pid`, `port`, `ram_mb` (via `K32GetProcessMemoryInfo`), `locked`, `session_id`, `is_active_console`, `active_hwnd`, 12-char `layout_hash`, `req_id`, and `exec_ms`.

### `status`
Returns `locked` (`OpenInputDesktop`), `session_id`, `is_active_console`, `layout_hash`, `active_window_on_current_desktop`, `screen` (foreground window/process/PID/`active_hwnd`, `GetGUIThreadInfo` caret telemetry `caret_rect`/`caret_blinking`, `in_menu_mode`, `in_popup_menu`, `focused_control_hwnd`, and optional `modal_popup` from `GW_ENABLEDPOPUP`), `monitors` (via `EnumDisplayMonitors` with physical rect and `dpi_x`/`dpi_y`), and up to 30 visible non-cloaked top-level `windows` (with `hwnd` and physical `rect`) via single-pass `EnumWindows` + `DWMWA_CLOAKED` + `QueryFullProcessImageName`.

### `shot`
Captures primary monitor (`monitor: -1`), explicit monitor (`0, 1, ...`), full desktop (`virtual_screen: true`), foreground window (`active_window: true`), explicit physical rectangle (`region: [x, y, width, height]`), or an **occluded background window** via `PrintWindow(PW_RENDERFULLCONTENT)` without stealing focus using string `window: "<query>"` or structured selectors (`process`, `title_regex` with 200 ms ReDoS timeout, `exclude_title`, `hwnd`; fails with `window_minimized` if minimized, `target_hung` if unresponsive).
- **32bpp `CreateDIBSection` + `StretchBlt(STRETCH_HALFTONE)`** resizing (`max_width`) into cached `_capSurface`/`_winSurface` surfaces, zero-copy `ms.GetBuffer()` Base64, and exact full-frame BGR `ComputeFrameHash` (detects single-character pixel changes reliably).
- `if_changed_from: "<16-hex>"`: skips JPEG/PNG encoding and returns `{"ok":true,"unchanged":true,"frame_hash":"..."}` when unchanged.
- `annotate: true` (`annotate_max`, default 60 in `full` / 40 in `--profile core`, prioritizing interactive roles over decorative `Text` nodes): overlays high-contrast role-colored Set-of-Marks boxes + inset `[1..N]` badges with 1px dark outer halo and 1px white border directly inside each element's bounding box in memory (including active popup menus, preventing badge spillover on dense grids) and returns `annotated: true`, `annotation_id`, and indexed `elements` (60 s server-side TTL cache for 0-ms `uia_index` clicks/typing; MCP responses serialize compact JSON omitting redundant `center`, default `enabled: true`, and empty `id`/`value`/`access_key`/`accelerator_key`).
- **Physical `shot_rect`:** `shot_rect` is strictly physical `[x, y, orig_width, orig_height]`, while `shot_size` is the encoded image `[width, height]`.

### `uia`
Walks the foreground window's UI Automation tree (plus visible popup menus/dropdowns via `FindVisiblePopupMenuWindows`) using pure native COM **`CUIAutomation8` (`IUIAutomation2`)** with `put_ConnectionTimeout(500)` and `put_TransactionTimeout(500)` (zero WPF `UIAutomationClient.dll` dependency; never uses `TreeScope.Subtree`). Includes a one-shot 150 ms retry for lazy Chromium/Edge/Electron AXTree hydration (`Chrome_WidgetWin_1` or `chrome`/`msedge`/`electron`/`code` returning `<= 8` controls with no `Document`/`Hyperlink`). Enforces `IsHungAppWindow` (`target_hung`), `RuntimeId` cycle guard, `IsPassword` value redaction, interactive control types (`Button`, `Edit`, `CheckBox`, `RadioButton`, `MenuItem`, `TabItem`, `Hyperlink`, `ListItem`, `ComboBox`, `TreeItem`, `Document`, `Text`, `DataItem`, `Slider`, `Spinner`, `SplitButton`, `HeaderItem`), **`accelerator_key`** (`30006`) & **`access_key`** (`30007`) extraction (omitted when empty), hard outer wall-clock `timeout_ms` (`200..10000`), and `_uiaGate` concurrency cap. Reports `uia_backend: "com_uia8"` and `layout_hash`. In MCP (`win_gui_uia`), opt-in `cache_ttl_ms` (`0..60000`, default `0`) serves LRU-cached snapshots after fast `ping` validation (`layout_hash` + `active_hwnd` + unlocked), opt-in `diff_only: true` returns compact `{diff, changed, added, removed, updated, unchanged_count}` against the prior snapshot, and any mutating action on that target immediately invalidates cached entries.

### `wait_for`
Polls on the Windows side **outside `_inputLock`** until all specified conditions match (`window_title`, `active_window`, `window_closed`, structured window selectors `process`/`title_regex`/`exclude_title`/`hwnd`, `uia_text` + optional `role`, `frame_change` + optional `from_frame_hash`/`monitor`/`region`/`capture_active_window`/`max_width`) within `timeout_ms` (`200..30000` top-level; clamped `<= 15000` inside `batch` with a 60 s cumulative budget) at `poll_ms` (`50..2000`, default `200`).
- `window_closed`: matches once no visible non-cloaked top-level window matches the substring (combinable with structured selectors `process`/`title_regex`/`exclude_title`/`hwnd` and other predicates).
- Uses `SetWinEventHook` (`EVENT_SYSTEM_FOREGROUND`, `EVENT_OBJECT_NAMECHANGE`, `WINEVENT_OUTOFCONTEXT`) when waiting on window predicates (`event_driven: true`), waking immediately on window events rather than burning CPU polling.
- Supports fused `want_shot` (`shot_active_window` without colliding with `active_window` wait query, and `shot_max_width` without overwriting `frame_change`'s `max_width`); fails cleanly with `error_code: "wait_timeout"` on timeout.

### `focus`
Single-pass `EnumWindows` (or O(1) exact `hwnd` lookup) matching `query` and/or structured selectors (`process`, `title_regex` with 200 ms timeout, `exclude_title`, `hwnd`), skipping suspended `DWM_CLOAKED_APP` ghosts and preferring the current virtual desktop. Supports `state` (`focus`, `maximize`, `minimize`, `restore`, `close`), optional physical `rect`, fail-closed guardrails, and fused `want_shot`.
- **Safe `state: "close"` & `window_not_found` hints:** refuses to close if more than 1 window matches the selector, returning `error_code: "ambiguous_match"`, `matched_count`, and up to 20 `candidates`. When no window matches (`window_not_found`), includes up to 5 visible `open_windows` titles for immediate recovery on localized desktops.
- **Hung & elevation guards:** checks `IsHungAppWindow` (`target_hung`) and `CheckTargetWindowAccess` (`target_elevated`) before mutating.
- **Windows 11 foreground-lock fallback (`FocusWindowPreserveState`):** verifies `GetForegroundWindow() == hwnd` after `SwitchToThisWindow` + `SetForegroundWindow`. If blocked, safely attaches input threads (`AttachThreadInput` with hung-thread skip and guaranteed `finally` detach), invokes `AllowSetForegroundWindow(-1)` + `BringWindowToTop` + `SetForegroundWindow`, and falls back to a checked unassigned VK `0xE8` `SendVkCombo` (avoiding Alt `0x12` menu bar activation). Reports `focused_verified: true|false` and `focused.hwnd`.

### `click` / `click_uia`
- `click`: left, right, double, or **middle** click at physical `(x, y)` OR annotated `uia_index` (+ optional `annotation_id`, failing with `stale_element` if window/layout/TTL changed). Validates coordinates via `MonitorFromPoint(MONITOR_DEFAULTTONULL)` (`point_off_screen`), checks target integrity/hung state (`target_elevated`/`target_hung`), and performs a `WindowFromPoint` hit-check returning `hit{process,pid,title,hwnd}` plus optional **`expect_process` / `expect_pid` / `expect_hwnd`** guardrails (`wrong_target` if mismatch).
- `click_uia`: walks foreground UIA outside `_inputLock`, ranks candidates, re-checks guardrails + optional `expect_process`/`expect_pid`/`expect_hwnd` inside `_inputLock`, and clicks element center (supports `right`, `double`, `middle`).
- Both support fused `want_shot` (`shot_max_width`, `shot_active_window`, `shot_annotate`).

### `drag` / `scroll`
- `drag`: requires explicit integer `x1, y1, x2, y2` (failing closed with `invalid_argument` across both `screen` and `shot` modes if missing or non-integer), validates `(x1, y1)` and `(x2, y2)` via `MonitorFromPoint`, enforces optional **`expect_process` / `expect_pid` / `expect_hwnd`** (`wrong_target` at start point), checks target access, checks physical cursor drift (`> 40 px` -> `user_interrupted`) before press, every step, and release, and wraps button release in `try/finally` so mouse-up is guaranteed even on error or user interruption.
- `scroll`: validates `(x, y)` via `MonitorFromPoint`, enforces optional **`expect_process` / `expect_pid` / `expect_hwnd`** (`wrong_target`), and injects vertical (`delta`, `MOUSEEVENTF_WHEEL`) and/or horizontal (**`delta_x`**, `MOUSEEVENTF_HWHEEL`) wheel events.

### `type` / `key`
- `type`: enforces optional **`expect_process` / `expect_pid` / `expect_hwnd`** on the foreground window (or target point when `uia_index > 0`), failing closed with `wrong_target` before any keystrokes. Uses adaptive `SendInput` (`KEYEVENTF_UNICODE`: 64-char chunks with 5 ms pacing on Win32/WinForms/Chrome/cmd, and per-char pacing with 5 ms + `SendMessageTimeout(WM_NULL, SMTO_ABORTIFHUNG, 100 ms)` message-loop sync on WinUI3 `RichEditD2DPT`/XAML/UWP targets, preserving atomic `[hiD, hiU, loD, loU]` UTF-16 surrogates), optional 1-based `uia_index` click-before-type (emitting `"warning": "uia_index matched non-editable role=<Role>"` when targeting non-editable controls like `Button`/`MenuItem`/`TabItem`), `clear`, `paste` (recommended for long quoted paths / Run dialogs; multi-format `DataObject` preservation + `SetClipboardTextNoHistory` + `paste_delay_ms` default 150 ms + `GetClipboardSequenceNumber` restore guard), `press_enter`, and `want_shot`.
- `key`: enforces optional **`expect_process` / `expect_pid` / `expect_hwnd`** on the foreground window (`wrong_target`), strict state-machine combo parser (`+`, `Ctrl++`, `Ctrl+Shift++`, `PageUp`, `CapsLock`, `LWin`, `Apps`, `F1`-`F24`, `Num0`-`Num9`, media/browser keys) with `MapVirtualKey` hardware `wScan`. Inside `batch` steps (and in C# `case "key"`), `"key"` and `"keys"` aliases are normalized to `"combo"` when `"combo"` is omitted or empty.

### `clipboard`
Strictly validates `mode` (`"get"` or `"set"`, else `invalid_argument`), runs on persistent `StaWorker`, enforces fail-closed `expected_layout_hash` / `require_active_console` guardrails, refuses `mode: "get"` with **`error_code: "clipboard_private"`** when `ExcludeClipboardContentFromMonitorProcessing` is present, and verifies `mode: "set"` via STA readback returning **`clipboard_len`** and **`verified: true`**.

### `batch` / `sleep` / `shutdown`
- `batch`: up to 100 steps in one round-trip, non-weakening guardrails, top-level **`expect_process` / `expect_pid` / `expect_hwnd`** inherited by every input step (`click`, `click_uia`, `drag`, `scroll`, `type`, `key`) unless overridden on the step, ergonomic alias normalization (`key`/`keys` -> `combo`, `click_uia` with `uia_index` and no `query` -> `click`), physical user kill-switch (`> 40 px` cursor shift between steps -> fail-closed `user_interrupted` with `failed_step_index`/`completed_steps`), conditional **`wait_for`** steps executed outside `_inputLock` (`timeout_ms <= 15000`, 60 s cumulative wait budget), nested `batch` rejected (`nested_batch`), `shutdown` forbidden inside `batch`, skips redundant `AttachPostAction` on intermediate steps without `want_shot`, and supports final `want_shot`.

---

## 4. MCP Server Adapter (`win-ssh-gui-mcp`)

Exposes **14 tools** (`--profile full`, default, **`15,299` chars / ~3.8K tokens**) or **7 main tools** (`--profile core`, **`7,840` chars / ~1.96K tokens**) over stdio JSON-RPC 2.0 (negotiating `2025-11-25`, `2025-06-18`, `2025-03-26`, `2024-11-05` newest-first) with bounded concurrent `ThreadPoolExecutor` dispatch (`max_workers=min(8, max(2, len(targets)))`), per-target serialization locks, and atomic locked stdout JSON-RPC replies:
- `InitializeResult.instructions` (optimal agent loop, `coord_space='shot'` and physical coordinate formula, error recovery, untrusted screen data rule).
- **Shot-space coordinate mapping (`coord_space: "shot"`):** supported in Python MCP on `win_gui_click`, `win_gui_drag`, `win_gui_scroll`, `win_gui_batch` (top-level and per-step), and `win_gui_recipe` with zero C# binary overhead. Maps `[0..width-1, 0..height-1]` coordinates from the most recent screenshot (`win_gui_shot` or fused `want_shot=true`) via `shot_rect[0] + img_x * scale_x` / `shot_rect[1] + img_y * scale_y`, auto-attaches the shot's `expected_layout_hash` when omitted, and fails closed with `no_shot_context` (no cached shot) or `point_off_screen` (out of shot bounds).
- 100% parameter descriptions across all tool `inputSchema`, compact `win_gui_batch.steps.items` (`additionalProperties: true`, zero `oneOf`/`anyOf`), and all 4 `outputSchema`s; strict validators (`_as_bool`, `_as_int`, `_as_str`); standard MCP `title` & `annotations`; JSON-RPC `-32602` for unknown tool names.
- **`outputSchema` + `structuredContent` strictly on the 4 non-image tools** (`win_gui_ping`, `win_gui_status`, `win_gui_uia`, `win_gui_clipboard`) when `ok: true`; **never** emitted on `win_gui_shot`, `want_shot` tools, or error responses (preserving Codex CLI image rendering).
- **1-command `--auto-init` (`--local` mode):** automatically invokes `init --local --no-task` (quiet, race-safe locked, once per endpoint) if the local listener is not yet initialized or unreachable on the first tool call, then retries the call seamlessly. Never triggers on `untrusted_listener`, `locked`, `unauthorized`, `read_timeout`, or `user_interrupted`.
- **Profiles & Policy controls:**
  - `--profile core` / `WIN_SSH_GUI_PROFILE=core`: exposes the 7 main tools (`win_gui_status`, `win_gui_shot`, `win_gui_click`, `win_gui_type`, `win_gui_key`, `win_gui_focus`, `win_gui_batch`) while keeping all actions usable as steps inside `win_gui_batch`.
  - `--recipes` / `WIN_SSH_GUI_RECIPES=1` (+ optional `--recipes-dir` / `WIN_SSH_GUI_RECIPES_DIR`): opt-in (default off, 0 default token overhead) safe JSON recipe layer (`win_ssh_gui/recipes.py`) exposing 1 compact tool **`win_gui_recipe`** (`mode`: `list|get|save|delete|run`, `name`, `process`, `description`, `steps`, `params`, `want_shot`, `dry_run`). Enforces regex name validation (`^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$`), `Path.resolve().is_relative_to()` confinement, symlink/junction refusal (`symlink_refused` / `path_outside_recipes_dir`), atomic writes (`<= 50` steps, `<= 32 KB`), `shutdown`/nested `batch`/`recipe` rejection, non-recursive `{param}` substitution, recipe `process` -> `expect_process` propagation, `dry_run` preview, and per-step `--disable-tools`/`--read-only` checks before executing through `win_gui_batch`.
  - `--targets <json-file>` / `WIN_SSH_GUI_TARGETS`: opt-in (default off, 0 extra tokens and 0 C# bytes when omitted) multi-target routing in the Python MCP layer. Loads a validated JSON map of target names to target configs (`host`, `user`, `port`/`ssh_port`, `identity`/`key`, `gui_port`, `local`, `auto_init`, `config`, `description`, plus optional `"default"`), adds an optional `target` enum parameter to GUI tools, and exposes a compact read-only **`win_gui_targets`** tool (`outputSchema` + `structuredContent`). Distinct targets execute concurrently via a bounded worker pool while each target has a dedicated execution lock, isolated `PersistentClient` transport, isolated `_shot_meta` cache (`coord_space="shot"` + sticky `active_window`), and isolated UIA snapshot cache; unrecognized target names fail closed with `unknown_target`, and path traversal, symlinks/junctions, or malformed configs are rejected on startup.
  - `--read-only` / `WIN_SSH_GUI_READ_ONLY=1`: exposes ONLY the **5 read-only tools** (`win_gui_ping`, `win_gui_status`, `win_gui_shot`, `win_gui_uia`, `win_gui_wait_for`; 2 tools when combined with `--profile core`; when combined with `--recipes`, allows `list`/`get` and read-only recipe steps while blocking `save`, `delete`, and mutating steps with `tool_disabled`).
  - `--disable-tools <csv>` / `WIN_SSH_GUI_DISABLE_TOOLS`: hides and blocks named tools (`tool_disabled`), enforced per step inside `win_gui_batch` and blocking `win_gui_type(uia_index>0)` when `win_gui_click` is disabled.
  - `--require-active-console` / `WIN_SSH_GUI_REQUIRE_ACTIVE_CONSOLE=1`: enforces `require_active_console: true` on all 9 mutating tools (including `win_gui_clipboard`).

---

## 5. Error Codes & Guarantees

Every error response includes structured `error_code`, concise `error`, and (enriched by the MCP adapter via `ERROR_HINTS`) actionable `hint` and boolean `retryable`:
- `user_interrupted`: physical user moved the mouse `> 40 px` during `batch` or `drag` (`delta_px`, `threshold_px: 40`, `retryable: false`).
- `unauthorized` / `untrusted_listener`: invalid token, plaintext v1 rejected by v2-only default, or listener failed v2 mutual HMAC authentication challenge (token never sent to rogue listener).
- `not_initialized`: `--local` listener binary/token not built yet (`win-ssh-gui init --local` or `--auto-init`).
- `tool_disabled`: MCP tool (or batch step / `type(uia_index)`) blocked by `--read-only` or `--disable-tools`.
- `locked`: `OpenInputDesktop` detected lock screen, UAC `Consent.exe` secure desktop, secure screensaver, or disconnected session.
- `target_elevated` / `input_blocked` / `target_hung`: target runs elevated (UIPI/Admin), `SendInput`/`WM_CLOSE`/`SetWindowPos` blocked by UIPI/UAC, or `IsHungAppWindow` detected an unresponsive window.
- `wrong_target` / `ambiguous_match` / `clipboard_private`: `expect_process`/`expect_pid`/`expect_hwnd` mismatch before input (`click`/`click_uia`/`drag`/`scroll`/`type`/`key`/`batch`), >1 window matched `focus(state="close")`, or clipboard marked private by a password manager.
- `point_off_screen` / `no_shot_context` / `stale_layout` / `inactive_session` / `stale_element` / `element_not_found` / `window_not_found` / `window_minimized`: fail-closed coordinate, session, layout, annotation, or window guards.
- `invalid_monitor` / `invalid_region` / `invalid_window_rect` / `invalid_argument` / `nested_batch` / `request_too_large`: explicit validation error (no silent fallback).
- `invalid_recipe_name` / `path_outside_recipes_dir` / `symlink_refused` / `recipe_not_found` / `recipe_too_large` / `recipe_invalid` / `missing_recipe_param`: fail-closed `--recipes` validation and containment errors.
- `unknown_target`: requested `target` name is not configured (or `--targets` is not enabled).
- `wait_timeout` / `capture_failed` / `read_timeout` / `truncated_request` / `server_busy` / `internal_error`.

---

## 6. Verification & E2E State-Oracle Suite (`scripts/bench_e2e.py`)

`scripts/bench_e2e.py` is a live E2E functional, multi-app, security, latency, and resource-leak harness with zero third-party pip dependencies (Python 3.9+ and built-in .NET 4.x `csc.exe`) supporting `--mode local` (isolated loopback listener, default port `18803`), `--mode ssh` (non-destructive persistent-SSH vs one-shot CLI benchmark), and `--mode orchestrate-ssh` (stage from Linux/macOS onto Windows via SSH, execute `--mode local`, clean up, then run `--mode ssh`).

It compiles an independent WinForms state-oracle application (`WinSshGui-E2E-Oracle`, plus an intentionally hung Win32 window and real Windows 11 Calculator automation) and verifies **63 local checks** across all **14 MCP tools**, `--profile core`, CLI `--text-file`/stdin, physical user kill-switch (`user_interrupted` in both `batch` and `drag` with guaranteed mouse-up release), security guardrails (`IsPassword` redaction, v2-only default rejecting valid v1 tokens, `untrusted_listener`, `req_id` dedup, global `expect_process`/`expect_pid`/`expect_hwnd` `wrong_target`, batch `wait_for`, structured selectors + ReDoS-safe regex, `clipboard_len`/`verified`, UIA `accelerator_key`/`access_key`, `ambiguous_match`, `point_off_screen`, `nested_batch`, `stale_layout`, `target_hung` in `<300 ms`, occluded `PrintWindow`, `--disable-tools`), and 50-op Win32 GDI/USER/handle stability (`GDI +0`, `USER +0`, `Handles +0`, `Threads +0`).
