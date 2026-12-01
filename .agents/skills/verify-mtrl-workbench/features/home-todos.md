# Home todos

## Sub-features

Read ownership, unlinked contract, and revoked-with-activity counts. Open each scoped notice list.

## How to get to it (user POV)

Open the home page at `/preview`. Choose **去指定归属**, **去关联合同**, or **去处理** in its own tile.

## Driving it with Playwright/pytest

Run `apps/frontend/tests/test_home.py::test_real_todo_counts_and_scope_links`. Find each `.home-tile` by its label. Compare `.home-tile-count` and the destination `todo` query with the notice API. For membership changes after payments or contract links, run `backend/tests/test_notice_list_source.py::test_home_todos_match_list_window_through_payment_and_link_changes` through the backend verification entry.

## Gotchas

Use counts from the preview's current data. AG Grid's accessible row count includes the header and a total row for nonempty results.
