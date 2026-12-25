# 运维脚本入口

运行、配置、服务账号与前提见 `docs/guides/deployment.md`；首次部署和恢复见 `docs/guides/deployment.md`。本目录保留实际执行资源，现行工程正文已经迁入docs。

| 动作 | 入口 |
|---|---|
| 服务状态、发布与重启 | `ops/server_ctl.ps1`；restart/publish复用 `ops/frontend_release.py`，CheckOnly只做准备核验；先读部署指南权限与分支说明 |
| 主检出重发布并回写状态 | `ops/republish.ps1`；要求 master 且工作区干净，支持 `-FromBranch` 快进合入，调用 server_ctl publish 后按回执更新 `docs/status.md` 并提交，默认推送远端（`-NoPush` 可关）。发布、推送与状态提交仍须当次授权 |
| 首次空库安装与只读环境核对 | `ops/deploy_restore.ps1`、`ops/selfcheck.ps1` |
| 服务注册与退出 | `ops/nssm_install.ps1`、`ops/nssm_uninstall.ps1`；实际安装或卸载须当前授权 |
| 数据库备份 | `ops/backup_databases.py`；计划任务与恢复边界见 `docs/guides/database-backup.md` |
| 初始化定义 | `ops/init_db.sql`；凭据风险及数据库写入边界回部署指南 |
| 提交保护 | `ops/hooks/pre-commit`；每个克隆运行一次 `ops/install_hooks.ps1`。工作树共用主检出的规则，审计当前工作树的暂存内容。更新规则后直接生效 |

脚本在场不构成服务启停、安装、登录或真实业务写入授权。
