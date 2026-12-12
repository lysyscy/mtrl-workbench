---
id: "arch-refactor-plan-20261212"
kind: "plan"
status: "ready-for-agent"
parent: null
children: []
blocked_by: []
worktree: null
worktree_state: null
branch: null
managed_runs: []
remaining_acceptance:
  - "Phase 3：按半天原型实验卡（Pass/Fail 阈值）逐项验证并落地 OpenAPI 渐进契约、typst-py 打印池与 React Compiler annotation"
next_step: "Phase 2 已全绿提交（前端 213 平铺文件归位 app/ + shared/ + 16 个 features/*、热点 notices.tsx 941→361 行、固化 Oxlint 边界与 AST 架构守卫、442 单测与 25 项隔离预览浏览器冒烟全绿），由 neon medium 新对话在 refactor/arch-evolution-20261212 分支接棒执行 Phase 3（原型实验卡 1–3：OpenAPI+Valibot、typst-py、React Compiler annotation）。"
updated_at: "2026-12-12T22:02:00+08:00"
---

# `mtrl-workbench` 底层增量重构多阶段计划（2026-12-12）

## 1. 总目标、承重不变量与方案淘汰线

以 `master @ 6caa5099` 为基线，在独立分支 `refactor/arch-evolution-20261212` 上分 4 个独立可验证阶段（Phase 0 → Phase 3）执行**热点驱动的增量重构（Hotspot-Driven Refactoring + Branch by Abstraction + Ratcheting）**，解决前端 209 文件平铺与头号热点 `notices.tsx`（941 行 / 90 天 87 提交）、后端 12 包巨型强连通分量（18 对双向互引）、低 OpenAPI 强类型覆盖（19.2%）与 Playwright 打印收尾挂死（M0-0B）等结构债。

### 承重不变量（全阶段绝对不可破坏）
1. **财务金额精度**：唯一计算出口 `backend/app/core/money.py`，PostgreSQL 列统一 `numeric(18,2)`，禁止 `float` 或整数分列；前端 `decimal.js` 仅预览，校验严格遵守“缺金额不补零”。
2. **Windows + NSSM 单 worker 短事务与锁序**：付款/删除/接续按稳定次序持 `FOR NO KEY UPDATE` 行锁；外部 i8 请求与 PDF 渲染绝不持写事务。所有解环注册表回调必须接收调用方当前 `db: Session` 并按 `(order, module_name)` 显式排序，绝不另开 Session。
3. **安全操作历史（`core/history.py`）**：与业务同事务写 `operation_history`，按账号事务锁串行撤销/重做，核历史头、完整快照与 PostgreSQL `xmin`；本地删除保留原件身份；结构性变更立 `barrier`。
4. **前端写保护四态与同宽脱流保活**：严守 `saved / rejected / uncertain / blocked` 语义（`cell-save.ts:58` 未知锁不因放弃草稿解除）；切页保持同宽脱流 + `inert` 保活隐藏页，**严禁用 React 19 `<Activity>` 包裹 AG Grid**（`ag-grid#12268` 会触发 `onGridPreDestroyed`）。

### 明确放弃项（架构淘汰线）
- 拒绝引入 `Polars` / `fastexcel`（实测 `xlrd` 0 使用、`pandas` 仅 `setl_export.py` 1 个文件）。
- 拒绝迁往 TanStack Router（强绑定现有保活壳；URL Search Params 仅按需引 `nuqs/adapters/react-router/v8`）。
- 拒绝全局开启 React Compiler 或引入 `dependency-cruiser 18.x`（不兼容 TS 7.0.2；直接复用本仓现成 Oxlint 1.97 + Node 原生单测守卫）。
- 拒绝用 `@hey-api/sdk` 取代 `api.ts` 的 `requestJson` / `confirmWrite` 写保护内核，或新增无价值单调用者透传层。

---

## 2. 阶段依赖图与跨会话接力规范

