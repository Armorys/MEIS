"""User configuration: policy switches stored as JSON in MEIS_HOME/config.json."""

from __future__ import annotations

import json
import os
from pathlib import Path

from .db import atomic_write, default_home
from .errors import ValidationError

DEFAULT_SCENES = ["用户", "规矩", "方法", "信息", "事项", "决策", "收藏"]

DEFAULTS: dict = {
    "scenes": DEFAULT_SCENES,
    # When true, approve/install require a host approval receipt id. MEIS
    # records it; only the host can prove a human actually confirmed.
    "require_host_approval": False,
    "proposal_ttl_days": 14,
    "trash_retention_days": 30,
    "observation_days": 7,
    "summary_budget_chars": 2200,  # injected-summary budget, full store never truncated
    "mirror_dir": "",  # plain-text scene mirror, auto-synced when set
    "extra_skills_dirs": [],  # additional host skill directories for sync-hosts
}


def config_path() -> Path:
    env = os.environ.get("MEIS_CONFIG")
    return Path(env).expanduser() if env else default_home() / "config.json"


def load_config() -> dict:
    cfg = json.loads(json.dumps(DEFAULTS))
    path = config_path()
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValidationError(f"配置文件损坏: {path} ({exc})") from exc
        if not isinstance(data, dict):
            raise ValidationError(f"配置文件必须是 JSON 对象: {path}")
        for key, value in data.items():
            if key in DEFAULTS:
                cfg[key] = value
    return cfg


def save_config(cfg: dict) -> Path:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", mode=0o600)
    return path
