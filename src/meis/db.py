"""SQLite store: schema, migrations, hash-chained ledger, transactions.

Design notes:
- WAL + busy_timeout + foreign_keys on every connection.
- Writes use BEGIN IMMEDIATE so lock contention fails fast and predictably.
- Ledger entries are hash-chained and written in the same transaction as the
  mutation they describe. Tampering is detectable, not impossible.
- Schema is versioned via PRAGMA user_version; legacy v0.1 databases are
  migrated in place after a backup copy is taken.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = 2
GENESIS = "0" * 64

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS memories(
  id INTEGER PRIMARY KEY,
  scene TEXT NOT NULL,
  text TEXT NOT NULL,
  source TEXT NOT NULL DEFAULT '',
  confidence REAL NOT NULL DEFAULT 1.0,
  status TEXT NOT NULL DEFAULT 'active'
    CHECK(status IN ('active','superseded','archived','trashed','observed')),
  supersedes INTEGER REFERENCES memories(id),
  superseded_by INTEGER REFERENCES memories(id),
  content_hash TEXT NOT NULL DEFAULT '',
  expires_at TEXT,
  trashed_at TEXT,
  marked_at TEXT,
  mark_reason TEXT NOT NULL DEFAULT '',
  evidence TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_memories_scene_status ON memories(scene, status);
CREATE TABLE IF NOT EXISTS memory_tags(
  memory_id INTEGER NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
  tag TEXT NOT NULL,
  PRIMARY KEY(memory_id, tag)
);
CREATE TABLE IF NOT EXISTS proposals(
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL CHECK(kind IN ('create','patch')),
  target TEXT NOT NULL,
  title TEXT NOT NULL DEFAULT '',
  body TEXT NOT NULL,
  body_hash TEXT NOT NULL,
  base_hash TEXT NOT NULL DEFAULT '',
  reason TEXT NOT NULL DEFAULT '',
  author TEXT NOT NULL,
  risk TEXT NOT NULL DEFAULT 'high' CHECK(risk IN ('medium','high')),
  signals TEXT NOT NULL DEFAULT '[]',
  status TEXT NOT NULL DEFAULT 'staged' CHECK(status IN
    ('staged','candidate','verified','approved','installed','rolled_back',
     'rejected','blocked','withdrawn','expired','superseded')),
  reviewer TEXT NOT NULL DEFAULT '',
  verdict TEXT NOT NULL DEFAULT '',
  verify_note TEXT NOT NULL DEFAULT '',
  verify_confidence INTEGER NOT NULL DEFAULT -1,
  approved_by TEXT NOT NULL DEFAULT '',
  approval_receipt TEXT NOT NULL DEFAULT '',
  approved_hash TEXT NOT NULL DEFAULT '',
  installed_hash TEXT NOT NULL DEFAULT '',
  backup_body TEXT,
  supersedes_proposal INTEGER REFERENCES proposals(id),
  expires_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_proposals_target_status ON proposals(target, status);
CREATE TABLE IF NOT EXISTS ledger(
  id INTEGER PRIMARY KEY,
  ts TEXT NOT NULL,
  actor TEXT NOT NULL DEFAULT '',
  action TEXT NOT NULL,
  ref TEXT NOT NULL DEFAULT '',
  detail TEXT NOT NULL DEFAULT '{}',
  prev_hash TEXT NOT NULL DEFAULT '',
  entry_hash TEXT NOT NULL DEFAULT ''
);
CREATE TRIGGER IF NOT EXISTS ledger_no_update BEFORE UPDATE ON ledger
BEGIN SELECT RAISE(ABORT, 'ledger is append-only'); END;
CREATE TRIGGER IF NOT EXISTS ledger_no_delete BEFORE DELETE ON ledger
BEGIN SELECT RAISE(ABORT, 'ledger is append-only'); END;
CREATE TABLE IF NOT EXISTS usage(
  id INTEGER PRIMARY KEY, skill TEXT NOT NULL, ts TEXT NOT NULL, outcome TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_usage_skill ON usage(skill, ts);
CREATE TABLE IF NOT EXISTS methods(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, summary TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'candidate'
    CHECK(status IN ('candidate','approved','promoted','retired')),
  uses INTEGER NOT NULL DEFAULT 0, improvements INTEGER NOT NULL DEFAULT 0,
  failures INTEGER NOT NULL DEFAULT 0, source TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS playbooks(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, trigger_text TEXT NOT NULL,
  steps TEXT NOT NULL, verify_text TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'active'
    CHECK(status IN ('active','quarantined','retired')),
  passes INTEGER NOT NULL DEFAULT 0, fails INTEGER NOT NULL DEFAULT 0,
  consecutive_fails INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS incidents(
  id INTEGER PRIMARY KEY, summary TEXT NOT NULL, cause TEXT NOT NULL DEFAULT '',
  playbook_id INTEGER REFERENCES playbooks(id),
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS improvements(
  id INTEGER PRIMARY KEY, title TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','done','dropped')),
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS regression_checks(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, command TEXT NOT NULL DEFAULT '',
  last_result TEXT NOT NULL DEFAULT '', last_run_at TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS assets(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, kind TEXT NOT NULL DEFAULT '',
  location TEXT NOT NULL DEFAULT '', owner TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS adoptions(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, phase TEXT NOT NULL DEFAULT '',
  judge_at TEXT, verdict TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS managed_skills(
  name TEXT PRIMARY KEY, origin TEXT NOT NULL DEFAULT '',
  installed_hash TEXT NOT NULL DEFAULT '', pinned INTEGER NOT NULL DEFAULT 0,
  registered_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pending_reviews(
  id INTEGER PRIMARY KEY,
  memory_id INTEGER NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
  doubt TEXT NOT NULL,
  missing_evidence TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','confirmed_stale','confirmed_valid','confirmed_invalid')),
  created_at TEXT NOT NULL,
  resolved_at TEXT
);
CREATE TABLE IF NOT EXISTS pending_decisions(
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '',
  recommendation TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','approved','rejected')),
  created_at TEXT NOT NULL,
  resolved_at TEXT
);
CREATE TABLE IF NOT EXISTS discoveries(
  id INTEGER PRIMARY KEY, source TEXT NOT NULL, ref TEXT NOT NULL DEFAULT '',
  manifest_hash TEXT NOT NULL DEFAULT '', verdict TEXT NOT NULL DEFAULT '',
  detail TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL
);
"""

