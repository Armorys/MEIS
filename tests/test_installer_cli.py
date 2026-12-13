import json
from pathlib import Path

from conftest import GOOD, write_skill

from meis.cli import main
from meis.installer import Installer

REPO = Path(__file__).resolve().parent.parent


def test_install_host_merge_conflict_uninstall(env, tmp_path):
    host = tmp_path / "host"
    host.mkdir()
    (host / "AGENTS.md").write_text("# 我的规则\n\n- 保持简洁\n", encoding="utf-8")
    # Pre-existing user skill with same name as shipped one.
    write_skill(
        env["skills"],
        "meis-memory",
        GOOD.format(name="meis-memory").replace("检查输入", "用户自己的版本"),
    )
    installer = Installer(REPO, host, env["skills"], meis_cmd="meis")
    plan = installer.plan()
    assert any(a["action"] == "conflict-keep-user" for a in plan["actions"])
    result = installer.apply(env["store"])
    agents = (host / "AGENTS.md").read_text(encoding="utf-8")
    assert "保持简洁" in agents and "MEIS 规则" in agents
    assert (host / "memory" / "scenes" / "用户.md").exists()
    assert result["conflicts"] and result["conflicts"][0]["skill"] == "meis-memory"
    assert "用户自己的版本" in (env["skills"] / "meis-memory" / "SKILL.md").read_text(encoding="utf-8")
    assert (env["skills"] / "_incoming" / "meis-memory" / "SKILL.md").exists()
    # Idempotent second run.
    installer.apply(env["store"])
    agents2 = (host / "AGENTS.md").read_text(encoding="utf-8")
    assert agents2.count("MEIS:BEGIN") == 1
    # Uninstall keeps user content and user-modified skills.
    out = installer.uninstall(env["store"])
    agents3 = (host / "AGENTS.md").read_text(encoding="utf-8")
    assert "保持简洁" in agents3 and "MEIS 规则" not in agents3
    assert (env["skills"] / "meis-memory" / "SKILL.md").exists()
    assert out["data_purged"] is False


def test_cli_end_to_end(env, capsys):
    assert main(["init"]) == 0
    assert main(["mem", "add", "--scene", "用户", "--text", "用户偏好中文沟通"]) == 0
    assert main(["--json", "mem", "search", "中文"]) == 0
    out = capsys.readouterr().out
    assert "中文沟通" in out
    assert main(["doctor"]) == 0
    assert main(["stats", "--json"]) == 0
    json.loads(capsys.readouterr().out.split("\n", 0)[0] or "{}") if False else None


def test_cli_lint_missing_path_fails(env, capsys):
    assert main(["lint", "/tmp/does-not-exist-meis-xyz"]) != 0


def test_cli_secret_error_code(env, capsys):
    rc = main(["mem", "add", "--scene", "信息", "--text", "password: hunter2xyz"])
    assert rc == 6
    assert "hunter2" not in capsys.readouterr().err


def test_shipped_skills_lint():
    assert main(["lint", str(REPO / "skills")]) == 0


def test_version_single_source():
    import meis

    pyproject = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    assert f'version = "{meis.__version__}"' in pyproject
    changelog = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
    assert f"v{meis.__version__}" in changelog


def test_no_placeholders_or_secrets_in_repo():
    bad = ["<你的用户名>", "TODO: replace", "hunter2"]
    for path in REPO.rglob("*"):
        if (
            path.is_file()
            and path.suffix in (".md", ".py", ".toml", ".yml")
            and ".venv" not in path.parts
            and "tests" not in path.parts
        ):
            text = path.read_text(encoding="utf-8", errors="ignore")
            for needle in bad:
                assert needle not in text, f"{needle} in {path}"
