# Equipment ledger

## Sub-features

Switch across the three coordinated ledgers (distribution, rental, stocktake), download fixed-format workbooks, jump between linked rows across tabs, and edit monthly rental items.

## How to get to it (user POV)

Open **设备台账** at `/preview/equipment`. Switch between **设备分布** (daily management), **租赁表**, and **盘点表**, or trigger the workbook download for each tab.

## Driving it with Playwright/pytest

Run `apps/frontend/tests/test_equipment_ui.py::test_equipment_tabs_and_fixed_workbook_downloads` to verify all three tabs and their downloaded XLSX filenames and workbook structure. Use `test_equipment_inventory_link_locates_distribution_row`, `test_equipment_distribution_more_locates_rental`, and `test_equipment_rental_validates_cancels_and_saves_on_blur` in the same file for cross-tab navigation and rental editing. Use `backend/tests/test_equipment_ledger.py`, `backend/tests/test_equipment_properties.py`, and `backend/tests/test_company_rental.py::test_rental_month_values_agree_across_reports_and_exports` for three-ledger persistence and cross-module rental totals.

## Gotchas

Physical scrap synchronizes distribution and asset book deductions directly (there is no separate financial write-off step). External i8 equipment sync is blocked in ordinary disposable `/preview`.
