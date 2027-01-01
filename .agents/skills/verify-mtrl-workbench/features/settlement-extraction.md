# Settlement and extraction

## Sub-features

Review monthly warehouse settlement balances (**收发结存月报**, including per-warehouse `已对平` / `未对平` checks and ZIP export via `/api/m07/settlement/export`), trigger shared i8 report fetch (**抓取 i8…**), and switch to **焊材 / 气体提取** to inspect annual **焊材** and **气体** tables by year/project status, edit historical `<= 2025-11` balance cells with lost-reply readback recovery, and export the annual workbook (`/api/m07/extract/export`).

## How to get to it (user POV)

Open **收发结存与提取** at `/preview/settlement`. On **收发结存月报**, choose **核算月** to inspect warehouse rows and totals, or export the ZIP bundle. Switch the segmented control to **焊材 / 气体提取**, choose **年份** and **项目状态** (`在建` / `归档` / `全部`), edit `2025-11及之前` balance inputs when `year <= 2025` (Enter or blur saves, Esc cancels), or export the annual template workbook.

## Driving it with Playwright/pytest

Run `apps/frontend/tests/test_settlement.py::test_real_settlement_row_amounts_and_natural_height` to verify the first warehouse’s opening, receipt, issue, and closing amounts and a nonzero grid height. Run `apps/frontend/tests/test_settlement.py::test_real_extract_annual_rows_follow_status` and `test_annual_first_visible_geometry_is_final_readonly` to check the **全部** view (first warehouse and total for each nonempty annual table) and first-frame read-only layout stability. Use `apps/frontend/tests/test_i8_fetch_entrypoints.py::test_settlement_fetch_entry_and_shared_report_dialog` for the **抓取 i8…** dialog entry.

## Gotchas

The `2025-11及之前` editable balance column only renders when the selected extraction year is `<= 2025` (persisted globally per `kind × warehouse`); recovering from an uncertain balance write requires clicking **重读核对** followed by **已核对，保留输入继续**, and export stays disabled while loading/errored or while balance edits are dirty, saving, or uncertain. In ordinary disposable `/preview`, the **抓取 i8…** button and dialog remain enabled (only submitting `POST /api/m07/fetch` returns `403`).
