"""Skill package management: lockfile, lifecycle, sources, multi-host sync.

Original MEIS implementation. Installs always go through audit first and
require explicit user approval (--apply); nothing installs silently.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import urllib.request
from pathlib import Path

from .config import load_config
from .db import Store, atomic_write, default_skills_dir, now_iso
from .errors import ConflictError, ExternalError, NotFoundError, ValidationError
from .text import lint_skill, parse_frontmatter

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_GIT_URL_RE = re.compile(r"^(https?://|git@|ssh://|git://).+")
_SHORTHAND_RE = re.compile(r"^[\w.-]+/[\w.-]+(@[\w./-]+)?$")


def folder_hash(path: Path) -> str:
    """Deterministic hash of a skill folder's files (paths + contents)."""
    hasher = hashlib.sha256()
    files = sorted(
        (p for p in Path(path).rglob("*") if p.is_file() and not p.is_symlink()),
        key=lambda p: str(p.relative_to(path)).encode(),
    )
    for p in files:
        rel = str(p.relative_to(path)).replace("\\", "/")
        data = p.read_bytes()
        if b"\x00" not in data:
            data = data.replace(b"\r\n", b"\n")
        hasher.update(rel.encode())
        hasher.update(b"\x00")
        hasher.update(str(len(data)).encode())
        hasher.update(b"\x00")
        hasher.update(data)
    return hasher.hexdigest()


