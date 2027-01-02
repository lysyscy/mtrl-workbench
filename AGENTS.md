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

数据库测试须经 `tools/dev/backend_verify.py` 隔离运行；改到共享读出口、模型或主数据时，推 `master` 前跑上表两套 CI 同源全量命令（推后用 `gh run list --branch master --limit 3` 核结果）。**前端或界面改动交付用户验看时，默认先 `--list` 核对 `8065`**：若同工作树同 run 的 `8065` 预览已在运行且未改后端/迁移，直接 `--prepare-build` → `--reload-build` 零重启热切并请用户刷新浏览器（旧实例不支持热切时再回退重开）；否则完成 `--prepare-build` →（占口先 `--stop --port 8065`）→ `--print-command`（固定 `8065`）并附单行启动命令（见[预览指南](docs/guides/frontend-preview.md)）。

## 项目硬约束与独有约定

- **分层与数据**：`core` 经 `core_bindings` 注入 loader，业务包跨模块调 service，手写 SQL 守表归属；操作人用 `core/identity.py::current_operator`；金额唯一出口 `core/money.py`、`numeric(18,2)`（禁 `float`/整数分列）；月份过滤用日期闭区间（展示可用 `substr`）；模型写在业务包 `models.py` 以外时核对 `models_registry` 加载，缺默认值/约束先修模型。
- **收尾与提交**：本仓已授权改动完成验证与审查后，精确逐路径暂存并跑真实钩子，由主控合并至 `master`、推送并核远端 SHA（当次限制优先）；`ops/init_db.sql` 按既有裁定保留，不推导新增凭据公开授权。
- **临时区**：本机临时探索与自动工具输出（`.scratch/run-<id>/`）统一放 `.scratch/`（已忽略、排除格式/静态扫描、仍受密钥扫描覆盖；结论归位后及时清空，闲置 14 天自动移入 `D:\AppData\quarantine` 留存 14 天清理）。

## 按需查阅

| 动作 | 权威入口 |
|---|---|
| 业务、金额、归属或权限 | [当前需求](docs/requirements.md) |
| 共享结构、写入/审计或刷新链 | [架构](docs/architecture.md) |
| 界面视觉与交互红线 | [DESIGN.md](DESIGN.md)（单页布局归[需求分册](docs/requirements.md)） |
| React 隔离构建与 8065 预览 | [预览指南](docs/guides/frontend-preview.md) |
| 浏览器功能验收与路由映射 | [工作台验收技能](.agents/skills/verify-mtrl-workbench/SKILL.md) |
| 数据库/浏览器专项检查与隔离参数 | [验证参考](docs/guides/development-and-verification.md) |
| 配置、启停、部署与恢复 | [部署](docs/guides/deployment.md)、[备份](docs/guides/database-backup.md) |
| i8 探测、调用与解析 | [i8 契约](docs/reference/i8-contract.md) |
| 集采付款方式、账期与提醒接口 | [集采业务](docs/requirements/central-procurement.md#账期与方式)、[付款契约](docs/reference/jc-payment-contract.md) |
| 模板生成、字段映射与导出 | [模板导出](docs/reference/template-export.md) |
