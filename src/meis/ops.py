"""Operations subsystems: active learning, playbooks, review ledgers,
skill curation, discovery audit, doctor, stats."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import time
from datetime import datetime
from pathlib import Path

from .config import load_config, save_config
from .db import Store, default_skills_dir, now_iso, sha256_text
from .errors import ConflictError, ExternalError, NotFoundError, SecretDetected, ValidationError
from .security import capability_signals, scan_secrets
from .text import jaccard, lint_skill, parse_frontmatter, tokens

PROMOTE_USES = 5
PROMOTE_IMPROVEMENTS = 2
QUARANTINE_FAILS = 2


def _check_secret(text: str, what: str) -> None:
    findings = scan_secrets(text)
    if findings:
        rules = ", ".join(sorted({f.rule for f in findings}))
        raise SecretDetected(f"{what}含疑似凭据（{rules}），拒绝写入")


class Ops:
    def __init__(self, store: Store, actor: str = "", skills_dir: Path | None = None):
        self.store = store
        self.actor = actor
        self.skills_dir = Path(skills_dir) if skills_dir else default_skills_dir()
        self.cfg = load_config()

    # -- active learning: methods ----------------------------------------
    def method_add(self, name: str, summary: str, *, source: str = "") -> dict:
        if not name.strip() or not summary.strip():
            raise ValidationError("name 与 summary 不能为空")
        _check_secret(summary, "方法")
        s = self.store
        with s.write_tx() as c:
            if c.execute("SELECT 1 FROM methods WHERE name=?", (name,)).fetchone():
                raise ConflictError(f"方法 {name!r} 已存在")
            ts = now_iso()
            cur = c.execute(
                "INSERT INTO methods(name,summary,source,created_at,updated_at) VALUES(?,?,?,?,?)",
                (name, summary, source, ts, ts),
            )
            s.log(c, self.actor, "method.add", name, {})
            mid = cur.lastrowid
        return dict(s.conn.execute("SELECT * FROM methods WHERE id=?", (mid,)).fetchone())

    def method_record(self, name: str, outcome: str) -> dict:
        if outcome not in ("use", "improvement", "failure"):
            raise ValidationError("outcome 必须是 use/improvement/failure")
        col = {"use": "uses", "improvement": "improvements", "failure": "failures"}[outcome]
        s = self.store
        with s.write_tx() as c:
            extra = ", uses=uses+1" if outcome != "use" else ""
            cur = c.execute(
                f"UPDATE methods SET {col}={col}+1{extra}, updated_at=? WHERE name=?",
                (now_iso(), name),
            )
            if cur.rowcount == 0:
                raise NotFoundError(f"方法 {name!r} 不存在")
            s.log(c, self.actor, f"method.{outcome}", name, {})
        return dict(s.conn.execute("SELECT * FROM methods WHERE name=?", (name,)).fetchone())

    def method_list(self) -> list[dict]:
        rows = self.store.conn.execute("SELECT * FROM methods ORDER BY id").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["promotable"] = (
                d["status"] == "approved" and d["uses"] >= PROMOTE_USES and d["improvements"] >= PROMOTE_IMPROVEMENTS
            )
            out.append(d)
        return out

    def method_approve(self, name: str, *, approver: str) -> dict:
        if not approver.strip():
            raise ValidationError("approver 不能为空")
        s = self.store
        with s.write_tx() as c:
            cur = c.execute(
                "UPDATE methods SET status='approved',updated_at=? WHERE name=? AND status='candidate'",
                (now_iso(), name),
            )
            if cur.rowcount == 0:
                raise ConflictError(f"方法 {name!r} 不存在或不在 candidate 状态")
            s.log(c, approver, "method.approve", name, {})
        return dict(s.conn.execute("SELECT * FROM methods WHERE name=?", (name,)).fetchone())

    # -- playbooks & incidents -------------------------------------------
    def playbook_add(self, name: str, trigger: str, steps: str, *, verify: str = "") -> dict:
        if not name.strip() or not trigger.strip() or not steps.strip():
            raise ValidationError("name/trigger/steps 不能为空")
        _check_secret(steps, "手册")
        s = self.store
        with s.write_tx() as c:
            if c.execute("SELECT 1 FROM playbooks WHERE name=?", (name,)).fetchone():
                raise ConflictError(f"手册 {name!r} 已存在")
            ts = now_iso()
            cur = c.execute(
                "INSERT INTO playbooks(name,trigger_text,steps,verify_text,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                (name, trigger, steps, verify, ts, ts),
            )
            s.log(c, self.actor, "playbook.add", name, {})
            pid = cur.lastrowid
        return dict(s.conn.execute("SELECT * FROM playbooks WHERE id=?", (pid,)).fetchone())

    def playbook_recall(self, query: str) -> list[dict]:
        from .text import jaccard, tokens

        qt = tokens(query)
        out = []
        for r in self.store.conn.execute("SELECT * FROM playbooks WHERE status='active'"):
            d = dict(r)
            d["score"] = round(jaccard(tokens(d["trigger_text"] + " " + d["name"]), qt), 4)
            if d["score"] > 0:
                out.append(d)
        out.sort(key=lambda d: d["score"], reverse=True)
        return out

    def playbook_result(self, name: str, passed: bool) -> dict:
        s = self.store
        with s.write_tx() as c:
            row = c.execute("SELECT * FROM playbooks WHERE name=?", (name,)).fetchone()
            if row is None:
                raise NotFoundError(f"手册 {name!r} 不存在")
            if row["status"] == "quarantined" and not passed:
                raise ConflictError(f"手册 {name!r} 已隔离，先修复并对照验证")
            ts = now_iso()
            if passed:
                c.execute(
                    "UPDATE playbooks SET passes=passes+1,consecutive_fails=0,"
                    "status='active',updated_at=? WHERE name=?",
                    (ts, name),
                )
            else:
                fails = row["consecutive_fails"] + 1
                status = "quarantined" if fails >= QUARANTINE_FAILS else row["status"]
                c.execute(
                    "UPDATE playbooks SET fails=fails+1,consecutive_fails=?,status=?,updated_at=? WHERE name=?",
                    (fails, status, ts, name),
                )
            s.log(c, self.actor, "playbook.result", name, {"passed": passed})
        return dict(s.conn.execute("SELECT * FROM playbooks WHERE name=?", (name,)).fetchone())

    def playbook_repair(self, name: str, steps: str, *, replay_passed: bool, control_passed: bool) -> dict:
        """Repair a quarantined playbook only with replay + control evidence."""
        if not (replay_passed and control_passed):
            raise ConflictError("修复手册需要重放验证与对照验证都通过")
        _check_secret(steps, "手册")
        s = self.store
        with s.write_tx() as c:
            cur = c.execute(
                "UPDATE playbooks SET steps=?,status='active',consecutive_fails=0,updated_at=?"
                " WHERE name=? AND status='quarantined'",
                (steps, now_iso(), name),
            )
            if cur.rowcount == 0:
                raise ConflictError(f"手册 {name!r} 不存在或不在隔离状态")
            s.log(c, self.actor, "playbook.repair", name, {})
        return dict(s.conn.execute("SELECT * FROM playbooks WHERE name=?", (name,)).fetchone())

    def incident_add(self, summary: str, *, cause: str = "", playbook: str = "") -> dict:
        if not summary.strip():
            raise ValidationError("summary 不能为空")
        _check_secret(summary + cause, "事故记录")
        s = self.store
        with s.write_tx() as c:
            pid = None
            if playbook:
                row = c.execute("SELECT id FROM playbooks WHERE name=?", (playbook,)).fetchone()
                if row is None:
                    raise NotFoundError(f"手册 {playbook!r} 不存在")
                pid = row["id"]
            cur = c.execute(
                "INSERT INTO incidents(summary,cause,playbook_id,created_at) VALUES(?,?,?,?)",
                (summary, cause, pid, now_iso()),
            )
            s.log(c, self.actor, "incident.add", str(cur.lastrowid), {})
            iid = cur.lastrowid
        return dict(s.conn.execute("SELECT * FROM incidents WHERE id=?", (iid,)).fetchone())

    # -- review ledgers ----------------------------------------------------
    def _ledger_add(self, table: str, columns: dict, action: str, ref: str) -> dict:
        s = self.store
        ts = now_iso()
        cols = {**columns, "created_at": ts}
        if table in ("improvements", "assets", "adoptions"):
            cols["updated_at"] = ts
        names = ", ".join(cols)
        marks = ", ".join("?" for _ in cols)
        with s.write_tx() as c:
            try:
                cur = c.execute(f"INSERT INTO {table}({names}) VALUES({marks})", tuple(cols.values()))
            except Exception as exc:
                raise ConflictError(f"{table} 写入失败: {exc}") from exc
            s.log(c, self.actor, action, ref, {})
            rid = cur.lastrowid
        return dict(s.conn.execute(f"SELECT * FROM {table} WHERE id=?", (rid,)).fetchone())

    def improvement_add(self, title: str, detail: str = "") -> dict:
        _check_secret(title + detail, "改进记录")
        return self._ledger_add("improvements", {"title": title, "detail": detail}, "review.improvement", title)

    def regression_add(self, name: str, command: str = "") -> dict:
        return self._ledger_add("regression_checks", {"name": name, "command": command}, "review.regression_add", name)

    def regression_record(self, name: str, result: str) -> dict:
        if result not in ("pass", "fail"):
            raise ValidationError("result 必须是 pass 或 fail")
        s = self.store
        with s.write_tx() as c:
            cur = c.execute(
                "UPDATE regression_checks SET last_result=?,last_run_at=? WHERE name=?",
                (result, now_iso(), name),
            )
            if cur.rowcount == 0:
                raise NotFoundError(f"回归检查 {name!r} 不存在")
            s.log(c, self.actor, "review.regression", name, {"result": result})
        return dict(s.conn.execute("SELECT * FROM regression_checks WHERE name=?", (name,)).fetchone())

    def asset_add(self, name: str, kind: str = "", location: str = "", owner: str = "") -> dict:
        return self._ledger_add(
            "assets",
            {"name": name, "kind": kind, "location": location, "owner": owner},
            "review.asset",
            name,
        )

    def adoption_add(self, name: str, phase: str = "", judge_at: str = "") -> dict:
        return self._ledger_add(
            "adoptions",
            {"name": name, "phase": phase, "judge_at": judge_at or None},
            "review.adoption",
            name,
        )

    def adoption_judge(self, name: str, verdict: str) -> dict:
        if verdict not in ("keep", "drop", "extend"):
            raise ValidationError("verdict 必须是 keep/drop/extend")
        s = self.store
        with s.write_tx() as c:
            cur = c.execute(
                "UPDATE adoptions SET verdict=?,updated_at=? WHERE name=?",
                (verdict, now_iso(), name),
            )
            if cur.rowcount == 0:
                raise NotFoundError(f"采纳记录 {name!r} 不存在")
            s.log(c, self.actor, "review.adoption_judge", name, {"verdict": verdict})
        return dict(s.conn.execute("SELECT * FROM adoptions WHERE name=?", (name,)).fetchone())

    def review_summary(self) -> dict:
        s = self.store

        def rows(sql):
            return [dict(r) for r in s.conn.execute(sql)]

        return {
            "improvements_open": rows("SELECT * FROM improvements WHERE status='open' ORDER BY id"),
            "regression": rows("SELECT * FROM regression_checks ORDER BY id"),
            "assets": rows("SELECT * FROM assets ORDER BY id"),
            "adoptions": rows("SELECT * FROM adoptions ORDER BY id"),
            "incidents_recent": rows("SELECT * FROM incidents ORDER BY id DESC LIMIT 10"),
        }

    # -- usage & curation --------------------------------------------------
    def use(self, skill: str, outcome: str = "") -> dict:
        if not skill.strip():
            raise ValidationError("skill 不能为空")
        s = self.store
        with s.write_tx() as c:
            c.execute("INSERT INTO usage(skill,ts,outcome) VALUES(?,?,?)", (skill, now_iso(), outcome))
        return {"skill": skill, "recorded": True}

    def register_skill(self, name: str, origin: str = "manual", pinned: bool = False) -> dict:
        path = self.skills_dir / name / "SKILL.md"
        digest = sha256_text(path.read_text(encoding="utf-8")) if path.exists() else ""
        s = self.store
        with s.write_tx() as c:
            c.execute(
                "INSERT INTO managed_skills(name,origin,installed_hash,pinned,registered_at)"
                " VALUES(?,?,?,?,?) ON CONFLICT(name) DO UPDATE SET origin=excluded.origin,"
                " installed_hash=excluded.installed_hash, pinned=excluded.pinned",
                (name, origin, digest, 1 if pinned else 0, now_iso()),
            )
            s.log(c, self.actor, "skill.register", name, {"origin": origin, "pinned": pinned})
        return {"name": name, "origin": origin, "pinned": pinned}

    def curate(
        self,
        days: int = 30,
        *,
        apply: bool = False,
        include_all: bool = False,
        confirm_all: bool = False,
    ) -> dict:
        if not 1 <= days <= 3650:
            raise ValidationError("days 必须在 1-3650 之间")
        if include_all and apply and not confirm_all:
            raise ValidationError("--all --apply 会归档非 MEIS 管理的技能，需再加 --confirm-all")
        cutoff = time.time() - days * 86400
        managed = {r["name"]: dict(r) for r in self.store.conn.execute("SELECT * FROM managed_skills")}
        last_use = {
            r["skill"]: r["ts"]
            for r in self.store.conn.execute("SELECT skill, MAX(ts) AS ts FROM usage GROUP BY skill")
        }
        candidates, skipped_unmanaged, pinned_kept = [], 0, []
        if self.skills_dir.exists():
            for skill_md in sorted(self.skills_dir.glob("*/SKILL.md")):
                name = skill_md.parent.name
                if name in ("_archive", "_incoming"):
                    continue
                fm, _ = parse_frontmatter(skill_md.read_text(encoding="utf-8", errors="replace"))
                pinned = bool(fm and str(fm.get("pinned", "")).lower() == "true") or bool(
                    managed.get(name, {}).get("pinned")
                )
                if pinned:
                    pinned_kept.append(name)
                    continue
                if name not in managed and not include_all:
                    skipped_unmanaged += 1
                    continue
                mtime = skill_md.stat().st_mtime
                used_ts = last_use.get(name)
                used_epoch = 0.0
                if used_ts:
                    try:
                        used_epoch = datetime.fromisoformat(used_ts).timestamp()
                    except ValueError:
                        used_epoch = 0.0
                last_active = max(mtime, used_epoch)
                if last_active < cutoff:
                    candidates.append(
                        {
                            "name": name,
                            "idle_days": int((time.time() - last_active) // 86400),
                            "managed": name in managed,
                        }
                    )
        archived = []
        if apply:
            archive_root = self.skills_dir / "_archive"
            archive_root.mkdir(parents=True, exist_ok=True)
            for cand in candidates:
                src = self.skills_dir / cand["name"]
                stamp = datetime.now().strftime("%Y%m%d%H%M%S")
                dest = archive_root / f"{cand['name']}-{stamp}"
                n = 1
                while dest.exists():
                    dest = archive_root / f"{cand['name']}-{stamp}-{n}"
                    n += 1
                shutil.move(str(src), str(dest))
                archived.append({"name": cand["name"], "to": str(dest)})
            with self.store.write_tx() as c:
                for item in archived:
                    self.store.log(
                        c,
                        self.actor,
                        "skill.archive",
                        item["name"],
                        {"to": item["to"], "days": days},
                    )
        return {
            "days": days,
            "apply": apply,
            "candidates": candidates,
            "archived": archived,
            "skipped_unmanaged": skipped_unmanaged,
            "pinned_kept": pinned_kept,
        }

    # -- discovery audit ---------------------------------------------------
    def audit_skill_dir(self, path: Path) -> dict:
        path = Path(path)
        if not path.is_dir():
            raise NotFoundError(f"目录不存在: {path}")
        files, scripts, findings, signals = [], [], [], set()
        hasher = hashlib.sha256()
        license_found = ""
        for p in sorted(path.rglob("*")):
            if p.is_symlink():
                findings.append({"rule": "symlink", "file": str(p.relative_to(path))})
                continue
            if not p.is_file():
                continue
            rel = str(p.relative_to(path))
            data = p.read_bytes()
            hasher.update(rel.encode())
            hasher.update(data)
            files.append(rel)
            if (
                p.suffix in (".py", ".sh", ".js", ".ts", ".rb", ".pl")
                or os.access(p, os.X_OK)
                and p.suffix not in (".md", ".txt", ".json", ".yml", ".yaml")
            ):
                scripts.append(rel)
            if p.name.upper().startswith(("LICENSE", "LICENCE", "COPYING")):
                license_found = rel
            if len(data) <= 512_000:
                try:
                    text = data.decode("utf-8")
                except UnicodeDecodeError:
                    findings.append({"rule": "binary", "file": rel})
                    continue
                for f in scan_secrets(text):
                    findings.append({"rule": f.rule, "file": rel})
                signals.update(capability_signals(text))
        skill_md = path / "SKILL.md"
        lint_errors: list[str] = []
        if skill_md.exists():
            lint_errors, _ = lint_skill(skill_md.read_text(encoding="utf-8", errors="replace"), expect_name=path.name)
        else:
            lint_errors = ["缺少 SKILL.md"]
        verdict = "block" if findings or lint_errors else ("review" if scripts or signals else "ok")
        result = {
            "path": str(path),
            "files": files,
            "scripts": scripts,
            "secret_findings": findings,
            "capabilities": sorted(signals),
            "license": license_found or None,
            "lint_errors": lint_errors,
            "manifest_hash": hasher.hexdigest(),
            "verdict": verdict,
            "note": "审计只能报告未发现问题，不能保证安全",
        }
        with self.store.write_tx() as c:
            c.execute(
                "INSERT INTO discoveries(source,ref,manifest_hash,verdict,detail,created_at) VALUES(?,?,?,?,?,?)",
                (
                    str(path),
                    "",
                    result["manifest_hash"],
                    verdict,
                    json.dumps({"scripts": scripts, "capabilities": sorted(signals)}),
                    now_iso(),
                ),
            )
            self.store.log(c, self.actor, "discover.audit", str(path), {"verdict": verdict})
        return result

    def discover_search(self, query: str) -> dict:
        """Search public skill repositories via the GitHub API.
        Read-only; never installs. Prefer discover_github for tiered results."""
        result = self.discover_github(query)
        lines = [f"{c['full_name']}  stars={c.get('stars')}" for c in result["candidates"]]
        return {**result, "output": "\n".join(lines)}

    # -- pending decisions (user offline queue) ----------------------------
    def pending_add(self, title: str, detail: str = "", recommendation: str = "") -> dict:
        """Queue a decision for when the user is back; never act unconfirmed."""
        if not title.strip():
            raise ValidationError("title 不能为空")
        _check_secret(title + detail, "待确认事项")
        s = self.store
        with s.write_tx() as c:
            cur = c.execute(
                "INSERT INTO pending_decisions(title,detail,recommendation,created_at)"
                " VALUES(?,?,?,?)", (title, detail, recommendation, now_iso()))
            s.log(c, self.actor, "pending.add", title, {})
            pid = cur.lastrowid
        return dict(s.conn.execute(
            "SELECT * FROM pending_decisions WHERE id=?", (pid,)).fetchone())

    def pending_list(self) -> list[dict]:
        return [dict(r) for r in self.store.conn.execute(
            "SELECT * FROM pending_decisions WHERE status='open' ORDER BY id")]

    def pending_resolve(self, pid: int, verdict: str) -> dict:
        if verdict not in ("approved", "rejected"):
            raise ValidationError("verdict 必须是 approved/rejected")
        s = self.store
        with s.write_tx() as c:
            cur = c.execute(
                "UPDATE pending_decisions SET status=?,resolved_at=? WHERE id=? AND status='open'",
                (verdict, now_iso(), pid))
            if cur.rowcount == 0:
                raise ConflictError(f"待确认事项 #{pid} 不存在或已处理")
            s.log(c, self.actor, "pending.resolve", str(pid), {"verdict": verdict})
        return dict(s.conn.execute(
            "SELECT * FROM pending_decisions WHERE id=?", (pid,)).fetchone())

    # -- scene governance ----------------------------------------------------
    def scene_list(self) -> dict:
        counts = {r["scene"]: r["n"] for r in self.store.conn.execute(
            "SELECT scene, COUNT(*) n FROM memories WHERE status='active' GROUP BY scene")}
        return {"scenes": [{"name": sc, "active": counts.get(sc, 0)}
                           for sc in self.cfg["scenes"]],
                "max_scenes": 12}

    def scene_add(self, name: str, *, evidence_count: int = 0, preset: bool = False) -> dict:
        """New scene needs accumulated evidence (>=5 entries) unless preset at
        setup; total capped at 12. Syncs config + mirror file (four-place rule
        is enforced by keeping config as the single registry)."""
        name = name.strip()
        if not name or len(name) > 16 or "/" in name:
            raise ValidationError("场景名不合规")
        scenes = list(self.cfg["scenes"])
        if name in scenes:
            raise ConflictError(f"场景 {name!r} 已存在")
        if len(scenes) >= 12:
            raise ConflictError("大类总数已达上限 12，先合并相近类")
        if not preset and evidence_count < 5:
            raise ConflictError("新大类需同类内容累积满 5 条（--evidence-count），"
                                "建库预设用 --preset")
        scenes.append(name)
        self.cfg["scenes"] = scenes
        save_config(self.cfg)
        mirror = self.cfg.get("mirror_dir")
        if mirror:
            d = Path(mirror).expanduser()
            d.mkdir(parents=True, exist_ok=True)
            target = d / f"{name}.md"
            if not target.exists():
                from .db import atomic_write
                atomic_write(target, f"# {name}\n\n<!-- 由 MEIS 自动同步的明文镜像，勿手改 -->\n",
                             mode=0o600)
        with self.store.write_tx() as c:
            self.store.log(c, self.actor, "scene.add", name,
                           {"evidence_count": evidence_count, "preset": preset})
        return {"scenes": scenes}

    # -- GitHub discovery with star tiers ------------------------------------
    def discover_github(self, query: str, *, fetcher=None) -> dict:
        """Tiered GitHub search: stars:>500 first; if <2 qualified, drop to
        stars:>50 with quality signals (README/license/active issues, 2 of 3).
        Any tier drop is reported explicitly. Never installs."""
        if not query.strip():
            raise ValidationError("查询不能为空")
        _check_secret(query, "搜索查询")
        fetch = fetcher or self._github_fetch
        tiers = [(500, "popular"), (50, "niche"), (0, "broad")]
        for min_stars, tier in tiers:
            items = fetch(query, min_stars)
            qualified = [i for i in items if self._qualified(i, tier)]
            if len(qualified) >= 2 or tier == "broad":
                return {"query": query, "tier": tier, "min_stars": min_stars,
                        "tier_dropped": tier != "popular",
                        "candidates": qualified[:5],
                        "note": "仅搜索不安装；安装前 audit 并固定版本"
                        + ("；注意：已降低星数门槛" if tier != "popular" else "")}
        raise AssertionError("unreachable")

    @staticmethod
    def _qualified(item: dict, tier: str) -> bool:
        if tier == "popular":
            return True
        signals = sum(bool(item.get(k)) for k in
                      ("has_readme", "license", "issues_active"))
        return signals >= 2

    @staticmethod
    def _github_fetch(query: str, min_stars: int) -> list[dict]:
        import urllib.parse
        import urllib.request
        q = urllib.parse.quote(f"{query} stars:>{min_stars}")
        url = f"https://api.github.com/search/repositories?q={q}&sort=stars&per_page=10"
        req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                                   "User-Agent": "MEIS"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310
                data = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            raise ExternalError(f"GitHub 搜索失败: {exc}") from exc
        out = []
        for item in data.get("items", []):
            out.append({
                "full_name": item.get("full_name"),
                "stars": item.get("stargazers_count"),
                "description": item.get("description") or "",
                "license": (item.get("license") or {}).get("spdx_id"),
                "pushed_at": item.get("pushed_at"),
                "has_readme": bool(item.get("description")),
                "issues_active": bool(item.get("open_issues_count")),
                "url": item.get("html_url"),
            })
        return out


    # -- baseline audit of the existing library ------------------------------
    def audit_library(self) -> dict:
        """Audit skills already installed: near-verbatim rule copies across
        skills, duplicate descriptions, stale/retracted markers, lint errors.
        Catches a bad rule already in place, not just a bad new proposal."""
        skills = {}
        if self.skills_dir.exists():
            for md in sorted(self.skills_dir.glob("*/SKILL.md")):
                if md.parent.name in ("_archive", "_incoming"):
                    continue
                skills[md.parent.name] = md.read_text(encoding="utf-8", errors="replace")
        findings = []
        names = sorted(skills)
        for i, a in enumerate(names):
            errors, _ = lint_skill(skills[a], expect_name=a)
            for e in errors:
                findings.append({"skill": a, "kind": "lint", "detail": e})
            for marker in ("已过时", "已撤回", "retracted", "deprecated"):
                if marker in skills[a]:
                    findings.append({"skill": a, "kind": "stale-marker",
                                     "detail": f"含标记 {marker}，确认是否冻结了已撤回的结论"})
            for b in names[i + 1:]:
                score = jaccard(tokens(skills[a]), tokens(skills[b]))
                if score >= 0.6:
                    findings.append({"skill": a, "kind": "near-duplicate",
                                     "detail": f"与 {b} 重叠 {score:.2f}，规则应只在一处作准"})
        return {"skills": len(skills), "findings": findings,
                "clean": not findings}

    # -- curator pin ----------------------------------------------------------
    def pin(self, name: str, pinned: bool = True) -> dict:
        s = self.store
        with s.write_tx() as c:
            c.execute(
                "INSERT INTO managed_skills(name,pinned,registered_at) VALUES(?,?,?)"
                " ON CONFLICT(name) DO UPDATE SET pinned=excluded.pinned",
                (name, 1 if pinned else 0, now_iso()))
            s.log(c, self.actor, "skill.pin" if pinned else "skill.unpin", name, {})
        return {"name": name, "pinned": pinned}

    # -- journey timeline -----------------------------------------------------
    def journey(self, limit: int = 100) -> dict:
        events = []
        for r in self.store.conn.execute(
                "SELECT ts,action,ref FROM ledger ORDER BY id DESC LIMIT ?", (limit,)):
            events.append({"ts": r["ts"], "event": r["action"], "ref": r["ref"]})
        lines = ["# MEIS 学习时间线", ""]
        for e in reversed(events):
            lines.append(f"- {e['ts'][:16].replace('T', ' ')} {e['event']} {e['ref']}")
        return {"events": events, "markdown": "\n".join(lines) + "\n"}

    # -- offline catalog search (local index file) --------------------
    def catalog_search(self, index_path: str, query: str = "",
                       category: str = "", limit: int = 20) -> dict:
        """Search a local skills.json-style catalog index offline.
        Entries: {name, description, category, path/github_url, author}."""
        path = Path(index_path).expanduser()
        if not path.exists():
            raise NotFoundError(f"目录索引不存在: {index_path}")
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data = data.get("skills", [])
        q = query.lower()
        hits = []
        for item in data:
            if category and item.get("category") != category:
                continue
            hay = f"{item.get('name','')} {item.get('description','')}".lower()
            if q and q not in hay:
                continue
            hits.append({k: item.get(k) for k in
                         ("name", "description", "category", "path", "github_url", "author")})
            if len(hits) >= limit:
                break
        categories = sorted({i.get("category", "") for i in data if i.get("category")})
        return {"total_in_index": len(data), "categories": categories,
                "hits": hits, "note": "仅检索目录；安装前 discover audit 并固定版本"}

    # -- sources freshness (phase-0 check) ------------------------------------
    def sources_check(self, registry_path: str, *, fetch: bool = False) -> dict:
        """Report each tracked source; reference deltas become follow-up
        tasks, never silent rewrites. fetch=False stays offline."""
        path = Path(registry_path).expanduser()
        if not path.exists():
            raise NotFoundError(f"来源登记不存在: {registry_path}")
        registry = json.loads(path.read_text(encoding="utf-8"))
        results = []
        for src in registry.get("sources", []):
            entry = {"name": src.get("name"), "kind": src.get("kind"),
                     "covers": src.get("covers", []), "status": "manual"}
            if fetch and src.get("repo"):
                try:
                    out = subprocess.run(
                        ["git", "ls-remote", src["repo"], "HEAD"],
                        capture_output=True, text=True, timeout=20)
                    head = out.stdout.split()[0] if out.returncode == 0 and out.stdout else ""
                    entry["upstream_head"] = head
                    entry["status"] = ("current" if head == src.get("recorded_head")
                                       else "delta-follow-up")
                except (OSError, subprocess.TimeoutExpired):
                    entry["status"] = "unreachable"
            results.append(entry)
        return {"sources": results,
                "note": "reference 来源的变化只生成跟进任务，不自动改写技能"}

    # -- doctor & stats ------------------------------------------------------
    def doctor(self) -> dict:
        s = self.store
        checks: list[dict] = []

        def check(name: str, ok: bool, detail: str = "") -> None:
            checks.append({"name": name, "ok": ok, "detail": detail})

        if s.conn is None:
            return {
                "ok": False,
                "checks": [
                    {
                        "name": "database",
                        "ok": False,
                        "detail": f"{s.db_path} 不存在；运行 meis init 创建",
                    }
                ],
            }
        version = s.conn.execute("PRAGMA user_version").fetchone()[0]
        from .db import SCHEMA_VERSION

        check("schema_version", version == SCHEMA_VERSION, f"v{version} (expect v{SCHEMA_VERSION})")
        integrity = s.conn.execute("PRAGMA integrity_check").fetchone()[0]
        check("integrity", integrity == "ok", integrity)
        fk = s.conn.execute("PRAGMA foreign_key_check").fetchall()
        check("foreign_keys", not fk, f"{len(fk)} violations")
        journal = s.conn.execute("PRAGMA journal_mode").fetchone()[0]
        check("journal_mode", journal == "wal", journal)
        ok, msg = s.verify_ledger()
        check("ledger_chain", ok, msg)
        if s.has_fts():
            mem_n = s.conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
            fts_n = s.conn.execute("SELECT COUNT(*) FROM memories_fts").fetchone()[0]
            check(
                "fts_reconciliation",
                mem_n == fts_n,
                f"memories={mem_n} fts={fts_n}" + ("" if mem_n == fts_n else "；运行 meis mem rebuild-fts"),
            )
        else:
            check("fts5", False, "FTS5 不可用，检索降级为关键词重叠")
        try:
            mode = oct(s.db_path.stat().st_mode)[-3:]
            check("db_permissions", mode == "600", mode)
        except OSError as exc:
            check("db_permissions", False, str(exc))
        check("skills_dir", self.skills_dir.exists(), str(self.skills_dir))
        stale = s.conn.execute(
            "SELECT COUNT(*) FROM proposals WHERE status IN"
            " ('staged','candidate','verified','approved') AND expires_at<?",
            (now_iso(),),
        ).fetchone()[0]
        check("expired_proposals", stale == 0, f"{stale} expired pending")
        return {
            "ok": all(c["ok"] for c in checks),
            "checks": checks,
            "db": str(s.db_path),
            "skills_dir": str(self.skills_dir),
        }

    def stats(self) -> dict:
        s = self.store

        def counts(table: str, col: str = "status") -> dict:
            return {r[0]: r[1] for r in s.conn.execute(f"SELECT {col}, COUNT(*) FROM {table} GROUP BY {col}")}

        total_prop = s.conn.execute("SELECT COUNT(*) FROM proposals").fetchone()[0]
        installed = s.conn.execute("SELECT COUNT(*) FROM proposals WHERE status='installed'").fetchone()[0]
        rolled = s.conn.execute("SELECT COUNT(*) FROM proposals WHERE status='rolled_back'").fetchone()[0]
        return {
            "memories": counts("memories"),
            "proposals": counts("proposals"),
            "proposal_install_rate": round(installed / total_prop, 3) if total_prop else None,
            "rollbacks": rolled,
            "methods": counts("methods"),
            "playbooks": counts("playbooks"),
            "ledger_entries": s.conn.execute("SELECT COUNT(*) FROM ledger").fetchone()[0],
            "managed_skills": s.conn.execute("SELECT COUNT(*) FROM managed_skills").fetchone()[0],
            "usage_events": s.conn.execute("SELECT COUNT(*) FROM usage").fetchone()[0],
            "usage_note": "使用计数由 meis use 手动记录，可能不完整",
        }

    def ledger_list(self, limit: int = 30) -> list[dict]:
        if not 1 <= limit <= 500:
            raise ValidationError("limit 必须在 1-500 之间")
        rows = self.store.conn.execute(
            "SELECT id,ts,actor,action,ref,detail,entry_hash FROM ledger ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    def backup(self, dest: Path) -> dict:
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        # Online backup API: consistent even with WAL writers active.
        import sqlite3

        target = sqlite3.connect(str(dest))
        try:
            self.store.conn.backup(target)
        finally:
            target.close()
        os.chmod(dest, 0o600)
        digest = hashlib.sha256(dest.read_bytes()).hexdigest()
        checksum_file = dest.with_suffix(dest.suffix + ".sha256")
        checksum_file.write_text(f"{digest}  {dest.name}\n", encoding="utf-8")
        with self.store.write_tx() as c:
            self.store.log(c, self.actor, "backup", str(dest), {"sha256": digest[:12]})
        return {"backup": str(dest), "sha256": digest, "checksum_file": str(checksum_file)}
