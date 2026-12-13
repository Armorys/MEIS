"""Audit tests: baseline audit, pin, journey, catalog, sources, budget, verdicts."""

import json

import pytest
from conftest import GOOD, write_skill

from meis.errors import ValidationError


def test_audit_library(env):
    skills = env["skills"]
    write_skill(skills, "alpha")
    write_skill(skills, "beta", GOOD.format(name="alpha").replace("alpha", "beta"))
    write_skill(skills, "gamma", GOOD.format(name="gamma") + "\n注：旧诊断已过时。\n")
    out = env["ops"].audit_library()
    kinds = {f["kind"] for f in out["findings"]}
    assert out["skills"] == 3
    assert "near-duplicate" in kinds
    assert "stale-marker" in kinds


def test_pin_and_curate(env):
    write_skill(env["skills"], "keepme")
    env["ops"].register_skill("keepme", origin="test")
    out = env["ops"].pin("keepme")
    assert out["pinned"] is True
    report = env["ops"].curate(days=1)
    assert "keepme" in report.get("pinned_kept", [])


def test_journey(env):
    env["mem"].add("方法", "时间线条目")
    out = env["ops"].journey()
    assert out["events"]
    assert "学习时间线" in out["markdown"]


def test_catalog_search(env):
    index = env["tmp"] / "skills.json"
    index.write_text(json.dumps([
        {"name": "pdf-pro", "description": "PDF tools", "category": "document"},
        {"name": "git-pro", "description": "Git workflow", "category": "dev"},
    ]), encoding="utf-8")
    out = env["ops"].catalog_search(str(index), "pdf")
    assert [h["name"] for h in out["hits"]] == ["pdf-pro"]
    assert out["categories"] == ["dev", "document"]
    out = env["ops"].catalog_search(str(index), "", category="dev")
    assert [h["name"] for h in out["hits"]] == ["git-pro"]


def test_sources_check_offline(env):
    registry = env["tmp"] / "sources.json"
    registry.write_text(json.dumps({"sources": [
        {"name": "ref", "kind": "reference", "covers": ["x"],
         "repo": "https://example.invalid/r", "recorded_head": "abc"},
    ]}), encoding="utf-8")
    out = env["ops"].sources_check(str(registry))
    assert out["sources"][0]["status"] == "manual"


def test_memory_budget(env):
    env["mem"].add("用户", "预算测试" * 10)
    out = env["mem"].budget()
    assert out["budget_chars"] == 2200
    assert out["active_chars"] == 40
    assert out["over_by"] == 0


def test_verify_verdict_alias_and_confidence(env):
    props = env["props"]
    body = GOOD.format(name="newskill")
    p = props.propose("create", "newskill/SKILL.md", body,
                      author="alice", reason="test")
    out = props.verify(p["id"], reviewer="bob", verdict="verified",
                       note="逐项核对", confidence=4)
    assert out["status"] == "verified"
    assert out["verify_confidence"] == 4
    p2 = props.propose("create", "other/SKILL.md", GOOD.format(name="other"),
                       author="alice", reason="test")
    with pytest.raises(ValidationError):
        props.verify(p2["id"], reviewer="bob", verdict="verified",
                     note="x", confidence=9)
