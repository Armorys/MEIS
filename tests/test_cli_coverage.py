import io
import json
import sys
from pathlib import Path

from conftest import GOOD

from meis.cli import main

REPO = Path(__file__).resolve().parent.parent


def run_ok(capsys, *argv):
    rc = main(list(argv))
    out = capsys.readouterr()
    assert rc == 0, (argv, out.out, out.err)
    return out.out


def test_cli_full_surface(env, capsys, tmp_path, monkeypatch):
    run_ok(capsys, "init")
    run_ok(capsys, "config", "show")
    run_ok(capsys, "config", "set", "proposal_ttl_days", "30")
    run_ok(capsys, "mem", "add", "--scene", "用户", "--text", "用户偏好中文沟通",
           "--tag", "lang")
    run_ok(capsys, "mem", "search", "中文")
    run_ok(capsys, "mem", "get", "1")
    run_ok(capsys, "mem", "history", "1")
    run_ok(capsys, "mem", "export", "--dir", str(tmp_path / "scenes"))
    out = run_ok(capsys, "mem", "export-json")
    assert "中文沟通" in out
    import_file = tmp_path / "import.json"
    import_file.write_text(json.dumps(
        [{"scene": "收藏", "text": "导入的收藏条目"}], ensure_ascii=False),
        encoding="utf-8")
    run_ok(capsys, "mem", "import-json", str(import_file))
    run_ok(capsys, "mem", "import-json", str(import_file), "--apply")
    run_ok(capsys, "mem", "lifecycle")
    run_ok(capsys, "mem", "rebuild-fts")
    run_ok(capsys, "mem", "trash", "2")
    run_ok(capsys, "mem", "restore", "2")
    run_ok(capsys, "mem", "undo", "2")
    run_ok(capsys, "mem", "purge", "2", "--confirm", "PURGE-2")

    skill_file = tmp_path / "alpha.md"
    skill_file.write_text(GOOD.format(name="alpha"), encoding="utf-8")
    run_ok(capsys, "propose", "--kind", "create", "--target", "alpha/SKILL.md",
           "--file", str(skill_file), "--author", "alice", "--reason", "测试")
    run_ok(capsys, "diff", "1")
    run_ok(capsys, "verify", "1", "--reviewer", "bob")
    run_ok(capsys, "verify", "1", "--reviewer", "bob", "--verdict", "pass",
           "--note", "审查通过")
    run_ok(capsys, "approve", "1", "--by", "user")
    run_ok(capsys, "install", "1")
    run_ok(capsys, "proposals", "--status", "installed")
    run_ok(capsys, "rollback", "1")
    beta_file = tmp_path / "beta.md"
    beta_file.write_text(GOOD.format(name="beta"), encoding="utf-8")
    run_ok(capsys, "propose", "--kind", "create", "--target", "beta/SKILL.md",
           "--file", str(beta_file), "--author", "alice")
    run_ok(capsys, "withdraw", "2")

    run_ok(capsys, "method", "add", "m1", "--summary", "先查再做")
    run_ok(capsys, "method", "approve", "m1", "--by", "user")
    run_ok(capsys, "method", "use", "m1")
    run_ok(capsys, "method", "improvement", "m1")
    run_ok(capsys, "method", "failure", "m1")
    run_ok(capsys, "method", "list")
    run_ok(capsys, "playbook", "add", "pb1", "--trigger", "乱码", "--steps", "查编码")
    run_ok(capsys, "playbook", "recall", "乱码")
    run_ok(capsys, "playbook", "pass", "pb1")
    run_ok(capsys, "playbook", "list")
    run_ok(capsys, "incident", "一次事故", "--cause", "根因", "--playbook", "pb1")
    run_ok(capsys, "review", "improvement", "改进一", "--detail", "细节")
    run_ok(capsys, "review", "regression-add", "reg1", "--command", "pytest")
    run_ok(capsys, "review", "regression-record", "reg1", "--result", "pass")
    run_ok(capsys, "review", "asset", "仓库", "--kind", "repo")
    run_ok(capsys, "review", "adoption", "机制一", "--phase", "试行",
           "--judge-at", "2026-12-20")
    run_ok(capsys, "review", "judge", "机制一", "--verdict", "keep")
    run_ok(capsys, "review", "summary")
    run_ok(capsys, "use", "alpha", "--outcome", "ok")
    run_ok(capsys, "register", "alpha", "--origin", "test")
    run_ok(capsys, "curate", "--days", "30")
    audit_dir = tmp_path / "gamma"
    audit_dir.mkdir()
    (audit_dir / "SKILL.md").write_text(GOOD.format(name="gamma"), encoding="utf-8")
    run_ok(capsys, "discover", "audit", str(audit_dir))
    run_ok(capsys, "ledger", "--limit", "5")
    run_ok(capsys, "backup", str(tmp_path / "b.db"))
    run_ok(capsys, "stats")
    run_ok(capsys, "doctor")
    host = tmp_path / "host"
    host.mkdir()
    run_ok(capsys, "install-host", "--host", str(host), "--repo", str(REPO),
           "--dry-run")
    run_ok(capsys, "install-host", "--host", str(host), "--repo", str(REPO))
    run_ok(capsys, "uninstall-host", "--host", str(host), "--repo", str(REPO))

    monkeypatch.setattr(sys, "stdin", io.StringIO("password: hunter2xyz\n"))
    out = run_ok(capsys, "redact")
    assert "hunter2" not in out


def test_cli_json_error(env, capsys):
    rc = main(["--json", "mem", "search", "x", "--scene", "坏场景"])
    assert rc == 2
    err = json.loads(capsys.readouterr().err)
    assert err["error"] == "validation"
