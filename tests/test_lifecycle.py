"""Lifecycle tests: lifecycle, pending, scenes, github tiers, mirror, import, migration."""

import sqlite3

import pytest

from meis.config import save_config
from meis.db import Store
from meis.errors import ConflictError, ValidationError
from meis.memory import Memory


def test_observe_requires_evidence(env):
    mem = env["mem"]
    m = mem.add("方法", "旧工具用法")
    with pytest.raises(ValidationError):
        mem.mark_observed(m["id"], reason="", evidence="x")
    with pytest.raises(ValidationError):
        mem.mark_observed(m["id"], reason="下线", evidence="")
    out = mem.mark_observed(m["id"], reason="工具下线", evidence="实测 404")
    assert out["status"] == "observed" and out["marked_at"]
    with pytest.raises(ConflictError):
        mem.mark_observed(m["id"], reason="x", evidence="y")
    back = mem.unmark(m["id"], note="恢复可用")
    assert back["status"] == "active" and back["marked_at"] is None


def test_lifecycle_report_and_deletion_list(env):
    mem = env["mem"]
    a = mem.add("信息", "过期优惠")
    mem.mark_observed(a["id"], reason="期限已过", evidence="条目写明截止日")
    b = mem.add("收藏", "失效链接")
    mem.trash(b["id"])
    env["store"].conn.execute(
        "UPDATE memories SET trashed_at='2020-01-01T00:00:00+00:00' WHERE id=?",
        (b["id"],),
    )
    env["store"].conn.commit()
    report = mem.lifecycle_report()
    assert len(report["observed"]) == 1
    assert report["observed"][0]["due_for_trash"] is False
    assert [d["id"] for d in report["deletion_list"]] == [b["id"]]
    assert report["deletion_list"][0]["trashed_days"] > 30


def test_pending_review_flow(env):
    mem = env["mem"]
    m = mem.add("规矩", "报表先列提纲")
    r = mem.pending_review_add(m["id"], "长期未提及", "是否仍有效")
    assert mem.get(m["id"])["status"] == "active"
    out = mem.pending_review_resolve(r["id"], "valid")
    assert out["verdict"] == "valid"
    assert mem.pending_review_list() == []
    r2 = mem.pending_review_add(m["id"], "用户说不用了")
    mem.pending_review_resolve(r2["id"], "stale")
    assert mem.get(m["id"])["status"] == "observed"
    with pytest.raises(ConflictError):
        mem.pending_review_resolve(r2["id"], "valid")


def test_pending_decisions(env):
    ops = env["ops"]
    p = ops.pending_add("是否安装某技能", recommendation="建议安装")
    assert ops.pending_list()[0]["id"] == p["id"]
    ops.pending_resolve(p["id"], "approved")
    assert ops.pending_list() == []
    with pytest.raises(ConflictError):
        ops.pending_resolve(p["id"], "approved")


def test_scene_governance(env):
    ops = env["ops"]
    with pytest.raises(ConflictError):
        ops.scene_add("网络运维", evidence_count=3)
    out = ops.scene_add("网络运维", evidence_count=5)
    assert "网络运维" in out["scenes"]
    with pytest.raises(ConflictError):
        ops.scene_add("网络运维", evidence_count=9)
    for i in range(4):
        ops.scene_add(f"领域{i}", preset=True)
    with pytest.raises(ConflictError):
        ops.scene_add("超限类", preset=True)


def test_github_tiers(env):
    ops = env["ops"]

    def fake_fetch(query, min_stars):
        if min_stars == 500:
            return [{"full_name": "a/b", "stars": 900}]
        return [
            {"full_name": "c/d", "stars": 80, "has_readme": True,
             "license": "MIT", "issues_active": False},
            {"full_name": "e/f", "stars": 60, "has_readme": True,
             "license": None, "issues_active": True},
            {"full_name": "g/h", "stars": 55, "has_readme": False,
             "license": None, "issues_active": False},
        ]

    out = ops.discover_github("pdf tool", fetcher=fake_fetch)
    assert out["tier"] == "niche" and out["tier_dropped"] is True
    assert [c["full_name"] for c in out["candidates"]] == ["c/d", "e/f"]


def test_mirror_sync(env):
    mem = env["mem"]
    mirror = env["tmp"] / "scenes"
    mem.cfg["mirror_dir"] = str(mirror)
    save_config(mem.cfg)
    m = mem.add("方法", "镜像测试条目")
    text = (mirror / "方法.md").read_text(encoding="utf-8")
    assert "镜像测试条目" in text and "【方法】" in text
    mem.mark_observed(m["id"], reason="过时", evidence="实测")
    text = (mirror / "方法.md").read_text(encoding="utf-8")
    assert "留观" in text


def test_import_list_and_audit(env):
    mem = env["mem"]
    items = [
        {"time": "2026-01-01", "text": "旧记忆一", "scene": "收藏"},
        {"text": "无日期记忆", "scene": "收藏"},
        {"text": "x", "scene": "不存在的场景"},
    ]
    dry = mem.import_list(items, dry_run=True)
    assert dry["added"] == 2 and len(dry["rejected"]) == 1 and dry["reconciled"]
    assert mem.audit()["total"] == 0
    mem.import_list(items, dry_run=False)
    audit = mem.audit()
    assert audit["total"] == 2 and audit["fts_in_sync"]
    found = mem.search("无日期")
    assert "日期不详" in found[0]["source"]


def test_schema_v1_migration(tmp_path, monkeypatch):
    home = tmp_path / "old"
    home.mkdir()
    db = home / "meis.db"
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE memories(id INTEGER PRIMARY KEY, scene TEXT NOT NULL,"
        " text TEXT NOT NULL, source TEXT NOT NULL DEFAULT '',"
        " confidence REAL NOT NULL DEFAULT 1.0,"
        " status TEXT NOT NULL DEFAULT 'active'"
        " CHECK(status IN ('active','superseded','archived','trashed')),"
        " supersedes INTEGER, superseded_by INTEGER,"
        " content_hash TEXT NOT NULL DEFAULT '', expires_at TEXT, trashed_at TEXT,"
        " created_at TEXT NOT NULL, updated_at TEXT NOT NULL DEFAULT '')"
    )
    conn.execute(
        "INSERT INTO memories(scene,text,created_at) VALUES('方法','旧条目','2026-01-01')"
    )
    conn.execute("PRAGMA user_version=1")
    conn.commit()
    conn.close()
    monkeypatch.setenv("MEIS_HOME", str(home))
    monkeypatch.setenv("MEIS_CONFIG", str(home / "config.json"))
    store = Store(db)
    mem = Memory(store, "tester")
    rows = mem.search("旧条目")
    assert rows and rows[0]["text"] == "旧条目"
    out = mem.mark_observed(rows[0]["id"], reason="过时", evidence="实测")
    assert out["status"] == "observed"
    assert list(home.glob("*.pre-v2-*.bak")), "migration backup missing"
    store.close()
