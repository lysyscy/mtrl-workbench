# 数据库备份与恢复边界

本机 Windows 计划任务 MtrlWorkbench-DailyBackup 调用 ops/backup_databases.py。当前任务时间、账号和结果用 Get-ScheduledTask/Get-ScheduledTaskInfo 核实；已注册不能证明后续每次成功。每日任务省略 `--pg-bin`。脚本每次读取工作台 Windows 服务的 PostgreSQL 依赖，再从该服务的 `pg_ctl.exe` 注册路径定位同目录的 `pg_dump.exe` 与 `pg_restore.exe`，将实际工具目录写入成功回执。升级 PostgreSQL 时，在确认维护窗口前核对每日任务的实际参数；切换后从计划任务跑一轮，核新回执的工具目录及两份归档。备份不要求重启服务。

脚本从项目配置读取两个不同本机库，不把口令放参数或回执。每轮在 var/backups/databases/.partial-* 生成两份 custom 归档，校验 SHA256、字节数及 pg_restore 目录后才发布日期目录，last-run.json 保存结果；失败非零且半成品保留调查。完成备份不覆盖，也不自动按日期删除，目录权限限制 SYSTEM/Administrators。

油卡发票原件字节持久保存在`oil_invoice_original`，与票据索引、票号别名`oil_invoice_number`、金额分配一起进入数据库归档，不依赖临时PDF缓存。恢复后通过原件接口核字节数及SHA256，并核旧识别号和更正号仍指向同票；备注或归属更正、撤销不删除原件。隔离演练证据归[TAIL-458](https://github.com/lysyscy/mtrl-workbench/blob/040bbdc2b9462a264490de2e9fd5add19ba96ffe/.scratch/oilcard-management/evidence/TAIL-458.md)及[TAIL-460](https://github.com/lysyscy/mtrl-workbench/blob/040bbdc2b9462a264490de2e9fd5add19ba96ffe/.scratch/oilcard-management/evidence/TAIL-460.md)，该专项演练不等于整机恢复或生产备份任务已执行。

交付收票续办记录在`oil_delivery_batch/link/item`，随同原件归档恢复；其中链接令牌属于受保护的业务输入，不导出到公共源码或回执。专项data-only恢复须在既有外键启用条件下按依赖先恢复发票/原件再恢复链接及条目，核完成批次重跑仍复用原件；完整库恢复继续沿下文空库流程。

新删除普通发票的到期清理作用于正在使用的业务库。完整备份保留备份时点的数据及原件，沿本指南的既有备份规则保管。

只读核一份备份，使用 backend/.venv/Scripts/python.exe -B -X utf8 ops/backup_databases.py --verify <备份目录>。隔离恢复或其他手工核验可用 `--pg-bin <匹配版本bin>` 显式选择工具。

恢复先创建隔离空库，用匹配 pg_restore；核各表行数、内容摘要、序列和相关业务读取后才考虑替换目标。目录/SHA 核对只证明归档可读及字节一致，不能代替完整恢复。pg_dump 不含集群角色、NSSM、机器环境、.env、会话及应用私有恢复材料；换机必须分别准备它们，单份 dump 不能代表整机恢复包。

调整任务/恢复/真实库替换须当前相应授权。停止新增备份任务时先禁用计划任务，再按实际范围处理 ACL/注册，历史备份与数据库不随任务退出。操作前核路径与所有权，保留已有业务恢复点。

## 事后按审计日志精准回滚（Runbook）

日常误操作或批量写错时，优先使用 PostgreSQL `audit_log`（保留期与触发器边界见[审计架构](../architecture.md#数据库行级变更审计黑匣子)）做只读定位与精准事务回滚，避免整库回退覆盖同日正常业务数据。任何真实库写入均须先获明确授权。

1. **只读定位事故事务**：按时间窗口、账号、路由或表名查询 `audit_log`，锁定目标 `txid` 或 `request_id`：
   ```sql
   SELECT txid, min(created_at) AS at, actor, route, table_name, action, count(*)
   FROM audit_log
   WHERE created_at >= now() - interval '24 hours'
   GROUP BY txid, actor, route, table_name, action
   ORDER BY at DESC;
   ```
2. **检查后续冲突（必做）**：对目标 `txid` 涉及的每组 `(table_name, row_pk)`，查询其后是否已有更新的 `audit_log` 记录；若存在后续正常写入，须逐行比对字段差异，不能盲目整行覆盖。
3. **核对外键与派生影响**：
   - `INSERT` 逆操作为 `DELETE`（先删子表、后删父表）；
   - `DELETE` 逆操作为按 `before_data` 恢复 `INSERT`（先恢复父表、后恢复子表）；
   - `UPDATE` 逆操作为按 `before_data` 仅还原被误改的列；
   - 若涉及外部副作用（如 i8 同步、导出文件），须同步评估是否需业务侧补处理。
4. **先演练/只读预览，再经确认执行**：向用户展示受影响表、行数、关键字段改前/改后对比及待执行 SQL；获批后在单个显式 `BEGIN; ... COMMIT;` 事务中执行（回滚本身也会自动记入 `audit_log`），随后立即复核业务行数、金额汇总与页面读取。
