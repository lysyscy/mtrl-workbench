# Process differences

## Sub-features

Edit monthly process material cells while keeping subsequent drafts intact, inspect the inventory adjustment difference view (original i8 vs adjusted values), and jump from difference rows to their source inventory records.

## How to get to it (user POV)

Open **过程资料** at `/preview/process`. Switch to the **差异表** view to inspect discrepancies and click **定位原行** to navigate back to the corresponding inventory record.

## Driving it with Playwright/pytest

Run `apps/frontend/tests/test_process.py::test_difference_viewport_at_auto_height_boundary` (`[100]` and `[101]`) to verify that short tables (<=100 rows) remain auto-height while longer tables switch to bounded in-table virtualization with visible pinned totals and working last-row **定位原行** jump. Run `apps/frontend/tests/test_process.py::test_history_material_save_readback_keeps_next_draft` for live historical material-cell editing with draft preservation, and `test_difference_first_visible_frame_has_final_geometry` for first-frame stability.

## Gotchas

The boundary test injects 100 and 101 synthetic rows into the live `/preview/process` route to verify the virtualization threshold without mutating the database. `mech_0` (**租分公司设备**) is read-only (projected from equipment rental confirmation), so mechanical cell tests must target `mech_1`–`mech_5`; `test_history_material_save_readback_keeps_next_draft` requires `disposable`.
