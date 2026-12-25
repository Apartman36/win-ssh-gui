# Changelog

## [4.0.0] - 2026-12-25
Modular C# & MCP architecture, concurrent per-target MCP dispatch, opt-in UIA snapshot caching & structural diff mode, and sticky `active_window` post-action shot inheritance (**`87,552` bytes / `85.5 KB` `< 88 KB`**, `0` compiler warnings, `0` third-party pip deps):

- **Modular C# Listener & MCP Server Architecture (`windows/*.cs`, `win_ssh_gui/mcp/*.py`):**
  - Split the single-file C# listener into 6 focused partial-class modules (`Program.cs`, `ProtocolAuth.cs`, `WindowManager.cs`, `CaptureAndSoM.cs`, `InputSend.cs`, `UiaTree.cs`), compiling to the exact same **`87,552` B (`85.5 KB`)** single `.exe` via built-in `csc.exe /warn:4 /warnaserror /optimize` with zero WPF/NuGet deps.
  - Split the MCP server into `win_ssh_gui/mcp/` (`schemas.py`, `coord_space.py`, `targets.py`, `uia_cache.py`, `handlers.py`, `server.py`) while keeping `mcp/win_ssh_gui_mcp.py` as a 100% backwards-compatible stdio entrypoint shim.
- **Concurrent Per-Target MCP Dispatch (`win_ssh_gui/mcp/server.py`, `win_ssh_gui/mcp/targets.py`, `win_ssh_gui/mcp/handlers.py`):**
  - Replaced the single-threaded synchronous `stdin` loop with a bounded `ThreadPoolExecutor` (`max_workers=min(8, max(2, len(targets)))`, with graceful EOF drain of in-flight futures and clean client shutdown) and dedicated `_REPLY_LOCK` framing in `reply()` so concurrent JSON-RPC responses never interleave.
  - Added per-target execution locks (`get_target_lock`) so calls to distinct targets (`--targets`) run in parallel while calls to the same target remain strictly serialized (preventing focus/mouse/ControlMaster races).
- **Opt-In UIA Snapshot Cache & Structural Diff Mode (`win_ssh_gui/mcp/uia_cache.py`, `win_gui_uia`, `windows/Program.cs`):**
  - Added opt-in `cache_ttl_ms` (`0..60000`, default `0` = off) and `diff_only` (`boolean`, default `false`) to `win_gui_uia` (100% backwards-compatible; `--profile full`: `15,299` chars, `--profile core`: `7,840` chars unchanged).
  - Bounded 32-entry LRU cache keyed by `(target, selector, depth, max, format)`: when `cache_ttl_ms > 0`, validates via fast `ping` (`layout_hash` + `active_hwnd` + unlocked state) and returns cached UIA with `"cached": true, "cache_age_ms": <int>`.
  - `diff_only=true` compares fresh UIA controls against the prior snapshot using stable two-pass identity matching, returning compact `{ok, diff: true, changed, added, removed, updated, unchanged_count}` (or full snapshot with `diff: false` on first call to seed the cache).
  - Any mutating action on a target (`click`, `click_uia`, `type`, `key`, `drag`, `scroll`, `batch`, `focus`, `shutdown`, `clipboard set`, `recipe run`) immediately invalidates cached UIA entries for that target.
  - Added `active_hwnd` to `ping` and `layout_hash` to `uia` in `windows/Program.cs` (`+0` compiled binary bytes).
- **Sticky `active_window` Inheritance on Fused `want_shot` (`win_ssh_gui/mcp/coord_space.py`, `win_ssh_gui/mcp/handlers.py`):**
  - After `win_gui_shot(active_window=true)`, subsequent `want_shot=true` actions on the same target automatically inherit `shot_active_window=true` (isolated per target; overridable with explicit `shot_active_window=false` or reset by full-screen/region/PrintWindow shots).

## 3.4.0 - 2026-12-24
8K local-VLM context diet, Chromium/Edge/Electron lazy AXTree warm-up, fail-closed `batch drag` validation, and ergonomics fixes from the 32-run Windows 11 canary matrix (`87,552` bytes / `85.5 KB` `< 88 KB`, `0` compiler warnings, `172` unit tests):

- **Compact Set-of-Marks (`win_gui_shot(annotate=true)`) JSON Diet & Interactive Role Priority (`mcp/win_ssh_gui_mcp.py`, `windows/win-ssh-gui.cs`):**
  - Switched MCP tool text responses to compact JSON (`separators=(",", ":")`) and stripped redundant/default element fields (`center` derivable from `rect`, `enabled: true`, empty `id`/`name`/`value`/`access_key`/`accelerator_key`).
  - Added optional `annotate_max` parameter (`1..120` in `win_gui_shot`, default `40` in `--profile core` / `60` in `--profile full`) and updated `AnnotateBitmapWithUia` to prioritize interactive roles ahead of decorative `Text` nodes before capping, slashing annotated `elements[]` payload size by ~65-75% on rich Win11 UIs (Paint, Save Dialog, File Explorer).
- **Chromium / Edge / Electron Lazy AXTree Retry (`windows/win-ssh-gui.cs`):**
  - Updated `GetUiaElements` to detect fresh Chromium-family windows (`Chrome_WidgetWin_1` or `chrome`/`msedge`/`electron`/`code`) whose first COM `CUIAutomation8` walk returns `<= 8` controls with no `Document`/`Hyperlink` nodes, sleeping `150 ms` once and re-walking so DOM controls appear on the very first `win_gui_shot(annotate=true)` or `win_gui_uia`.
- **Fail-Closed `batch drag` Validation & Batch Ergonomics (`windows/win-ssh-gui.cs`, `mcp/win_ssh_gui_mcp.py`, `cli/win-ssh-gui`):**
  - Enforced explicit integer `x1, y1, x2, y2` on `drag` and `batch` `"drag"` steps in both `coord_space="screen"` and `coord_space="shot"`, returning `invalid_argument` instead of silently dragging `(0,0)->(0,0)`.
  - Added compact step parameter legend (`drag:{x1,y1,x2,y2}, scroll:{x,y,delta}, key:{combo}`) to `win_gui_batch.description` for `--profile core` (`7,840` chars core / `15,128` chars full, 100% Glama Quality A).
  - Normalized `{"action": "click_uia", "uia_index": N}` (without `query`) in `batch` steps to `{"action": "click", "uia_index": N}` across MCP and CLI while preserving `--disable-tools win_gui_click` policy enforcement.
- **Action Response Diet, Non-Editable `win_gui_type` Warning & Localized `window_not_found` Hints (`mcp/win_ssh_gui_mcp.py`, `windows/win-ssh-gui.cs`):**
  - Trimmed noisy default booleans (`locked: false`, `screen.in_menu_mode: false`, `screen.in_popup_menu: false`, `screen.active_window_on_current_desktop: true`) and redundant `matched.center`/`matched.enabled` from action responses while preserving `ok`, `action`, `screen.active_window`/`active_process`, `matched`, errors, `shot_meta`, and `ping`/`status` `locked`.
  - Emitted compact `"warning": "uia_index matched non-editable role=<Role>"` when `win_gui_type(uia_index=...)` clicks a non-editable control (`Button`, `MenuItem`, `TabItem`, etc.).
  - Tightened `uia_index` schema and runtime validation to `minimum: 1` across `win_gui_click` and `win_gui_type`.
  - Included up to 5 visible `open_windows` titles on `window_not_found` errors (`focus` and background `shot`) for immediate recovery on localized desktops.

## 3.3.1 - 2026-12-24
Real-app Windows 11 reliability fixes caught during live local VLM benchmarking (`87,552` bytes / `85.5 KB` `< 88 KB`, `0` compiler warnings, `0` MCP token overhead, `165` unit tests):

