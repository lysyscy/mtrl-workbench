---
version: 1
slug: "wave4-equipment"
primary_target: "apps/frontend/src/equipment.tsx"
related_targets: ["apps/frontend/src/equipment.css", "apps/frontend/src/equipment-distribution.tsx", "apps/frontend/src/equipment-rental.tsx", "apps/frontend/src/equipment-inventory.tsx", "apps/frontend/src/equipment-dialogs.tsx", "apps/frontend/src/equipment-ui.tsx", "apps/frontend/src/equipment-api.ts", "apps/frontend/src/equipment-navigation.ts"]
---

# 设备台账（分布表、租赁表、盘点表）

模式为 Operate。PR-W4 沿用方向 A「精工深墨松绿」，统一设备三账工具栏、租赁分组层级、行内校验测高、全文预览浮层与 5 个弹窗的视觉层次，并补齐前端行为基线单测与 Playwright 端到端回归。设计与业务依据见[设计规范](../../DESIGN.md)、[前端设计与文案](../../docs/guides/frontend-design.md)、[桌面标杆](benchmark-home-and-contracts.md)和[当前需求](../../docs/requirements.md)。

## 桌面四档

| 视口 | 界面大小 | 主要核对内容 |
| --- | --- | --- |
| 2560 × 1440 | 大一点 1.12× | 分布表、租赁表、盘点表占满可用宽度，顶部标签栏与工作区工具栏均为单行（高 29 / 45.8px，≤48px）。 |
| 1920 × 1080 | 标准 1.0× | 三账工具栏单行（高 29 / 41–42px，≤48px），金额右对齐完整可见，5 个弹窗开启关闭无溢出。 |
| 1440 × 900 | 最大 1.4× | 打开外观面板，文档横向溢出为 0px，表单、提示文本与弹窗操作可达，无文字裁切与对比度告警。 |
| 960 × 1000 | 标准 1.0× | 核侧栏收窄与展开两态，文档横向溢出均为 0px，宽表由网格内部承接横向滚动。 |

## 三账结构与精修

- **分布表（工机具 / 周转材料 / 调拨记录）**按 `DESIGN.md` 保留并由 `redline-guard.test.mjs` 正式登记 `equipment-distribution.tsx` 唯一允许的 `singleLine` 网格。编号、名称、规格型号、备注四列取消逐格自定义 renderer，改由网格容器级 `DelegatedCellPreview` 在文本实际截断时展示可选取复制的全文浮层（悬停或聚焦触发，滚动/Escape/切页关闭），短文本不弹出。`当前状态` 列宽微调为 `88–104`（原 `70–84`），消除表头折行。
- **租赁表**拆除 `>= 1360px` 双列并排与外层冗余卡片，统一为单列项目分组（`<h2>` 标题带与顶部分隔线）。行内校验错误提升至 `ProjectGrid` 并通过 `measurement.signature` 参与离屏测高，失焦或焦点切到下一格时错误行自动增高以完整呈现提示与「取消修改」按钮，取消后恢复原高；`rows` 变化时仅清理已不在当前可见行中的错误键，避免可见行的未保存草稿失去告警与取消入口。共享 `page-layout.css` 为 `.ag-layout-auto-height` 恢复 `overscroll-behavior-y: auto`（常规 `normal` 网格保持 `contain`），避免 `autoHeight` 分组网格截断鼠标滚轮向 `.equipment-rental-scroll` 传递。未计租项目标签由破折号改为明确文本「· 未计租」（零金额显示「· ¥0.00」）。`类别` 列宽微调为 `80–96`（原 `48–66`），修复多行挤压。
- **盘点表与 5 个弹窗**保持盘点跨页签定位与工具栏单行层次。`LedgerModal` 对齐共享 `BusinessModal` 尺寸、内边距与标题分隔线：`LocationDialog` 改用 `pane` 布局与共享 `.wb-native-table`；`EquipmentForm`、`MovementForm`、`SyncDetails` 采用 `scroll-body`；`DeleteTransferDialog` 采用 `compact` 宽度；修正 `.equipment-project-field > .business-project-picker` 满宽显示。

## 业务护栏

| 编号 | 本波守住的约束 |
| --- | --- |
| R01 / R02 | 沿用主题变量色值，状态与未计租标签均有文字表达；金额保持 `numeric(18,2)` 分位精度与半入取整，四档金额裁切为 0。 |
| R03 / R04 / R05 | 保持页面铺满布局、弹窗限高与表内滚动；保留按账号手调列宽与表头恢复；`equipment-distribution.tsx` 分布主表为设备页唯一受守卫登记的 `singleLine` 网格。 |
| R06 / R07 / R08 | 租赁行内编辑保持失焦校验、逐格静默保存与行内「取消修改」，未保存弹窗关闭前保留「放弃未保存的修改？」确认。 |
| R09 / R10 | 切页保留月份、筛选与草稿；加载失败就地呈现状态，不伪装空表。 |
| R18 | 设备台账严格保持分布、租赁、盘点三账，无对账入口；分布 Excel、租赁表 Excel、盘点导出三处固定导出入口保持不变。 |

## 验收证据

主检出受管目录 `.artifacts/runs/mtrl-site-polish-plan-20261127/w4-evidence/` 保存改前基线、首轮双代理批评、采集脚本与最终复测数据（`after-final/after-metrics.json`、`after-final/after-comparison.json`、`after-final/scroll-recheck.json`、`after-final/live-detect.json`、`after-final/unit-tests.log`、`after-final/playwright.log`）。

- **测试基线**新增 [equipment-page-behavior.test.mjs](../../apps/frontend/tests/unit/equipment-page-behavior.test.mjs)（9 项行为单测）与 [test_equipment_ui.py](../../apps/frontend/tests/test_equipment_ui.py)（8 项 Playwright 端到端用例，覆盖三账切换与固定导出、表头本地筛选与勾选联动、跨页签定位、弹窗无写入关闭、租赁校验/取消/保存回读、项目拖排及租赁表滚轮滚动）。前端单测 318/318 通过，受影响 Playwright 全数通过。
- **几何与扫描**四档视口（含 960 展开侧栏）下文档横向溢出、对比度告警、金额裁切与焦点框裁切均为 0；5 个弹窗在 1920 实测开启无溢出；静态 `impeccable detect --changed` 为 `[]`，实机登录态 `/preview/equipment`、`#rental`、`#inventory` 三路由均为 0 告警。
- **滚动与切页性能**1080P 分布表滚动均值 −4.83%、p95 −1.44%，0 个新增 >100ms 长任务、0 露白帧；2K 下 10 轮固定距离（200 帧）复测均值 22.78ms（改前 22.50ms，+1.24%）、p95 28.0ms（改前 28.0ms，0.0%），0 个 >100ms 长任务（最大 60ms）、0 露白帧；`/equipment ↔ /oilcard` 路由切换在 2K 降幅 −9.39%（p95 −32.48%，0 新增慢任务），在 1080P 降幅 −7.83%（慢任务 27→21）。
