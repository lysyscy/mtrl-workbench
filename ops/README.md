# 运维脚本入口

详细运行、部署、服务账号、备份与恢复流程见 `docs/guides/deployment.md` 与 `docs/guides/database-backup.md`。本表仅记高频主入口与授权边界，不作目录穷举清单；完整文件以 `ops/` 目录为准，具体参数与副作用以各脚本头部说明或 `--help` 为准。

| 场景 | 高频主入口 |
|---|---|
| 服务状态、发布与重启 | `ops/server_ctl.ps1`（支持 `-CheckOnly`）；主检出 `master` 一键重发布并回写 `docs/status.md` 用 `ops/republish.ps1`（默认推送，`-NoPush` 可关） |
| 首次安装、恢复与自检 | `ops/deploy_restore.ps1`、`ops/selfcheck.ps1`（服务注册/卸载及初始化 SQL 详见部署指南） |
| 数据库备份 | `ops/backup_databases.py`（计划任务与恢复边界见备份指南） |
| 提交保护 | 每个克隆运行一次 `ops/install_hooks.ps1` 接入 `ops/hooks/pre-commit` |

脚本在场不构成服务启停、安装、卸载、登录、推送或真实业务写入授权。
