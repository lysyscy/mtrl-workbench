# 部署、配置与服务加载

现行服务入口为 ops/server_ctl.ps1，部署脚本与参数以 ops 中实际文件为准。先核所在工作树、目标服务、进程命令行、启动时间和资源目录，分支隔离不等于浏览器发布隔离。源码提交、服务已加载和业务验收是三个事实。

## 只读定位与有权操作

从仓根运行 `powershell -NoProfile -ExecutionPolicy Bypass -File ops/server_ctl.ps1 -Action status`，按症状选 log/port/pg。这些分支查服务/进程/日志/`GET /app` 与 `.env` 中的 `FRONTEND_APP_DIR`，不启停或写库；`pg` 按服务依赖或 `postgresql-*` 动态发现实例；系统未提供监听进程信息时保留未知，结合 HTTP 结果判断。start/stop/restart/publish 须当次明确授权：start/stop/restart 要求管理员令牌，其中 `-Action restart` 直接重启 NSSM 服务并探活 `/healthz` 与 `/app`，不触碰 `.scratch/`；publish 由 `ops/frontend_release.py` 统一编排并调用标准 UAC。失败返回非零，结束再核实际服务、资源与受影响行为。服务没有 `--reload`，Python 改动可能需加载，但这不构成重启授权。

`ops/nssm_install.ps1` 注册 `mtrl-workbench-server`（自动发现唯一的 `postgresql-*` 服务作为依赖，多实例时传 `-PgService`）。脚本中的当前命令、依赖服务名、路径与端口优先于历史机器记录。NSSM 二进制按 `.gitignore` 不入 Git；服务操作用 NSSM/PowerShell cmdlet。卸载服务在管理员 PowerShell 中直接执行两步标准命令：

```powershell
Stop-Service mtrl-workbench-server
ops\nssm\nssm.exe remove mtrl-workbench-server confirm
```

正式前端发布与直接重启从同一入口调用（`publish` 编排实现在 `ops/frontend_release.py`；`restart` 直接重启 NSSM，不触碰 `.scratch/`）：

```text
powershell -NoProfile -ExecutionPolicy Bypass -File ops/server_ctl.ps1 -Action publish -CheckOnly
powershell -NoProfile -ExecutionPolicy Bypass -File ops/server_ctl.ps1 -Action publish
powershell -NoProfile -ExecutionPolicy Bypass -File ops/server_ctl.ps1 -Action publish -Restart
powershell -NoProfile -ExecutionPolicy Bypass -File ops/server_ctl.ps1 -Action restart
```

`publish` 沿预览运行时的同一输入声明检查产品源码已全部提交；全部提交后以普通用户执行 `MTRL_FRONTEND_BASE=/app/` 的 `pnpm build` 输出到临时目录，校验 `index.html`（含 `/app/assets/`、不含 `/preview/`）后原子切换至 `var/frontend/releases/<sha12>`。随后默认先尝试**零停机热切换**：检测 `127.0.0.1:8000/healthz` 在线后原子单行更新仓根 `.env` 的 `FRONTEND_APP_DIR`，运行中的 FastAPI 在下一次请求按 `.env` 修改时间校验并原子切换 `/app` 静态目录，探活 `/healthz` 与 `/app` 返回字节与目标 `index.html` 一致即完成发布（无需 UAC 与停服重启，回执标注 `"mode": "hot-reload"`）。若服务未运行、旧进程尚未支持热切换或显式传入 `-Restart`（对应 `ops/frontend_release.py --restart`），则自动回落至 UAC 提权阶段停止服务、更新 `.env`、启动服务并探活的标准重启切换。`-Action restart` 直接重启 NSSM 服务并探活 `/healthz` 与 `/app`（不触碰 `.scratch/`；后端 Python 代码变更需加载时使用 `-Action restart` 或 `-Action publish -Restart`）。`-CheckOnly` 仅用于 `publish`，严格只读：仅检查产品工作树干净与当前 `.env` 的 `FRONTEND_APP_DIR` 并输出 JSON，不写入磁盘、不创建 `.scratch/`、不构建前端。

切换、启动或探活失败会返回非零，并自动恢复 `.env` 原 `FRONTEND_APP_DIR` 行且重启原服务，其他配置项原样保留。私有配置不写入回执。

成功发布并探活通过后，发布器自动清理 `var/frontend/releases/` 下更早的发布目录（保留当前与上一套共 2 个版本，重复发布当前版本不丢上一回退版本；清理失败仅告警，不回滚已验证的发布），并将本地回执写入 `var/state/frontend-release/current.json`（含 `commit`、`release_dir`、`finished_at`）。