```mermaid
flowchart LR
  M["master (6caa5099)"] --> P0["Phase 0: 速赢止血 + 双端门禁"]
  P0 --> P1W1["Phase 1 Wave 1: 拆 mod01_projects 10子包环"]
  P1W1 --> P1W2["Phase 1 Wave 2: 拆主题/材料/油卡 5对环"]
  P1W2 --> P1W3["Phase 1 Wave 3: 拆付款三角 mod03/05/11"]
  P0 --> P2["Phase 2: 前端 Vertical Slice 归位 + 拆 notices.tsx"]
  P1W3 --> P3O["Phase 3.1: OpenAPI+Valibot 白名单 (实验卡2)"]
  P0 --> P3T["Phase 3.2: typst-py 替换 Playwright (实验卡1)"]
  P2 --> P3R["Phase 3.3: React Compiler annotation (实验卡3)"]
```

**跨会话接力规则（用户明确指定）**：
- 每完成一个大阶段（如 Phase 0、Phase 1、Phase 2），先提交推送至 `refactor/arch-evolution-20261212`、更新本计划文档勾选进度与 `next_step`，再通过 `t3_thread_launch` 拉起新顶级对话接棒下一阶段。
- **所有新建接续对话的主控模型固定为**：`instanceId: "antigravity"`, `model: "gemini-4-neon"`, `options: { "thought_level": "medium" }`，`workspaceStrategy: { "type": "root" }`（直接接续当前分支，发完即结束旧对话，绝不双会话并行写同一工作区）。
- 待全部阶段验收通过且实质审查意见关闭后，按 `CONTRIBUTING.md` 合并至 `master` 并推送核对远端 SHA。

---

## 3. 分阶段实施清单与 Stop Criteria

### Phase 0：速赢止血与双端零新依赖门禁（已完成）
- [x] **0.1 清除 `xlrd` 与 `pandas`**：
  - 从 `backend/pyproject.toml` 与 `backend/uv.lock` 移除 `xlrd`、`pandas`（同步净移除 `numpy`、`python-dateutil`）。
  - 将 `backend/app/report_export/setl_export.py` 改写为纯原生 Python `list[dict]` + `aggregate_money(rows)`，同步更新 `backend/tests/test_tail43_display.py`。
- [x] **0.2 清零前端 4 个局部循环依赖环**：
  - 环 1（`dialog-close.tsx ↔ history.tsx`）：抽出纯上下文/守卫 Hook 至 `apps/frontend/src/history-guard.tsx`，`history.tsx` 重新导出，`dialog-close.tsx` 与 2 处前端单测 stub 同步接入。
  - 环 2（`mechanical-items.tsx ↔ mechanical-months.tsx`）：抽 `WorkWrite` 至 `mechanical-types.ts`。
  - 环 3（`notice-contract.tsx ↔ notice-supplier-step.tsx`）：抽 `Candidate` 至 `notice-contract-types.ts`。
  - 环 4（`oilcard-*`）：抽 `OilScopeFilter` 至 `oilcard-scope-types.ts`。
- [x] **0.3 立起双端棘轮门禁（零新重型依赖）**：
  - 前端 `apps/frontend/.oxlintrc.json`：开启 `import/no-cycle (ignoreTypes: false)` 与 `eslint/no-restricted-imports` 永久禁止 `import { Activity } from 'react'`。
  - 后端 `backend/tests/test_layering.py`：新增规则 E（全 AST 扫描 `app/mod*/**/*.py`），以只减不增基线 `backend/tests/layering_cycles_baseline.json`（50 条环内边）锁定当前 12 包巨型 SCC，防新增环并防幽灵条目。
- **Stop Criteria**：
  1. 全仓 `import pandas` / `import xlrd` 为 0 命中；`test_acc_setl_001.py`、`test_tail04_export.py`、`test_tail43_display.py` 全绿；
  2. `pnpm --dir apps/frontend lint`（含 `import/no-cycle` + 禁 `react.Activity`）、`typecheck`、`test:unit` 全绿；
  3. `pytest backend/tests/test_layering.py` 与 `uv run --directory backend --locked --managed-python --isolated ty check` 全绿。

