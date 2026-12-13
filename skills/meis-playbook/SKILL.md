---
name: meis-playbook
description: 当犯错、返工、或同类问题再次出现时使用。犯错即记，蒸馏成可复用手册；手册失败先隔离，修复需重放与对照验证。
license: MIT
metadata:
  version: "1.0.0"
  author: MEIS
---

# meis-playbook

## 步骤
1. 犯错即记：`{{MEIS_CMD}} incident add "<一句话事故>" --cause "<根因>"`。只记通用教训，不记客户原文与业务明细。
2. 蒸馏手册：`{{MEIS_CMD}} playbook add <name> --trigger "<何时用>" --steps "<步骤>" --verify "<怎样算成功>"`。没有验收证据不蒸馏。
3. 遇到同类问题先召回：`{{MEIS_CMD}} playbook recall "<问题>"`，按手册做，记录结果 `playbook pass|fail <name>`。
4. 手册连续失败 2 次自动隔离，不再推荐。修复必须重放原场景通过、且对照组（不用手册）也验证：`{{MEIS_CMD}} playbook repair <name> --steps "<新步骤>" --replay-passed --control-passed`。

## 边界
- 手册是经验不是命令；与用户当前指令冲突时以用户为准。
- 隔离中的手册不要绕过流程强行使用。

## 测试
给定对应场景的输入，技能应按步骤调用 MEIS 命令并汇报结果；涉及批准、删除、联网、数据外发时必须先停下来问用户。机器检查：`meis lint skills` 无 FAIL。

## 来源
MEIS 原创技能，为 MEIS 独立编写。