# Columns added to legacy (v0.1) tables during migration.
_LEGACY_COLUMNS: dict[str, dict[str, str]] = {
    "memories": {
        "source": "TEXT NOT NULL DEFAULT ''",
        "confidence": "REAL NOT NULL DEFAULT 1.0",
        "superseded_by": "INTEGER",
        "content_hash": "TEXT NOT NULL DEFAULT ''",
        "expires_at": "TEXT",
        "trashed_at": "TEXT",
        "updated_at": "TEXT NOT NULL DEFAULT ''",
    },
    "proposals": {
        "title": "TEXT NOT NULL DEFAULT ''",
        "body_hash": "TEXT NOT NULL DEFAULT ''",
        "base_hash": "TEXT NOT NULL DEFAULT ''",
        "signals": "TEXT NOT NULL DEFAULT '[]'",
        "approval_receipt": "TEXT NOT NULL DEFAULT ''",
        "approved_hash": "TEXT NOT NULL DEFAULT ''",
        "installed_hash": "TEXT NOT NULL DEFAULT ''",
        "backup_body": "TEXT",
        "supersedes_proposal": "INTEGER",
        "expires_at": "TEXT",
        "verify_confidence": "INTEGER NOT NULL DEFAULT -1",
        "updated_at": "TEXT NOT NULL DEFAULT ''",
    },
    "ledger": {
        "actor": "TEXT NOT NULL DEFAULT ''",
        "prev_hash": "TEXT NOT NULL DEFAULT ''",
        "entry_hash": "TEXT NOT NULL DEFAULT ''",
    },
    "usage": {"id": "INTEGER", "outcome": "TEXT NOT NULL DEFAULT ''"},
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def default_home() -> Path:
    return Path(os.environ.get("MEIS_HOME", Path.home() / ".meis")).expanduser()


def default_db_path() -> Path:
    env = os.environ.get("MEIS_DB")
    return Path(env).expanduser() if env else default_home() / "meis.db"


def default_skills_dir() -> Path:
    env = os.environ.get("MEIS_SKILLS")
    return Path(env).expanduser() if env else Path.home() / "workspace" / "custom-skills"


def _chmod_private(path: Path, mode: int) -> None:
    try:
        os.chmod(path, mode)
    except OSError:
        pass  # non-POSIX filesystems; documented limitation


class Store:
    def __init__(self, db_path: Path | None = None, *, create: bool = True):
        self.db_path = Path(db_path) if db_path else default_db_path()
        self.exists = self.db_path.exists()
        if not self.exists and not create:
            self.conn = None  # type: ignore[assignment]
            return
        if create:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            _chmod_private(self.db_path.parent, 0o700)
        self.conn = sqlite3.connect(str(self.db_path), timeout=5.0, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA busy_timeout=5000")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("PRAGMA synchronous=FULL")
        if create:
            self._init_schema()
            _chmod_private(self.db_path, 0o600)

    # -- schema -----------------------------------------------------------
    def _table_exists(self, name: str) -> bool:
        row = self.conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()
        return row is not None

    def _columns(self, table: str) -> set[str]:
        return {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}

    def _init_schema(self) -> None:
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        legacy = version == 0 and self._table_exists("memories")
        if legacy:
            backup = self.db_path.with_suffix(f".pre-migration-{datetime.now().strftime('%Y%m%d%H%M%S')}.bak")
            shutil.copy2(self.db_path, backup)
            _chmod_private(backup, 0o600)
        if version == 1 and self._table_exists("memories"):
            self._rebuild_memories_v2()
        # DDL: executescript commits implicitly, so keep it outside write_tx.
        for table, cols in _LEGACY_COLUMNS.items():
            if self._table_exists(table):
                existing = self._columns(table)
                for col, decl in cols.items():
                    if col not in existing:
                        self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
        self.conn.executescript(_SCHEMA)
        if self._ensure_fts():
            self._fts_reconcile()
        with self.write_tx():
            if legacy:
                self._backfill_legacy()
            self.conn.execute("INSERT OR IGNORE INTO meta(key,value) VALUES('created_at',?)", (now_iso(),))
        self.conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

    def _rebuild_memories_v2(self) -> None:
        """v1->v2: widen status CHECK to include 'observed' via table rebuild."""
        backup = self.db_path.with_suffix(
            f".pre-v2-{datetime.now().strftime('%Y%m%d%H%M%S')}.bak")
        shutil.copy2(self.db_path, backup)
        _chmod_private(backup, 0o600)
        cols = [r[1] for r in self.conn.execute("PRAGMA table_info(memories)")]
        self.conn.execute("PRAGMA foreign_keys=OFF")
        try:
            self.conn.execute("ALTER TABLE memories RENAME TO memories_v1")
            self.conn.execute("""
            CREATE TABLE memories(
              id INTEGER PRIMARY KEY, scene TEXT NOT NULL, text TEXT NOT NULL,
              source TEXT NOT NULL DEFAULT '', confidence REAL NOT NULL DEFAULT 1.0,
              status TEXT NOT NULL DEFAULT 'active'
                CHECK(status IN ('active','superseded','archived','trashed','observed')),
              supersedes INTEGER REFERENCES memories(id),
              superseded_by INTEGER REFERENCES memories(id),
              content_hash TEXT NOT NULL DEFAULT '', expires_at TEXT, trashed_at TEXT,
              marked_at TEXT, mark_reason TEXT NOT NULL DEFAULT '',
              evidence TEXT NOT NULL DEFAULT '',
              created_at TEXT NOT NULL, updated_at TEXT NOT NULL DEFAULT ''
            )""")
            common = [c for c in cols if c in {
                "id","scene","text","source","confidence","status","supersedes",
                "superseded_by","content_hash","expires_at","trashed_at",
                "created_at","updated_at"}]
            collist = ", ".join(common)
            self.conn.execute(
                f"INSERT INTO memories({collist}) SELECT {collist} FROM memories_v1")
            self.conn.execute("DROP TABLE memories_v1")
        finally:
            self.conn.execute("PRAGMA foreign_keys=ON")

    def _ensure_fts(self) -> bool:
        try:
            self.conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(tok)")
            return True
        except sqlite3.OperationalError:
            return False

    def _fts_reconcile(self) -> None:
        """Backfill FTS when row counts diverge (migration, legacy import)."""
        try:
            mem_n = self.conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
            fts_n = self.conn.execute("SELECT COUNT(*) FROM memories_fts").fetchone()[0]
        except sqlite3.OperationalError:
            return
        if mem_n == fts_n:
            return
        from .text import token_string as tokenize
        rows = self.conn.execute("SELECT id, scene, text FROM memories").fetchall()
        self.conn.execute("DELETE FROM memories_fts")
        self.conn.executemany(
            "INSERT INTO memories_fts(rowid, tok) VALUES(?,?)",
            [(r[0], tokenize(f"{r[1]} {r[2]}")) for r in rows],
        )
        self.conn.commit()

    def has_fts(self) -> bool:
        return self._table_exists("memories_fts")

    def _backfill_legacy(self) -> None:
        from .text import token_string

        for row in self.conn.execute("SELECT id,text,created_at FROM memories WHERE content_hash=''").fetchall():
            self.conn.execute(
                "UPDATE memories SET content_hash=?, updated_at=COALESCE(NULLIF(updated_at,''),?) WHERE id=?",
                (sha256_text(row["text"]), row["created_at"], row["id"]),
            )
        for row in self.conn.execute("SELECT id,body,created_at FROM proposals WHERE body_hash=''").fetchall():
            self.conn.execute(
                "UPDATE proposals SET body_hash=?, updated_at=COALESCE(NULLIF(updated_at,''),?) WHERE id=?",
                (sha256_text(row["body"]), row["created_at"], row["id"]),
            )
        # Rebuild FTS from scratch so legacy rows are searchable.
        if self.has_fts():
            self.conn.execute("DELETE FROM memories_fts")
            for row in self.conn.execute("SELECT id,text FROM memories").fetchall():
                self.conn.execute(
                    "INSERT INTO memories_fts(rowid,tok) VALUES(?,?)",
                    (row["id"], token_string(row["text"])),
                )
        # Chain legacy ledger entries.
        prev = GENESIS
        self.conn.execute("DROP TRIGGER IF EXISTS ledger_no_update")
        for row in self.conn.execute("SELECT id,ts,action,ref,detail FROM ledger ORDER BY id").fetchall():
            entry = self._entry_hash(prev, row["ts"], "", row["action"], row["ref"], row["detail"])
            self.conn.execute("UPDATE ledger SET prev_hash=?,entry_hash=? WHERE id=?", (prev, entry, row["id"]))
            prev = entry
        self.conn.execute(
            "CREATE TRIGGER IF NOT EXISTS ledger_no_update BEFORE UPDATE ON ledger "
            "BEGIN SELECT RAISE(ABORT, 'ledger is append-only'); END"
        )

    # -- transactions -----------------------------------------------------
    @contextmanager
    def write_tx(self) -> Iterator[sqlite3.Connection]:
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield self.conn
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        else:
            self.conn.execute("COMMIT")

    # -- ledger -----------------------------------------------------------
    @staticmethod
    def _entry_hash(prev: str, ts: str, actor: str, action: str, ref: str, detail: str) -> str:
        payload = json.dumps([prev, ts, actor, action, ref, detail], ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def log(
        self,
        conn: sqlite3.Connection,
        actor: str,
        action: str,
        ref: str = "",
        detail: dict | None = None,
    ) -> str:
        row = conn.execute("SELECT entry_hash FROM ledger ORDER BY id DESC LIMIT 1").fetchone()
        prev = row[0] if row and row[0] else GENESIS
        ts = now_iso()
        detail_s = json.dumps(detail or {}, ensure_ascii=False, sort_keys=True)
        entry = self._entry_hash(prev, ts, actor, action, ref, detail_s)
        conn.execute(
            "INSERT INTO ledger(ts,actor,action,ref,detail,prev_hash,entry_hash) VALUES(?,?,?,?,?,?,?)",
            (ts, actor, action, ref, detail_s, prev, entry),
        )
        return entry

    def verify_ledger(self) -> tuple[bool, str]:
        prev = GENESIS
        for row in self.conn.execute(
            "SELECT id,ts,actor,action,ref,detail,prev_hash,entry_hash FROM ledger ORDER BY id"
        ):
            if row["prev_hash"] != prev:
                return False, f"ledger #{row['id']} prev_hash mismatch"
            expect = self._entry_hash(prev, row["ts"], row["actor"], row["action"], row["ref"], row["detail"])
            if expect != row["entry_hash"]:
                return False, f"ledger #{row['id']} hash mismatch (tampered or corrupted)"
            prev = row["entry_hash"]
        return True, "ok"

    def close(self) -> None:
        if getattr(self, "conn", None) is not None:
            self.conn.close()
            self.conn = None  # type: ignore[assignment]


def atomic_write(path: Path, text: str, mode: int = 0o644) -> None:
    """Write via temp file + fsync + rename; never leaves a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}-{int(time.time() * 1000)}")
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()
