# Equipment ledger

## Sub-features

Switch across the three coordinated ledgers (distribution, rental, stocktake), filter columns with the shared grid value filter (`ledgerColumn` / `valueFilterColumn`), download fixed-format workbooks, jump between linked rows across tabs, edit monthly rental items, confirm or unconfirm monthly rental fees (`>= 2026-12`), and review or retry pending i8 sync items via the shared **一键补同步 i8** modal (`RetrySummary` / `I8ReceiptSummary`).

## How to get to it (user POV)

Open **设备台账** at `/preview/equipment`. Switch between **设备分布** (daily management), **租赁表** (including **确认本月租赁费** / **取消确认**), and **盘点表**, or trigger the workbook download for each tab.

## Driving it with Playwright/pytest

Run `apps/frontend/tests/test_equipment_ui.py::test_equipment_tabs_and_fixed_workbook_downloads` to verify all three tabs and their downloaded XLSX filenames and `xl/workbook.xml` presence (template sheets, formulas, and print layout are asserted by `backend/tests/test_equipment_ledger.py`). Use `test_equipment_inventory_link_locates_distribution_row`, `test_equipment_distribution_more_locates_rental`, and `test_equipment_rental_validates_cancels_and_saves_on_blur` in the same file for cross-tab navigation and rental editing. Use `apps/frontend/tests/unit/equipment-page-behavior.test.mjs` and `apps/frontend/tests/unit/grid-value-filter.test.mjs` for retry-sync feedback/target rules and shared grid value filter behavior. Use `backend/tests/test_equipment_ledger.py`, `backend/tests/test_equipment_properties.py`, and `backend/tests/test_company_rental.py` (including `test_rental_month_values_agree_across_reports_and_exports` and monthly confirmation/unconfirmation flow) for three-ledger persistence and cross-module rental totals.

## Gotchas

Physical scrap synchronizes distribution and asset book deductions directly (there is no separate financial write-off step). Monthly rental confirmation gates whether `>= 2026-12` rental amounts project into company reports (`mech_0`). External i8 equipment sync is blocked in ordinary disposable `/preview`.
