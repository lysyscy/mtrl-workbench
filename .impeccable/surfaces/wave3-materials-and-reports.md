---
version: 1
slug: "wave3-materials-and-reports"
primary_target: "apps/frontend/src/process.tsx"
related_targets: ["apps/frontend/src/process.css", "apps/frontend/src/process-export.tsx", "apps/frontend/src/settlement.tsx", "apps/frontend/src/settlement.css", "apps/frontend/src/big.tsx", "apps/frontend/src/big.css", "apps/frontend/src/inventory.tsx", "apps/frontend/src/inventory.css", "apps/frontend/src/fees.tsx", "apps/frontend/src/fees.css", "apps/frontend/src/mechanical.tsx", "apps/frontend/src/mechanical.css", "apps/frontend/src/mechanical-details.tsx", "apps/frontend/src/mechanical-work.tsx", "apps/frontend/src/i8-report-fetch.tsx", "apps/frontend/src/grid-content-widths.ts"]
---

# 材料与报表六页（过程资料、收发结存与提取、月度会大表、库存单据与调整单、特殊费用、机械费）

模式为 Operate。PR-W3 沿用方向 A「精工深墨松绿」，统一六页工具栏、共享列宽、滚动渲染和弹窗页脚的视觉层次。设计与业务依据见[设计规范](../../DESIGN.md)、[前端设计与文案](../../docs/guides/frontend-design.md)、[桌面标杆](benchmark-home-and-contracts.md)和[当前需求](../../docs/requirements.md)。

## 桌面四档

| 视口 | 界面大小 | 主要核对内容 |
| --- | --- | --- |
| 2560 × 1440 | 大一点 1.12× | 密集宽表（`/process`、`/big`、`/inventory`、`/fees`、`/mechanical`）占满可用宽度；`/settlement` 收发结存月报居中限宽 1520px，避免仓名与金额间出现大片空白。全部工具栏单行，高 44.8–46.7px（≤48px）。 |
| 1920 × 1080 | 标准 1.0× | 六页主网格横向溢出均为 0px，全部工具栏单行，高 40–42px（≤48px）。金额右对齐完整可见，无裁切。 |
| 1440 × 900 | 最大 1.4× | 打开外观面板。`/settlement` 仓库名左固定按需换行，消除省略号；金额列和表头文字可读，弹窗不超 88dvh。 |
| 960 × 1000 | 标准 1.0× | 核侧栏收窄与展开两态。六页 `docOverflowX === 0`，宽表由网格内部承接横向滚动。 |

## 六页结构与精修

- **过程资料（`/process`）**合并重复页头，工具栏与切页栏保持单行。调整后原值差异格增加左上角角标与可访问标签「与原表不同」，保留纯金额文本。`MatrixCell` 维持稳定组件引用。差异表接入 `grid-content-widths.ts`，矩阵设 `rowBuffer: 25`。批量导出弹窗使用统一 `footer` 页脚。
- **收发结存与提取（`/settlement`）**统一收发结存月报与焊材／气体提取两页签的 `.wb-toolbar` 与 `.wb-surface` 层次。月报与提取的左列恢复左固定与按需换行，余宽分配给金额列；提取页与核对弹窗沿用共享页脚和边框对比度。
- **月度会大表（`/big`）**接入共享内容列宽，收紧单元格与行内编辑控件内边距，长表头按词组换行，1080P 零横向溢出。保留金额旁「带入月份」标注与项目排序弹窗。
- **库存单据与调整单（`/inventory`）**19 列全部接入共享内容列宽并设 `compact` 最小宽度与 `rowBuffer: 20`，保留 `suppressColumnVirtualisation: true` 与 `doc_no` / `doc_date` / `biz_type` 单行不折行。1080P 零横向溢出，无滚动露白。
- **特殊费用（`/fees`）**修正筛选区「项目」标签基线与字号，左列恢复固定与换行，余宽填满金额列；项目名称改名时刷新金额格标签，保持 `Popconfirm` 删除确认。
- **机械费（`/mechanical`）**拆除工作台冗余外层卡片，保留已批准的 `singleLine` 主表与汇总工具栏。待处理差额格的金额与操作按钮改为上下排列，避免窄列碰撞。
- **共享列宽（`grid-content-widths.ts`）**新增 `bounded` 列的 `expand` 与 `demand` 列的 `compact` 选项，并按字重缓存已加载字符，热态测宽走单遍，消除 2K 路由切换新增慢任务。

## 业务护栏

| 编号 | 本波守住的约束 |
| --- | --- |
| R01 / R02 | 沿用主题变量色值，状态以角标或文字辅助。字号随档位缩放，四档实测金额单元格裁切为 0。 |
| R03 / R04 / R05 | 保留页面布局模式、弹窗限高与表内滚动；保留按账号手调列宽和表头恢复入口；除已批准页外不新增 `singleLine`。 |
| R06 / R07 / R08 | 保留静默逐格保存、失败与未知结果锁定重读；不增加整页弃稿按钮；保持原生编辑与弃稿焦点在「继续编辑」。 |
| R09 / R10 | 切页保留筛选、页签、草稿与滚动；读态保留固定状态轨道和占位。 |
| R14 / R15 | 过程资料历史月份上限保持 `2025-11` 且机械费覆盖确认弹窗展示原/新金额；库存保持 `suppressColumnVirtualisation: true` 与 `rowBuffer >= 20`。 |
| R16 / R17 | 保留 `/fees` `Popconfirm`；已退役的「报表待核对汇总」「确认汇总」「确认内租」文案继续由单测守卫禁入。 |

## 验收证据

主检出受管目录 `.artifacts/runs/mtrl-site-polish-plan-20261127/w3-evidence/` 保存改前基线、首轮双 Agent 批评、采集脚本与最终实拍，复测数据见 `after-final/after-metrics.json`、`after-final/after-comparison.json` 和 `after-final/live-detect.json`。

- **几何与对比度**覆盖四档视口（含 960 展开侧栏）共六页全部状态，文档横向溢出、金额裁切、对比度告警和焦点框裁切均为 0；1080P 六页主网格横向溢出均为 0px。
- **Impeccable 扫描**静态扫描（`--changed`）和实机认证态 6 条路由扫描均返回空数组（0/6 告警）。
- **性能对比**在 2K 下，`/inventory` 滚动帧耗均值 −38.75%、p95 −49.36%，6 路由热切换均值 −8.99%、p95 −10.57%，新增 >100ms 长任务为 0，露白帧为 0；1080P 下 `/inventory` 滚动均值 −34.88%、p95 −26.43%，新增 >100ms 长任务为 0，露白帧为 0。`after-comparison.json` 总结标志为 `pass: false`，源于两项 1080P 不可比探针（`/process` 滚动距离由 214px 变为 129px、1080P 路由切换改前基线未采集到对照数据），全部可比探针均通过。
- **回归与门禁**通过 `lint`（oxlint 0 告警）、`typecheck`、`build`、308/308 单测，以及受影响 Playwright 回归（`test_fees`、`test_settlement`、`test_big`、`test_inventory`、`test_grid_widths`、`test_process_mechanical_loading`、`test_report_maintenance_read_lanes`、`test_process` 除主干 `aafaa930` 既有未同步用例外全数通过）。
