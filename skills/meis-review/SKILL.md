---
name: meis-review
description: 当任务完成、被用户纠正、返工或交付验收时使用。对照原始要求核对完成/未完成/未验证，记录改进、回归检查与资产，必要时发起技能提案。
license: MIT
metadata:
  version: "1.0.0"
  author: MEIS
---

# meis-review

## 步骤
1. 对照用户最后确认的范围，逐项列出：已完成、未完成、未验证。没验证的不许写成完成。
2. 发现缺项就继续做，不降低标准蒙混过关；做不到要说明卡在哪、试过什么。
3. 记录台账：`{{MEIS_CMD}} review improvement "<标题>" --detail "<细节>"`；防回归的检查 `{{MEIS_CMD}} review regression-add "<名称>" --command "<命令>"`，跑完 `review regression-record`。
4. 新机制先小范围试行，登记判定日期：`{{MEIS_CMD}} review adoption "<名称>" --phase "<阶段>" --judge-at <日期>`，到期用 `review judge` 判定去留。
5. 经验值得沉淀为技能时，走提案：`{{MEIS_CMD}} propose --kind patch|create --target <name>/SKILL.md --file <tmp> --author <你的角色名> --reason "<依据>"`，然后交给 meis-verify，自己不能验证自己的提案。

## 边界
- 复盘不自动扩大权限、不自动安装技能。
- 一次复盘最多沉淀少量条目，避免把偶然事件批量写成规则。

## 测试
给定对应场景的输入，技能应按步骤调用 MEIS 命令并汇报结果；涉及批准、删除、联网、数据外发时必须先停下来问用户。机器检查：`meis lint skills` 无 FAIL。

## 来源
MEIS 原创技能，为 MEIS 独立编写。
