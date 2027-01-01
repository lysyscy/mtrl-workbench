# Equipment ledger

## Sub-features

Switch across the three coordinated ledgers: the desktop 3-column **设备分布** workbench (left **分布范围** rail, center **工机具分布** / **周转材料** / **调拨记录** / **报废记录** table with search, shared grid value filter `ledgerColumn` / `valueFilterColumn`, and bulk transfer, and right **设备详情** autosave inspector), **租赁表** (sequential draft month opening `生成 YYYY-MM 租赁表`, left **项目队列** with `按状态` / `调整顺序` drag reorder, grouped pending triage `RentalPendingBand` with batch resolve, project-level **本月调整** skip/discount/restore, inline blur-save for `distribution_note`, modal editing for `quantity`/`custom_unit_price`, and month confirmation lock/unlock), and **盘点表** (**在用工具** / **周转材料**). Download fixed-format workbooks, jump between linked rows across tabs, and review or retry pending i8 sync items via the conditional **一键补同步 i8** modal (`RetrySummary` / `I8ReceiptSummary`).

## How to get to it (user POV)

Open **设备台账** at `/preview/equipment`. Switch between **设备分布** (filter via **分布范围** or `搜索设备或项目`, click a row to edit in the right **设备详情** inspector), **租赁表** (open draft months, triage pending items, adjust project/line rental, and toggle **确认本月租赁费** / **取消确认（解锁）**), and **盘点表** (**在用工具** / **周转材料**), or trigger the workbook download for each tab.

On narrower screens, details open in a drawer. When the scope rail is hidden, use **切换项目**.

## Driving it with Playwright/pytest

Run `apps/frontend/tests/test_equipment_ui.py::test_equipment_tabs_and_fixed_workbook_downloads` to verify all three tabs and their downloaded XLSX filenames and `xl/workbook.xml` presence (template sheets, formulas, and print layout are asserted by `backend/tests/test_equipment_ledger.py`). Use `test_equipment_distribution_inspector_autosave`, `test_equipment_inventory_link_locates_distribution_row`, `test_equipment_distribution_more_locates_rental`, and `test_equipment_rental_validates_cancels_and_saves_on_blur` in the same file for 3-column inspector autosave, cross-tab navigation, and rental editing. Use `apps/frontend/tests/unit/equipment-distribution-model.test.mjs`, `apps/frontend/tests/unit/equipment-rental-model.test.mjs`, `apps/frontend/tests/unit/equipment-page-behavior.test.mjs`, and `apps/frontend/tests/unit/grid-value-filter.test.mjs` for workbench models and shared grid value filter behavior. Use `backend/tests/test_equipment_ledger.py`, `backend/tests/test_equipment_rental_batch.py`, `backend/tests/test_equipment_properties.py`, and `backend/tests/test_company_rental.py` (including `test_rental_month_values_agree_across_reports_and_exports` and monthly confirmation/unconfirmation flow) for three-ledger persistence, batch pending resolution, and cross-module rental totals.

## Gotchas

Physical scrap synchronizes distribution and asset book deductions directly (there is no separate financial write-off step); if `in_rental == 'yes'`, scrapping in a draft month creates a `scrap_stop` pending decision. A month without a rental row before the latest recorded month follows historical stop-rental handling. Other unopened months raise a conflict. Confirm/unconfirm applies to any existing rental month with lines (confirmed months lock edits until unlocked via **取消确认（解锁）**), while `>= 2026-12` governs whether unopened months project as `'unconfirmed'` into `mech_0` (draft months project as `'unconfirmed'` starting at `2026-11`). External i8 equipment sync fails closed in ordinary disposable `/preview` via blanked i8 env/credentials and the modal's `config.data?.ready` disable check.
