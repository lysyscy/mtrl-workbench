# Mechanical reconciliation

## Sub-features

Review monthly reconciliation queue, record and revoke no-further-fill items without losing drilldown, export the three-sheet workbook, and edit rental-company internal rent while keeping engineering-company internal rent read-only.

## How to get to it (user POV)

Open **机械费** at `/preview/mechanical` (defaults to **表1 公司汇总**, where internal-rent editing and **导出台账…** live), then switch to the **核对工作台** tab to select a project from the prioritized queue, inspect monthly report vs i8 differences, and record or revoke reconciling items.

## Driving it with Playwright/pytest

Run `apps/frontend/tests/test_mechanical_reports.py::test_saved_month_difference_elimination_keeps_drilldown_and_ledger` to sample an active difference, save a **不再补平** item, verify struck-through month difference amount with **已挂平** status and drilldown, and revoke it. Run `apps/frontend/tests/test_mechanical_reports.py::test_actual_three_sheet_download_and_independent_project_preferences` to download and inspect all three sheets. For internal-rent editability, run `apps/frontend/tests/test_mechanical_details.py::test_internal_blur_and_enter_save_only_rental_company_and_keep_later_draft`. Use `backend/tests/test_mechanical_reconciliation.py` and `backend/tests/test_invariant_counterexamples.py` for reconciliation identity, settle target-month validation, and cross-sheet rounding rules.

## Gotchas

`test_reconciliation_queue_and_desk_geometry` depends on specific project/month fixtures (such as 兰考金不换 `2026-11`), whereas `test_saved_month_difference_elimination_keeps_drilldown_and_ledger` samples live differences dynamically. Live i8 fetch (`抓取 i8 → 抓取 i8，变更项目核对 → 确认所选项目`) is blocked in ordinary disposable `/preview` and has no end-to-end browser node yet.
