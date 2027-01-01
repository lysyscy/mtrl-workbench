# Home todos

## Sub-features

Read ownership, unpaid unlinked 集采 contract, and revoked-with-activity counts. Open each scoped notice list.

## How to get to it (user POV)

Open the home page at `/preview` (readable even before login; failed reads offer **重试读取**). Choose **去指定归属**, **去关联合同**, or **去处理** in its own tile.

## Driving it with Playwright/pytest

Run `apps/frontend/tests/test_home.py::test_real_todo_counts_and_scope_links`. Find each `.home-tile` by its label (**归属待指定**, **集采未关联合同**, **撤单但有牵涉**). Compare `.home-tile-count` (backed by `GET /api/m03/notice-todos`), the destination `todo` query (`ownership`, `jc`, or `void`), and the filtered grid row count against `GET /api/m03/notice-list?period=`. `test_anonymous_home_uses_real_counts_and_narrow_links` checks counts and narrow-screen visibility of **去处理** without following the links. For membership changes after payments or contract links, run `backend/tests/test_notice_list_source.py::test_home_todos_match_list_window_through_payment_and_link_changes` through the backend verification entry.

## Gotchas

Both `GET /api/m03/notice-todos` and `GET /api/m03/notice-list?period=` evaluate todo eligibility over the same latest-5,000 notice window (excluded rows still occupy window slots and appear in `notice-list?period=`, but are omitted from todo counts; one notice can match multiple tiles). `todo=jc` presets 集采/未关联/未付清 filters, while `ownership` and `void` show a clearable todo scope chip without restricting payment status. AG Grid's accessible row count includes the header and a total row for nonempty results.