- **WinUI3 / `RichEditD2DPT` Unicode Typing Reliability (`windows/win-ssh-gui.cs`):**
  - Fixed `SendInput(KEYEVENTF_UNICODE)` burst corruption (>12 chars repeating trailing characters) in Windows 11 WinUI3 Notepad (`RichEditD2DPT`) and XAML/UWP inputs (`InputSite`, `CoreWindow`, `Xaml`, `WinUI`, `ApplicationFrame`, `Notepad`).
  - `SendUnicodeText` now detects WinUI3/UWP focused controls via `GetGUIThreadInfo` + `GetWindowClassName` and paces Unicode characters per character (keeping UTF-16 surrogate pairs atomic) with 5 ms sleep plus `SendMessageTimeout(hwndFocus, WM_NULL, SMTO_ABORTIFHUNG, 100 ms)` message-loop synchronization so Direct2D repaints and emoji font loads never corrupt subsequent `VK_PACKET` characters.
  - Classic Win32, WinForms, Chrome/Electron, and `cmd.exe` targets retain full 64-char batched bursts with zero latency regression.
  - Verified live on Windows 11 Build 26300 `notepad.exe` without `--paste` (`5/5` exact bilingual `win-ssh-gui v3.3.1: Привет мир 42` + surrogate emoji verified via UIA `Document.value`).
- **Dense-Grid Set-of-Marks Badge Placement & Halo Contrast (`windows/win-ssh-gui.cs`):**
  - Fixed Set-of-Marks (`shot --annotate`) badges spilling above dense grid controls (`dy - bh`) into adjacent button rows (e.g. Windows 11 Calculator 4x6 keypad).
  - `AnnotateBitmapWithUia` now insets badges cleanly inside each element's bounding rectangle (`+3 px` when `dw >= bw + 6` / `dh >= bh + 6`, `+2 px` when `>= +4`, clamped strictly inside image bounds) and adds a crisp 1px dark outer halo (`haloPen`) around the 1px white badge border for high visual separation on both light and dark UIs.

## 3.3.0 - 2026-12-24
Opt-in multi-target MCP routing (`--targets`) with zero default token overhead and batch `key`/`keys` -> `combo` alias normalization:

