import os

import pytest
from conftest import GOOD, write_skill

from meis.errors import ConflictError, SecretDetected, ValidationError


def stage(env, name="alpha", author="alice", body=None, kind="create"):
    return env["props"].propose(kind, f"{name}/SKILL.md", body or GOOD.format(name=name), author=author)


def full_install(env, name="alpha"):
    p = stage(env, name)
    env["props"].verify(p["id"], reviewer="bob", verdict="pass", note="审查通过")
    env["props"].approve(p["id"], approver="user")
    return env["props"].install(p["id"])


def test_full_flow_and_rollback(env):
    installed = full_install(env)
    path = env["skills"] / "alpha" / "SKILL.md"
    assert path.exists() and installed["status"] == "installed"
    # Registered as managed for curation.
    row = env["store"].conn.execute("SELECT origin FROM managed_skills WHERE name='alpha'").fetchone()
    assert row and row[0].startswith("proposal:")
    env["props"].rollback(installed["id"])
    assert not path.exists()
    assert list((env["skills"] / "_archive").glob("alpha-rollback-*.md"))


def test_secret_proposal_rejected_not_stored(env):
    body = GOOD.format(name="leaky") + "\npassword: hunter2xyz\n"
    with pytest.raises(SecretDetected):
        stage(env, "leaky", body=body)
    rows = env["store"].conn.execute("SELECT body FROM proposals").fetchall()
    assert rows == []
    details = " ".join(r[0] for r in env["store"].conn.execute("SELECT detail FROM ledger"))
    assert "hunter2" not in details


@pytest.mark.parametrize(
    "target",
    [
        "beta/evil.py",
        "SKILL.md",
        "../x/SKILL.md",
        "alpha/../beta/SKILL.md",
        "/abs/SKILL.md",
        "Alpha/SKILL.md",
        "alpha/SKILL.md/extra",
        "_archive/x/SKILL.md",
    ],
)
def test_target_restricted(env, target):
    with pytest.raises(ValidationError):
        env["props"].propose("create", target, GOOD.format(name="alpha"), author="alice")


def test_author_cannot_verify_or_approve(env):
    p = stage(env)
    with pytest.raises(ConflictError):
        env["props"].verify(p["id"], reviewer="alice", verdict="pass", note="x")
    env["props"].verify(p["id"], reviewer="bob", verdict="pass", note="ok")
    with pytest.raises(ConflictError):
        env["props"].approve(p["id"], approver="alice")
    # High risk: approver cannot be reviewer either.
    with pytest.raises(ConflictError):
        env["props"].approve(p["id"], approver="bob")


def test_stale_patch_refused(env):
    write_skill(env["skills"], "alpha")
    body = GOOD.format(name="alpha").replace("2. 执行并核对结果", "2. 执行旧补丁")
    p = env["props"].propose("patch", "alpha/SKILL.md", body, author="alice")
    # User edits after staging.
    path = env["skills"] / "alpha" / "SKILL.md"
    path.write_text(path.read_text(encoding="utf-8") + "\n用户手写修改\n", encoding="utf-8")
    result = env["props"].verify(p["id"], reviewer="bob", verdict="pass", note="ok")
    assert result["status"] == "blocked"
    assert "用户手写修改" in path.read_text(encoding="utf-8")


def test_rollback_refuses_clobber(env):
    installed = full_install(env)
    path = env["skills"] / "alpha" / "SKILL.md"
    path.write_text(path.read_text(encoding="utf-8") + "\n安装后修改\n", encoding="utf-8")
    with pytest.raises(ConflictError):
        env["props"].rollback(installed["id"])
    env["props"].rollback(installed["id"], force=True)


def test_patch_backup_restore(env):
    original = write_skill(env["skills"], "alpha").read_text(encoding="utf-8")
    body = GOOD.format(name="alpha").replace("1. 检查输入", "1. 检查输入并记录")
    p = env["props"].propose("patch", "alpha/SKILL.md", body, author="alice")
    assert p["risk"] == "medium"
    env["props"].verify(p["id"], reviewer="bob", verdict="pass", note="ok")
    env["props"].approve(p["id"], approver="user")
    env["props"].install(p["id"])
    env["props"].rollback(p["id"])
    assert (env["skills"] / "alpha" / "SKILL.md").read_text(encoding="utf-8") == original


