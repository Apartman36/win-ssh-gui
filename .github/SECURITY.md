# Security Policy

## Supported Versions

Only the latest release on `main` receives security fixes and updates:

| Version | Supported |
| ------- | --------- |
| `3.1.x` | Yes |
| `<= 3.0.x` | No |

## Threat Model & Protections

- **Loopback-only binding:** The listener binds strictly to `127.0.0.1` (`ExclusiveAddressUse`) and runs non-elevated (`RunLevel Limited`).
- **v2 mutual HMAC-SHA256 authentication:** Both `--local` and SSH modes verify the server before completing authentication; legacy v1 plaintext token fallback is disabled by default (opt-in only via `--allow-v1-fallback` / `WIN_SSH_GUI_ALLOW_V1_FALLBACK=1`).
- **Secret hygiene & guards:** Use `--text-file` / `--text-file -` for secrets in CLI `type`/`clipboard set`, `expected_layout_hash` and `expect_process` guards on mutating actions, and MCP `--read-only` / `--disable-tools` / `--require-active-console` policies.
- Full architecture, NTFS ACL hardening, symlink/reparse checks, lock-screen detection (`OpenInputDesktop`), and Windows UIPI/UAC boundaries are documented in [`docs/SECURITY.md`](https://github.com/Apartman36/win-ssh-gui/blob/main/docs/SECURITY.md).

## Reporting a Vulnerability

Please report suspected security vulnerabilities privately via GitHub Private Vulnerability Reporting rather than opening a public issue:

- **Private Advisory Form:** https://github.com/Apartman36/win-ssh-gui/security/advisories/new
- **Published Advisories:** https://github.com/Apartman36/win-ssh-gui/security/advisories

When reporting, please include:

- Step-by-step reproduction details or proof of concept
- Affected mode or component (`--local`, SSH mode, C# listener `win-ssh-gui.cs`, or MCP server)
- Windows and Python versions, plus any relevant configuration flags

## Response Timeline & Coordinated Disclosure Policy

- **Initial acknowledgement:** within **48 hours** of receipt
- **Triage & severity assessment:** within **5 business days**
- **Coordinated disclosure window:** **90 days** from the initial report, or earlier by mutual agreement once a patch and release are published
- **Remediation:** Confirmed vulnerabilities are patched privately via GitHub Security Advisories, released on PyPI and GitHub Releases, and credited to the reporter upon request
