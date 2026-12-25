import pytest

from meis.errors import ConflictError, NotFoundError, SecretDetected, ValidationError


def test_add_and_search_chinese(env):
    env["mem"].add("用户", "用户常用编辑器是 vim", source="对话")
    rows = env["mem"].search("编辑器")
    assert rows and "vim" in rows[0]["text"]


def test_add_empty_rejected(env):
    with pytest.raises(ValidationError):
        env["mem"].add("信息", "   ")


def test_add_secret_rejected_and_not_stored(env):
    with pytest.raises(SecretDetected):
        env["mem"].add("信息", "password: hunter2xyz")
    n = env["store"].conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
    assert n == 0


def test_unknown_scene_rejected(env):
    with pytest.raises(ValidationError):
        env["mem"].add("不存在", "文本")
    with pytest.raises(ValidationError):
        env["mem"].search("文本", scene="不存在")


def test_duplicate_refused(env):
    env["mem"].add("用户", "用户喜欢喝美式咖啡不加糖")
    with pytest.raises(ConflictError):
        env["mem"].add("用户", "用户喜欢喝美式咖啡不加糖")


def test_supersede_and_undo(env):
    old = env["mem"].add("用户", "用户常用编辑器是 vim")
    new = env["mem"].add("用户", "用户常用编辑器是 emacs", supersedes=old["id"])
    assert env["mem"].get(old["id"])["status"] == "superseded"
    rows = env["mem"].search("编辑器")
    assert rows[0]["id"] == new["id"]
    result = env["mem"].undo(new["id"])
    assert result["restored"] == old["id"]
    assert env["mem"].get(old["id"])["status"] == "active"


def test_supersede_branch_refused(env):
    old = env["mem"].add("用户", "用户住在新加坡东部")
    env["mem"].add("用户", "用户住在新加坡西部", supersedes=old["id"])
    with pytest.raises(ConflictError):
        env["mem"].add("用户", "用户住在新加坡北部", supersedes=old["id"])


def test_supersede_missing(env):
    with pytest.raises(NotFoundError):
        env["mem"].add("用户", "新事实", supersedes=999)


def test_history_chain(env):
    a = env["mem"].add("决策", "决定使用方案甲处理导入")
    b = env["mem"].add("决策", "决定使用方案乙处理导入", supersedes=a["id"])
    chain = env["mem"].history(b["id"])
    assert [c["id"] for c in chain] == [b["id"], a["id"]]


def test_restore_superseded_memory_stays_superseded(env):
    old = env["mem"].add("信息", "用户早上喜欢喝茶")
    new = env["mem"].add("信息", "用户早上喜欢喝咖啡", supersedes=old["id"])
    env["mem"].trash(old["id"])
    result = env["mem"].restore(old["id"])
    assert result["status"] == "superseded"
    assert env["mem"].get(old["id"])["status"] == "superseded"
    assert env["mem"].get(new["id"])["status"] == "active"
    assert [r["id"] for r in env["mem"].search("用户早上喜欢")] == [new["id"]]


def test_trash_restore_purge(env):
    m = env["mem"].add("信息", "一条临时信息待清理")
    env["mem"].trash(m["id"])
    assert env["mem"].search("临时信息") == []
    env["mem"].restore(m["id"])
    assert env["mem"].search("临时信息")
    with pytest.raises(ValidationError):
        env["mem"].purge(m["id"], confirm="yes")
    env["mem"].purge(m["id"], confirm=f"PURGE-{m['id']}")
    with pytest.raises(NotFoundError):
        env["mem"].get(m["id"])
    # Ledger keeps hash only, not the text.
    details = " ".join(r[0] for r in env["store"].conn.execute("SELECT detail FROM ledger"))
    assert "临时信息" not in details


def test_search_limit_validation(env):
    with pytest.raises(ValidationError):
        env["mem"].search("x", limit=0)
    with pytest.raises(ValidationError):
        env["mem"].search("x", limit=-1)
    with pytest.raises(ValidationError):
        env["mem"].search("   ")


def test_tags_and_filter(env):
    env["mem"].add("收藏", "一篇关于 SQLite 的文章", tags=["db", "reading"])
    assert env["mem"].search("SQLite", tag="db")
    assert env["mem"].search("SQLite", tag="nope") == []


def test_export_refuses_overwrite_handwritten(env, tmp_path):
    env["mem"].add("用户", "用户偏好深色主题")
    out = tmp_path / "scenes"
    out.mkdir()
    (out / "用户.md").write_text("用户手写内容\n", encoding="utf-8")
    result = env["mem"].export(out)
    assert str(out / "用户.md") in result["skipped"]
    assert "手写" in (out / "用户.md").read_text(encoding="utf-8")
    result2 = env["mem"].export(out, force=True)
    assert str(out / "用户.md") in result2["written"]
    assert list(out.glob("用户.md.bak-*"))  # backup kept


def test_import_json_dry_run_and_apply(env):
    data = [
        {"scene": "用户", "text": "导入的事实一"},
        {"scene": "用户", "text": "password: hunter2xyz"},
        {"scene": "坏场景", "text": "x"},
    ]
    dry = env["mem"].import_json(data, dry_run=True)
    assert dry["added"] == 1 and len(dry["rejected"]) == 2
    assert env["mem"].search("导入的事实") == []
    applied = env["mem"].import_json(data, dry_run=False)
    assert applied["added"] == 1
    again = env["mem"].import_json(data, dry_run=False)
    assert again["skipped_duplicate"] == 1


def test_fts_rebuild_recovers(env):
    env["mem"].add("用户", "用户养了一只橘猫")
    env["store"].conn.execute("DELETE FROM memories_fts")
    assert env["mem"].search("橘猫") == []
    env["mem"].rebuild_fts()
    assert env["mem"].search("橘猫")


def test_expiry_lifecycle(env):
    env["mem"].add("信息", "已过期的活动信息", expires_at="2020-01-01T00:00:00+00:00")
    assert env["mem"].expired_candidates()
