---
version: 1
slug: "apps-frontend-src-oilcard-tsx"
primary_target: "apps/frontend/src/oilcard.tsx"
related_targets: ["apps/frontend/src/oilcard-reconciliation.tsx","apps/frontend/src/oilcard-ledger.tsx","apps/frontend/src/oilcard-invoices.tsx","apps/frontend/src/oilcard-invoice-dialogs.tsx","apps/frontend/src/oilcard-receive.tsx","apps/frontend/src/oilcard-linkage.tsx","apps/frontend/src/oilcard-date.tsx","apps/frontend/src/oilcard-export.tsx","apps/frontend/src/oilcard.css"]
---

# 油卡管理（账户核对、充值与发票、用油联动、账户与油卡）

模式为 Operate。PR-W4 沿用方向 A「精工深墨松绿」，在保持既有四工作区结构与全部油卡业务口径的前提下，拆除冗余内层卡片壳、落地容器响应双栏分栏、收拢最后两处硬编码色值例外、补齐非纯色当前行标记并齐平全部 7 个弹窗。设计与业务依据见[设计规范](../../DESIGN.md)、[前端设计与文案](../../docs/guides/frontend-design.md)、[桌面标杆](benchmark-home-and-contracts.md)和[当前油卡需求](../../docs/requirements/oil-cards.md)。

## 桌面四档

| 视口 | 界面大小 | 主要核对内容 |
| --- | --- | --- |
| 2560 × 1440 | 大一点 1.12× | 四个工作区铺满可用宽度，页头工作区栏与各页工具栏单行（高 42.5–47px，≤48px）；充值与发票、账户与油卡保持左右双栏，双栏标题顶对齐（`headersTopDeltaPx: 0`）。 |
| 1920 × 1080 | 标准 1.0× | 工具栏单行（高 38–45px，≤48px），用油联动表与核对表零横向溢出，金额右对齐无裁切，7 个弹窗开启关闭无溢出。 |
| 1440 × 900 | 最大 1.4× | 打开外观面板，`.page-shell--split` 实测宽 816px（>780px），双栏保持并排且无横向溢出与对比度告警。 |
| 960 × 1000 | 标准 1.0× | 核侧栏收窄与展开两态，充值与发票、账户与油卡自动纵排为单列，文档横向溢出为 0px。 |

## 工作区结构与精修

- **四工作区与总台账出口**保留顶部下划线标签（账户核对、充值与发票、用油联动、账户与油卡）及右侧唯一「导出总台账」入口，统一 `.oilcard-workspace-bar` 与 `.oilcard-toolbar` 间距与边框分隔层次。
- **双栏响应与去壳**拆除 `oilcard-ledger.tsx` 充值/发票与 `oilcard.tsx` 账户/实体卡的冗余内层卡片壳。共享 `page-layout.css` 保持 `@container (max-width: 780px)` 阈值（由 `page-layout-guard.test.mjs` 守护），`oilcard.css` 结合 `@container (max-width: 780px)` 与 `@media (max-width: 960px)` 覆盖 960 半屏场景，并移除可能触发窄屏溢出的 `min-width: 200px` 约束。
- **档案维护与非纯色标记**保留账户与实体卡格内直接维护、独立在用/归档筛选与只读「用卡记录」。历史查看中的账户行在背景高亮外新增明确文字标记「查看中」（满足 R01，`actions` 列宽微调为 `180–210` 以完整容纳标记）。档案工具栏「按主卡核对」在加载期间保持占位并禁用，消除数据到达时的标题纵跳（实测 `0px`）。禁用态下拉框改用主题对比色变量。
- **充值、发票与 7 个弹窗**保持左右独立表格、独立筛选与合计；发票保持单一「修改发票」表单（合并票面与单/多账户分配）及可撤销本地删除入口，原件保留并支持全局撤销。统一 7 个油卡弹窗的宽度规则、内边距与标题分隔线，保留普通文本日期输入与日历入口。
- **用油联动与 `/big` 口径核对**用油联动表按格式化金额内容测量收紧列宽，消除 1080P 横向溢出与边贴警告；实机核对 `2026-10` 全部 8 个启用项目在 `/oilcard` 用油联动与 `/big` 月度会大表的用油金额，逐项一致（0 项差异）。
- **色值守卫清零**将 `oilcard.css` 最后两处字面量色值替换为 `var(--sf3)` 与 `var(--sf)`，并清理 `style-contract-guard.test.mjs` 登记的色值例外，全站字面量色值例外归零。

## 业务护栏

| 编号 | 本波守住的约束 |
| --- | --- |
| R01 / R02 | 历史账户行「查看中」与禁用控件对比度达标，色值全部走主题变量；四档金额裁切为 0。 |
| R03 / R04 / R05 | 保持双栏/流式容器模式、弹窗限高与表内滚动；保留按账号手调列宽；不新增 `singleLine`。 |
| R06 / R07 / R08 | 保持格内静默保存、失败就近重试/放弃与未知结果锁定重读；删除确认明示影响并保留原件。 |
| R09 / R10 | 切页保留当前工作区、筛选与未提交状态；核对、档案与项目读态独立降级，不彼此阻塞。 |
| R19 | 保留发票手工登记、历史日期依据、可撤销删除、充值当时卡片隐藏快照及与 `/big` 同月用油金额一致口径。 |

## 验收证据

主检出受管目录 `.artifacts/runs/mtrl-site-polish-plan-20261127/w4-evidence/` 保存改前基线、首轮双代理批评、采集脚本与最终复测数据（`after-final/after-metrics.json`、`after-final/after-comparison.json`、`after-final/scroll-recheck.json`、`after-final/live-detect.json`、`after-final/unit-tests.log`、`after-final/playwright.log`）。

- **几何与扫描**四档视口（含 960 展开侧栏）下四个工作区的文档横向溢出、对比度告警、金额裁切和焦点框裁切均为 0；7 个弹窗在 1920 实测开启无溢出；静态 `impeccable detect --changed` 为 `[]`，实机登录态 `/preview/oilcard`、`#ledger`、`#linkage`、`#archives` 四路由均为 0 告警（改前油卡 8 项、两页合计 22 项实机告警均已清零）。
- **性能对比**2K 发票表滚动均值 −2.72%（p95 0.0%，0 慢任务），10 轮固定距离（200 帧）复测充值表均值 14.69ms（改前 15.13ms，−2.91%，0 慢任务）、发票表均值 18.06ms（−0.33%，0 慢任务）；1080P 下充值表均值 −8.87%（p95 −17.67%，慢任务 1→0）、发票表均值 −8.49%（p95 −0.48%，0 慢任务）。`after-comparison.json` 对 `oilcard-ledger-grid` 标 `comparable: false` 源于工具栏收紧后滚动总距微变 1–2px（2K `1024→1023`、1080P `1071→1069`），已由 10 轮固定 1000px 复测确认无退化。
- **回归与门禁**通过 `lint`（0 告警）、`typecheck`、`build`、前端单测 317/317（含 `style-contract-guard` 与 `page-layout-guard`），以及 `test_oilcard_manual.py`、`test_contract_oilcard_read_lanes.py`、`test_dialog_confirmations.py`、`test_startup_styles.py` 等 35/35 Playwright 用例。
