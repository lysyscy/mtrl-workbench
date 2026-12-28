# 材料工作台

接手时先核对原需求、分支、工作树和未提交改动。
项目记忆库为 coding-agent::mtrl-workbench。现行规则优先，记忆不授予权限。

## 从仓根验证

按影响选择最小验证集。修复缺陷要覆盖原失败条件，报告未验证范围。数据库测试只用已核专用目标。

| 范围 | 命令 |
|---|---|
| 后端类型 | `uv run --directory backend --locked --managed-python --isolated ty check` |
| 后端静态检查 | `uv run --project backend --locked ruff check --config ruff.toml .` |
| 无库测试（快速，与 CI `backend-ty` 同源） | `uv run --directory backend --locked pytest -c pytest.ini -p no:cacheprovider -x -q --tb=short -m "not db and not browser and not slow"` |
| 全量库测试（与 CI `backend-db` 同源） | `backend/.venv/Scripts/python.exe -B -X utf8 tools/dev/backend_verify.py --source-env .env --test tests -- -q -m "db and not browser and not slow"` |
| 前端 | `pnpm --dir apps/frontend lint`、`pnpm --dir apps/frontend knip`、`pnpm --dir apps/frontend typecheck`、`pnpm --dir apps/frontend test:unit` |
| 暂存检查 | `uv run --directory backend --locked prek run` |

需数据库时用 `tools/dev/backend_verify.py` 隔离运行；改到共享读出口、模型或主数据时，推送 `master` 前直接跑上表两套 CI 同源全量命令（推后顺手用 `gh run list --branch master --limit 3` 核结果）。**前端或界面改动交付用户验看时，默认直接完成 `--list` → `--prepare-build` → `tools/dev/frontend_preview.py --print-command`（固定 8065，占口先 `--stop --port 8065`）并附上单行启动命令，无需等用户追问**（详见[预览指南](docs/guides/frontend-preview.md)）。

## 项目约束

- core 通过 core_bindings 注入 loader。业务包跨模块调用 service，手写 SQL 遵守表归属。
- 金额统一由 `backend/app/core/money.py` 计算，数据库用 numeric(18,2)，禁用 float 和另设整数分列。
- 不提交凭据、会话、真实 Excel、备份或业务原件。部署、重启、生产数据和外部写入各自需要授权。
- 当次限制优先。按贡献指南核准范围，逐路径暂存，运行真实钩子。按约定由主控合并、推送并核对远端 SHA。
- 保护其他任务的改动和索引。
- 本机临时探索与自动工具运行输出（`.scratch/run-<id>/`）统一放 `.scratch/`（已在 `.gitignore` 忽略、格式与静态检查排除，凭据与密钥扫描仍覆盖；结论归位后及时清空，闲置 14 天自动移入 `D:\_quarantine` 留存 14 天后清理）。

## 技能冲突裁决（约束 poteto-mode 与 /correct）

1. 根因优先于守卫。执行 `Encode Lessons in Structure` 或 `/correct` 前，先按 `Fix Root Causes` 与 T0 检查。若重复钉死版本、多余配置等非法冗余状态引发报错，直接删掉根源，不为它写守卫。
2. 确需防复发时，按成本从低到高依次检查类型系统/Schema → T1 现有工具声明式配置 → 行为测试（TestClient/Playwright/Vitest）→ T2 上游标准工具（需请示）→ T3 自研脚本（需明确授权）。不得跳过前四级直接写审计脚本。
3. 一次性脚本与常驻治理分开。`Build the Lever` 产出的迁移或验证脚本默认用完即删。转为常驻仓库守卫必须走 T3 审批。

## 按需查阅

| 当前动作 | 先读 |
|---|---|
| 开发实施、工程验证、提交或开发环境操作 | [CONTRIBUTING.md](CONTRIBUTING.md)；改代码时读[编码规范](CODING_STANDARDS.md) |
| 代码或文档审查 | [CONTRIBUTING.md](CONTRIBUTING.md)、[编码规范](CODING_STANDARDS.md)；分别核对原需求与本次差异 |
| 改业务、金额、归属或权限 | [当前需求](docs/requirements.md) |
| 改共享结构、写入/审计或刷新链 | [架构](docs/architecture.md) |
| 改界面与文案 | [前端设计](docs/guides/frontend-design.md) |
| React 构建、启动、更新、核验或退出预览 | [预览指南](docs/guides/frontend-preview.md)与活动规格；先核在用资源与目标 schema |
| 已选定数据库、浏览器或专项检查，查询参数与隔离 | [验证参考](docs/guides/development-and-verification.md) |
| 配置、启停、部署或服务加载 | [部署](docs/guides/deployment.md)；恢复再读 [备份](docs/guides/database-backup.md) |
| i8 调用、探测或解析 | [i8 契约](docs/reference/i8-contract.md)与既有封装 |
| 集采付款方式、账期或提醒接口 | [集采业务](docs/requirements/central-procurement.md#账期与方式)、[付款契约](docs/reference/jc-payment-contract.md) |
| 模板生成、字段映射与导出 | [模板导出](docs/reference/template-export.md) |
