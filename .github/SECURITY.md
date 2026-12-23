# Security Policy

## Supported Versions

Only the latest release on `main` (currently `v2.5.x`) receives security fixes.

## Threat Model & Protections

- **Loopback-only binding:** The listener binds strictly to `127.0.0.1` and runs non-elevated (`RunLevel Limited`).
- **v2 mutual HMAC-SHA256 authentication:** Both `--local` and SSH modes verify the server before completing authentication; legacy v1 plaintext token fallback is disabled by default (opt-in only via `--allow-v1-fallback` / `WIN_SSH_GUI_ALLOW_V1_FALLBACK=1`).
- **Secret hygiene & guards:** Use `--text-file` / `--text-file -` for secrets in CLI `type`/`clipboard set`, `expected_layout_hash` and `expect_process` guards on mutating actions, and MCP `--read-only` / `--disable-tools` / `--require-active-console` policies.
- For full details on NTFS ACL hardening, symlink/reparse checks, lock-screen detection (`OpenInputDesktop`), and Windows UIPI/UAC boundaries, see [`docs/SECURITY.md`](../docs/SECURITY.md).

## Reporting a Vulnerability

Please report suspected security issues privately via GitHub Security Advisories (**Security -> Advisories -> Report a vulnerability**) rather than opening a public issue. Include reproduction steps, Windows/Python versions, and whether the issue affects `--local`, SSH mode, or the MCP server. We aim to acknowledge reports within 24 hours.
