# Security policy

## Reporting
Please do not open a public issue for credential leaks, approval bypasses, or
path-traversal writes. Use the repository's **Security → Report a
vulnerability** for private disclosure. We aim to acknowledge within 7 days.

## Security boundaries (read before trusting MEIS)
- Secret scanning is pattern + entropy based. It **cannot guarantee** catching
  every credential format. Treat it as a safety net, not a vault.
- Role separation (author ≠ reviewer ≠ approver) and approval records raise
  the bar against mistakes. A CLI flag cannot prove a human confirmed.
  Enable `require_host_approval` and bind approval to your host's real
  confirmation UI for stronger guarantees.
- Anyone who can write to `~/.meis/` or your skills directory can bypass
  MEIS. OS accounts and file permissions are that boundary.
- The ledger is hash-chained: tampering is *detectable* via `meis doctor`,
  not impossible.
- MEIS itself sends nothing to any external service. Memory stays in the
  local database unless the user explicitly exports or shares it.
