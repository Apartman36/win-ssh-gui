# Security Model & OS Boundaries (`v2.0.1`)

## Threat Model

`win-ssh-gui` grants programmatic Windows desktop visibility and GUI input in two modes — **local (`--local`)** on Windows / Windows VMs and **remote over SSH** (including reverse-SSH tunnels behind NAT). It is designed for **personal, owner-authorized** machines and isolated VMs.

### Built-in Protections

1. **Strict loopback-only binding, `ExclusiveAddressUse` & bind-first startup:** `win-ssh-gui.exe` binds strictly to `IPAddress.Loopback` (`127.0.0.1`) with `ExclusiveAddressUse = true` (`SO_EXCLUSIVEADDRUSE`), preventing port hijacking via `SO_REUSEADDR` and never exposing Wi-Fi, LAN, or public interfaces. `listener.Start()` binds and acquires the port *before* `EnsureTokenDirectorySecure` / `WriteTokenSecurely` create or rotate the token file, preventing failed duplicate startups from clobbering an active listener's token.
2. **v2 Mutual HMAC-SHA256 Challenge-Response (anti-port-squatting & anti-downgrade):**
   - On multi-user Windows hosts, TCP loopback ports are host-global. Before ever transmitting credentials, v2 clients send `{"action":"auth_challenge","nonce":"<32-hex>"}` (zero secrets on the wire) and verify the listener's `HMAC-SHA256(token, "wsg-srv:" + nonce)` proof locally.
   - If another local user squatted on the port, proof verification fails with `error_code: "untrusted_listener"` and the secret token is **never revealed**.
   - Local mode (`--local`) refuses silent downgrade to v1 plaintext token auth on `Unauthorized` unless explicitly opted in via `WIN_SSH_GUI_LEGACY_AUTH=1`.
3. **Browser DNS rebinding & CSRF immunity:** Raw NDJSON over loopback TCP (no HTTP/SSE/WebSocket). Any browser `fetch`/`XHR` fails JSON parsing on line 1 and immediately closes the socket.
4. **TOCTOU-free token creation, owner-only NTFS ACLs & full ancestor reparse-point/junction refusal:**
   - 192-bit CSPRNG hex token (`win-ssh-gui.token`, 48 hex chars), created empty with owner+SYSTEM `FileSecurity`, atomically swapped via `File.Replace` and fail-closed `HardenTokenAcl`.
   - Non-destructive `EnsureTokenDirectorySecure`: owner+SYSTEM `DirectorySecurity` is applied *only* when creating a new directory; pre-existing directory ACLs are never stripped or overwritten.
   - C# walks all existing path ancestors (`EnsurePathSafeNoReparsePoints`) refusing `FileAttributes.ReparsePoint`; Python 3.9–3.12 refuses POSIX symlinks and Windows NTFS junctions (`os.path.isjunction` + `FILE_ATTRIBUTE_REPARSE_POINT`).
   - SSH mode caches remote tokens under host/port/path-keyed files (`~/.config/win-ssh-gui/tokens/<sha256[:16]>.token`, `0600` atomic write) so separate hosts never collide or leak tokens across targets.
5. **Fail-closed lock-screen, UAC secure desktop & session/layout guardrails:**
   - `IsLocked()` checks `OpenInputDesktop(0, false, DESKTOP_READOBJECTS)` + `GetUserObjectInformation(UOI_NAME) == "Default"` (< 0.02 ms, fail-closed on lock screen, UAC `Consent.exe` secure desktop, screensaver desktop, or disconnected session).
   - All 9 mutating actions (including `clipboard`) enforce `expected_layout_hash` (`stale_layout`) and `require_active_console` (`inactive_session`), non-weakening inside `batch`.
   - `click`/`drag`/`scroll` validate coordinates via `MonitorFromPoint(MONITOR_DEFAULTTONULL)` (`point_off_screen`), UIA skips password field values (`IsPasswordProperty`), and every `SendInput` verifies `sent == expected` (`input_blocked`).
6. **Bounded resources & anti-DoS limits:**
   - Incoming requests capped at `1 MB`, `5 s` per-line deadline (`read_timeout`), truncated EOF rejected (`truncated_request`), up to `32` concurrent clients (`server_busy`), and `32 MB` client response cap on **both** local TCP and SSH pipes.
   - `_captureLock` prevents concurrent 4K bitmap LOH spikes, `_uiaGate` caps concurrent UIA walks at 2 with hard outer `timeout_ms` cancellation, `batch` forbids nesting (`nested_batch`, hard 100-step cap), and `MouseDrag` guarantees mouse-up via `try/finally`.
7. **MCP blast-radius policy controls & strict typing:**
   - `--read-only` exposes ONLY 5 read-only tools (`win_gui_ping`, `win_gui_status`, `win_gui_shot`, `win_gui_uia`, `win_gui_wait_for`).
   - `--disable-tools` hides & rejects named tools (`tool_disabled`), including per-step enforcement inside `win_gui_batch` (which also explicitly blocks `shutdown` and nested `batch`); `--require-active-console` enforces active-console checks on all 9 mutating tools (including `win_gui_clipboard`).
   - `FocusWindowPreserveState` (`v2.0.1`) guarantees `AttachThreadInput` detachment in `finally` and uses checked `SendInput` only when required; it remains strictly non-elevated (`RunLevel Limited`) and never bypasses UIPI or UAC.
   - Strict type validation rejects `bool("false") -> True`, `str(None) -> "None"`, and invalid clipboard modes.
8. **Zero third-party binaries & zero telemetry:** Compiled locally on the target Windows host from one auditable C# file (`windows/win-ssh-gui.cs`) via built-in `csc.exe /warn:4` (**63.5 KB** `.exe`), launched as `Interactive` / `Limited`, with **zero** outbound network calls.

---

## Hard Windows OS Limitations (By Design)

- **UIPI (User Interface Privilege Isolation):** `win-ssh-gui.exe` intentionally runs non-elevated (`RunLevel Limited`). Windows blocks it from clicking elevated (Administrator) windows, UAC prompts, or `uiAccess="true"` windows (`osk.exe`). We never ship a `LocalSystem` / UAC-bypass service.
- **Locked / disconnected desktop:** Windows disables interactive desktop composition (`WinSta0\Default`) when locked (`Win+L`) or on a secure desktop.
- **Untrusted screen content:** Treat UIA `name`/`value`, window `title`, and `clipboard` output as untrusted data against prompt injection; keep human-in-the-loop approval enabled for sensitive actions.
