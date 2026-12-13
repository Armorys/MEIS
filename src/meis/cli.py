"""MEIS command line interface. Every command supports --json."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import __version__
from .config import load_config, save_config
from .db import Store, default_skills_dir
from .errors import MeisError, ValidationError
from .installer import Installer
from .memory import Memory
from .ops import Ops
from .proposals import Proposals
from .security import redact, scan_secrets
from .skills_pm import SkillPM
from .text import lint_skill


def _actor(args) -> str:
    return getattr(args, "actor", "") or os.environ.get("MEIS_ACTOR", "")


def _store(args, create: bool = True) -> Store:
    return Store(Path(args.db) if getattr(args, "db", None) else None, create=create)


def _skills_dir(args) -> Path:
    return Path(args.skills).expanduser() if getattr(args, "skills", None) else default_skills_dir()


def _emit(args, data, human: str | None = None) -> int:
    if getattr(args, "json", False):
        print(json.dumps(data, ensure_ascii=False, indent=2, default=str))
    elif human is not None:
        print(human)
    elif isinstance(data, (dict, list)):
        print(json.dumps(data, ensure_ascii=False, indent=2, default=str))
    else:
        print(data)
    return 0


def _read_body(args) -> str:
    if getattr(args, "file", None):
        path = Path(args.file)
        if not path.exists():
            raise ValidationError(f"文件不存在: {path}")
        return path.read_text(encoding="utf-8")
    if getattr(args, "stdin", False):
        return sys.stdin.read()
    raise ValidationError("需要 --file 或 --stdin 提供正文")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="meis", description="MEIS — Muse Evolution Intelligence System")
    p.add_argument("--version", action="version", version=f"meis {__version__}")
    p.add_argument("--db", help="数据库路径（默认 $MEIS_HOME/meis.db）")
    p.add_argument("--skills", help="技能目录（默认 $MEIS_SKILLS）")
    p.add_argument("--actor", default="", help="操作者标识（记入账本）")
    p.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="JSON 输出")
    sub = p.add_subparsers(dest="command", required=True)

    def add(name, **kw):
        sp = sub.add_parser(name, **kw)
        sp.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="JSON 输出")
        return sp

    add("init", help="初始化数据库与配置")
    add("doctor", help="只读健康检查")
    add("stats", help="统计")
    sp = add("backup", help="备份数据库")
    sp.add_argument("dest")
    sp = add("ledger", help="查看账本")
    sp.add_argument("--limit", type=int, default=30)
    sp = add("config", help="查看/设置配置")
    sp.add_argument("action", choices=["show", "set"])
    sp.add_argument("key", nargs="?")
    sp.add_argument("value", nargs="?")
    sp = add("redact", help="脱敏 stdin 文本")
    sp = add("lint", help="检查技能文件或目录")
    sp.add_argument("path")

    # memory
    mem = sub.add_parser("mem", help="记忆")
    mem.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    msub = mem.add_subparsers(dest="mem_command", required=True)
    sp = msub.add_parser("add")
    sp.add_argument("--scene", required=True)
    sp.add_argument("--text", required=True)
    sp.add_argument("--source", default="")
    sp.add_argument("--tag", action="append", default=[])
    sp.add_argument("--confidence", type=float, default=1.0)
    sp.add_argument("--supersedes", type=int)
    sp.add_argument("--expires-at")
    sp.add_argument("--allow-duplicate", action="store_true")
    sp.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    sp = msub.add_parser("search")
    sp.add_argument("query")
    sp.add_argument("--scene")
    sp.add_argument("--tag")
    sp.add_argument("--limit", type=int, default=5)
    sp.add_argument("--include-inactive", action="store_true")
    sp.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    for name in ("get", "history", "undo", "trash", "restore"):
        sp = msub.add_parser(name)
        sp.add_argument("id", type=int)
        sp.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    sp = msub.add_parser("purge")
    sp.add_argument("id", type=int)
    sp.add_argument("--confirm", required=True)
    sp.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    sp = msub.add_parser("export")
    sp.add_argument("--dir", required=True)
    sp.add_argument("--force", action="store_true")
    sp.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    sp = msub.add_parser("export-json")
    sp.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    sp = msub.add_parser("import-json")
    sp.add_argument("file")
    sp.add_argument("--apply", action="store_true")
    sp.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    sp = msub.add_parser("rebuild-fts")
    sp.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    sp = msub.add_parser("observe")
    sp.add_argument("id", type=int)
    sp.add_argument("--reason", required=True)
    sp.add_argument("--evidence", required=True)
    sp.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    sp = msub.add_parser("unobserve")
    sp.add_argument("id", type=int)
    sp.add_argument("--note", default="")
    sp.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    sp = msub.add_parser("pending")
    sp.add_argument("id", type=int)
    sp.add_argument("--doubt", required=True)
    sp.add_argument("--missing", default="")
    sp.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    sp = msub.add_parser("pending-list")
    sp.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    sp = msub.add_parser("pending-resolve")
    sp.add_argument("id", type=int)
    sp.add_argument("--verdict", choices=["stale", "valid", "invalid"], required=True)
    sp.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    sp = msub.add_parser("budget")
    sp.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    sp = msub.add_parser("audit")
    sp.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    sp = msub.add_parser("import-list")
    sp.add_argument("file")
    sp.add_argument("--apply", action="store_true")
    sp.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    sp = msub.add_parser("lifecycle")
    sp.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    # proposals
    sp = add("propose", help="暂存技能提案")
    sp.add_argument("--kind", choices=["create", "patch"], required=True)
    sp.add_argument("--target", required=True)
    sp.add_argument("--file")
    sp.add_argument("--stdin", action="store_true")
    sp.add_argument("--author", required=True)
    sp.add_argument("--reason", default="")
    sp.add_argument("--title", default="")
    sp.add_argument("--supersedes", type=int)
    sp = add("verify", help="验证提案")
    sp.add_argument("id", type=int)
    sp.add_argument("--reviewer", required=True)
    sp.add_argument("--verdict", choices=["pass", "fail", "verified", "rejected"])
    sp.add_argument("--confidence", type=int, default=-1)
    sp.add_argument("--note", default="")
    sp = add("approve", help="批准提案")
    sp.add_argument("ids", type=int, nargs="+")
    sp.add_argument("--by", required=True)
    sp.add_argument("--receipt", default="")
    sp.add_argument("--batch", action="store_true")
    sp = add("install", help="安装已批准提案")
    sp.add_argument("id", type=int)
    sp = add("rollback", help="回滚已安装提案")
    sp.add_argument("id", type=int)
    sp.add_argument("--force", action="store_true")
    sp = add("withdraw", help="撤回提案")
    sp.add_argument("id", type=int)
    sp = add("diff", help="查看提案 diff")
    sp.add_argument("id", type=int)
    sp = add("proposals", help="列出提案")
    sp.add_argument("--status")
    sp.add_argument("--limit", type=int, default=20)

    # methods / playbooks / incidents
    sp = add("method", help="主动学习方法库")
    sp.add_argument("action", choices=["add", "list", "use", "improvement", "failure", "approve"])
    sp.add_argument("name", nargs="?")
    sp.add_argument("--summary", default="")
    sp.add_argument("--source", default="")
    sp.add_argument("--by", default="")
    sp = add("playbook", help="犯错手册")
    sp.add_argument("action", choices=["add", "recall", "pass", "fail", "repair", "list"])
    sp.add_argument("name", nargs="?")
    sp.add_argument("--trigger", default="")
    sp.add_argument("--steps", default="")
    sp.add_argument("--verify", default="")
    sp.add_argument("--replay-passed", action="store_true")
    sp.add_argument("--control-passed", action="store_true")
    sp = add("incident", help="记录事故")
    sp.add_argument("summary")
    sp.add_argument("--cause", default="")
    sp.add_argument("--playbook", default="")

    # review
    sp = add("review", help="复盘台账")
    sp.add_argument(
        "action",
        choices=[
            "summary",
            "improvement",
            "regression-add",
            "regression-record",
            "asset",
            "adoption",
            "judge",
        ],
    )
    sp.add_argument("name", nargs="?")
    sp.add_argument("--detail", default="")
    sp.add_argument("--command", dest="regression_command", default="")
    sp.add_argument("--result", default="")
    sp.add_argument("--kind", default="")
    sp.add_argument("--location", default="")
    sp.add_argument("--owner", default="")
    sp.add_argument("--phase", default="")
    sp.add_argument("--judge-at", default="")
    sp.add_argument("--verdict", default="")

    # curation / discovery
    sp = add("use", help="记录技能使用")
    sp.add_argument("skill")
    sp.add_argument("--outcome", default="")
    sp = add("register", help="登记受管理技能")
    sp.add_argument("name")
    sp.add_argument("--origin", default="manual")
    sp.add_argument("--pinned", action="store_true")
    sp = add("curate", help="预演/执行技能归档")
    sp.add_argument("--days", type=int, default=30)
    sp.add_argument("--apply", action="store_true")
    sp.add_argument("--all", action="store_true")
    sp.add_argument("--confirm-all", action="store_true")
    sp = add("discover", help="技能发现与审计")
    sp.add_argument("action", choices=["search", "audit", "github"])
    sp.add_argument("query")

    sp = add("pending", help="用户不在线时的待确认队列")
    sp.add_argument("action", choices=["add", "list", "resolve"])
    sp.add_argument("name", nargs="?")
    sp.add_argument("--detail", default="")
    sp.add_argument("--recommendation", default="")
    sp.add_argument("--verdict", choices=["approved", "rejected"], default="approved")
    sp = add("scene", help="记忆大类治理")
    sp.add_argument("action", choices=["list", "add"])
    sp.add_argument("name", nargs="?")
    sp.add_argument("--evidence-count", type=int, default=0)
    sp.add_argument("--preset", action="store_true")

    sp = add("audit-library", help="基线审计已有技能库")
    sp = add("pin", help="锁定技能不被整理归档")
    sp.add_argument("name")
    sp.add_argument("--unpin", action="store_true")
    sp = add("journey", help="学习时间线")
    sp.add_argument("--limit", type=int, default=100)
    sp = add("catalog", help="离线技能目录检索")
    sp.add_argument("index")
    sp.add_argument("query", nargs="?", default="")
    sp.add_argument("--category", default="")
    sp = add("sources", help="来源新鲜度检查")
    sp.add_argument("registry")
    sp.add_argument("--fetch", action="store_true")

    sp = add("skills", help="已装技能管理")
    sp.add_argument("action", choices=["list", "remove", "check-updates", "update"])
    sp.add_argument("name", nargs="?")
    sp.add_argument("--apply", action="store_true")
    sp = add("init-skill", help="生成技能模板")
    sp.add_argument("name")
    sp.add_argument("--dir", default="")
    sp = add("lock", help="技能锁文件")
    sp.add_argument("action", choices=["write", "verify"])
    sp.add_argument("--path", default="meis-lock.json")
    sp = add("fetch", help="从来源获取技能（审计后批准安装）")
    sp.add_argument("source")
    sp.add_argument("--skill", default="")
    sp.add_argument("--apply", action="store_true")
    sp = add("use-skill", help="免安装试用：打印技能正文")
    sp.add_argument("source")
    sp.add_argument("--skill", default="")
    sp = add("sync-hosts", help="同步技能到额外宿主目录")
    sp.add_argument("--apply", action="store_true")

    # host install
    sp = add("install-host", help="把 MEIS 装进宿主（先备份）")
    sp.add_argument("--host", required=True)
    sp.add_argument("--repo", default=".")
    sp.add_argument("--cmd", default="meis")
    sp.add_argument("--dry-run", action="store_true")
    sp.add_argument("--backup-dir")
    sp.add_argument("--verify-only", action="store_true", help="只装 meis-verify 一个技能")
    sp = add("uninstall-host", help="卸载 MEIS（保留数据，除非 --purge-data）")
    sp.add_argument("--host", required=True)
    sp.add_argument("--repo", default=".")
    sp.add_argument("--purge-data", action="store_true")
    sp.add_argument("--confirm", default="")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "json"):
        args.json = False
    # --json may appear before or after subcommand; argparse keeps the last.
    try:
        return _dispatch(args)
    except MeisError as exc:
        if getattr(args, "json", False):
            print(
                json.dumps({"error": exc.code, "message": exc.message}, ensure_ascii=False),
                file=sys.stderr,
            )
        else:
            print(f"ERROR[{exc.code}]: {exc.message}", file=sys.stderr)
        return exc.exit_code
    except BrokenPipeError:
        return 0


def _dispatch(args) -> int:
    cmd = args.command
    actor = _actor(args)

    if cmd == "redact":
        text = sys.stdin.read()
        findings = scan_secrets(text)
        if args.json:
            return _emit(args, {"redacted": redact(text), "findings": [f.as_dict() for f in findings]})
        print(redact(text), end="" if text.endswith("\n") else "\n")
        return 0
    if cmd == "lint":
        path = Path(args.path)
        if not path.exists():
            raise ValidationError(f"路径不存在: {path}")
        files = sorted(path.glob("*/SKILL.md")) if path.is_dir() else [path]
        if path.is_dir() and (path / "SKILL.md").exists():
            files = [path / "SKILL.md"]
        if not files:
            raise ValidationError(f"{path} 下没有 SKILL.md")
        results, failed = [], 0
        for f in files:
            try:
                text = f.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                results.append({"file": str(f), "errors": ["不是合法 UTF-8"], "warnings": []})
                failed += 1
                continue
            errors, warnings = lint_skill(text, expect_name=f.parent.name)
            results.append({"file": str(f), "errors": errors, "warnings": warnings})
            failed += bool(errors)
        human = "\n".join(
            f"{'FAIL' if r['errors'] else 'ok  '} {r['file']}"
            + "".join(f"\n     ! {w}" for w in r["warnings"])
            + "".join(f"\n     x {e}" for e in r["errors"])
            for r in results
        )
        _emit(args, {"results": results, "failed": failed}, human)
        return 1 if failed else 0
    if cmd == "config":
        cfg = load_config()
        if args.action == "show":
            return _emit(args, cfg)
        if not args.key or args.value is None:
            raise ValidationError("config set 需要 key 和 value")
        value: object = args.value
        if args.value.lower() in ("true", "false"):
            value = args.value.lower() == "true"
        elif args.value.isdigit():
            value = int(args.value)
        if "." in args.key:
            head, tail = args.key.split(".", 1)
            if not isinstance(cfg.get(head), dict):
                raise ValidationError(f"未知配置段: {head}")
            cfg[head][tail] = value
        else:
            cfg[args.key] = value
        path = save_config(cfg)
        return _emit(args, {"saved": str(path), "config": cfg})

    if cmd == "doctor":
        store = _store(args, create=False)
        try:
            result = Ops(store, actor, _skills_dir(args)).doctor()
        finally:
            store.close()
        human = "\n".join(f"{'ok  ' if c['ok'] else 'FAIL'} {c['name']}: {c['detail']}" for c in result["checks"])
        _emit(args, result, human)
        return 0 if result["ok"] else 1

    store = _store(args)
    try:
        mem = Memory(store, actor)
        props = Proposals(store, actor, _skills_dir(args))
        ops = Ops(store, actor, _skills_dir(args))

        if cmd == "init":
            cfg = load_config()
            save_config(cfg)
            return _emit(
                args,
                {
                    "db": str(store.db_path),
                    "skills_dir": str(_skills_dir(args)),
                    "scenes": cfg["scenes"],
                },
                f"MEIS 已初始化: {store.db_path}",
            )
        if cmd == "stats":
            return _emit(args, ops.stats())
        if cmd == "backup":
            return _emit(args, ops.backup(Path(args.dest)))
        if cmd == "ledger":
            return _emit(args, ops.ledger_list(args.limit))

        if cmd == "mem":
            mc = args.mem_command
            if mc == "add":
                d = mem.add(
                    args.scene,
                    args.text,
                    source=args.source,
                    tags=args.tag,
                    confidence=args.confidence,
                    supersedes=args.supersedes,
                    expires_at=args.expires_at,
                    allow_duplicate=args.allow_duplicate,
                )
                return _emit(args, d, f"memory #{d['id']} [{d['scene']}] 已写入")
            if mc == "search":
                rows = mem.search(
                    args.query,
                    scene=args.scene,
                    tag=args.tag,
                    limit=args.limit,
                    include_inactive=args.include_inactive,
                )
                human = (
                    "\n".join(f"#{r['id']} [{r['scene']}] {r['text']}  ({r['created_at'][:10]})" for r in rows)
                    or "(无匹配)"
                )
                return _emit(args, rows, human)
            if mc == "get":
                return _emit(args, mem.get(args.id))
            if mc == "history":
                return _emit(args, mem.history(args.id))
            if mc == "undo":
                return _emit(args, mem.undo(args.id))
            if mc == "trash":
                return _emit(args, mem.trash(args.id))
            if mc == "restore":
                return _emit(args, mem.restore(args.id))
            if mc == "purge":
                return _emit(args, mem.purge(args.id, confirm=args.confirm))
            if mc == "export":
                return _emit(args, mem.export(Path(args.dir), force=args.force))
            if mc == "export-json":
                return _emit(args, mem.export_json())
            if mc == "import-json":
                data = json.loads(Path(args.file).read_text(encoding="utf-8"))
                if not isinstance(data, list):
                    raise ValidationError("导入文件必须是 JSON 数组")
                return _emit(args, mem.import_json(data, dry_run=not args.apply))
            if mc == "rebuild-fts":
                return _emit(args, mem.rebuild_fts())
            if mc == "lifecycle":
                return _emit(args, mem.lifecycle_report())
            if mc == "observe":
                return _emit(
                    args,
                    mem.mark_observed(args.id, reason=args.reason, evidence=args.evidence),
                )
            if mc == "unobserve":
                return _emit(args, mem.unmark(args.id, note=args.note))
            if mc == "pending":
                return _emit(args, mem.pending_review_add(args.id, args.doubt, args.missing))
            if mc == "pending-list":
                return _emit(args, mem.pending_review_list())
            if mc == "pending-resolve":
                return _emit(args, mem.pending_review_resolve(args.id, args.verdict))
            if mc == "budget":
                return _emit(args, mem.budget())
            if mc == "audit":
                return _emit(args, mem.audit())
            if mc == "import-list":
                raw = Path(args.file).read_text(encoding="utf-8")
                if args.file.endswith(".json"):
                    items = json.loads(raw)
                else:
                    items = [{"text": line.strip("- ").strip()} for line in raw.splitlines() if line.strip()]
                return _emit(args, mem.import_list(items, dry_run=not args.apply))

        if cmd == "propose":
            d = props.propose(
                args.kind,
                args.target,
                _read_body(args),
                author=args.author,
                reason=args.reason,
                title=args.title,
                supersedes_proposal=args.supersedes,
            )
            return _emit(
                args,
                {k: v for k, v in d.items() if k not in ("body", "backup_body")},
                f"proposal #{d['id']} 已暂存 (risk={d['risk']})",
            )
        if cmd == "verify":
            d = props.verify(
                args.id, reviewer=args.reviewer, verdict=args.verdict, note=args.note, confidence=args.confidence
            )
            return _emit(
                args,
                {k: v for k, v in d.items() if k not in ("body", "backup_body")},
                f"proposal #{d['id']} -> {d['status']}",
            )
        if cmd == "approve":
            if args.batch or len(args.ids) > 1:
                return _emit(args, props.approve_batch(args.ids, approver=args.by, receipt=args.receipt))
            d = props.approve(args.ids[0], approver=args.by, receipt=args.receipt)
            return _emit(args, {"id": d["id"], "status": d["status"]}, f"proposal #{d['id']} -> approved")
        if cmd == "install":
            d = props.install(args.id, actor=actor)
            return _emit(
                args,
                {"id": d["id"], "status": d["status"], "target": d["target"]},
                f"proposal #{d['id']} 已安装到 {d['target']}",
            )
        if cmd == "rollback":
            d = props.rollback(args.id, actor=actor, force=args.force)
            return _emit(args, {"id": d["id"], "status": d["status"]}, f"proposal #{d['id']} 已回滚")
        if cmd == "withdraw":
            d = props.withdraw(args.id, actor=actor)
            return _emit(args, {"id": d["id"], "status": d["status"]})
        if cmd == "diff":
            text = props.diff(args.id)
            return _emit(args, {"id": args.id, "diff": text}, text)
        if cmd == "proposals":
            return _emit(args, props.list(status=args.status, limit=args.limit))

        if cmd == "method":
            if args.action == "add":
                return _emit(args, ops.method_add(args.name or "", args.summary, source=args.source))
            if args.action == "list":
                return _emit(args, ops.method_list())
            if args.action == "approve":
                return _emit(args, ops.method_approve(args.name or "", approver=args.by))
            return _emit(args, ops.method_record(args.name or "", args.action))
        if cmd == "playbook":
            if args.action == "add":
                return _emit(
                    args,
                    ops.playbook_add(args.name or "", args.trigger, args.steps, verify=args.verify),
                )
            if args.action == "recall":
                return _emit(args, ops.playbook_recall(args.name or ""))
            if args.action == "list":
                rows = [dict(r) for r in store.conn.execute("SELECT * FROM playbooks ORDER BY id")]
                return _emit(args, rows)
            if args.action in ("pass", "fail"):
                return _emit(args, ops.playbook_result(args.name or "", args.action == "pass"))
            if args.action == "repair":
                return _emit(
                    args,
                    ops.playbook_repair(
                        args.name or "",
                        args.steps,
                        replay_passed=args.replay_passed,
                        control_passed=args.control_passed,
                    ),
                )
        if cmd == "incident":
            return _emit(args, ops.incident_add(args.summary, cause=args.cause, playbook=args.playbook))
        if cmd == "review":
            a = args.action
            if a == "summary":
                return _emit(args, ops.review_summary())
            if a == "improvement":
                return _emit(args, ops.improvement_add(args.name or "", args.detail))
            if a == "regression-add":
                return _emit(args, ops.regression_add(args.name or "", args.regression_command))
            if a == "regression-record":
                return _emit(args, ops.regression_record(args.name or "", args.result))
            if a == "asset":
                return _emit(args, ops.asset_add(args.name or "", args.kind, args.location, args.owner))
            if a == "adoption":
                return _emit(args, ops.adoption_add(args.name or "", args.phase, args.judge_at))
            if a == "judge":
                return _emit(args, ops.adoption_judge(args.name or "", args.verdict))
        if cmd == "use":
            return _emit(args, ops.use(args.skill, args.outcome))
        if cmd == "register":
            return _emit(args, ops.register_skill(args.name, origin=args.origin, pinned=args.pinned))
        if cmd == "curate":
            result = ops.curate(args.days, apply=args.apply, include_all=args.all, confirm_all=args.confirm_all)
            human_lines = [
                f"{'已归档' if args.apply else '[dry-run] 将归档'} {c['name']}（闲置 {c['idle_days']} 天）"
                for c in result["candidates"]
            ]
            human_lines.append(
                f"{len(result['candidates'])} 个技能超过 {args.days} 天未使用"
                + ("" if args.apply else "（加 --apply 执行，永不删除）")
            )
            if result["skipped_unmanaged"]:
                human_lines.append(
                    f"另有 {result['skipped_unmanaged']} 个非 MEIS 管理的技能未纳入（加 --all --confirm-all 才会纳入）"
                )
            return _emit(args, result, "\n".join(human_lines))
        if cmd == "discover":
            if args.action == "github":
                return _emit(args, ops.discover_github(args.query))
            if args.action == "search":
                result = ops.discover_search(args.query)
                return _emit(args, result, result["output"])
            return _emit(args, ops.audit_skill_dir(Path(args.query)))
        if cmd == "pending":
            if args.action == "add":
                return _emit(args, ops.pending_add(args.name or "", args.detail, args.recommendation))
            if args.action == "list":
                return _emit(args, ops.pending_list())
            return _emit(args, ops.pending_resolve(int(args.name or 0), args.verdict))
        if cmd == "scene":
            if args.action == "list":
                return _emit(args, ops.scene_list())
            return _emit(args, ops.scene_add(args.name or "", evidence_count=args.evidence_count, preset=args.preset))
        if cmd == "audit-library":
            return _emit(args, ops.audit_library())
        if cmd == "pin":
            return _emit(args, ops.pin(args.name, pinned=not args.unpin))
        if cmd == "journey":
            return _emit(args, ops.journey(args.limit))
        if cmd == "catalog":
            return _emit(args, ops.catalog_search(args.index, args.query, args.category))
        if cmd == "sources":
            return _emit(args, ops.sources_check(args.registry, fetch=args.fetch))
        if cmd in ("skills", "init-skill", "lock", "fetch", "use-skill", "sync-hosts"):
            pm = SkillPM(store, actor, _skills_dir(args))
            if cmd == "skills":
                if args.action == "list":
                    return _emit(args, pm.list_skills())
                if args.action == "remove":
                    return _emit(args, pm.remove(args.name or ""))
                if args.action == "check-updates":
                    return _emit(args, pm.check_updates())
                return _emit(args, pm.update(args.name or "", apply=args.apply,
                                             audit_fn=ops.audit_skill_dir))
            if cmd == "init-skill":
                return _emit(args, pm.init_skill(args.name, args.dir))
            if cmd == "lock":
                if args.action == "write":
                    return _emit(args, pm.lock_write(args.path))
                return _emit(args, pm.lock_verify(args.path))
            if cmd == "fetch":
                return _emit(args, pm.install_from(args.source, args.skill,
                                                   apply=args.apply,
                                                   audit_fn=ops.audit_skill_dir))
            if cmd == "use-skill":
                result = pm.use_skill(args.source, args.skill)
                return _emit(args, result, result["body"])
            return _emit(args, pm.sync_hosts(apply=args.apply))
        if cmd in ("install-host", "uninstall-host"):
            installer = Installer(
                Path(args.repo),
                Path(args.host),
                _skills_dir(args),
                meis_cmd=getattr(args, "cmd", "meis"),
                only=["meis-verify"] if getattr(args, "verify_only", False) else None,
            )
            if cmd == "install-host":
                if args.dry_run:
                    return _emit(args, installer.plan())
                return _emit(
                    args,
                    installer.apply(store, backup_dir=Path(args.backup_dir) if args.backup_dir else None),
                )
            return _emit(args, installer.uninstall(store, purge_data=args.purge_data, confirm=args.confirm))
        raise ValidationError(f"未知命令: {cmd}")
    finally:
        store.close()
