# Monthly big table

## Sub-features

Review monthly project rows and totals, edit manual cells on demand (`ReadModeCell`) without losing the next cell's draft or column widths, override and clear carried-forward values with source badges, freeze monthly project selections, and export the workbook.

## How to get to it (user POV)

Open **月度会大表** at `/preview/big` and choose the target accounting month. Click or focus-and-Enter an editable cell to enter single-cell edit mode (Enter or blur saves, Esc cancels), check cross-month carry badges, or use **选择项目与排序…** and **导出文件…** → **保存到本地**.

## Driving it with Playwright/pytest

Run `apps/frontend/tests/test_big.py::test_real_carried_override_clear_preserves_width_and_next_draft` to verify cross-month carried mechanical estimates, single-cell override and clear recovery, 20-column width stability, and next-cell draft preservation. Use `test_real_month_rows_and_totals_match_api` for the first row’s project name and cumulative welding amount and pinned `__total` presence, `test_real_selection_freezes_by_month_and_post_export` for monthly project list freezing and XLSX export, and `test_real_post_export_pause_and_lost_response_lock_until_readback` for uncertain-reply readback recovery. Use `backend/tests/test_oilcard_big_linkage.py` for oil-card linkage projections.

## Gotchas

Seven of the eight test functions in `apps/frontend/tests/test_big.py` (8 of 9 collected parametrized cases; all except `test_real_month_rows_and_totals_match_api`) require `disposable`. The `oil` (**工程用油**) column is read-only on `/preview/big` (unlinked projects show `待接续核对`, and `POST /api/m07/big/cell` rejects writes to `oil`); oil-card linkage values follow the project's linkage settings and legacy-amount guard. Clearing a manual override restores the carried-forward value and its cross-month badge on save readback. The test reloads before clearing the override.