### Phase 1：瓦解后端 12 包巨型 SCC（严格 4 层无环 DAG，已完成）
> 前置核验：Wave 1 动工前先跑全仓 `mod* -> mod*` 全部有向边（含单向 3 跳/4 跳环）的 Tarjan 检查，锁定 4 层 `_LAYER_RANK`。
- [x] **Wave 1A（破 `mod01_projects` 反向依赖 9 个业务子包）**：新建绝对叶子件 `backend/app/project_lifecycle_registry.py`（禁任何 `app.*` 导入，仿 `export_registry.py` 未注册抛 `RuntimeError`）+ `backend/app/project_lifecycle_bindings.py`（在 `main.py` 与测试夹具装配），回调首参必传 `db: Session` 并按 `(order, module_name)` 执行，改写 `mod01_projects/deletion.py` 与 `repository.py`。
- [x] **Wave 1B（破 `mod01_projects ↔ mod02_i8`）**：将 `StrictSessionStopped`、`I8OnlineConflictError` 下沉至 `backend/app/core/i8_errors.py`（原处保留 re-export），在 `project_lifecycle_registry.py` 注册 `recent_run_records` 只读提供者，解开 `sync_service.py`、`archive_pending.py`、`pending.py`。
- [x] **Wave 2（清零主题/材料/油卡/结算 5 对互引 + 4 跳间接环）**：
  - `mod03_notice ↔ mod15_user`：主题与调色板纯配置下沉 `core/ui_theme.py`（原处 re-export，同步更新 `tests/test_theme.py` 真源路径）。
  - `mod06_proc ↔ mod08_inv`：`MATERIAL_PROPERTIES` 与 `to_category` 下沉 `core/material_catalog.py`。
  - `mod07_setl/mod09_fee ↔ mod13_oilcard`：建绝对叶子件 `oil_linkage_registry.py` + `domain_bindings.py` 反转联动回调。
  - `mod06_proc ↔ mod07_setl` 与 `mod05_flow → mod06_proc`：经叶子件 `domain_query_registry.py` 注册 `mod06_proc` 只读 `load_mech`，解除 `mod07_setl/big_service.py` 与 `mod05_flow/service.py` 反向导入。
- [x] **Wave 3（拆解付款三角 `mod03_notice ↔ mod05_flow ↔ mod11_jc`）**：
  - 纯常量/值对象/纯计算下沉 `core/payment_contracts.py`（仅依赖标准库与 `core/money.py`，原处保留 re-export）。
  - `mod03_notice/notice_api_router.py` 中的 `api_jc_supplier` 迁归 `mod11_jc/api.py`（URL 路径 `/api/m03/actions/jc-supplier` 原封不动）。
  - 运行时钩子经叶子件 `payment_enrichment_registry.py` 反转，收口为 `mod11_jc → mod05_flow → mod03_notice`。
  - 删除 `backend/tests/layering_cycles_baseline.json`，将 `test_layering.py` 规则 B2 扩展至全部 5 个叶子注册表、规则 E/E2 升级为 0 环 + 4 层拓扑硬门禁。
- **Stop Criteria**：全仓 `mod*` 依赖图 SCC 数量 = 0；全部 `*_registry.py` 对 `app.*` 出度 = 0；移除 `layering_cycles_baseline.json` 切换为 `test_layering.py` 4 层静态硬门禁；全量后端隔离 pytest + `ty check` 全绿。

### Phase 2：前端 209 平铺文件 Vertical Slice 归位与热点拆分（已完成）
- [x] **2.1 路径别名与反 Barrel 规范**：在 `apps/frontend/vite.config.ts` 开启 Vite 8 原生 `resolve: { tsconfigPaths: true }`，`tsconfig.json` 配 `"@/*": ["./src/*"]`，`package.json` 确认 `"sideEffects": ["**/*.css"]`，严禁创建 `export *` 大 barrel。
- [x] **2.2 提取 `src/app/`（11 文件）与 `src/shared/`（`api/`、`grid/`、`ui/`、`history/`、`i8/` 61 文件）**：严格保持 `shared/` 对 `features/*` 与 `app/*` 零导入；`notices-api.ts` 归属 `features/notices/`，不进 `shared/`；同步将 `LedgerExport` 与 `ProjectPicker` 拆离，公共工具下沉 `shared/api/api.ts`。
- [x] **2.3 按路由域分批 `git mv` 16 个 `src/features/<domain>/`**（.css 就近托管，跨特征导入仅经 5 个显式命名 `public.ts` 出口，严禁 `export *`）。
- [x] **2.4 拆分头号热点 `notices.tsx`（941 行 → 361 行）**：拆出 `notice-types.ts`、`notice-grid-columns.tsx`、`notice-toolbar.tsx`、`notice-dialogs.tsx`、`use-notice-actions.ts`，**严守 `cell-save.ts` 与同宽脱流保活 DOM 零行为改动**。
- [x] **2.5 固化前端架构守卫与隔离预览冒烟**：在 `.oxlintrc.json` 配置 `no-restricted-imports` 边界表，新增 `apps/frontend/tests/unit/architecture-guard.test.mjs`（Vite AST 规范化真实路径，强制 0 根层业务文件 + 0 `export *` + 0 环 + 0 `shared → features/app` + 跨特征仅经 `public.ts` + `notices.tsx` ≤ 400 行）；`pnpm lint`/`typecheck`/`build`/`test:unit`（442/442）与隔离预览 25 项浏览器冒烟全绿，并同步补齐 `tools/dev/frontend_preview_copy.py` 的 Phase 1 绑定装配。
- **Stop Criteria**：`apps/frontend/src/` 根层平铺业务文件 = 0；`notices.tsx` ≤ 400 行；`pnpm lint`、`typecheck`、`test:unit`、`build` 全绿；隔离预览关键业务路由冒烟无回归。

