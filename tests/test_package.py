"""Package-management tests: lockfile, lifecycle, sources, use, multi-host sync."""

import json

import pytest
from conftest import GOOD, write_skill

from meis.config import save_config
from meis.errors import ConflictError, ValidationError
from meis.skills_pm import SkillPM, folder_hash


@pytest.fixture()
def pm(env):
    return SkillPM(env["store"], "tester", env["skills"])


def test_list_remove_init(env, pm):
    write_skill(env["skills"], "alpha")
    env["ops"].register_skill("alpha", origin="local")
    listing = pm.list_skills()
    assert listing["count"] == 1 and listing["skills"][0]["managed"]
    out = pm.init_skill("brand-new")
    assert "brand-new" in out["path"]
    with pytest.raises(ConflictError):
        pm.init_skill("brand-new")
    with pytest.raises(ValidationError):
        pm.init_skill("Bad Name")
    removed = pm.remove("alpha")
    assert "_archive" in removed["archived_to"]
    assert not (env["skills"] / "alpha").exists()


def test_lockfile_roundtrip_and_drift(env, pm):
    write_skill(env["skills"], "alpha")
    lock = env["tmp"] / "meis-lock.json"
    pm.lock_write(str(lock))
    assert pm.lock_verify(str(lock))["ok"]
    (env["skills"] / "alpha" / "SKILL.md").write_text(
        GOOD.format(name="alpha") + "\n改动\n", encoding="utf-8")
    result = pm.lock_verify(str(lock))
    assert not result["ok"]
    assert result["drift"][0]["problem"] == "hash-mismatch"


def test_fetch_local_audit_and_apply(env, pm):
    src = env["tmp"] / "src"
    write_skill(src, "demo")
    dry = pm.install_from(str(src), "demo", audit_fn=env["ops"].audit_skill_dir)
    assert dry["applied"] is False
    assert not (env["skills"] / "demo").exists()
    done = pm.install_from(str(src), "demo", apply=True,
                           audit_fn=env["ops"].audit_skill_dir)
    assert done["applied"] is True
    assert (env["skills"] / "demo" / "SKILL.md").exists()
    # update from same local source
    upd = pm.update("demo", apply=True, audit_fn=env["ops"].audit_skill_dir)
    assert upd["applied"] is True
    assert "previous_archived_to" in upd


def test_fetch_blocks_secret_skill(env, pm):
    src = env["tmp"] / "bad"
    body = GOOD.format(name="bad") + "\npassword: hunter2xyz123\n"
    write_skill(src, "bad", body)
    out = pm.install_from(str(src), "bad", apply=True,
                          audit_fn=env["ops"].audit_skill_dir)
    assert out.get("blocked") is True
    assert not (env["skills"] / "bad").exists()


def test_use_without_install(env, pm):
    src = env["tmp"] / "src2"
    write_skill(src, "demo2")
    out = pm.use_skill(str(src), "demo2")
    assert out["installed"] is False
    assert "demo2" in out["body"]
    assert not (env["skills"] / "demo2").exists()


def test_wellknown_index(env, pm, monkeypatch):
    import meis.skills_pm as mod

    class FakeResp:
        def read(self):
            return json.dumps({"skills": [
                {"name": "x", "url": "https://example.com/x",
                 "description": "demo"}]}).encode()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(mod.urllib.request, "urlopen", lambda req, timeout=30: FakeResp())
    out = pm.fetch_source("example.com")
    assert out["kind"] == "well-known"
    assert out["candidates"][0]["name"] == "x"


def test_sync_hosts(env, pm):
    write_skill(env["skills"], "alpha")
    extra = env["tmp"] / "other-host"
    pm.cfg["extra_skills_dirs"] = [str(extra)]
    save_config(pm.cfg)
    plan = pm.sync_hosts()
    assert plan["plan"][0]["action"] == "copy"
    assert not (extra / "alpha").exists()
    pm.sync_hosts(apply=True)
    assert folder_hash(extra / "alpha") == folder_hash(env["skills"] / "alpha")
    assert pm.sync_hosts()["plan"][0]["action"] == "skip-identical"
