# Monthly big table

## Sub-features

Review monthly project rows and totals, edit manual cells on demand (`ReadModeCell`) without losing the next cell's draft or column widths, override and clear carried-forward values with source badges, freeze monthly project selections, and export the workbook.

## How to get to it (user POV)

Open **月度会大表** at `/preview/big` and choose the target accounting month. Click or focus-and-Enter an editable cell to enter single-cell edit mode (Enter or blur saves, Esc cancels), check cross-month carry badges, or manage the month's project list and **导出** workbook.

## Driving it with Playwright/pytest

Run `apps/frontend/tests/test_big.py::test_real_carried_override_clear_preserves_width_and_next_draft` to verify cross-month carried mechanical estimates, single-cell override and clear recovery, 20-column width stability, and next-cell draft preservation. Use `test_real_month_rows_and_totals_match_api` for API total parity, `test_real_selection_freezes_by_month_and_post_export` for monthly project list freezing and XLSX export, and `test_real_post_export_pause_and_lost_response_lock_until_readback` for uncertain-reply readback recovery. Use `backend/tests/test_oilcard_big_linkage.py` for oil-card linkage projections.

## Gotchas

Write nodes (`test_real_carried_override_clear_preserves_width_and_next_draft`, `test_real_selection_freezes_by_month_and_post_export`) mutate the disposable preview schema and require `disposable`. Clearing a manual override restores the carried-forward value and its cross-month badge after reload; oil-card linkage values follow the project's linkage settings and legacy-amount guard.
