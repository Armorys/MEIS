"""Secret scanning, redaction, and capability-risk analysis.

Defense in depth, not a guarantee: pattern rules for known credential formats,
context rules for `key = value` shapes, and an entropy heuristic for unknown
high-entropy tokens. Findings never include the secret value itself.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Finding:
    rule: str
    start: int
    end: int

    def as_dict(self) -> dict:
        return {"rule": self.rule, "start": self.start, "end": self.end}


# (rule name, pattern). Patterns are anchored to reduce false positives.
_RULES: list[tuple[str, re.Pattern[str]]] = [
    (
        "private-key",
        re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |ED25519 |PGP )?PRIVATE KEY(?: BLOCK)?-----"),
    ),
    ("aws-access-key", re.compile(r"\b(?:AKIA|ASIA|ABIA|ACCA)[0-9A-Z]{16}\b")),
    ("github-token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,}\b")),
    ("github-fine-grained", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{22,}\b")),
    ("gitlab-token", re.compile(r"\bglpat-[A-Za-z0-9_\-]{20,}\b")),
    ("openai-key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_\-]{20,}\b")),
    ("anthropic-key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}\b")),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("slack-token", re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}\b")),
    ("slack-webhook", re.compile(r"https://hooks\.slack\.com/services/[A-Za-z0-9/]+")),
    ("stripe-key", re.compile(r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\b")),
    ("bearer-token", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]{16,}")),
    ("url-credentials", re.compile(r"\b[a-z][a-z0-9+.\-]*://[^\s/:@]+:[^\s/@]{3,}@[^\s/]+")),
    (
        "db-connection-string",
        re.compile(r"(?i)\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis|amqp)://[^\s]+"),
    ),
    (
        "cn-id-card",
        re.compile(r"\b[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx]\b"),
    ),
    (
        "credit-card",
        re.compile(r"\b(?:4\d{3}|5[1-5]\d{2}|3[47]\d{2}|6(?:011|5\d{2}))[ \-]?\d{4}[ \-]?\d{4}[ \-]?\d{3,4}\b"),
    ),
    (
        "generic-assignment",
        re.compile(
            r"(?i)\b(?:api[_-]?key|secret|token|password|passwd|pwd|credential|private[_-]?key|access[_-]?key)"
            r"\s*[:=]\s*['\"]?[^\s'\"]{6,}"
        ),
    ),
    ("cn-password", re.compile(r"(?:密码|口令|密钥)\s*(?:是|为|:|：|=)\s*\S{4,}")),
    (
        "env-secret",
        re.compile(r"(?m)^\s*(?:[A-Z0-9_]*(?:SECRET|TOKEN|PASSWORD|API_?KEY)[A-Z0-9_]*)\s*=\s*\S{6,}\s*$"),
    ),
]

_PLACEHOLDERS = re.compile(
    r"(?i)(placeholder|your[-_ ]|xxx+|<[^>]+>|\*\*\*|redacted|changeme|dummy|fake|sample|test[-_]?key|0{6,})"
)

_TOKEN_RE = re.compile(r"[A-Za-z0-9+/=_\-]{24,}")


def _entropy(s: str) -> float:
    if not s:
        return 0.0
    counts: dict[str, int] = {}
    for ch in s:
        counts[ch] = counts.get(ch, 0) + 1
    n = len(s)
    return -sum((c / n) * math.log2(c / n) for c in counts.values())


def _looks_like_hash(s: str) -> bool:
    return bool(re.fullmatch(r"[0-9a-f]{32,128}", s)) or bool(re.fullmatch(r"[0-9a-f]{8}-[0-9a-f-]{27,}", s))


def scan_secrets(text: str, *, entropy: bool = True) -> list[Finding]:
    """Return findings (rule + span). Values are never returned."""
    findings: list[Finding] = []
    covered: list[tuple[int, int]] = []
    for rule, pat in _RULES:
        for m in pat.finditer(text):
            if _PLACEHOLDERS.search(m.group(0)):
                continue
            findings.append(Finding(rule, m.start(), m.end()))
            covered.append((m.start(), m.end()))
    if entropy:
        for m in _TOKEN_RE.finditer(text):
            tok = m.group(0)
            if any(s <= m.start() < e for s, e in covered):
                continue
            if _looks_like_hash(tok) or _PLACEHOLDERS.search(tok):
                continue
            classes = sum(bool(re.search(p, tok)) for p in (r"[a-z]", r"[A-Z]", r"\d", r"[^A-Za-z0-9]"))
            if classes >= 3 and _entropy(tok) >= 4.2:
                findings.append(Finding("high-entropy", m.start(), m.end()))
    findings.sort(key=lambda f: f.start)
    return findings


def redact(text: str) -> str:
    """Replace secret spans with [REDACTED:<rule>]."""
    findings = scan_secrets(text)
    if not findings:
        return text
    out: list[str] = []
    pos = 0
    for f in findings:
        if f.start < pos:
            continue
        out.append(text[pos : f.start])
        out.append(f"[REDACTED:{f.rule}]")
        pos = f.end
    out.append(text[pos:])
    return "".join(out)


# Capability signals used for risk classification of skill diffs. Matched
# against *added* lines only, so prohibitions in existing text don't count,
# and a line that forbids an action is not treated as performing it.
_CAPABILITIES: list[tuple[str, re.Pattern[str]]] = [
    (
        "network",
        re.compile(r"(?i)\b(?:curl|wget|urllib|requests\.|fetch\(|https?://|socket|nc\s+-|ssh\s|scp\s|ftp)"),
    ),
    (
        "shell-exec",
        re.compile(r"(?i)\b(?:subprocess|os\.system|popen|eval\(|exec\(|bash\s+-c|sh\s+-c)"),
    ),
    (
        "destructive",
        re.compile(r"(?i)(?:rm\s+-rf|rmdir|shutil\.rmtree|os\.remove|unlink\(|drop\s+table|truncate)"),
    ),
    ("privilege", re.compile(r"(?i)\b(?:sudo|chmod\s+[0-7]*7|chown|setuid|administrator)")),
    (
        "credential-access",
        re.compile(r"(?i)(?:\.env\b|credentials|keychain|secret\s*store|\.ssh/|id_rsa|api[_-]?key)"),
    ),
    (
        "persistence",
        re.compile(r"(?i)\b(?:crontab|systemd|launchd|autostart|scheduled\s+task|定时任务|cron)"),
    ),
    (
        "publish",
        re.compile(r"(?i)\b(?:git\s+push|npm\s+publish|twine\s+upload|deploy|发布到|推送到)"),
    ),
    ("payment", re.compile(r"(?i)\b(?:payment|checkout|pay\s|付款|支付|转账)")),
]
_NEGATION = re.compile(
    r"(?i)(?:禁止|不得|不要|不能|never|do not|don't|must not|forbidden|prohibited|no\s+\w+\s+allowed)"
)


def capability_signals(text: str) -> list[str]:
    signals: list[str] = []
    for line in text.splitlines():
        if _NEGATION.search(line):
            continue
        for name, pat in _CAPABILITIES:
            if name not in signals and pat.search(line):
                signals.append(name)
    return signals


def added_lines(old: str, new: str) -> str:
    old_set = set(old.splitlines())
    return "\n".join(line for line in new.splitlines() if line not in old_set)


def classify_risk(kind: str, old: str, new: str) -> tuple[str, list[str]]:
    """Risk tier for a proposal. Create is always high; patch risk follows the diff."""
    signals = capability_signals(added_lines(old, new) if old else new)
    if kind == "create":
        return "high", signals
    if signals:
        return "high", signals
    return "medium", signals
