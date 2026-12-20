# 材料报表自动化工作台

材料科内部使用的付款、材料报表、机械费与集采工作台。i8 是外部业务来源，本系统承载科室核对、统计、人工调整和报送，不替代 i8 审批。

## 从这里开始

- 改业务或查字段含义：[当前需求](docs/requirements.md)。
- 理解结构与跨域关系：[架构](docs/architecture.md)。
- 开发协作、选测与保存：[贡献指南](CONTRIBUTING.md)；编码约束：[编码规范](CODING_STANDARDS.md)；专项隔离：[验证参考](docs/guides/development-and-verification.md)。部署、服务身份和配置：[部署指南](docs/guides/deployment.md)；恢复：[数据库备份](docs/guides/database-backup.md)。
- 查在途项目：[当前状态](docs/status.md)。Agent 按 [AGENTS](AGENTS.md) 的动作入口读取。

## 仓库地图

`backend/app`、`backend/tests`、`backend/alembic` 是现有 Python 组件；运行模板在 `backend/app/resources/templates`，网页字体在 `backend/app/web/fonts`。`ops` 放部署/服务/备份与提交钩子，`tools` 放仍有用途的开发工具，`skills` 放业务技能。实际依赖以 `backend/pyproject.toml`、`backend/uv.lock` 为准。

正式 React 前端源码在 `apps/frontend`，源码、测试、依赖声明与 pnpm 锁由组件持有；隔离构建、启动与清理见[预览指南](docs/guides/frontend-preview.md)，正式服务装配见[架构](docs/architecture.md)。本地提交不代表服务已加载。

`docs` 只保当前知识，任务计划归 `docs/tasks/`；`.scratch/` 是全仓唯一的本地临时工作区（已 Git 忽略，存放临时探索与 `.scratch/run-<id>/` 工具运行输出，结论归位后及时清空）。已结束且无活动消费者的历史材料通过 Git 读取，例如 `git log --all -- <原路径>`、`git show <提交>:<原路径>`。不复制另一套历史目录。

用户原件在 `data/source`，成品在 `exports`；正式前端构建在 `var/frontend/releases`，技能打包时可按需重建 `dist`。`var` 下 data/state/cache/log/tmp/backups 各按运行职责保存。`.codex-attachments` 保存本机用户附件，`.github` 保存持续集成配置；实际模板、字体及授权文件由运行资源目录持有。开发产物生命周期见[项目工作流](docs/agents/workflow.md)。查目录归属和维护入口用[目录清单](tools/audit/directory-manifest.json)，治理边界见[ADR-0002](docs/adr/0002-workspace-directory-governance.md)。
