# MEIS Architecture

MEIS (Muse Evolution Intelligence System) is an original, local-first
evolution layer for personal AI agents: one auditable system for memory,
skill proposals, active learning, mistake playbooks, review ledgers,
skill discovery, and curation.

| Subsystem | What it does |
|---|---|
| `mem` + scenes | Scene-classified memory with an invalidation lifecycle: mark, observe, trash, confirm, purge; deletion is never silent |
| `propose` pipeline | Staged proposals, independent verification, user approval, atomic install and rollback; hash-chained ledger, base-hash stale checks, secret rejection at staging, install refused over a pinned skill |
| `method` | Method library with use/improvement counters and a promotion gate (5 uses, 2 improvements) before a method may become a skill |
| `playbook` + `incident` | Mistake capture, quarantine after repeated failure, repair verified by replay plus a control check |
| `review` | Improvement log, regression checks, asset and adoption ledgers with effectiveness judgment dates |
| `discover` / `catalog` | Skill search and offline catalog lookup, always audit-before-install with source pinning; no unattended global installs |
| `curate` | Archive-only cleanup of MEIS-managed skills, with pinning and dry-run plans |
| `audit-library` | Baseline audit of the installed skill library: near-duplicate rules, stale markers, lint errors |

## Principles

1. **Local and canonical.** The SQLite store on the user's machine is the
   source of truth. MEIS sends nothing to any external service by itself.
2. **No silent mutation.** Every state change is a ledger entry in the same
   transaction as the change. The ledger is hash-chained so tampering is
   detectable.
3. **Approval is a host event, not a string.** MEIS records who approved and
   can require a host approval receipt (`require_host_approval`), but a CLI
   flag alone cannot prove a human clicked. Documentation must never claim
   otherwise.
4. **Secrets never land.** Secret scanning runs before staging and before
   memory writes. Scanning is defense-in-depth, not a guarantee.
5. **Archive, don't delete.** Cleanup moves things to trash/archive with a
   retention window and explicit confirmation. True purge exists for
   erasure requests and is itself ledger-recorded (by hash, not content).
6. **Original implementation.** All code and skill text in this repository
   were written for MEIS; there is no third-party code in the tree.

## Data model

SQLite (WAL, foreign keys on, busy timeout, schema versioned with
migrations): memories (+tags, FTS5 index), proposals, ledger (hash chain),
methods, playbooks, incidents, improvements, regression checks, assets,
adoptions, managed skills, discoveries, usage, pending reviews, pending
decisions.

## Threat model summary

In scope: accidental secret storage, stale-patch overwrite, forged role
strings (mitigated, not eliminated), archive collisions, index desync,
partial writes, prompt-injected skill content (audit + approval gate).
Out of scope: an attacker with write access to the user's home directory
or database file; a compromised host agent; guaranteeing secret detection.
See `docs/THREAT_MODEL.md`.
