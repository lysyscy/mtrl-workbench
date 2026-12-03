# Process differences

## Sub-features

Edit monthly process material cells while keeping subsequent drafts intact, inspect the process vs inventory difference view, and jump from difference rows to their source inventory records.

## How to get to it (user POV)

Open **过程资料** at `/preview/process`. Switch to the **差异表** view to inspect discrepancies and click **定位原行** to navigate back to the corresponding inventory record.

## Driving it with Playwright/pytest

Run `apps/frontend/tests/test_process.py::test_difference_viewport_at_auto_height_boundary` (`[100]` and `[101]`) to verify that short tables (<=100 rows) remain auto-height while longer tables switch to bounded in-table virtualization with visible pinned totals and working last-row **定位原行** jump. Run `apps/frontend/tests/test_process.py::test_real_process_cell_write_and_later_draft` for live cell editing and `test_difference_first_visible_frame_has_final_geometry` for first-frame stability.

## Gotchas

The boundary test injects 100 and 101 synthetic rows into the live `/preview/process` route to verify the virtualization threshold without mutating the database.