def test_batch_never_high_risk(env):
    write_skill(env["skills"], "alpha")
    body = GOOD.format(name="alpha").replace("1. 检查输入", "1. 检查输入并记录")
    medium = env["props"].propose("patch", "alpha/SKILL.md", body, author="alice")
    high = stage(env, "beta")
    for p in (medium, high):
        env["props"].verify(p["id"], reviewer="bob", verdict="pass", note="ok")
    result = env["props"].approve_batch([medium["id"], high["id"]], approver="user")
    assert result["approved"] == [medium["id"]]
    assert result["refused"] and result["refused"][0]["id"] == high["id"]


def test_illegal_transitions(env):
    p = stage(env)
    with pytest.raises(ConflictError):
        env["props"].approve(p["id"], approver="user")  # not verified
    with pytest.raises(ConflictError):
        env["props"].install(p["id"])
    with pytest.raises(ConflictError):
        env["props"].rollback(p["id"])
    env["props"].withdraw(p["id"])
    with pytest.raises(ConflictError):
        env["props"].verify(p["id"], reviewer="bob", verdict="pass", note="x")


def test_duplicate_skill_blocked(env):
    write_skill(env["skills"], "alpha")
    body = GOOD.format(name="beta").replace("beta", "alpha").replace("name: alpha", "name: beta")
    p = env["props"].propose("create", "beta/SKILL.md", body, author="alice")
    result = env["props"].verify(p["id"], reviewer="bob", verdict="pass", note="ok")
    assert result["status"] == "blocked"


def test_concurrent_proposal_clash(env):
    stage(env)
    with pytest.raises(ConflictError):
        stage(env, body=GOOD.format(name="alpha").replace("检查输入", "检查全部输入"))


def test_expired_proposal(env):
    p = stage(env)
    env["store"].conn.execute("UPDATE proposals SET expires_at='2020-01-01T00:00:00+00:00' WHERE id=?", (p["id"],))
    with pytest.raises(ConflictError):
        env["props"].verify(p["id"], reviewer="bob", verdict="pass", note="ok")
    assert env["props"].get(p["id"])["status"] == "expired"


def test_host_approval_required(env, monkeypatch):
    from meis.config import load_config, save_config

    cfg = load_config()
    cfg["require_host_approval"] = True
    save_config(cfg)
    from meis.proposals import Proposals

    props = Proposals(env["store"], "tester", env["skills"])
    p = props.propose("create", "alpha/SKILL.md", GOOD.format(name="alpha"), author="alice")
    props.verify(p["id"], reviewer="bob", verdict="pass", note="ok")
    with pytest.raises(ConflictError):
        props.approve(p["id"], approver="user")
    props.approve(p["id"], approver="user", receipt="host-card-123")


def test_symlink_target_refused(env, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    os.symlink(outside, env["skills"] / "alpha")
    with pytest.raises(ValidationError):
        stage(env, "alpha")


def test_diff(env):
    write_skill(env["skills"], "alpha")
    body = GOOD.format(name="alpha").replace("1. 检查输入", "1. 检查输入并记录")
    p = env["props"].propose("patch", "alpha/SKILL.md", body, author="alice")
    assert "检查输入并记录" in env["props"].diff(p["id"])


def test_install_refuses_pinned_skill(env):
    original = write_skill(env["skills"], "alpha").read_text(encoding="utf-8")
    env["ops"].pin("alpha")
    body = GOOD.format(name="alpha").replace("1. 检查输入", "1. 检查输入并记录")
    p = env["props"].propose("patch", "alpha/SKILL.md", body, author="alice")
    env["props"].verify(p["id"], reviewer="bob", verdict="pass", note="ok")
    env["props"].approve(p["id"], approver="user")
    with pytest.raises(ConflictError):
        env["props"].install(p["id"])
    # File untouched and proposal still approved, so unpinning unblocks it.
    assert (env["skills"] / "alpha" / "SKILL.md").read_text(encoding="utf-8") == original
    assert env["props"].get(p["id"])["status"] == "approved"
    env["ops"].pin("alpha", pinned=False)
    assert env["props"].install(p["id"])["status"] == "installed"


def test_install_refuses_frontmatter_pinned_skill(env):
    pinned_body = GOOD.format(name="alpha").replace(
        "license: MIT", "license: MIT\npinned: true"
    )
    write_skill(env["skills"], "alpha", body=pinned_body)
    body = GOOD.format(name="alpha").replace("1. 检查输入", "1. 检查输入并记录")
    p = env["props"].propose("patch", "alpha/SKILL.md", body, author="alice")
    env["props"].verify(p["id"], reviewer="bob", verdict="pass", note="ok")
    env["props"].approve(p["id"], approver="user")
    with pytest.raises(ConflictError):
        env["props"].install(p["id"])
    assert (env["skills"] / "alpha" / "SKILL.md").read_text(encoding="utf-8") == pinned_body
