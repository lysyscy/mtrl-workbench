# Special fees

## Sub-features

Review annual special-fee rows with read-only automatic (`安全文明施工费（按 CBS 分类）`), oil-card linkage (`工程用油（油卡联动）`), prior-year, and total cells, edit existing monthly amounts on demand (`ReadModeCell`), create/rename/delete project-scoped manual fee items across years, distinguish explicit zero from blank, and recover from lost save replies.

## How to get to it (user POV)

Open **特殊费用** at `/preview/fees` and choose the target project and year. Click or focus-and-Enter a manual monthly cell to edit (Enter or blur saves, Esc cancels), click **增加手填项** (immediately creates `新项`/`新项N`), or rename an item inline (applies across years for the project).

## Driving it with Playwright/pytest

Run `apps/frontend/tests/test_fees.py::test_actual_annual_record_ids_and_readonly_totals` to verify read-only automatic/prior-year/total cells and record IDs, and `apps/frontend/tests/test_fees.py::test_actual_fee_save_updates_only_original_id` to verify single-cell updates that preserve the original record ID and sibling rows. Use `apps/frontend/tests/test_fees.py::test_rename_describes_project_scope_and_saves_on_blur` for project-scoped renaming, `apps/frontend/tests/test_fee_items.py::test_fee_item_browser_entry_and_reload` for new item entry, explicit zero vs blank, and reload parity, and `apps/frontend/tests/test_fee_items.py::test_next_month_mouse_draft_survives_previous_save` / `apps/frontend/tests/test_fee_items.py::test_cell_rejection_and_lost_receipt_recovery` for consecutive editing and lost-reply recovery. Use `backend/tests/test_oilcard_fee_linkage.py` for oil-card fee linkage rules.

## Gotchas

For `test_actual_annual_record_ids_and_readonly_totals` and edits to existing records, choose a project with manual fees in the current or previous year. `test_item_months_export` creates its own item on a non-shell project with a warehouse. Writes require `disposable`. Only one cell editor is active at a time; automatic rows, linked oil-card rows, prior-year columns, and cumulative totals remain read-only. Monthly export (`特殊费用月报表`) is downloaded from `/preview/debt` via `apps/frontend/tests/test_export_dialogs.py::test_real_ledger_export_scope_is_independent_and_downloads`, while `apps/frontend/tests/test_fee_items.py::test_item_months_export` checks `/api/m09/fee/item/*`, `/api/m09/fee/year`, and the `/api/m05/ledger/export` workbook sheet directly.
