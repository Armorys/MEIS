# 安装协议（给执行安装的 AI 看）

目标：装好 MEIS，且不丢用户原有的任何东西。难的判断你来做，只把
“方案行不行”留给用户。

## 第 1 步：备份（默认做，不用问）
运行安装器会自动备份 `AGENTS.md`、`MEMORY.md`、`memory/scenes/`、
技能目录，并生成带校验和的 `MANIFEST.json`。备份位置在汇报时告诉用户。

## 第 2 步：排查
```bash
python3 --version            # 需要 3.10+
meis doctor                  # 只读检查，不创建任何文件
meis install-host --host ~ --repo <MEIS仓库> --dry-run   # 看计划
```
列出：已有 AGENTS.md/MEMORY.md、同名技能、现有技能数量、FTS5 是否可用。

## 第 3 步：拟方案
- AGENTS.md / MEMORY.md：安装器用标记段合并，保留用户原有规则；冲突列出来让用户选。
- 同名技能：默认保留用户版本，MEIS 版放 `_incoming/` 供对照，绝不覆盖。
- 数据外发：默认不启用。用户明确同意才可外发，并说明范围与费用。
- 把计划做成短表给用户，问一句“行吗”。用户说行才继续。

## 第 4 步：执行并自检
```bash
meis install-host --host ~ --repo <MEIS仓库>
meis doctor                  # 必须全 ok（FTS5 缺失时说明降级）
meis mem add --scene 信息 --text "MEIS 安装冒烟测试" && meis mem search "冒烟"
meis mem undo <id>           # 撤销冒烟条目
python3 -m pytest            # 在仓库目录跑，全部通过
meis lint skills             # 无 FAIL
```

## 升级
```bash
meis backup ~/meis-backup-before-upgrade.db
# 更新仓库后重跑 install-host（幂等：标记段替换、技能冲突保留用户版）
meis doctor
```
旧版 v0.1 数据库会自动迁移（迁移前自动备份原库）。

## 卸载
```bash
meis uninstall-host --host ~ --repo <MEIS仓库>              # 保留数据与用户改过的技能
meis uninstall-host --host ~ --repo <MEIS仓库> --purge-data --confirm PURGE-MEIS-DATA
```

## 第 5 步：汇报
列清单：装了什么、合并了什么、跳过了什么、备份在哪、怎么退回。
