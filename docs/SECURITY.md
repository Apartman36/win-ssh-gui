# Security Model & OS Boundaries (`v3.3.0`)

## Threat Model

`win-ssh-gui` grants programmatic Windows desktop visibility and GUI input in two modes: **local (`--local`)** on Windows / Windows VMs and **remote over SSH** (including reverse-SSH tunnels behind NAT). It is designed for **personal, owner-authorized** machines and isolated VMs.

### Built-in Protections

1. **Strict loopback-only binding, `ExclusiveAddressUse` & bind-first startup:** `win-ssh-gui.exe` binds strictly to `IPAddress.Loopback` (`127.0.0.1`) with `ExclusiveAddressUse = true` (`SO_EXCLUSIVEADDRUSE`), preventing port hijacking via `SO_REUSEADDR` and never exposing Wi-Fi, LAN, or public interfaces. `listener.Start()` binds and acquires the port *before* `EnsureTokenDirectorySecure` / `WriteTokenSecurely` create or rotate the token file, preventing failed duplicate startups from clobbering an active listener's token.
2. **v2-Only Mutual HMAC-SHA256 Challenge-Response (anti-port-squatting & anti-downgrade):**
   - On multi-user Windows hosts, TCP loopback ports are host-global. Before ever transmitting credentials, clients send `{"action":"auth_challenge","nonce":"<32-hex>"}` (zero secrets on the wire) and verify the listener's `HMAC-SHA256(token, "wsg-srv:" + nonce)` proof locally.
   - If another local user squatted on the port, proof verification fails with `error_code: "untrusted_listener"` and the secret token is **never revealed**.
   - **Strict v2-only default:** The C# listener (`_allowV1 = false`) rejects plaintext v1 `"token"` requests with `error_code: "unauthorized"` even if the token is valid, and both `--local` and SSH clients (including local shutdown helpers) refuse downgrade to v1 plaintext auth unless explicitly opted in (`--allow-v1` on listener; `--allow-v1-fallback` / `WIN_SSH_GUI_ALLOW_V1_FALLBACK=1` on client).
3. **Browser DNS rebinding & CSRF immunity:** Raw NDJSON over loopback TCP (no HTTP/SSE/WebSocket). Any browser `fetch`/`XHR` fails JSON parsing on line 1 and immediately closes the socket.
4. **TOCTOU-free token creation, owner-only NTFS ACLs & full ancestor reparse-point/junction refusal:**
   - 192-bit CSPRNG hex token (`win-ssh-gui.token`, 48 hex chars), created empty with owner+SYSTEM `FileSecurity`, atomically swapped via `File.Replace` and fail-closed `HardenTokenAcl`.
   - Non-destructive `EnsureTokenDirectorySecure`: owner+SYSTEM `DirectorySecurity` is applied *only* when creating a new directory; pre-existing directory ACLs are never stripped or overwritten.
   - C# walks all existing path ancestors (`EnsurePathSafeNoReparsePoints`) refusing `FileAttributes.ReparsePoint`; Python 3.9-3.12 refuses POSIX symlinks and Windows NTFS junctions (`os.path.isjunction` + `FILE_ATTRIBUTE_REPARSE_POINT`).
   - SSH mode caches remote tokens under host/port/path-keyed files (`~/.config/win-ssh-gui/tokens/<sha256[:16]>.token`, `0600` atomic write) so separate hosts never collide or leak tokens across targets.
5. **Physical User Kill-Switch (`v3.0.0`, fail-closed `user_interrupted`):**
   - During `batch` and `drag`, `win-ssh-gui.exe` records the expected cursor coordinates after every synthetic mouse move/click and checks `GetCursorPos` before each subsequent step.
   - If the physical cursor moves **`> 40 px`** away from the expected position (human intervention), execution immediately halts fail-closed with `error_code: "user_interrupted"` (`retryable: false`, reporting `delta_px`, `threshold_px: 40`, and `failed_step_index`), while `MouseDrag`'s `try/finally` guarantees held mouse buttons are cleanly released.
