# Mechanical reconciliation

## Sub-features

Review prioritized reconciliation queues across **报表核对**, **i8 内部核对**, and **通知书核对**; record/revoke cross-month offsets (`跨月抵消`), quick no-further-fill items (`不再补平`), pending clues (`待核实`), notice manual matches / partial offsets / supplier-typo suggestions (`确认已对平` / `确认部分抵消` / `疑似笔误` + `确认对平`), cumulative opening entries (`补齐累计起点`), and document ignores (`忽略此单差额`) without losing drilldown; export the three-sheet workbook; and edit rental-company internal rent while keeping engineering-company internal rent read-only.

## How to get to it (user POV)

Open **机械费** at `/preview/mechanical` (defaults to **表1 公司汇总**, where rental-company internal-rent editing lives; **导出台账…** is available on **表1 公司汇总**, **表2 零租明细**, and **表3 包月明细**). Switch to **核对工作台** to toggle between **报表核对**, **i8 内部核对**, and **通知书核对**, select a project from the prioritized queue (projects with `i8_source_status === 'missing'` promote to tier 2 with `最近 i8 全量抓取未返回` and surface top/desk alerts), inspect monthly/notice differences (cleared or offset items collapse into **已对平 / 已抵消月份（N 个月）** on **报表核对** / **i8 内部核对**, or **已对平与抵消 N 组** on **通知书核对**), and record or revoke reconciling items (**跨月抵消**, **补齐累计起点**, **忽略此单差额**, **i6历史数据**, and **抓取 i8** are only shown on **报表核对** / **i8 内部核对**).

## Driving it with Playwright/pytest

Run `apps/frontend/tests/test_mechanical_reports.py::test_reconciliation_queue_and_desk_geometry` to dynamically pick a queued project with active differences and check queue and desk layout while a **不再补平** draft is visible and month details stay collapsed. The test needs two visible projects, one with two eligible months, and both positive and negative gaps. Run `apps/frontend/tests/test_mechanical_reports.py::test_report_month_offset_quick_exception_and_cent_residuals` for cross-month offset, quick **不再补平**, and collapsed **已对平 / 已抵消月份** handling; `test_cumulative_opening_saves_and_preserves_real_months` for **补齐累计起点**; `apps/frontend/tests/test_mechanical_reports.py::test_notice_reconciliation_filters_references_and_saves_permanent_exception` for **通知书核对** filtering, partial offset, and inline **不再补平**; and `apps/frontend/tests/test_mechanical_reports.py::test_actual_three_sheet_download_and_independent_project_preferences` to download and inspect all three sheets. For internal-rent editability, run `apps/frontend/tests/test_mechanical_details.py::test_internal_blur_and_enter_save_only_rental_company_and_keep_later_draft`. Use `backend/tests/test_mechanical_reconciliation.py` and `backend/tests/test_mechanical_workbench.py` for reconciliation identity, offset/matching rules, export formulas, and exact cent serialization.

## Gotchas

`test_report_month_offset_quick_exception_and_cent_residuals` depends on specific project/month fixtures (such as 兰考金不换、内蒙宜化项目、龙源纸业项目、广东茂名项目), whereas `test_reconciliation_queue_and_desk_geometry` dynamically selects the first queued project with at least two unmatched months. Live i8 fetch (`抓取 i8 → 抓取 i8，变更项目核对 → 确认所选项目`) is blocked in ordinary disposable `/preview` and has no end-to-end browser node yet.
