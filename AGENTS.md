# 材料工作台

接手先核原需求、分支与未提交改动；项目记忆库为 `coding-agent::mtrl-workbench`（现行规则优先）。

## 从仓根验证

| 范围 | 命令 |
|---|---|
| 后端类型 | `uv run --directory backend --locked --managed-python --isolated ty check` |
| 后端静态检查 | `uv run --project backend --locked ruff check --config ruff.toml .` |
| 无库测试（CI `backend-ty` 同源） | `uv run --directory backend --locked pytest -c pytest.ini -p no:cacheprovider -x -q --tb=short -m "not db and not browser and not slow"` |
| 全量库测试（CI `backend-db` 同源） | `backend/.venv/Scripts/python.exe -B -X utf8 tools/dev/backend_verify.py --source-env .env --test tests -- -q -m "db and not browser and not slow"` |
| 前端 | `pnpm --dir apps/frontend lint`、`pnpm --dir apps/frontend knip`、`pnpm --dir apps/frontend typecheck`、`pnpm --dir apps/frontend test:unit` |
| 暂存检查 | `uv run --directory backend --locked prek run` |

数据库测试须经 `tools/dev/backend_verify.py` 隔离运行；改到共享读出口、模型或主数据时，推 `master` 前跑上表两套 CI 同源全量命令（推后用 `gh run list --branch master --limit 3` 核结果）。前端或界面改动交付用户验看时固定复用 `8065`（同工作树同 run 仅改前端时优先热切不重启），具体 `--list`/`--prepare-build`/`--reload-build`/`--print-command` 步骤见[预览指南](docs/guides/frontend-preview.md#实际核验与退出)。

## 项目硬约束与独有约定

- **数据口径**：金额计算走 `core/money.py`（禁整数分列）；月份过滤用日期闭区间（展示可用 `substr`）。
- **收尾与提交**：本仓已授权改动完成验证与审查后，精确逐路径暂存并跑真实钩子，由主控合并至 `master`、推送并核远端 SHA（当次限制优先）；`ops/init_db.sql` 按既有裁定保留，不推导新增凭据公开授权。
- **临时区**：本机临时探索与自动工具输出统一放 `.scratch/run-<id>/`（已忽略、仍受密钥扫描），结论归位后及时清空；清理与自动隔离规则见[验证参考](docs/guides/development-and-verification.md#工具与产物)。

## 按需查阅

| 动作 | 权威入口 |
|---|---|
| 业务、金额、归属或权限 | [当前需求](docs/requirements.md) |
| 后端结构、运行、写入与审计 | [架构](docs/architecture.md) |
| React 工作区、保活与表格架构 | [前端架构](docs/architecture/frontend.md) |
| 界面视觉与交互红线 | [DESIGN.md](DESIGN.md)（单页布局归[需求分册](docs/requirements.md)） |
| React 隔离构建与 8065 预览 | [预览指南](docs/guides/frontend-preview.md) |
| 浏览器功能验收与路由映射 | [工作台验收技能](.agents/skills/verify-mtrl-workbench/SKILL.md) |
| 数据库/浏览器专项检查与隔离参数 | [验证参考](docs/guides/development-and-verification.md) |
| 配置、启停、部署与恢复 | [部署](docs/guides/deployment.md)、[备份](docs/guides/database-backup.md) |
| i8 探测、调用与解析 | [i8 契约](docs/reference/i8-contract.md) |
| 集采付款方式、账期与提醒接口 | [集采业务](docs/requirements/central-procurement.md#账期与方式)、[付款契约](docs/reference/jc-payment-contract.md) |
| 模板生成、字段映射与导出 | [模板导出](docs/reference/template-export.md) |
