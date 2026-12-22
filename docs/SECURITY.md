# Security Model & OS Boundaries

## Threat Model

`win-ssh-gui` grants programmatic Windows desktop visibility and GUI input in two modes — **local (`--local`)** on Windows / Windows VMs and **remote over SSH** (including reverse-SSH tunnels behind NAT). It is designed for **personal, owner-authorized** machines and isolated VMs.

### Built-in Protections

1. **Strict loopback-only binding (`127.0.0.1` — never `0.0.0.0`):** `win-ssh-gui.exe` binds strictly to `IPAddress.Loopback`. It is never exposed on Wi-Fi, LAN, hypervisor bridges, or the public internet. For host-to-VM or cross-machine setups, use SSH mode (`ssh -W 127.0.0.1:<port>`).
2. **Browser DNS rebinding & CSRF immunity:** Even in `--local` mode, the listener speaks raw NDJSON over TCP (not HTTP/SSE) and requires a 192-bit secret token on line 1 (`FixedTimeTokenEquals`). Any browser `fetch`/`XHR` prefixes an HTTP request line (`POST / HTTP/1.1`), which fails JSON deserialization immediately and closes the socket.
3. **TOCTOU-free per-install random token, owner-only NTFS ACLs & symlink rejection:**
   - Generates a 192-bit CSPRNG hex token (`win-ssh-gui.token`, 48 hex chars).
   - Dedicated token directories (such as `%LOCALAPPDATA%\win-ssh-gui`) are hardened with owner+SYSTEM `DirectorySecurity` (without altering shared directories like `%USERPROFILE%\.ssh`).
   - Token files are created empty with owner+SYSTEM `FileSecurity` (`File.Create(..., sec)`) and verified via fail-closed `HardenTokenAcl` before secret bytes are written and atomically moved into place.
   - Both the C# agent (`FileAttributes.ReparsePoint`) and the Python client (`Path.is_symlink()`) refuse symlink/reparse-point token paths.
   - In `--local` mode, the client reads directly from the ACL-protected token file without duplicating the secret into a second cache file.
4. **Transport encryption & verified POSIX control socket dir (SSH mode):** All remote traffic travels through OpenSSH authenticated with your SSH key. On POSIX, `control_socket_path` verifies non-symlink, `os.getuid()` ownership, and `0700` permissions (falling back to a private `mkdtemp`).
5. **Bounded resources & anti-hang limits:**
   - Incoming NDJSON requests capped at `1 MB` and a `5,000 ms` total wall-clock read deadline (`read_timeout`).
   - Local TCP client responses capped at `32 MB`.
   - Up to `16` concurrent sockets (`server_busy` on overflow), with `_inputLock` serializing mutating GUI actions.
   - UIA tree walks enforce a hard wall-clock `timeout_ms` budget (default `2500 ms`, max `10000 ms`) alongside node (`800`) and child (`80`) caps so slow Electron/Chromium providers cannot hang the listener.
6. **Fail-closed lock-screen, session & layout guardrails:**
   - `IsLocked()` checks `LogonUI.exe` in the current session (failing closed if inspection throws) and refuses screenshots/input when locked.
   - `ping`, `status`, and `shot` report `session_id`, `is_active_console` (`WTSGetActiveConsoleSessionId`), and deterministic 12-char SHA-256 `layout_hash` (monitor rects, primary flag, per-monitor DPI, virtual screen).
   - Mutating actions (`focus`, `click`, `click_uia`, `drag`, `scroll`, `type`, `key`, `batch`) accept `expected_layout_hash` and `require_active_console` (non-weakening inside `batch`) and fail closed (`stale_layout` / `inactive_session`).
   - Every `SendInput` call verifies `sent == expected` and fails with `error_code: "input_blocked"` on UIPI/UAC blocks.
7. **MCP blast-radius policy controls (`v1.5`):**
   - `--read-only` / `WIN_SSH_GUI_READ_ONLY=1`: exposes and permits ONLY `win_gui_ping`, `win_gui_status`, `win_gui_shot`, `win_gui_uia`.
   - `--disable-tools <csv>` / `WIN_SSH_GUI_DISABLE_TOOLS`: hides and blocks selected tools (e.g. `win_gui_clipboard`).
   - `--require-active-console` / `WIN_SSH_GUI_REQUIRE_ACTIVE_CONSOLE=1`: enforces active-console checks on every mutating tool call.
   - No silent auto-compilation on MCP startup: if `--local` has not been initialized, returns `error_code: "not_initialized"` (auto-init is explicit opt-in via `WIN_SSH_GUI_AUTO_INIT=1`).
8. **Zero third-party binaries & zero telemetry:** Compiled directly on the target Windows host from a single auditable C# file (`windows/win-ssh-gui.cs`) via Microsoft's built-in `csc.exe`, launched as an explicit `Interactive` / `Limited` user process, with **zero** outbound network calls or telemetry.

---

## Local Mode & Multi-User Considerations

- **Same-user boundary:** On a single-user Windows desktop, any process running as the same user can already invoke Win32 `SendInput` and `CopyFromScreen` directly — `--local` does not widen the same-user OS privilege boundary. The primary risk is **prompt injection** from untrusted websites, documents, UIA element names, window titles, or clipboard contents driving the AI agent.
- **Multi-user Windows / Fast User Switching:** TCP port `127.0.0.1:<port>` is host-global across Windows sessions, while the token file's NTFS ACL restricts reads strictly to the owning user + `SYSTEM`. Another user on the same machine cannot authenticate (`Unauthorized`); use distinct `--gui-port` values per user. When a user is switched away from the console, `is_active_console` becomes `false` and `--require-active-console` blocks input fail-closed.
- **VM isolation best practice:** For autonomous AI computer use, run `win-ssh-gui --local` inside a dedicated **Windows VM** (standard non-admin user, no host password manager/session cookies, VM snapshots enabled), or drive the VM from the host via SSH mode.

---

## Hard Windows OS Limitations (By Design)

- **UIPI (User Interface Privilege Isolation):** `win-ssh-gui.exe` intentionally runs as a standard non-elevated (`RunLevel Limited`) process. Windows blocks it from clicking into elevated (Administrator) windows, UAC consent dialogs, or `uiAccess="true"` windows (`osk.exe`). We intentionally do **not** offer a `LocalSystem` / UAC-bypass service — a prompt-injected agent must never be able to approve UAC prompts or escalate privileges.
- **Locked / disconnected desktop:** Windows disables interactive desktop composition (`WinSta0\Default`) when the screen is locked (`Win+L`) or no interactive session is logged in.
- **Untrusted screen content & sensitive actions:** Treat UIA `name`, window `title`, and `clipboard` output as untrusted data. Keep human-in-the-loop approval enabled for destructive actions, payments, or credential entry.
