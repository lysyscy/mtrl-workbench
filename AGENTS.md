# Agent 读取入口

项目记忆库 `coding-agent::mtrl-workbench` 的身份和业务分流见[工作流绑定](docs/agents/workflow.md#共享记忆)。现行规则优先，记忆不授予权限。

接手活动工作，从[当前任务](docs/status.md)进入原规格或票，核对分支、工作树和实际进度。

| 当前动作 | 先读 |
|---|---|
| 开发实施、工程验证、提交或开发环境操作 | [贡献指南](CONTRIBUTING.md)；改代码时读[编码规范](CODING_STANDARDS.md) |
| 代码或文档审查 | [贡献指南](CONTRIBUTING.md)、[编码规范](CODING_STANDARDS.md)；分别核对原需求与本次差异 |
| 开票、领票、改状态或依赖 | [票协议](docs/agents/issue-tracker.md) |
| 改业务、金额、归属或权限 | [当前需求](docs/requirements.md) |
| 改共享结构、写入/撤销或刷新链 | [架构](docs/architecture.md) |
| 改界面与文案 | [前端设计](docs/guides/frontend-design.md) |
| React 构建、启动、更新、核验或退出预览 | [预览指南](docs/guides/frontend-preview.md)与活动规格；先核在用资源与目标 schema |
| 已选定数据库、浏览器或专项检查，查询参数与隔离 | [验证参考](docs/guides/development-and-verification.md) |
| 配置、启停、部署或服务加载 | [部署](docs/guides/deployment.md)；恢复再读 [备份](docs/guides/database-backup.md) |
| i8 调用、探测或解析 | [i8 契约](docs/reference/i8-contract.md)与既有封装 |
| 集采付款方式、账期或提醒接口 | [集采业务](docs/requirements/central-procurement.md#账期与方式)、[付款契约](docs/reference/jc-payment-contract.md) |
| 模板生成、字段映射与导出 | [模板导出](docs/reference/template-export.md) |
| 文档维护或专项迁移 | [项目执行绑定](docs/agents/workflow.md)与已安装的 writing-for-agents |

凭据和真实业务原件保持受保护；真实服务、外部写入与业务数据操作按当次授权。独立 React 工作树的改动及索引由其任务持有，公共票号由指定整合者串行分配。

| 规则 | 校验入口 |
|---|---|
| 前端/界面改动交付验看时，默认固定使用 8065（若被旧预览占用允许先 `--stop --port 8065` 停掉再复用），经前置校验由工具生成并附上单行启动预览命令（不待用户追问） | `tools/dev/frontend_preview.py --print-command` 与 `backend/tests/test_frontend_preview_runtime.py` |
| 前端路由与 `verify-mtrl-workbench` feature map、子文档及浏览器测试文件保持 1:1 同步 | `apps/frontend/tests/unit/verify-map-guard.test.mjs`（本地 `pnpm test:unit` 与 `.github/workflows/frontend-checks.yml`） |
| 前端垂直切片边界、零循环依赖、页面/弹窗布局与交互红线及反 slop 规则 | `architecture-guard.test.mjs`、`page-layout-guard.test.mjs`、`modal-layout-guard.test.mjs`、`redline-guard.test.mjs`、`apps/frontend/scripts/anti-slop.mjs`（`pre-commit` 与 `frontend-checks.yml`） |
| OpenAPI 契约快照与生成 TS 类型以 LF 保持零字节漂移 | `.gitattributes`、`backend/tests/test_openapi_contracts.py`、`apps/frontend/tests/unit/openapi-contracts.test.mjs`（`backend-checks.yml` 与 `frontend-checks.yml`） |
| 后端四层 DAG 分层、接线、类型基线、Ruff 与测试库隔离自检 | `backend/tests/test_layering.py`、`test_wiring_guards.py`、`test_guard_selftest.py`、`ty check`、`ruff check`（`pre-commit` 与 `.github/workflows/backend-checks.yml`） |
| 暂存区禁入 `.env`/凭据、目录清单、语法、字节与注释约束 | `ops/hooks/pre-commit`（`directory_audit.py`、`syntax_audit.py`、`bytes_guard.py`、`comment_guard.py`、`staged_lint.py`） |
| backend-ty 的 uv 必须能下载 `backend/.python-version` 指定的 Windows CPython | `tools/audit/uv_python_pin.py`（`pre-commit` 与 `.github/workflows/backend-checks.yml`） |
| 现行文档里的仓库文件路径必须指向已跟踪文件；`docs/tasks/` 与 `.impeccable/` 保持历史记录 | `tools/audit/doc_path_guard.py`（`pre-commit` 与 `.github/workflows/backend-checks.yml`，测试见 `backend/tool_tests/test_doc_path_guard.py`） |
