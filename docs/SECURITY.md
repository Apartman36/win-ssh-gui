# Security Model & OS Boundaries

## Threat Model

`win-ssh-gui` grants remote desktop input and screen visibility over SSH. It is designed for **personal, owner-authorized** Linux-to-Windows automation (including reverse SSH tunnels behind NAT).

### Built-in Protections
1. **Loopback-only binding (`127.0.0.1`):** `win-ssh-gui.exe` binds strictly to `IPAddress.Loopback`. It is never reachable from Wi-Fi, LAN, or the public internet.
2. **SSH transport encryption & verified POSIX control socket dir:** All traffic travels through OpenSSH (`ssh -W 127.0.0.1:<port>`) authenticated with your SSH private key. When `XDG_RUNTIME_DIR` is unset on POSIX, the CLI verifies that the ControlMaster socket directory is not a symlink, is owned by `os.getuid()`, and has `0700` permissions (falling back to a private `mkdtemp` directory if unsafe).
3. **TOCTOU-free per-install random token, fail-closed ACLs & constant-time check:** On first start, the listener generates a 192-bit random hex token (`win-ssh-gui.token`, 48 hex chars) inside `%USERPROFILE%\.ssh\`, creates an empty temp file with an owner+SYSTEM `FileSecurity` descriptor (`File.Create(..., sec)`) and verifies `HardenTokenAcl` (throwing on failure — never silently swallowed) **before** writing secret bytes and moving atomically into place. Every JSON request is validated via constant-time byte comparison (`FixedTimeTokenEquals`).
4. **Bounded request size (`1 MB`), wall-clock deadline (`5 s`), and bounded concurrency (`16`):** Incoming NDJSON requests are capped at `1,048,576` bytes (`MAX_REQ_BYTES`) and a 5,000 ms total wall-clock read deadline (`ReadBoundedLine`) to prevent slowloris or memory exhaustion. Up to 16 concurrent sockets are handled on `ThreadPool` workers (`SemaphoreSlim`), with mutating GUI operations serialized by `_inputLock`.
5. **Fail-closed lock-screen guardrail (`LogonUI`):** Before executing any mutating action or screenshot, the listener checks whether `LogonUI.exe` is running in the current session — failing closed (`locked = true`) if process inspection throws — and refuses the request rather than clicking blindly.
6. **Checked `SendInput` & fail-closed session/layout guardrails (`v1.3–v1.4`):** Every `ping`, `status`, and `shot` reports the agent's Windows session (`session_id`, `is_active_console` via `ProcessIdToSessionId` + `WTSGetActiveConsoleSessionId`) and a deterministic 12-char SHA-256 `layout_hash` of monitor rects, primary flag, per-monitor DPI, and virtual screen bounds (plus best-effort `IVirtualDesktopManager` virtual-desktop visibility in `status`/`screen`). Mutating actions accept `expected_layout_hash` and `require_active_console` (non-weakening inside `batch`) and fail closed (`stale_layout` / `inactive_session`) without injecting input if the desktop topology changed or the session is no longer the active console. Every `SendInput` call checks its return count and fails with `error_code: "input_blocked"` (`inputs_sent`, `inputs_expected`) if blocked by UIPI/UAC.
7. **Zero third-party binaries (~35 KB):** Compiled directly on the target Windows host from a single auditable C# file (`windows/win-ssh-gui.cs`) into a ~35 KB `.exe` using Microsoft's built-in .NET Framework compiler (`csc.exe`), launched via an explicit `Interactive` / `Limited` Scheduled Task principal.

---

## Hard Windows OS Limitations (By Design)

- **UIPI (User Interface Privilege Isolation):** Because `win-ssh-gui.exe` intentionally runs as a standard (non-elevated) user process, Windows blocks it from clicking into elevated (Administrator), UAC consent, or `uiAccess="true"` windows (such as `osk.exe` On-Screen Keyboard). This is a **feature**, not a bug — a compromised agent cannot approve UAC prompts or escalate privileges.
- **Locked / disconnected desktop:** Windows disables desktop composition (`WinSta0\Default`) when the screen is locked or no interactive user session is logged in.
- **Sensitive actions:** When connecting `win-ssh-gui` to an AI agent (via CLI or MCP), keep human-in-the-loop approval enabled for destructive actions, payments, or credential entry.
