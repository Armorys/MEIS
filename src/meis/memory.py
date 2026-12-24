"""Memory subsystem: scenes, supersede chains, lifecycle, search, export/import."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from .config import load_config
from .db import Store, atomic_write, now_iso, sha256_text
from .errors import ConflictError, NotFoundError, SecretDetected, ValidationError
from .security import scan_secrets
from .text import jaccard, token_string, tokens

MAX_TEXT = 20000
DUP_THRESHOLD = 0.8


def _validate_text(text: str) -> str:
    text = text.strip()
    if not text:
        raise ValidationError("记忆文本不能为空")
    if len(text) > MAX_TEXT:
        raise ValidationError(f"记忆文本超过 {MAX_TEXT} 字符")
    findings = scan_secrets(text)
    if findings:
        rules = ", ".join(sorted({f.rule for f in findings}))
        raise SecretDetected(f"检测到疑似凭据（{rules}），拒绝写入记忆。请改存到凭据管理器。")
    return text


def _validate_scene(scene: str, cfg: dict) -> None:
    if scene not in cfg["scenes"]:
        raise ValidationError(f"未知场景 {scene!r}，可用: {', '.join(cfg['scenes'])}")


def _row_dict(row) -> dict:
    d = dict(row)
    return d


class Memory:
    def __init__(self, store: Store, actor: str = ""):
        self.store = store
        self.actor = actor
        self.cfg = load_config()

    def add(
        self,
        scene: str,
        text: str,
        *,
        source: str = "",
        tags: list[str] | None = None,
        confidence: float = 1.0,
        supersedes: int | None = None,
        expires_at: str | None = None,
        allow_duplicate: bool = False,
    ) -> dict:
        _validate_scene(scene, self.cfg)
        text = _validate_text(text)
        if not 0.0 <= confidence <= 1.0:
            raise ValidationError("confidence 必须在 0-1 之间")
        tags = [t.strip() for t in (tags or []) if t.strip()]
        for tag in tags:
            if len(tag) > 64:
                raise ValidationError(f"标签过长: {tag!r}")
        s = self.store
        with s.write_tx() as c:
            if supersedes is not None:
                old = c.execute("SELECT * FROM memories WHERE id=?", (supersedes,)).fetchone()
                if old is None:
                    raise NotFoundError(f"记忆 #{supersedes} 不存在")
                if old["status"] != "active":
                    raise ConflictError(f"记忆 #{supersedes} 状态为 {old['status']}，不能被取代")
                if old["scene"] != scene:
                    raise ValidationError("取代条目必须与原条目同场景")
            elif not allow_duplicate:
                new_toks = tokens(text)
                for row in c.execute("SELECT id,text FROM memories WHERE scene=? AND status='active'", (scene,)):
                    if jaccard(tokens(row["text"]), new_toks) >= DUP_THRESHOLD:
                        raise ConflictError(
                            f"与现有记忆 #{row['id']} 高度重复；如需更新请用 --supersedes {row['id']}，"
                            "或加 --allow-duplicate"
                        )
            ts = now_iso()
            cur = c.execute(
                "INSERT INTO memories(scene,text,source,confidence,status,supersedes,"
                "content_hash,expires_at,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    scene,
                    text,
                    source,
                    confidence,
                    "active",
                    supersedes,
                    sha256_text(text),
                    expires_at,
                    ts,
                    ts,
                ),
            )
            mid = cur.lastrowid
            for tag in tags:
                c.execute("INSERT OR IGNORE INTO memory_tags(memory_id,tag) VALUES(?,?)", (mid, tag))
            if s.has_fts():
                c.execute("INSERT INTO memories_fts(rowid,tok) VALUES(?,?)", (mid, token_string(text)))
            if supersedes is not None:
                c.execute(
                    "UPDATE memories SET status='superseded',superseded_by=?,updated_at=? WHERE id=?",
                    (mid, ts, supersedes),
                )
            s.log(
                c,
                self.actor,
                "memory.add",
                str(mid),
                {"scene": scene, "supersedes": supersedes, "hash": sha256_text(text)[:12]},
            )
        self._mirror(scene)
        return self.get(mid)

    def _mirror(self, scene: str) -> None:
        """Auto-sync the plain-text scene mirror when configured."""
        mirror = self.cfg.get("mirror_dir")
        if not mirror:
            return
        directory = Path(mirror).expanduser()
        directory.mkdir(parents=True, exist_ok=True)
        rows = self.store.conn.execute(
            "SELECT * FROM memories WHERE scene=? AND status IN ('active','observed')"
            " ORDER BY id DESC", (scene,)).fetchall()
        lines = [f"# {scene}", "", "<!-- 由 MEIS 自动同步的明文镜像，勿手改 -->", ""]
        for r in rows:
            suffix = f"【{scene}·留观 {r['marked_at'][:10]}】" if r["status"] == "observed" else f"【{scene}】"
            lines.append(f"- {r['created_at'][:16].replace('T', ' ')} {suffix}{r['text']}")
        atomic_write(directory / f"{scene}.md", "\n".join(lines) + "\n", mode=0o600)

    def get(self, mid: int) -> dict:
        row = self.store.conn.execute("SELECT * FROM memories WHERE id=?", (mid,)).fetchone()
        if row is None:
            raise NotFoundError(f"记忆 #{mid} 不存在")
        d = _row_dict(row)
        d["tags"] = [
            r[0] for r in self.store.conn.execute("SELECT tag FROM memory_tags WHERE memory_id=? ORDER BY tag", (mid,))
        ]
        return d

    def search(
        self,
        query: str,
        *,
        scene: str | None = None,
        tag: str | None = None,
        limit: int = 5,
        include_inactive: bool = False,
    ) -> list[dict]:
        if not query.strip():
            raise ValidationError("查询不能为空")
        if not 1 <= limit <= 100:
            raise ValidationError("limit 必须在 1-100 之间")
        if scene is not None:
            _validate_scene(scene, self.cfg)
        s = self.store
        qtoks = list(dict.fromkeys(tokens(query)))
        if not qtoks:
            raise ValidationError("查询没有可检索的词")
        status_clause = "" if include_inactive else "AND m.status='active'"
        scene_clause = "AND m.scene=?" if scene else ""
        tag_clause = "AND EXISTS (SELECT 1 FROM memory_tags t WHERE t.memory_id=m.id AND t.tag=?)" if tag else ""
        params: list = []
        if s.has_fts():
            match = " OR ".join(f'"{t}"' for t in qtoks)
            sql = (
                f"SELECT m.*, bm25(memories_fts) AS rank FROM memories_fts "
                f"JOIN memories m ON m.id=memories_fts.rowid "
                f"WHERE memories_fts MATCH ? {status_clause} {scene_clause} {tag_clause} "
                f"ORDER BY rank LIMIT ?"
            )
            params = [match]
        else:
            sql = f"SELECT m.*, 0 AS rank FROM memories m WHERE 1=1 {status_clause} {scene_clause} {tag_clause}"
        if scene:
            params.append(scene)
        if tag:
            params.append(tag)
        if s.has_fts():
            params.append(limit * 4)
        rows = s.conn.execute(sql, params).fetchall()
        results = []
        now = datetime.now(timezone.utc)
        for row in rows:
            d = _row_dict(row)
            overlap = jaccard(tokens(d["text"]), qtoks)
            if not s.has_fts() and overlap == 0:
                continue
            # Multi-signal score: keyword overlap + confidence + recency.
            try:
                created = datetime.fromisoformat(d["created_at"])
                if created.tzinfo is None:
                    created = created.replace(tzinfo=timezone.utc)
                age_days = max(0.0, (now - created).total_seconds() / 86400)
            except ValueError:
                age_days = 365.0
            recency = 1.0 / (1.0 + age_days / 180.0)
            d["score"] = round(overlap * 0.6 + d["confidence"] * 0.2 + recency * 0.2, 4)
            d["tags"] = [
                r[0] for r in s.conn.execute("SELECT tag FROM memory_tags WHERE memory_id=? ORDER BY tag", (d["id"],))
            ]
            results.append(d)
        results.sort(key=lambda d: d["score"], reverse=True)
        return results[:limit]

    def history(self, mid: int) -> list[dict]:
        chain = []
        seen: set[int] = set()
        cur: int | None = mid
        while cur is not None and cur not in seen:
            seen.add(cur)
            d = self.get(cur)
            chain.append(d)
            cur = d["supersedes"]
        # Also walk forward to the current head.
        head = self.get(mid)
        seen_fwd: set[int] = set()
        while head["superseded_by"] and head["superseded_by"] not in seen_fwd:
            seen_fwd.add(head["superseded_by"])
            head = self.get(head["superseded_by"])
            if head["id"] not in {c["id"] for c in chain}:
                chain.insert(0, head)
        return chain

    def undo(self, mid: int) -> dict:
        s = self.store
        with s.write_tx() as c:
            row = c.execute("SELECT * FROM memories WHERE id=?", (mid,)).fetchone()
            if row is None:
                raise NotFoundError(f"记忆 #{mid} 不存在")
            if row["status"] != "active":
                raise ConflictError(f"记忆 #{mid} 状态为 {row['status']}，不能撤销")
            ts = now_iso()
            c.execute("UPDATE memories SET status='archived',updated_at=? WHERE id=?", (ts, mid))
            restored = None
            if row["supersedes"]:
                old = c.execute("SELECT status FROM memories WHERE id=?", (row["supersedes"],)).fetchone()
                if old and old["status"] == "superseded":
                    c.execute(
                        "UPDATE memories SET status='active',superseded_by=NULL,updated_at=? WHERE id=?",
                        (ts, row["supersedes"]),
                    )
                    restored = row["supersedes"]
            s.log(c, self.actor, "memory.undo", str(mid), {"restored": restored})
        return {"id": mid, "status": "archived", "restored": restored}

    def trash(self, mid: int) -> dict:
        s = self.store
        with s.write_tx() as c:
            row = c.execute("SELECT status FROM memories WHERE id=?", (mid,)).fetchone()
            if row is None:
                raise NotFoundError(f"记忆 #{mid} 不存在")
            if row["status"] == "trashed":
                raise ConflictError(f"记忆 #{mid} 已在垃圾桶")
            ts = now_iso()
            c.execute(
                "UPDATE memories SET status='trashed',trashed_at=?,updated_at=? WHERE id=?",
                (ts, ts, mid),
            )
            s.log(c, self.actor, "memory.trash", str(mid), {})
        return {"id": mid, "status": "trashed"}

    def restore(self, mid: int) -> dict:
        s = self.store
        with s.write_tx() as c:
            row = c.execute(
                "SELECT status,superseded_by FROM memories WHERE id=?", (mid,)
            ).fetchone()
            if row is None:
                raise NotFoundError(f"记忆 #{mid} 不存在")
            if row["status"] != "trashed":
                raise ConflictError(f"记忆 #{mid} 不在垃圾桶")
            # A memory that was superseded before it was trashed goes back to
            # superseded, not active: restoring it as active would leave two
            # active heads in the same chain and search would return both.
            status = "superseded" if row["superseded_by"] else "active"
            c.execute(
                "UPDATE memories SET status=?,trashed_at=NULL,updated_at=? WHERE id=?",
                (status, now_iso(), mid),
            )
            s.log(c, self.actor, "memory.restore", str(mid), {"status": status})
        return {"id": mid, "status": status}

    def purge(self, mid: int, *, confirm: str) -> dict:
        """True erasure. Requires confirm == f'PURGE-{mid}'. Ledger keeps only the hash."""
        if confirm != f"PURGE-{mid}":
            raise ValidationError(f"彻底删除需加 --confirm PURGE-{mid}")
        s = self.store
        with s.write_tx() as c:
            row = c.execute("SELECT content_hash FROM memories WHERE id=?", (mid,)).fetchone()
            if row is None:
                raise NotFoundError(f"记忆 #{mid} 不存在")
            digest = row["content_hash"]
            c.execute("UPDATE memories SET supersedes=NULL WHERE supersedes=?", (mid,))
            c.execute("UPDATE memories SET superseded_by=NULL WHERE superseded_by=?", (mid,))
            c.execute("DELETE FROM memory_tags WHERE memory_id=?", (mid,))
            if s.has_fts():
                c.execute("DELETE FROM memories_fts WHERE rowid=?", (mid,))
            c.execute("DELETE FROM memories WHERE id=?", (mid,))
            s.log(c, self.actor, "memory.purge", str(mid), {"hash": digest[:12]})
        return {"id": mid, "purged": True}

    def expired_candidates(self) -> list[dict]:
        now = now_iso()
        rows = self.store.conn.execute(
            "SELECT * FROM memories WHERE status='active' AND expires_at IS NOT NULL AND expires_at<?",
            (now,),
        ).fetchall()
        return [_row_dict(r) for r in rows]

    def trash_due(self) -> list[dict]:
        retention = int(self.cfg.get("trash_retention_days", 30))
        cutoff = (datetime.now(timezone.utc) - timedelta(days=retention)).isoformat(timespec="seconds")
        rows = self.store.conn.execute(
            "SELECT * FROM memories WHERE status='trashed' AND trashed_at<?", (cutoff,)
        ).fetchall()
        return [_row_dict(r) for r in rows]

    def rebuild_fts(self) -> dict:
        s = self.store
        if not s.has_fts():
            if not s._ensure_fts():
                raise ConflictError("当前 SQLite 不支持 FTS5")
        with s.write_tx() as c:
            c.execute("DELETE FROM memories_fts")
            n = 0
            for row in c.execute("SELECT id,text FROM memories"):
                c.execute(
                    "INSERT INTO memories_fts(rowid,tok) VALUES(?,?)",
                    (row["id"], token_string(row["text"])),
                )
                n += 1
            s.log(c, self.actor, "memory.rebuild_fts", "", {"rows": n})
        return {"indexed": n}

    def export(self, directory: Path, *, force: bool = False) -> dict:
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        written, skipped = [], []
        for scene in self.cfg["scenes"]:
            rows = self.store.conn.execute(
                "SELECT * FROM memories WHERE scene=? AND status='active' ORDER BY id", (scene,)
            ).fetchall()
            lines = [f"# {scene}", "", "<!-- 由 MEIS 导出，勿手改；手写内容请另存文件 -->", ""]
            for r in rows:
                lines.append(f"- #{r['id']} {r['text']}  ({r['created_at'][:10]})")
            content = "\n".join(lines) + "\n"
            target = directory / f"{scene}.md"
            if target.exists():
                existing = target.read_text(encoding="utf-8", errors="replace")
                if "由 MEIS 导出" not in existing and not force:
                    skipped.append(str(target))
                    continue
                if existing != content:
                    backup = target.with_suffix(f".md.bak-{datetime.now().strftime('%Y%m%d%H%M%S')}")
                    atomic_write(backup, existing, mode=0o600)
            atomic_write(target, content, mode=0o600)
            written.append(str(target))
        with self.store.write_tx() as c:
            self.store.log(
                c,
                self.actor,
                "memory.export",
                str(directory),
                {"written": len(written), "skipped": len(skipped)},
            )
        return {"written": written, "skipped": skipped}


    # -- invalidation lifecycle (observation -> trash -> confirmed purge) --
    def mark_observed(self, mid: int, *, reason: str, evidence: str) -> dict:
        """Hard-evidence invalidation: mark and observe, do not delete yet."""
        if not reason.strip() or not evidence.strip():
            raise ValidationError("标记留观必须写明原因和证据（有据才判）")
        s = self.store
        with s.write_tx() as c:
            row = c.execute("SELECT scene,status FROM memories WHERE id=?", (mid,)).fetchone()
            if row is None:
                raise NotFoundError(f"记忆 #{mid} 不存在")
            if row["status"] != "active":
                raise ConflictError(f"记忆 #{mid} 状态 {row['status']}，只有 active 可标记留观")
            ts = now_iso()
            c.execute(
                "UPDATE memories SET status='observed',marked_at=?,mark_reason=?,"
                "evidence=?,updated_at=? WHERE id=?", (ts, reason, evidence, ts, mid))
            s.log(c, self.actor, "memory.observe", str(mid), {"reason": reason})
            scene = row["scene"]
        self._mirror(scene)
        return self.get(mid)

    def unmark(self, mid: int, *, note: str = "") -> dict:
        """Observation overturned by new evidence: restore to active."""
        s = self.store
        with s.write_tx() as c:
            row = c.execute("SELECT scene,status FROM memories WHERE id=?", (mid,)).fetchone()
            if row is None:
                raise NotFoundError(f"记忆 #{mid} 不存在")
            if row["status"] != "observed":
                raise ConflictError(f"记忆 #{mid} 不在留观状态")
            c.execute(
                "UPDATE memories SET status='active',marked_at=NULL,mark_reason='',"
                "evidence=?,updated_at=? WHERE id=?", (note, now_iso(), mid))
            s.log(c, self.actor, "memory.unobserve", str(mid), {"note": note})
            scene = row["scene"]
        self._mirror(scene)
        return self.get(mid)

    def pending_review_add(self, mid: int, doubt: str, missing: str = "") -> dict:
        """Soft signal only: queue for user confirmation, do not touch the memory."""
        if not doubt.strip():
            raise ValidationError("待核条目必须写明疑点")
        s = self.store
        with s.write_tx() as c:
            if not c.execute("SELECT 1 FROM memories WHERE id=?", (mid,)).fetchone():
                raise NotFoundError(f"记忆 #{mid} 不存在")
            cur = c.execute(
                "INSERT INTO pending_reviews(memory_id,doubt,missing_evidence,created_at)"
                " VALUES(?,?,?,?)", (mid, doubt, missing, now_iso()))
            s.log(c, self.actor, "memory.pending_review", str(mid), {"doubt": doubt})
            rid = cur.lastrowid
        return dict(s.conn.execute(
            "SELECT * FROM pending_reviews WHERE id=?", (rid,)).fetchone())

    def pending_review_list(self) -> list[dict]:
        rows = self.store.conn.execute(
            "SELECT p.*, m.scene, m.text FROM pending_reviews p"
            " JOIN memories m ON m.id=p.memory_id WHERE p.status='open' ORDER BY p.id")
        return [dict(r) for r in rows]

    def pending_review_resolve(self, rid: int, verdict: str) -> dict:
        """User confirmation is hard evidence: stale -> observe, invalid -> trash,
        valid -> keep and never re-report the same soft signal."""
        if verdict not in ("stale", "valid", "invalid"):
            raise ValidationError("verdict 必须是 stale/valid/invalid")
        s = self.store
        row = s.conn.execute("SELECT * FROM pending_reviews WHERE id=?", (rid,)).fetchone()
        if row is None:
            raise NotFoundError(f"待核条目 #{rid} 不存在")
        if row["status"] != "open":
            raise ConflictError(f"待核条目 #{rid} 已处理")
        mid = row["memory_id"]
        if verdict == "stale":
            self.mark_observed(mid, reason=f"待核确认失效: {row['doubt']}",
                               evidence="用户确认")
        elif verdict == "invalid":
            self.trash(mid)
        status = {"stale": "confirmed_stale", "valid": "confirmed_valid",
                  "invalid": "confirmed_invalid"}[verdict]
        with s.write_tx() as c:
            c.execute("UPDATE pending_reviews SET status=?,resolved_at=? WHERE id=?",
                      (status, now_iso(), rid))
            s.log(c, self.actor, "memory.pending_resolve", str(mid), {"verdict": verdict})
        return {"id": rid, "memory_id": mid, "verdict": verdict}

    def lifecycle_report(self) -> dict:
        """Deletion list for periodic curation: observation due, trash due,
        expired, and open pending reviews — each with days and reason."""
        now = datetime.now(timezone.utc)
        obs_days = int(self.cfg.get("observation_days", 7))
        retention = int(self.cfg.get("trash_retention_days", 30))

        def days_since(ts: str | None) -> int:
            if not ts:
                return 0
            try:
                dt = datetime.fromisoformat(ts)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return max(0, (now - dt).days)
            except ValueError:
                return 0

        observed = []
        for r in self.store.conn.execute(
                "SELECT * FROM memories WHERE status='observed' ORDER BY marked_at"):
            d = dict(r)
            d["observed_days"] = days_since(d["marked_at"])
            d["due_for_trash"] = d["observed_days"] >= obs_days
            observed.append(d)
        trash = []
        for r in self.store.conn.execute(
                "SELECT * FROM memories WHERE status='trashed' ORDER BY trashed_at"):
            d = dict(r)
            d["trashed_days"] = days_since(d["trashed_at"])
            d["due_for_purge"] = d["trashed_days"] >= retention
            trash.append(d)
        return {
            "observed": observed,
            "trash": trash,
            "deletion_list": [d for d in trash if d["due_for_purge"]],
            "expired": self.expired_candidates(),
            "pending_reviews": self.pending_review_list(),
            "observation_days": obs_days,
            "trash_retention_days": retention,
            "note": "删除前必须把清单给用户看并确认；没回复的留到下次再报",
        }

    def audit(self) -> dict:
        """Reconciliation: totals per scene/status, FTS sync, orphan checks."""
        s = self.store
        by_scene = {}
        for r in s.conn.execute(
                "SELECT scene,status,COUNT(*) n FROM memories GROUP BY scene,status"):
            by_scene.setdefault(r["scene"], {})[r["status"]] = r["n"]
        total = s.conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
        fts = s.conn.execute("SELECT COUNT(*) FROM memories_fts").fetchone()[0] \
            if s.has_fts() else None
        unknown_scenes = [sc for sc in by_scene if sc not in self.cfg["scenes"]]
        return {"total": total, "by_scene": by_scene, "fts_rows": fts,
                "fts_in_sync": fts == total if fts is not None else False,
                "unknown_scenes": unknown_scenes,
                "pending_reviews_open": len(self.pending_review_list())}

    def import_list(self, items: list[dict], *, dry_run: bool = True) -> dict:
        """First-curation import of foreign formats: intermediate list of
        {time, text, scene?}. Missing time is marked 日期不详, never invented."""
        added, rejected = 0, []
        for item in items:
            text = str(item.get("text", "")).strip()
            scene = str(item.get("scene", "收藏"))
            when = str(item.get("time", "")).strip()
            try:
                _validate_scene(scene, self.cfg)
                _validate_text(text)
            except (ValidationError, SecretDetected) as exc:
                rejected.append(str(exc))
                continue
            source = f"首次整理导入:{when}" if when else "首次整理导入:日期不详"
            if not dry_run:
                self.add(scene, text, source=source, allow_duplicate=True)
            added += 1
        return {"added": added, "rejected": rejected, "dry_run": dry_run,
                "total_in": len(items),
                "reconciled": added + len(rejected) == len(items)}

    def budget(self) -> dict:
        """Injected-summary budget check; the full store is never truncated."""
        limit = int(self.cfg.get("summary_budget_chars", 2200))
        rows = self.store.conn.execute(
            "SELECT scene, SUM(LENGTH(text)) chars, COUNT(*) n FROM memories"
            " WHERE status='active' GROUP BY scene").fetchall()
        total = sum(r["chars"] or 0 for r in rows)
        return {"budget_chars": limit, "active_chars": total,
                "over_by": max(0, total - limit),
                "by_scene": {r["scene"]: {"chars": r["chars"] or 0, "count": r["n"]}
                             for r in rows},
                "note": "预算只约束注入摘要，全量记忆不截断；超了先整理归档"}

    def export_json(self) -> list[dict]:
        rows = self.store.conn.execute("SELECT * FROM memories ORDER BY id").fetchall()
        out = []
        for r in rows:
            d = _row_dict(r)
            d["tags"] = [
                x[0] for x in self.store.conn.execute("SELECT tag FROM memory_tags WHERE memory_id=?", (r["id"],))
            ]
            out.append(d)
        return out

    def import_json(self, data: list[dict], *, dry_run: bool = True) -> dict:
        added, skipped, rejected = 0, 0, []
        for item in data:
            try:
                scene = str(item["scene"])
                text = _validate_text(str(item["text"]))
                _validate_scene(scene, self.cfg)
            except (KeyError, ValidationError, SecretDetected) as exc:
                rejected.append(str(exc))
                continue
            exists = self.store.conn.execute(
                "SELECT 1 FROM memories WHERE content_hash=? AND status='active'",
                (sha256_text(text),),
            ).fetchone()
            if exists:
                skipped += 1
                continue
            if not dry_run:
                self.add(
                    scene,
                    text,
                    source=str(item.get("source", "import")),
                    tags=item.get("tags") or [],
                    allow_duplicate=True,
                )
            added += 1
        return {
            "added": added,
            "skipped_duplicate": skipped,
            "rejected": rejected,
            "dry_run": dry_run,
        }
