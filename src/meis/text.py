"""Text utilities: tokenization, frontmatter parsing, skill lint.

Frontmatter parsing implements the subset of YAML that Agent Skills use:
scalar values (plain/quoted), block scalars (`>`/`|`), inline lists, and one
level of nested mapping (`metadata:`). It tolerates BOM and CRLF.
"""

from __future__ import annotations

import re

NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_CJK = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")
_WORD = re.compile(r"[a-z0-9][a-z0-9_\-]*")


def tokens(text: str) -> list[str]:
    """Tokenize for FTS/dedup: CJK bigrams (+unigrams for single chars), latin words."""
    text = text.lower()
    out: list[str] = []
    run: list[str] = []

    def flush() -> None:
        if len(run) == 1:
            out.append(run[0])
        else:
            out.extend(run[i] + run[i + 1] for i in range(len(run) - 1))
        run.clear()

    for ch in text:
        if _CJK.match(ch):
            run.append(ch)
        else:
            if run:
                flush()
    if run:
        flush()
    out.extend(_WORD.findall(text))
    return out


def token_string(text: str) -> str:
    return " ".join(tokens(text))


def jaccard(a: list[str], b: list[str]) -> float:
    sa, sb = set(a), set(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")


def parse_frontmatter(text: str) -> tuple[dict | None, str]:
    """Return (frontmatter dict or None, body)."""
    text = normalize_newlines(text)
    if not text.startswith("---\n"):
        return None, text
    end = text.find("\n---", 4)
    if end == -1:
        return None, text
    raw = text[4:end]
    body = text[end + 4 :]
    if body.startswith("\n"):
        body = body[1:]
    data: dict = {}
    lines = raw.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line[0] in " \t":
            continue  # stray indentation outside a block; lint will flag missing keys
        m = re.match(r"^([A-Za-z0-9_\-]+):\s*(.*)$", line)
        if not m:
            continue
        key, val = m.group(1), m.group(2).strip()
        if val in (">", ">-", "|", "|-", ">+", "|+"):
            block: list[str] = []
            while i < len(lines) and (lines[i].startswith((" ", "\t")) or not lines[i].strip()):
                block.append(lines[i].strip())
                i += 1
            joiner = " " if val.startswith(">") else "\n"
            data[key] = joiner.join(x for x in block if x).strip()
        elif val == "":
            nested: dict[str, str] = {}
            while i < len(lines) and lines[i].startswith((" ", "\t")):
                nm = re.match(r"^\s+([A-Za-z0-9_\-]+):\s*(.*)$", lines[i])
                if nm:
                    nested[nm.group(1)] = _scalar(nm.group(2))
                i += 1
            data[key] = nested if nested else ""
        elif val.startswith("[") and val.endswith("]"):
            data[key] = [_scalar(x) for x in val[1:-1].split(",") if x.strip()]
        else:
            data[key] = _scalar(val)
    return data, body


def _scalar(val: str) -> str:
    val = val.strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in "'\"":
        return val[1:-1]
    return val


REQUIRED_SECTIONS = ("## 测试", "## 来源")
KNOWN_FIELDS = {
    "name",
    "description",
    "license",
    "compatibility",
    "metadata",
    "allowed-tools",
    "pinned",
}


def lint_skill(text: str, expect_name: str | None = None) -> tuple[list[str], list[str]]:
    """Return (errors, warnings) for a SKILL.md document."""
    errors: list[str] = []
    warnings: list[str] = []
    fm, body = parse_frontmatter(text)
    if fm is None:
        return ["缺少 YAML frontmatter"], warnings
    name = fm.get("name", "")
    if not isinstance(name, str) or not name:
        errors.append("frontmatter 缺少 name")
    elif len(name) > 64 or not NAME_RE.match(name):
        errors.append(f"name 不合规（1-64 位小写字母/数字/连字符，无首尾或连续连字符）: {name!r}")
    elif expect_name and name != expect_name:
        errors.append(f"name 与目录名不一致: {name!r} != {expect_name!r}")
    desc = fm.get("description", "")
    if not isinstance(desc, str) or not desc.strip():
        errors.append("frontmatter 缺少 description")
    else:
        if len(desc) > 1024:
            errors.append("description 超过 1024 字符")
        if len(desc) < 20:
            warnings.append("description 太短，触发判断会不准（建议写清做什么 + 何时用）")
    for key in fm:
        if key not in KNOWN_FIELDS:
            warnings.append(f"未知 frontmatter 字段: {key}")
    compat = fm.get("compatibility")
    if isinstance(compat, str) and len(compat) > 500:
        errors.append("compatibility 超过 500 字符")
    for section in REQUIRED_SECTIONS:
        if section not in body:
            errors.append(f"缺少 {section} 段")
    if len(body.splitlines()) > 500:
        warnings.append("正文超过 500 行，建议拆到 references/")
    if not body.strip():
        errors.append("正文为空")
    return errors, warnings