### Phase 3：半天原型实验驱动的高阶演进（不达 Pass 阈值即止损回退）
- [ ] **3.1 实验卡 2 → OpenAPI 渐进契约（`mod03_notice` 先行，达标后扩至 `mod11_jc`、`mod06_proc`、`mod13_oilcard`）**：
  - 后端新建 `core/schema_types.py` 定义 `MoneyStr`（两位小数正则 + `WithJsonSchema` 锁 `format: "decimal-money"`，可空无 `'0.00'` 默认值）与 `ApiResponseBase(extra="allow")`；>1,000 行大列表采用 `response_model=None` + `responses={200: {"model": ...}}` + 模块级单例 `TypeAdapter.dump_json()`。
  - 前端配 `@hey-api/openapi-ts` 白名单 `parser.filters.operations.include`（仅启 `@hey-api/typescript` + `valibot`，**禁用 `@hey-api/sdk`**），用 `$resolvers` 生成 `v.looseObject(...)` 与严格金额正则。
  - **Pass 阈值**：仅生成白名单代码且重复生成 diff = 0；100% 拒数字金额、保留 `null` 不补零、保留未声明键；3,000 行大列表 `TypeAdapter.dump_json` ≤ 原生 dict 的 1.15 倍。**Fail 回退**：保留后端 Schema 与 `TypeAdapter` 提速，前端退回仅生成 TS 类型 + 薄手写 `v.looseObject`。
- [ ] **3.2 实验卡 1 → `typst-py` 替换 Playwright（`mod03_notice/print/`）**：
  - 先验证 Win64 标准 GIL Python 3.15 离线安装 `typst==0.15.2`（`cp39-abi3-win_amd64.whl`）与静态 Noto CJK 字体隔离；原型实现 `0.684 × 0.75` px→pt 换算、`H_edges/V_edges` 边矩阵 + `table.hline/vline`、`rows: auto` + 零宽撑杆、固定槽位键 `"sig_N.png"`（禁 `image.decode`），封装进 `ProcessPoolExecutor(max_workers=1, max_tasks_per_child=500)`。
  - **Pass 阈值**：全样本页数 100% 一致、`办理节点`/`task_des` 0 漏印、无豆腐块/幽灵框线、外框偏差 ≤ 2.0 mm、单页 P95 ≤ 150 ms、1,000 次压测 0 Panic 且回收后 RSS 净增 < 15 MB。**Fail 回退**：删原型保留 Playwright，仅补超时回收子进程池隔离 M0-0B。
- [ ] **3.3 实验卡 3 → React Compiler 1.0 `annotation` 受控试点**：
  - 先用 Oxlint 1.97 内置 React Compiler 规则全仓体检；试点分支用 `@rolldown/plugin-babel` + `babel-plugin-react-compiler`（`compilationMode: 'annotation'`）仅对 2 个纯表单组件加 `"use memo"`，对全部 AG Grid 渲染器强制 `"use no memo"`。
  - **Pass 阈值**：3 处 `pinnedBottomRowData` 页面汇总行联动 100% 正常；Vite 8 构建耗时增幅 ≤ 15%；单测全绿。**Fail 回退**：卸载 Babel 编译插件，永久保留 Oxlint 静态规则与 `<Activity>` 封禁。
