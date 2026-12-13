import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from meis.db import Store  # noqa: E402
from meis.memory import Memory  # noqa: E402
from meis.ops import Ops  # noqa: E402
from meis.proposals import Proposals  # noqa: E402

GOOD = """---
name: {name}
description: 当用户需要{name}相关操作时使用，按固定步骤完成并检查结果，避免常见遗漏
license: MIT
metadata:
  version: "1.0.0"
---

# {name}

## 步骤
1. 检查输入
2. 执行并核对结果

## 测试
给定输入，输出包含检查结果。

## 来源
测试夹具（虚构）。
"""


@pytest.fixture()
def env(tmp_path, monkeypatch):
    home = tmp_path / "meis-home"
    skills = tmp_path / "skills"
    skills.mkdir()
    monkeypatch.setenv("MEIS_HOME", str(home))
    monkeypatch.setenv("MEIS_DB", str(home / "meis.db"))
    monkeypatch.setenv("MEIS_SKILLS", str(skills))
    monkeypatch.setenv("MEIS_CONFIG", str(home / "config.json"))
    store = Store(home / "meis.db")
    yield {
        "home": home,
        "skills": skills,
        "store": store,
        "tmp": tmp_path,
        "mem": Memory(store, "tester"),
        "props": Proposals(store, "tester", skills),
        "ops": Ops(store, "tester", skills),
    }
    store.close()


def write_skill(skills: Path, name: str, body: str | None = None) -> Path:
    d = skills / name
    d.mkdir(parents=True, exist_ok=True)
    p = d / "SKILL.md"
    p.write_text(body if body is not None else GOOD.format(name=name), encoding="utf-8")
    return p
