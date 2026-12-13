# Threat Model

## Assets
Long-term memories, skill files, the ledger, approval integrity, external
and the user's trust that "installed" means reviewed.

## Adversaries and failure modes
1. **The model itself** — hallucinating approval, reusing stale patches,
   storing secrets, archiving the wrong skills, claiming verification it skipped.
2. **Malicious or sloppy third-party skills** — prompt injection, credential
   exfiltration instructions, destructive commands hidden in references/scripts.
3. **Accidents** — crashes mid-write, concurrent processes, clock/timezone
   confusion, filename encoding, archive name collisions.
4. **Curious local processes** — reading a world-readable database.

## Controls
- Secret scan before staging/writing/sending; DB and config files mode 0600.
- Proposal target restricted to `<name>/SKILL.md`; base-hash stale detection;
  atomic file replacement; rollback refuses to clobber post-install edits.
- Role separation (author != reviewer != approver for high risk) plus optional
  host-approval receipt requirement. This raises the bar; it does not prove
  humanity. Hosts should bind approval to a real user confirmation UI.
- Hash-chained append-only ledger; `doctor` verifies chain, integrity,
  foreign keys, FTS reconciliation, and permissions. Doctor is read-only
  unless `--init` is passed.
- Discovery audits a skill directory (scripts, network, secrets, license,
  manifest hash) before any install; installs are pinned to a recorded hash.
- MEIS makes no external network calls by itself; discovery search is
  user-initiated, read-only, and never installs anything.

## Explicit non-goals
- Defending against an attacker who can already write to `~/.meis` or the
  skills directory. File permissions and OS accounts are that boundary.
- Guaranteeing that no secret format can ever slip through pattern scanning.
- Replacing the host agent's native memory, sandbox, or permission system.