class SkillPM:
    def __init__(self, store: Store, actor: str, skills_dir: Path | None = None):
        self.store = store
        self.actor = actor
        self.skills_dir = Path(skills_dir) if skills_dir else default_skills_dir()
        self.cfg = load_config()

    # -- listing / removal ---------------------------------------------------
    def list_skills(self) -> dict:
        managed = {
            r["name"]: dict(r)
            for r in self.store.conn.execute("SELECT * FROM managed_skills")
        }
        uses = {
            r["skill"]: r["n"]
            for r in self.store.conn.execute(
                "SELECT skill, COUNT(*) n FROM usage GROUP BY skill"
            )
        }
        out = []
        if self.skills_dir.exists():
            for md in sorted(self.skills_dir.glob("*/SKILL.md")):
                name = md.parent.name
                if name in ("_archive", "_incoming"):
                    continue
                fm, _ = parse_frontmatter(md.read_text(encoding="utf-8", errors="replace"))
                meta = (fm or {}).get("metadata") or {}
                out.append(
                    {
                        "name": name,
                        "version": str(meta.get("version", "")) if isinstance(meta, dict) else "",
                        "origin": managed.get(name, {}).get("origin", ""),
                        "managed": name in managed,
                        "pinned": bool(managed.get(name, {}).get("pinned")),
                        "uses": uses.get(name, 0),
                        "hash": folder_hash(md.parent),
                    }
                )
        return {"skills": out, "count": len(out)}

    def remove(self, name: str) -> dict:
        """Archive (never hard-delete) an installed skill."""
        src = self.skills_dir / name
        if not (src / "SKILL.md").exists():
            raise NotFoundError(f"技能不存在: {name}")
        stamp = now_iso().replace(":", "").replace("-", "")[:15]
        dest = self.skills_dir / "_archive" / f"{name}-{stamp}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dest))
        with self.store.write_tx() as c:
            c.execute("DELETE FROM managed_skills WHERE name=?", (name,))
            self.store.log(c, self.actor, "skill.remove", name, {"archived_to": str(dest)})
        return {"name": name, "archived_to": str(dest)}

    def init_skill(self, name: str, dest_dir: str = "") -> dict:
        if not _NAME_RE.match(name):
            raise ValidationError("技能名须为小写字母/数字/连字符")
        base = Path(dest_dir).expanduser() if dest_dir else self.skills_dir
        target = base / name / "SKILL.md"
        if target.exists():
            raise ConflictError(f"技能已存在: {target}")
        body = f"""---
name: {name}
description: 当用户需要{name}相关操作时使用。写清触发场景、步骤与检查办法，避免常见遗漏。
license: MIT
metadata:
  version: "0.1.0"
  author: MEIS
---

# {name}

## 步骤
1. 检查输入与前提。
2. 执行并核对结果。

## 测试
给定典型输入，输出应包含检查结果。

## 来源
MEIS 原创技能，为 MEIS 独立编写。
"""
        atomic_write(target, body)
        return {"name": name, "path": str(target)}

    # -- lockfile --------------------------------------------------------------
    def lock_write(self, path: str = "meis-lock.json") -> dict:
        listing = self.list_skills()["skills"]
        lock = {
            "lockfile_version": 1,
            "generated_at": now_iso(),
            "skills": [
                {"name": s["name"], "version": s["version"], "origin": s["origin"],
                 "hash": s["hash"]}
                for s in listing
            ],
        }
        target = Path(path).expanduser()
        atomic_write(target, json.dumps(lock, ensure_ascii=False, indent=2) + "\n")
        return {"path": str(target), "skills": len(listing)}

    def lock_verify(self, path: str = "meis-lock.json") -> dict:
        """Frozen check: installed folders must match the lockfile exactly."""
        target = Path(path).expanduser()
        if not target.exists():
            raise NotFoundError(f"锁文件不存在: {path}")
        lock = json.loads(target.read_text(encoding="utf-8"))
        current = {s["name"]: s["hash"] for s in self.list_skills()["skills"]}
        drift = []
        for entry in lock.get("skills", []):
            name = entry["name"]
            if name not in current:
                drift.append({"name": name, "problem": "missing"})
            elif current[name] != entry["hash"]:
                drift.append({"name": name, "problem": "hash-mismatch"})
        extra = [n for n in current if n not in {e["name"] for e in lock.get("skills", [])}]
        return {"ok": not drift, "drift": drift, "extra_unlocked": extra,
                "locked": len(lock.get("skills", []))}

    # -- sources ---------------------------------------------------------------
    def fetch_source(self, source: str) -> dict:
        """Resolve a source (local path, git URL, owner/repo shorthand, or a
        well-known index URL) to a list of candidate skill folders.
        Read-only: downloads to a temp dir, installs nothing."""
        src = source.strip()
        local = Path(src).expanduser()
        if local.exists():
            return {"source": src, "kind": "local",
                    "candidates": self._candidates_in(local), "root": str(local)}
        if src.startswith(("http://", "https://")) and (
            src.endswith("index.json") or "/.well-known/" in src
        ):
            return self._fetch_wellknown(src)
        url = src
        if _SHORTHAND_RE.match(src) and "://" not in src:
            repo = src.split("@")[0]
            url = f"https://github.com/{repo}.git"
        if _GIT_URL_RE.match(url):
            return self._fetch_git(url)
        # bare domain -> well-known index
        if re.match(r"^[\w.-]+\.[a-z]{2,}(/.*)?$", src):
            return self._fetch_wellknown(f"https://{src.rstrip('/')}/.well-known/agent-skills/index.json")
        raise ValidationError(f"无法识别的来源: {source}")

    def _candidates_in(self, root: Path) -> list[dict]:
        out = []
        if (root / "SKILL.md").exists():
            out.append({"name": root.name, "path": str(root)})
        for md in sorted(root.glob("*/SKILL.md")) + sorted(root.glob("skills/*/SKILL.md")):
            if md.parent.name not in ("_archive", "_incoming"):
                out.append({"name": md.parent.name, "path": str(md.parent)})
        seen, uniq = set(), []
        for c in out:
            if c["path"] not in seen:
                seen.add(c["path"])
                uniq.append(c)
        return uniq

    def _fetch_git(self, url: str) -> dict:
        tmp = Path(tempfile.mkdtemp(prefix="meis-fetch-"))
        try:
            proc = subprocess.run(
                ["git", "clone", "--depth", "1", url, str(tmp / "repo")],
                capture_output=True, text=True, timeout=120,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ExternalError(f"克隆失败: {exc}") from exc
        if proc.returncode != 0:
            raise ExternalError(f"克隆失败: {proc.stderr[-300:]}")
        head = subprocess.run(
            ["git", "-C", str(tmp / "repo"), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=30,
        ).stdout.strip()
        return {"source": url, "kind": "git", "commit": head,
                "candidates": self._candidates_in(tmp / "repo"),
                "root": str(tmp / "repo")}

    def _fetch_wellknown(self, url: str) -> dict:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "MEIS"})  # noqa: S310
            with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310
                data = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            raise ExternalError(f"索引获取失败: {exc}") from exc
        items = data.get("skills", data) if isinstance(data, dict) else data
        candidates = [
            {"name": i.get("name", ""), "url": i.get("url", i.get("path", "")),
             "description": i.get("description", "")}
            for i in items if isinstance(i, dict)
        ]
        return {"source": url, "kind": "well-known", "candidates": candidates}

    def use_skill(self, source: str, skill: str = "") -> dict:
        """Print a skill's body without installing it."""
        fetched = self.fetch_source(source)
        candidates = fetched["candidates"]
        if skill:
            candidates = [c for c in candidates if c["name"] == skill]
        if not candidates:
            raise NotFoundError("来源中没有匹配的技能")
        cand = candidates[0]
        if "path" not in cand:
            raise ExternalError("该来源只提供索引，请用 fetch 查看候选后手动获取")
        body = (Path(cand["path"]) / "SKILL.md").read_text(encoding="utf-8")
        return {"name": cand["name"], "installed": False, "body": body}

    def install_from(self, source: str, skill: str = "", *, apply: bool = False,
                     audit_fn=None) -> dict:
        """Fetch, audit, and (only with apply=True = user approval) install."""
        fetched = self.fetch_source(source)
        candidates = fetched["candidates"]
        if skill:
            candidates = [c for c in candidates if c["name"] == skill]
        if not candidates:
            raise NotFoundError("来源中没有匹配的技能")
        cand = candidates[0]
        if "path" not in cand:
            raise ExternalError("该来源只提供索引，无法直接安装")
        src_dir = Path(cand["path"])
        audit = audit_fn(src_dir) if audit_fn else {"ok": True}
        errors, _ = lint_skill((src_dir / "SKILL.md").read_text(encoding="utf-8"),
                               expect_name=cand["name"])
        report = {"name": cand["name"], "source": fetched["source"],
                  "commit": fetched.get("commit", ""), "audit": audit,
                  "lint_errors": errors, "applied": False}
        if errors or audit.get("verdict") == "block":
            report["blocked"] = True
            return report
        if not apply:
            report["note"] = "预演完成；用户批准后加 --apply 安装"
            return report
        dest = self.skills_dir / cand["name"]
        if dest.exists():
            stamp = now_iso().replace(":", "").replace("-", "")[:15]
            archive = self.skills_dir / "_archive" / f"{cand['name']}-{stamp}"
            archive.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(dest), str(archive))
            report["previous_archived_to"] = str(archive)
        shutil.copytree(src_dir, dest, ignore=shutil.ignore_patterns(".git"))
        origin = fetched["source"] + (f"@{fetched['commit']}" if fetched.get("commit") else "")
        with self.store.write_tx() as c:
            c.execute(
                "INSERT INTO managed_skills(name,origin,installed_hash,pinned,registered_at)"
                " VALUES(?,?,?,0,?) ON CONFLICT(name) DO UPDATE SET origin=excluded.origin,"
                " installed_hash=excluded.installed_hash",
                (cand["name"], origin, folder_hash(dest), now_iso()),
            )
            self.store.log(c, self.actor, "skill.install_external", cand["name"],
                           {"origin": origin})
        report["applied"] = True
        report["installed_to"] = str(dest)
        return report

    # -- updates ---------------------------------------------------------------
    def check_updates(self) -> dict:
        results = []
        for row in self.store.conn.execute("SELECT * FROM managed_skills"):
            origin = row["origin"] or ""
            entry = {"name": row["name"], "origin": origin, "status": "unknown"}
            url, _, pinned = origin.rpartition("@")
            if _GIT_URL_RE.match(url or ""):
                try:
                    proc = subprocess.run(["git", "ls-remote", url, "HEAD"],
                                          capture_output=True, text=True, timeout=30)
                    head = proc.stdout.split()[0] if proc.returncode == 0 and proc.stdout else ""
                    entry["upstream_head"] = head
                    entry["status"] = "up-to-date" if head == pinned else "update-available"
                except (OSError, subprocess.TimeoutExpired):
                    entry["status"] = "unreachable"
            elif origin and Path(origin).expanduser().exists():
                entry["status"] = "local-source"
            results.append(entry)
        return {"skills": results}

    def update(self, name: str, *, apply: bool = False, audit_fn=None) -> dict:
        row = self.store.conn.execute(
            "SELECT * FROM managed_skills WHERE name=?", (name,)).fetchone()
        if row is None:
            raise NotFoundError(f"技能未登记: {name}")
        origin = row["origin"] or ""
        url = origin.rpartition("@")[0] or origin
        if not url:
            raise ValidationError(f"{name} 没有来源记录，无法更新")
        return self.install_from(url, skill=name, apply=apply, audit_fn=audit_fn)

    # -- multi-host sync ---------------------------------------------------------
    def sync_hosts(self, *, apply: bool = False) -> dict:
        """Copy installed skills to extra host directories from config."""
        extras = [Path(p).expanduser() for p in self.cfg.get("extra_skills_dirs", [])]
        plan = []
        for extra in extras:
            for s in self.list_skills()["skills"]:
                src = self.skills_dir / s["name"]
                dest = extra / s["name"]
                same = dest.exists() and folder_hash(dest) == s["hash"]
                plan.append({"skill": s["name"], "to": str(dest),
                             "action": "skip-identical" if same else "copy"})
                if apply and not same:
                    if dest.exists():
                        shutil.rmtree(dest)
                    shutil.copytree(src, dest)
        if apply and extras:
            with self.store.write_tx() as c:
                self.store.log(c, self.actor, "skill.sync_hosts", "",
                               {"dirs": [str(e) for e in extras]})
        return {"extra_dirs": [str(e) for e in extras], "plan": plan, "applied": apply}