- **Opt-In Multi-Target Routing (`--targets` / `WIN_SSH_GUI_TARGETS`, `mcp/win_ssh_gui_mcp.py`, `cli/win-ssh-gui`, 0 C# bytes):**
  - Disabled by default: when `--targets` (and `WIN_SSH_GUI_TARGETS`) are omitted, `tools/list` schema and token count remain byte-for-byte unchanged (`14` tools / `15,016` chars in `full`, `7` tools / `7,728` chars in `core`, 100% Glama Quality A intact).
  - Pass `--targets <json-file>` (or `WIN_SSH_GUI_TARGETS=<json-file>`) mapping named targets (`{host, user, port/ssh_port, identity/key, gui_port, local, auto_init, config, description, ...}` plus optional `"default"`) to expose an optional `target` enum parameter (with Glama-A description) on GUI tools and a compact read-only `win_gui_targets` tool (`outputSchema` + `structuredContent`).
  - Routes each tool call (including `win_gui_click_uia` and `win_gui_recipe(mode="run")`) through an isolated per-target `PersistentClient` keep-alive connection and an isolated per-target `_shot_meta` cache (`coord_space="shot"` never bleeds across machines).
  - Fails closed with `error_code: "unknown_target"` on unrecognized target names, and rejects path traversal (`..`), symlinks/junctions, SSH option injection (`-` prefixes), unknown keys, and malformed JSON configs on startup.
- **Batch `key` / `keys` -> `combo` Alias Normalization (`mcp/win_ssh_gui_mcp.py`, `cli/win-ssh-gui`, `windows/win-ssh-gui.cs`):**
  - Normalized `{"action": "key", "key": "Ctrl+t"}` and `{"action": "key", "keys": "Ctrl+t"}` to `"combo"` across MCP (`win_gui_batch`, `win_gui_recipe`), CLI (`batch`), and the C# listener (`case "key"`), keeping explicit `"combo"` authoritative and keeping compiled `win-ssh-gui.exe` strictly `< 88,000` bytes with `0` compiler warnings.

## 3.2.0 - 2026-12-23
Ergonomics, reliability, and security hardening release adding shot-space coordinate mapping (`coord_space="shot"`), `wait_for(window_closed="...")`, full `--disable-tools` secondary-capability parity, clipboard privacy & GDI disposal fixes, Docker/OpenSSF Scorecard hardening, and head-to-head Windows 11 + local VLM benchmarks:

- **Shot-Space Coordinate Mapping (`coord_space="shot"`, `mcp/win_ssh_gui_mcp.py`, 0 C# bytes):**
  - Added `coord_space` (`"screen"` default or `"shot"`) to `win_gui_click`, `win_gui_drag`, `win_gui_scroll`, `win_gui_batch` (top-level and per-step), and `win_gui_recipe`.
  - Automatically maps `[0..width-1, 0..height-1]` downscaled screenshot coordinates using the most recent screenshot's `shot_rect`, `scale_x`, and `scale_y` (from `win_gui_shot` or any fused `want_shot=true` response), attaches the cached `expected_layout_hash` when omitted, and fails closed with `no_shot_context` (no prior shot) or `point_off_screen` (out of shot bounds).
  - Kept full 14-tool MCP schema + instructions even leaner at **`15,016` chars** (`--profile core`: **`7,728` chars**) with 100% Glama Quality A parameter descriptions.
- **Event-Driven `wait_for(window_closed="...")` (`windows/win-ssh-gui.cs`, `cli/win-ssh-gui`, `mcp/win_ssh_gui_mcp.py`):**
  - Added `window_closed` predicate (`--window-closed` in CLI, `window_closed` in `win_gui_wait_for` and `batch` steps) to wait until no visible non-cloaked top-level window matches the query (combinable with structured selectors `process`, `title_regex`, `exclude_title`, `hwnd`, and other `wait_for` predicates).
- **Windows Listener Correctness & Clipboard Privacy (`windows/win-ssh-gui.cs`):**
  - Updated `SetClipboardTextNoHistory(text, excludeMonitor)` to attach `ExcludeClipboardContentFromMonitorProcessing` during `type --paste` (matching `docs/SECURITY.md`) and switched `OP_CLIP_SET` (`clipboard set`) to `SetClipboardTextNoHistory(toSet, false)` so clipboard writes skip Windows `Win+V` history and Cloud Clipboard without breaking subsequent `clipboard get`.
  - Disposed `ClipboardSnapshot.ClonedImage` on exception inside `CaptureClipboardOnSta()` to prevent a GDI `Bitmap` leak if writing to the clipboard throws.
  - Guarded foreground `_annotMap` / `_annotHwnd` cache updates in `AnnotateBitmapWithUia()` so annotated background `PrintWindow` shots (`shot --window ... --annotate`) do not overwrite the foreground click-by-index cache.
  - Normalized `action` (`Trim().ToLowerInvariant()`) in `HandleClientWorker()` so uppercase/whitespace `"SHUTDOWN"` properly skips `ReqDedupCache` and closes the connection.
- **Docker Build Hygiene, CI Token Hardening & Doc Sync (`.dockerignore`, `Dockerfile`, `.github/workflows/publish-pypi.yml`, `docs/SPEC.md`, `docs/SECURITY.md`):**
  - Added `.dockerignore` excluding `.git`, `.github/*` (keeping `!.github/requirements-docker.txt`), `assets/`, `benchmarks/`, `docs/`, `scripts/`, `tests/`, and build artifacts from the Docker build context and image.
  - Removed `chown -R appuser:appuser /app` from `Dockerfile` so the editable `/app` source tree stays root-owned read-only at runtime under `USER appuser`.
  - Added `persist-credentials: false` to `actions/checkout` steps in `.github/workflows/publish-pypi.yml`.
  - Aligned `docs/SPEC.md` and `docs/SECURITY.md` with `windows/win-ssh-gui.cs` (`ReqDedupCache` `64 entries`, Euclidean physical kill-switch distance).
- **MCP Policy Hardening (`mcp/win_ssh_gui_mcp.py`):**
  - Closed `--disable-tools` bypasses across secondary capabilities: `want_shot` now checks `win_gui_shot`, `annotate`/`shot_annotate`/`wait_for(uia_text)` check `win_gui_uia`, `type(paste=true)` checks `win_gui_clipboard`, and `batch` step checks fail closed against C# `Convert.ToBoolean`/`Convert.ToInt64` coercions (e.g. string/float/bool `uia_index` or `want_shot`).
  - Fixed `win_gui_wait_for(frame_change=true, want_shot=true)` overwriting `wait_for`'s `max_width` by writing `shot_max_width` for `wait_for` post-shots.
  - Added bounded `MAX_MCP_LINE_BYTES` (4 MB) stdio line reading to prevent unbounded memory growth on malformed input.
- **Opt-In `--recipes` Hardening (`win_ssh_gui/recipes.py`):**
  - Preserved native `int`/`float`/`bool` types for exact whole-string `"{param}"` placeholders (while keeping embedded placeholders non-recursive strings).
  - Enforced `MAX_COMPILED_RECIPE_BYTES` (1 MB) on expanded recipes against memory amplification, rejected Windows reserved device names (`CON`, `NUL`, `PRN`, `AUX`, `COM1..9`, `LPT1..9`), rejected non-finite floats (`NaN`/`Infinity`, `allow_nan=False`), and normalized relative `recipes_dir` paths before ancestor symlink checks.
- **CLI & Test Reliability (`cli/win-ssh-gui`, `tests/test_csharp_audit.py`):**
  - Wrapped `save_embedded_image()` failures in `main()` to return structured JSON + exit 1 instead of raw tracebacks.
  - Avoided closing `proc.stdout`/`proc.stderr` while `_PipeStreamReader`/`_StderrDrainer` threads are still alive (FD-reuse race).
  - Enforced full ancestor `_ensure_path_no_reparse_points()` checks on `local_dir`, `exe_path`, `tmp_exe`, and `tok_path` in `cmd_init_local()`.
  - Passed temporary `cfile` paths to `py_compile.compile()` in `tests/test_csharp_audit.py` so the test suite passes cleanly on read-only checkouts.
- **Head-to-Head Windows 11 Benchmarks & Docs (`README.md`, `docs/BENCHMARKS.md`):**
  - Replaced the preliminary comparison table in `README.md` with reproducible same-hardware Windows 11 (`2560x1440`, `ru-RU` layout, WinForms TCP oracle) head-to-head measurements (`win-ssh-gui 3.1.0` vs `Windows-MCP 0.9.1` vs `DeskDive 0.4.2` vs `computer-control-mcp 0.3.18`) and added the full methodology, RSS/Private memory breakdown, telemetry audit, and honest trade-offs section to `docs/BENCHMARKS.md`.
  - Temporarily removed the `PyPI Downloads` badge from `README.md` while pypistats indexes the newly published package.
- **Client & Test Hardening (thanks to `@exist-ty` for the catches in #21!):**
  - **Linear `O(N)` NDJSON line scanning (`cli/win-ssh-gui`):** added a `scanned` cursor (`self._buf.find(b"\n", scanned)` / `self._sock_buf.find(b"\n", scanned)`) in `_PipeStreamReader.readline`, `PersistentClient._read_line`, and `_send_local_v2_shutdown` to eliminate `O(N^2)` rescanning on large multi-chunk PNG screenshots.
  - **Explicit `--no-local` and `--no-auto-init` override flags (`cli/win-ssh-gui`, `mcp/win_ssh_gui_mcp.py`):** added `--no-local` and `--no-auto-init` (alongside `--local` and `--auto-init`) across CLI and MCP parsers so callers can explicitly override `WIN_SSH_GUI_LOCAL=1`, `WIN_SSH_GUI_AUTO_INIT=1`, or `config.json` defaults.
  - **Concurrent `MockLocalListener` in timeout tests (`tests/test_cli.py`):** updated `MockLocalListener._serve` to serve each accepted connection in its own thread with `threading.Lock` protecting `_dedup_cache`, `received`, `raw_messages`, and `accept_count`, ensuring `test_p0_timeout_does_not_retry_mutating_request` truly catches any unintended mutating replay instead of masking it behind a blocked accept loop.

## 3.1.0 — 2026-12-23
Official MCP Registry publishing, OpenSSF Best Practices badge, and opt-in safe parameterized recipe layer (`--recipes`) with **zero default token overhead** and **zero C# `.exe` bloat** (**`87,040` bytes / `85.0 KB`**, `0` warnings under `csc.exe /warn:4 /warnaserror /optimize`, **136 unit tests**, **63/63 live Windows 11 local state-oracle checks PASS**):

- **Official MCP Registry & OpenSSF Best Practices (`server.json`, `.github/workflows/publish-pypi.yml`, `README.md`):**
  - Added root [`server.json`](server.json) conforming to schema `https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json` (`io.github.Apartman36/win-ssh-gui`, PyPI `uvx` stdio package, verified with `mcp-publisher validate server.json`).
  - Added PyPI ownership verification marker `<!-- mcp-name: io.github.Apartman36/win-ssh-gui -->` and **OpenSSF Best Practices** badge (`bestpractices.dev/projects/18632`) to `README.md`.
  - Extended `.github/workflows/publish-pypi.yml` with a least-privilege `publish-mcp-registry` job (`needs: publish`, `id-token: write`, `contents: read`) that downloads `mcp-publisher`, validates `server.json`, authenticates via `github-oidc`, and publishes automatically on release / manual dispatch.
- **Opt-In Safe Recipe Layer (`--recipes`, `win_ssh_gui/recipes.py`, `mcp/win_ssh_gui_mcp.py`):**
  - Added zero-dependency `win_ssh_gui/recipes.py` (bundled automatically in sdist & wheel and importable both from repo checkouts and installed wheels).
  - Disabled by default (`--recipes` / `WIN_SSH_GUI_RECIPES=1`, optional `--recipes-dir` / `WIN_SSH_GUI_RECIPES_DIR`), keeping default `--profile full` (14 tools, `15,249` chars) and `--profile core` (7 tools, `7,898` chars) at **+0 extra tokens**.
  - When enabled, exposes 1 compact Glama-A tool **`win_gui_recipe`** (`mode`: `list|get|save|delete|run`, `name`, `process`, `description`, `steps`, `params`, `want_shot`, `dry_run`) with strict regex name validation (`^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$`), `Path.resolve().is_relative_to()` containment + symlink/junction/`O_NOFOLLOW` refusal, atomic temp-file writes (`<= 50` steps, `<= 32 KB`), `shutdown`/nested `batch`/`recipe` rejection, non-recursive `{param}` substitution, recipe `process` -> `expect_process` propagation, `dry_run` compiled batch preview, strict `_as_bool` typing, and full `--disable-tools` / `--read-only` step enforcement via `win_gui_batch`.

## 3.0.0 — 2026-12-23
Final reference release: 2.6x-5x MCP context diet + `--profile core`, zero-WPF **85.0 KB (`87,040` bytes)** C# `.exe`, physical user kill-switch (`user_interrupted`), 1-command `--auto-init` start, official `SKILL.md`, and CodeQL + OpenSSF Scorecard security automation (**`0` warnings** under `csc.exe /warn:4 /warnaserror /optimize`, **128 unit tests**, **63/63 live Windows 11 local state-oracle checks PASS**, **`+0` GDI / `+0` USER / `+0` Handles / `+0` Threads** across 50-op stress burst):

- **MCP Context Diet & `--profile core` (`mcp/win_ssh_gui_mcp.py`):**
  - Compressed full 14-tool `tools/list` + `SERVER_INSTRUCTIONS` from **`39,357` -> `15,249` chars (~3.8K tokens, `-61.3%` / `2.58x` lighter)** while preserving 100% Glama Quality A (every parameter retains a crisp 3-7 word `description`, `min`/`max`/`enum`, `outputSchema` strictly on the 4 non-image tools, compact `win_gui_batch.steps` with `additionalProperties: true` and zero `oneOf`/`anyOf`).
  - Added **`--profile core`** (`WIN_SSH_GUI_PROFILE=core`): exposes the 7 essential tools (`win_gui_status`, `win_gui_shot`, `win_gui_click`, `win_gui_type`, `win_gui_key`, `win_gui_focus`, `win_gui_batch`) in **`7,898` chars (~2.0K tokens, `5.0x` lighter)** while keeping all actions usable inside `win_gui_batch`. Default remains `--profile full` (all 14 tools).
- **Zero-WPF C# Binary Diet (`99.5 KB -> 85.0 KB`, `windows/win-ssh-gui.cs`, `cli/win-ssh-gui`, CI):**
  - Removed legacy managed WPF UIA fallback (`RunUiaWalkManaged`) and dropped all 3 WPF assembly references (`UIAutomationClient.dll`, `UIAutomationTypes.dll`, `WindowsBase.dll`) in favor of pure native COM `CUIAutomation8` (`IUIAutomation2`) across Windows 8/10/11/Server.
  - Moved verbose hint prose out of C# into Python `ERROR_HINTS` (C# emits short `error_code` + structured fields) and simplified internal helpers (`ReqDedupCache`, `SetClipboardTextNoHistory`).
  - Compiled `win-ssh-gui.exe` dropped from **`101,888 B` (`99.5 KB`) -> `87,040 B` (`85.0 KB`, `-14.6%`)** with `0` warnings / `0` errors; tightened CI binary gate to `<= 88,000` bytes.
- **Physical User Kill-Switch (`user_interrupted`, `windows/win-ssh-gui.cs`, `mcp/win_ssh_gui_mcp.py`):**
  - Added fail-closed human-takeover detection across `batch` and `drag`: tracks expected physical cursor position via `GetCursorPos` after each synthetic move/click and immediately aborts with `error_code: "user_interrupted"` (`delta_px`, `threshold_px: 40`, `retryable: false`, guaranteed mouse-up release in `finally`) if the cursor shifts `> 40 px` between steps. Verified live in Session 1 for both `batch` and `drag` with 0 false triggers across all normal actions.
- **1-Command Start (`--auto-init`), Official `SKILL.md` & Docs Cleanup:**
  - Added `--auto-init` (`WIN_SSH_GUI_AUTO_INIT=1`) in `--local` MCP mode: automatically invokes `init --local --no-task` (race-safe locked, silent stdio, once per endpoint) if the local listener is uninitialized or unreachable on the first tool call, then seamlessly retries.
  - Created official root [`SKILL.md`](SKILL.md) for Claude Code, Cursor, Codex, OpenClaw, and Antigravity.
  - Updated `mcp-config`, `README.md`, `llms.txt`, `docs/SPEC.md`, `docs/SECURITY.md`, and `docs/BENCHMARKS.md` from legacy `uvx --from git+https://...` to PyPI `uvx win-ssh-gui` / `uvx --from win-ssh-gui win-ssh-gui-mcp --local --auto-init`; added `Community Extensions` to `README.md` and explicit core boundaries (`<100 KB`, 0 deps, `<=14` tools, OS-bridge only) to `CONTRIBUTING.md`.
- **Supply-Chain Security Workflows & Badges (`.github/workflows/`, `README.md`):**
  - Added official GitHub **CodeQL** Python SAST workflow (`.github/workflows/codeql.yml`) and **OpenSSF Scorecard** workflow (`.github/workflows/scorecard.yml`) with minimal least-privilege permissions (`contents: read` top-level).
  - Added `PyPI Downloads` and `OpenSSF Scorecard` badges to `README.md`.

## 2.6.0 — 2026-12-23
Real-world reliability & safety release driven by a 5-hour IDE automation session (#15) plus L1 UIA hotkey discovery (#16) (**`99.5 KB` / `101,888` bytes `< 100 KB`** single-file C# `.exe`, `0` warnings under `csc.exe /warn:4 /warnaserror`, **122 unit tests**, **60/60 live Windows 11 local state-oracle checks PASS**, **`+0` GDI / `+0` USER / `+0` Handles / `+0` Threads** across 50-op stress burst):

- **Global Target Guardrails (`expect_process`, `expect_pid`, `expect_hwnd`):**
  - Extended `expect_process` and added `expect_pid` / `expect_hwnd` across **`type`, `key`, `scroll`, `drag`** (in addition to `click` and `click_uia`) AND top-level **`win_gui_batch`** (inherited by every input step in the batch unless explicitly overridden on a step).
  - Checks target window identity before input (`WindowFromPoint` -> `GA_ROOT` on point actions; `GetForegroundWindow` on `type`/`key`), failing closed with `error_code: "wrong_target"`, full `hit{process,pid,title,hwnd}`, expected fields, and actionable `hint`.
  - Exposed `active_hwnd` in `screen` and `hwnd` in `status.windows` and `focus.focused` so agents can pin exact handles effortlessly.
- **Conditional `wait_for` Inside `win_gui_batch` (Deadlock-Free, Non-Blocking `_inputLock`):**
  - `win_gui_batch` now releases `_inputLock` while running `wait_for` steps (re-acquiring cleanly before subsequent mutating steps with guaranteed `finally` release), clamps per-step `timeout_ms <= 15000` ms, enforces a 60 s cumulative batch wait budget, and respects `--disable-tools win_gui_wait_for`.
- **Structured Window Selectors (`process`, `title_regex`, `exclude_title`, `hwnd`):**
  - Added structured selectors across **`focus`, `shot` (occluded `PrintWindow`), and `wait_for`** while keeping full backward compatibility with string `query` / `window` / `window_title` / `active_window`.
  - `title_regex` compiles with `RegexOptions.IgnoreCase` and a strict **`TimeSpan.FromMilliseconds(200)`** match timeout (ReDoS protection, returning `invalid_argument` on invalid syntax or timeout).
- **Explicit `clipboard` Set Verification & Reliable Long Quoted Path Entry:**
  - `clipboard` (`mode: "set"`) now verifies the write via STA readback and returns **`clipboard_len`** and **`verified: true`** (both directly and inside `batch`, eliminating misleading empty `"clipboard_text": ""`).
  - Added 5 ms chunk pacing between 64-char `SendUnicodeText` bursts and exposed `paste`, `paste_delay_ms`, `clear`, and `press_enter` directly in the `win_gui_batch` MCP step schema (with 100% Glama-A parameter descriptions).
- **L1 Hotkey Discovery in `CUIAutomation8` (`uia`):**
  - Added `UIA_AcceleratorKeyPropertyId` (`30006` -> `accelerator_key`, e.g. `CTRL+O`) and `UIA_AccessKeyPropertyId` (`30007` -> `access_key`, e.g. `Alt+o`) to both native `CUIAutomation8` and managed UIA cache walks, omitting empty keys to keep JSON payloads lean.

## 2.5.0 — 2026-12-22
Major Win32 perception/reliability upgrade, strict v2-only mutual HMAC security default, exactly-once `req_id` deduplication, MCP `2025-11-25` ergonomics, and multi-app live Windows 11 stress verification (**`97.0 KB` / `99,328` bytes `< 100 KB`** single-file C# `.exe`, `0` warnings under `csc.exe /warn:4 /warnaserror`, **112 unit tests**, **55/55 live Windows 11 local checks + 4/4 live SSH checks PASS**, **`+0` GDI / `+0` USER / `+0` threads** across 50-op stress burst):

- **Native Win32 Capture, `CUIAutomation8`, Caret & Event-Driven `wait_for` (`windows/win-ssh-gui.cs`):**
  - Replaced GDI+ `CopyFromScreen`/`Graphics` capture with two reusable 32bpp **`CreateDIBSection` + `StretchBlt(STRETCH_HALFTONE)`** surfaces (`_capSurface`, `_winSurface`, disposed cleanly on shutdown) and exact full-frame BGR `ComputeFrameHash` (reliably detects single-character edits, replacing the sparse 16x16 luma grid).
  - Added occluded background window capture (`shot --window "<query>"`) via **`PrintWindow(PW_RENDERFULLCONTENT)`** without stealing focus (`25.7 ms` live behind Windows 11 Calculator; fails explicitly with `window_minimized` if minimized).
  - Upgraded UIA engine to native COM **`CUIAutomation8` (`IUIAutomation2`)** with `put_ConnectionTimeout(500)` and `put_TransactionTimeout(500)` (plus managed fallback), popup/menu-aware UIA & Set-of-Marks traversal (`FindVisiblePopupMenuWindows`), and `uia_backend` telemetry (`44.8 ms` for 40 Win11 Calculator controls; `40.9 ms` for 40 Set-of-Marks badges).
  - Added **`GetGUIThreadInfo`** caret & menu telemetry (`caret_rect`, `caret_blinking`, `in_menu_mode`, `in_popup_menu`, `focused_control_hwnd`) to `status`/`screen`, **`EnumDisplayMonitors`** multi-monitor enumeration, and **`SetWinEventHook`** (`EVENT_SYSTEM_FOREGROUND`, `EVENT_OBJECT_NAMECHANGE`) for low-CPU event-driven `wait_for`.
  - Added horizontal mouse wheel scrolling (**`delta_x`**, `MOUSEEVENTF_HWHEEL`) and middle-click (**`middle`**, `MOUSEEVENTF_MIDDLEDOWN`/`UP`) on `click`/`click_uia`.
  - Switched `FocusWindowPreserveState` foreground-lock fallback from Alt (`0x12`) to unassigned VK **`0xE8`** so Win32 menu bars are never accidentally activated.

- **Security, Exactly-Once & Target Guardrails (`windows/win-ssh-gui.cs`, `cli/win-ssh-gui`, `mcp/win_ssh_gui_mcp.py`):**
  - **Strict v2-only mutual HMAC-SHA256 default:** listener (`_allowV1 = false`) rejects plaintext v1 `"token"` requests with `error_code: "unauthorized"` even when the token is valid (opt-in `--allow-v1`), and both `--local` and SSH clients (including local shutdown) block v1 downgrade by default (opt-in `--allow-v1-fallback` / `WIN_SSH_GUI_ALLOW_V1_FALLBACK=1`).
  - **Exactly-once `req_id` deduplication & non-retry timeouts:** CLI/MCP attach a UUID4 `req_id` to every request; listener `ReqDedupCache` deduplicates in-flight & completed replays (`"deduplicated": true`), and `PersistentClient` never retries on `TimeoutError` (`error_code: "read_timeout"`).
  - **Hung & elevation detection:** `IsHungAppWindow` fails fast with **`target_hung`** (`2.6-5.8 ms` live, `0` leaked threads) and `GetProcessIntegrityRid` fails closed with **`target_elevated`** on Admin/UIPI targets.
  - **Target & close safety:** `WindowFromPoint` hit-check + optional **`expect_process`** guardrail (`wrong_target`) on `click`/`click_uia`, and `focus(state="close")` multi-match refusal (**`ambiguous_match`** + `candidates`).
  - **Clipboard privacy & secret hygiene:** `clipboard get` refuses password-manager private formats (`ExcludeClipboardContentFromMonitorProcessing` -> **`clipboard_private`**); `type --paste` writes via `SetClipboardTextNoHistory` (excluded from `Win+V` / Cloud Clipboard) and preserves private markers on restore; CLI `type` and `clipboard set` add **`--text-file <path|->`** (`stdin`) so secrets stay out of `argv`/`ps`.

- **MCP `2025-11-25`, Schemas, Community Files & Verification (`mcp/win_ssh_gui_mcp.py`, `tests/`, `scripts/bench_e2e.py`, `.github/`):**
  - Upgraded MCP server to **`2025-11-25`** newest-first negotiation, added `InitializeResult.instructions`, tool `title`, 100% parameter descriptions (including `win_gui_batch` step properties), actionable `hint`/`retryable` error catalog, JSON-RPC `-32602` on unknown tools, and **`outputSchema` + `structuredContent` strictly on the 4 non-image tools** (`win_gui_ping`, `win_gui_status`, `win_gui_uia`, `win_gui_clipboard`) while omitting `structuredContent` on image/`want_shot` tools for Codex CLI compatibility. Enforced disabled `win_gui_click` policy on `win_gui_type(uia_index>0)`.
  - Added `llms.txt`, `CONTRIBUTING.md`, `.github/SECURITY.md`, `.github/dependabot.yml`, and `.github/ISSUE_TEMPLATE/*`.
  - Expanded unit test suite to **112 tests** and live `scripts/bench_e2e.py` to **55 local + 4 SSH checks** (including real Windows 11 Calculator `7+5=12`, Calculator-occluded `PrintWindow`, hung window `target_hung`, `req_id` dedup, `expect_process`, `ambiguous_match`, `--text-file`/stdin, and 50-op `GDI +0` burst). Updated CI to `/warn:4 /warnaserror`, `<100 KB` binary cap, live v2 HMAC + dedup check, and Python `3.9` + `3.12` matrix.

## 2.0.1 — 2026-12-22
Windows 11 foreground-focus reliability fix, reusable state-oracle E2E benchmark suite, and expanded test coverage (**`63.5 KB` / `65,024` bytes** single-file C# `.exe`, `0` warnings under `csc.exe /warn:4`, **79 unit tests** + **41/41 live Windows 11 state-oracle E2E checks**):

- **Fixed Windows 11 Foreground Lock in `focus` (`windows/win-ssh-gui.cs`):**
  - `Win32.FocusWindowPreserveState` now verifies `GetForegroundWindow() == hwnd` after `SwitchToThisWindow` + `SetForegroundWindow`. When Windows 11 Foreground Lock blocks background activation (e.g. focusing a non-minimized window behind Chrome), it safely attaches input threads (`AttachThreadInput` via `GetCurrentThreadId` + foreground/target thread IDs with guaranteed `finally` detach), calls `AllowSetForegroundWindow(-1)` + `BringWindowToTop` + `SetForegroundWindow`, and falls back to a checked `SendVkCombo` (`VK_MENU`) retry only if still blocked.
  - Verified live on Windows 11 Build 26300 (`focused_verified: true`, stealing focus cleanly from maximized Chrome on the first call, while keeping compiled `.exe` at `65,024` bytes `< 64 KB`).
- **Deterministic State-Oracle E2E Benchmark (`scripts/bench_e2e.py` & `docs/BENCHMARKS.md`):**
  - Added reusable zero-dependency E2E benchmark script (`--mode local | ssh | orchestrate-ssh`) that compiles an on-the-fly WinForms oracle app (`WinSshGui-E2E-Oracle`) and verifies real GUI state mutations across all **14 MCP tools**, CLI, security guardrails (`IsPassword` redaction, `point_off_screen`, `Unauthorized`, `untrusted_listener`, `nested_batch`, `stale_layout`, `bool("false")`, `--disable-tools`), and Win32 GDI/USER/Handle stability (**GDI `+0`**, **USER `+2`**, **Handles `+21`** across a 40-op stress burst).
  - Updated `docs/BENCHMARKS.md` with live `v2.0.1` `--local` vs persistent SSH vs one-shot CLI latency numbers.
- **Expanded Unit Tests (`tests/`):**
  - Grew unit test suite from 47 to **79 tests** covering `FocusWindowPreserveState` (`AttachThreadInput` + `finally` detach + checked fallback), `PersistentClient` reconnect/endpoint switching/shutdown, `wait_for` all 4 modes & timeout scaling, `shot --annotate` / `if_changed_from`, `load_config` precedence, `validate_config` bounds, `mcp-config` all clients, `click_uia` legacy fallback scoring, and MCP strict validators / JSON-RPC error paths.
  - Synchronized version `2.0.1` across `pyproject.toml`, `win_ssh_gui/__init__.py`, `cli/win-ssh-gui`, `mcp/win_ssh_gui_mcp.py`, `windows/win-ssh-gui.cs`, and CI.

## 2.0.0 — 2026-12-22
Major performance, security, perception, and reliability release (`63.5 KB` single-file C# `.exe`, `0` warnings under `csc.exe /warn:4`, `0` Windows deps, `0` Python pip deps, **14 MCP tools**):

- **Packaging & Correctness (P0):**
  - Added `MANIFEST.in` (`cli/win-ssh-gui`, `mcp/win_ssh_gui_mcp.py`, `windows/win-ssh-gui.cs`, `LICENSE`, `README.md`) and fail-hard `setup.py` `build_py` checks so `sdist -> wheel` builds never silently omit bundled files; synchronized version `2.0.0` across all 5 files.
  - **Breaking coordinate bugfix:** `shot_rect` is now strictly physical `[x, y, orig_width, orig_height]` instead of mixing physical `(x, y)` with downscaled `(width, height)`. Encoded dimensions remain in `shot_size: [width, height]`, with 6-decimal `scale_x`/`scale_y`.
  - Fixed `click_uia` `_inputLock` deadlock by executing `GetUiaElements` outside `_inputLock` (when top-level) and re-verifying lock/session/layout guardrails inside `_inputLock` before clicking.
  - Fixed `MouseDrag` missing `try/finally` mouse-up release so interrupted drags never leave a mouse button stuck down.
  - Fixed `type --paste` clipboard safety: saves and restores multi-format `DataObject` (`UnicodeText`, `Rtf`, `Html`, cloned `Bitmap`, `FileDrop`), increases default post-`Ctrl+V` delay to `150 ms` (`paste_delay_ms`, `50..1000`), and verifies `GetClipboardSequenceNumber()` before restoring so non-text clipboards are never wiped and concurrent user edits are never overwritten.
  - Fixed `clipboard` to validate `mode in ("get", "set")` strictly (`invalid_argument` on unknown mode) and enforce fail-closed guardrails (`expected_layout_hash`, `require_active_console`).
  - Switched `Main` to `[MTAThread]` + dedicated persistent `StaWorker` thread (`MsgWaitForMultipleObjectsEx` pump) hosting both cached `IVirtualDesktopManager` (preserving all 3 COM vtable slots in exact `ShObjIdl_core.h` order) and all `Clipboard` operations.
  - Null-safe `TryGetPrimaryBounds()` (eliminating `Screen.PrimaryScreen` NRE) and per-thread `SetThreadDpiAwarenessContext` guards (`EnsureThreadDpiAware`).
  - Rewrote `ParseComboTokens` as a strict state machine (rejecting empty combos, `Ctrl+`, `+a`, `Ctrl+++`), expanded `VkMap` (`PageUp`/`PageDown`, `CapsLock`, `NumLock`, `ScrollLock`, `Pause`, `LWin`/`RWin`, `Apps`/`Menu`, `F13`–`F24`, Numpad, media/browser keys) + `ExtendedVks`, added `MapVirtualKey` hardware `wScan` in `SendVkCombo`, and stamped synthetic events with `dwExtraInfo = 0x57534732`.
  - Strict MCP argument validators (`_as_bool`, `_as_int`, `_as_str`) eliminating `bool("false") -> True` and `str(None) -> "None"`, proper JSON-RPC `"id" in req` notification handling, and `protocolVersion` negotiation (`2024-11-05` / `2025-03-26` / `2025-06-18`).

- **Security Hardening (P0):**
  - **Multi-user port-squatting protection:** `ExclusiveAddressUse = true` on `TcpListener` + **v2 Mutual HMAC-SHA256 Challenge-Response** (`auth_challenge` -> `auth`) so clients verify the listener proves token ownership *before* sending any credentials (failing closed with `untrusted_listener` on mismatch and preventing local plaintext downgrade attacks unless `WIN_SSH_GUI_LEGACY_AUTH=1`). `listener.Start()` binds before creating/rotating the token file, and owner-only `DirectorySecurity` is applied only when creating new directories (pre-existing directory ACLs are never stripped).
  - **MCP batch policy & reliability hardening:** `win_gui_batch` validates every step against `--disable-tools` (`tool_disabled`) and blocks `shutdown` / nested `batch`; explicit `configure_runtime(..., False)` overrides env vars; `SetCursorPos`/`SetWindowPos` return values checked (`input_blocked`); surrogate-safe UTF-16 truncation (`TruncateSafe`); `batch` forwards `timed_out`; standalone `\r` maps to `VK_RETURN`; dynamic action/batch timeouts; `utf-8-sig` BOM-safe token reads; `cmd_init_local` compiles to temp `.exe.new` before stopping an existing listener; `Dockerfile` runs as non-root `appuser`.
  - Host-keyed SSH `token_cache` (`~/.config/win-ssh-gui/tokens/<sha256[:16]>.token`), ancestor reparse-point checks in C# (`EnsurePathSafeNoReparsePoints`) + Windows junction detection in Python 3.9–3.12 (`FILE_ATTRIBUTE_REPARSE_POINT`), atomic `File.Replace` in `WriteTokenSecurely`, quote-safe `validate_config` / `mcp-config`, 32 MB response cap on both local TCP and SSH pipes, `_captureLock` + `_uiaGate` resource caps, and forbidden nested `batch` (`nested_batch`).
  - Replaced `Process.GetProcessesByName("LogonUI")` with fail-closed `OpenInputDesktop` + `GetUserObjectInformation(UOI_NAME) == "Default"` (< 0.02 ms), catching UAC `Consent.exe` secure desktops and locked/disconnected sessions cleanly.

- **3–50× Speedups (P1):**
  - **Persistent keep-alive NDJSON transport** (`BufferedLineReader` + `TCP_NODELAY` + single-buffer UTF-8+LF write in C#; `PersistentClient` for both local TCP and persistent `ssh -W` in Python; cached MCP config): live Windows 11 local `ping` dropped from **12.6 ms -> 1.14 ms median** (min **0.75 ms**).
  - **Batched `SendInput` in `SendUnicodeText`** (64-char chunks, proper `[hiD, hiU, loD, loU]` UTF-16 surrogates): 200-char Cyrillic+Latin typing dropped from **~3,125 ms -> 27–61 ms** (**50–115× faster**).
  - **Single-pass `EnumWindows` + `DWMWA_CLOAKED` + `QueryFullProcessImageName`** in `status` & `focus`: live `status` dropped to **3.80 ms median** (eliminating `Process.GetProcesses()` O(P×W) overhead and ghost UWP windows).
  - **`.NET CacheRequest` (`TreeScope.Element | TreeScope.Children`)** UIA batching + `RuntimeId` cycle guard + `IsPassword` value redaction + expanded `InteractiveTypes` (`DataItem`, `Slider`, `Spinner`, `SplitButton`, `HeaderItem`) + outer timeout cancellation: live `uia` **34.1 ms median**.
  - **Fast `Bilinear` resize + zero-copy `ms.GetBuffer()` Base64 + 16×16 luma `frame_hash`** (`if_changed_from` skips JPEG/PNG encoding when unchanged; live 1280px shot **54 ms**, active-window **39.8 ms**, unchanged skip **33–44 ms**).
  - **Fused post-action screenshots (`want_shot`, `shot_max_width`, `shot_active_window`, `shot_annotate`)** exposed on all mutating MCP tools + `focus` (`AttachPostAction`), plus MCP `annotations` (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`) without `structuredContent` (Codex CLI compatible).

- **High-ROI Native Perception & Control (P2):**
  - **In-memory high-contrast Set-of-Marks (`shot --annotate` / `annotate: true`):** overlays role-colored boxes + `[1..N]` badges directly via GDI+ (**108 ms warm**), returning `annotation_id` + indexed `elements`, with 0-ms click/type resolution via `uia_index` (`stale_element` fail-closed guard).
  - **Bounded C# `wait_for` (`win_gui_wait_for` 14th MCP tool, read-only + CLI `wait-for` + `batch` step):** polls `window_title`, `active_window`, `uia_text`, or `frame_change` outside `_inputLock` (**7.5 ms** immediate match).
  - **`MonitorFromPoint` dead-gap validation** (`point_off_screen`) on `click`/`drag`/`scroll` + **`GW_ENABLEDPOPUP` modal dialog detection** (`screen.modal_popup`).

## 1.5.0 — 2026-12-22
Zero-SSH `--local` mode for Windows & Windows VMs, window/region capture, bounded UIA traversal, ergonomic typing/window management, and MCP policy controls:
- **Zero-SSH `--local` mode (`cli/win-ssh-gui`, `mcp/win_ssh_gui_mcp.py`, `win_ssh_gui/entry.py`):**
  - Added `--local` (`WIN_SSH_GUI_LOCAL=1` / `"local": true`), `--local-dir` (default `%LOCALAPPDATA%\win-ssh-gui`), and `--token-file` across CLI and MCP — talks directly to `127.0.0.1:<gui_port>` over loopback TCP (32 MB response cap, ~5–20 ms local `ping`, zero OpenSSH required).
  - Added `win-ssh-gui init --local [--no-task]`: compiles `windows/win-ssh-gui.cs` directly via built-in `csc.exe /warn:4` (no `ssh`/`scp`/PowerShell build script), gracefully stops any existing listener on the target port, optionally registers an `AtLogOn` task with graceful fallback, and launches the listener detached with `DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW`.
  - Added `win-ssh-gui doctor [--local]` (JSON setup/health diagnostics) and `win-ssh-gui mcp-config [--local] [--client antigravity|claude|codex|cursor|json]` (read-only config generator).
  - Reconfigured UTF-8 `stdin`/`stdout`/`stderr` and added `CREATE_NO_WINDOW` for all Windows subprocesses (eliminating `UnicodeEncodeError` and flashing console popups on Windows).
  - Lazy MCP connection: `initialize`/`tools/list` never fail if the Windows screen is locked or listener is not yet started; uninitialized `--local` setups return actionable `error_code: "not_initialized"`.
- **Active-window & region screenshots + window geometry (`windows/win-ssh-gui.cs`, CLI, MCP):**
  - `shot` now accepts `active_window: true` (`DwmGetWindowAttribute(DWMWA_EXTENDED_FRAME_BOUNDS)` with `GetWindowRect` fallback, clamped to `VirtualScreen`) and `region: [x, y, width, height]`, failing explicitly with `invalid_window_rect` / `invalid_region` instead of falling back.
  - `status` now includes physical `rect: [x, y, width, height]` for each listed window.
- **Wall-clock UIA budget (`windows/win-ssh-gui.cs`, CLI, MCP):**
  - `uia` and `click_uia` accept `timeout_ms` (default `2500`, clamped `200..10000`) and return `timed_out: true|false`, preventing slow Chromium/Electron COM UIA providers from hanging worker threads or stalling `_inputLock`.
- **Ergonomic `type` & window management (`windows/win-ssh-gui.cs`, CLI, MCP):**
  - `type` now supports optional `clear: true` (`Ctrl+A` + settle + `Backspace` + settle), `paste: true` (fast Unicode clipboard paste via STA with previous text clipboard restoration), and `press_enter: true`.
  - `focus` now supports optional `state` (`focus`, `maximize`, `minimize`, `restore`, `close` via `PostMessage(WM_CLOSE)`), optional `rect: [x, y, width, height]` (`SetWindowPos`), and fail-closed guardrails (`expected_layout_hash`, `require_active_console`).
- **Security & MCP policy hardening (`windows/win-ssh-gui.cs`, `mcp/win_ssh_gui_mcp.py`):**
  - Added `ReparsePoint`/symlink refusal for token directories & files and owner+SYSTEM `DirectorySecurity` hardening for dedicated token directories.
  - Added MCP server policy flags `--read-only` (`WIN_SSH_GUI_READ_ONLY=1`), `--disable-tools` (`WIN_SSH_GUI_DISABLE_TOOLS`), and `--require-active-console` (`WIN_SSH_GUI_REQUIRE_ACTIVE_CONSOLE=1`) while keeping the tool surface lean at **13 tools**.
- **CI & Tests (`.github/workflows/ci.yml`, `tests/`):**
  - Added live `windows-latest` `--local` E2E smoke test (`init --local --no-task` → `doctor` → `ping` → `status` → `Unauthorized` check → `shutdown`) and expanded unit tests with a loopback mock TCP listener.

## 1.4.0 — 2026-12-22
Security, concurrency, and accuracy hardening across the Windows agent, CLI, and MCP adapter:
- **Checked `SendInput` return values (`windows/win-ssh-gui.cs`):** all `SendInput` callers (`MouseClick`, `MouseDrag`, `MouseScroll`, `SendUnicodeText`, `SendVkCombo`) now verify `sent == expected` via `SendInputsChecked`; if blocked (UIPI/UAC/secure desktop), requests fail closed with `error_code: "input_blocked"`, `inputs_sent`, and `inputs_expected` instead of silently returning `ok: true`.
- **Concurrent TCP listener + slowloris protection (`windows/win-ssh-gui.cs`):** accepted connections are dispatched via `ThreadPool.QueueUserWorkItem` with a `SemaphoreSlim(16)` concurrency cap (overflow returns `server_busy`) and a per-request `JavaScriptSerializer`; `ReadBoundedLine` enforces a 5,000 ms total wall-clock deadline (`read_timeout`); `_inputLock` serializes only mutating GUI actions (`click`, `click_uia`, `drag`, `scroll`, `type`, `key`, `focus`, `batch`, `clipboard`) so `ping`, `status`, and `shutdown` stay responsive during long batches.
- **TOCTOU-free token ACL creation & fail-closed lock check (`windows/win-ssh-gui.cs`):** token files are created empty with an owner+SYSTEM `FileSecurity` descriptor (`File.Create(..., sec)`) and verified via `HardenTokenAcl` (throwing on error, never silently swallowed) before secret bytes are written and atomically moved into place. `IsLocked()` now fails closed (`true`) if `LogonUI` inspection throws.
- **No silent fallbacks (`windows/win-ssh-gui.cs`, `cli/win-ssh-gui`):** out-of-range explicit `monitor` indices return `error_code: "invalid_monitor"` (`monitor`, `monitor_count`) instead of falling back to primary; `focus` enumerates all visible top-level windows via `EnumWindows` (plus `MainWindowHandle` fallback) and returns `focused_verified: true/false` (`GetForegroundWindow() == targetHwnd`); `start_remote_listener` checks `schtasks /Run` exit status and surfaces a clear error.
- **Accurate `batch`, UIA, and hotkeys (`windows/win-ssh-gui.cs`, `cli/win-ssh-gui`):**
  - `batch --shot` now forwards `want_shot`/`format`/`quality`/`max_width` and calls `AttachPostAction` when no final step screenshot was already attached.
  - Parent `batch` guardrails (`require_active_console`, `expected_layout_hash`) can no longer be weakened by child steps; post-batch session state (`session_id`, `is_active_console`) is always refreshed; step failures report `failed_step_index` and `completed_steps`.
  - `uia` returns `truncated: true/false` when node/child/name caps are hit; `click_uia` ranks matches by exact interactive non-`Text` > exact `Text` > substring non-`Text` > substring `Text`.
  - `SendComboString` supports literal `+` combos such as `"Ctrl++"` (`VK_OEM_PLUS`).
- **Coordinate scaling preservation & CLI/MCP hardening (`cli/win-ssh-gui`, `mcp/win_ssh_gui_mcp.py`):**
  - `mcp/win_ssh_gui_mcp.py` (`response_to_content`) preserves `orig_width`, `orig_height`, `scale_x`, `scale_y`, `shot_rect`, `x`, and `y` alongside MCP `image` blocks; `cli/win-ssh-gui` (`save_embedded_image`) preserves `orig_width`, `orig_height`, `scale_x`, and `scale_y`.
  - `cmd_init` registers an explicit Interactive/Limited `ScheduledTaskPrincipal` and deletes any stale token before starting the task so the wait loop verifies a freshly started `.exe`.
  - `control_socket_path` verifies user ownership (`st_uid == os.getuid()`), non-symlink type, and `0o700` permissions (falling back to a private `mkdtemp` if unsafe).
  - Forwarded optional MCP tool parameters: `max`/`depth` on `win_gui_click_uia`, `step_ms`/`right`/`wait_ms` on `win_gui_drag`, and `wait_ms` on `win_gui_type` and `win_gui_key`.

## 1.3.0 — 2026-12-22
Thanks to community feedback on desktop session integrity and fail-closed automation safety!
- **Session & Layout Integrity Telemetry (`windows/win-ssh-gui.cs`):** `ping`, `status`, and `shot` now report `session_id` (`ProcessIdToSessionId`), `is_active_console` (`WTSGetActiveConsoleSessionId`), and a deterministic 12-char SHA-256 `layout_hash` computed from virtual screen bounds, sorted monitor rects, primary flag, and per-monitor DPI (`GetDpiForMonitor`). `status` and `screen` also include best-effort `active_window_on_current_desktop` via COM `IVirtualDesktopManager` (gracefully `true` if COM is unavailable).
- **Fail-Closed Mutating Guardrails (`windows/win-ssh-gui.cs`):** all mutating actions (`click`, `click_uia`, `drag`, `scroll`, `type`, `key`, `batch`) now support `expected_layout_hash` and `require_active_console` (default `false` for backward compatibility). On mismatch or inactive console, input injection is aborted and structured `stale_layout` / `inactive_session` errors are returned. Added native server-side `click_uia` action for single-round-trip atomic UIA clicks (with CLI/MCP fallback for older agents).
- **CLI & MCP Guardrail Support (`cli/win-ssh-gui`, `mcp/win_ssh_gui_mcp.py`):** added `--expect-layout <hash>` and `--require-active-console` flags across all 7 mutating CLI subcommands and corresponding optional `expected_layout_hash` / `require_active_console` parameters across all 7 mutating MCP tools; `win_gui_shot` preserves `layout_hash`, `session_id`, and `is_active_console` metadata alongside the native MCP `image` block.
- **Unit Tests (`tests/`):** added zero-dependency `unittest` suite covering CLI guardrail flags, MCP schemas/forwarding, `stale_layout`/`inactive_session` error propagation, `click_uia` fallback, and C# 5 syntax audit.

## 1.2.0 — 2026-12-21
- **On-device screenshot downscaling (`--max-width`):** `windows/win-ssh-gui.cs` now supports `max_width` (e.g. `1280` px via `InterpolationMode.HighQualityBicubic`), shrinking JPEG payload sizes ~2–3× for faster LLM vision over reverse-SSH while reporting `orig_width`, `orig_height`, `scale_x`, and `scale_y` for exact 1:1 physical coordinate mapping.
- **Zero-subprocess in-process MCP adapter (`mcp/win_ssh_gui_mcp.py`):** loads `cli/win-ssh-gui` once in-process via `importlib` (eliminating Python subprocess spawn overhead on every tool call) and streams screenshots directly from RAM as native MCP `image` content blocks without touching disk temp files. `win_gui_shot` defaults to `max_width=1280` (pass `0` for native 1:1).

## 1.1.0 — 2026-12-21
- **Native MCP `image` content blocks (`mcp/win_ssh_gui_mcp.py`):** `win_gui_shot` and `win_gui_batch` now return standard MCP `{"type": "image", "data": "<base64>", "mimeType": "image/jpeg|image/png"}` blocks alongside JSON metadata and automatically clean up temporary files, so Claude Desktop / Claude Code / Cursor see the Windows screen immediately in one tool call.
- **UIA semantic click (`click-uia` / `win_gui_click_uia`):** new CLI subcommand and 13th MCP tool that queries the foreground Windows UI Automation tree by name/AutomationId (with optional `--role` filter) and clicks the matched element's exact physical center.
- **Cross-platform client (`Linux / macOS / Windows -> Windows`):** `cli/win-ssh-gui` now skips POSIX `ControlMaster` on Windows (`os.name == "nt"`) and uses a compact `ControlPath` under `/tmp/wsg-<uid>/%C` (or `$XDG_RUNTIME_DIR/wsg/%C`) to stay under macOS's 104-byte Unix socket limit.
- **1-line install (`pyproject.toml` + `setup.py`):** added zero-dependency packaging for `uvx --from git+https://github.com/Apartman36/win-ssh-gui win-ssh-gui-mcp` and `pipx install`.

## 2026-12-21
- **CLI (`cli/win-ssh-gui`):** fix `write_private_file` so saving screenshots never `chmod 700`s parent directories (`~`, `/tmp`), use atomic `mkstemp` temp files, switch `csc.exe` discovery to `$env:WINDIR`, scale `type` and `batch` timeouts accurately, guard `fetch_token` / `estimate_batch_timeout`, and tighten `remote_dir` + retry checks.
- **Windows agent (`windows/win-ssh-gui.cs`):** fix `EncoderParameter`, `Process.GetCurrentProcess()`, and `WindowsIdentity.GetCurrent()` disposal; cache `CurrentSessionId` and `JpegCodec`; mark clipboard STA thread as background; harden existing token files' NTFS ACLs; split UIA property vs traversal exception handling; use `CultureInfo.InvariantCulture` in `GetInt`/`GetBool`; deduplicate post-action capture via `AttachPostAction`; validate `batch` steps array and wrap `Json.Serialize`.
- **MCP (`mcp/win_ssh_gui_mcp.py`):** validate JSON-RPC `method`/`params`/`arguments` types, preserve screenshots taken inside `win_gui_batch` with matching `.png`/`.jpg` suffix, and clean up empty 0-byte temp files on failed `win_gui_shot` calls.
- **CI (`.github/workflows/ci.yml`):** use `$env:WINDIR` and `/warn:4` for `csc.exe`.
- **Docs (`README.md`, `docs/BENCHMARKS.md`, `docs/SPEC.md`, `docs/SECURITY.md`):** align benchmark numbers with `benchmarks/results-2026-12-20.json` (27 KB binary, 0.31–0.53s ping, 1.05s median JPEG, 2.34s Calculator batch), clarify managed C# `.exe` (`csc.exe`) terminology, document `sleep` action, 700 ms retry delay, constant-time token auth, NTFS ACLs, 1 MB request cap, and corporate EDR note.

## 1.0.0 — 2026-12-20
- Initial public release of `win-ssh-gui` (MIT license).
- **Windows agent (`windows/win-ssh-gui.cs`):** 27 KB native C# listener compiled via built-in `csc.exe`, `PER_MONITOR_AWARE_V2`, `SendInput` (mouse, smooth `drag`, scroll, layout-independent Unicode `type` with UTF-16 surrogate pairs, hotkey `key`), Windows UI Automation (`uia`), STA Unicode `clipboard`, multi-monitor / virtual screen `shot` (JPEG/PNG), `batch` execution, constant-time token auth + NTFS ACL, `LogonUI` lock-screen guardrail, and maximized-preserving `focus`.
- **CLI (`cli/win-ssh-gui`):** zero-dependency Python 3 client over `ssh -W` with OpenSSH `ControlMaster` multiplexing, externalized JSON/env/flag configuration, automatic batch timeout calculation, and 1-command `init` remote compiler/installer.
- **MCP adapter (`mcp/win_ssh_gui_mcp.py`):** zero-dependency stdio JSON-RPC 2.0 MCP server exposing 12 tools to Claude Code, Cursor, Antigravity, OpenClaw, and Hermes Agent.
- **Documentation & Benchmarks:** `README.md`, `docs/SPEC.md`, `docs/SECURITY.md`, `docs/BENCHMARKS.md`, and 10-target real-world benchmark suite.
