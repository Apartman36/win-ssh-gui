# win-gui-discover (MVP)

Standalone Python MVP prototype implementing the **App Capability Map** proposed in [Apartman36/win-ssh-gui#16](https://github.com/Apartman36/win-ssh-gui/issues/16) (motivated by [Apartman36/win-ssh-gui#15](https://github.com/Apartman36/win-ssh-gui/issues/15)).

Builds cleanly **on top of `win-ssh-gui` v2.5.0** with **zero mandatory runtime dependencies** and without modifying the existing `win-ssh-gui` installation or C# bridge.

## What's Included

- **`schemas/app_profile.schema.json`** — Draft 2020-12 JSON Schema for `profiles/<app>_<version>.json` (`windows`, `menus`, `hotkeys`, `controls`, `macros`, and `anchor_fallback_order`).
- **`src/win_gui_discover/`**:
  - `schema.py` — schema loader, validator (`jsonschema` when installed + zero-dependency fallback validator), profile naming, persistence, `merge_profiles` (preserves manually verified `macros` and `hotkeys`), and `query_profile` (compact slice lookup).
  - `safety.py` — destructive-label deny-list (EN + RU), dangerous hotkey checks (`Alt+F4`, `Shift+Delete`, `Ctrl+Alt+Delete`, `Ctrl+Q`), and control-character sanitization for untrusted UIA text.
  - `menu_parser.py` — shortcut extraction & normalization (`"Save\tCtrl+S"`, `"Bold (Ctrl+B)"`, `"Build [F7]"`, `"Ctrl++"`), Win32 `&` mnemonic handling (`"&&"` escaped), and UIA `AccessKey`/`AcceleratorKey` normalization.
  - `uia_probe.py` — optional read-only Windows `UIAutomationClient` probe via PowerShell extracting `AcceleratorKey`, `AccessKey`, `HelpText`, `ClassName`, `FrameworkId`, `NativeWindowHandle`, `parent_role`, and packaged `WindowsApps` version (which `win-ssh-gui` v2.5.0's `win_gui_uia` does not expose).
  - `discover.py` — `win_gui_discover`:
    - `mode="passive"`: zero clicks, UIA + optional direct `UIAutomationClient` enrichment + relative geometry + confidence/source metadata.
    - `mode="menus"`: safe top-level menu walker with destructive-label deny-list, foreground-process guard, `System` menu skip, `depth` forwarding to `win_gui_click_uia`, `try...finally` `Esc` cleanup that checks both `in_menu_mode`/`in_popup_menu` **and** WinUI 3 `modal_popup.title == "PopupHost"`.
  - `macro.py` — `win_gui_run_macro` & `compile_macro` targeting `win_gui_batch`:
    - parameter substitution (`{param}`, `{basename}`, `{stem}`, `{dirname}`, `{<name>_basename}`, etc.) and `param_defaults`;
    - `anchor_fallback_order` resolution (`api_cli` → `hotkey` → `uia` → `relative_coords` → `vision`) with audit trail and physical-pixel conversion from `relative_coords`;
    - `expect_process` on every mutating step **plus** injected `wait_for(active_window=...)` guards before `key`/`type`/`drag`/`scroll`/`clipboard` (working around v2.5.0 limiting native `expect_process` to `click`/`click_uia`);
    - conditional post-condition waits (`expect_window`, `expect_active_window`, `expect_uia_text`, `verify`, macro `post_condition`);
    - destructive macro / dangerous hotkey / `state="close"` confirmation gate;
    - `dry_run=true` preview mode and structured failure reporting (`failed_step`, `failed_batch_index`, `anchor_tried`, `fallback_candidates`, `hint`);
    - `MAX_BATCH_STEPS` (100) validation.
  - `backend.py` — `GuiBackend` protocol, `CallbackBackend`, `StdioMcpBackend` (zero-dep multiplexed JSON-RPC 2.0 client over stdio with background reader thread routing by `id`), `CoordinatedBackend` (thread-safe coordinator wrapper), and `MockGuiBackend`.
  - `concurrency.py` — `ConcurrencyCoordinator` (in-process writer-preferring, thread-reentrant RWLock separating `parallel_safe` reads from `exclusive` intrusive batches + per-agent virtual clipboard slots `paste_via_slot` with `use_native_paste=true` format-preserving delegation to `win_gui_type(paste=true)`).
  - `mcp_server.py` — thin zero-dependency stdio MCP wrapper exposing `win_gui_discover`, `win_gui_run_macro`, `win_gui_paste_slot`, `win_gui_concurrency_status`, `win_gui_profile_list`, `win_gui_profile_get`, `win_gui_profile_query`, and `win_gui_profile_validate`.
  - `cli.py` — command-line interface (`validate-profile`, `list-profiles`, `probe-uia`, `discover`, `run-macro`, `mcp`).
- **`profiles/notepad_11.2607.14.0.json`** — real validated profile captured from Windows 11 Notepad `11.2607.14.0`.
- **`benchmarks/`**, **[`BENCHMARK.md`](BENCHMARK.md)** & **[`BENCHMARK_BROWSER.md`](BENCHMARK_BROWSER.md)** — reproducible Notepad benchmark + live Firefox/GitHub SPA benchmark (exact `win-ssh-gui v2.5.0` metrics + concurrency stress test).
- **`tests/`** — 114 unit tests covering schema validation, destructive deny-list & path redaction, menu parsing, discovery/cleanup (incl. browser truncation & hidden context menu filtering), macro compilation/`dry_run`/errors (incl. auto-detected layout-sensitive hotkeys, multi-window rect priority & final SPA `exclude_title`/`title_regex` enforcement), concurrency/clipboard isolation/stdio multiplexing, and MCP server RPC (`compact=true`, `win_gui_profile_query`, zero `oneOf`/`anyOf` in MCP tool schemas).

## Architecture & Compatibility Notes (win-ssh-gui v2.5.0)

Inspected `Apartman36/win-ssh-gui` (`pyproject.toml`, `mcp/win_ssh_gui_mcp.py`, `windows/win-ssh-gui.cs`):

1. `win_gui_uia` returns `{index, role, name, id, enabled, rect, center, value?}` — it does **not** return `AcceleratorKey`, `AccessKey`, `HelpText`, or `class_name`. `uia_probe.py` fills this gap locally on Windows and degrades gracefully with a warning when unavailable (e.g., remote SSH or isolated sandbox).
2. `win_gui_batch` forwards full step dicts for all 14 actions (`ping`, `status`, `shot`, `uia`, `wait_for`, `focus`, `click`, `click_uia`, `drag`, `scroll`, `type`, `key`, `clipboard`, `sleep`), max 100 steps.
3. Native `expect_process` enforcement in v2.5.0 covers `click` and `click_uia` only (Issue #15). The macro compiler attaches `expect_process` to all mutating steps (forward-compatible) **and** injects `wait_for(active_window=<process>)` before `key`/`type`/`drag`/`scroll`/`clipboard` unless the immediately preceding step already focused or waited for that process.
4. `win_gui_status` does not emit top-level `hwnd` in v2.5.0, so target selection prefers `process=...`.
5. WinUI 3 / XAML menus (like Windows 11 Notepad) leave `in_menu_mode: false` and `in_popup_menu: false` when open, surfacing `screen.modal_popup: {"title": "PopupHost"}` instead. `_cleanup_menu_mode` checks all three signals before stopping `Esc` cleanup.
6. `mode="deep"` (RFC Layer 3 active crawler) is intentionally out of MVP scope and returns `error_code: "not_implemented"`.

## Profile Schema (`profiles/<app>_<version>.json`)

Required fields:
- `schema_version`: `"1.0"`
- `process`: normalized process name without `.exe` (e.g. `"Notepad"`)
- `version`: version string (e.g. `"11.2607.14.0"`)

Optional structured sections:
- `anchor_fallback_order`: default `["api_cli", "hotkey", "uia", "relative_coords", "vision"]`
- `windows[]`: window descriptors (`id`, `title`, `title_regex`, `exclude_title`, `class_name`, `hwnd`, `rect`, `source`, `confidence`)
- `menus[]`: top-level menus and dropdown items (`name`, `clean_name`, `access_key`, `accelerator_key`, `shortcut`, `path`, `enabled`, `destructive`, `skipped_reason`, `items[]`)
- `hotkeys{}`: semantic action → `"Ctrl+O"` or `{combo, description, menu_path, destructive, source, confidence}`
- `controls[]`: UIA controls with optional `accelerator_key`, `access_key`, `help_text`, `class_name`, `rect`, `relative_rect`, `destructive`, `source`, `confidence`
- `macros{}`: parameterized step sequences supporting `expect_process`, `expect_window`, `expect_active_window`, `expect_uia_text`, `verify`, `post_condition`, `fallbacks`, `relative_coords`, `destructive`, `require_confirm`

Full schema: [`schemas/app_profile.schema.json`](schemas/app_profile.schema.json).

## Usage

### Run tests

```powershell
python -m pytest -v
```

### Validate & inspect profiles

```powershell
$env:PYTHONPATH = ".\src"
python -m win_gui_discover.cli validate-profile profiles\notepad_11.2607.14.0.json
python -m win_gui_discover.cli list-profiles
```

### Direct UIA probe (AcceleratorKey / AccessKey on Windows)

```powershell
python -m win_gui_discover.cli probe-uia --process Notepad --depth 12 --max-elements 220
```

### Preview a compiled macro (`dry_run`)

```powershell
python -m win_gui_discover.cli run-macro profiles\notepad_11.2607.14.0.json open_model_file --param path="C:\demo\sample.txt" --dry-run
```

### Run via CLI against an upstream `win-ssh-gui` MCP server

```powershell
$env:WIN_SSH_GUI_MCP_CMD = "win-ssh-gui-mcp --local"
python -m win_gui_discover.cli discover --process Notepad --mode menus --save
python -m win_gui_discover.cli run-macro profiles\notepad_11.2607.14.0.json open_file_dialog
```

### Thin MCP server wrapper

```powershell
python -m win_gui_discover.mcp_server --upstream-cmd "win-ssh-gui-mcp --local" --profiles-dir profiles
```

Exposed MCP tools:
- `win_gui_discover(process?, hwnd?, mode="passive"|"menus", depth?, max_elements?, max_menus?, timeout_ms?, uia_enrich?, version?, allow_labels?, save?, compact?, output_path?, agent_id?)`
- `win_gui_run_macro(profile, macro, params?, dry_run?, strict_process_guard?, confirm?, expected_layout_hash?, keyboard_layout?, want_shot?, agent_id?)`
- `win_gui_paste_slot(agent_id?, text?, expect_process?, paste_delay_ms?, press_enter?, force_overwrite?, use_native_paste?)`
- `win_gui_concurrency_status()`
- `win_gui_profile_list()`
- `win_gui_profile_get(profile)`
- `win_gui_profile_query(profile, hotkey?, macro?, menu_item?, control?)`
- `win_gui_profile_validate(profile_path? | profile_data?)`

## Concurrency & Windows Isolation Matrix

`ConcurrencyCoordinator` ([`src/win_gui_discover/concurrency.py`](src/win_gui_discover/concurrency.py)) splits operations into:
- **parallel-safe (non-intrusive):** `win_gui_ping`, `win_gui_status`, `win_gui_shot(window=...)` (`PrintWindow`), `win_gui_uia`, `win_gui_wait_for`, `win_gui_discover(mode="passive")`, profile tools, `uia_pattern` / `post_message` — may run concurrently across threads/agents.
- **exclusive (intrusive):** `focus`, `click`, `click_uia`, `key`, `type`, `clipboard`, `drag`, `scroll`, `win_gui_discover(mode="menus")`, `win_gui_batch`, `win_gui_run_macro(dry_run=false)` — strictly serialized across the entire batch/walk via an **in-process** writer-preferring, thread-reentrant RWLock.
- **Per-agent virtual clipboard slots (`paste_via_slot`):** holds exclusive lock → checks `expect_process`:
  - `use_native_paste=true` delegates to `win_gui_type(paste=true)` so the C# bridge preserves **all** clipboard formats (images, RTF, file drops, etc.).
  - `use_native_paste=false` (default) uses `win_gui_clipboard` `get`/`set` + `Ctrl+V` with `clipboard_private` protection and `finally:` restore — **text-only** (non-text formats would be overwritten on restore; note also that `win-ssh-gui v2.5.0` returns `clipboard_text: ""` on `mode="set"` without confirming write length).

> **Process & transport scope:** The in-memory RWLock protects threads **inside a single `mcp_server.py` process**. Coordinating multiple separate OS processes/agents on the same Windows desktop requires locking inside the `win-ssh-gui` C# listener (or an external Windows named mutex / file lock). Likewise, `StdioMcpBackend` pipelines concurrent requests via a background reader thread keyed by JSON-RPC `id`, while upstream `win_ssh_gui_mcp.py` currently dispatches its stdin loop sequentially.

| Mechanism | Focus / Active Window | Cursor / `SendInput` | System Clipboard | Recommended Use |
|---|---|---|---|---|
| **Virtual Desktops (`Win+Tab`)** | Shared | Shared | Shared | Visual organization only — **does NOT isolate agents** |
| **Win32 `CreateDesktop`** | Separate desktop handle | Shared hardware input queue caveats | **Shared** | Insufficient for concurrent `SendInput`/clipboard |
| **Hybrid (`ConcurrencyCoordinator`)** | Serialized for intrusive ops | Serialized per `win_gui_batch` | Isolated via per-agent slot + restore | Best single-session trade-off (parallel reads + atomic batches) |
| **Separate RDP Sessions / Hyper-V VM** | **Fully isolated** | **Fully isolated** | **Fully isolated** | True parallel multi-agent GUI automation |

## Benchmarks (Parsed Profile vs Baseline)

### 1. Windows 11 Notepad `11.2607.14.0`

See [`BENCHMARK.md`](BENCHMARK.md) and [`benchmarks/notepad_benchmark_results.json`](benchmarks/notepad_benchmark_results.json) (re-run with `python benchmarks\bench_notepad.py`).

Summary across Tasks 1–3 (`win-ssh-gui v2.5.0`):
- **Round-trips:** `15 → 2` (**−86.7%**)
- **Server `exec_ms`:** `5 963 ms → 1 715 ms` (**−71.2%**)
- **Screenshots:** `5 (226 363 B) → 0` (**−100%**)
- **Total wire bytes:** `266 267 B → 1 093 B` (**−99.6%**)
- **Tokens (text-only):** `9 896 → 274` (**−97.2%**); **with vision (tile formula):** `16 101 → 274` (**−98.3%**)
- **Amortization (`mode="menus"`):** breaks even in **1 run** (round-trips / wire bytes / vision+text tokens) or **2 runs** (text-only tokens).

### 2. Complex Browser / SPA: Firefox + GitHub (`Apartman36/win-ssh-gui`)

See [`BENCHMARK_BROWSER.md`](BENCHMARK_BROWSER.md) and [`benchmarks/firefox_github_benchmark_results.json`](benchmarks/firefox_github_benchmark_results.json).

Summary across 4 live read-only tasks (`Ctrl+F` find, `Go to file`, SPA `Pull requests` + `Alt+Left`, `Branch/Tag` switcher; active layout `RU`):
- **Round-trips:** `15 → 4` (**−73.3%**)
- **Server `exec_ms`:** `8 289 ms → 4 855 ms` (**−41.4%**)
- **Screenshots (`1280×720`):** `9 (1 162 809 B) → 0` (**−100%**)
- **Total wire bytes:** `1 195 540 B → 2 758 B` (**−99.8%**)
- **Tokens (text-only):** `8 183 → 690` (**−91.6%**); **with vision (tile formula):** `18 128 → 690` (**−96.2%**)
- **Amortization:** **1 run** across every metric (`3` calls, `649 ms`, `24 633 B` JSON + `160 947 B` JPEG).

Key browser/SPA findings now reflected in `win-gui-discover`:
1. **UIA/SoM blindness on heavy web DOM:** `win_gui_uia(max_elements=150)` and `win_gui_shot(annotate=true)` both capped at `60` Firefox chrome/context-menu items (**0 DOM elements**). `discover.py` now filters offscreen/zero-rect context-menu noise, flags `is_browser` + `dom_elements_found == 0`, warns on truncation, and recommends `relative_coords`-first anchor ordering.
2. **Layout-sensitive bare hotkeys:** Under `RU` layout, GitHub's single-letter shortcuts (`t`, `g i`, `?`) map to Cyrillic and silently no-op. `macro.py` now supports `layout_sensitive: true` (plus auto-detection for bare single-character keys), warns loudly, and automatically falls back to `relative_coords`/UIA when `keyboard_layout` is non-Latin.
3. **SPA `window_title` substring trap:** `wait_for(window_title="Apartman36/win-ssh-gui")` matches both the repo root and `"Pull requests · Apartman36/win-ssh-gui"`. `macro.py` now warns on overlapping sequential title waits and preserves `exclude_title`/`title_regex` hints in `step_map` (noting v2.5.0 does not evaluate them natively yet).
4. **Mid-task focus drift:** `WindowsTerminal` stole focus once during live testing; mandatory `focus` + `wait_for(active_window=...)` guards prevented misdirected input.

### Optional editable install

```powershell
python -m pip install --no-build-isolation --no-deps -e .
```

## Real-App Validation: Windows 11 Notepad `11.2607.14.0`

Validated live on Windows 11 Build 26100 (`session_id: 15`, `1920x1080`, `dpi: 120`, `win-ssh-gui v2.5.0`):

1. **Direct UIA probe (`probe-uia`)** against `Notepad.exe` (`Microsoft.WindowsNotepad_11.2607.14.0_x64__8wekyb3d8bbwe`):
   - Extracted `file_version: "11.2607.14.0"`, top-level `framework_id: "Win32"` hosting `"XAML"` controls (`MenuBarItem`, `MenuFlyoutItem`, `DropDownButton`, `ToggleButton`).
   - Extracted `AccessKey` on top-level menus (`Alt, F`, `Alt, E`, `Alt, V`) and toolbar buttons (`Alt, H`, `Alt, B`, `Alt, S`, etc.) plus shortcuts embedded in button labels (`Bold (Ctrl+B)`, `Italic (Ctrl+I)`, `Strikethrough (Ctrl+Shift+X)`, `Link (Ctrl+K)`, `Clear formatting (Ctrl+Space)`).
   - Opening each menu (`File`, `Edit`, `View`) via `win_gui_batch` (`focus` → `click_uia(expect_process="Notepad")` → `probe-uia` → `Esc`) extracted real `AcceleratorKey` values (`Ctrl+N`, `Ctrl+Shift+N`, `Ctrl+O`, `Ctrl+S`, `Ctrl+Shift+S`, `Ctrl+Alt+S`, `Ctrl+P`, `Ctrl+W`, `Ctrl+Shift+W`, `Ctrl+Z`, `Ctrl+X`, `Ctrl+C`, `Ctrl+V`, `Del`, `Ctrl+E`, `Ctrl+F`, `F3`, `Shift+F3`, `Ctrl+H`, `Ctrl+G`, `Ctrl+A`, `F5`).
2. **Saved profile ([`profiles/notepad_11.2607.14.0.json`](profiles/notepad_11.2607.14.0.json))**:
   - Schema validation: **0 errors** (Draft 2020-12).
   - Summary: **1 window**, **3 menus** (`File`, `Edit`, `View`; `System` skipped), **32 menu items**, **27 hotkeys**, **21 controls** (personal open-tab `TabItem`/`Text` entries omitted for privacy), **3 macros** (`open_file_dialog`, `find_text`, `open_model_file`).
   - Destructive items automatically flagged (`Exit`, `Close window`, `Delete`).
3. **Live `win_gui_batch` execution** of the compiled `open_file_dialog` macro:
   - Result: `ok: true`, `steps_done: 6 / 6`, `exec_ms: 1187`, `in_menu_mode: false`, `in_popup_menu: false`.
   - Steps executed: `focus("Notepad")` → `key("Ctrl+O", expect_process="Notepad")` → `wait_for(window_title="Open")` → `wait_for(active_window="Notepad")` → `key("Esc", expect_process="Notepad")` → `wait_for(active_window="Notepad")`.
4. **Stdio MCP smoke test**: verified `initialize`, `notifications/initialized`, `win_gui_profile_list`, and `win_gui_run_macro(dry_run=true)` over JSON-RPC 2.0 stdin/stdout pipes.
5. **Unit tests**: `python -m pytest -v` → **114 passed**.
