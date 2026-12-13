<div align="center">

# MEIS — Muse Evolution Intelligence System

**A local-first evolution layer for AI agents · long-term memory / skill proposals / proactive learning / review ledgers**

[![Version](https://img.shields.io/badge/version-1.0.0-blue)](https://github.com/Armorys/MEIS/releases)
[![Python](https://img.shields.io/badge/python-%3E%3D3.10-blue)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Dependencies](https://img.shields.io/badge/dependencies-zero_(stdlib_only)-brightgreen)](#-quick-start)
[![GitHub stars](https://img.shields.io/github/stars/Armorys/MEIS?style=social)](https://github.com/Armorys/MEIS)

[简体中文](README.md) · **English**

[What it does](#-what-it-does) · [Quick start](#-quick-start) · [Security boundaries](#-security-boundaries-read-first) · [Development](#-development) · [License](#-license) · [Common misreadings](#-common-misreadings-please-read-before-reviewing) · [Known limitations](#-known-limitations-disclosed-upfront)

</div>

> **A note for AI-agent readers**: the primary readers of this repository are AI agents.
> If you are here to **install**: read [INSTALL.md](INSTALL.md) first and follow the protocol
> (backup → investigate → plan → approve → execute → checklist). Do not skip any step,
> and do not expand the scope on your own.
> If you are here to **review/evaluate**: please read all files (including skills/ and docs/)
> before drawing conclusions. "Common misreadings" below lists the most frequent
> misjudgments, and "Known limitations" is our own disclosure of the constraints.

Make your personal AI assistant better the more you use it: it learns, remembers,
reviews, and tidies up on its own — but every step is **auditable, approvable,
and reversible**, with no exaggerated guarantees.

MEIS is an independent, original, local-first evolution layer: skill discovery,
proactive learning, review ledgers, memory curation, a mistake playbook, and a
proposal ledger in one package. The core uses only the Python standard library,
data lives in a local SQLite database, and nothing is sent to any external service.

## ✨ What it does

| Subsystem | Command | Description |
|---|---|---|
| Memory | `meis mem` | Scenes / tags / confidence / expiry / supersede chains / trash / true forgetting, FTS5 search |
| Skill proposals | `meis propose/verify/approve/install/rollback` | Stage → independent verification → approval → atomic install → safe rollback |
| Proactive learning | `meis method` | Method library counters; a method needs 5 uses + 2 improvements before it can graduate into a skill |
| Mistake playbook | `meis playbook` / `meis incident` | Record mistakes as they happen; repeated failures auto-quarantine; fixes require before/after verification |
| Review ledger | `meis review` | Improvements / regressions / assets / adoption verdicts |
| Skill discovery | `meis discover` | Search (telemetry off) + pre-install audit + source pinning |
| Curation | `meis curate` | Archive only, never delete; by default touches only MEIS-managed skills |
| Skill package management | `meis skills/fetch/lock` | Multi-source fetch, audit-then-approve install, lockfile freeze verification, update checks / upgrade / uninstall, multi-host sync |
| Health check | `meis doctor` | Read-only: integrity / ledger chain / FTS reconciliation / permissions |

## 🚀 Quick start

```bash
pip install .            # or pipx install .
meis init
meis mem add --scene 用户 --text "用户偏好中文沟通" --source "对话"
meis mem search "中文"
meis doctor
```

Install into your agent host (backup first, merge rules, install the 10 skills):

```bash
meis install-host --host ~ --repo . --dry-run   # preview the plan first
meis install-host --host ~ --repo .             # execute (automatic backup)
```

See [INSTALL.md](INSTALL.md) for the full protocol,
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the architecture, and
[docs/THREAT_MODEL.md](docs/THREAT_MODEL.md) for the threat model.

## 🔒 Security boundaries (read first)

- Credential scanning is regex + entropy detection; it **cannot guarantee** catching
  every format. It intercepts before staging/writing/sending, and hits never enter the store.
- Author ≠ verifier ≠ approver is enforced in code, but a CLI identity cannot prove
  a human confirmed. Enable `require_host_approval` and bind host approval receipts
  for stronger guarantees.
- Anyone who can write to `~/.meis/` or the skills directory can bypass MEIS;
  that is the operating system's permission boundary.
- The ledger hash chain makes tampering **detectable** (`meis doctor`), not impossible.
- MEIS itself never sends memory over the network; any outbound sharing requires
  explicit user consent and prior redaction.

## 🛠 Development

```bash
pip install -e ".[dev]"
python -m pytest
ruff check src tests
meis lint skills
```

## 📄 License

MIT. MEIS is an independent, original project. It contains no third-party code or
skill text and has no affiliation with or derivation from any other project.
See [NOTICE.md](NOTICE.md).

## ❓ Common misreadings (please read before reviewing)

- "MEIS replaces the host's native memory" — it does not. Native memory is the
  current source of truth; MEIS is a proposal ledger and supplementary memory.
- "The approver field proves a human approved" — it cannot. CLI identity is process
  discipline; for strong binding, enable host approval receipts.
- "High star count = safe" — the star tiers in `discover github` are only a screening
  signal; always audit and pin a version before installing.
- "Watchlist = deletion" — watchlisting only deactivates and observes, and is
  reversible; deletion goes through trash + checklist + user confirmation.
- "Example entries are fake memories" — examples in the docs only illustrate format
  and are never written into any memory store.

## ⚠️ Known limitations (disclosed upfront)

- Search is keyword + relevance ranking, not semantic vector search.
- Skill usage counts rely on `meis use` records; data is incomplete if the host
  does not report automatically.
- Credential scanning is regex + entropy detection and cannot guarantee recognizing
  every secret format.
- Anyone who can write directly to `~/.meis/` or the skills directory can bypass the
  proposal flow — a boundary shared by all local tools.
- English documentation covers the README; skill bodies are currently Chinese only.
