---
name: meis-curator
description: 当用户说整理技能、清理记忆，或定期整理任务触发时使用。只归档不删除，删除前给清单等确认。
license: MIT
metadata:
  version: "1.0.0"
  author: MEIS
---

# meis-curator

## 步骤
1. 看状态：`{{MEIS_CMD}} stats`、`{{MEIS_CMD}} doctor`、`{{MEIS_CMD}} mem lifecycle`。
2. 预演归档：`{{MEIS_CMD}} curate --days 30`（默认只预演，且只看 MEIS 登记管理的技能）。清单给用户看。
3. 用户同意后加 `--apply`。技能移入 `_archive/`，随时能搬回来。想永不归档的技能加 `pinned: true` 或 `{{MEIS_CMD}} register <name> --pinned`。
4. 记忆整理：找重复、过期、被取代条目，用取代链合并；进垃圾桶 `mem trash`，留观期满且用户确认后才 `mem purge`。
5. 最后 `{{MEIS_CMD}} ledger --limit 20`，把本次改动列给用户。

## 边界
- 非 MEIS 管理的技能默认不碰；纳入需用户明确同意并加 `--all --confirm-all`。
- 使用计数是手动记录、可能不完整，不能只凭低计数归档重要技能。

## 测试
给定对应场景的输入，技能应按步骤调用 MEIS 命令并汇报结果；涉及批准、删除、联网、数据外发时必须先停下来问用户。机器检查：`meis lint skills` 无 FAIL。

## 来源
MEIS 原创技能，为 MEIS 独立编写。

## 失效判断（有据才判）

- **硬信号**（期限已到、新事实、用户表态、实测推翻）→ `meis mem observe`
  标记留观（默认 7 天，不再按它办事，可被新证据推翻恢复）。
- **软信号**（长期未提、感觉旧了）→ `meis mem pending` 进待核清单，不动原文；
  用户确认即硬证据：失效转留观、记错进垃圾桶、仍有效保留且不再重复报。
- **无效记忆**（记错、重复、从未成立、被新值取代的旧值）→ 直接进垃圾桶，不留观。
- 留观期满移入垃圾桶；垃圾桶满保留期后，`meis mem lifecycle` 输出删除清单
  （条目、标记日期、已失效天数、原因），经用户确认才 purge；没回复下次再报。
- 冲突判定：新者暂定现行，旧者留观；同日矛盾或日期不详进待核请用户裁决。
- 整理后 `meis mem audit` 对账：总数、分类计数、FTS 同步、未知场景。
- 新大类治理：同类累积满 5 条才成类，上限 12 个，`meis scene add` 登记。
