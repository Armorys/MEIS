# 示例：一次学习复盘（虚构）

场景：部署时两次先重启后迁移，导致服务短暂不可用。

1. 复盘发现教训：部署顺序应为迁移 → 重启。
2. 共存检查：已有技能 `deploy-checklist` 覆盖部署，先 patch 它，不新建。
3. 提案暂存：`meis propose patch deploy-checklist/SKILL.md ...`
4. 独立验证：验证者非作者，`meis verify <id> --verdict verified --confidence 4 --note "对照两次事故日志核对"`。
5. 用户批准后安装；下次部署按新顺序执行且无事故，教训落地。
