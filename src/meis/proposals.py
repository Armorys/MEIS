"""Skill proposal pipeline: propose -> verify -> approve -> install -> rollback.

Hard rules enforced here:
- Secrets are rejected at staging and never stored.
- Target is strictly `<name>/SKILL.md`; name matches frontmatter and directory.
- Base hash recorded at staging; stale patches refuse to install.
- Author != reviewer; high risk also requires approver != author and reviewer.
- Approval binds body hash + base hash + target + risk, and expires.
- Install/rollback are atomic and refuse to clobber later edits.
"""

from __future__ import annotations

import difflib
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .config import load_config
from .db import Store, atomic_write, default_skills_dir, now_iso, sha256_text
from .errors import ConflictError, NotFoundError, SecretDetected, ValidationError
from .security import classify_risk, scan_secrets
from .text import jaccard, lint_skill, parse_frontmatter, tokens

MAX_BODY = 200_000
DUP_THRESHOLD = 0.6
TARGET_RE = re.compile(r"^([a-z0-9]+(?:-[a-z0-9]+)*)/SKILL\.md$")

TRANSITIONS: dict[str, set[str]] = {
    "staged": {"candidate", "rejected", "blocked", "withdrawn", "expired", "superseded"},
    "candidate": {"verified", "rejected", "blocked", "withdrawn", "expired", "superseded"},
    "verified": {"approved", "withdrawn", "expired", "superseded"},
    "approved": {"installed", "expired", "withdrawn"},
    "installed": {"rolled_back"},
    "rejected": {"superseded"},
    "blocked": {"superseded"},
    "withdrawn": set(),
    "expired": set(),
    "superseded": set(),
    "rolled_back": set(),
}


def validate_target(target: str) -> str:
    m = TARGET_RE.match(target)
    if not m:
        raise ValidationError(f"目标必须是 <skill-name>/SKILL.md 形式（小写字母/数字/连字符）: {target!r}")
    return m.group(1)


