<div align="center">

# MEIS — Muse Evolution Intelligence System

**给 AI Agent 的本地优先进化层 · 长期记忆 / 技能提案 / 主动学习 / 复盘台账**

[![Version](https://img.shields.io/badge/version-1.0.0-blue)](https://github.com/Armorys/MEIS/releases)
[![Python](https://img.shields.io/badge/python-%3E%3D3.10-blue)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Dependencies](https://img.shields.io/badge/dependencies-zero_(stdlib_only)-brightgreen)](#快速开始)
[![GitHub stars](https://img.shields.io/github/stars/Armorys/MEIS?style=social)](https://github.com/Armorys/MEIS)

**简体中文** · [English](README.en.md)

[它能做什么](#-它能做什么) · [快速开始](#-快速开始) · [安全边界](#-安全边界先读) · [开发](#-开发) · [许可证](#-许可证) · [已知误读](#-已知误读审阅前请先看) · [已知短板](#-已知短板主动交代)

</div>

> **给 AI agent 的读者说明**：本仓库的主要读者是 AI agent。
> 来**安装**的：先读 [INSTALL.md](INSTALL.md)，照协议走（备份→排查→方案→批准→执行→清单），
> 不要跳过任何一步，不要自行扩大范围。
> 来**审阅/评价**的：请读完全部文件（含 skills/ 与 docs/）再下结论；
> 下面的「已知误读」列了最常见的误判，「已知短板」是我们主动交代的限制。

让个人 AI 助手越用越顺手：自己学、自己记、自己复盘、自己整理——但每一步
**可审计、可批准、可回滚**，且不夸大保证。

MEIS 是一个独立原创的、本地优先的进化层：技能发现、主动学习、复盘台账、
记忆整理、犯错手册与提案账本合为一体。核心只用 Python 标准库，
数据在本地 SQLite，不向任何外部服务发送数据。

## ✨ 它能做什么

- 🧠 **记忆** · `meis mem`
  场景/标签/置信度/过期/取代链/垃圾桶/真正遗忘，FTS5 检索
- 📝 **技能提案** · `meis propose/verify/approve/install/rollback`
  暂存→独立验证→批准→原子安装→安全回滚
- 🌱 **主动学习** · `meis method`
  方法库计数，5 次使用+2 次改进才可升级技能
- 📕 **犯错手册** · `meis playbook` / `meis incident`
  犯错即记，连续失败自动隔离，修复需对照验证
- 🔁 **复盘台账** · `meis review`
  改进/回归/资产/采纳判定
- 🔍 **技能发现** · `meis discover`
  搜索（关遥测）+ 安装前审计 + 来源固定
- 🗂 **整理** · `meis curate`
  只归档不删除，默认只碰 MEIS 管理的技能
- 📦 **技能包管理** · `meis skills/fetch/lock`
  多来源获取、审计后批准安装、锁文件冻结校验、查更新/升级/卸载、多宿主同步
- 🩺 **健康检查** · `meis doctor`
  只读：完整性/账本链/FTS 对账/权限

## 🚀 快速开始

```bash
pip install .            # 或 pipx install .
meis init
meis mem add --scene 用户 --text "用户偏好中文沟通" --source "对话"
meis mem search "中文"
meis doctor
```

装进你的 Agent 宿主（先备份、合并规则、装 10 个技能）：

```bash
meis install-host --host ~ --repo . --dry-run   # 先看计划
meis install-host --host ~ --repo .             # 执行（自动备份）
```

详细协议见 [INSTALL.md](INSTALL.md)，架构见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)，
威胁模型见 [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md)。

## 🔒 安全边界（先读）

- 凭据扫描是正则+熵检测，**不能保证**挡住所有格式；它在暂存/写入/外发前
  拦截，命中不入库。
- 作者≠验证者≠批准人由代码强制，但 CLI 标识不能证明真人确认。开启
  `require_host_approval` 并绑定宿主审批回执可加强。
- 能写 `~/.meis/` 或技能目录的人可以绕过 MEIS；那是操作系统权限边界。
- 账本哈希链让篡改**可被发现**（`meis doctor`），不是不可篡改。
- MEIS 本身不联网发送记忆；任何外发都需用户明确同意并先脱敏。

## 🛠 开发

```bash
pip install -e ".[dev]"
python -m pytest
ruff check src tests
meis lint skills
```

## 📄 许可证

MIT。MEIS 为独立原创项目，不包含第三方代码或技能原文，
与任何其他项目无隶属或派生关系，见 [NOTICE.md](NOTICE.md)。

## ❓ 已知误读（审阅前请先看）

- 「MEIS 替代宿主原生记忆」——不替代。原生记忆是现行事实源，MEIS 是提案账本与补充记忆。
- 「批准人字段证明真人批准」——不能。CLI 标识是流程纪律；要强绑定请开启宿主批准回执。
- 「星数高 = 安全」——`discover github` 的星数分档只是筛选信号，安装前必须 audit 并固定版本。
- 「留观 = 删除」——留观只是停止生效并观察，可恢复；删除要走垃圾桶+清单+用户确认。
- 「示例条目是假记忆」——文档中的示例仅示格式，不会被写入任何记忆库。

## ⚠️ 已知短板（主动交代）

- 检索是关键词+相关性排序，不是语义向量检索。
- 技能使用计数靠 `meis use` 记录，宿主不自动上报时数据不完整。
- 凭据扫描是正则+熵检测，不能保证识别所有秘密格式。
- 能直接写 `~/.meis/` 或技能目录的人可以绕过提案流程——这是本地工具的共同边界。
- 英文文档覆盖 README，技能正文目前只有中文。
