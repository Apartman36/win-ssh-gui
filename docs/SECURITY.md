# Security Model & OS Boundaries

## Threat Model

`win-ssh-gui` grants remote desktop input and screen visibility over SSH. It is designed for **personal, owner-authorized** Linux-to-Windows automation (including reverse SSH tunnels behind NAT).

### Built-in Protections
1. **Loopback-only binding (`127.0.0.1`):** `win-ssh-gui.exe` binds strictly to `IPAddress.Loopback`. It is never reachable from Wi-Fi, LAN, or the public internet.
2. **SSH transport encryption:** All traffic travels through OpenSSH (`ssh -W 127.0.0.1:<port>`) authenticated with your SSH private key.
3. **Per-install random token with restricted ACLs & constant-time check:** On first start, the listener generates a 192-bit random hex token (`win-ssh-gui.token`, 48 hex chars) inside `%USERPROFILE%\.ssh\`, locks its NTFS ACL to the current user (`HardenTokenAcl`), and validates every JSON request using constant-time byte comparison (`FixedTimeTokenEquals`), preventing unauthorized local processes or browsers from talking to the loopback socket.
4. **Bounded request size (`1 MB`):** Incoming NDJSON requests are capped at `1,048,576` bytes (`MAX_REQ_BYTES`) to prevent memory exhaustion on the loopback listener.
5. **Lock-screen guardrail (`LogonUI`):** Before executing any mutating action or screenshot, the listener checks whether `LogonUI.exe` is running and refuses the request rather than clicking blindly.
6. **Fail-closed session & layout guardrails (`v1.3.0`):** Every `ping`, `status`, and `shot` reports the agent's Windows session (`session_id`, `is_active_console` via `ProcessIdToSessionId` + `WTSGetActiveConsoleSessionId`) and a deterministic 12-char SHA-256 `layout_hash` of monitor rects, primary flag, per-monitor DPI, and virtual screen bounds (plus best-effort `IVirtualDesktopManager` virtual-desktop visibility in `status`/`screen`). Mutating actions accept `expected_layout_hash` and `require_active_console` and fail closed (`stale_layout` / `inactive_session`) without injecting input if the desktop topology changed or the session is no longer the active console.
7. **Zero third-party binaries:** Compiled directly on the target Windows host from a single auditable C# file (`windows/win-ssh-gui.cs`) using Microsoft's built-in .NET Framework compiler (`csc.exe`).

---

## Hard Windows OS Limitations (By Design)

- **UIPI (User Interface Privilege Isolation):** Because `win-ssh-gui.exe` intentionally runs as a standard (non-elevated) user process, Windows blocks it from clicking into elevated (Administrator), UAC consent, or `uiAccess="true"` windows (such as `osk.exe` On-Screen Keyboard). This is a **feature**, not a bug — a compromised agent cannot approve UAC prompts or escalate privileges.
- **Locked / disconnected desktop:** Windows disables desktop composition (`WinSta0\Default`) when the screen is locked or no interactive user session is logged in.
- **Sensitive actions:** When connecting `win-ssh-gui` to an AI agent (via CLI or MCP), keep human-in-the-loop approval enabled for destructive actions, payments, or credential entry.