6. **Clipboard privacy & secret hygiene:**
   - `clipboard get` checks `IsClipboardMarkedPrivate()` (`ExcludeClipboardContentFromMonitorProcessing`) and fails closed with `error_code: "clipboard_private"` when password managers place protected secrets on the clipboard.
   - `type --paste` writes temporary clipboard text via `SetClipboardTextNoHistory` (attaching `ExcludeClipboardContentFromMonitorProcessing`, `CanIncludeInClipboardHistory = 0`, `CanUploadToCloudClipboard = 0`) so pasted secrets never pollute Windows `Win+V` history or Cloud Clipboard, and restores multi-format clipboards (preserving private markers) only if `GetClipboardSequenceNumber()` is unchanged.
   - CLI `type` and `clipboard set` accept `--text-file <path>` or `--text-file -` (`stdin`) so secrets never appear in `argv` or process listings (`ps`/Task Manager).
7. **Fail-closed lock-screen, UAC, elevation, hung-window & target guardrails:**
   - `IsLocked()` checks `OpenInputDesktop(0, false, DESKTOP_READOBJECTS)` + `GetUserObjectInformation(UOI_NAME) == "Default"` (< 0.02 ms, fail-closed on lock screen, UAC `Consent.exe` secure desktop, screensaver desktop, or disconnected session).
   - `CheckTargetWindowAccess` checks `IsHungAppWindow` (`target_hung` in ~2.8 ms) and `GetProcessIntegrityRid` (`target_elevated` for Admin/UIPI windows).
   - `click`/`click_uia`/`drag`/`scroll`/`type`/`key` and top-level `batch` support global **`expect_process` / `expect_pid` / `expect_hwnd`** guardrails (`wrong_target` before input); `focus(state="close")` refuses multi-window matches (`ambiguous_match` + `candidates`); `title_regex` enforces a `200 ms` `RegexMatchTimeoutException` ReDoS timeout.
   - All 9 mutating actions (including `clipboard`) enforce `expected_layout_hash` (`stale_layout`) and `require_active_console` (`inactive_session`), non-weakening inside `batch`.
   - `click`/`drag`/`scroll` validate coordinates via `MonitorFromPoint(MONITOR_DEFAULTTONULL)` (`point_off_screen`), UIA skips password field values (`UIA_IsPasswordPropertyId`), and every `SendInput` verifies `sent == expected` (`input_blocked`).
8. **Exactly-once safety & bounded anti-DoS limits:**
   - Every client request carries a UUID4 `req_id` deduplicated by the listener's bounded `ReqDedupCache` (64 entries / 16 MB / 60 s TTL); `TimeoutError` never retries mutating actions (`read_timeout`).
   - Incoming requests capped at `1 MB` (`request_too_large` closes stream), `5 s` pre-auth & per-line deadline (`read_timeout`), truncated EOF rejected (`truncated_request`), up to `32` concurrent clients (`server_busy`), unauthenticated errors immediately close connections, and `32 MB` client response cap on both local TCP and SSH pipes.
   - `_captureLock` reuses two bounded 32bpp DIB surfaces (`+0` GDI leaks), `_uiaGate` caps concurrent UIA walks at 2 with native `CUIAutomation8` 500 ms COM `TransactionTimeout` + outer `timeout_ms`, `batch` forbids nesting (`nested_batch`, 100-step cap) and `shutdown`, releases `_inputLock` around `wait_for` steps (clamped `<= 15 s` / `60 s` cumulative wait budget), and `MouseDrag` guarantees mouse-up via `try/finally`.
