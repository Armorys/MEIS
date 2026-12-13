import sqlite3
import threading

import pytest

from meis.db import Store
from meis.memory import Memory


def test_ledger_hash_chain_and_tamper_detection(env):
    env["mem"].add("用户", "账本测试事实")
    ok, _ = env["store"].verify_ledger()
    assert ok
    conn = env["store"].conn
    conn.execute("DROP TRIGGER ledger_no_update")
    conn.execute("UPDATE ledger SET action='forged' WHERE id=1")
    ok, msg = env["store"].verify_ledger()
    assert not ok and "mismatch" in msg


def test_ledger_append_only(env):
    env["mem"].add("用户", "账本测试事实二")
    with pytest.raises(sqlite3.IntegrityError):
        env["store"].conn.execute("DELETE FROM ledger WHERE id=1")


def test_legacy_v01_migration(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    db = home / "meis.db"
    conn = sqlite3.connect(db)
    conn.executescript("""
    CREATE TABLE memories(id INTEGER PRIMARY KEY, scene TEXT, text TEXT, status TEXT,
      supersedes INTEGER, created_at TEXT);
    CREATE TABLE proposals(id INTEGER PRIMARY KEY, kind TEXT, target TEXT, body TEXT,
      reason TEXT, author TEXT, risk TEXT, status TEXT, reviewer TEXT, verdict TEXT,
      verify_note TEXT, approved_by TEXT, created_at TEXT);
    CREATE TABLE usage(skill TEXT, ts TEXT);
    CREATE TABLE ledger(id INTEGER PRIMARY KEY, ts TEXT, action TEXT, ref TEXT, detail TEXT);
    INSERT INTO memories VALUES(1,'用户','旧版记忆：用户养猫','active',NULL,'2026-12-13');
    INSERT INTO ledger VALUES(1,'2026-12-13','memory.add','1','{}');
    """)
    conn.commit()
    conn.close()
    monkeypatch.setenv("MEIS_HOME", str(home))
    monkeypatch.setenv("MEIS_CONFIG", str(home / "config.json"))
    store = Store(db)
    try:
        assert list(home.glob("*.pre-migration-*.bak"))
        mem = Memory(store, "tester")
        assert mem.search("养猫"), "legacy memory must be searchable after migration"
        ok, _ = store.verify_ledger()
        assert ok
        assert store.conn.execute("PRAGMA user_version").fetchone()[0] == 2
    finally:
        store.close()


def test_concurrent_writers(env, tmp_path, monkeypatch):
    db_path = env["home"] / "meis.db"
    errors = []

    def worker(n):
        try:
            store = Store(db_path)
            mem = Memory(store, f"w{n}")
            mem.add("信息", f"并发写入事实编号{n}号", allow_duplicate=True)
            store.close()
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    n = env["store"].conn.execute("SELECT COUNT(*) FROM memories WHERE text LIKE '并发写入%'").fetchone()[0]
    assert n == 20
    ok, _ = env["store"].verify_ledger()
    assert ok


def test_doctor_readonly_no_create(tmp_path, monkeypatch):
    from meis.ops import Ops

    monkeypatch.setenv("MEIS_HOME", str(tmp_path / "nope"))
    monkeypatch.setenv("MEIS_CONFIG", str(tmp_path / "nope" / "config.json"))
    store = Store(tmp_path / "nope" / "meis.db", create=False)
    report = Ops(store).doctor()
    assert not report["ok"]
    assert not (tmp_path / "nope").exists()
