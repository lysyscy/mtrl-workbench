# Payment flows

## Sub-features

Review weekly or monthly payment statistics (**付款统计**, by project and time window), filter actual payment flow records (**付款流水（实际付款记录）**) by period, project, payment method, status, notice link (`/preview/ledger?notice=<id>`), or full-row search keyword, revoke effective flows, and export the currently filtered/sorted flow IDs to Excel (`/api/m05/flows/export`).

## How to get to it (user POV)

Open **付款流水** at `/preview/ledger`. Toggle **按周（周一至周日）** / **按月** in **付款统计** and click a project bar to filter the flow table, or filter directly with **付款时间**, **付款项目**, **实际付款方式**, **状态**, and **搜索**. Click a **单据编码** link to jump to `/preview/notices?notice=<id>`, click **撤销** on an effective row to revoke it, or click **导出 Excel** to download the visible set.

## Driving it with Playwright/pytest

Run `apps/frontend/tests/test_ledger_layout.py::test_flow_search_keeps_workspace_height_and_state` to verify live flow filtering, workspace height stability, and search state preservation. Use `apps/frontend/tests/test_ledger_layout.py::test_notice_flow_location_does_not_load_debt_page` to verify `/preview/ledger?notice=<id>` isolation from `/preview/debt`, and `test_split_pages_keep_unsaved_ledger_guard_without_business_write` for cross-page unsaved-edit guards between `/preview/debt` and `/preview/ledger`.

## Gotchas

`/preview/ledger` (`FlowPage`) and `/preview/debt` (`DebtPage`) both live in `apps/frontend/src/features/flow/flow.tsx`, but they are independent routes and navigating to `/preview/ledger?notice=<id>` does not load debt-ledger queries (it also resets **付款时间** to `全部` and **状态** to empty). `FlowPage` loads all months via `GET /api/m05/flows?year_month=` and filters locally. Revoking a payment first loads optimistic-lock context from `GET /api/m05/flows/{id}/revoke-info`, asks for `stat_choice` (`keep`/`auto`) when `manual=true`, formats 1:N `jc_effect.contracts` receipts, invalidates queries, and dispatches `payment-revoked`. **导出 Excel** and **撤销** require an authenticated session and are disabled while fetching, errored, inactive/blocked, or while a search transition or export guard is active (**导出 Excel** is also disabled when no rows are visible).