9. **MCP blast-radius policy controls & strict typing:**
   - `--read-only` exposes ONLY 5 read-only tools (`win_gui_ping`, `win_gui_status`, `win_gui_shot`, `win_gui_uia`, `win_gui_wait_for`; 2 when combined with `--profile core`).
   - `--disable-tools` hides & rejects named tools (`tool_disabled`), enforced across secondary capabilities (`want_shot` -> `win_gui_shot`, `annotate`/`shot_annotate`/`wait_for(uia_text)` -> `win_gui_uia`, `type(paste=true)` -> `win_gui_clipboard`, `type(uia_index>0)` -> `win_gui_click`), per-step inside `win_gui_batch` (fail-closed against C# coercions); `--require-active-console` enforces active-console checks on all 9 mutating tools (including `win_gui_clipboard`).
    - Bounded stdio line reader (`MAX_MCP_LINE_BYTES = 4 MB`) prevents unbounded memory growth on malformed JSON-RPC lines.
    - Opt-in `--targets` / `WIN_SSH_GUI_TARGETS` validates target names, rejects path traversal (`..`), symlinks/junctions, SSH option injection (`-` prefixes), unknown keys, and malformed JSON on startup, isolates per-target `PersistentClient` transports and `_shot_meta` caches, and fails closed with `unknown_target` on unrecognized targets.
   - `--auto-init` in `--local` mode is strictly locked to once per endpoint and refuses to trigger on `untrusted_listener`, `unauthorized`, `locked`, `read_timeout`, or `user_interrupted`.
   - `FocusWindowPreserveState` guarantees `AttachThreadInput` detachment in `finally`, skips hung threads, and uses checked unassigned VK `0xE8` (never Alt `0x12`) only when required; it remains strictly non-elevated (`RunLevel Limited`) and never bypasses UIPI or UAC.
   - `--recipes` (`win_gui_recipe`, default off) confines all JSON files strictly inside `recipes_dir` via regex name validation (`^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$`), `Path.resolve().is_relative_to()` + `commonpath`, symlink/junction/`O_NOFOLLOW` refusal, atomic temp writes (`<= 50` steps, `<= 32 KB`), `shutdown`/nested `batch`/`recipe` rejection, non-recursive `{param}` substitution, and per-step `--disable-tools`/`--read-only` checks.
   - Strict type validation rejects `bool("false") -> True`, `str(None) -> "None"`, and invalid clipboard modes; unknown MCP tool names return JSON-RPC `-32602`.
10. **Zero third-party binaries, zero telemetry & automated supply-chain checks:** Compiled locally on the target Windows host from one auditable C# file (`windows/win-ssh-gui.cs`) via built-in `csc.exe /warn:4 /warnaserror` (**85.0 KB / `87,040` B**, zero WPF/external deps), launched as `Interactive` / `Limited`, with **zero** outbound network calls. Repository verified continuously by GitHub Actions CI, **CodeQL** (Python SAST), **OpenSSF Scorecard** (**8.1/10**, 12 checks at 10/10, Branch-Protection 8/10), **ClusterFuzzLite + Atheris** continuous fuzzing (Fuzzing 10/10), and keyless **Sigstore + SLSA v1.0** release signing and provenance.

---

## Hard Windows OS Limitations (By Design)

- **UIPI (User Interface Privilege Isolation):** `win-ssh-gui.exe` intentionally runs non-elevated (`RunLevel Limited`). Windows blocks it from clicking elevated (Administrator) windows, UAC prompts, or `uiAccess="true"` windows (`osk.exe`). We never ship a `LocalSystem` / UAC-bypass service.
- **Locked / disconnected desktop:** Windows disables interactive desktop composition (`WinSta0\Default`) when locked (`Win+L`) or on a secure desktop.
- **Untrusted screen content:** Treat UIA `name`/`value`, window `title`, and `clipboard` output as untrusted data against prompt injection; keep human-in-the-loop approval enabled for sensitive actions.
- **Vulnerability reporting:** See [`.github/SECURITY.md`](../.github/SECURITY.md).
