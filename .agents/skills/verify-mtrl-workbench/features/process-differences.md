# Process differences

## Sub-features

Edit historical monthly process material cells (`<= 2025-11` without inventory data) on demand (`ReadModeCell`) while keeping subsequent drafts intact, inspect the inventory adjustment difference view (original i8 vs adjusted values), and jump from difference rows to their source inventory records.

## How to get to it (user POV)

Open **过程资料** at `/preview/process` (defaults to **表② 调整后表**). Click or focus-and-Enter/Space an editable historical cell to enter single-cell edit mode (Enter or blur saves, Esc cancels; no F2 shortcut; adjusted cells show `.process-adjusted` fill/corner triangle with hidden `aria-describedby` **与原表不同** on editable cells and `title`/`aria-label` on non-editable cells), or use **增加历史月份** / **增加月份** / **批量导出（先选项目）…**. Switch to **差异表** to inspect discrepancies and click **定位原行** to navigate back to the corresponding inventory record.

## Driving it with Playwright/pytest

Run `apps/frontend/tests/test_process.py::test_difference_viewport_at_auto_height_boundary` (`[100]` and `[101]`) to verify that short tables (<=100 rows) remain auto-height while longer tables switch to bounded in-table virtualization with visible pinned totals and that the last-row **定位原行** link navigates to the target `/inventory?row=<id>` URL using synthetic difference rows. For actual lookup and **已定位** on a real inventory row, run `apps/frontend/tests/test_inventory.py::test_real_inventory_filter_is_local_and_keeps_amounts`. Run `apps/frontend/tests/test_process.py::test_history_material_save_readback_keeps_next_draft` for live historical material-cell editing with draft preservation, `test_process_mechanical_detail_requires_confirmation_to_edit_and_save` for confirmed mechanical cell editing, `test_history_failure_keeps_draft_other_cell_saves_and_blank_differs_from_zero` / `test_process_unknown_receipt_keeps_submission_context_and_never_retries_itself` for error and lost-receipt recovery, and `test_difference_first_visible_frame_has_final_geometry` for first-frame stability.

## Gotchas

The boundary test injects 100 and 101 synthetic rows into the live `/preview/process` route to verify the virtualization threshold without mutating the database (pinned-totals in-viewport assertion runs on `[101]`). `mech_0` (**租分公司设备**) is read-only (projected from equipment rental confirmation or verified pre-cutoff historical amounts, showing **租赁费未确认** for unconfirmed months), so mechanical cell tests target `mech_1`–`mech_5`; all four mutating tests cited above (`test_history_material_save_readback_keeps_next_draft`, `test_process_mechanical_detail_requires_confirmation_to_edit_and_save`, `test_history_failure_keeps_draft_other_cell_saves_and_blank_differs_from_zero`, and `test_process_unknown_receipt_keeps_submission_context_and_never_retries_itself`) require `disposable`.