class Proposals:
    def __init__(self, store: Store, actor: str = "", skills_dir: Path | None = None):
        self.store = store
        self.actor = actor
        self.skills_dir = Path(skills_dir) if skills_dir else default_skills_dir()
        self.cfg = load_config()

    # -- helpers ----------------------------------------------------------
    def _target_path(self, target: str) -> Path:
        name = validate_target(target)
        path = self.skills_dir / name / "SKILL.md"
        # Resolve symlinks: the real path must stay inside the skills dir.
        base = self.skills_dir.resolve()
        real_parent = path.parent.resolve()
        if base != real_parent.parent and base not in real_parent.parents:
            raise ValidationError(f"目标路径越界（符号链接）: {target}")
        return path

    def _current_body(self, target: str) -> str:
        path = self._target_path(target)
        if path.is_symlink():
            raise ValidationError(f"目标是符号链接，拒绝操作: {target}")
        if path.exists():
            return path.read_text(encoding="utf-8", errors="strict")
        return ""

    def _is_pinned(self, name: str, current_body: str) -> bool:
        """Same pin sources curation respects: frontmatter and managed_skills."""
        if current_body:
            fm, _ = parse_frontmatter(current_body)
            if fm and str(fm.get("pinned", "")).lower() == "true":
                return True
        row = self.store.conn.execute(
            "SELECT pinned FROM managed_skills WHERE name=?", (name,)
        ).fetchone()
        return bool(row and row[0])

    def get(self, pid: int) -> dict:
        row = self.store.conn.execute("SELECT * FROM proposals WHERE id=?", (pid,)).fetchone()
        if row is None:
            raise NotFoundError(f"提案 #{pid} 不存在")
        d = dict(row)
        d["signals"] = json.loads(d["signals"] or "[]")
        return d

    def _transition(self, conn, prop: dict, new_status: str) -> None:
        allowed = TRANSITIONS.get(prop["status"], set())
        if new_status not in allowed:
            raise ConflictError(f"提案 #{prop['id']} 状态 {prop['status']} 不能转为 {new_status}")
        conn.execute(
            "UPDATE proposals SET status=?,updated_at=? WHERE id=?",
            (new_status, now_iso(), prop["id"]),
        )

    def _check_expiry(self, prop: dict) -> None:
        if (
            prop.get("expires_at")
            and prop["expires_at"] < now_iso()
            and prop["status"] in ("staged", "candidate", "verified", "approved")
        ):
            with self.store.write_tx() as c:
                self._transition(c, prop, "expired")
                self.store.log(c, self.actor, "proposal.expire", str(prop["id"]), {})
            raise ConflictError(f"提案 #{prop['id']} 已过期，请重新提交")

    # -- pipeline ---------------------------------------------------------
    def propose(
        self,
        kind: str,
        target: str,
        body: str,
        *,
        author: str,
        reason: str = "",
        title: str = "",
        supersedes_proposal: int | None = None,
    ) -> dict:
        if kind not in ("create", "patch"):
            raise ValidationError("kind 必须是 create 或 patch")
        if not author.strip():
            raise ValidationError("author 不能为空")
        name = validate_target(target)
        if len(body) > MAX_BODY:
            raise ValidationError(f"提案正文超过 {MAX_BODY} 字符")
        findings = scan_secrets(body)
        if findings:
            rules = ", ".join(sorted({f.rule for f in findings}))
            # Never store the body. Ledger records only the rule names.
            with self.store.write_tx() as c:
                self.store.log(c, author, "proposal.rejected_secret", target, {"rules": rules})
            raise SecretDetected(f"提案含疑似凭据（{rules}），已拒绝且未入库")
        errors, _warnings = lint_skill(body, expect_name=name)
        if errors:
            raise ValidationError("技能 lint 未通过: " + "; ".join(errors))
        current = self._current_body(target)
        if kind == "create" and current:
            raise ConflictError(f"{target} 已存在；修改请用 patch")
        if kind == "patch" and not current:
            raise ConflictError(f"{target} 不存在；新建请用 create")
        risk, signals = classify_risk(kind, current, body)
        ttl = int(self.cfg.get("proposal_ttl_days", 14))
        expires = (datetime.now(timezone.utc) + timedelta(days=ttl)).isoformat(timespec="seconds")
        s = self.store
        with s.write_tx() as c:
            clash = c.execute(
                "SELECT id FROM proposals WHERE target=? AND status IN ('staged','candidate','verified','approved')",
                (target,),
            ).fetchone()
            if clash and supersedes_proposal != clash["id"]:
                raise ConflictError(
                    f"{target} 已有进行中的提案 #{clash['id']}；先撤回它或用 --supersedes {clash['id']}"
                )
            ts = now_iso()
            cur = c.execute(
                "INSERT INTO proposals(kind,target,title,body,body_hash,base_hash,reason,"
                "author,risk,signals,status,supersedes_proposal,expires_at,created_at,updated_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    kind,
                    target,
                    title,
                    body,
                    sha256_text(body),
                    sha256_text(current) if current else "",
                    reason,
                    author,
                    risk,
                    json.dumps(signals),
                    "staged",
                    supersedes_proposal,
                    expires,
                    ts,
                    ts,
                ),
            )
            pid = cur.lastrowid
            if supersedes_proposal:
                old = c.execute("SELECT status FROM proposals WHERE id=?", (supersedes_proposal,)).fetchone()
                if old and old["status"] in (
                    "staged",
                    "candidate",
                    "verified",
                    "rejected",
                    "blocked",
                ):
                    c.execute(
                        "UPDATE proposals SET status='superseded',updated_at=? WHERE id=?",
                        (ts, supersedes_proposal),
                    )
            s.log(
                c,
                author,
                "proposal.stage",
                str(pid),
                {"target": target, "kind": kind, "risk": risk, "signals": signals},
            )
        return self.get(pid)

    def _other_skills(self, exclude_name: str) -> list[tuple[str, str]]:
        out = []
        if not self.skills_dir.exists():
            return out
        for skill_md in sorted(self.skills_dir.glob("*/SKILL.md")):
            if skill_md.parent.name in (exclude_name, "_archive", "_incoming"):
                continue
            if skill_md.is_symlink():
                continue
            try:
                out.append((skill_md.parent.name, skill_md.read_text(encoding="utf-8", errors="strict")))
            except (OSError, UnicodeDecodeError):
                continue
        return out

    def verify(
        self, pid: int, *, reviewer: str, verdict: str | None = None, note: str = "", confidence: int = -1
    ) -> dict:
        prop = self.get(pid)
        self._check_expiry(prop)
        if prop["status"] not in ("staged", "candidate"):
            raise ConflictError(f"提案 #{pid} 状态 {prop['status']} 不能验证")
        if not reviewer.strip():
            raise ValidationError("reviewer 不能为空")
        if reviewer == prop["author"]:
            raise ConflictError("验证者不能是提案作者")
        if sha256_text(prop["body"]) != prop["body_hash"]:
            raise ConflictError(f"提案 #{pid} 正文哈希不符（可能被篡改），拒绝验证")
        name = validate_target(prop["target"])
        problems: list[str] = []
        findings = scan_secrets(prop["body"])
        if findings:
            problems.append("含疑似凭据: " + ", ".join(sorted({f.rule for f in findings})))
        errors, _ = lint_skill(prop["body"], expect_name=name)
        problems.extend(errors)
        # Duplicate / overlap detection against installed skills.
        body_toks = tokens(prop["body"])
        best_name, best_score = "", 0.0
        for other_name, other_text in self._other_skills(name):
            score = jaccard(body_toks, tokens(other_text))
            if score > best_score:
                best_name, best_score = other_name, score
        if best_score >= DUP_THRESHOLD:
            problems.append(f"与已有技能 {best_name} 高度重叠（{best_score:.2f}），应改为 patch 它")
        # Base must not have moved since staging.
        current = self._current_body(prop["target"])
        current_hash = sha256_text(current) if current else ""
        if current_hash != prop["base_hash"]:
            problems.append("目标文件在提案后已被修改（基线变化），请重新提案")
        s = self.store
        if problems:
            with s.write_tx() as c:
                self._transition(c, prop, "blocked")
                c.execute(
                    "UPDATE proposals SET reviewer=?,verdict='fail',verify_note=? WHERE id=?",
                    (reviewer, "; ".join(problems), pid),
                )
                s.log(c, reviewer, "proposal.block", str(pid), {"problems": problems})
            return self.get(pid)
        if verdict is None:
            with s.write_tx() as c:
                if prop["status"] == "staged":
                    self._transition(c, prop, "candidate")
                c.execute("UPDATE proposals SET reviewer=? WHERE id=?", (reviewer, pid))
                s.log(
                    c,
                    reviewer,
                    "proposal.candidate",
                    str(pid),
                    {"best_overlap": round(best_score, 3), "best_match": best_name},
                )
            return self.get(pid)
        aliases = {"verified": "pass", "rejected": "fail"}
        verdict = aliases.get(verdict, verdict)
        if verdict not in ("pass", "fail"):
            raise ValidationError("verdict 必须是 pass/fail（别名 verified/rejected）")
        if not -1 <= confidence <= 5:
            raise ValidationError("confidence 必须在 0-5 之间")
        if verdict == "pass" and not note.strip():
            raise ValidationError("verdict=pass 必须带 --note 说明依据")
        with s.write_tx() as c:
            if prop["status"] == "staged":
                self._transition(c, prop, "candidate")
                prop = {**prop, "status": "candidate"}
            self._transition(c, prop, "verified" if verdict == "pass" else "rejected")
            c.execute(
                "UPDATE proposals SET reviewer=?,verdict=?,verify_note=?,verify_confidence=? WHERE id=?",
                (reviewer, verdict, note, confidence, pid),
            )
            s.log(
                c,
                reviewer,
                f"proposal.{'verify' if verdict == 'pass' else 'reject'}",
                str(pid),
                {"note": note},
            )
        return self.get(pid)

    def diff(self, pid: int) -> str:
        prop = self.get(pid)
        current = self._current_body(prop["target"])
        lines = difflib.unified_diff(
            current.splitlines(),
            prop["body"].splitlines(),
            fromfile=f"{prop['target']} (current)",
            tofile=f"{prop['target']} (proposal #{pid})",
            lineterm="",
        )
        return "\n".join(lines) or "(无差异)"

    def approve(self, pid: int, *, approver: str, receipt: str = "") -> dict:
        prop = self.get(pid)
        self._check_expiry(prop)
        if prop["status"] != "verified":
            raise ConflictError(f"提案 #{pid} 状态 {prop['status']}，只有 verified 可批准")
        if not approver.strip():
            raise ValidationError("approver 不能为空")
        if approver == prop["author"]:
            raise ConflictError("批准人不能是提案作者")
        if prop["risk"] == "high" and approver == prop["reviewer"]:
            raise ConflictError("高风险提案批准人不能是验证者")
        if self.cfg.get("require_host_approval") and not receipt.strip():
            raise ConflictError("配置要求宿主批准回执（--receipt）；CLI 自报批准不算数")
        s = self.store
        with s.write_tx() as c:
            self._transition(c, prop, "approved")
            c.execute(
                "UPDATE proposals SET approved_by=?,approval_receipt=?,approved_hash=? WHERE id=?",
                (approver, receipt, prop["body_hash"], pid),
            )
            s.log(
                c,
                approver,
                "proposal.approve",
                str(pid),
                {
                    "risk": prop["risk"],
                    "receipt": bool(receipt),
                    "body_hash": prop["body_hash"][:12],
                    "base_hash": prop["base_hash"][:12],
                },
            )
        return self.get(pid)

    def approve_batch(self, pids: list[int], *, approver: str, receipt: str = "") -> dict:
        approved, refused = [], []
        for pid in pids:
            prop = self.get(pid)
            if prop["risk"] != "medium":
                refused.append({"id": pid, "reason": "高风险不能批量批准"})
                continue
            try:
                self.approve(pid, approver=approver, receipt=receipt)
                approved.append(pid)
            except Exception as exc:  # noqa: BLE001 - report per item
                refused.append({"id": pid, "reason": str(exc)})
        return {"approved": approved, "refused": refused}

    def install(self, pid: int, *, actor: str = "") -> dict:
        prop = self.get(pid)
        self._check_expiry(prop)
        if prop["status"] != "approved":
            raise ConflictError(f"提案 #{pid} 状态 {prop['status']}，只有 approved 可安装")
        if sha256_text(prop["body"]) != prop["approved_hash"]:
            raise ConflictError("提案正文与批准时不一致，批准失效")
        current = self._current_body(prop["target"])
        current_hash = sha256_text(current) if current else ""
        if current_hash != prop["base_hash"]:
            raise ConflictError("目标文件基线已变化，拒绝安装过期补丁；请重新提案")
        name = validate_target(prop["target"])
        if self._is_pinned(name, current):
            raise ConflictError(
                f"技能 {name} 已 pin，拒绝安装覆盖；先 unpin "
                f"(meis pin {name} --unpin，或手动改 frontmatter 的 pinned）"
            )
        path = self._target_path(prop["target"])
        atomic_write(path, prop["body"])
        installed_hash = sha256_text(path.read_text(encoding="utf-8"))
        if installed_hash != prop["body_hash"]:
            raise ConflictError("安装后哈希校验失败")
        name = validate_target(prop["target"])
        s = self.store
        with s.write_tx() as c:
            self._transition(c, prop, "installed")
            c.execute(
                "UPDATE proposals SET installed_hash=?,backup_body=? WHERE id=?",
                (installed_hash, current if current else None, pid),
            )
            c.execute(
                "INSERT INTO managed_skills(name,origin,installed_hash,pinned,registered_at)"
                " VALUES(?,?,?,?,?) ON CONFLICT(name) DO UPDATE SET origin=excluded.origin,"
                " installed_hash=excluded.installed_hash",
                (name, f"proposal:{pid}", installed_hash, 0, now_iso()),
            )
            s.log(
                c,
                actor or prop["approved_by"],
                "proposal.install",
                str(pid),
                {"target": prop["target"], "hash": installed_hash[:12]},
            )
        return self.get(pid)

    def rollback(self, pid: int, *, actor: str = "", force: bool = False) -> dict:
        prop = self.get(pid)
        if prop["status"] != "installed":
            raise ConflictError(f"提案 #{pid} 状态 {prop['status']}，只有 installed 可回滚")
        path = self._target_path(prop["target"])
        current = self._current_body(prop["target"])
        if sha256_text(current) != prop["installed_hash"] and not force:
            raise ConflictError("目标文件在安装后被修改过，回滚会覆盖这些修改；确认请加 --force")
        if prop["backup_body"]:
            atomic_write(path, prop["backup_body"])
        else:
            # Created by this proposal: archive the file, never hard-delete,
            # and only the SKILL.md MEIS wrote — other files stay put.
            if path.exists():
                archive_dir = self.skills_dir / "_archive"
                archive_dir.mkdir(parents=True, exist_ok=True)
                stamp = datetime.now().strftime("%Y%m%d%H%M%S")
                dest = archive_dir / f"{path.parent.name}-rollback-{stamp}.md"
                n = 1
                while dest.exists():
                    dest = archive_dir / f"{path.parent.name}-rollback-{stamp}-{n}.md"
                    n += 1
                atomic_write(dest, current)
                path.unlink()
        s = self.store
        with s.write_tx() as c:
            self._transition(c, prop, "rolled_back")
            s.log(c, actor, "proposal.rollback", str(pid), {"force": force})
        return self.get(pid)

    def withdraw(self, pid: int, *, actor: str = "") -> dict:
        prop = self.get(pid)
        with self.store.write_tx() as c:
            self._transition(c, prop, "withdrawn")
            self.store.log(c, actor, "proposal.withdraw", str(pid), {})
        return self.get(pid)

    def list(self, *, status: str | None = None, limit: int = 20) -> list[dict]:
        if not 1 <= limit <= 200:
            raise ValidationError("limit 必须在 1-200 之间")
        if status:
            rows = self.store.conn.execute(
                "SELECT * FROM proposals WHERE status=? ORDER BY id DESC LIMIT ?", (status, limit)
            ).fetchall()
        else:
            rows = self.store.conn.execute("SELECT * FROM proposals ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d.pop("body", None)
            d.pop("backup_body", None)
            d["signals"] = json.loads(d["signals"] or "[]")
            out.append(d)
        return out