i8 会话桥的浏览器安装、更新与连接核对见[扩展说明](../../apps/browser-extension/README.md#安装与更新)。

## 配置主人

| 配置 | 当前出口与生效 |
|---|---|
| i8 地址、两个打印版式 ID | 页面写库，经 app_settings.effective 取值，保存清缓存 |
| 打印机 IPP 地址、PRINT_MODE（仅 IPP；旧 driver/raw 需明确改选） | 页面入口写仓根 .env 并清缓存 |
| 数据库、账号口令、SESSION_SECRET、访问范围及其余启动项 | 仓根 .env，键名/默认值读 .env.example 与 core/config.py；启动时读取 |

真实 .env、账号会话和私有恢复材料不提交；不能把示例当现场配置。配置更新后是否需要新进程按实际缓存/加载入口判断，需重启时另依授权操作。

服务以 LocalSystem 等身份运行时看不到普通用户的 Playwright 缓存。机器级浏览器位置可用 C:/ProgramData/ms-playwright，PLAYWRIGHT_BROWSERS_PATH 在服务和验证子进程中都应可达；环境变量变化仅作用新进程。抓取成功不能证明浏览器导出可用，需按目标身份核实际导出。网页使用客户端的系统字体。导出模板仍属于服务运行资源。

## 安装、升级与恢复的不同动作

首次空库安装按以下 5 步清单执行（仅限尚无应用角色与两库的空机，不用于已有数据恢复）：

1. 准备环境与私有配置：克隆仓库，确认本机具备 Python 3.15、PostgreSQL、`ops\nssm\nssm.exe`、机器级 Playwright 浏览器（`C:\ProgramData\ms-playwright`）及仓根 `.env`，在 `backend/` 运行 `uv sync --locked`。
2. 空库安全检查：在运行初始化 SQL 前，先用 `psql -U postgres` 执行 `SELECT datname FROM pg_database WHERE datname LIKE 'mtrl%';` 确认返回 **0 行**（且 `mtrl` 角色不存在），避免误改已有库。
3. 初始化数据库与迁移：执行 `psql -U postgres -v ON_ERROR_STOP=1 -f ops/init_db.sql` 创建角色与两库，再在 `backend/` 执行 `uv run --locked alembic upgrade head`。
4. 注册服务并接入提交钩子：管理员 PowerShell 运行 `powershell -NoProfile -ExecutionPolicy Bypass -File ops/nssm_install.ps1` 注册并启动服务；在仓库根运行 `git config core.hooksPath ops/hooks` 接入本地预提交检查。
5. 核验运行态与代码健康：运行 `powershell -NoProfile -ExecutionPolicy Bypass -File ops/server_ctl.ps1 -Action status`、`uv run --directory backend --locked alembic current` 及 `pytest`（无库或隔离测试）。

已有库升级仅 schema 变化时走 Alembic 并核开发/测试两库结构；纯文档/模块位置变化不触发 upgrade。隔离目标和实际 engine 未核实前不执行写入检查。数据恢复另读 [数据库备份](database-backup.md)，先在隔离空库验证再考虑替换，恢复不能用全仓 hard reset。

依赖声明和唯一锁是 backend/pyproject.toml、backend/uv.lock，官方 PyPI 来源沿配置。本机主检出的 backend/.venv 同时承担服务运行与开发验证；按用户2026-10-28确认，发布及开发统一用 `uv sync --locked` 保留开发组，验证可用 `uv run --locked`。首次空库安装工具的独立运行环境仍按其参数处理。新增依赖同时更新声明/锁，按实际风险做已有审计，不恢复旧 requirements 或 venv 私有索引副本。ops/init_db.sql 按既有用户裁定保留，不因此扩大凭据公开。

## 预览副本升级与完整前端切换

新建真实副本先在只读一致来源下核版本，目标迁到兼容来源结构，核复制计数/内容和序列后，仅升级目标到所需版本。已有登记可写试用副本先准备必要恢复点并核目标，只迁移自身，不重拷正式库覆盖用户修改；冻结历史性能副本保原版本与指纹，不为最新产品迁移。具体操作回[预览指南](frontend-preview.md)。

前端切换先处理未保存编辑并记录数据、后端与完整构建身份，停止旧实例后切完整资源目录，再核索引/版本资源、缺失资源404、深链及真实下载。回退保留当前数据库和正常业务写入，只恢复上一套完整前端资源与入口，不能以旧数据库备份撤回正常业务。


## React正式入口与界面回退

`FRONTEND_APP_DIR`指向完整的`/app/`生产构建目录时，FastAPI在`/app`及其深链提供React，`/api`、登录与主题出口保持。旧壳已退役：该配置为空时只提供API及可选的隔离预览，`/app`返回404。当正式服务启动时已启用 `FRONTEND_APP_DIR`，运行期按仓根 `.env` 的修改时间检测该键变化并经完整基址与资源校验后原子热切 `/app` 静态目录（无效目录会被忽略并继续服务原有效版本）；后端 Python 改动或从空配置首次启用仍需经 `-Action restart` / `-Action publish -Restart` 加载新进程。`FRONTEND_PREVIEW_DIR`只管理`/preview`，不构成正式切换。完整候选的构建用`MTRL_FRONTEND_BASE=/app/`；预览构建保持默认`/preview/`，两种构建不可混用，启动及热切均检查入口基址及首页引用资源。

发布前记录全部构建文件散列，使用正式检出内稳定的`var/frontend/releases/<版本>`目录，一次交付完整目录。界面回退切换到上一套完整React发布资源，保持已核后端、当前数据库和正常业务写入。清空`FRONTEND_APP_DIR`不再提供旧版界面；不能回退旧后端或恢复旧库快照覆盖正常新写入。

切换前处理未保存/未知结果，按实际数据影响固定恢复点；迁移、服务操作和入口切换按当次具体授权。2026-10-28用户已验收React重写并批准旧版退役，[切换](https://github.com/lysyscy/mtrl-workbench/blob/040bbdc2b9462a264490de2e9fd5add19ba96ffe/.scratch/tails/issues/TAIL-423-正式入口切换与运行核验.md)与[退役](https://github.com/lysyscy/mtrl-workbench/blob/040bbdc2b9462a264490de2e9fd5add19ba96ffe/.scratch/tails/issues/TAIL-424-旧前端退役与清理.md)的历史依据按Git追溯；实际正式版本以当前运行来源为准，源码退役与服务加载分别记录。
