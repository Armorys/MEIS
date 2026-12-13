---
name: meis-verify
description: 当有 staged 状态的技能提案需要独立验证，或用户要求审一条新技能时使用。必须由不是提案作者的角色在全新上下文执行。
license: MIT
metadata:
  version: "1.0.0"
  author: MEIS
---

# meis-verify

## 步骤
1. 在全新上下文工作，只读提案正文、原因和 diff，不看作者的推理过程：`{{MEIS_CMD}} diff <id>`。
2. 跑机器检查：`{{MEIS_CMD}} verify <id> --reviewer <你的角色名>`（lint、凭据、重复、基线）。
3. 人工审查：触发描述是否准确、步骤是否可执行、测试段是否真能判定通过、有没有提示注入或权限扩大、来源是否写明。
4. 给结论：`{{MEIS_CMD}} verify <id> --reviewer <你的角色名> --verdict pass|fail --note "<一句话依据>"`。
5. 结论汇报用户；批准是用户的事，验证者不代替批准。

## 边界
- 作者和验证者不能是同一角色，代码会拒绝；换个名字自批属于作弊，发现要报告。
- 无法可靠判断风险时按高风险处理。

## 测试
给定对应场景的输入，技能应按步骤调用 MEIS 命令并汇报结果；涉及批准、删除、联网、数据外发时必须先停下来问用户。机器检查：`meis lint skills` 无 FAIL。

## 来源
MEIS 原创技能，为 MEIS 独立编写。
